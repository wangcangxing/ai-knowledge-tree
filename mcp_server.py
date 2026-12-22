#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 知识树零依赖 MCP（Model Context Protocol 2025-03-26）服务端。

支持两种标准传输模式，供 Claude Code / Codex / Cursor / Windsurf / Antigravity 等接入：
  1. stdio 模式（默认，适合本地子进程挂载）:
       python mcp_server.py
       python mcp_server.py --root ~/.pitfall-tree
  2. Streamable HTTP 模式（适合本地端口常驻连接）:
       python mcp_server.py --http --port 8766
       # 端点: http://127.0.0.1:8766/mcp  |  健康检查: http://127.0.0.1:8766/health

全部基于 Python 标准库实现，零第三方依赖；stdio 模式下所有日志严格输出到 stderr。
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import threading
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import kb  # noqa: E402

PROTOCOL_VERSION = "2025-03-26"
SUPPORTED_VERSIONS = ("2025-03-26", "2024-11-05")
SERVER_INFO = {"name": "ai-knowledge-tree", "version": "1.0.0"}
DEFAULT_MCP_PORT = 8766

_KB_LOCK = threading.Lock()


def default_root() -> Path:
    """解析默认知识库目录：AITREE_ROOT > 冻结/无库时 ~/.pitfall-tree > 源码仓库根。"""
    env = os.environ.get("AITREE_ROOT", "").strip()
    if env:
        return Path(env).expanduser().resolve()
    if getattr(sys, "frozen", False):
        return Path.home() / ".pitfall-tree"
    repo_root = Path(__file__).resolve().parent
    if (repo_root / "taxonomy.json").is_file() and (repo_root / "database" / "index.json").is_file():
        return repo_root
    return Path.home() / ".pitfall-tree"


def _ensure_kb_ready(root: Path) -> Path:
    """若目标目录尚未初始化知识库，自动创建最小空库；已有库绝不覆盖。"""
    root = Path(root).expanduser().resolve()
    if not ((root / "database" / "index.json").is_file()
            and (root / "taxonomy.json").is_file()
            and (root / "database" / "records").is_dir()):
        import desktop
        desktop.create_library(root, build_dashboard=False)
    return root


def _run_kb_captured(root: Path, fn: Callable[[Any], Any], args: Any) -> str:
    with _KB_LOCK:
        kb.configure_root(root)
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                fn(args)
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
            if code != 0:
                raise RuntimeError(buf.getvalue().strip() or f"操作失败 (exit {code})") from None
        return buf.getvalue().strip()


# ---------------------------------------------------------------------------
# MCP Tools 定义与执行
# ---------------------------------------------------------------------------

TOOLS: list[dict[str, Any]] = [
    {
        "name": "kb_query",
        "description": (
            "Search known pitfalls in ai-knowledge-tree. "
            "Default text mode stays <100 tokens; set json_mode=true for structured JSON."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Error code, symptom, or keywords (e.g. 'C100', 'CUDA OOM')"},
                "top": {"type": "integer", "enum": [1, 2, 3], "default": 3, "description": "Max results (1-3)"},
                "tech": {"type": "string", "description": "Optional tech_id, tech name, or project_source filter"},
                "domain": {"type": "string", "description": "Optional domain_id or domain name filter"},
                "json_mode": {"type": "boolean", "default": False, "description": "Return structured JSON array instead of compact text"},
                "bm25": {"type": "boolean", "default": False, "description": "Force BM25 fuzzy search first (lexical search is the default, BM25 is the fallback when no lexical hits)"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "kb_get",
        "description": "Fetch a pitfall card by canonical ID or alias (e.g. 'DEMO-1'). Use full=true for complete trigger/solution/verify fields.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "Canonical ID or alias"},
                "full": {"type": "boolean", "default": True, "description": "Return full JSON card instead of compact summary"},
            },
            "required": ["id"],
        },
    },
    {
        "name": "kb_list",
        "description": "List domains, tech stacks, entry counts, and optionally category IDs (categories=true) needed by kb_add.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "categories": {"type": "boolean", "default": True, "description": "Include tech_id and category_id list"},
            },
        },
    },
    {
        "name": "kb_add",
        "description": (
            "Atomically add or update a pitfall across records, index, taxonomy.json, and taxonomy.yaml. "
            "Requires verified reproduction steps. When tech is given, category is required."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Concise symptom + consequence title"},
                "trigger": {"type": "string", "default": "", "description": "Exact error string and trigger conditions"},
                "action": {"type": "string", "default": "", "description": "Actionable fix commands or code"},
                "verify": {"type": "string", "default": "", "description": "Reproducible verification command or criterion"},
                "tech": {"type": "string", "description": "taxonomy tech_id (requires category)"},
                "category": {"type": "string", "description": "taxonomy category_id under tech"},
                "domain": {"type": "string", "description": "Optional domain_id override"},
                "project": {"type": "string", "description": "Optional source project name"},
                "id": {"type": "string", "description": "Optional explicit ID (defaults to next <PREFIX>-N)"},
                "tags": {"type": "string", "default": "", "description": "Comma-separated tags"},
                "aliases": {"type": "string", "default": "", "description": "Comma-separated aliases"},
                "force": {"type": "boolean", "default": False, "description": "Overwrite existing ID"},
            },
            "required": ["title"],
        },
    },
    {
        "name": "kb_delete",
        "description": "Atomically delete a pitfall card by canonical ID or alias.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "Canonical ID or alias to delete"},
            },
            "required": ["id"],
        },
    },
    {
        "name": "kb_create_category",
        "description": "Create a new category under an existing tech_id in taxonomy.json and sync taxonomy.yaml.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tech_id": {"type": "string", "description": "Existing tech_id in taxonomy"},
                "category_id": {"type": "string", "description": "Slug ID (letters/digits/underscores)"},
                "category_name": {"type": "string", "description": "Display name for the category"},
            },
            "required": ["tech_id", "category_id", "category_name"],
        },
    },
    {
        "name": "kb_update",
        "description": "Atomically update fields or append aliases on an existing pitfall card without replacing unrelated fields.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "Canonical ID or alias to update"},
                "title": {"type": "string", "description": "Optional new title"},
                "trigger": {"type": "string", "description": "Optional new trigger conditions"},
                "action": {"type": "string", "description": "Optional new solution/action"},
                "verify": {"type": "string", "description": "Optional new verification criterion"},
                "tags": {"type": "string", "description": "Optional comma-separated tags (replaces existing)"},
                "aliases": {"type": "string", "description": "Optional comma-separated aliases (replaces existing)"},
                "add_aliases": {"type": "string", "description": "Optional comma-separated aliases to append"},
            },
            "required": ["id"],
        },
    },
]


def call_tool(name: str, arguments: dict[str, Any] | None, root: Path) -> dict[str, Any]:
    """执行 MCP tool 并返回标准 MCP CallToolResult。"""
    args = arguments or {}
    try:
        root = _ensure_kb_ready(root)
        if name == "kb_query":
            q = str(args.get("query", "")).strip()
            if not q:
                raise ValueError("query 不能为空")
            top = int(args.get("top", 3))
            if top not in (1, 2, 3):
                top = max(1, min(3, top))
            out = _run_kb_captured(
                root,
                kb.cmd_query,
                SimpleNamespace(
                    query=q,
                    top=top,
                    tech=args.get("tech") or None,
                    domain=args.get("domain") or None,
                    json=bool(args.get("json_mode", False)),
                    bm25=bool(args.get("bm25", False)),
                ),
            )
            return {"content": [{"type": "text", "text": out}], "isError": False}

        if name == "kb_get":
            cid = str(args.get("id", "")).strip()
            if not cid:
                raise ValueError("id 不能为空")
            out = _run_kb_captured(
                root,
                kb.cmd_get,
                SimpleNamespace(id=cid, full=bool(args.get("full", True)), json=False),
            )
            return {"content": [{"type": "text", "text": out}], "isError": False}

        if name == "kb_list":
            out = _run_kb_captured(
                root,
                kb.cmd_list,
                SimpleNamespace(categories=bool(args.get("categories", True))),
            )
            return {"content": [{"type": "text", "text": out}], "isError": False}

        if name == "kb_add":
            title = str(args.get("title", "")).strip()
            if not title:
                raise ValueError("title 不能为空")
            # 桌面/MCP 自动跳过同步 viz 全量重建以加快响应，必要时后台可刷新
            with _KB_LOCK:
                old_skip = kb._SKIP_AUTO_DASH
                kb._SKIP_AUTO_DASH = True
                try:
                    kb.configure_root(root)
                    buf = io.StringIO()
                    try:
                        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                            kb.cmd_add(
                                SimpleNamespace(
                                    title=title,
                                    trigger=str(args.get("trigger", "") or ""),
                                    action=str(args.get("action", "") or ""),
                                    verify=str(args.get("verify", "") or ""),
                                    id=args.get("id") or None,
                                    tech=args.get("tech") or None,
                                    category=args.get("category") or None,
                                    domain=args.get("domain") or None,
                                    project=args.get("project") or None,
                                    tags=str(args.get("tags", "") or ""),
                                    aliases=str(args.get("aliases", "") or ""),
                                    force=bool(args.get("force", False)),
                                )
                            )
                    except SystemExit as exc:
                        code = exc.code if isinstance(exc.code, int) else 1
                        if code != 0:
                            raise RuntimeError(buf.getvalue().strip() or f"kb_add 失败 (exit {code})") from None
                    out = buf.getvalue().strip()
                finally:
                    kb._SKIP_AUTO_DASH = old_skip
            return {"content": [{"type": "text", "text": out}], "isError": False}

        if name == "kb_delete":
            cid = str(args.get("id", "")).strip()
            if not cid:
                raise ValueError("id 不能为空")
            with _KB_LOCK:
                old_skip = kb._SKIP_AUTO_DASH
                kb._SKIP_AUTO_DASH = True
                try:
                    kb.configure_root(root)
                    buf = io.StringIO()
                    try:
                        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                            kb.cmd_delete(SimpleNamespace(id=cid))
                    except SystemExit as exc:
                        code = exc.code if isinstance(exc.code, int) else 1
                        if code != 0:
                            raise RuntimeError(buf.getvalue().strip() or f"kb_delete 失败 (exit {code})") from None
                    out = buf.getvalue().strip()
                finally:
                    kb._SKIP_AUTO_DASH = old_skip
            return {"content": [{"type": "text", "text": out}], "isError": False}

        if name == "kb_create_category":
            import desktop
            with _KB_LOCK:
                created = desktop.create_category(
                    root,
                    str(args.get("tech_id", "")),
                    str(args.get("category_id", "")),
                    str(args.get("category_name", "")),
                )
            return {"content": [{"type": "text", "text": json.dumps(created, ensure_ascii=False)}], "isError": False}

        if name == "kb_update":
            cid = str(args.get("id", "")).strip()
            if not cid:
                raise ValueError("id 不能为空")
            with _KB_LOCK:
                old_skip = kb._SKIP_AUTO_DASH
                kb._SKIP_AUTO_DASH = True
                try:
                    kb.configure_root(root)
                    buf = io.StringIO()
                    try:
                        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                            kb.cmd_update(
                                SimpleNamespace(
                                    id=cid,
                                    title=args.get("title"),
                                    trigger=args.get("trigger"),
                                    action=args.get("action"),
                                    verify=args.get("verify"),
                                    tags=args.get("tags"),
                                    aliases=args.get("aliases"),
                                    add_aliases=args.get("add_aliases"),
                                )
                            )
                    except SystemExit as exc:
                        code = exc.code if isinstance(exc.code, int) else 1
                        if code != 0:
                            raise RuntimeError(buf.getvalue().strip() or f"kb_update 失败 (exit {code})") from None
                    out = buf.getvalue().strip()
                finally:
                    kb._SKIP_AUTO_DASH = old_skip
            return {"content": [{"type": "text", "text": out}], "isError": False}

        return {"content": [{"type": "text", "text": f"未知工具: {name}"}], "isError": True}
    except Exception as exc:
        return {"content": [{"type": "text", "text": f"[MCP Error] {exc}"}], "isError": True}


# ---------------------------------------------------------------------------
# JSON-RPC 2.0 分发（stdio 与 HTTP 共用）
# ---------------------------------------------------------------------------

def _rpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def handle_jsonrpc(msg: Any, root_provider: Callable[[], Path]) -> dict[str, Any] | None:
    """处理单条 JSON-RPC 请求；通知消息返回 None。"""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
        return _rpc_error(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request")

    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}
    is_notification = "id" not in msg

    if method in ("notifications/initialized", "notifications/cancelled", "initialized"):
        return None
    if is_notification:
        return None

    if method == "initialize":
        req_ver = str(params.get("protocolVersion") or PROTOCOL_VERSION)
        chosen = req_ver if req_ver in SUPPORTED_VERSIONS else PROTOCOL_VERSION
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": chosen,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        name = params.get("name")
        if not isinstance(name, str) or not name:
            return _rpc_error(req_id, -32602, "Invalid params: missing tool name")
        arguments = params.get("arguments")
        if arguments is not None and not isinstance(arguments, dict):
            return _rpc_error(req_id, -32602, "Invalid params: arguments must be an object")
        result = call_tool(name, arguments, root_provider())
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    return _rpc_error(req_id, -32601, f"Method not found: {method}")


def handle_jsonrpc_payload(payload: Any, root_provider: Callable[[], Path]) -> tuple[int, Any]:
    """支持单条对象或批量数组；返回 (http_status, response_obj_or_None)。"""
    if isinstance(payload, list):
        if not payload:
            return 400, _rpc_error(None, -32600, "Empty batch")
        replies = []
        for item in payload:
            resp = handle_jsonrpc(item, root_provider)
            if resp is not None:
                replies.append(resp)
        return (200, replies) if replies else (202, None)
    resp = handle_jsonrpc(payload, root_provider)
    return (200, resp) if resp is not None else (202, None)


# ---------------------------------------------------------------------------
# 传输层 1：stdio
# ---------------------------------------------------------------------------

def serve_stdio(root_provider: Callable[[], Path]) -> int:
    # Windows 下确保 stdin/stdout 使用 UTF-8
    for stream_name, fn in (("stdin", "reconfigure"), ("stdout", "reconfigure"), ("stderr", "reconfigure")):
        stream = getattr(sys, stream_name, None)
        if stream and hasattr(stream, fn):
            try:
                getattr(stream, fn)(encoding="utf-8")
            except Exception:
                pass

    for line in sys.stdin:
        text = line.strip()
        if not text:
            continue
        try:
            msg = json.loads(text)
        except json.JSONDecodeError as exc:
            out = _rpc_error(None, -32700, f"Parse error: {exc}")
            sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue

        _status, resp = handle_jsonrpc_payload(msg, root_provider)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


# ---------------------------------------------------------------------------
# 传输层 2：Streamable HTTP（127.0.0.1 回环 + Host 校验）
# ---------------------------------------------------------------------------

def make_http_handler(root_provider: Callable[[], Path]):
    sessions: set[str] = set()
    sessions_lock = threading.Lock()

    class MCPHttpHandler(BaseHTTPRequestHandler):
        server_version = "AITreeMCP/1.0"

        def _host_allowed(self) -> bool:
            hosts = self.headers.get_all("Host", [])
            if len(hosts) != 1:
                return False
            try:
                parsed = urllib.parse.urlsplit("//" + hosts[0])
                hostname = parsed.hostname
                parsed.port
            except ValueError:
                return False
            return (hostname or "").rstrip(".").lower() in {"127.0.0.1", "localhost", "::1"}

        def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8", extra: dict[str, str] | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if extra:
                for k, v in extra.items():
                    self.send_header(k, v)
            self.end_headers()
            if body:
                self.wfile.write(body)

        def do_GET(self):
            if not self._host_allowed():
                self._send(403, b'{"error":"Forbidden Host"}')
                return
            path = urllib.parse.urlsplit(self.path).path
            if path == "/health":
                body = json.dumps({
                    "ok": True,
                    "server": SERVER_INFO["name"],
                    "version": SERVER_INFO["version"],
                    "protocol": PROTOCOL_VERSION,
                    "root": str(root_provider()),
                }, ensure_ascii=False).encode("utf-8")
                self._send(200, body)
                return
            if path in ("/mcp", "/"):
                self._send(405, b'{"error":"Use POST /mcp for JSON-RPC requests"}',
                           extra={"Allow": "POST, DELETE"})
                return
            self._send(404, b'{"error":"Not found"}')

        def do_DELETE(self):
            if not self._host_allowed():
                self._send(403, b'{"error":"Forbidden Host"}')
                return
            sid = self.headers.get("Mcp-Session-Id", "")
            if sid:
                with sessions_lock:
                    sessions.discard(sid)
            self._send(200, b'{"ok":true}')

        def do_POST(self):
            if not self._host_allowed():
                self._send(403, b'{"error":"Forbidden Host"}')
                return
            path = urllib.parse.urlsplit(self.path).path
            if path not in ("/mcp", "/"):
                self._send(404, b'{"error":"Not found"}')
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                self._send(400, json.dumps(_rpc_error(None, -32700, "Invalid Content-Length")).encode("utf-8"))
                return
            raw = self.rfile.read(min(max(length, 0), 4 * 1024 * 1024))
            try:
                payload = json.loads(raw.decode("utf-8")) if raw else None
            except Exception as exc:
                self._send(400, json.dumps(_rpc_error(None, -32700, f"Parse error: {exc}")).encode("utf-8"))
                return

            status, resp = handle_jsonrpc_payload(payload, root_provider)
            extra: dict[str, str] = {}
            sid = self.headers.get("Mcp-Session-Id", "")
            if isinstance(payload, dict) and payload.get("method") == "initialize" and not sid:
                sid = uuid.uuid4().hex
                with sessions_lock:
                    sessions.add(sid)
            if sid:
                extra["Mcp-Session-Id"] = sid

            if resp is None:
                self._send(202, b"", extra=extra)
            else:
                self._send(status, json.dumps(resp, ensure_ascii=False).encode("utf-8"), extra=extra)

        def log_message(self, fmt, *args):
            pass

    return MCPHttpHandler


def start_http_server(root_provider: Callable[[], Path], host: str = "127.0.0.1", port: int = DEFAULT_MCP_PORT) -> tuple[ThreadingHTTPServer, str]:
    srv = ThreadingHTTPServer((host, port), make_http_handler(root_provider))
    url = f"http://{host}:{srv.server_address[1]}/mcp"
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.25}, daemon=True)
    t.start()
    return srv, url


def serve_http(root_provider: Callable[[], Path], host: str = "127.0.0.1", port: int = DEFAULT_MCP_PORT) -> int:
    try:
        srv, url = start_http_server(root_provider, host=host, port=port)
    except OSError as exc:
        print(f"[MCP Error] 无法绑定 {host}:{port}：{exc}", file=sys.stderr)
        return 1
    print(f"[MCP] Streamable HTTP running at {url} (root={root_provider()})", file=sys.stderr, flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        srv.shutdown()
        srv.server_close()
    return 0


def selftest() -> int:
    with tempfile.TemporaryDirectory(prefix="aitree_mcp_selftest_") as tmp:
        root = Path(tmp) / "kb"
        r0 = handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": PROTOCOL_VERSION}}, lambda: root)
        r1 = handle_jsonrpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, lambda: root)
        r2 = handle_jsonrpc({
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "kb_add", "arguments": {"title": "MCP 自检坑点", "trigger": "E_MCP", "action": "FIX_MCP", "verify": "CHK_MCP", "tech": "general", "category": "general"}},
        }, lambda: root)
        r3 = handle_jsonrpc({
            "jsonrpc": "2.0", "id": 4, "method": "tools/call",
            "params": {"name": "kb_query", "arguments": {"query": "MCP 自检坑点"}},
        }, lambda: root)
        ok = (
            r0["result"]["protocolVersion"] == PROTOCOL_VERSION
            and len(r1["result"]["tools"]) == len(TOOLS)
            and not r2["result"]["isError"]
            and "MCP 自检坑点" in r3["result"]["content"][0]["text"]
        )
        if not ok:
            print(f"[FAIL] mcp selftest: r0={r0} r2={r2} r3={r3}", file=sys.stderr)
            return 1
        print("[OK] mcp selftest: initialize -> tools/list -> kb_add -> kb_query")
        return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="AI Knowledge Tree MCP Server (stdio / Streamable HTTP)")
    parser.add_argument("--root", type=str, default=None, help="Knowledge base root directory")
    parser.add_argument("--stdio", action="store_true", help="Run over stdio (default)")
    parser.add_argument("--http", action="store_true", help="Run Streamable HTTP MCP server")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="HTTP bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=DEFAULT_MCP_PORT, help=f"HTTP bind port (default: {DEFAULT_MCP_PORT})")
    parser.add_argument("--selftest", action="store_true", help="Run sandboxed MCP self-test")
    args = parser.parse_args(argv)

    if args.selftest:
        return selftest()

    fixed_root = Path(args.root).expanduser().resolve() if args.root else default_root()
    if args.http:
        return serve_http(lambda: fixed_root, host=args.host, port=args.port)
    return serve_stdio(lambda: fixed_root)


if __name__ == "__main__":
    sys.exit(main())
