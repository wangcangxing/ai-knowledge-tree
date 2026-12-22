#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for mcp_server.py (stdio + Streamable HTTP), kb.py --root, and desktop.py cli/mcp forwarding."""

import http.client
import json
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import desktop
import kb
import mcp_server


class TestMCPAndCLI(unittest.TestCase):
    def setUp(self):
        self._saved_kb = (
            kb.SCRIPT_DIR, kb.INDEX_FILE, kb.RECORDS_DIR,
            kb.TAXONOMY_FILE, kb.TAXONOMY_YAML_FILE,
        )
        self._tmp = tempfile.TemporaryDirectory(prefix="aitree_mcp_test_")
        self.tmp_root = Path(self._tmp.name)

    def tearDown(self):
        kb.configure_root(self._saved_kb[0])
        self._tmp.cleanup()

    def test_stdio_mcp_subprocess_full_lifecycle(self):
        lib = self.tmp_root / "stdio_kb"
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-03-26", "clientInfo": {"name": "test", "version": "1.0"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "kb_create_category",
                        "arguments": {"tech_id": "general", "category_id": "mcp_ops", "category_name": "MCP Ops"}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "kb_add",
                        "arguments": {"title": "MCP stdio 写入验证", "trigger": "ERR_STDIO_99",
                                      "action": "FIX_STDIO", "verify": "CHK_STDIO",
                                      "tech": "general", "category": "mcp_ops"}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
             "params": {"name": "kb_query", "arguments": {"query": "MCP stdio 写入验证", "top": 1}}},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call",
             "params": {"name": "kb_get", "arguments": {"id": "KB-1", "full": True}}},
            {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
             "params": {"name": "kb_delete", "arguments": {"id": "KB-1"}}},
        ]
        stdin_payload = "\n".join(json.dumps(m, ensure_ascii=False) for m in msgs) + "\n"
        proc = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "mcp_server.py"), "--root", str(lib)],
            cwd=str(PROJECT_ROOT),
            input=stdin_payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        lines = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
        # Notification produces no response, so 7 requests -> 7 responses
        self.assertEqual(len(lines), 7)
        by_id = {item["id"]: item for item in lines}

        self.assertEqual(by_id[1]["result"]["protocolVersion"], "2025-03-26")
        tool_names = {t["name"] for t in by_id[2]["result"]["tools"]}
        self.assertTrue({"kb_query", "kb_get", "kb_list", "kb_add", "kb_delete", "kb_create_category"} <= tool_names)
        self.assertFalse(by_id[3]["result"]["isError"])
        self.assertFalse(by_id[4]["result"]["isError"])
        self.assertIn("MCP stdio 写入验证", by_id[5]["result"]["content"][0]["text"])
        full_card = json.loads(by_id[6]["result"]["content"][0]["text"])
        self.assertEqual(full_card["solutions"], "FIX_STDIO")
        self.assertFalse(by_id[7]["result"]["isError"])

    def test_streamable_http_mcp_and_security(self):
        lib = desktop.create_library(self.tmp_root / "http_kb", build_dashboard=False)
        srv, url = mcp_server.start_http_server(lambda: lib, port=0)
        parsed = urllib.parse.urlsplit(url)
        try:
            def post_mcp(payload, host=None, sid=None):
                conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=10)
                headers = {
                    "Host": host or f"{parsed.hostname}:{parsed.port}",
                    "Content-Type": "application/json",
                }
                if sid:
                    headers["Mcp-Session-Id"] = sid
                conn.request("POST", "/mcp", body=json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers=headers)
                resp = conn.getresponse()
                body = resp.read()
                hdrs = dict(resp.getheaders())
                conn.close()
                return resp.status, hdrs, body

            # Foreign Host blocked (DNS rebinding guard)
            code, _, _ = post_mcp({"jsonrpc": "2.0", "id": 1, "method": "ping"}, host="evil.example")
            self.assertEqual(code, 403)

            # Initialize returns Mcp-Session-Id
            code, hdrs, raw = post_mcp({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}})
            self.assertEqual(code, 200)
            sid = hdrs.get("Mcp-Session-Id")
            self.assertTrue(sid)

            # Notification returns 202
            code, _, _ = post_mcp({"jsonrpc": "2.0", "method": "notifications/initialized"}, sid=sid)
            self.assertEqual(code, 202)

            # Add + query via HTTP MCP
            code, _, raw = post_mcp({
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": "kb_add", "arguments": {"title": "HTTP MCP 坑点", "trigger": "ERR_HTTP_42", "action": "FIX_HTTP", "verify": "CHK_HTTP", "tech": "general", "category": "general"}},
            }, sid=sid)
            self.assertEqual(code, 200)
            self.assertFalse(json.loads(raw.decode("utf-8"))["result"]["isError"])

            code, _, raw = post_mcp({
                "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                "params": {"name": "kb_query", "arguments": {"query": "HTTP MCP 坑点", "json_mode": True}},
            }, sid=sid)
            self.assertEqual(code, 200)
            hits = json.loads(json.loads(raw.decode("utf-8"))["result"]["content"][0]["text"])
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["solution"], "FIX_HTTP")

            # Health endpoint
            conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=10)
            conn.request("GET", "/health", headers={"Host": f"{parsed.hostname}:{parsed.port}"})
            resp = conn.getresponse()
            hdata = json.loads(resp.read().decode("utf-8"))
            conn.close()
            self.assertEqual(resp.status, 200)
            self.assertTrue(hdata["ok"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_kb_cli_root_and_desktop_forwarding(self):
        lib = desktop.create_library(self.tmp_root / "cli_kb", build_dashboard=False)
        proc_add = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "kb.py"), "--root", str(lib),
             "add", "--title", "CLI Root 测试", "--trigger", "ERR_CLI_ROOT",
             "--action", "FIX_CLI", "--verify", "CHK_CLI", "--tech", "general", "--category", "general"],
            cwd=str(PROJECT_ROOT),
            capture_output=True, text=True, encoding="utf-8", timeout=20,
        )
        self.assertEqual(proc_add.returncode, 0, msg=proc_add.stderr or proc_add.stdout)

        proc_q = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "desktop.py"), "cli", "--root", str(lib), "CLI Root 测试"],
            cwd=str(PROJECT_ROOT),
            capture_output=True, text=True, encoding="utf-8", timeout=20,
        )
        self.assertEqual(proc_q.returncode, 0, msg=proc_q.stderr or proc_q.stdout)
        self.assertIn("CLI Root 测试", proc_q.stdout)

        proc_mcp = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "desktop.py"), "mcp", "--selftest"],
            cwd=str(PROJECT_ROOT),
            capture_output=True, text=True, encoding="utf-8", timeout=20,
        )
        self.assertEqual(proc_mcp.returncode, 0, msg=proc_mcp.stderr or proc_mcp.stdout)
        self.assertIn("[OK] mcp selftest", proc_mcp.stdout)


if __name__ == "__main__":
    unittest.main()
