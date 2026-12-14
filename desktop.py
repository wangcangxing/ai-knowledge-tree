#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 知识树桌面工作台：现代 Web 前端（HTML/CSS/JS）+ 原生桌面窗口（PyWebView）。

分发形态：
  * 绿色目录版 / 单文件 exe 都只包含代码与 desktop_ui.html，绝不含任何知识库数据。
  * 首次运行都会在用户目录创建空库：~/.pitfall-tree/
  * 本地回环 HTTP API（127.0.0.1 随机端口 + Host 白名单校验）驱动前端，零外部资源。
  * 优先使用 pywebview（Edge WebView2）打开原生桌面窗口；缺省时回退到系统浏览器。

无界面验证：
  python desktop.py --selftest
"""
from __future__ import annotations

import argparse
import contextlib
import ctypes
import datetime as _dt
import io
import json
import os
import re
import sys
import tempfile
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import kb

APP_NAME = "AI 知识树"
WINDOW_TITLE = f"{APP_NAME} · 本地知识库工作台"
DEFAULT_PREFIX = "KB"
_TITLEBAR_THEME_FILE = Path.home() / ".pitfall-tree-ui.json"


def _load_ui_theme() -> str:
    try:
        data = json.loads(_TITLEBAR_THEME_FILE.read_text(encoding="utf-8"))
        theme = str(data.get("theme", "light")).lower()
        return theme if theme in ("light", "dark") else "light"
    except Exception:
        return "light"


def _remember_ui_theme(theme: str) -> None:
    try:
        _TITLEBAR_THEME_FILE.write_text(
            json.dumps({"theme": theme}, ensure_ascii=False), encoding="utf-8"
        )
    except Exception:
        pass


def _find_window_handle(title: str) -> int:
    """按标题 + 当前进程 PID 找主窗口，避免误改到同名的其他实例。"""
    if os.name != "nt":
        return 0
    try:
        user32 = ctypes.windll.user32
        user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        user32.FindWindowW.restype = ctypes.c_void_p
        user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]

        hwnd = user32.FindWindowW(None, title)
        if hwnd:
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == os.getpid():
                return int(hwnd)

        found = []
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _enum(hwnd, _lparam):
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, buf, 256)
            if buf.value == title:
                pid = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value == os.getpid():
                    found.append(hwnd)
                    return False
            return True

        user32.EnumWindows.argtypes = [WNDENUMPROC, ctypes.c_void_p]
        user32.EnumWindows(WNDENUMPROC(_enum), 0)
        return int(found[0]) if found else 0
    except Exception:
        return 0


def apply_titlebar_theme(theme: str) -> bool:
    """让 Windows 原生标题栏跟随应用主题，消除深色界面顶部的白边。"""
    if os.name != "nt":
        return False
    try:
        hwnd = _find_window_handle(WINDOW_TITLE)
        if not hwnd:
            return False
        dark = str(theme).lower() == "dark"
        caption = 0x001F130D if dark else 0x00FCF3ED  # COLORREF(BGR)
        text = 0x00F7EDE6 if dark else 0x002A170F
        dwm = ctypes.windll.dwmapi
        dwm.DwmSetWindowAttribute.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_int,
        ]
        dwm.DwmSetWindowAttribute.restype = ctypes.c_long
        attributes = [
            (20, 1 if dark else 0),   # DWMWA_USE_IMMERSIVE_DARK_MODE
            (34, caption),           # DWMWA_BORDER_COLOR
            (35, caption),           # DWMWA_CAPTION_COLOR
            (36, text),              # DWMWA_TEXT_COLOR
        ]
        ok = True
        for attr, value in attributes:
            data = ctypes.c_int(value)
            if dwm.DwmSetWindowAttribute(
                hwnd, attr, ctypes.byref(data), ctypes.sizeof(data)
            ) != 0:
                ok = False
        return ok
    except Exception:
        return False


def resource_dir() -> Path:
    """支持源码运行与 PyInstaller 冻结运行（sys._MEIPASS）。"""
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def ui_html_path() -> Path:
    return resource_dir() / "desktop_ui.html"


def default_root() -> Path:
    """桌面版固定使用用户目录；源码运行时沿用工程根，方便开发调试。"""
    if getattr(sys, "frozen", False):
        return Path.home() / ".pitfall-tree"
    return Path(__file__).resolve().parent


def configure_kb(root: Path) -> None:
    """把 kb 的数据路径切到用户库（复用检索逻辑，不复制第二套）。"""
    kb.SCRIPT_DIR = root
    kb.INDEX_FILE = root / "database" / "index.json"
    kb.RECORDS_DIR = root / "database" / "records"
    kb.TAXONOMY_FILE = root / "taxonomy.json"
    kb.TAXONOMY_YAML_FILE = root / "taxonomy.yaml"
    kb._INDEX_CACHE = None
    kb._TAXONOMY_FILTER_CACHE = None


def configure_viz(root: Path):
    import viz
    viz.SCRIPT_DIR = root
    viz.TAXONOMY_FILE = root / "taxonomy.json"
    viz.INDEX_FILE = root / "database" / "index.json"
    viz.RECORDS_DIR = root / "database" / "records"
    viz.DEFAULT_OUT = root / "dashboard.html"
    return viz


def empty_taxonomy() -> dict:
    """最小可用空库：一个 manual/general/general 挂载点，未写入任何条目。"""
    return {
        "version": "1.0",
        "total_entries": 0,
        "domains": {
            "manual": {
                "name": "My Knowledge",
                "tech_stacks": {
                    "general": {
                        "name": "General",
                        "project_source": "manual-add",
                        "slug": "kb",
                        "prefix": DEFAULT_PREFIX,
                        "categories": {
                            "general": {
                                "name": "General",
                                "keywords": ["manual", "general"],
                                "entries": [],
                            }
                        },
                    }
                },
            }
        },
    }


def library_ready(root: Path) -> bool:
    return ((root / "database" / "index.json").is_file()
            and (root / "taxonomy.json").is_file()
            and (root / "database" / "records").is_dir())


def create_library(root: Path, build_dashboard: bool = True) -> Path:
    """在空目录创建用户自己的知识库；绝不覆盖已有库。"""
    root.mkdir(parents=True, exist_ok=True)
    if library_ready(root):
        raise RuntimeError(f"该目录已有知识库，未覆盖：{root}")
    records = root / "database" / "records"
    records.mkdir(parents=True, exist_ok=True)
    tax = empty_taxonomy()
    (root / "taxonomy.json").write_text(
        json.dumps(tax, ensure_ascii=False, indent=2), encoding="utf-8")
    (root / "database" / "index.json").write_text("{}", encoding="utf-8")
    import harvest
    harvest.write_taxonomy_yaml(tax, root / "taxonomy.yaml")
    configure_kb(root)
    if build_dashboard:
        configure_viz(root).main([])
    return root


def library_stats(root: Path) -> dict:
    index = json.loads((root / "database" / "index.json").read_text(encoding="utf-8"))
    tax = json.loads((root / "taxonomy.json").read_text(encoding="utf-8"))
    mounted = [eid for dom in tax["domains"].values()
               for tech in dom["tech_stacks"].values()
               for cat in tech["categories"].values()
               for eid in cat["entries"]]
    return {
        "entries": len(index),
        "mounted": len(mounted),
        "domains": len(tax["domains"]),
        "tech_stacks": sum(len(d["tech_stacks"]) for d in tax["domains"].values()),
        "categories": sum(len(t["categories"]) for d in tax["domains"].values()
                          for t in d["tech_stacks"].values()),
    }


def _recent_file() -> Path:
    return Path.home() / ".pitfall-tree-recent.json"


def load_recent_libraries(current: Path | None = None) -> list[dict]:
    """读取最近打开的有效知识库列表（按最近优先，自动去重与过滤失效路径）。"""
    paths: list[str] = []
    rf = _recent_file()
    if rf.is_file():
        try:
            data = json.loads(rf.read_text(encoding="utf-8"))
            if isinstance(data, list):
                paths = [str(x) for x in data if isinstance(x, str)]
        except Exception:
            paths = []
    if current is not None:
        cur_s = str(current.resolve())
        paths = [cur_s] + [p for p in paths if p != cur_s]
    out = []
    seen = set()
    for p in paths:
        try:
            rp = Path(p).resolve()
            key = str(rp).lower()
            if key in seen or not library_ready(rp):
                continue
            seen.add(key)
            idx = json.loads((rp / "database" / "index.json").read_text(encoding="utf-8"))
            out.append({"path": str(rp), "name": rp.name, "entries": len(idx)})
            if len(out) >= 10:
                break
        except Exception:
            continue
    return out


def record_recent_library(root: Path) -> None:
    try:
        cur_s = str(root.resolve())
        items = [r["path"] for r in load_recent_libraries(root)]
        if cur_s not in items:
            items.insert(0, cur_s)
        _recent_file().write_text(json.dumps(items[:10], ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


_STATE_CACHE: dict[str, tuple[tuple[int, int], dict]] = {}


def build_state_payload(root: Path) -> dict:
    """单次读取 index.json 与 taxonomy.json 聚合全部前端状态（带 mtime 缓存，未变时 O(1) 返回）。"""
    idx_path = root / "database" / "index.json"
    tax_path = root / "taxonomy.json"
    sig = (idx_path.stat().st_mtime_ns, tax_path.stat().st_mtime_ns)
    cache_key = str(root.resolve())
    cached = _STATE_CACHE.get(cache_key)
    if cached is not None and cached[0] == sig:
        return cached[1]
    index = json.loads(idx_path.read_text(encoding="utf-8"))
    tax = json.loads(tax_path.read_text(encoding="utf-8"))
    mounted = 0
    tech_total = 0
    cat_total = 0
    slots = []
    overview = []
    for d_id, dom in tax.get("domains", {}).items():
        d_name = dom.get("name", d_id)
        cat_rows = []
        samples = []
        d_entries = 0
        techs = dom.get("tech_stacks", {})
        tech_total += len(techs)
        for t_id, tech in techs.items():
            t_name = tech.get("name", t_id)
            prefix = tech.get("prefix", DEFAULT_PREFIX)
            cats = tech.get("categories", {})
            cat_total += len(cats)
            for c_id, cat in cats.items():
                c_name = cat.get("name", c_id)
                eids = cat.get("entries") or []
                cnt = len(eids)
                mounted += cnt
                d_entries += cnt
                slots.append({
                    "domain_id": d_id, "domain_name": d_name,
                    "tech_id": t_id, "tech_name": t_name,
                    "category_id": c_id, "category_name": c_name,
                    "prefix": prefix, "count": cnt,
                })
                cat_rows.append({
                    "tech_id": t_id, "tech_name": t_name,
                    "category_id": c_id, "category_name": c_name,
                    "count": cnt,
                })
                for eid in eids:
                    if len(samples) < 4 and eid in index:
                        it = index[eid]
                        samples.append({
                            "id": eid, "title": it.get("title", ""),
                            "category": it.get("category", ""),
                            "action_summary": it.get("action_summary", ""),
                        })
        cat_rows.sort(key=lambda x: (-x["count"], x["category_name"]))
        overview.append({
            "domain_id": d_id, "domain_name": d_name,
            "total": d_entries, "tech_count": len(techs),
            "category_count": len(cat_rows),
            "top_categories": cat_rows[:5], "samples": samples,
        })
    overview.sort(key=lambda x: (-x["total"], x["domain_name"]))
    payload = {
        "root": str(root),
        "default_parent": str(Path.home() / ".pitfall-tree-libs"),
        "stats": {
            "entries": len(index),
            "mounted": mounted,
            "domains": len(tax.get("domains", {})),
            "tech_stacks": tech_total,
            "categories": cat_total,
        },
        "slots": slots,
        "overview": overview,
        "recent": load_recent_libraries(root),
    }
    _STATE_CACHE[cache_key] = (sig, payload)
    return payload


def library_overview(root: Path) -> list[dict]:
    """返回按领域聚合的仪表盘卡片数据（分类占比 + 代表条目）。"""
    return build_state_payload(root)["overview"]


def list_taxonomy_slots(root: Path) -> list[dict]:
    """返回当前库所有可挂载的 (domain_id, tech_id, category_id) 槽位。"""
    tax = json.loads((root / "taxonomy.json").read_text(encoding="utf-8"))
    slots = []
    for d_id, dom in tax.get("domains", {}).items():
        for t_id, tech in dom.get("tech_stacks", {}).items():
            for c_id, cat in tech.get("categories", {}).items():
                slots.append({
                    "domain_id": d_id,
                    "domain_name": dom.get("name", d_id),
                    "tech_id": t_id,
                    "tech_name": tech.get("name", t_id),
                    "category_id": c_id,
                    "category_name": cat.get("name", c_id),
                    "prefix": tech.get("prefix", DEFAULT_PREFIX),
                    "count": len(cat.get("entries", [])),
                })
    return slots


def _slugify_id(raw: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_]+", "_", raw.strip().lower()).strip("_")


def create_category(root: Path, tech_id: str, category_id: str, category_name: str) -> dict:
    """在指定 tech_id 下新增一个分类，原子写入 taxonomy.json 并同步 taxonomy.yaml。"""
    if not library_ready(root):
        raise RuntimeError("请先新建或打开一个知识库")
    cid = _slugify_id(category_id)
    cname = category_name.strip()
    if not cid or not cname:
        raise ValueError("分类 ID（英文字母/数字/下划线）和显示名均不能为空")
    configure_kb(root)
    tax_path = root / "taxonomy.json"
    tax = json.loads(tax_path.read_text(encoding="utf-8"))
    target_tech = None
    for dom in tax.get("domains", {}).values():
        if tech_id in dom.get("tech_stacks", {}):
            target_tech = dom["tech_stacks"][tech_id]
            break
    if target_tech is None:
        raise ValueError(f"找不到技术栈：{tech_id}")
    cats = target_tech.setdefault("categories", {})
    if cid in cats:
        raise ValueError(f"分类 {cid} 已存在于 {tech_id}")
    cats[cid] = {"name": cname, "keywords": [cid], "entries": []}
    writes = [(tax_path, kb._json_bytes(tax))]
    hv = kb._load_harvest(quiet=True)
    if hv is not None:
        writes.append((root / "taxonomy.yaml", kb._render_taxonomy_yaml(tax)))
    kb._commit_all(writes)
    kb._TAXONOMY_FILTER_CACHE = None
    return {"tech_id": tech_id, "category_id": cid, "category_name": cname}


def _call_kb(fn, args) -> str:
    """调用 kb 子命令并捕获 stdout/stderr；把 SystemExit 转成 RuntimeError 避免打挂服务。"""
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            fn(args)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
        if code != 0:
            raise RuntimeError(buf.getvalue().strip() or f"操作失败 (exit {code})") from None
    return buf.getvalue().strip()


def add_entry(root: Path, title: str, trigger: str, action: str, verify: str,
              tech: str | None = None, category: str | None = None,
              tags: str = "", aliases: str = "",
              rid: str | None = None, force: bool = False) -> str:
    """复用 kb.cmd_add 写入或更新用户库；未指定 tech/category 时自动取库内首个可用槽位。"""
    if not library_ready(root):
        raise RuntimeError("请先新建或打开一个知识库")
    if not tech or not category:
        slots = list_taxonomy_slots(root)
        if not slots:
            raise RuntimeError("当前知识库没有可用分类，请先新建分类")
        tech = tech or slots[0]["tech_id"]
        category = category or next(
            (s["category_id"] for s in slots if s["tech_id"] == tech),
            slots[0]["category_id"],
        )
    configure_kb(root)
    configure_viz(root)
    args = SimpleNamespace(
        title=title.strip(), trigger=trigger.strip(), action=action.strip(),
        verify=verify.strip(), id=rid, tech=tech, category=category,
        domain=None, project=None, tags=tags.strip(), aliases=aliases.strip(),
        force=force,
    )
    return _call_kb(kb.cmd_add, args)


def delete_entry(root: Path, cid: str) -> str:
    """复用 kb.cmd_delete 原子删除一条坑点并同步重建看板。"""
    if not library_ready(root):
        raise RuntimeError("请先新建或打开一个知识库")
    configure_kb(root)
    configure_viz(root)
    return _call_kb(kb.cmd_delete, SimpleNamespace(id=cid.strip()))


def _natural_key(text: str):
    return [(1, int(p), "") if p.isdigit() else (0, 0, p.lower())
            for p in re.split(r"(\d+)", str(text)) if p]


def list_entries(root: Path, query: str = "", top_k: int = 120,
                 domain_filter: str | None = None) -> list[dict]:
    """列出库内条目：query 非空时优先按 kb 检索引擎排序，并补全人类桌面子串匹配；支持按领域过滤。"""
    configure_kb(root)
    q = query.strip()
    index = kb.load_index()
    allowed: set[str] | None = None
    if domain_filter:
        try:
            allowed = set(kb._taxonomy_filter_ids("domain", domain_filter))
        except Exception:
            allowed = set()
    if q:
        scored = kb.search_index_scored(q, top_k=top_k, domain_filter=domain_filter)
        rows = [{
            "id": cid,
            "score": score,
            "title": data.get("title", ""),
            "category": data.get("category", ""),
            "domain": data.get("domain", ""),
            "project": data.get("project", ""),
        } for cid, score, data in scored]
        seen = {r["id"] for r in rows}
        tokens = [t.lower() for t in q.split() if t]
        if tokens and len(rows) < top_k:
            for cid in sorted(index.keys(), key=_natural_key):
                if cid in seen or (allowed is not None and cid not in allowed):
                    continue
                data = index[cid]
                hay = " ".join([
                    cid, data.get("title", ""), data.get("trigger_summary", ""),
                    data.get("action_summary", ""), data.get("verification", ""),
                    data.get("category", ""), data.get("domain", ""), data.get("project", ""),
                    " ".join(data.get("tags") or []), " ".join(data.get("aliases") or []),
                ]).lower()
                if all(t in hay for t in tokens):
                    rows.append({
                        "id": cid,
                        "score": 0,
                        "title": data.get("title", ""),
                        "category": data.get("category", ""),
                        "domain": data.get("domain", ""),
                        "project": data.get("project", ""),
                    })
                    if len(rows) >= top_k:
                        break
        return rows
    rows = []
    for cid in sorted(index.keys(), key=_natural_key):
        if allowed is not None and cid not in allowed:
            continue
        data = index[cid]
        rows.append({
            "id": cid,
            "score": None,
            "title": data.get("title", ""),
            "category": data.get("category", ""),
            "domain": data.get("domain", ""),
            "project": data.get("project", ""),
        })
    return rows


def get_full_record(root: Path, cid: str) -> dict:
    """读取完整卡片 JSON（找不到完整卡时降级到 index 条目）。"""
    rec_file = root / "database" / "records" / f"{cid}.json"
    if rec_file.is_file():
        return json.loads(rec_file.read_text(encoding="utf-8"))
    configure_kb(root)
    _, entry = kb._find_entry(cid)
    if entry:
        return {"id": cid, **entry}
    raise KeyError(f"找不到记录：{cid}")


def format_query(text: str) -> str:
    scored = kb.search_index_scored(text, top_k=3)
    if not scored:
        return "[KB] 未找到匹配坑点。"
    results = [data for _cid, _score, data in scored]
    if len(results) == 1:
        return kb.enforce_token_ceiling(results[0]["compact_single"], ceiling=90)
    lines = [f"{i}. {r['compact_multi']}" for i, r in enumerate(results, 1)]
    return kb.enforce_token_ceiling("\n".join(lines), ceiling=90)


def rebuild_dashboard(root: Path) -> str:
    viz = configure_viz(root)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        rc = viz.main([])
    if rc != 0:
        raise RuntimeError(buf.getvalue().strip() or "看板生成失败")
    return buf.getvalue().strip()


# ---------------------------------------------------------------------------
# 本地回环 API 服务（驱动现代 Web 前端）
# ---------------------------------------------------------------------------

class AppState:
    def __init__(self, root: Path, pick_folder=None):
        self.root = root
        self.lock = threading.Lock()
        self.pick_folder = pick_folder


def _default_pick_folder(title: str) -> str | None:
    try:
        import tkinter as tk
        from tkinter import filedialog
        win = tk.Tk()
        win.withdraw()
        win.attributes("-topmost", True)
        chosen = filedialog.askdirectory(title=title, parent=win)
        win.destroy()
        return chosen or None
    except Exception:
        return None


def make_handler(app_state: AppState):
    ui_file = ui_html_path()

    class DesktopHandler(BaseHTTPRequestHandler):
        server_version = "AITreeDesktop/1.0"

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

        def _send_bytes(self, code: int, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                "img-src data:; connect-src 'self'; frame-src 'self'; base-uri 'none'; form-action 'none'",
            )
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, code: int, obj: dict):
            self._send_bytes(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                             "application/json; charset=utf-8")

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(min(length, 2 * 1024 * 1024))
            return json.loads(raw.decode("utf-8")) if raw else {}

        def do_GET(self):
            if not self._host_allowed():
                self._send_json(403, {"error": "Forbidden Host"})
                return
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            try:
                if path in ("/", "/index.html"):
                    html = ui_file.read_bytes()
                    self._send_bytes(200, html, "text/html; charset=utf-8")
                    return
                if path == "/dashboard":
                    with app_state.lock:
                        viz = configure_viz(app_state.root)
                        taxonomy = viz.load_taxonomy()
                        index = viz.load_index()
                        records_files, records = viz.load_records()
                        generated_at = _dt.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")
                        page, _payload, _size, _ext = viz.render_settled_html(
                            taxonomy, index, records, records_files, generated_at
                        )
                    self._send_bytes(200, page.encode("utf-8"), "text/html; charset=utf-8")
                    return
                if path == "/api/state":
                    with app_state.lock:
                        payload = build_state_payload(app_state.root)
                    self._send_json(200, payload)
                    return
                if path == "/api/entries":
                    qs = urllib.parse.parse_qs(parsed.query)
                    q = (qs.get("q") or [""])[0]
                    domain_f = (qs.get("domain") or [""])[0].strip()
                    with app_state.lock:
                        rows = list_entries(app_state.root, query=q, domain_filter=domain_f or None)
                    self._send_json(200, {"entries": rows})
                    return
                if path.startswith("/api/entries/"):
                    cid = urllib.parse.unquote(path[len("/api/entries/"):])
                    with app_state.lock:
                        rec = get_full_record(app_state.root, cid)
                    self._send_json(200, rec)
                    return
                self._send_json(404, {"error": "Not found"})
            except KeyError as exc:
                self._send_json(404, {"error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"error": f"{type(exc).__name__}: {exc}"})

        def do_POST(self):
            if not self._host_allowed():
                self._send_json(403, {"error": "Forbidden Host"})
                return
            path = urllib.parse.urlsplit(self.path).path
            try:
                body = self._read_json()
                if path == "/api/titlebar":
                    theme = str(body.get("theme", "light")).lower()
                    if theme not in ("light", "dark"):
                        theme = "light"
                    applied = apply_titlebar_theme(theme)
                    _remember_ui_theme(theme)
                    self._send_json(200, {"ok": True, "applied": applied})
                    return
                if path == "/api/entries":
                    with app_state.lock:
                        kb._SKIP_AUTO_DASH = True
                        try:
                            out = add_entry(
                                app_state.root,
                                body.get("title", ""), body.get("trigger", ""),
                                body.get("action", ""), body.get("verify", ""),
                                tech=body.get("tech") or None,
                                category=body.get("category") or None,
                                tags=body.get("tags", ""), aliases=body.get("aliases", ""),
                                rid=body.get("id") or None, force=bool(body.get("force")),
                            )
                        finally:
                            kb._SKIP_AUTO_DASH = False
                        target_root = app_state.root
                    threading.Thread(
                        target=lambda r=target_root: rebuild_dashboard(r),
                        daemon=True,
                    ).start()
                    self._send_json(200, {"ok": True, "message": out})
                    return
                if path == "/api/categories":
                    with app_state.lock:
                        created = create_category(
                            app_state.root,
                            body.get("tech_id", ""),
                            body.get("category_id", ""),
                            body.get("category_name", ""),
                        )
                    self._send_json(200, {"ok": True, "category": created})
                    return
                if path == "/api/dashboard/rebuild":
                    with app_state.lock:
                        out = rebuild_dashboard(app_state.root)
                    self._send_json(200, {"ok": True, "message": out})
                    return
                if path == "/api/dashboard/open":
                    with app_state.lock:
                        rebuild_dashboard(app_state.root)
                        dash = app_state.root / "dashboard.html"
                    webbrowser.open(dash.as_uri())
                    self._send_json(200, {"ok": True})
                    return
                if path == "/api/datadir/open":
                    d = app_state.root / "database"
                    if not d.is_dir():
                        raise RuntimeError("数据目录不存在")
                    if sys.platform == "win32":
                        os.startfile(str(d))
                    else:
                        webbrowser.open(d.as_uri())
                    self._send_json(200, {"ok": True})
                    return
                if path == "/api/library/new":
                    raw_path = (body.get("path") or "").strip()
                    if not raw_path:
                        raise RuntimeError("请填写新知识库路径")
                    target = Path(raw_path).expanduser().resolve()
                    with app_state.lock:
                        app_state.root = create_library(target, build_dashboard=False)
                        record_recent_library(app_state.root)
                        created_root = app_state.root
                    threading.Thread(
                        target=lambda r=created_root: rebuild_dashboard(r),
                        daemon=True,
                    ).start()
                    self._send_json(200, {"ok": True, "root": str(created_root)})
                    return
                if path == "/api/library/open":
                    raw_path = (body.get("path") or "").strip()
                    if not raw_path:
                        raise RuntimeError("请选择或填写知识库目录路径")
                    target = Path(raw_path).expanduser().resolve()
                    if not library_ready(target):
                        raise RuntimeError(f"不是有效知识库：{target}")
                    with app_state.lock:
                        app_state.root = target
                        configure_kb(target)
                        record_recent_library(target)
                    self._send_json(200, {"ok": True, "root": str(app_state.root)})
                    return
                self._send_json(404, {"error": "Not found"})
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})

        def do_DELETE(self):
            if not self._host_allowed():
                self._send_json(403, {"error": "Forbidden Host"})
                return
            path = urllib.parse.urlsplit(self.path).path
            if path.startswith("/api/entries/"):
                cid = urllib.parse.unquote(path[len("/api/entries/"):])
                try:
                    with app_state.lock:
                        kb._SKIP_AUTO_DASH = True
                        try:
                            out = delete_entry(app_state.root, cid)
                        finally:
                            kb._SKIP_AUTO_DASH = False
                        target_root = app_state.root
                    threading.Thread(
                        target=lambda r=target_root: rebuild_dashboard(r),
                        daemon=True,
                    ).start()
                    self._send_json(200, {"ok": True, "message": out})
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                return
            self._send_json(404, {"error": "Not found"})

        def log_message(self, fmt, *args):
            pass

    return DesktopHandler


def start_api_server(root: Path, port: int = 0, pick_folder=None) -> tuple[ThreadingHTTPServer, str, AppState]:
    state = AppState(root, pick_folder=pick_folder)
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(state))
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.25}, daemon=True)
    t.start()
    return srv, url, state


def run_desktop_app(root: Path, browser_only: bool = False, mcp_port: int = 8766) -> int:
    if not library_ready(root):
        create_library(root)
    configure_kb(root)

    win_holder = {"win": None}

    class JsApi:
        def browse_folder(self) -> str:
            w = win_holder["win"]
            if w is not None:
                try:
                    import webview
                    res = w.create_file_dialog(webview.FileDialog.FOLDER)
                    if res:
                        return str(res[0])
                except Exception:
                    pass
            return ""

    srv, url, app_state = start_api_server(root, port=0)
    mcp_srv = None
    if mcp_port and mcp_port > 0:
        try:
            import mcp_server
            mcp_srv, mcp_url = mcp_server.start_http_server(lambda: app_state.root, port=mcp_port)
            print(f"[MCP] Streamable HTTP ready at {mcp_url}", file=sys.stderr)
        except Exception as exc:
            print(f"[WARN] MCP HTTP 端口 {mcp_port} 未启动（{exc}）", file=sys.stderr)

    initial_theme = _load_ui_theme()
    try:
        if not browser_only:
            try:
                import webview
                w = webview.create_window(
                    WINDOW_TITLE,
                    url=url,
                    width=1260,
                    height=820,
                    min_size=(920, 620),
                    js_api=JsApi(),
                    background_color="#0d131f" if initial_theme == "dark" else "#edf3fc",
                )
                win_holder["win"] = w

                def _init_titlebar() -> None:
                    for _ in range(30):
                        if apply_titlebar_theme(initial_theme):
                            return
                        time.sleep(0.1)

                webview.start(_init_titlebar)
                return 0
            except Exception as exc:
                print(f"[WARN] PyWebView 不可用（{exc}），回退到系统浏览器打开：{url}", file=sys.stderr)
        print(f"- desktop UI running at {url} (Ctrl+C to stop)")
        webbrowser.open(url)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
        return 0
    finally:
        if mcp_srv is not None:
            mcp_srv.shutdown()
            mcp_srv.server_close()
        srv.shutdown()
        srv.server_close()


def selftest() -> int:
    if not ui_html_path().is_file():
        print(f"[FAIL] missing UI file: {ui_html_path()}", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory(prefix="pitfall_tree_selftest_") as tmp:
        root = create_library(Path(tmp) / "fresh")
        create_category(root, "general", "custom_ops", "Custom Ops")
        out = add_entry(root, "自检坑点", "报错 X1", "执行 Y", "检查 Z",
                        tech="general", category="custom_ops")
        configure_kb(root)
        stats = library_stats(root)
        result = format_query("自检坑点")
        entries = list_entries(root)
        if (stats["entries"] != 1 or stats["mounted"] != 1 or stats["categories"] != 2
                or "自检坑点" not in result or len(entries) != 1):
            print(f"[FAIL] stats={stats} result={result!r} add={out!r}", file=sys.stderr)
            return 1
        cid = entries[0]["id"]
        add_entry(root, "自检坑点(已改)", "报错 X2", "执行 Y2", "检查 Z2",
                  tech="general", category="custom_ops", rid=cid, force=True)
        rec = get_full_record(root, cid)
        if rec.get("title") != "自检坑点(已改)":
            print(f"[FAIL] edit failed: rec={rec!r}", file=sys.stderr)
            return 1
        delete_entry(root, cid)
        if library_stats(root)["entries"] != 0:
            print(f"[FAIL] delete failed: stats={library_stats(root)}", file=sys.stderr)
            return 1
        if not (root / "dashboard.html").is_file():
            print("[FAIL] dashboard not generated", file=sys.stderr)
            return 1
        print("[OK] selftest: empty library -> category -> add -> query -> edit -> delete -> dashboard")
        return 0


def main(argv=None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw and raw[0] == "cli":
        kb.configure_root(default_root())
        kb.main(raw[1:])
        return 0
    if raw and raw[0] == "mcp":
        import mcp_server
        return mcp_server.main(raw[1:])

    parser = argparse.ArgumentParser(description=APP_NAME + " 桌面工作台（另支持 `cli ...` 与 `mcp ...` 子命令）")
    parser.add_argument("--query", help="无界面查询（使用默认知识库）")
    parser.add_argument("--root", type=str, default=None, help="指定知识库目录（默认：桌面版 ~/.pitfall-tree，源码版当前仓库）")
    parser.add_argument("--browser", action="store_true", help="用系统浏览器打开工作台而非原生窗口")
    parser.add_argument("--mcp-port", type=int, default=8766, help="桌面端同时启动本地 Streamable HTTP MCP 端口（默认 8766，0 为禁用）")
    parser.add_argument("--selftest", action="store_true", help="在临时目录做空库自检")
    args = parser.parse_args(raw)

    if args.selftest:
        return selftest()

    root = Path(args.root).expanduser().resolve() if args.root else default_root()
    if args.query:
        configure_kb(root)
        print(format_query(args.query))
        return 0

    return run_desktop_app(root, browser_only=args.browser, mcp_port=args.mcp_port)


if __name__ == "__main__":
    sys.exit(main())
