#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
viz.py - 把知识库导出为「单文件静态 HTML 可视化面板」的生成器。

读取三层数据（taxonomy.json 分类树 / database/index.json 索引 / database/records/*.json 完整卡片），
聚合成一个完全自包含、可离线 file:// 双击打开的 dashboard.html：
内联 CSS 与 JS，零外部资源，零第三方依赖（只用 Python 标准库）。

Usage:
    python viz.py                          # 默认：读取三层数据，写出 dashboard.html，打印摘要
    python viz.py --out <path>             # 指定输出文件；默认 <SCRIPT_DIR>/dashboard.html
    python viz.py --stats                  # 只把统计结果以 JSON 打印到 stdout（不写文件），退出码 0
    python viz.py --deterministic          # 输出中不写入生成时刻，改为固定串 "deterministic"
    python viz.py --open                   # 生成后尝试用系统默认程序打开（失败不影响退出码）
    python viz.py --min-stale <N>          # 数据陈旧度阈值（天）：以三层数据文件里最新的
                                           # mtime 与生成时刻比较，超过 N 天就在 stats/meta 里
                                           # 打 stale_warning 并在 stdout 告警（不改数据、不改退出码）
    python viz.py --serve [--port 8765]    # 本地实时服务：浏览器打开 http://127.0.0.1:8765/ ，
                                           # 每次请求都现读数据重新渲染；数据变化时页面自动刷新，
                                           # 无需手工重跑脚本。零第三方依赖（纯标准库 http.server）。

约定：
  - 所有路径基于 SCRIPT_DIR，不依赖当前工作目录（CWD）。
  - stdout 只用 ASCII 标记（OK / FAIL / -），不使用装饰性符号（见坑点 OPT-36：Windows 控制台 GBK）。
  - 输出 HTML 内不出现任何外部资源引用；生成后用正则自检并把数量写入 external_refs，非 0 则 FAIL 且不写文件。
"""

import argparse
import datetime as _dt
import io
import json
import re
import sys
import time as _time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

# Ensure UTF-8 output on Windows console
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

SCRIPT_DIR = Path(__file__).resolve().parent
TAXONOMY_FILE = SCRIPT_DIR / "taxonomy.json"
INDEX_FILE = SCRIPT_DIR / "database" / "index.json"
RECORDS_DIR = SCRIPT_DIR / "database" / "records"
DEFAULT_OUT = SCRIPT_DIR / "dashboard.html"

DETERMINISTIC_STAMP = "deterministic"

# ---------------------------------------------------------------------------
# 离线自检：外部资源引用 pattern（HTML 里一条都不许出现）
# 同一组 pattern 也用于对内联 JSON 里来自数据的文本做「无害化转义」，
# 这样 records 原文中的 worker / fetch / url(http 等字样不会污染统计结果。
# ---------------------------------------------------------------------------
EXTERNAL_REF_PATTERNS = (
    r"<script[^>]*\bsrc\s*=",
    r"<link[^>]*\brel\s*=\s*[\"']?stylesheet",
    r"<meta[^>]*\bhttp-equiv\s*=\s*[\"']?\s*refresh\b",
    r"\b(?:src|href|poster|action)\s*=\s*[\"']?//",
    r"\bsrcset\s*=\s*(?:[\"']?(?:https?:)?//|\"[^\"]*[,\s]\s*(?:https?:)?//|'[^']*[,\s]\s*(?:https?:)?//|[^\"'>]*[,\s]\s*(?:https?:)?//)",
    r"@import",
    r"url\(\s*[\"']?(?:https?:)?//",
    r"fetch\s*\(",
    r"XMLHttpRequest",
    r"new\s+Worker\s*\(",
)
_EXTERNAL_REF_RES = [re.compile(p, re.IGNORECASE) for p in EXTERNAL_REF_PATTERNS]
_EXTERNAL_REF_COMBINED_RE = re.compile(
    "|".join(f"(?:{p})" for p in EXTERNAL_REF_PATTERNS),
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def natural_key(text):
    """自然排序 key：OPT-9 < OPT-13 < OPT-139；纯函数，保证同输入同输出。"""
    parts = re.split(r"(\d+)", str(text))
    out = []
    for p in parts:
        if p.isdigit():
            out.append((1, int(p), ""))
        elif p:
            out.append((0, 0, p.lower()))
    return out


def read_json(path):
    with io.open(str(path), "r", encoding="utf-8") as fh:
        return json.load(fh)


def rel_or_abs(path):
    try:
        return str(Path(path).resolve())
    except Exception:
        return str(path)


# ---------------------------------------------------------------------------
# 数据加载
# ---------------------------------------------------------------------------
def load_taxonomy(path=None):
    """taxonomy.json -> 顶层 dict（version / total_entries / domains）。"""
    return read_json(TAXONOMY_FILE if path is None else path)


def load_index(path=None):
    """database/index.json -> {坑点 ID: 索引条目}。"""
    return read_json(INDEX_FILE if path is None else path)


def load_records(records_dir=None):
    """database/records/*.json -> (files 计数, {坑点 ID: 完整卡片})。

    单个文件读失败不影响整体：计入文件数，但跳过其内容（面板只展示读到的部分）。
    """
    records_dir = RECORDS_DIR if records_dir is None else records_dir
    count = 0
    records = {}
    for p in sorted(Path(records_dir).glob("*.json"), key=lambda x: x.name):
        count += 1
        try:
            data = read_json(p)
        except Exception as exc:
            print("- SKIP record %s (%s)" % (p.name, exc.__class__.__name__))
            continue
        if not isinstance(data, dict):
            continue
        rid = str(data.get("id") or p.stem)
        records[rid] = data
    return count, records


# ---------------------------------------------------------------------------
# 聚合
# ---------------------------------------------------------------------------
def scan_taxonomy(taxonomy):
    """遍历 taxonomy，返回 (挂载 ID 集合, 全局 tech 数, 全局 category 数, 骨架树)。

    骨架树里的条目只带 ID 与挂载顺序，标题由 build_payload 用 index/records 填充。
    """
    mounted = set()
    n_tech = 0
    n_cat = 0
    domains = taxonomy.get("domains") or {}
    skeleton = []
    for domain_id in sorted(domains, key=natural_key):
        dom = domains[domain_id] or {}
        tech_stacks = dom.get("tech_stacks") or {}
        techs = []
        for tech_id in sorted(tech_stacks, key=natural_key):
            tech = tech_stacks[tech_id] or {}
            n_tech += 1
            categories = tech.get("categories") or {}
            cats = []
            for cat_id in sorted(categories, key=natural_key):
                cat = categories[cat_id] or {}
                n_cat += 1
                ids = [str(e) for e in (cat.get("entries") or [])]
                for e in ids:
                    mounted.add(e)
                cats.append({
                    "id": str(cat_id),
                    "name": str(cat.get("name") or cat_id),
                    "keywords": [str(k) for k in (cat.get("keywords") or [])],
                    "entries": ids,
                })
            techs.append({
                "id": str(tech_id),
                "name": str(tech.get("name") or tech_id),
                "project_source": str(tech.get("project_source") or ""),
                "slug": str(tech.get("slug") or ""),
                "prefix": str(tech.get("prefix") or ""),
                "categories": cats,
            })
        skeleton.append({
            "id": str(domain_id),
            "name": str(dom.get("name") or domain_id),
            "techs": techs,
        })
    return mounted, n_tech, n_cat, skeleton


def is_superseded(entry):
    tags = (entry or {}).get("tags") or []
    return any(str(t).lower() == "superseded" for t in tags)


def build_stats(taxonomy, index, records_files, mounted, n_tech, n_cat,
                out_size_bytes=0, external_refs=0, staleness=None):
    """--stats 的 JSON 结构（键名逐字照契约）。

    staleness=(days, path, min_stale) 只在给了 --min-stale 时传入；
    此时额外追加 stale_days / min_stale / stale_warning 三个键（不传则完全不出现在输出里，
    这样既有调用方拿到的键集合不变）。
    """
    orphan_ids = sorted(set(index) - set(mounted))
    stats = {
        "total_entries": len(index),
        "records_files": int(records_files),
        "domains": len((taxonomy or {}).get("domains") or {}),
        "tech_stacks": int(n_tech),
        "categories": int(n_cat),
        "mounted": len(set(mounted)),
        "orphans": len(orphan_ids),
        "orphan_ids": orphan_ids,
        "superseded": sum(1 for v in index.values() if is_superseded(v)),
        "projects": len({str((v or {}).get("project") or "") for v in index.values()}),
        "out_size_bytes": int(out_size_bytes),
        "external_refs": int(external_refs),
    }
    if staleness is not None:
        days, newest_path, min_stale = staleness
        stats["stale_days"] = int(days)
        stats["min_stale"] = int(min_stale)
        stats["stale_warning"] = bool(min_stale is not None and days > min_stale)
        stats["stale_newest_source"] = str(newest_path)
    return stats


def build_payload(taxonomy, index, records, records_files, generated_at,
                  out_size_bytes=0, external_refs=0, staleness=None):
    """固定的 window.KB_DATA 结构（除 generated_at 外同输入同输出）。

    所有数字都从传入的数据现算，不硬编码任何计数。
    口径：projects / project_counts / domain_counts / domains 分布全部以
    database/index.json 的 project、domain 字段为准（不是 taxonomy 的 project_source）。

    体积约定（为什么长这样）：index.json 与 records 对 title / project / tags / aliases
    的取值逐条完全相同（基线快照实测 0 差异），原实现把这两份各存一遍，单文件里有近 0.6MB
    是纯重复。现在：
      - entries（来自 index.json）是 title / project / tags / aliases 的唯一副本；
      - details（来自 records）只存 index 没有的长文本，键是 ID 且显式保留 id 字段用于 join；
      - tree 只存挂载关系（每条 {id}），标题在前端用 titleOf(id) 从 entries 取；
      - raw（原始 markdown）不进 payload：它的内容就是 title + 触发条件 + 解法的拼装，
        详情弹窗已用结构化字段完整展示，完整原文指向 database/records/<id>.json。
    """
    mounted, n_tech, n_cat, skeleton = scan_taxonomy(taxonomy)

    tree = []
    for dom in skeleton:
        techs = []
        for tech in dom["techs"]:
            cats = []
            for cat in tech["categories"]:
                # 只留 ID：标题正文在 entries 里已有唯一副本，重复写会白占几十 KB。
                entries = [{"id": eid} for eid in sorted(cat["entries"], key=natural_key)]
                cats.append({
                    "id": cat["id"],
                    "name": cat["name"],
                    "keywords": cat["keywords"],
                    "entries": entries,
                })
            techs.append({
                "id": tech["id"],
                "name": tech["name"],
                "project_source": tech["project_source"],
                "slug": tech["slug"],
                "prefix": tech["prefix"],
                "categories": cats,
            })
        tree.append({"id": dom["id"], "name": dom["name"], "techs": techs})

    entries = {}
    for eid in sorted(index, key=natural_key):
        v = index[eid] or {}
        # 不再写内层 "id"：对象键本身就是 ID，内层再存一份是纯冗余。
        entries[eid] = {
            "title": str(v.get("title") or ""),
            "project": str(v.get("project") or ""),
            "domain": str(v.get("domain") or ""),
            "category": str(v.get("category") or ""),
            "trigger_summary": str(v.get("trigger_summary") or ""),
            "action_summary": str(v.get("action_summary") or ""),
            "verification": str(v.get("verification") or ""),
            "tags": [str(t) for t in (v.get("tags") or [])],
            "aliases": [str(a) for a in (v.get("aliases") or [])],
        }

    details = {}
    for rid in sorted(records, key=natural_key):
        v = records[rid] or {}
        # 键 = ID，但仍显式保留 "id"：调用方（含后续维护者 / 外部脚本）join 时只认字段，
        # 不该依赖「对象键恰好是 ID」这个隐式约定。title/project/tags/aliases/raw 不再存，
        # 那几项 entries 已是唯一副本（基线快照实测逐条相同）。
        details[rid] = {
            "id": str(v.get("id") or rid),
            "trigger_conditions": str(v.get("trigger_conditions") or ""),
            "anti_patterns": str(v.get("anti_patterns") or ""),
            "solutions": str(v.get("solutions") or ""),
            "verification_commands": str(v.get("verification_commands") or ""),
        }

    orphan_ids = sorted(set(index) - set(mounted), key=natural_key)
    orphans = []
    for eid in orphan_ids:
        v = index.get(eid) or {}
        orphans.append({
            "id": eid,
            "title": str(v.get("title") or ""),
            "project": str(v.get("project") or ""),
            "domain": str(v.get("domain") or ""),
            "superseded": is_superseded(v),
        })

    project_counts = {}
    for proj in sorted({str((v or {}).get("project") or "") for v in index.values()}):
        project_counts[proj] = sum(
            1 for v in index.values() if str((v or {}).get("project") or "") == proj)

    domain_counts = {}
    for dom in sorted({str((v or {}).get("domain") or "") for v in index.values()}):
        domain_counts[dom] = sum(
            1 for v in index.values() if str((v or {}).get("domain") or "") == dom)

    stats = build_stats(taxonomy, index, records_files, mounted, n_tech, n_cat,
                        out_size_bytes=out_size_bytes, external_refs=external_refs,
                        staleness=staleness)
    meta = dict(stats)
    meta["generated_at"] = generated_at
    meta["source_files"] = {
        "taxonomy": rel_or_abs(TAXONOMY_FILE),
        "index": rel_or_abs(INDEX_FILE),
        "records_dir": rel_or_abs(RECORDS_DIR),
        "generator": rel_or_abs(Path(__file__).resolve()),
    }

    return {
        "meta": meta,
        "tree": tree,
        "entries": entries,
        "details": details,
        "orphans": orphans,
        "project_counts": project_counts,
        "domain_counts": domain_counts,
    }


# ---------------------------------------------------------------------------
# 内联 JSON
# ---------------------------------------------------------------------------
def escape_for_inline_script(text):
    """把 JSON 文本变成可安全放进 <script> 的文本。

    1) < > & 一律转成 \\u003c \\u003e \\u0026，防止 </script> 提前闭合；
    2) 对数据原文里可能出现的外部资源 pattern 做「首字符转义」无害化
       （records 原文里确实有 new Worker( 与 <script 这类字样）：
       JSON 解析后的值不变，但 HTML 源码中不再出现字面量，自检统计不被污染。
    """
    out = text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return _EXTERNAL_REF_COMBINED_RE.sub(
        lambda m: "\\u%04x" % ord(m.group(0)[0]) + m.group(0)[1:],
        out,
    )


def dumps_inline(obj):
    return escape_for_inline_script(json.dumps(obj, ensure_ascii=False, sort_keys=False))


# ---------------------------------------------------------------------------
# HTML 渲染
# ---------------------------------------------------------------------------
PAGE_CSS = r"""
:root{
  --canvas:linear-gradient(125deg,#edf3fc 0%,#f3f7fb 46%,#ebf6f3 100%);
  --surface:#ffffff; --subcard:#f7f9fc; --subcard-border:#e7edf6;
  --line:#e4eaf3; --line2:#cbd7ea;
  --fg:#18202c; --fg2:#5c6778; --fg3:#8b95a5;
  --primary:#2563eb; --primary-soft:#e8f0fe; --primary-border:#93c5fd;
  --health:#16a34a; --health-soft:#dcfce7;
  --warn:#ea580c; --warn-soft:#ffedd5;
  --teal:#0d9488; --violet:#7c3aed;
  --shadow:0 2px 6px rgba(15,23,42,.03),0 10px 24px rgba(15,23,42,.045);
  --shadow-sm:0 1px 3px rgba(15,23,42,.05);
  --radius:14px; --radius-sm:10px;
  --gbg:radial-gradient(120% 120% at 50% 0%,#f8fbff,#eef4fb 72%);
  --goverlay:rgba(255,255,255,.86);
  --mono:ui-monospace,SFMono-Regular,"SF Mono",Menlo,Consolas,monospace;
  --sans:"Inter",-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei UI",sans-serif;
}
html[data-theme="dark"]{
  --canvas:linear-gradient(125deg,#0d131f 0%,#111827 50%,#0d1a1c 100%);
  --surface:#171e2c; --subcard:#121824; --subcard-border:#232d40;
  --line:#242f43; --line2:#33415c;
  --fg:#eef2f8; --fg2:#9aa6ba; --fg3:#6e7b91;
  --primary:#60a5fa; --primary-soft:#172744; --primary-border:#2b4c82;
  --health:#4ade80; --health-soft:#132e22;
  --warn:#fb923c; --warn-soft:#332014;
  --teal:#2dd4bf; --violet:#a78bfa;
  --shadow:0 2px 8px rgba(0,0,0,.35),0 10px 26px rgba(0,0,0,.28);
  --shadow-sm:0 1px 3px rgba(0,0,0,.35);
  --gbg:radial-gradient(120% 120% at 50% 0%,#131c2e,#0b111d 72%);
  --goverlay:rgba(17,24,39,.84);
}
*{box-sizing:border-box}
html,body{margin:0;padding:0}
body{background:var(--canvas);background-attachment:fixed;color:var(--fg);font:14px/1.6 var(--sans);min-height:100vh;-webkit-font-smoothing:antialiased}
#particleCanvas{position:fixed;inset:0;width:100%;height:100%;z-index:0;pointer-events:none}
header.top,main,footer{position:relative;z-index:1}
a{color:var(--primary)}
::selection{background:var(--primary-soft);color:var(--primary)}
button{position:relative;overflow:hidden;font:550 13px/1.2 var(--sans);color:var(--fg);background:var(--surface);
  border:1px solid var(--line);border-radius:10px;padding:7px 14px;cursor:pointer;box-shadow:var(--shadow-sm);
  transition:border-color .18s cubic-bezier(.23,1,.32,1),color .18s,transform .16s cubic-bezier(.23,1,.32,1),background .18s}
button:hover{border-color:var(--primary-border);color:var(--primary);transform:translateY(-1px)}
button:active{transform:scale(.97)}
button:focus-visible{outline:2px solid var(--primary);outline-offset:2px}
header.top{position:sticky;top:0;z-index:20;padding:14px 24px 12px;
  background:var(--goverlay);backdrop-filter:blur(12px);-webkit-backdrop-filter:blur(12px);
  border-bottom:1px solid var(--line);box-shadow:var(--shadow-sm)}
header.top .head-row{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:10px}
header.top h1{margin:0;font:750 18px/1.25 var(--sans);letter-spacing:-.02em;color:var(--fg);
  display:flex;align-items:center;gap:10px;flex-wrap:wrap}
header.top h1 .dot{width:10px;height:10px;border-radius:50%;background:linear-gradient(135deg,#2563eb,#3b82f6);
  box-shadow:0 0 0 3px var(--primary-soft)}
header.top h1 small{color:var(--fg3);font:500 12px/1 var(--mono);margin-left:4px}
.status{font:650 11px/1 var(--mono);padding:4px 10px;border-radius:999px;border:1px solid var(--line)}
.status.ok{color:var(--health);border-color:transparent;background:var(--health-soft)}
.status.warn{color:var(--warn);border-color:transparent;background:var(--warn-soft)}
.theme-pill{display:inline-flex;align-items:center;gap:8px;padding:5px 10px 5px 12px;border-radius:999px;
  border:1px solid var(--line);background:var(--surface);color:var(--fg2);font:550 12.5px/1 var(--sans);cursor:pointer;box-shadow:var(--shadow-sm)}
.theme-pill:hover{border-color:var(--primary-border);color:var(--primary)}
.uv-switch{width:38px;height:20px;border-radius:999px;background:#dbe6f7;border:1px solid var(--line);position:relative;display:inline-block;transition:background .22s}
.uv-switch::after{content:"";position:absolute;top:2px;left:2px;width:14px;height:14px;border-radius:50%;
  background:linear-gradient(135deg,#f59e0b,#fbbf24);transition:transform .24s cubic-bezier(.34,1.56,.64,1),background .22s}
html[data-theme="dark"] .uv-switch{background:#1e293b;border-color:var(--primary-border)}
html[data-theme="dark"] .uv-switch::after{transform:translateX(18px);background:linear-gradient(135deg,#60a5fa,#818cf8)}
.toolbar{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.toolbar input#q{flex:1 1 320px;min-width:200px;color:var(--fg);font:13.5px/1.3 var(--sans);
  background:var(--subcard);border:1px solid var(--line);border-radius:10px;padding:8px 13px;
  transition:border-color .18s,box-shadow .18s,background .18s}
.toolbar input#q::placeholder{color:var(--fg3)}
.toolbar input#q:focus{background:var(--surface);border-color:var(--primary);outline:none;box-shadow:0 0 0 3px var(--primary-soft)}
.toolbar .hits{color:var(--primary);font:650 12.5px/1 var(--mono);white-space:nowrap}
main{padding:18px 24px 56px;max-width:1480px;margin:0 auto}
section{margin-bottom:22px}
h2{font:750 14px/1.4 var(--sans);margin:0 0 12px;color:var(--fg);display:flex;align-items:center;gap:8px}
h2 .sub{color:var(--fg3);font-weight:500;font-size:12px}
/* ---------- 统计卡片（对齐桌面端 KPI 风格） ---------- */
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px}
.card{position:relative;padding:14px 16px;border:1px solid var(--line);border-radius:var(--radius);
  background:var(--surface);box-shadow:var(--shadow);
  transition:transform .2s cubic-bezier(.23,1,.32,1),border-color .2s,box-shadow .2s}
.card:hover{transform:translateY(-2px);border-color:var(--primary-border)}
.card .k{color:var(--fg2);font:550 12px/1.3 var(--sans)}
.card .v{font:750 24px/1.15 var(--sans);font-variant-numeric:tabular-nums;margin-top:4px;color:var(--fg);letter-spacing:-.02em}
.card.warn .v{color:var(--warn)}
.card.ok .v{color:var(--health)}
.card.time .v{font:500 12px/1.5 var(--mono);color:var(--fg2);word-break:break-all}
/* ---------- 分布图 ---------- */
.charts{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:14px}
.chart{border:1px solid var(--line);border-radius:var(--radius);padding:16px 18px;background:var(--surface);box-shadow:var(--shadow)}
.chart h2{margin-bottom:8px;font-size:14px}
.chart .total{color:var(--fg3);font:550 11.5px/1 var(--mono);margin-bottom:10px;padding-bottom:8px;border-bottom:1px solid var(--line)}
.bar{display:grid;grid-template-columns:minmax(90px,28%) 1fr auto;gap:10px;align-items:center;margin:5px 0;
  cursor:pointer;border-radius:8px;padding:3px 6px;margin-left:-6px;margin-right:-6px;transition:background .14s}
.bar:hover{background:var(--primary-soft)}
.bar .lbl{color:var(--fg2);font-size:12.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.bar .track{background:var(--subcard);border:1px solid var(--subcard-border);border-radius:999px;height:7px;overflow:hidden}
.bar .fill{height:100%;border-radius:999px;background:linear-gradient(90deg,var(--primary),#60a5fa);transition:width .4s cubic-bezier(.23,1,.32,1)}
.bar.dom .fill{background:linear-gradient(90deg,var(--health),#34d399)}
.bar .num{font:650 12px/1 var(--mono);color:var(--primary);min-width:38px;text-align:right;font-variant-numeric:tabular-nums}
.bar.dom .num{color:var(--health)}
/* ---------- 搜索结果 ---------- */
.results{border:1px solid var(--line);border-radius:var(--radius);overflow:hidden;background:var(--surface);box-shadow:var(--shadow)}
.row{display:grid;grid-template-columns:124px 1fr;gap:10px;padding:11px 15px;width:100%;text-align:left;
  background:transparent;border:0;border-bottom:1px solid var(--line);border-radius:0;box-shadow:none;cursor:pointer;transition:background .14s}
.row:last-child{border-bottom:0}
.row:hover{background:var(--primary-soft);transform:none;border-color:var(--line)}
.row .rid{font:700 11.5px/1.4 var(--mono);color:var(--primary);white-space:nowrap}
.row .rt{color:var(--fg);font-weight:600}
.row .rm{color:var(--fg2);font-size:12px;margin-top:2px}
.row .tag,.leaf .tag{color:var(--warn);font:600 10.5px/1.4 var(--mono);background:var(--warn-soft);border-radius:5px;padding:1px 6px;margin-left:6px}
/* ---------- 知识树 ---------- */
details.node{margin:6px 0}
details.node>summary{cursor:pointer;list-style:none;padding:9px 14px;border-radius:var(--radius-sm);
  display:flex;align-items:center;gap:9px;border:1px solid var(--line);background:var(--surface);box-shadow:var(--shadow-sm);
  transition:border-color .16s,background .16s}
details.node>summary::-webkit-details-marker{display:none}
details.node>summary:before{content:"+";font:700 13px/1 var(--mono);color:var(--primary);width:13px}
details.node[open]>summary:before{content:"\25BE";font-size:11px}
details.node>summary:hover{border-color:var(--primary-border);background:var(--primary-soft)}
details.node>summary .nm{font-weight:650;color:var(--fg)}
details.node>summary .cnt{margin-left:auto;font:650 11.5px/1 var(--mono);color:var(--primary);
  padding:3px 9px;border-radius:999px;background:var(--primary-soft);font-variant-numeric:tabular-nums;white-space:nowrap}
details.node>summary .slug{font:500 11px/1 var(--mono);color:var(--fg3)}
details.d1>summary{border-left:3px solid var(--primary)}
details.d2>summary{border-left:3px solid var(--teal)}
details.d3>summary{border-left:3px solid var(--violet)}
.kids{margin:4px 0 8px 16px;padding-left:12px;border-left:1px solid var(--line)}
.leaves{margin:6px 0 4px 2px}
.leaf{display:block;width:100%;text-align:left;background:var(--surface);border:1px solid transparent;border-radius:8px;
  padding:7px 11px;margin:3px 0;box-shadow:none;cursor:pointer;font-size:13px;transition:background .14s,border-color .14s}
.leaf:hover{background:var(--primary-soft);border-color:var(--primary-border);transform:none}
.leaf .lid{font:700 11.5px/1.4 var(--mono);color:var(--primary);margin-right:8px}
.leaf .lt{color:var(--fg)}
.leaf.sup .lid{color:var(--warn)}
.kw{color:var(--fg3);font:400 11.5px/1.6 var(--mono);margin:4px 0 4px 6px}
/* ---------- 未挂载 / 健康态 ---------- */
.orphanbox{border:1px solid var(--line);border-radius:var(--radius);padding:14px 16px;background:var(--surface);box-shadow:var(--shadow)}
.orphanbox.warn{border-color:var(--warn);background:var(--warn-soft)}
.orphanbox p.note{color:var(--fg2);font-size:13px;margin:0 0 8px}
.orphanbox.ok p.note{color:var(--health);font-weight:600;margin:0}
/* ---------- 详情弹窗 ---------- */
.overlay{position:fixed;inset:0;background:rgba(15,23,42,.45);display:none;z-index:60;
  padding:30px 16px;overflow:auto;backdrop-filter:blur(5px);-webkit-backdrop-filter:blur(5px)}
.overlay.on{display:block;animation:fade .18s cubic-bezier(.23,1,.32,1)}
@keyframes fade{from{opacity:0}to{opacity:1}}
.modal{position:relative;background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);
  max-width:920px;margin:0 auto;padding:20px 24px 24px;box-shadow:0 24px 60px rgba(15,23,42,.24);
  animation:slide .22s cubic-bezier(.23,1,.32,1)}
@keyframes slide{from{opacity:0;transform:translateY(10px) scale(.97)}to{opacity:1;transform:none}}
.modal h3{margin:0 0 4px;font-size:19px;color:var(--fg);font-weight:750;letter-spacing:-.02em}
.modal .mid{font:650 12px/1.4 var(--mono);color:var(--primary);margin-bottom:10px}
.modal .hd{display:flex;align-items:flex-start;gap:12px}
.modal .hd .sp{flex:1}
.modal-actions{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0 12px}
.modal-actions button{padding:5px 11px;font-size:12px;border-radius:8px}
.modal-actions button.copied{color:var(--health);border-color:var(--health);background:var(--health-soft)}
.field{margin:12px 0;padding-top:10px;border-top:1px solid var(--line)}
.field .fk{color:var(--fg3);font:700 11.5px/1.4 var(--sans);margin-bottom:5px}
.field .fv{color:var(--fg);white-space:pre-wrap;word-break:break-word;background:var(--subcard);
  border:1px solid var(--subcard-border);border-radius:10px;padding:10px 13px;font-size:13.5px}
.field .fv.mono,.mono{font:400 12.5px/1.6 var(--mono);color:var(--primary)}
.chips{display:flex;flex-wrap:wrap;gap:6px}
.chip{background:var(--subcard);border:1px solid var(--line);border-radius:999px;padding:2px 10px;font:500 12px/1.6 var(--mono);color:var(--fg2)}
.empty{color:var(--fg3);font-size:13px;padding:12px}
.hidden{display:none !important}
/* ---------- 视图切换 tab ---------- */
.tabs{display:flex;gap:6px;align-items:center;margin:0 0 12px;flex-wrap:wrap}
.tab{font:600 13px/1.2 var(--sans);padding:8px 16px;border-radius:10px;border:1px solid var(--line);
  background:var(--surface);color:var(--fg2);box-shadow:var(--shadow-sm)}
.tab:hover{color:var(--primary);border-color:var(--primary-border)}
.tab.active{color:#fff;background:linear-gradient(135deg,var(--primary),#4f46e5);border-color:transparent;
  box-shadow:0 4px 12px rgba(37,99,235,.25)}
/* ---------- 力导向图谱 ---------- */
.gwrap{position:relative;border:1px solid var(--line);border-radius:var(--radius);overflow:hidden;
  background:var(--gbg);box-shadow:var(--shadow)}
canvas#kbgraph{display:block;width:100%;height:min(74vh,720px);min-height:420px;cursor:grab;touch-action:none;outline:none}
canvas#kbgraph:focus-visible{box-shadow:inset 0 0 0 2px var(--primary)}
.gbar{position:absolute;left:12px;top:12px;display:flex;gap:6px;flex-wrap:wrap;z-index:5}
.gbar button{font:550 12px/1 var(--sans);padding:6px 11px;border-radius:8px;background:var(--goverlay);
  backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);border:1px solid var(--line)}
.glegend{position:absolute;right:12px;top:12px;z-index:5;display:flex;flex-wrap:wrap;gap:10px;
  padding:7px 12px;border:1px solid var(--line);border-radius:10px;background:var(--goverlay);
  backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);font:550 11.5px/1.4 var(--sans);color:var(--fg2);max-width:62%}
.glegend .li{display:flex;align-items:center;gap:5px}
.glegend .sw{width:9px;height:9px;border-radius:50%;display:inline-block;background:currentColor}
.gstat{position:absolute;left:12px;bottom:12px;z-index:5;font:600 11px/1.4 var(--mono);color:var(--fg2);
  padding:5px 10px;border:1px solid var(--line);border-radius:8px;background:var(--goverlay);backdrop-filter:blur(8px)}
.ghint{position:absolute;right:12px;bottom:12px;z-index:5;font:500 11px/1.45 var(--sans);color:var(--fg3);
  text-align:right;max-width:52%;background:var(--goverlay);padding:5px 10px;border-radius:8px;border:1px solid var(--line)}
details.d3.zero>summary{opacity:.6}
details.d3.zero>summary:hover{opacity:1}
details.d3.zero .cnt{color:var(--warn);background:var(--warn-soft)}
footer{color:var(--fg3);font:400 12px/1.6 var(--sans);padding:20px 24px;border-top:1px solid var(--line);text-align:center}
code{font-family:var(--mono);background:var(--primary-soft);border-radius:5px;padding:1px 5px;font-size:12px;color:var(--primary)}
@media (max-width:900px){
  .charts{grid-template-columns:1fr}
  .cards{grid-template-columns:repeat(auto-fit,minmax(132px,1fr))}
}
@media (max-width:600px){
  .cards{grid-template-columns:repeat(auto-fit,minmax(112px,1fr));gap:9px}
  .card .v{font-size:20px}
  .bar{grid-template-columns:minmax(64px,34%) 1fr auto;gap:6px}
  .row{grid-template-columns:1fr;gap:3px}
  .toolbar input#q{flex:1 1 100%}
  main{padding:14px 12px 48px}
  .modal{padding:16px}
}
@media (prefers-reduced-motion:reduce){
  *,*::before,*::after{animation:none !important;transition-duration:.01ms !important}
}
"""


PAGE_JS = r"""
"use strict";
var D = window.KB_DATA;
var pathOf = {};            // id -> {domain, tech, category}
function el(tag, cls, txt){
  var n = document.createElement(tag);
  if (cls) n.className = cls;
  if (txt !== undefined && txt !== null) n.textContent = String(txt);
  return n;
}
function $(sel){ return document.querySelector(sel); }

/* ---------- entries / details 取值助手 ----------
   payload 里去重后：entries 是 title/tags/aliases 的唯一副本，details 只有长文本，
   tree 只有 {id}。所有「标题 / 是否 superseded」都必须经这里取，别再碰 details。
   漏改任何一处就是 undefined —— 这也是全文件统一走这两个函数的理由。 */
function titleOf(id){
  var e = D.entries[id];
  return (e && e.title) || "(index.json 无此条目)";
}
function isSup(id){
  var t = D.entries[id] && D.entries[id].tags;
  if (!t) return false;
  for (var i = 0; i < t.length; i++){
    if (String(t[i]).toLowerCase() === "superseded") return true;
  }
  return false;
}

/* ---------- 统计卡片 ---------- */
function renderStats(){
  var m = D.meta, box = $("#cards");
  var items = [
    ["总条数 (index.json)", m.total_entries, ""],
    ["领域数 (taxonomy)", m.domains, ""],
    ["技术栈数", m.tech_stacks, ""],
    ["分类数", m.categories, ""],
    ["来源项目数", m.projects, ""],
    ["已挂载 ID 数", m.mounted, ""],
    ["未挂载 / 待归类", m.orphans, m.orphans > 0 ? "warn" : "ok"],
    ["已并入历史条目", m.superseded, ""],
    ["records 文件数", m.records_files, ""],
    ["外部资源引用", m.external_refs, m.external_refs > 0 ? "warn" : "ok"]
  ];
  // 只在给了 --min-stale 时出现（meta 里没有 stale_days 就不加，默认面板布局不变）
  if (m.stale_days !== undefined && m.stale_days !== null){
    items.push(["数据陈旧度 (天)", m.stale_days, m.stale_warning ? "warn" : "ok"]);
  }
  items.forEach(function(it){
    var c = el("div", "card " + it[2]);
    c.appendChild(el("div", "k", it[0]));
    c.appendChild(el("div", "v", it[1]));
    box.appendChild(c);
  });
  var t = el("div", "card time");
  t.appendChild(el("div", "k", "生成时间"));
  t.appendChild(el("div", "v", m.generated_at));
  box.appendChild(t);
  var s = el("div", "card time");
  s.appendChild(el("div", "k", "输出字节数 / 来源"));
  s.appendChild(el("div", "v", String(m.out_size_bytes) + " bytes"));
  s.appendChild(el("div", "k", ""));
  s.lastChild.textContent = Object.keys(m.source_files).map(function(k){
    return k + "=" + m.source_files[k];
  }).join("  ");
  box.appendChild(s);
  var st = $("#status");
  var bad = m.orphans > 0 || m.external_refs > 0;
  st.className = "status " + (bad ? "warn" : "ok");
  st.textContent = bad
    ? ("WARN " + m.orphans + " UNMOUNTED / " + m.external_refs + " EXT-REF")
    : ("ALL MOUNTED " + m.mounted + " / " + m.total_entries + " - EXT-REF 0");
}

/* ---------- 条形图（纯 CSS 宽度百分比） ---------- */
function barChart(host, counts, cls){
  var total = 0, rows = [];
  Object.keys(counts).forEach(function(k){ total += counts[k]; rows.push([k, counts[k]]); });
  rows.sort(function(a,b){ return b[1]-a[1] || (a[0]<b[0] ? -1 : 1); });
  var max = rows.length ? rows[0][1] : 1;
  host.appendChild(el("div","total","合计 " + total + " 条 · " + rows.length + " 组"));
  rows.forEach(function(r){
    var line = el("div", "bar " + cls);
    line.title = "点击按「" + r[0] + "」筛选";
    var lbl = el("div","lbl", r[0] || "(空)");
    lbl.title = r[0];
    var track = el("div","track"), fill = el("div","fill");
    fill.style.width = (100 * r[1] / max).toFixed(2) + "%";
    track.appendChild(fill);
    line.appendChild(lbl); line.appendChild(track); line.appendChild(el("div","num",r[1]));
    line.addEventListener("click", function(){
      if (!r[0]) return;
      $("#q").value = r[0];
      runSearch();
      $("#results").scrollIntoView({behavior: "smooth", block: "nearest"});
    });
    host.appendChild(line);
  });
}
function renderCharts(){
  barChart($("#chart-project"), D.project_counts, "proj");
  barChart($("#chart-domain"), D.domain_counts, "dom");
}

/* ---------- 知识树 ---------- */
function renderTree(){
  var host = $("#tree");
  D.tree.forEach(function(dom){
    var dsum = 0;
    var det1 = el("details","node d1");
    var s1 = el("summary");
    s1.appendChild(el("span","nm","领域 · " + dom.name));
    s1.appendChild(el("span","slug", dom.id));
    det1.appendChild(s1);
    var kids1 = el("div","kids");
    dom.techs.forEach(function(tech){
      var tsum = 0;
      var det2 = el("details","node d2");
      var s2 = el("summary");
      s2.appendChild(el("span","nm","技术栈 · " + tech.name));
      s2.appendChild(el("span","slug", tech.slug + " / " + tech.prefix));
      det2.appendChild(s2);
      var kids2 = el("div","kids");
      tech.categories.forEach(function(cat){
        var cn = cat.entries.length;
        tsum += cn; dsum += cn;
        var det3 = el("details","node d3" + (cn ? "" : " zero"));
        var s3 = el("summary");
        s3.appendChild(el("span","nm","分类 · " + cat.name));
        s3.appendChild(el("span","cnt", cn + " 条"));
        det3.appendChild(s3);
        if (cat.keywords.length){
          det3.appendChild(el("p","kw","关键词: " + cat.keywords.join(", ")));
        }
        var leaves = el("div","leaves");
        cat.entries.forEach(function(e){
          var id = e.id;                        // tree 里每条只有 ID，标题/superseded 从 entries 取
          var sup = isSup(id);
          pathOf[id] = {domain: dom.name, tech: tech.name, category: cat.name};
          var b = el("button","leaf" + (sup ? " sup" : ""));
          b.appendChild(el("span","lid", id));
          b.appendChild(el("span","lt", titleOf(id)));
          if (sup) b.appendChild(el("span","tag","已并入历史条目"));
          b.addEventListener("click", function(){ openDetail(id); });
          leaves.appendChild(b);
        });
        if (!cn) leaves.appendChild(el("div","empty","（本分类当前无挂载条目）"));
        det3.appendChild(leaves);
        kids2.appendChild(det3);
      });
      s2.appendChild(el("span","cnt", tsum + " 条"));
      det2.appendChild(kids2);
      kids1.appendChild(det2);
    });
    s1.appendChild(el("span","cnt", dsum + " 条"));
    det1.appendChild(kids1);
    host.appendChild(det1);
  });
}

/* ---------- 未挂载区块（0 条时显示健康态） ---------- */
function renderOrphans(){
  var host = $("#orphans");
  if (!D.orphans.length){
    host.classList.add("ok");
    host.appendChild(el("p","note","\u25CF 健康态：index.json 的 " + D.meta.total_entries +
      " 条已全部挂载到 taxonomy.json，无待归类条目。"));
    return;
  }
  host.classList.add("warn");
  host.appendChild(el("p","note",
    "以下 " + D.orphans.length + " 条存在于 database/index.json，但 taxonomy.json 未挂载（待归类）。" +
    "其中标注「已并入历史条目」的属于 superseded，不是遗漏。"));
  D.orphans.forEach(function(o){
    var b = el("button","row");
    b.appendChild(el("span","rid", o.id));
    var wrap = el("div");
    var t = el("div","rt", o.title);
    if (o.superseded) t.appendChild(el("span","tag","已并入历史条目"));
    wrap.appendChild(t);
    wrap.appendChild(el("div","rm","项目: " + (o.project||"-") + "  |  领域(index): " + (o.domain||"-")));
    b.appendChild(wrap);
    b.addEventListener("click", function(){ openDetail(o.id); });
    host.appendChild(b);
  });
}

/* ---------- 搜索 ---------- */
function norm(s){ return String(s == null ? "" : s).toLowerCase(); }
function natKey(s){
  // 自然排序：前缀 + 数字 + 字母尾，使 OPT-139b 紧跟 OPT-139，而不是排到 OPT-14 之后
  var parts = String(s).split(/(\d+)/), out = [];
  for (var i = 0; i < parts.length; i++){
    var p = parts[i];
    if (!p) continue;
    if (/^\d+$/.test(p)) out.push({n: parseFloat(p)});
    else out.push({n: -1, s: p.toLowerCase()});
  }
  return out;
}
function natCmp(a, b){
  var ka = natKey(a), kb = natKey(b);
  for (var i = 0; i < Math.max(ka.length, kb.length); i++){
    var x = ka[i], y = kb[i];
    if (x === undefined) return -1;
    if (y === undefined) return 1;
    if (x.n !== y.n) return x.n < y.n ? -1 : 1;
    if (x.s !== undefined && y.s !== undefined && x.s !== y.s) return x.s < y.s ? -1 : 1;
  }
  return 0;
}
function hayOf(id, e){
  return norm([id, e.title, e.project, e.domain, e.category,
               e.trigger_summary, e.action_summary, e.verification,
               (e.tags||[]).join(" "), (e.aliases||[]).join(" ")].join("\n"));
}
function runSearch(){
  var q = $("#q").value.trim();
  var host = $("#results");
  host.textContent = "";
  if (!q){
    $("#hits").textContent = "";
    host.appendChild(el("div","results-empty",""));
    host.className = "results";
    return;
  }
  host.className = "results";
  var tokens = q.toLowerCase().split(/\s+/).filter(function(t){ return t.length; });
  var ids = Object.keys(D.entries);
  var found = [];
  ids.forEach(function(id){
    var h = hayOf(id, D.entries[id]);
    var ok = tokens.every(function(t){ return h.indexOf(t) >= 0; });
    if (ok) found.push(id);
  });
  found.sort(natCmp);
  $("#hits").textContent = "命中 " + found.length + " / " + ids.length + " 条";
  if (!found.length){
    host.appendChild(el("div","empty","无匹配条目。可尝试更短的关键词，或只用 ID / 标签。"));
    return;
  }
  found.slice(0, 200).forEach(function(id){
    var e = D.entries[id];
    var b = el("button","row");
    b.appendChild(el("span","rid", id));
    var wrap = el("div");
    wrap.appendChild(el("div","rt", e.title));
    wrap.appendChild(el("div","rm", "项目: " + (e.project||"-") +
      "  |  触发: " + (e.trigger_summary||"-") +
      "  |  解法: " + (e.action_summary||"-")));
    b.appendChild(wrap);
    b.addEventListener("click", function(){ openDetail(id); });
    host.appendChild(b);
  });
  if (found.length > 200){
    host.appendChild(el("div","empty","仅显示前 200 条；请缩小关键词范围。"));
  }
}

/* ---------- 详情面板 ---------- */
function rawLite(id, e, d){
  // raw 原文不进 payload（它等于 title+触发+解法的拼装，内联约 0.3MB）。
  // 但「原始条目」这栏不能空着：这里按源文件里的真实排版就地重拼一条，
  // 形如 "- **N 标题**：触发条件。**怎么做**：解法"，与 records/<id>.json 的 raw 一致。
  var parts = [];
  parts.push("- **" + ((e && e.title) || "(无标题)") + "**：" +
             ((d && d.trigger_conditions) || (e && e.trigger_summary) || "（空）"));
  if (d && d.solutions) parts.push("**怎么做**：" + d.solutions);
  if (d && d.anti_patterns) parts.push("**反模式**：" + d.anti_patterns);
  if (d && d.verification_commands) parts.push("**怎么验证**：" + d.verification_commands);
  parts.push("");
  parts.push("（以上按结构化字段重拼；原文见 database/records/" + id + ".json）");
  return parts.join("\n");
}
function fieldBox(key, label, value, mono){
  var f = el("div","field");
  f.appendChild(el("div","fk", label));
  f.appendChild(el("div","fv" + (mono ? " mono" : ""), (value && String(value).trim()) ? value : "（空）"));
  return f;
}
function chipBox(label, arr){
  var f = el("div","field");
  f.appendChild(el("div","fk", label));
  if (!arr || !arr.length){ f.appendChild(el("div","fv","（空）")); return f; }
  var box = el("div","chips");
  arr.forEach(function(t){ box.appendChild(el("span","chip", t)); });
  f.appendChild(box);
  return f;
}
function copyText(text, btn){
  var val = String(text || "");
  if (!val) return;
  function done(){
    if (!btn) return;
    var old = btn.textContent;
    btn.textContent = "已复制";
    btn.classList.add("copied");
    setTimeout(function(){ btn.textContent = old; btn.classList.remove("copied"); }, 1200);
  }
  function fallback(){
    var ta = document.createElement("textarea");
    ta.value = val; ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select();
    try { document.execCommand("copy"); done(); } catch(_e){}
    document.body.removeChild(ta);
  }
  if (navigator.clipboard && navigator.clipboard.writeText){
    navigator.clipboard.writeText(val).then(done, fallback);
  } else {
    fallback();
  }
}
function openDetail(id){
  // e = index 条目（标题/项目/tags/aliases 唯一来源）；d = records 卡片（只有长文本）
  var e = D.entries[id] || null;
  var d = D.details[id] || null;
  var body = $("#modal-body");
  body.textContent = "";
  body.appendChild(el("h3", null, (e && e.title) || "(index.json / records 均无此条目)"));
  body.appendChild(el("div","mid", id + (d ? "" : "  (records/ 未找到完整卡片，仅索引条目)")));
  var acts = el("div", "modal-actions");
  var bId = el("button", null, "复制 ID");
  bId.addEventListener("click", function(){ copyText(id, bId); });
  acts.appendChild(bId);
  var solText = (d && d.solutions) || (e && e.action_summary) || "";
  if (solText){
    var bSol = el("button", null, "复制解法");
    bSol.addEventListener("click", function(){ copyText(solText, bSol); });
    acts.appendChild(bSol);
  }
  var verText = (d && d.verification_commands) || (e && e.verification) || "";
  if (verText){
    var bVer = el("button", null, "复制验证");
    bVer.addEventListener("click", function(){ copyText(verText, bVer); });
    acts.appendChild(bVer);
  }
  var bLoc = el("button", null, "图谱定位");
  bLoc.addEventListener("click", function(){
    closeDetail();
    setView("graph");
    if (GRAPH.focusEntry) GRAPH.focusEntry(id);
  });
  acts.appendChild(bLoc);
  body.appendChild(acts);
  var meta = el("div","field");
  meta.appendChild(el("div","fk","项目 / 领域 / 技术栈 / 分类"));
  var p = pathOf[id] || {domain: (e && e.domain) || "-", tech: "（taxonomy 未挂载）", category: (e && e.category) || "-"};
  meta.appendChild(el("div","fv","项目: " + ((e && e.project) || "-") + "\n领域: " + p.domain +
    "\n技术栈: " + p.tech + "\n分类: " + p.category));
  body.appendChild(meta);
  if (e){
    body.appendChild(fieldBox("t","触发摘要 (index)", e.trigger_summary));
    body.appendChild(fieldBox("a","解法摘要 (index)", e.action_summary));
    body.appendChild(fieldBox("v","验证 (index)", e.verification));
  }
  if (d){
    body.appendChild(fieldBox("tc","触发条件", d.trigger_conditions));
    body.appendChild(fieldBox("ap","反模式", d.anti_patterns));
    body.appendChild(fieldBox("s","解法", d.solutions));
    body.appendChild(fieldBox("vc","验证命令", d.verification_commands, true));
  }
  if (e){
    body.appendChild(chipBox("tags", e.tags));
    body.appendChild(chipBox("aliases", e.aliases));
  }
  // raw 不再内联，但这一栏必须有内容：用结构化字段就地重拼 + 给出源文件路径。
  body.appendChild(fieldBox("r","原始条目 raw（按字段重拼）", rawLite(id, e, d), true));
  $("#overlay").classList.add("on");
  $("#close-detail").focus();
}
function closeDetail(){ $("#overlay").classList.remove("on"); }

/* ---------- 展开 / 折叠（树视图） ---------- */
function setAll(open){
  var list = document.querySelectorAll("#tree details.node");
  for (var i = 0; i < list.length; i++){ list[i].open = open; }
}

/* ===========================================================================
   力导向知识图谱：纯手写 Canvas 2D，零外部库
   - 只对「当前可见节点」做模拟；n<=220 用全对斥力，更大时走均匀网格邻域截断
   - 库仑斥力 + 边弹簧引力 + 向心重力 + 速度阻尼；动能低于阈值自动停 rAF
   - 渲染在屏幕坐标系里做（自己维护 k/ox/oy），避免 ctx.scale 影响线宽与字号
   =========================================================================== */
var GRAPH = (function(){
  var THEME_COLORS = {
    light: ["#2563eb", "#0d9488", "#7c3aed", "#16a34a"],
    dark:  ["#60a5fa", "#2dd4bf", "#a78bfa", "#4ade80"]
  };
  function isDark(){ return document.documentElement.getAttribute("data-theme") === "dark"; }
  var LEVEL = [
    {r:17,   color:THEME_COLORS.light[0], name:"领域"},
    {r:11.5, color:THEME_COLORS.light[1], name:"技术栈"},
    {r:8,    color:THEME_COLORS.light[2], name:"分类"},
    {r:4,    color:THEME_COLORS.light[3], name:"条目"}
  ];
  var PHYS = {repel:1450, spring:0.021, damp:0.85, gravity:0.0024,
              rest:[172,108,58], maxV:17, stopKE:0.05, cutoff:220, cell:150};

  var seed = 20261120;
  function rnd(){ seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed / 0x7fffffff; }
  function rgba(hex, a){
    var v = parseInt(hex.slice(1), 16);
    return "rgba(" + ((v>>16)&255) + "," + ((v>>8)&255) + "," + (v&255) + "," + a + ")";
  }

  var nodes = {}, order = [];
  function add(id, level, label, parent, extra){
    var n = {id:id, level:level, label:label, parent:parent, kids:[],
             r:LEVEL[level].r, color:LEVEL[level].color,
             x:0, y:0, vx:0, vy:0, open:false, pinned:false};
    if (extra){ for (var k in extra) n[k] = extra[k]; }
    nodes[id] = n; order.push(n);
    if (parent && nodes[parent]) nodes[parent].kids.push(id);
    return n;
  }
  D.tree.forEach(function(dom, di){
    var did = "n0:" + dom.id;
    var a = add(did, 0, dom.name, null, {path:dom.id});
    var ang = (di / Math.max(1, D.tree.length)) * Math.PI * 2;
    a.x = Math.cos(ang) * 250; a.y = Math.sin(ang) * 250;
    dom.techs.forEach(function(tech){
      var tid = did + "|n1:" + tech.id;
      var b = add(tid, 1, tech.name, did, {slug:tech.slug});
      b.x = a.x + (rnd()-0.5)*70; b.y = a.y + (rnd()-0.5)*70;
      tech.categories.forEach(function(cat){
        var cid = tid + "|n2:" + cat.id;
        var c = add(cid, 2, cat.name, tid, {count:cat.entries.length});
        c.x = b.x + (rnd()-0.5)*54; c.y = b.y + (rnd()-0.5)*54;
        cat.entries.forEach(function(e){
          // 节点只留 entry id + superseded：标题只在画布上以标签形式画 id，不需要全量标题
          var n = add(cid + "|n3:" + e.id, 3, e.id, cid, {entry:e.id, sup:isSup(e.id)});
          n.x = c.x + (rnd()-0.5)*40; n.y = c.y + (rnd()-0.5)*40;
        });
      });
    });
  });

  var visible = [], visEdges = [];
  function recompute(){
    visible = []; visEdges = [];
    function walk(n){
      visible.push(n);
      if (n.open) n.kids.forEach(function(k){ var c = nodes[k]; visEdges.push([n, c]); walk(c); });
    }
    order.forEach(function(n){ if (n.level === 0) walk(n); });
    return visible;
  }

  var cv, ctx, dpr = 1, W = 0, H = 0;
  var view = {k:1, ox:0, oy:0};
  var hover = null, drag = null, pan = null, running = false, settle = 0;
  var perf = {frames:0, lastMs:0, avgMs:0, maxMs:0, totalMs:0};

  function screenR(n){ return Math.max(2, n.r * view.k); }
  function screenOf(n){ return {x: n.x * view.k + view.ox, y: n.y * view.k + view.oy}; }
  function worldOf(sx, sy){ return {x: (sx - view.ox) / view.k, y: (sy - view.oy) / view.k}; }
  function neighbors(n){
    var s = {}; s[n.id] = 1;
    n.kids.forEach(function(k){ s[k] = 1; });
    if (n.parent) s[n.parent] = 1;
    return s;
  }

  /* ---- 物理 ---- */
  function repel(a, b){
    var dx = b.x - a.x, dy = b.y - a.y, d2 = dx*dx + dy*dy;
    if (d2 < 0.02){ dx = rnd() - 0.5; dy = rnd() - 0.5; d2 = dx*dx + dy*dy + 0.02; }
    var d = Math.sqrt(d2);
    var f = PHYS.repel * (a.r + b.r) / (d2 * 22);
    var fx = dx / d * f, fy = dy / d * f;
    a.vx -= fx; a.vy -= fy; b.vx += fx; b.vy += fy;
  }
  function gridRepel(vs){
    var cs = PHYS.cell, map = {}, i;
    for (i = 0; i < vs.length; i++){
      var v = vs[i], key = Math.floor(v.x / cs) + "," + Math.floor(v.y / cs);
      (map[key] || (map[key] = [])).push(i);
    }
    var dirs = [[0,0],[1,0],[-1,1],[0,1],[1,1]];
    for (var key2 in map){
      var pp = key2.split(","), cx = +pp[0], cy = +pp[1], cell = map[key2];
      for (var q = 0; q < dirs.length; q++){
        var other = map[(cx + dirs[q][0]) + "," + (cy + dirs[q][1])];
        if (!other) continue;
        for (var a = 0; a < cell.length; a++){
          for (var b = 0; b < other.length; b++){
            if (q === 0 && cell[a] >= cell[b]) continue;
            repel(vs[cell[a]], vs[other[b]]);
          }
        }
      }
    }
  }
  function tick(){
    var n = visible.length;
    if (!n) return 0;
    if (n <= PHYS.cutoff){
      for (var i = 0; i < n; i++) for (var j = i + 1; j < n; j++) repel(visible[i], visible[j]);
    } else {
      gridRepel(visible);
    }
    for (var e = 0; e < visEdges.length; e++){
      var a = visEdges[e][0], b = visEdges[e][1];
      var dx = b.x - a.x, dy = b.y - a.y, d = Math.sqrt(dx*dx + dy*dy) || 0.01;
      var f = PHYS.spring * (d - PHYS.rest[a.level]);
      var fx = dx / d * f, fy = dy / d * f;
      a.vx += fx; a.vy += fy; b.vx -= fx; b.vy -= fy;
    }
    var ke = 0;
    for (var i2 = 0; i2 < n; i2++){
      var v = visible[i2];
      if (v.pinned){ v.vx = 0; v.vy = 0; continue; }
      v.vx = (v.vx - v.x * PHYS.gravity) * PHYS.damp;
      v.vy = (v.vy - v.y * PHYS.gravity) * PHYS.damp;
      var sp = Math.sqrt(v.vx*v.vx + v.vy*v.vy);
      if (sp > PHYS.maxV){ v.vx *= PHYS.maxV / sp; v.vy *= PHYS.maxV / sp; sp = PHYS.maxV; }
      v.x += v.vx; v.y += v.vy;
      ke += sp * sp;
    }
    return ke / n;
  }

  /* ---- 辉光点精灵缓存（按 层级+颜色 复用） ---- */
  var sprites = {};
  function sprite(n){
    var key = n.level + "|" + n.color;
    if (sprites[key]) return sprites[key];
    var R = LEVEL[n.level].r * 3.1, s = document.createElement("canvas");
    s.width = s.height = Math.ceil(R * 2);
    var c = s.getContext("2d"), col = n.color;
    var g = c.createRadialGradient(R, R, 0, R, R, R);
    g.addColorStop(0, rgba(col, 1));
    g.addColorStop(0.34, rgba(col, 0.72));
    g.addColorStop(0.5, rgba(col, 0.24));
    g.addColorStop(1, rgba(col, 0));
    c.fillStyle = g; c.beginPath(); c.arc(R, R, R, 0, 6.2832); c.fill();
    sprites[key] = {cv: s, R: R};
    return sprites[key];
  }

  /* ---- 绘制 ---- */
  function draw(){
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    var nb = hover ? neighbors(hover) : null, i;

    ctx.lineCap = "round";
    for (var pass = 0; pass < 2; pass++){
      for (i = 0; i < visEdges.length; i++){
        var a = visEdges[i][0], b = visEdges[i][1];
        var pa = screenOf(a), pb = screenOf(b);
        var lit = !nb || nb[a.id] && nb[b.id];
        ctx.globalAlpha = pass ? (lit ? 0.55 : 0.06) : (lit ? 0.14 : 0.03);
        ctx.lineWidth = pass ? 1 : Math.max(2.5, 4 * view.k);
        ctx.strokeStyle = b.color;
        ctx.beginPath(); ctx.moveTo(pa.x, pa.y); ctx.lineTo(pb.x, pb.y); ctx.stroke();
      }
    }
    ctx.globalAlpha = 1;

    var labelBudget = visible.length < 150;
    for (i = 0; i < visible.length; i++){
      var v = visible[i], p = screenOf(v), sr = screenR(v);
      var dim = nb && !nb[v.id];
      ctx.globalAlpha = dim ? 0.22 : 1;
      var sp = sprite(v), sc = sr / v.r;
      var RR = sp.R * sc;
      ctx.drawImage(sp.cv, p.x - RR, p.y - RR, RR * 2, RR * 2);
      if (v.level < 3 || sr >= 3){
        ctx.beginPath(); ctx.arc(p.x, p.y, Math.max(1.2, sr * 0.52), 0, 6.2832);
        ctx.fillStyle = v.sup ? "#ea580c" : (isDark() ? "#eef2f8" : "#ffffff"); ctx.fill();
        ctx.lineWidth = 1.4; ctx.strokeStyle = rgba(v.color, 0.95); ctx.stroke();
      }
      if (v.pinned && !dim){
        ctx.beginPath(); ctx.arc(p.x, p.y, sr + 3.5, 0, 6.2832);
        ctx.setLineDash([2, 3]); ctx.lineWidth = 1; ctx.strokeStyle = "#ea580c"; ctx.stroke();
        ctx.setLineDash([]);
      }
      if (v === hover){
        ctx.beginPath(); ctx.arc(p.x, p.y, sr + 6, 0, 6.2832);
        ctx.lineWidth = 1.6; ctx.strokeStyle = isDark() ? "#60a5fa" : "#2563eb"; ctx.stroke();
      }
    }
    ctx.globalAlpha = 1;
    ctx.font = "600 11px ui-monospace,Consolas,monospace";
    ctx.textAlign = "center"; ctx.textBaseline = "top";
    ctx.lineJoin = "round";
    var darkMode = isDark();
    for (i = 0; i < visible.length; i++){
      var w = visible[i], q = screenOf(w), r2 = screenR(w);
      var want = (w === hover || (nb && nb[w.id])) ||
                 (w.level < 3 && (labelBudget || r2 >= 9)) ||
                 (w.level === 3 && labelBudget && view.k >= 1.5);
      if (!want) continue;
      var txt = w.label, lim = w.level === 3 ? 14 : 20;
      if (txt.length > lim) txt = txt.slice(0, lim - 1) + "\u2026";
      ctx.globalAlpha = nb && !nb[w.id] ? 0.2 : 1;
      ctx.strokeStyle = darkMode ? "rgba(13,19,31,.92)" : "rgba(255,255,255,.94)"; ctx.lineWidth = 3.2;
      ctx.strokeText(txt, q.x, q.y + r2 + 3);
      ctx.fillStyle = darkMode ? w.color : "#18202c";
      ctx.fillText(txt, q.x, q.y + r2 + 3);
    }
    ctx.globalAlpha = 1;
    var gs = $("#g-stat");
    if (gs) gs.textContent = "NODES " + visible.length + " / " + order.length +
      "  EDGES " + visEdges.length + "  ZOOM " + view.k.toFixed(2) + "x  FRAME " +
      perf.lastMs.toFixed(1) + "ms  " + (running ? "SIM ON" : "SIM IDLE");
  }

  function frame(){
    var t0 = (window.performance || Date).now();
    var ke = tick();
    draw();
    var dt = (window.performance || Date).now() - t0;
    perf.frames++; perf.lastMs = dt; perf.totalMs += dt; perf.maxMs = Math.max(perf.maxMs, dt);
    perf.avgMs = perf.totalMs / perf.frames;
    if (!drag && ke < PHYS.stopKE){ settle++; } else { settle = 0; }
    if (settle > 2){ running = false; return; }
    if (running) requestAnimationFrame(frame);
  }
  function wake(resetSettle){
    if (resetSettle) settle = 0;
    if (!running){ running = true; requestAnimationFrame(frame); }
  }
  function redraw(){ draw(); }

  /* ---- 视图操作 ---- */
  function resize(){
    if (!cv) return;
    dpr = window.devicePixelRatio || 1;
    W = cv.clientWidth || 800; H = cv.clientHeight || 520;
    cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
    ctx = cv.getContext("2d");
    draw();
  }
  function fit(){
    if (!visible.length){ view.k = 1; view.ox = W / 2; view.oy = H / 2; draw(); return; }
    var x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
    visible.forEach(function(v){
      x0 = Math.min(x0, v.x); y0 = Math.min(y0, v.y);
      x1 = Math.max(x1, v.x); y1 = Math.max(y1, v.y);
    });
    var pad = 58, bw = Math.max(40, x1 - x0), bh = Math.max(40, y1 - y0);
    view.k = Math.max(0.28, Math.min(2.4, Math.min((W - pad*2)/bw, (H - pad*2)/bh)));
    view.ox = W/2 - (x0 + x1)/2 * view.k;
    view.oy = H/2 - (y0 + y1)/2 * view.k;
    draw();
  }
  function zoomAt(sx, sy, factor){
    var w0 = worldOf(sx, sy);
    view.k = Math.max(0.25, Math.min(4.5, view.k * factor));
    view.ox = sx - w0.x * view.k; view.oy = sy - w0.y * view.k;
    draw();
  }
  function zoomBy(f){ zoomAt(W/2, H/2, f); }
  function nodeAt(sx, sy){
    for (var i = visible.length - 1; i >= 0; i--){
      var v = visible[i], p = screenOf(v), r = Math.max(screenR(v) + 3, 8);
      var dx = sx - p.x, dy = sy - p.y;
      if (dx*dx + dy*dy <= r*r) return v;
    }
    return null;
  }
  function setOpen(n, on){
    n.open = !!on;
    recompute();
  }
  function toggle(n){
    if (n.level === 3){ openDetail(n.entry); return "detail"; }
    setOpen(n, !n.open);
    wake(true);
    return n.open ? "expand" : "collapse";
  }
  function openTo(level){
    order.forEach(function(n){ if (n.level < level) n.open = true; });
    recompute(); wake(true); fit();
  }
  function collapseAll(){
    order.forEach(function(n){ n.open = false; });
    recompute(); wake(true); setTimeout(fit, 60);
  }
  function unpinAll(){ order.forEach(function(n){ n.pinned = false; }); wake(true); }
  function focusEntry(entryId){
    var target = null;
    for (var i = 0; i < order.length; i++){
      if (order[i].level === 3 && order[i].entry === entryId){ target = order[i]; break; }
    }
    if (!target) return false;
    var p = target.parent;
    while (p){ p.open = true; p = p.parent; }
    recompute();
    hover = target;
    view.k = Math.max(view.k, 1.4);
    view.ox = W / 2 - target.x * view.k;
    view.oy = H / 2 - target.y * view.k;
    wake(true);
    draw();
    return true;
  }

  /* ---- 事件 ---- */
  function local(ev){
    var r = cv.getBoundingClientRect();
    return {x: ev.clientX - r.left, y: ev.clientY - r.top};
  }
  function bind(){
    cv.addEventListener("mousedown", function(ev){
      if (ev.button !== 0) return;
      var p = local(ev), n = nodeAt(p.x, p.y);
      if (n){ drag = {n: n, sx: p.x, sy: p.y, moved: false}; }
      else { pan = {sx: p.x, sy: p.y, ox: view.ox, oy: view.oy, moved: false}; }
      ev.preventDefault();
    });
    window.addEventListener("mousemove", function(ev){
      if (!cv) return;
      var p = local(ev);
      if (drag){
        var w0 = worldOf(p.x, p.y);
        if (Math.abs(p.x - drag.sx) + Math.abs(p.y - drag.sy) > 2){
          drag.moved = true;
          drag.n.x = w0.x; drag.n.y = w0.y; drag.n.vx = 0; drag.n.vy = 0; drag.n.pinned = true;
          wake(true);
        }
      } else if (pan){
        if (Math.abs(p.x - pan.sx) + Math.abs(p.y - pan.sy) > 2){
          pan.moved = true; view.ox = pan.ox + (p.x - pan.sx); view.oy = pan.oy + (p.y - pan.sy); redraw();
        }
      } else if (document.querySelector("#pane-graph:not(.hidden)")){
        var h = nodeAt(p.x, p.y);
        if (h !== hover){ hover = h; redraw(); }
      }
    });
    window.addEventListener("mouseup", function(ev){
      if (!cv){ drag = null; pan = null; return; }
      var p = local(ev);
      if (drag && !drag.moved){ toggle(drag.n); }
      else if (pan && !pan.moved && !nodeAt(p.x, p.y)){ hover = null; redraw(); }
      drag = null; pan = null;
    });
    cv.addEventListener("dblclick", function(ev){
      var n = nodeAt.apply(null, [local(ev).x, local(ev).y]);
      if (n){ n.pinned = false; wake(true); }
    });
    cv.addEventListener("wheel", function(ev){
      ev.preventDefault();
      var p = local(ev);
      zoomAt(p.x, p.y, Math.exp(-ev.deltaY * 0.0016));
    }, {passive: false});
    cv.addEventListener("mouseleave", function(){ hover = null; redraw(); });
    document.addEventListener("keydown", function(ev){
      var t = ev.target;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA")) return;
      if (!document.querySelector("#pane-graph:not(.hidden)")) return;
      if (ev.key === "+" || ev.key === "="){ zoomBy(1.22); ev.preventDefault(); }
      else if (ev.key === "-" || ev.key === "_"){ zoomBy(1/1.22); ev.preventDefault(); }
      else if (ev.key === "0"){ fit(); ev.preventDefault(); }
    });
    window.addEventListener("resize", function(){
      if (document.querySelector("#pane-graph:not(.hidden)")) resize();
    });
  }

  recompute();
  /* 未挂载条目也进图：加一个琥珀色「待归类」枢纽节点；健康态（0 条）时不出现 */
  if (D.orphans && D.orphans.length){
    var hub = add("n0:__orphans__", 0, "\u672a\u6302\u8f7d / \u5f85\u5f52\u7c7b", null,
                  {color:"#fbbf24", orphanHub:true});
    hub.x = 0; hub.y = -340;
    D.orphans.forEach(function(o){
      var n = add(hub.id + "|n3:" + o.id, 3, o.id, hub.id,
                  {entry:o.id, sup:o.superseded, color:"#fbbf24"});
      n.x = hub.x + (rnd()-0.5)*60; n.y = hub.y + (rnd()-0.5)*60;
    });
    recompute();
  }
  return {
    init: function(){
      cv = $("#kbgraph"); ctx = cv.getContext("2d");
      resize(); bind();
      $("#g-zin").addEventListener("click", function(){ zoomBy(1.22); });
      $("#g-zout").addEventListener("click", function(){ zoomBy(1/1.22); });
      $("#g-fit").addEventListener("click", fit);
      $("#g-exp").addEventListener("click", function(){ openTo(2); });
      $("#g-all").addEventListener("click", function(){ openTo(3); });
      $("#g-col").addEventListener("click", collapseAll);
      $("#g-unpin").addEventListener("click", unpinAll);
      var lg = $("#g-legend");
      LEVEL.forEach(function(L){
        var li = el("span","li");
        var sw = el("span","sw"); sw.style.background = L.color; sw.style.color = L.color;
        li.appendChild(sw); li.appendChild(el("span", null, L.name));
        lg.appendChild(li);
      });
      var st = el("span","li"); st.appendChild(el("span", null, "共 " + order.length + " 个节点 · 初始只显示 7 个领域"));
      lg.appendChild(st);
      wake(true);
      setTimeout(fit, 220);
    },
    syncTheme: function(){
      var pal = isDark() ? THEME_COLORS.dark : THEME_COLORS.light;
      for (var i = 0; i < LEVEL.length; i++) LEVEL[i].color = pal[i];
      for (var j = 0; j < order.length; j++) order[j].color = pal[order[j].level];
      sprites = {};
      var lg = $("#g-legend");
      if (lg){
        lg.textContent = "";
        LEVEL.forEach(function(L){
          var li = el("span","li");
          var sw = el("span","sw"); sw.style.background = L.color; sw.style.color = L.color;
          li.appendChild(sw); li.appendChild(el("span", null, L.name));
          lg.appendChild(li);
        });
        var st = el("span","li"); st.appendChild(el("span", null, "共 " + order.length + " 个节点"));
        lg.appendChild(st);
      }
      draw();
    },
    nodes: nodes, order: order,
    get visible(){ return visible; },
    get visEdges(){ return visEdges; },
    view: view, perf: perf, PHYS: PHYS, LEVEL: LEVEL,
    get hover(){ return hover; },
    toggle: toggle, setOpen: setOpen, openTo: openTo, collapseAll: collapseAll, unpinAll: unpinAll,
    focusEntry: focusEntry,
    fit: fit, zoomBy: zoomBy, zoomAt: zoomAt, nodeAt: nodeAt, screenOf: screenOf, worldOf: worldOf,
    resize: resize, redraw: redraw, wake: wake, tick: tick,
    count: function(){ return order.length; }
  };
})();

/* ---------- 视图切换（图谱 / 树，状态保留） ---------- */
function setView(which){
  var g = which === "graph";
  $("#pane-graph").classList.toggle("hidden", !g);
  $("#pane-tree").classList.toggle("hidden", g);
  $("#tab-graph").classList.toggle("active", g);
  $("#tab-tree").classList.toggle("active", !g);
  if (g){ GRAPH.resize(); GRAPH.wake(true); }
}

/* ---------- 轻量粒子网络背景（复用自 resume-site/site/js/particles.js，性能增强版） ---------- */
var PARTICLES = (function(){
  var cv, ctx, W = 0, H = 0, pts = [], mx = null, my = null, raf = null, lastTs = 0;
  var N = 50, MAXD = 140, MAXD2 = MAXD * MAXD, M_RAD = 120, M_RAD2 = M_RAD * M_RAD;
  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  function colors(){
    var d = document.documentElement.getAttribute("data-theme") === "dark";
    return d ? {a:"#60a5fa", b:"#a78bfa", line:"rgba(96,165,250,"}
             : {a:"#2563eb", b:"#7c3aed", line:"rgba(37,99,235,"};
  }
  function resize(){
    if (!cv) return;
    W = cv.width = window.innerWidth;
    H = cv.height = window.innerHeight;
  }
  function seed(){
    pts = [];
    for (var i = 0; i < N; i++){
      pts.push({
        x: Math.random() * W, y: Math.random() * H,
        vx: (Math.random() - 0.5) * 0.95, vy: (Math.random() - 0.5) * 0.95,
        r: Math.random() * 1.6 + 1, alt: i & 1
      });
    }
  }
  function step(move){
    if (!ctx) return;
    ctx.clearRect(0, 0, W, H);
    var c = colors(), i, j, p, q, dx, dy, d2;
    if (move){
      for (i = 0; i < pts.length; i++){
        p = pts[i]; p.x += p.vx; p.y += p.vy;
        if (p.x < -4) p.x = W + 4; else if (p.x > W + 4) p.x = -4;
        if (p.y < -4) p.y = H + 4; else if (p.y > H + 4) p.y = -4;
        if (mx !== null){
          dx = p.x - mx; dy = p.y - my; d2 = dx*dx + dy*dy;
          if (d2 < M_RAD2 && d2 > 1){
            var f = (M_RAD - Math.sqrt(d2)) / M_RAD * 0.02;
            p.x += dx * f; p.y += dy * f;
          }
        }
      }
    }
    ctx.lineWidth = 0.65;
    for (i = 0; i < pts.length; i++){
      p = pts[i];
      for (j = i + 1; j < pts.length; j++){
        q = pts[j]; dx = p.x - q.x; dy = p.y - q.y; d2 = dx*dx + dy*dy;
        if (d2 < MAXD2){
          var a = (1 - Math.sqrt(d2) / MAXD) * 0.22;
          ctx.strokeStyle = c.line + a.toFixed(3) + ")";
          ctx.beginPath(); ctx.moveTo(p.x, p.y); ctx.lineTo(q.x, q.y); ctx.stroke();
        }
      }
    }
    for (var pass = 0; pass < 2; pass++){
      ctx.fillStyle = pass ? c.b : c.a;
      ctx.globalAlpha = 0.45;
      ctx.beginPath();
      for (i = 0; i < pts.length; i++){
        p = pts[i];
        if (p.alt !== pass) continue;
        ctx.moveTo(p.x + p.r, p.y);
        ctx.arc(p.x, p.y, p.r, 0, 6.2832);
      }
      ctx.fill();
    }
    ctx.globalAlpha = 1;
  }
  function loop(ts){
    raf = requestAnimationFrame(loop);
    if (document.hidden || $("#overlay").classList.contains("on")) return;
    if (ts - lastTs < 32) return;
    lastTs = ts;
    step(true);
  }
  return {
    init: function(){
      cv = $("#particleCanvas");
      if (!cv) return;
      ctx = cv.getContext("2d");
      resize(); seed();
      window.addEventListener("resize", resize);
      document.addEventListener("mousemove", function(e){ mx = e.clientX; my = e.clientY; }, {passive:true});
      document.addEventListener("mouseleave", function(){ mx = null; my = null; });
      if (reduce) step(false);
      else raf = requestAnimationFrame(loop);
    },
    redraw: function(){ if (reduce) step(false); }
  };
})();

/* ---------- 主题同步（与 desktop_ui.html 共用 aitree-ui-theme） ---------- */
function applyDashTheme(t){
  document.documentElement.setAttribute("data-theme", t);
  try { localStorage.setItem("aitree-ui-theme", t); } catch(_){}
  var lbl = $("#theme-lbl");
  if (lbl) lbl.textContent = t === "dark" ? "深色模式" : "浅色模式";
  if (GRAPH.syncTheme) GRAPH.syncTheme();
  if (PARTICLES.redraw) PARTICLES.redraw();
}
function toggleDashTheme(){
  var cur = document.documentElement.getAttribute("data-theme") || "light";
  applyDashTheme(cur === "dark" ? "light" : "dark");
}

/* ---------- 启动 ---------- */
function boot(){
  var saved = "light";
  try { saved = localStorage.getItem("aitree-ui-theme") || "light"; } catch(_){}
  document.documentElement.setAttribute("data-theme", saved);
  renderStats();
  renderCharts();
  renderTree();
  renderOrphans();
  GRAPH.init();
  PARTICLES.init();
  applyDashTheme(saved);
  setView("graph");
  $("#btn-theme").addEventListener("click", toggleDashTheme);
  $("#q").addEventListener("input", runSearch);
  $("#clear").addEventListener("click", function(){ $("#q").value = ""; runSearch(); $("#q").focus(); });
  $("#expand").addEventListener("click", function(){ setAll(true); setView("tree"); });
  $("#collapse").addEventListener("click", function(){ setAll(false); });
  $("#tab-graph").addEventListener("click", function(){ setView("graph"); });
  $("#tab-tree").addEventListener("click", function(){ setView("tree"); });
  $("#close-detail").addEventListener("click", closeDetail);
  $("#overlay").addEventListener("click", function(ev){ if (ev.target === this) closeDetail(); });
  document.addEventListener("keydown", function(ev){
    if (ev.key === "Escape") closeDetail();
    else if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "t"){
      ev.preventDefault(); toggleDashTheme();
    } else if (ev.key === "/" && document.activeElement !== $("#q") &&
             !/^(INPUT|TEXTAREA|SELECT)$/.test((document.activeElement || {}).tagName || "")){
      ev.preventDefault();
      $("#q").focus();
      $("#q").select();
    }
  });
}
document.addEventListener("DOMContentLoaded", boot);
"""


def render_html(payload):
    """渲染完整单文件 HTML（内联 CSS/JS，零外部资源）。"""
    data_js = "window.KB_DATA = %s;\n" % dumps_inline(payload)
    stamp = str(payload["meta"].get("generated_at") or "")
    parts = [
        "<!DOCTYPE html>",
        '<html lang="zh-CN">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>AI \u77e5\u8bc6\u5e93\u53ef\u89c6\u5316\u9762\u677f \u00b7 \u5751\u70b9\u77e5\u8bc6\u6811</title>",
        '<link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns=\'http:%2F%2Fwww.w3.org%2F2000%2Fsvg\' viewBox=\'0 0 32 32\'%3E%3Cdefs%3E%3ClinearGradient id=\'g\' x1=\'0\' y1=\'0\' x2=\'1\' y2=\'1\'%3E%3Cstop offset=\'0%25\' stop-color=\'%232563eb\'/%3E%3Cstop offset=\'100%25\' stop-color=\'%234f46e5\'/%3E%3C/linearGradient%3E%3C/defs%3E%3Crect width=\'32\' height=\'32\' rx=\'8\' fill=\'url(%23g)\'/%3E%3Cpath d=\'M16 7 7 11.5 16 16l9-4.5L16 7Z\' fill=\'%23fff\'/%3E%3Cpath d=\'M7 16.5 16 21l9-4.5M7 21l9 4.5 9-4.5\' stroke=\'%23fff\' stroke-width=\'2.2\' stroke-linecap=\'round\' stroke-linejoin=\'round\' fill=\'none\'/%3E%3C/svg%3E">',
        "<style>" + PAGE_CSS + "</style>",
        "</head>",
        "<body>",
        '<canvas id="particleCanvas" aria-hidden="true"></canvas>',
        '<header class="top">',
        '<div class="head-row">'
        '<h1><span class="dot"></span>AI \u77e5\u8bc6\u6811 \u00b7 \u53ef\u89c6\u5316\u56fe\u8c31\u770b\u677f'
        '<small>\u5751\u70b9\u603b\u6570 ' + str(payload["meta"]["total_entries"]) +
        ' \u00b7 \u751f\u6210\u65f6\u95f4 ' + stamp + '</small>'
        '<span class="status" id="status">INIT</span></h1>'
        '<button class="theme-pill" id="btn-theme" type="button" title="\u5207\u6362\u6d45\u8272 / \u6df1\u8272\u4e3b\u9898 (Ctrl+T)">'
        '<span id="theme-lbl">\u6d45\u8272\u6a21\u5f0f</span><span class="uv-switch" aria-hidden="true"></span></button>'
        '</div>',
        '<div class="toolbar">',
        '<input id="q" type="search" placeholder="\u641c\u7d22\uff1aID / \u6807\u9898 / \u89e6\u53d1 / \u89e3\u6cd5 / \u9a8c\u8bc1 / tags / aliases\uff08\u7a7a\u683c\u5206\u8bcd\uff0c\u5168\u90e8\u547d\u4e2d\u624d\u7b97\u5339\u914d\uff09">',
        '<button id="clear" type="button">\u6e05\u7a7a</button>',
        '<button id="expand" type="button">\u5c55\u5f00\u5168\u90e8</button>',
        '<button id="collapse" type="button">\u6298\u53e0\u5168\u90e8</button>',
        '<span class="hits" id="hits"></span>',
        "</div>",
        "</header>",
        "<main>",
        '<section><h2>\u7edf\u8ba1<span class="sub">meta\uff08\u4e0e --stats \u540c\u6784\uff09</span></h2>'
        '<div class="cards" id="cards"></div></section>',
        '<section><h2>\u77e5\u8bc6\u56fe\u8c31 / \u6811<span class="sub">\u529b\u5bfc\u5411\u53ef\u4ea4\u4e92\u56fe\u8c31\u4e0e\u53ef\u6298\u53e0\u6811\u4e24\u79cd\u6a21\u5f0f</span></h2>',
        '<div class="tabs">'
        '<button class="tab" id="tab-graph" type="button">\u56fe\u8c31\u89c6\u56fe</button>'
        '<button class="tab" id="tab-tree" type="button">\u6811\u89c6\u56fe</button>'
        "</div>",
        '<div id="pane-graph">',
        '<div class="gwrap">',
        '<canvas id="kbgraph" tabindex="0"></canvas>',
        '<div class="gbar">'
        '<button id="g-zin" type="button">+</button>'
        '<button id="g-zout" type="button">-</button>'
        '<button id="g-fit" type="button">\u9002\u5e94\u753b\u5e03</button>'
        '<button id="g-exp" type="button">\u5c55\u5f00\u5230\u5206\u7c7b</button>'
        '<button id="g-all" type="button">\u5c55\u5f00\u5168\u90e8\u6761\u76ee</button>'
        '<button id="g-col" type="button">\u6536\u56de\u9886\u57df</button>'
        '<button id="g-unpin" type="button">\u89e3\u9664\u56fa\u5b9a</button>'
        "</div>",
        '<div class="glegend" id="g-legend"></div>',
        '<div class="gstat" id="g-stat">NODES - / EDGES - / ZOOM -</div>',
        '<div class="ghint">\u70b9\u51fb\u8282\u70b9\u5c55\u5f00/\u6298\u53e0 \u00b7 \u62d6\u62fd\u8282\u70b9\u56fa\u5b9a\u4f4d\u7f6e\uff08\u53cc\u51fb\u89e3\u9664\uff09<br>'
        '\u7a7a\u767d\u5904\u62d6\u62fd\u5e73\u79fb \u00b7 \u6eda\u8f6e\u7f29\u653e \u00b7 \u952e\u76d8 + / - / 0</div>',
        "</div></div>",
        '<div id="pane-tree" class="hidden"><div id="tree"></div></div>',
        "</section>",
        '<section><h2>\u5206\u5e03\u56fe\u8868<span class="sub">\u7eaf CSS \u6761\u5f62\uff0c\u6309\u6570\u91cf\u964d\u5e8f</span></h2>'
        '<div class="charts">'
        '<div class="chart"><h2>\u6309\u6765\u6e90\u9879\u76ee</h2><div id="chart-project"></div></div>'
        '<div class="chart"><h2>\u6309\u9886\u57df\uff08index.json \u7684 domain \u5b57\u6bb5\uff09</h2><div id="chart-domain"></div></div>'
        "</div></section>",
        '<section><h2>\u641c\u7d22\u7ed3\u679c<span class="sub">\u8f93\u5165\u5173\u952e\u8bcd\u540e\u5b9e\u65f6\u8fc7\u6ee4</span></h2>'
        '<div class="results" id="results"></div></section>',
        '<section><h2>\u672a\u6302\u8f7d / \u5f85\u5f52\u7c7b'
        '<span class="sub">index.json \u4e2d\u5b58\u5728\u4f46 taxonomy.json \u672a\u6302\u8f7d</span></h2>'
        '<div class="orphanbox" id="orphans"></div></section>',
        "</main>",
        '<div class="overlay" id="overlay"><div class="modal">'
        '<div class="hd"><div class="sp"></div>'
        '<button id="close-detail" type="button">\u5173\u95ed (Esc)</button></div>'
        '<div id="modal-body"></div></div></div>',
        "<footer>viz.py \u751f\u6210\u7684\u5355\u6587\u4ef6\u79bb\u7ebf\u9762\u677f \u00b7 "
        "\u6570\u636e\u6765\u6e90\uff1ataxonomy.json + database/index.json + database/records/*.json "
        "\u00b7 \u65e0\u5916\u90e8\u8d44\u6e90\u5f15\u7528\uff0c\u53ef file:// \u76f4\u63a5\u6253\u5f00\u3002</footer>",
        "<script>" + data_js + "</script>",
        "<script>" + PAGE_JS + "</script>",
        "</body>",
        "</html>",
        "",
    ]
    return "\n".join(parts)


def find_external_refs(html_text):
    """返回 HTML 里所有外部资源引用的片段（用于报错样例）。"""
    return [m.group(0)[:40] for m in _EXTERNAL_REF_COMBINED_RE.finditer(html_text)]


def render_settled_html(taxonomy, index, records, records_files, generated_at, staleness=None):
    """单次构建 payload 并原地收敛 out_size_bytes / external_refs（消除重复 1MB 序列化与正则扫描）。"""
    payload = build_payload(taxonomy, index, records, records_files,
                            generated_at, 0, 0, staleness=staleness)
    page = render_html(payload)
    ext = count_external_refs(page)
    if ext != 0:
        page = page.replace('"external_refs": 0', f'"external_refs": {ext}', 1)
        payload["meta"]["external_refs"] = ext
    size = 0
    for _ in range(8):
        new_size = len(page.encode("utf-8"))
        if new_size == size:
            break
        page = page.replace(f'"out_size_bytes": {size}', f'"out_size_bytes": {new_size}', 1)
        size = new_size
    payload["meta"]["out_size_bytes"] = size
    return page, payload, size, ext


def count_external_refs(html_text):
    """离线自检：统计 HTML 里的外部资源引用数（要求为 0）。"""
    return len(find_external_refs(html_text))


# ---------------------------------------------------------------------------
# 数据陈旧度（--min-stale 的真语义）
# ---------------------------------------------------------------------------
def newest_data_source():
    """返回 (最新 mtime 的 epoch 秒, 对应文件路径)；一个文件都读不到时 (None, "")。

    为什么取「最新」而不是「最旧」：陈旧度回答的是「这批数据最近一次被更新是什么时候」，
    只要有任意一张卡片 / 索引 / 分类树被改过，数据就不陈旧；取最旧会把「只改了一条的旧库」
    永远判成陈旧。只用 stat 的 mtime，不读全文，开销可忽略。
    """
    newest, newest_path = None, ""
    paths = [TAXONOMY_FILE, INDEX_FILE]
    try:
        paths.extend(sorted(Path(RECORDS_DIR).glob("*.json")))
    except OSError:
        pass
    for p in paths:
        try:
            m = Path(p).stat().st_mtime
        except OSError:
            continue
        if newest is None or m > newest:
            newest, newest_path = m, rel_or_abs(p)
    return newest, newest_path


def data_age_days(now=None):
    """返回 (距最新数据更新的天数, 最新来源路径)；无数据文件时 (None, "")。"""
    newest, newest_path = newest_data_source()
    if newest is None:
        return None, ""
    now = _time.time() if now is None else now
    return max(0.0, (now - newest) / 86400.0), newest_path


# ---------------------------------------------------------------------------
# 本地实时服务（--serve）：每次请求现读数据重新渲染，页面自动跟随数据变化
# ---------------------------------------------------------------------------

def data_fingerprint():
    """返回三层数据的一个轻量指纹；数据一变指纹就变（用于前端自动刷新判定）。

    只用文件系统元数据（mtime_ns / size），不读全文，开销极小。
    """
    parts = []
    for p in (TAXONOMY_FILE, INDEX_FILE):
        try:
            st = p.stat()
            parts.append("%s:%d:%d" % (p.name, st.st_mtime_ns, st.st_size))
        except OSError:
            parts.append(p.name + ":missing")
    try:
        files = sorted(RECORDS_DIR.glob("*.json"))
        # 卡片数量 + 所有文件的 mtime_ns 之和 + 大小之和。
        # 不能用「最新 mtime」：改一个非最新的旧卡片时它不变，会漏检（实测踩过）。
        total_size = 0
        total_mtime = 0
        for f in files:
            st = f.stat()
            total_size += st.st_size
            total_mtime += st.st_mtime_ns
        parts.append("records:%d:%d:%d" % (len(files), total_size, total_mtime))
    except OSError:
        parts.append("records:missing")
    return "|".join(parts)


# 注入到 serve 版页面的轮询脚本（同源 fetch，非跨源 loopback；见坑点 KB-15）。
# 用相对路径 /__stamp，file:// 静态版不含这段脚本，故 external_refs 仍为 0。
LIVE_RELOAD_JS = """
<script>
(function(){
  var last = null;
  function check(){
    fetch('/__stamp', {cache:'no-store'}).then(function(r){ return r.text(); })
      .then(function(s){
        s = s.trim();
        if (last === null) { last = s; return; }
        if (s !== last) { location.reload(); }
      }).catch(function(){ /* 服务暂时不可用时静默，下次轮询再试 */ });
  }
  setInterval(check, 1500);
  check();
})();
</script>
"""


def render_live_page():
    """实时渲染面板；返回 (html_bytes, fingerprint)。渲染失败抛异常由 handler 处理。"""
    taxonomy = load_taxonomy()
    index = load_index()
    records_files, records = load_records()
    generated_at = _dt.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")
    page, _payload, _size, ext = render_settled_html(
        taxonomy, index, records, records_files, generated_at
    )
    # 只在 serve 版注入自动刷新脚本，且放在 </body> 前。
    if ext == 0 and "</body>" in page:
        page = page.replace("</body>", LIVE_RELOAD_JS + "</body>", 1)
    return page.encode("utf-8"), data_fingerprint()


def make_serve_handler():
    """构造请求处理器；每个请求现渲染，杜绝旧 HTML 缓存。"""
    class KBHandler(BaseHTTPRequestHandler):
        server_version = "KBLive/1.0"

        def _host_allowed(self):
            # DNS rebinding 的核心是校验 Host，而不是只看 TCP 对端来自回环地址。
            hosts = self.headers.get_all("Host", [])
            if len(hosts) != 1:
                return False
            try:
                parsed = urlsplit("//" + hosts[0])
                hostname = parsed.hostname
                parsed.port  # 同时拒绝非法端口（例如 localhost:bad）
            except ValueError:
                return False
            if not hostname or parsed.username is not None or parsed.password is not None:
                return False
            if parsed.path or parsed.query or parsed.fragment:
                return False
            allowed = {"localhost", "127.0.0.1", "::1"}
            try:
                bound = self.server.server_address[0]
            except (AttributeError, IndexError, TypeError):
                bound = ""
            if bound and bound not in ("0.0.0.0", "::"):
                allowed.add(str(bound))
            return hostname.rstrip(".").lower() in allowed

        SECURITY_HEADERS = (
            ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "no-referrer"),
            ("X-Frame-Options", "DENY"),
            # 页面必须内联自己的 CSS/JS，并只同源轮询 /__stamp；任何外链资源都拒绝。
            ("Content-Security-Policy",
             "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
             "img-src data:; connect-src 'self'; base-uri 'none'; form-action 'none'; "
             "frame-ancestors 'none'"),
        )

        def _security_headers(self):
            for name, value in self.SECURITY_HEADERS:
                self.send_header(name, value)

        def _send(self, body, ctype):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store, must-revalidate")
            self._security_headers()
            self.end_headers()
            self.wfile.write(body)

        def send_error(self, code, message=None, explain=None):
            # 403/404 也要带同一套安全头；错误页不回显 explain，避免反射内容。
            self.send_response(code, message)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store, must-revalidate")
            self._security_headers()
            self.end_headers()

        def do_GET(self):
            if not self._host_allowed():
                self.send_error(403, "Forbidden Host")
                return
            path = self.path.split("?", 1)[0]
            if path == "/__stamp":
                self._send(data_fingerprint().encode("utf-8"), "text/plain; charset=utf-8")
                return
            if path in ("/", "", "/dashboard.html", "/index.html"):
                try:
                    body, _fp = render_live_page()
                    self._send(body, "text/html; charset=utf-8")
                except Exception as exc:
                    msg = ("FAIL: live render error: %s: %s" %
                           (exc.__class__.__name__, exc)).encode("utf-8")
                    self.send_response(500)
                    self.send_header("Content-Length", str(len(msg)))
                    self.end_headers()
                    self.wfile.write(msg)
                return
            self.send_error(404)

        def log_message(self, fmt, *args):
            # 控制台保持 ASCII（OPT-36）；只打印精简请求行。
            sys.stdout.write("- serve %s\n" % (self.path.split("?", 1)[0],))

    return KBHandler


def run_server(host, port, open_browser=False):
    """启动本地实时服务，Ctrl+C 退出。返回退出码。"""
    missing = missing_inputs()
    if missing:
        for m in missing:
            sys.stderr.write("FAIL: required input is missing -> " + m + "\n")
        return 1
    try:
        srv = ThreadingHTTPServer((host, port), make_serve_handler())
    except OSError as exc:
        sys.stderr.write("FAIL: cannot bind %s:%d -> %s\n" % (host, port, exc))
        return 1
    url = "http://%s:%d/" % ("127.0.0.1" if host in ("", "0.0.0.0") else host, srv.server_address[1])
    print("- serving live dashboard at " + url)
    print("- every request re-reads the data; the page auto-reloads on change")
    print("- press Ctrl+C to stop")
    if open_browser:
        try:
            webbrowser.open(url)
            print("- open requested: handed the live URL to the system default browser")
        except Exception as exc:
            print("- open skipped: %s (exit code unchanged)" % exc.__class__.__name__)
    try:
        srv.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        print("\n- stopped")
    finally:
        srv.server_close()
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def missing_inputs():
    """返回缺失的必需输入路径列表（空表示齐全）。"""
    miss = []
    if not TAXONOMY_FILE.is_file():
        miss.append("taxonomy.json: " + rel_or_abs(TAXONOMY_FILE))
    if not INDEX_FILE.is_file():
        miss.append("database/index.json: " + rel_or_abs(INDEX_FILE))
    if not RECORDS_DIR.is_dir():
        miss.append("database/records/: " + rel_or_abs(RECORDS_DIR))
    return miss


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        prog="viz.py",
        description="Export the knowledge base as a single self-contained static HTML dashboard.",
    )
    p.add_argument("--out", default=None,
                   help="output HTML path (default: <SCRIPT_DIR>/dashboard.html)")
    p.add_argument("--stats", action="store_true",
                   help="print stats as one-line JSON to stdout and exit 0 (no file written)")
    p.add_argument("--deterministic", action="store_true",
                   help='write fixed string "deterministic" instead of the generation timestamp')
    p.add_argument("--open", dest="open_browser", action="store_true",
                   help="open the result with the system default viewer (failure is ignored)")
    p.add_argument("--min-stale", dest="min_stale", type=int, default=None,
                   help="staleness threshold in days: warn (stats.stale_warning) when the newest "
                        "data file is older than N days; no data is modified")
    p.add_argument("--serve", action="store_true",
                    help="run a local live HTTP server; every request re-renders the dashboard")
    p.add_argument("--port", type=int, default=8765,
                    help="port for --serve (default: 8765)")
    p.add_argument("--host", default="127.0.0.1",
                    help="bind address for --serve (default: 127.0.0.1)")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)

    missing = missing_inputs()
    if missing:
        for m in missing:
            sys.stderr.write("FAIL: required input is missing -> " + m + "\n")
        sys.stderr.write("FAIL: nothing was generated.\n")
        return 1

    if args.serve:
        return run_server(args.host, args.port, open_browser=args.open_browser)

    taxonomy = load_taxonomy()
    index = load_index()
    records_files, records = load_records()
    mounted, n_tech, n_cat, _skeleton = scan_taxonomy(taxonomy)

    # 陈旧度只在给了 --min-stale 时计算，保证默认的 stats 键集合不变（老调用方零感知）。
    staleness = None
    if args.min_stale is not None:
        _days, _newest = data_age_days()
        if _days is None:
            sys.stderr.write("WARN: --min-stale given but no data file could be stat()ed\n")
        else:
            staleness = (_days, _newest, args.min_stale)

    if args.stats:
        stats = build_stats(taxonomy, index, records_files, mounted, n_tech, n_cat,
                            out_size_bytes=0, external_refs=0, staleness=staleness)
        # ensure_ascii=True：--stats 那一行必须是纯 ASCII 单行 JSON，
        # 这样调用方无论按 utf-8 还是按 Windows ANSI(cp936) 解码都能 json.loads 成功。
        sys.stdout.write(json.dumps(stats, ensure_ascii=True) + "\n")
        return 0

    if args.deterministic:
        generated_at = DETERMINISTIC_STAMP
    else:
        generated_at = _dt.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")

    out_path = Path(args.out) if args.out else Path(DEFAULT_OUT)
    if not out_path.is_absolute():
        out_path = (Path.cwd() / out_path).resolve()

    page, payload, size, ext = render_settled_html(
        taxonomy, index, records, records_files, generated_at, staleness=staleness
    )

    if staleness is not None:
        days, newest, limit = staleness
        # 陈旧度只告警、不阻断：陈旧不等于数据错误，不该让生成失败（退出码保持 0）。
        print("- %s data age %.1f days (--min-stale %d) newest=%s"
              % ("WARN STALE" if days > limit else "ok fresh", days, limit, newest))

    print("- source files checked: taxonomy.json, database/index.json, database/records/ (%d json)"
          % records_files)
    print("- aggregated: mounted=%d orphans=%d superseded=%d projects=%d domains=%d "
          "tech_stacks=%d categories=%d external_refs=%d"
          % (payload["meta"]["mounted"], payload["meta"]["orphans"], payload["meta"]["superseded"],
             payload["meta"]["projects"], payload["meta"]["domains"],
             payload["meta"]["tech_stacks"], payload["meta"]["categories"], ext))
    print("- cross-check: sum(project_counts)=%d sum(domain_counts)=%d total_entries=%d"
          % (sum(payload["project_counts"].values()), sum(payload["domain_counts"].values()),
             payload["meta"]["total_entries"]))

    if ext != 0:
        sys.stderr.write("FAIL: external resource references found in generated HTML -> count=%d\n" % ext)
        for h in find_external_refs(page)[:10]:
            sys.stderr.write("FAIL: sample: " + h.replace("\n", " ") + "\n")
        sys.stderr.write("FAIL: file was NOT written: " + rel_or_abs(out_path) + "\n")
        return 1

    try:
        if not out_path.parent.exists():
            out_path.parent.mkdir(parents=True, exist_ok=True)
        with io.open(str(out_path), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(page)
    except Exception as exc:
        sys.stderr.write("FAIL: cannot write output: %s (%s)\n" % (rel_or_abs(out_path), exc))
        return 1

    written = out_path.stat().st_size

    if args.open_browser:
        try:
            webbrowser.open(out_path.as_uri())
            print("- open requested: handed the file to the system default viewer")
        except Exception as exc:
            print("- open skipped: %s (exit code unchanged)" % exc.__class__.__name__)

    print("OK %s %d bytes external_refs=%d" % (rel_or_abs(out_path), written, ext))
    return 0


if __name__ == "__main__":
    sys.exit(main())
