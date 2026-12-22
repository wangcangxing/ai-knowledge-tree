#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cross-module regression contracts; every mutation happens in a temp copy."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import harvest
import kbtokens


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def mounts(tax):
    return [eid for d in tax["domains"].values() for t in d["tech_stacks"].values()
            for c in t["categories"].values() for eid in c["entries"]]


def copy_library(dst):
    """Build a minimal, self-contained 3-card fixture library in dst."""
    (dst / "database" / "records").mkdir(parents=True, exist_ok=True)
    tax = {
        "version": "1.0",
        "total_entries": 3,
        "domains": {
            "general_engineering": {
                "name": "General Engineering",
                "tech_stacks": {
                    "sample_stack": {
                        "name": "Sample Stack",
                        "project_source": "sample-app",
                        "slug": "demo",
                        "prefix": "DEMO",
                        "categories": {
                            "general": {
                                "name": "General",
                                "keywords": ["bom", "encoding"],
                                "entries": ["DEMO-1"],
                            },
                            "memory": {
                                "name": "Memory",
                                "keywords": ["oom", "torch"],
                                "entries": ["DEMO-2", "APP-1"],
                            },
                        },
                    }
                },
            }
        },
    }
    (dst / "taxonomy.json").write_text(json.dumps(tax, ensure_ascii=False, indent=2), encoding="utf-8")
    (dst / "taxonomy.yaml").write_text("version: '1.0'\ntotal_entries: 3\n", encoding="utf-8")
    recs = [
        {
            "id": "DEMO-1", "slug": "demo-001", "project": "sample-app",
            "domain": "General Engineering", "domain_id": "general_engineering",
            "tech": "Sample Stack", "tech_id": "sample_stack",
            "category": "General", "category_id": "general",
            "title": "源文件带 UTF-8 BOM",
            "trigger_conditions": "C100 unprintable character 0xEF",
            "solutions": "无 BOM 写入源文件",
            "verification_commands": "检查前 3 字节非 EF BB BF",
            "tags": ["bom", "encoding"],
            "aliases": ["C100", "unprintable", "BOM", "DEMO-1"],
            "compact_single": "[DEMO-1] 源文件带 UTF-8 BOM\n触发: C100 unprintable\n解法: 无 BOM 写入\n验证: 前 3 字节非 EF",
            "compact_multi": "[DEMO-1] 源文件带 UTF-8 BOM: 无 BOM 写入",
        },
        {
            "id": "DEMO-2", "slug": "demo-002", "project": "sample-app",
            "domain": "General Engineering", "domain_id": "general_engineering",
            "tech": "Sample Stack", "tech_id": "sample_stack",
            "category": "Memory", "category_id": "memory",
            "title": "PyTorch GPU OOM",
            "trigger_conditions": "torch CUDA out of memory",
            "solutions": "减小 batch size",
            "verification_commands": "nvidia-smi 显存稳定",
            "tags": ["torch", "oom"],
            "aliases": ["torch", "OOM", "DEMO-2"],
            "compact_single": "[DEMO-2] PyTorch GPU OOM\n触发: torch OOM\n解法: 减小 batch size\n验证: 显存稳定",
            "compact_multi": "[DEMO-2] PyTorch GPU OOM: 减小 batch size",
        },
        {
            "id": "APP-1", "slug": "app-001", "project": "sample-app",
            "domain": "General Engineering", "domain_id": "general_engineering",
            "tech": "Sample Stack", "tech_id": "sample_stack",
            "category": "Memory", "category_id": "memory",
            "title": "内存泄漏排查",
            "trigger_conditions": "heap memory leak",
            "solutions": "释放缓存对象",
            "verification_commands": "内存曲线平稳",
            "tags": ["memory"],
            "aliases": ["leak", "APP-1"],
            "compact_single": "[APP-1] 内存泄漏排查\n触发: heap leak\n解法: 释放缓存\n验证: 内存平稳",
            "compact_multi": "[APP-1] 内存泄漏排查: 释放缓存",
        },
    ]
    index = {}
    for rec in recs:
        (dst / "database" / "records" / f"{rec['id']}.json").write_text(
            json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        index[rec["id"]] = {
            "title": rec["title"], "project": rec["project"],
            "domain": rec["domain"], "category": rec["category"],
            "trigger_summary": rec["trigger_conditions"][:50],
            "action_summary": rec["solutions"][:60],
            "verification": rec["verification_commands"][:40],
            "tags": rec["tags"], "aliases": rec["aliases"],
            "compact_single": rec["compact_single"], "compact_multi": rec["compact_multi"],
            "record_file": f"database/records/{rec['id']}.json",
        }
    (dst / "database" / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    baseline = {
        "version": 1,
        "generated_at": "2026-01-01 00:00:00",
        "generator": "fixture",
        "parser": "harvest.py",
        "source_entries": {"sample-app": 0},
        "taxonomy_shape": {"domains": 1, "tech_stacks": 1, "categories": 2},
    }
    (dst / "baseline.json").write_text(json.dumps(baseline, ensure_ascii=False, indent=2), encoding="utf-8")


def copy_sources(dst):
    target = dst / "sample-app"
    target.mkdir(parents=True, exist_ok=True)
    (target / "pitfall-notes.md").write_text(
        "- **1 源文件带 UTF-8 BOM**: C100 unprintable → **怎么做**：无 BOM 写入\n",
        encoding="utf-8",
    )


def copy_scripts(dst):
    for name in ("kb.py", "harvest.py", "kbtokens.py", "verify.py", "repair.py", "viz.py"):
        shutil.copy2(ROOT / name, dst / name)


def run(script, *args, cwd):
    return subprocess.run([sys.executable, str(script), *map(str, args)], cwd=cwd,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)


class TestKBQueryContracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="kb_contract_fixture_")
        cls._root = Path(cls._tmp.name)
        copy_library(cls._root)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_bare_query_accepts_flag(self):
        proc = run(ROOT / "kb.py", "--root", self._root, "C100", "--top", 1, cwd=ROOT)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("DEMO-1", proc.stdout)

    def test_taxonomy_id_filters(self):
        for flag, value, query, prefix in (("--tech", "sample_stack", "C100", "DEMO-"),
                                           ("--domain", "general_engineering", "torch", "DEMO-")):
            with self.subTest(flag=flag):
                proc = run(ROOT / "kb.py", "--root", self._root, "query", query, "--top", 3, flag, value, "--json", cwd=ROOT)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                rows = json.loads(proc.stdout)
                self.assertTrue(rows)
                self.assertTrue(all(r["id"].startswith(prefix) for r in rows), rows)
    def test_unknown_filter_is_explicit_error(self):
        proc = run(ROOT / "kb.py", "--root", self._root, "query", "C100", "--tech", "missing_tech_xyz", cwd=ROOT)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("missing_tech_xyz", proc.stderr)

    def test_confidence_gate_and_landmarks(self):
        import kb
        orig = kb.TAXONOMY_FILE.parent
        kb.configure_root(self._root)
        try:
            for query in ("zzz", "unknown", "nonexistent_query_xyz_999", "asdfghjkl"):
                with self.subTest(garbage=query):
                    self.assertEqual(kb.search_index(query, top_k=3), [])
            expected = {"C100": "DEMO-1", "torch": "DEMO-2", "unprintable": "DEMO-1"}
            for query, prefix in expected.items():
                with self.subTest(landmark=query):
                    results = kb.search_index(query, top_k=1)
                    self.assertTrue(results, query)
                    self.assertTrue(results[0]["record_file"].split("/")[-1].startswith(prefix), results[0])
        finally:
            kb.configure_root(orig)


class TestKBAtomicRollback(unittest.TestCase):
    def test_replace_failure_restores_old_bytes_and_removes_new_record(self):
        import kb
        with tempfile.TemporaryDirectory(prefix="kb_atomic_") as tmp:
            dst = Path(tmp)
            copy_library(dst)
            paths = {"SCRIPT_DIR": dst, "INDEX_FILE": dst / "database/index.json",
                     "RECORDS_DIR": dst / "database/records", "TAXONOMY_FILE": dst / "taxonomy.json",
                     "TAXONOMY_YAML_FILE": dst / "taxonomy.yaml"}
            targets = [paths["RECORDS_DIR"] / "KB-999999.json", paths["INDEX_FILE"],
                       paths["TAXONOMY_FILE"], paths["TAXONOMY_YAML_FILE"]]
            before = {p: p.read_bytes() if p.exists() else None for p in targets}
            args = type("Args", (), dict(title="原子回滚测试", trigger="触发", action="解法", verify="验证",
                                        id="KB-999999", tech=None, category=None, domain=None,
                                        project="atomic-test", tags="", aliases="", force=False))()
            real_replace = os.replace
            calls = []

            def fail_third(src, target):
                calls.append((src, target))
                if len(calls) == 3:
                    raise OSError("injected replace failure")
                return real_replace(src, target)

            with mock.patch.multiple(kb, **paths), mock.patch.object(kb, "_INDEX_CACHE", None), \
                    mock.patch.object(kb.os, "replace", side_effect=fail_third):
                with self.assertRaises(SystemExit) as raised:
                    kb.cmd_add(args)
                self.assertNotEqual(raised.exception.code, 0)
            self.assertGreaterEqual(len(calls), 3)
            for path, old in before.items():
                if old is None:
                    self.assertFalse(path.exists(), str(path))
                else:
                    self.assertEqual(path.read_bytes(), old, str(path))
            self.assertEqual(list(paths["RECORDS_DIR"].glob("*.tmp")), [])


class TestHarvestNonDestructive(unittest.TestCase):
    def test_rebuild_preserves_records_and_is_idempotent(self):
        with tempfile.TemporaryDirectory(prefix="harvest_contract_") as tmp:
            tmp = Path(tmp)
            out, base = tmp / "out", tmp / "sources"
            out.mkdir()
            copy_library(out)
            copy_scripts(out)
            copy_sources(base)
            preserved_path = out / "database/records/KB-999999.json"
            preserved = read_json(out / "database/records/DEMO-1.json")
            preserved["id"] = "KB-999999"
            preserved["title"] = "Preserved sentinel"
            preserved_path.write_text(json.dumps(preserved, ensure_ascii=False, indent=2), encoding="utf-8")
            preserved_md5 = hashlib.md5(preserved_path.read_bytes()).hexdigest()
            before = len(list((out / "database/records").glob("*.json")))
            first = run(out / "harvest.py", "--base-dir", base, "--out-dir", out, cwd=out)
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            self.assertEqual(hashlib.md5(preserved_path.read_bytes()).hexdigest(), preserved_md5)
            idx = read_json(out / "database/index.json")
            tax = read_json(out / "taxonomy.json")
            mounted = mounts(tax)
            self.assertGreaterEqual(len(idx), before)
            self.assertEqual(len(idx), len(mounted))
            self.assertEqual(tax["total_entries"], len(idx))
            snapshot = {str(p.relative_to(out)): hashlib.md5(p.read_bytes()).hexdigest()
                        for p in out.rglob("*.json")}
            second = run(out / "harvest.py", "--base-dir", base, "--out-dir", out, cwd=out)
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            after = {str(p.relative_to(out)): hashlib.md5(p.read_bytes()).hexdigest()
                     for p in out.rglob("*.json")}
            self.assertEqual(snapshot, after)
            dry = run(out / "harvest.py", "--base-dir", base, "--out-dir", out, "--dry-run", cwd=out)
            self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)


class TestVerifyContracts(unittest.TestCase):
    def make_copy(self, tmp):
        dst = Path(tmp) / "repo"
        dst.mkdir()
        copy_library(dst)
        copy_scripts(dst)
        return dst

    def assert_stage2_fails(self, repo, needle):
        proc = run(repo / "verify.py", "--stage", 2, cwd=repo)
        self.assertNotEqual(proc.returncode, 0, proc.stdout)
        self.assertIn(needle, proc.stdout)

    def test_orphan_phantom_duplicate_and_metadata_drift(self):
        for kind, needle in (("orphan", "未挂载"), ("phantom", "幽灵挂载"),
                             ("duplicate", "重复挂载"), ("metadata", "元数据引用完整性")):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory(prefix="verify_stage2_") as tmp:
                repo = self.make_copy(tmp)
                tax_path = repo / "taxonomy.json"
                tax = read_json(tax_path)
                entries = mounts(tax)
                if kind == "orphan":
                    cat = next(iter(next(iter(next(iter(tax["domains"].values()))["tech_stacks"].values()))["categories"].values()))
                    cat["entries"].remove(entries[0])
                elif kind == "phantom":
                    cat = next(iter(next(iter(next(iter(tax["domains"].values()))["tech_stacks"].values()))["categories"].values()))
                    cat["entries"].append("PHANTOM-999999")
                elif kind == "duplicate":
                    cat = next(iter(next(iter(next(iter(tax["domains"].values()))["tech_stacks"].values()))["categories"].values()))
                    cat["entries"].append(entries[0])
                else:
                    record_path = repo / "database/records" / (entries[0] + ".json")
                    record = read_json(record_path)
                    record["domain_id"] = "missing_domain_xyz"
                    record_path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
                tax_path.write_text(json.dumps(tax, ensure_ascii=False), encoding="utf-8")
                self.assert_stage2_fails(repo, needle)

    def test_metadata_must_match_actual_mount_even_when_category_exists(self):
        """Strong contract: a valid-but-wrong category is declared -> actual drift."""
        with tempfile.TemporaryDirectory(prefix="verify_declared_mount_") as tmp:
            repo = self.make_copy(tmp)
            tax_path = repo / "taxonomy.json"
            tax = read_json(tax_path)
            actual = None
            wrong = None
            for tech in next(iter(tax["domains"].values()))["tech_stacks"].values():
                cats = tech["categories"]
                if "DEMO-1" in {eid for cat in cats.values() for eid in cat["entries"]}:
                    for cat_id, cat in cats.items():
                        if "DEMO-1" in cat["entries"]:
                            actual = cat_id
                        elif cat["entries"]:
                            wrong = cat_id
                    if actual and wrong:
                        break
            self.assertIsNotNone(actual, "fixture lost DEMO-1 mount")
            self.assertIsNotNone(wrong, "fixture needs a sibling category")
            record_path = repo / "database/records/DEMO-1.json"
            record = read_json(record_path)
            self.assertEqual(record["category_id"], actual)
            record["category_id"] = wrong
            record_path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
            proc = run(repo / "verify.py", "--stage", 2, cwd=repo)
            self.assertNotEqual(proc.returncode, 0, proc.stdout)
            self.assertIn("declared", proc.stdout)
            self.assertIn("actual", proc.stdout)
            self.assertIn(actual, proc.stdout)
            self.assertIn(wrong, proc.stdout)

    def test_record_filename_must_match_canonical_id(self):
        with tempfile.TemporaryDirectory(prefix="verify_filename_") as tmp:
            repo = self.make_copy(tmp)
            source = repo / "database/records/DEMO-1.json"
            target = repo / "database/records/DEMO-999.json"
            source.rename(target)
            self.assert_stage2_fails(repo, "文件名与 canonical ID 不一致")

    def test_index_must_mirror_record_fields(self):
        with tempfile.TemporaryDirectory(prefix="verify_index_mirror_") as tmp:
            repo = self.make_copy(tmp)
            index_path = repo / "database/index.json"
            index = read_json(index_path)
            index["DEMO-1"]["compact_single"] = "DRIFTED"
            index["DEMO-1"]["trigger_summary"] = "DRIFTED"
            index_path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
            self.assert_stage2_fails(repo, "INDEX-MIRROR")

    def test_update_baseline_and_source_drift(self):
        with tempfile.TemporaryDirectory(prefix="verify_baseline_") as tmp:
            tmp = Path(tmp)
            repo = tmp / "repo"
            repo.mkdir()
            copy_library(repo)
            copy_scripts(repo)
            copy_sources(tmp)
            (repo / "baseline.json").unlink()
            update = run(repo / "verify.py", "--update-baseline", cwd=repo)
            self.assertEqual(update.returncode, 0, update.stdout + update.stderr)
            self.assertIn("source_entries", read_json(repo / "baseline.json"))
            proc = run(repo / "verify.py", "--stage", 1, cwd=repo)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class TestRepairRegen(unittest.TestCase):
    def test_regen_compacts_within_budget_and_idempotent(self):
        help_proc = run(ROOT / "repair.py", "--help", cwd=ROOT)
        if "--regen-compacts" not in help_proc.stdout:
            self.skipTest("repair --regen-compacts not landed yet")
        with tempfile.TemporaryDirectory(prefix="repair_regen_") as tmp:
            dst = Path(tmp)
            copy_library(dst)
            copy_scripts(dst)
            rec_path = dst / "database/records/DEMO-1.json"
            record = read_json(rec_path)
            record["compact_single"] = "超长内容" * 200
            record["compact_multi"] = "overflow " * 200
            rec_path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
            body = {k: v for k, v in record.items() if k not in ("compact_single", "compact_multi")}
            proc = run(dst / "repair.py", "--apply", "--regen-compacts", cwd=dst)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            fixed = read_json(rec_path)
            self.assertLessEqual(kbtokens.count_tokens_conservative(fixed["compact_single"]), 85)
            self.assertLessEqual(kbtokens.count_tokens_conservative(fixed["compact_multi"]), 32)
            self.assertEqual(body, {k: v for k, v in fixed.items() if k not in ("compact_single", "compact_multi")})
            snapshot = rec_path.read_bytes()
            again = run(dst / "repair.py", "--apply", "--regen-compacts", cwd=dst)
            self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
            self.assertEqual(snapshot, rec_path.read_bytes())


if __name__ == "__main__":
    unittest.main()
