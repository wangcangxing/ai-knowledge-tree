#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for desktop.py workbench and kb.py delete/list --categories (sandboxed)."""

import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import desktop
import kb
import viz


class TestDesktopAndLifecycle(unittest.TestCase):
    def setUp(self):
        self._saved_kb = (
            kb.SCRIPT_DIR, kb.INDEX_FILE, kb.RECORDS_DIR,
            kb.TAXONOMY_FILE, kb.TAXONOMY_YAML_FILE,
        )
        self._saved_viz = (
            viz.SCRIPT_DIR, viz.TAXONOMY_FILE, viz.INDEX_FILE,
            viz.RECORDS_DIR, viz.DEFAULT_OUT,
        )
        self._tmp = tempfile.TemporaryDirectory(prefix="aitree_desktop_test_")
        self.tmp_root = Path(self._tmp.name)

    def tearDown(self):
        (kb.SCRIPT_DIR, kb.INDEX_FILE, kb.RECORDS_DIR,
         kb.TAXONOMY_FILE, kb.TAXONOMY_YAML_FILE) = self._saved_kb
        kb._INDEX_CACHE = None
        kb._TAXONOMY_FILTER_CACHE = None
        (viz.SCRIPT_DIR, viz.TAXONOMY_FILE, viz.INDEX_FILE,
         viz.RECORDS_DIR, viz.DEFAULT_OUT) = self._saved_viz
        self._tmp.cleanup()

    def test_create_category_add_edit_delete_lifecycle(self):
        lib = desktop.create_library(self.tmp_root / "lib1")
        self.assertTrue(desktop.library_ready(lib))
        self.assertEqual(desktop.library_stats(lib)["entries"], 0)

        created = desktop.create_category(lib, "general", "net_debug", "Network Debug")
        self.assertEqual(created["category_id"], "net_debug")
        slots = desktop.list_taxonomy_slots(lib)
        self.assertIn("net_debug", [s["category_id"] for s in slots])

        # Add entry into the newly created category
        desktop.add_entry(
            lib, "端口占用导致假结果", "EADDRINUSE 8765", "先停旧进程再测", "netstat 无残留",
            tech="general", category="net_debug", tags="net,port", aliases="EADDRINUSE",
        )
        stats = desktop.library_stats(lib)
        self.assertEqual(stats["entries"], 1)
        self.assertEqual(stats["mounted"], 1)

        # Query & full record
        rows = desktop.list_entries(lib, query="EADDRINUSE")
        self.assertEqual(len(rows), 1)
        cid = rows[0]["id"]
        rec = desktop.get_full_record(lib, cid)
        self.assertEqual(rec["category_id"], "net_debug")
        self.assertEqual(rec["solutions"], "先停旧进程再测")

        # Edit existing entry via force=True
        desktop.add_entry(
            lib, "端口占用导致假结果(v2)", "EADDRINUSE 8765", "taskkill /F", "端口监听归零",
            tech="general", category="net_debug", rid=cid, force=True,
        )
        rec2 = desktop.get_full_record(lib, cid)
        self.assertEqual(rec2["title"], "端口占用导致假结果(v2)")
        self.assertEqual(desktop.library_stats(lib)["entries"], 1)

        # Delete entry atomically
        desktop.delete_entry(lib, cid)
        stats_after = desktop.library_stats(lib)
        self.assertEqual(stats_after["entries"], 0)
        self.assertEqual(stats_after["mounted"], 0)
        self.assertFalse((lib / "database" / "records" / f"{cid}.json").exists())
        self.assertIn("total_entries: 0", (lib / "taxonomy.yaml").read_text(encoding="utf-8"))

    def test_switching_libraries_does_not_overwrite_previous_dashboard(self):
        lib_a = desktop.create_library(self.tmp_root / "lib_a")
        lib_b = desktop.create_library(self.tmp_root / "lib_b")
        dash_a_before = (lib_a / "dashboard.html").read_text(encoding="utf-8")

        desktop.add_entry(lib_b, "仅属于B库的坑点", "ERR_B", "FIX_B", "CHK_B")
        dash_a_after = (lib_a / "dashboard.html").read_text(encoding="utf-8")
        dash_b_after = (lib_b / "dashboard.html").read_text(encoding="utf-8")

        self.assertEqual(dash_a_before, dash_a_after)
        self.assertNotIn("仅属于B库的坑点", dash_a_after)
        self.assertIn("仅属于B库的坑点", dash_b_after)

    def test_invalid_add_raises_runtime_error_not_system_exit(self):
        lib = desktop.create_library(self.tmp_root / "lib_err")
        with self.assertRaises(RuntimeError):
            desktop.add_entry(lib, "标题", "触发", "解法", "验证",
                              tech="nonexistent_tech", category="nope")

    def test_kb_list_categories_flag(self):
        lib = desktop.create_library(self.tmp_root / "lib_list")
        desktop.create_category(lib, "general", "ops", "Ops")
        desktop.configure_kb(lib)
        buf = io.StringIO()
        with redirect_stdout(buf):
            kb.cmd_list(SimpleNamespace(categories=True))
        out = buf.getvalue()
        self.assertIn("tech_id=general", out)
        self.assertIn("ops(0)", out)

    def test_web_api_server_crud_and_security(self):
        import http.client
        import urllib.parse

        lib = desktop.create_library(self.tmp_root / "lib_web")
        srv, url, _state = desktop.start_api_server(lib, port=0)
        parsed = urllib.parse.urlsplit(url)
        try:
            def req(method, path, payload=None, host=None):
                conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=10)
                headers = {"Host": host or f"{parsed.hostname}:{parsed.port}"}
                body = None
                if payload is not None:
                    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    headers["Content-Type"] = "application/json"
                conn.request(method, path, body=body, headers=headers)
                resp = conn.getresponse()
                data = resp.read()
                resp_headers = dict(resp.getheaders())
                conn.close()
                return resp.status, resp_headers, data

            # 1. HTML UI served with security headers
            code, hdrs, raw = req("GET", "/")
            self.assertEqual(code, 200)
            self.assertIn("AI Knowledge Tree", raw.decode("utf-8"))
            self.assertIn("Content-Security-Policy", hdrs)

            # 1b. Embedded live Graph HUD served cleanly without stale typo
            code, _, dash_raw = req("GET", "/dashboard")
            self.assertEqual(code, 200)
            dash_html = dash_raw.decode("utf-8")
            self.assertIn("AI 知识库可视化面板", dash_html)
            self.assertNotIn("知识庑", dash_html)
            self.assertIn("window.KB_DATA", dash_html)

            # 2. DNS rebinding guard rejects foreign Host
            code, _, _ = req("GET", "/api/state", host="evil.example")
            self.assertEqual(code, 403)

            # 3. Create category -> add -> query -> get -> edit -> delete
            code, _, raw = req("POST", "/api/categories", {
                "tech_id": "general", "category_id": "ui_ops", "category_name": "UI Ops",
            })
            self.assertEqual(code, 200)
            code, _, _ = req("POST", "/api/entries", {
                "title": "WebView 接口自检", "trigger": "ERR_WEB", "action": "FIX_WEB",
                "verify": "CHK_WEB", "tech": "general", "category": "ui_ops",
            })
            self.assertEqual(code, 200)
            code, _, raw = req("GET", "/api/entries?q=ERR_WEB")
            self.assertEqual(code, 200)
            rows = json.loads(raw.decode("utf-8"))["entries"]
            self.assertEqual(len(rows), 1)
            cid = rows[0]["id"]

            code, _, raw = req("GET", f"/api/entries/{cid}")
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(raw.decode("utf-8"))["solutions"], "FIX_WEB")

            code, _, _ = req("DELETE", f"/api/entries/{cid}")
            self.assertEqual(code, 200)
            code, _, raw = req("GET", "/api/state")
            self.assertEqual(json.loads(raw.decode("utf-8"))["stats"]["entries"], 0)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_desktop_cli_selftest_subprocess(self):
        proc = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "desktop.py"), "--selftest"],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        self.assertIn("[OK] selftest:", proc.stdout)


if __name__ == "__main__":
    unittest.main()
