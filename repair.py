#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
repair.py - Structure & metadata repair tool for the cross-project pitfall KB.

Checks and repairs the four-way relationship between:
  database/records/*.json  <->  taxonomy.json  <->  taxonomy.yaml  <->  database/index.json

Sections reported: orphans / phantoms / duplicates / total mismatches / metadata drift.

Rules
  * Mount rule: use the record's own category_id; if that category is missing inside the
    record's tech, fall back to `manual_additions` in the SAME tech; create that category
    there when absent.
  * Records whose tech_id does not exist in the taxonomy at all fall back to
    ai_ml_optimization/vision_language_edge_llm/manual_additions (the historical landing
    spot of `kb.py add` manual cards).
  * index.json is reconciled both ways from the record files; compact_single / compact_multi
    are copied verbatim from the records (never recomputed).
  * taxonomy.total_entries is forced to the real mounted count.
  * taxonomy.yaml is re-derived through harvest.write_taxonomy_yaml() (no drift allowed).
  * Entry sorting reuses harvest.natural_entry_key / harvest.sort_taxonomy_entries.
  * Metadata rule: every record's declared placement (domain_id/domain, tech_id/tech,
    category_id/category) is re-synced to the place the ID is actually mounted. A record
    mounted 0 times or more than once is skipped and reported instead of guessed.
    index.json mirrors only the `domain` / `category` display strings (no new fields).
  * Record bodies are otherwise read-only: title / trigger / anti_patterns / solutions /
    verification / tags / aliases / raw are never touched. Only the six placement fields
    above (plus index domain/category) are written by default.
  * Compact budget: compact_single > 85 / compact_multi > 32 tokens are reported always and
    repaired only when explicitly requested. --compacts shrinks authored wording in place;
    --regen-compacts regenerates over-budget cards from title / trigger / solutions /
    verification through harvest's distillers, then applies enforce_token_ceiling as a
    safety net. Both modes keep record + index in sync and use conservative token counts.

Usage
  python repair.py                  # default: dry run, prints the plan, writes nothing
  python repair.py --apply          # write structure + metadata repairs
  python repair.py --compacts       # dry run including compact budget shrink
  python repair.py --apply --compacts  # also rewrite over-budget compacts
  python repair.py --regen-compacts   # dry run including compact regeneration
  python repair.py --apply --regen-compacts  # regenerate over-budget compacts
  python repair.py --dry-run        # explicit dry run

Zero third-party dependencies. Idempotent: a second --apply reports 0 pending changes.
"""

import argparse
import json
import sys
from copy import deepcopy
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

# Reuse the harvester's single implementation of ordering + YAML derivation.
import harvest
import kbtokens

BASE_DIR = Path(__file__).resolve().parent
TAX_JSON = BASE_DIR / "taxonomy.json"
TAX_YAML = BASE_DIR / "taxonomy.yaml"
DB_DIR = BASE_DIR / "database"
RECORDS_DIR = DB_DIR / "records"
INDEX_JSON = DB_DIR / "index.json"

# A mount location inside taxonomy.json: (domain_id, tech_id, category_id).
Mount = tuple[str, str, str]

MANUAL_CAT_ID = "manual_additions"
# Token budget contract (same numbers as tests/test_token_budget.py and verify.py stage 3).
SINGLE_CEILING = 85
MULTI_CEILING = 32
MANUAL_CAT = {
    "name": "Manual Additions",
    "keywords": ["manual", "add", "manual-add", "手工", "补录"],
    "entries": [],
}
# Historical home of manually added cards (kb.py add).
FALLBACK_TECH = ("general_engineering", "sample_stack")
FALLBACK_TECH_META = {
    "name": "Sample Stack",
    "project_source": "sample-app",
    "slug": "demo",
    "prefix": "DEMO",
}
_LOCAL_CFG_PATH = Path(__file__).resolve().parent / "local_projects.json"
if _LOCAL_CFG_PATH.exists():
    try:
        _local_projs = json.loads(_LOCAL_CFG_PATH.read_text(encoding="utf-8")).get("project_configs") or []
        if _local_projs:
            _p0 = _local_projs[0]
            FALLBACK_TECH = (_p0["domain_id"], _p0["tech_id"])
            FALLBACK_TECH_META = {
                "name": _p0["tech_name"],
                "project_source": _p0["project"],
                "slug": _p0["slug"],
                "prefix": _p0["prefix"],
            }
    except Exception:
        pass


# --------------------------------------------------------------------------- io
def load_json(path: Path) -> Any:
    """Parse a UTF-8 JSON file."""
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def dump_json(path: Path, data: Any, indent: int = 2) -> None:
    """Write JSON exactly the way harvest.py does (text mode -> CRLF on Windows,
    no trailing newline). indent=2 matches the on-disk formatting of the live files."""
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=indent)


def record_files() -> dict[str, Any]:
    """id -> parsed record, keyed by file stem (the entry ID)."""
    out = {}
    for p in sorted(RECORDS_DIR.glob("*.json")):
        try:
            out[p.stem] = load_json(p)
        except Exception as exc:  # unreadable record: surfaced as a WARN, never fatal
            print(f"WARN  unreadable record {p.name}: {exc}")
    return out


# ------------------------------------------------------------ taxonomy helpers
def iter_mounts(tax: dict) -> Iterator[tuple[str, str, str, list]]:
    """Yield (dom_id, tech_id, cat_id, entries_list) for every category."""
    for dom_id, dom in tax["domains"].items():
        for tech_id, tech in dom["tech_stacks"].items():
            for cat_id, cat in tech["categories"].items():
                yield dom_id, tech_id, cat_id, cat["entries"]


def mount_map(tax: dict) -> dict[str, list[Mount]]:
    """entry id -> list of mounts where the id appears."""
    mm: dict[str, list[Mount]] = {}
    for dom_id, tech_id, cat_id, entries in iter_mounts(tax):
        for eid in entries:
            mm.setdefault(eid, []).append((dom_id, tech_id, cat_id))
    return mm


def unmount_entry(tax: dict, eid: str, keep: Optional[Mount] = None) -> None:
    """Remove every mount of ``eid``; when ``keep`` is given, that location is spared.

    Shared by the phantom prune (keep=None) and the duplicate dedup (keep=first mount).
    """
    for dom_id, tech_id, cat_id, entries in iter_mounts(tax):
        if keep is not None and (dom_id, tech_id, cat_id) == keep:
            continue
        while eid in entries:
            entries.remove(eid)


def find_tech(tax: dict, tech_id: Optional[str]) -> Optional[tuple[str, str]]:
    """Return (dom_id, tech_id) if the tech id exists anywhere, else None."""
    if not tech_id:
        return None
    for dom_id, dom in tax["domains"].items():
        if tech_id in dom["tech_stacks"]:
            return dom_id, tech_id
    return None


def ensure_fallback_tech(tax: dict, plan: list[str]) -> tuple[str, str]:
    """Make sure the historical manual-add landing tech exists; return its (dom, tech)."""
    dom_id, tech_id = FALLBACK_TECH
    if dom_id not in tax["domains"]:
        tax["domains"][dom_id] = {"name": "AI/ML & LLM Optimization", "tech_stacks": {}}
        plan.append(f"CREATE-TECH {dom_id} (domain)")
    if tech_id not in tax["domains"][dom_id]["tech_stacks"]:
        tax["domains"][dom_id]["tech_stacks"][tech_id] = dict(
            FALLBACK_TECH_META, categories={}
        )
        plan.append(f"CREATE-TECH {dom_id}/{tech_id}")
    return dom_id, tech_id


def resolve_target(tax: dict, rec: dict, plan: list[str]) -> Mount:
    """Pick (dom_id, tech_id, cat_id) for an unmounted record, creating bits as needed."""
    rid = rec["id"]
    rec_dom = rec.get("domain_id")
    rec_tech = rec.get("tech_id")
    rec_cat = rec.get("category_id")

    if rec_dom in tax["domains"] and rec_tech in tax["domains"][rec_dom]["tech_stacks"]:
        dom_id, tech_id = rec_dom, rec_tech
    else:
        hit = find_tech(tax, rec_tech)
        if hit:
            dom_id, tech_id = hit
            plan.append(
                f"REMAPPED {rid}: tech '{rec_tech}' not under domain '{rec_dom}' -> {dom_id}/{tech_id}"
            )
        else:
            dom_id, tech_id = ensure_fallback_tech(tax, plan)
            plan.append(
                f"REMAPPED {rid}: unknown tech '{rec_tech}' -> {dom_id}/{tech_id}/{MANUAL_CAT_ID}"
            )

    cats = tax["domains"][dom_id]["tech_stacks"][tech_id]["categories"]
    if rec_cat in cats:
        return dom_id, tech_id, rec_cat
    if MANUAL_CAT_ID not in cats:
        cats[MANUAL_CAT_ID] = deepcopy(MANUAL_CAT)
        plan.append(f"CREATE-CATEGORY {dom_id}/{tech_id}/{MANUAL_CAT_ID}")
    plan.append(
        f"FALLBACK {rid}: category '{rec_cat}' absent in {dom_id}/{tech_id} -> {MANUAL_CAT_ID}"
    )
    return dom_id, tech_id, MANUAL_CAT_ID


# ------------------------------------------------------------- index builders
def build_index_entry(rec: dict) -> dict[str, Any]:
    """Rebuild one index entry with exactly the field shape harvest.py writes."""
    rid = rec["id"]
    return {
        "title": rec["title"],
        "project": rec["project"],
        "domain": rec["domain"],
        "category": rec["category"],
        "trigger_summary": rec["trigger_conditions"][:50],
        "action_summary": rec["solutions"][:60],
        "verification": rec["verification_commands"][:40],
        "tags": rec["tags"],
        "aliases": rec["aliases"],
        # verbatim from the record: never recomputed
        "compact_single": rec["compact_single"],
        "compact_multi": rec["compact_multi"],
        "record_file": f"database/records/{rid}.json",
    }


# ---------------------------------------------------------------- metadata
# The only record fields this tool is allowed to write.
META_FIELDS = ("domain_id", "domain", "tech_id", "tech", "category_id", "category")


def meta_target(tax: dict, mount: Mount) -> dict[str, str]:
    """The six placement fields a record should carry for its actual mount."""
    dom_id, tech_id, cat_id = mount
    dom = tax["domains"][dom_id]
    tech = dom["tech_stacks"][tech_id]
    cat = tech["categories"][cat_id]
    return {
        "domain_id": dom_id,
        "domain": dom["name"],
        "tech_id": tech_id,
        "tech": tech["name"],
        "category_id": cat_id,
        "category": cat["name"],
    }


def declared_meta(rec: dict) -> dict[str, Any]:
    """The record's currently declared placement fields."""
    return {f: rec.get(f) for f in META_FIELDS}


def fix_compacts(rec: dict, regen: bool) -> tuple[str, str]:
    """Return the repaired (compact_single, compact_multi) for an over-budget record.

    regen=True rebuilds from the record body through harvest's distillers (never from
    the overflowing compact itself); regen=False shrinks the authored wording in place.
    enforce_token_ceiling is applied in both modes as the public-contract safety net.
    """
    if regen:
        s_new = harvest.distill_compact_single(
            rec["id"], rec["title"], rec["trigger_conditions"], rec["solutions"],
            rec["verification_commands"],
        )
        m_new = harvest.distill_compact_multi(
            rec["id"], rec["title"], rec["trigger_conditions"], rec["solutions"],
        )
        # Distillers target slightly tighter budgets; enforce the public contract too.
        s_new = kbtokens.enforce_token_ceiling(s_new, SINGLE_CEILING)
        m_new = kbtokens.enforce_token_ceiling(m_new, MULTI_CEILING)
    else:
        # Shrink in place instead of regenerating: keeps the authored wording, only
        # trims overflow, and enforce_token_ceiling keeps all four sections alive.
        s_new = kbtokens.enforce_token_ceiling(rec["compact_single"], SINGLE_CEILING)
        m_new = kbtokens.enforce_token_ceiling(rec["compact_multi"], MULTI_CEILING)
    return s_new, m_new


# ------------------------------------------------------------------- analysis
def analyze(
    tax: dict,
    index: dict,
    records: dict[str, Any],
    apply_mode: bool,
    compacts: bool = False,
    regen_compacts: bool = False,
) -> tuple[dict, dict, dict[str, Any], list[str], list[str], dict[str, Any]]:
    """Plan repairs on deep copies.

    Returns (new_tax, new_index, new_records, plan, problems, stats). Nothing is
    written here; ``apply_mode`` only labels intent (all writes happen in main).
    """
    new_tax = deepcopy(tax)
    # deep copy: entry dicts are mutated below, so a shallow copy would alias the original
    new_index = deepcopy(index)
    new_records = deepcopy(records)
    plan, problems = [], []

    rec_ids = set(records)
    mounts = mount_map(new_tax)

    orphans = sorted(rec_ids - set(mounts))
    phantoms = sorted(set(mounts) - rec_ids)
    dups = sorted(eid for eid, locs in mounts.items() if len(locs) > 1)

    # --- phantoms: mounted but no record file -> prune the dangling mount
    for eid in phantoms:
        for dom_id, tech_id, cat_id, entries in iter_mounts(new_tax):
            while eid in entries:
                entries.remove(eid)
        plan.append(f"UNMOUNT-PHANTOM {eid} (no record file)")

    # --- duplicates: keep the first mount, drop the rest
    for eid in dups:
        keep = mounts[eid][0]
        for dom_id, tech_id, cat_id, entries in iter_mounts(new_tax):
            if (dom_id, tech_id, cat_id) == keep:
                continue
            while eid in entries:
                entries.remove(eid)
        plan.append(f"DEDUP-MOUNT {eid} keep {keep[0]}/{keep[1]}/{keep[2]}")

    # --- orphans: mount them with the fallback rules
    for eid in orphans:
        rec = records[eid]
        dom_id, tech_id, cat_id = resolve_target(new_tax, rec, plan)
        new_tax["domains"][dom_id]["tech_stacks"][tech_id]["categories"][cat_id]["entries"].append(eid)
        plan.append(f"MOUNT {eid} -> {dom_id}/{tech_id}/{cat_id}")

    # --- natural ordering, reusing harvest's implementation
    harvest.sort_taxonomy_entries(new_tax)

    # --- total_entries = real mounted count
    mounted_after = mount_map(new_tax)
    real_mounted = len(mounted_after)
    if new_tax.get("total_entries") != real_mounted:
        plan.append(f"SET total_entries {new_tax.get('total_entries')} -> {real_mounted}")
        new_tax["total_entries"] = real_mounted

    # --- metadata: re-sync each record's declared placement to its real mount
    meta_skipped = []
    meta_updates = []
    for eid in sorted(new_records):
        locs = mounted_after.get(eid, [])
        if len(locs) != 1:
            meta_skipped.append((eid, f"mounted {len(locs)}x (needs exactly 1)"))
            continue
        target = meta_target(new_tax, locs[0])
        # index mirrors only the two display strings; checked independently of the record
        ent = new_index.get(eid)
        if ent is not None:
            for key in ("domain", "category"):
                if ent.get(key) != target[key]:
                    plan.append(f"META-INDEX {eid}: {key} '{ent.get(key)}' -> '{target[key]}'")
                    ent[key] = target[key]
        current = declared_meta(new_records[eid])
        diff = {f: (current[f], target[f]) for f in META_FIELDS if current[f] != target[f]}
        if not diff:
            continue
        for f, (_, new_val) in diff.items():
            new_records[eid][f] = new_val
        meta_updates.append(eid)
        plan.append(
            f"META {eid}: {current['domain_id']}/{current['tech_id']}/{current['category_id']}"
            f" -> {target['domain_id']}/{target['tech_id']}/{target['category_id']}"
        )

    # --- compacts: report budget violations; shrink them only when asked
    compact_bad = []
    compact_fixed = []
    for eid in sorted(new_records):
        rec = new_records[eid]
        s_now = kbtokens.count_tokens_conservative(rec["compact_single"])
        m_now = kbtokens.count_tokens_conservative(rec["compact_multi"])
        if s_now <= SINGLE_CEILING and m_now <= MULTI_CEILING:
            continue
        compact_bad.append((eid, s_now, m_now))
        if regen_compacts:
            # Rebuild from the record body, never from the overflowing compact itself.
            s_new = harvest.distill_compact_single(
                eid, rec["title"], rec["trigger_conditions"], rec["solutions"],
                rec["verification_commands"],
            )
            m_new = harvest.distill_compact_multi(
                eid, rec["title"], rec["trigger_conditions"], rec["solutions"],
            )
            # Distillers target slightly tighter budgets; enforce the public contract too.
            s_new = kbtokens.enforce_token_ceiling(s_new, SINGLE_CEILING)
            m_new = kbtokens.enforce_token_ceiling(m_new, MULTI_CEILING)
        elif compacts:
            # Shrink in place instead of regenerating: keeps the authored wording, only
            # trims overflow, and enforce_token_ceiling keeps all four sections alive.
            s_new = kbtokens.enforce_token_ceiling(rec["compact_single"], SINGLE_CEILING)
            m_new = kbtokens.enforce_token_ceiling(rec["compact_multi"], MULTI_CEILING)
        else:
            continue
        s_chk = kbtokens.count_tokens_conservative(s_new)
        m_chk = kbtokens.count_tokens_conservative(m_new)
        if s_chk > SINGLE_CEILING or m_chk > MULTI_CEILING:
            problems.append(f"compact {eid} still over budget after shrink ({s_chk}/{m_chk})")
            continue
        if s_new == rec["compact_single"] and m_new == rec["compact_multi"]:
            continue
        rec["compact_single"] = s_new
        rec["compact_multi"] = m_new
        ent = new_index.get(eid)
        if ent is not None:
            ent["compact_single"] = s_new
            ent["compact_multi"] = m_new
        compact_fixed.append(eid)
        plan.append(
            f"COMPACT {eid}: single {s_now}->{s_chk}, multi {m_now}->{m_chk}"
        )

    # --- index <-> records reconciliation
    for eid in sorted(set(new_index) - rec_ids):
        if (RECORDS_DIR / f"{eid}.json").exists():  # defensive: file appeared meanwhile
            problems.append(f"index entry {eid} has no record but file exists")
            continue
        del new_index[eid]
        plan.append(f"INDEX-DELETE {eid} (record file absent)")

    # Rebuild every index entry from its record. The index is a pure derived view:
    # if any field drifts (including hand-written cards), repair restores the record
    # values instead of silently tolerating a stale summary.
    for eid in sorted(rec_ids):
        rebuilt = build_index_entry(new_records[eid])
        if new_index.get(eid) == rebuilt:
            continue
        verb = "INDEX-ADD" if eid not in new_index else "INDEX-SYNC"
        new_index[eid] = rebuilt
        plan.append(f"{verb} {eid} (rebuilt from record)")

    # --- final invariants
    if len(rec_ids) != len(new_index):
        problems.append(f"records({len(rec_ids)}) != index({len(new_index)})")
    if len(rec_ids) != real_mounted:
        problems.append(f"records({len(rec_ids)}) != mounted({real_mounted})")
    if new_tax.get("total_entries") != len(rec_ids):
        problems.append(f"total_entries({new_tax.get('total_entries')}) != records({len(rec_ids)})")
    if len(mounted_after) != sum(len(v) for v in mounted_after.values()):
        problems.append("duplicate mounts remain")
    # Guard: nothing outside META_FIELDS (+ compact fields when --compacts is on) may differ.
    compact_fields = {"compact_single", "compact_multi"}
    allowed = set(META_FIELDS) | (compact_fields if compacts or regen_compacts else set())
    for eid, rec in records.items():
        before = {k: v for k, v in rec.items() if k not in allowed}
        after = {k: v for k, v in new_records[eid].items() if k not in allowed}
        if before != after:
            problems.append(f"record {eid}: body field changed (not allowed)")
        # compact fields may only move for entries we explicitly queued
        for f in ("compact_single", "compact_multi"):
            if rec.get(f) != new_records[eid].get(f) and eid not in compact_fixed:
                problems.append(f"record {eid}: {f} changed without being queued")

    stats = {
        "orphans": orphans,
        "phantoms": phantoms,
        "dups": dups,
        "index_missing": sorted(rec_ids - set(index)),
        "index_extra": sorted(set(index) - rec_ids),
        "total_before": tax.get("total_entries"),
        "meta_updates": meta_updates,
        "meta_skipped": meta_skipped,
        "compact_bad": compact_bad,
        "compact_fixed": compact_fixed,
    }
    return new_tax, new_index, new_records, plan, problems, stats


# -------------------------------------------------------------------- reports
def print_report(tax, index, records, stats, plan, problems):
    mounted = mount_map(tax)
    print("=" * 66)
    print("Data Consistency Repair - report")
    print("=" * 66)

    print(f"[orphans] records with no taxonomy mount: {len(stats['orphans'])}")
    for eid in stats["orphans"]:
        print(f"  WARN {eid}")

    print(f"[phantoms] mounts with no record file: {len(stats['phantoms'])}")
    for eid in stats["phantoms"]:
        print(f"  WARN {eid}")
    if not stats["phantoms"]:
        print("  OK none")

    print(f"[duplicates] entry mounted more than once: {len(stats['dups'])}")
    for eid in stats["dups"]:
        print(f"  WARN {eid}")
    if not stats["dups"]:
        print("  OK none")

    print(f"[metadata] records with placement drift: {len(stats['meta_updates'])}")
    if not stats["meta_updates"]:
        print("  OK none")
    print(f"  skipped: {len(stats['meta_skipped'])}")
    for eid, why in stats["meta_skipped"]:
        print(f"  WARN {eid} skipped ({why})")

    print(f"[compacts] over budget (single>{SINGLE_CEILING} / multi>{MULTI_CEILING}): "
          f"{len(stats['compact_bad'])}, repaired: {len(stats['compact_fixed'])}")
    for eid, s_now, m_now in sorted(stats["compact_bad"], key=lambda x: -x[1])[:10]:
        print(f"  WARN {eid} single={s_now} multi={m_now}")
    if not stats["compact_bad"]:
        print("  OK none")
    elif not stats["compact_fixed"]:
        print("  - dry run: pass --compacts to shrink or --regen-compacts to regenerate them")

    print("[total] entry-count mismatches")
    print(f"  - records files : {len(records)}")
    print(f"  - index entries : {len(index)}")
    print(f"  - mounted       : {sum(len(v) for v in mounted.values())}")
    print(f"  - total_entries : {stats['total_before']}")
    if stats["index_missing"]:
        print(f"  WARN index missing {len(stats['index_missing'])}: {', '.join(stats['index_missing'])}")
    if stats["index_extra"]:
        print(f"  WARN index extra {len(stats['index_extra'])}: {', '.join(stats['index_extra'])}")
    if (len(records) == len(index) == len(mounted)
            and stats["total_before"] == len(records) and not stats["index_missing"]
            and not stats["index_extra"]):
        print("  OK all four agree")

    print(f"[plan] {len(plan)} change(s) pending")
    for line in plan:
        print(f"  - {line}")
    if not plan:
        print("  OK no change / 0 item(s) to repair")

    if problems:
        for p in problems:
            print(f"FAIL {p}")


def print_numbers(tax, index, records):
    mounted = mount_map(tax)
    n_dom = len(tax["domains"])
    n_tech = sum(len(d["tech_stacks"]) for d in tax["domains"].values())
    n_cat = sum(len(t["categories"]) for d in tax["domains"].values()
                for t in d["tech_stacks"].values())
    print("=" * 66)
    print("Final numbers")
    print(f"  records          : {len(records)}")
    print(f"  index entries    : {len(index)}")
    print(f"  mounted          : {sum(len(v) for v in mounted.values())}")
    print(f"  unique mounted    : {len(mounted)}")
    print(f"  total_entries    : {tax['total_entries']}")
    print(f"  domains/tech/cats: {n_dom}/{n_tech}/{n_cat}")
    ok = (len(records) == len(index) == len(mounted) == len(mounted)
          and tax["total_entries"] == len(records))
    print(f"  {'OK all consistent' if ok else 'FAIL inconsistent'}")
    return ok


# ----------------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Repair KB structure & metadata consistency (dry-run by default).",
    )
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--apply", action="store_true", help="write repairs to disk")
    g.add_argument("--dry-run", action="store_true", help="only print the plan (default)")
    ap.add_argument(
        "--compacts",
        action="store_true",
        help=f"also shrink compact_single/compact_multi over budget ({SINGLE_CEILING}/{MULTI_CEILING} tokens)",
    )
    ap.add_argument(
        "--regen-compacts",
        action="store_true",
        help=f"regenerate compact_single/compact_multi over budget from record bodies "
             f"({SINGLE_CEILING}/{MULTI_CEILING} tokens); takes precedence over --compacts",
    )
    args = ap.parse_args(argv)
    apply_mode = args.apply

    for p in (TAX_JSON, INDEX_JSON):
        if not p.exists():
            print(f"FAIL missing required file: {p}")
            return 2

    tax = load_json(TAX_JSON)
    index = load_json(INDEX_JSON)
    records = record_files()

    new_tax, new_index, new_records, plan, problems, stats = analyze(
        tax, index, records, apply_mode, compacts=args.compacts,
        regen_compacts=args.regen_compacts,
    )
    print_report(tax, index, records, stats, plan, problems)

    if problems:
        print("FAIL aborting: post-repair invariants would not hold, nothing written.")
        return 2

    if apply_mode and plan:
        tax_changed = json.dumps(new_tax, ensure_ascii=False, indent=2) != json.dumps(tax, ensure_ascii=False, indent=2)
        index_changed = json.dumps(new_index, ensure_ascii=False, indent=2) != json.dumps(index, ensure_ascii=False, indent=2)
        written = []
        if tax_changed:
            dump_json(TAX_JSON, new_tax, indent=2)
            harvest.write_taxonomy_yaml(new_tax, TAX_YAML)
            written += ["taxonomy.json", "taxonomy.yaml"]
        if index_changed:
            # indent=2 matches the formatting the live index.json is stored with.
            dump_json(INDEX_JSON, new_index, indent=2)
            written.append("database/index.json")
        touched = sorted(set(stats["meta_updates"]) | set(stats["compact_fixed"]))
        for eid in touched:
            dump_json(RECORDS_DIR / f"{eid}.json", new_records[eid], indent=2)
        written.append(f"{len(touched)} record file(s)")
        print("APPLIED " + " / ".join(written))
    elif apply_mode:
        print("APPLY nothing to write (already consistent)")

    print_numbers(new_tax, new_index, new_records)
    return 0


if __name__ == "__main__":
    sys.exit(main())
