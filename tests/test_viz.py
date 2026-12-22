#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for viz.py - single-file HTML visualization panel generator.

Every expected number here is recomputed independently from the raw data sources
(taxonomy.json / database/index.json / database/records/*.json) inside this test,
so the test does not bake in a snapshot that goes stale when entries are added,
and does not trust viz.py's own arithmetic.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from http.server import ThreadingHTTPServer
from pathlib import Path

_REAL_PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROJECT_ROOT = _REAL_PROJECT_ROOT
VIZ = PROJECT_ROOT / "viz.py"
_TEMP_DEMO_DIR = None


def setUpModule():
    global PROJECT_ROOT, VIZ, _TEMP_DEMO_DIR
    if (PROJECT_ROOT / "taxonomy.json").exists():
        return
    tmp = Path(tempfile.mkdtemp(prefix="viz_demo_root_"))
    _TEMP_DEMO_DIR = tmp
    for fname in ("viz.py", "kbtokens.py"):
        src = _REAL_PROJECT_ROOT / fname
        if src.exists():
            shutil.copy2(src, tmp / fname)
    subprocess.run(
        [sys.executable, str(_REAL_PROJECT_ROOT / "kb.py"), "--root", str(tmp), "demo"],
        cwd=str(_REAL_PROJECT_ROOT),
        check=True,
        capture_output=True,
        text=True,
    )
    # Ensure at least one CJK project name exists so test_cjk_text_survives_roundtrip exercises real CJK roundtrip
    idx_path = tmp / "database" / "index.json"
    idx_data = json.loads(idx_path.read_text(encoding="utf-8"))
    if "DEMO-1" in idx_data:
        idx_data["DEMO-1"]["project"] = "示例项目"
        idx_path.write_text(json.dumps(idx_data, ensure_ascii=False, indent=2), encoding="utf-8")
    rec_path = tmp / "database" / "records" / "DEMO-1.json"
    if rec_path.exists():
        rec_data = json.loads(rec_path.read_text(encoding="utf-8"))
        rec_data["project"] = "示例项目"
        rec_path.write_text(json.dumps(rec_data, ensure_ascii=False, indent=2), encoding="utf-8")
    PROJECT_ROOT = tmp
    VIZ = tmp / "viz.py"
    if "viz" in sys.modules:
        v = sys.modules["viz"]
        v.SCRIPT_DIR = tmp
        v.TAXONOMY_FILE = tmp / "taxonomy.json"
        v.INDEX_FILE = tmp / "database" / "index.json"
        v.RECORDS_DIR = tmp / "database" / "records"


def tearDownModule():
    global PROJECT_ROOT, VIZ, _TEMP_DEMO_DIR
    if _TEMP_DEMO_DIR is not None:
        shutil.rmtree(_TEMP_DEMO_DIR, ignore_errors=True)
        _TEMP_DEMO_DIR = None
        PROJECT_ROOT = _REAL_PROJECT_ROOT
        VIZ = PROJECT_ROOT / "viz.py"
        if "viz" in sys.modules:
            v = sys.modules["viz"]
            v.SCRIPT_DIR = _REAL_PROJECT_ROOT
            v.TAXONOMY_FILE = _REAL_PROJECT_ROOT / "taxonomy.json"
            v.INDEX_FILE = _REAL_PROJECT_ROOT / "database" / "index.json"
            v.RECORDS_DIR = _REAL_PROJECT_ROOT / "database" / "records"

# Windows console is GBK: keep every printed assertion message ASCII-only.


def _load_raw():
    tax = json.loads((PROJECT_ROOT / "taxonomy.json").read_text(encoding="utf-8"))
    idx = json.loads((PROJECT_ROOT / "database" / "index.json").read_text(encoding="utf-8"))
    return tax, idx


def _mounted_ids(tax):
    out = []
    for dom in tax["domains"].values():
        for tech in dom["tech_stacks"].values():
            for cat in tech["categories"].values():
                out.extend(cat["entries"])
    return out


def _counts(tax, idx):
    doms = tax["domains"]
    return {
        "total_entries": len(idx),
        "domains": len(doms),
        "tech_stacks": sum(len(d["tech_stacks"]) for d in doms.values()),
        "categories": sum(len(t["categories"]) for d in doms.values() for t in d["tech_stacks"].values()),
        "mounted": len(set(_mounted_ids(tax))),
        "orphans": len(set(idx) - set(_mounted_ids(tax))),
        "orphan_ids": sorted(set(idx) - set(_mounted_ids(tax))),
        "superseded": sum(1 for v in idx.values() if "superseded" in (v.get("tags") or [])),
        "projects": len({v.get("project") for v in idx.values()}),
    }


def _run(args, cwd=None):
    return subprocess.run([sys.executable, str(VIZ)] + args, cwd=cwd or str(PROJECT_ROOT),
                          capture_output=True, text=True, encoding="utf-8", errors="replace")


def _extract_kb_data(html):
    """Pull the inlined window.KB_DATA object literal back out of the HTML."""
    marker = re.search(r"window\.KB_DATA\s*=\s*", html)
    if not marker:
        return None
    start = marker.end()
    depth, in_str, esc, end = 0, False, False, -1
    for i in range(start, len(html)):
        ch = html[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    if end < 0:
        return None
    return json.loads(html[start:end])


EXTERNAL_PATTERNS = [
    r"<script[^>]+\ssrc\s*=",
    r"<link[^>]+stylesheet",
    r"@import\s",
    r"url\(\s*['\"]?https?:",
    r"fetch\s*\(",
    r"XMLHttpRequest",
    r"new\s+Worker\s*\(",
]


@unittest.skipUnless(VIZ.exists(), "viz.py not present yet")
class TestVizStatsContract(unittest.TestCase):
    """CLI contract: --stats emits single-line JSON with the agreed keys."""

    @classmethod
    def setUpClass(cls):
        cls.tax, cls.idx = _load_raw()
        cls.expected = _counts(cls.tax, cls.idx)
        proc = _run(["--stats"])
        cls.proc = proc
        cls.payload = None
        if proc.returncode == 0:
            cls.payload = json.loads(proc.stdout.strip().splitlines()[-1])

    def test_stats_exit_zero_and_single_line_json(self):
        self.assertEqual(self.proc.returncode, 0, "stats failed: %s" % self.proc.stderr[:300])
        self.assertIsNotNone(self.payload, "stats stdout is not parseable JSON")

    def test_stats_required_keys_present(self):
        for key in ("total_entries", "records_files", "domains", "tech_stacks", "categories",
                    "mounted", "orphans", "orphan_ids", "superseded", "projects",
                    "out_size_bytes", "external_refs"):
            self.assertIn(key, self.payload, "missing stats key: %s" % key)

    def test_stats_numbers_match_raw_data(self):
        for key in ("total_entries", "domains", "tech_stacks", "categories", "mounted",
                    "orphans", "superseded", "projects"):
            self.assertEqual(self.payload[key], self.expected[key],
                             "stats.%s expected %s got %s" % (key, self.expected[key], self.payload[key]))

    def test_stats_orphan_ids_sorted_and_correct(self):
        self.assertEqual(self.payload["orphan_ids"], self.expected["orphan_ids"])

    def test_stats_records_files_matches_disk(self):
        n = len(list((PROJECT_ROOT / "database" / "records").glob("*.json")))
        self.assertEqual(self.payload["records_files"], n)

    def test_stats_reports_no_output_when_not_generated(self):
        self.assertEqual(self.payload["out_size_bytes"], 0)


@unittest.skipUnless(VIZ.exists(), "viz.py not present yet")
class TestVizHtmlGeneration(unittest.TestCase):
    """Generation into a temp dir only; never touches the committed dashboard.html."""

    @classmethod
    def setUpClass(cls):
        cls.tax, cls.idx = _load_raw()
        cls.expected = _counts(cls.tax, cls.idx)
        cls.tmp = tempfile.mkdtemp(prefix="viz_test_")
        cls.out = os.path.join(cls.tmp, "dash.html")
        cls.proc = _run(["--out", cls.out])
        cls.html = ""
        if cls.proc.returncode == 0 and os.path.exists(cls.out):
            cls.html = Path(cls.out).read_text(encoding="utf-8")
        cls.data = _extract_kb_data(cls.html) if cls.html else None

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_generates_file_and_reports_ok(self):
        self.assertEqual(self.proc.returncode, 0, "generate failed: %s" % self.proc.stderr[:400])
        self.assertIn("OK", self.proc.stdout, "stdout lacks ASCII OK summary")
        self.assertGreater(os.path.getsize(self.out), 10_000, "html suspiciously small")

    def test_no_external_resource_references(self):
        for pat in EXTERNAL_PATTERNS:
            self.assertIsNone(re.search(pat, self.html, re.I), "external ref matched: %s" % pat)

    def test_inlined_kb_data_matches_raw_counts(self):
        self.assertIsNotNone(self.data, "window.KB_DATA missing or not valid JSON")
        meta = self.data["meta"]
        for key in ("total_entries", "domains", "tech_stacks", "categories", "mounted",
                    "orphans", "superseded", "projects"):
            self.assertEqual(meta[key], self.expected[key], "meta.%s mismatch for %s" % (key, meta[key]))

    def test_kb_data_covers_every_index_entry(self):
        self.assertEqual(set(self.data["entries"].keys()), set(self.idx.keys()),
                         "entries set must equal index.json key set")

    def test_details_populated_for_sample_ids(self):
        allowed = {"id", "trigger_conditions", "anti_patterns", "solutions", "verification_commands"}
        sample = sorted(self.idx)[:5]
        self.assertEqual(len(self.data["entries"]), len(self.idx), "entries must be deduplicated")
        for sid in sample:
            self.assertIn(sid, self.data["details"], "detail missing for %s" % sid)
            self.assertTrue(self.data["entries"][sid].get("title"), "empty title for %s" % sid)
            self.assertEqual(set(self.data["details"][sid]) - allowed, set())
            self.assertNotIn("raw", self.data["details"][sid])

    def test_tree_shape_and_entry_membership(self):
        tree = self.data["tree"]
        self.assertEqual(len(tree), self.expected["domains"])
        self.assertEqual(
            sum(len(t["categories"]) for d in tree for t in d["techs"]),
            self.expected["categories"])
        mounted_in_tree = {e["id"] for d in tree for t in d["techs"] for c in t["categories"] for e in c["entries"]}
        self.assertEqual(len(mounted_in_tree), self.expected["mounted"])
        self.assertTrue(mounted_in_tree.issubset(set(self.idx.keys())),
                        "tree references ids absent from index.json")

    def test_orphans_listed_with_titles(self):
        orphans = self.data["orphans"]
        self.assertEqual(sorted(o["id"] for o in orphans), self.expected["orphan_ids"])
        for o in orphans:
            self.assertTrue(o.get("title"), "orphan without title: %s" % o.get("id"))

    def test_distribution_counts_sum_to_total(self):
        self.assertEqual(sum(self.data["project_counts"].values()), self.expected["total_entries"])
        self.assertEqual(sum(self.data["domain_counts"].values()), self.expected["total_entries"])

    def test_deterministic_mode_is_reproducible(self):
        a = os.path.join(self.tmp, "det_a.html")
        b = os.path.join(self.tmp, "det_b.html")
        for p in (a, b):
            r = _run(["--deterministic", "--out", p])
            self.assertEqual(r.returncode, 0, r.stderr[:300])
        self.assertEqual(Path(a).read_text(encoding="utf-8"), Path(b).read_text(encoding="utf-8"),
                         "deterministic output differs between runs")
        det = _extract_kb_data(Path(a).read_text(encoding="utf-8"))
        self.assertIsNotNone(det, "KB_DATA unreadable in deterministic output")
        self.assertEqual(det["meta"].get("generated_at"), "deterministic",
                         "generated_at must be the fixed sentinel in deterministic mode")

    def test_inlined_data_cannot_break_out_of_script_tag(self):
        """Titles contain '</...>' text, so the inlined JSON literal must not carry a raw closing tag."""
        marker = re.search(r"window\.KB_DATA\s*=\s*", self.html)
        self.assertIsNotNone(marker, "KB_DATA assignment not found")
        literal = self.html[marker.end():]
        depth, in_str, esc, end = 0, False, False, -1
        for i, ch in enumerate(literal):
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        self.assertGreater(end, 0, "KB_DATA object literal never closed")
        body = literal[:end]
        self.assertNotIn("</script", body, "raw closing script tag inside inlined data")
        self.assertNotIn("<!--", body, "raw comment opener inside inlined data")
        # The premise must be real: some titles genuinely contain '<' or '/'.
        bracketed = sum(1 for v in self.idx.values()
                        if "<" in (v.get("title") or "") or "/" in (v.get("title") or ""))
        self.assertGreater(bracketed, 0, "test lost its premise: no angle-bracket titles in data")

    def test_cjk_text_survives_roundtrip(self):
        """Data is embedded with ensure_ascii=False: a Chinese project name must be present."""
        projects = {v.get("project") or "" for v in self.idx.values()}
        with_cjk = sorted(p for p in projects if re.search(r"[\u4e00-\u9fff]", p))
        self.assertTrue(with_cjk, "no CJK project name in data to check")
        self.assertIn(with_cjk[0], self.html, "CJK project name lost from inlined data")


@unittest.skipUnless(VIZ.exists(), "viz.py not present yet")
class TestVizEdgeCases(unittest.TestCase):
    def test_runs_from_foreign_cwd(self):
        """Paths must derive from SCRIPT_DIR, not CWD (harvest/kb convention)."""
        tmp = tempfile.mkdtemp(prefix="viz_cwd_")
        try:
            out = os.path.join(tmp, "x.html")
            r = _run(["--out", out], cwd=tmp)
            self.assertEqual(r.returncode, 0, "failed when CWD != project root: %s" % r.stderr[:300])
            self.assertTrue(os.path.exists(out))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_missing_data_exits_nonzero(self):
        tmp = tempfile.mkdtemp(prefix="viz_missing_")
        try:
            empty = os.path.join(tmp, "viz.py")
            shutil.copyfile(VIZ, empty)
            r = subprocess.run([sys.executable, empty], cwd=tmp, capture_output=True,
                               text=True, encoding="utf-8", errors="replace")
            self.assertNotEqual(r.returncode, 0, "should fail when taxonomy.json is absent")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_stdout_is_gbk_safe(self):
        """No decorative symbols that GBK consoles cannot encode."""
        r = _run(["--stats"])
        self.assertEqual(r.returncode, 0, r.stderr[:300])
        bad = [c for c in r.stdout if c in "✓✗→❌✅"]
        self.assertEqual(bad, [], "stdout contains GBK-hostile symbols")

    def test_count_external_refs_catches_unquoted_srcset_candidates(self):
        sys.path.insert(0, str(PROJECT_ROOT))
        import viz
        for html, expected in (
            ('<img srcset="a.png 1x, //evil.test/x.png 2x">', 1),
            ('<img srcset=a.png 1x, //evil.test/x.png 2x>', 1),
            ('<img srcset=//evil.test/x.png>', 1),
            ('<img srcset="a.png 1x, b.png 2x">', 0),
            ('<img srcset=a.png 1x, b.png 2x>', 0),
            ('<div data-x="//not-a-resource">', 0),
        ):
            with self.subTest(html=html):
                self.assertEqual(viz.count_external_refs(html), expected)


@unittest.skipUnless(VIZ.exists(), "viz.py not present yet")
class TestVizLiveServer(unittest.TestCase):
    """--serve: every request re-renders; fingerprint catches ANY record change.

    Regression guard for the real bug found 2026-11-30: a fingerprint built from
    only the newest record mtime misses edits to older cards.
    """

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(PROJECT_ROOT))
        import viz
        cls.viz = viz

    def test_serve_flags_registered(self):
        proc = _run(["--help"])
        self.assertEqual(proc.returncode, 0)
        for flag in ("--serve", "--port", "--host"):
            self.assertIn(flag, proc.stdout)

    def test_fingerprint_changes_when_an_old_record_is_touched(self):
        """Core regression: touching a NON-newest card must change the fingerprint."""
        viz = self.viz
        from unittest import mock
        with tempfile.TemporaryDirectory(prefix="viz_fingerprint_") as tmp:
            records = Path(tmp) / "records"
            records.mkdir()
            sources = sorted((PROJECT_ROOT / "database" / "records").glob("*.json"))[:2]
            self.assertEqual(len(sources), 2)
            for source in sources:
                shutil.copy2(source, records / source.name)
            recs = sorted(records.glob("*.json"))
            newest = max(recs, key=lambda p: p.stat().st_mtime_ns)
            old = next(p for p in recs if p != newest)
            with mock.patch.object(viz, "RECORDS_DIR", records):
                before = viz.data_fingerprint()
                st = old.stat()
                os.utime(old, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
                self.assertNotEqual(viz.data_fingerprint(), before,
                                    "fingerprint must change when an old card is touched")
                os.utime(old, ns=(st.st_atime_ns, st.st_mtime_ns))
                self.assertEqual(viz.data_fingerprint(), before, "fingerprint must restore")

    def test_render_live_page_includes_poll_script_and_no_external_refs(self):
        viz = self.viz
        body, fp = viz.render_live_page()
        text = body.decode("utf-8")
        self.assertIn("/__stamp", text, "live page must embed the auto-reload poll")
        self.assertIn("window.KB_DATA", text)
        # The ONLY fetch( in a live page must be the same-origin /__stamp poll.
        # Strip the injected poll block, then the static body must have zero refs.
        static = text.split(viz.LIVE_RELOAD_JS)[0] + text.split(viz.LIVE_RELOAD_JS)[-1]
        self.assertEqual(viz.count_external_refs(static), 0,
                         "static body must remain free of external resources")
        # Poll uses a same-origin relative URL, never an http(s) resource.
        self.assertIn("fetch('/__stamp'", viz.LIVE_RELOAD_JS)
        self.assertNotIn("http://", viz.LIVE_RELOAD_JS)
        self.assertNotIn("https://", viz.LIVE_RELOAD_JS)
        self.assertTrue(fp)

    def test_serve_endpoints_on_ephemeral_port(self):
        """Real HTTP: / re-renders and /__stamp returns the fingerprint."""
        import threading
        import urllib.request as _url
        viz = self.viz
        handler = viz.make_serve_handler()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            base = "http://127.0.0.1:%d" % port
            stamp = _url.urlopen(base + "/__stamp", timeout=5).read().decode()
            self.assertTrue(stamp)
            r = _url.urlopen(base + "/", timeout=15)
            html = r.read().decode("utf-8")
            self.assertEqual(r.headers.get("Cache-Control"), "no-store, must-revalidate")
            self.assertEqual(r.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(r.headers.get("Referrer-Policy"), "no-referrer")
            self.assertIn("default-src 'none'", r.headers.get("Content-Security-Policy", ""))
            self.assertIn("connect-src 'self'", r.headers.get("Content-Security-Policy", ""))
            self.assertIsNone(r.headers.get("Access-Control-Allow-Origin"))
            self.assertIn("window.KB_DATA", html)
            self.assertIn("/__stamp", html)
            try:
                _url.urlopen(base + "/nope", timeout=5)
                self.fail("unknown path should return 404")
            except urllib.error.HTTPError as e:
                self.assertEqual(e.code, 404)
                self.assertEqual(e.headers.get("X-Content-Type-Options"), "nosniff")
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=5)

    def test_serve_rejects_foreign_host_with_security_headers(self):
        """DNS rebinding guard: foreign Host gets 403, no ACAO, with security headers."""
        import threading
        import urllib.request as _url
        viz = self.viz
        srv = ThreadingHTTPServer(("127.0.0.1", 0), viz.make_serve_handler())
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            req = _url.Request("http://127.0.0.1:%d/" % port, headers={"Host": "evil.test"})
            with self.assertRaises(urllib.error.HTTPError) as caught:
                _url.urlopen(req, timeout=5)
            self.assertEqual(caught.exception.code, 403)
            self.assertEqual(caught.exception.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertIsNone(caught.exception.headers.get("Access-Control-Allow-Origin"))
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
