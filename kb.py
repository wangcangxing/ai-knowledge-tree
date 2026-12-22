#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
kb.py - Ultra-Lightweight AI Knowledge Base CLI Query Tool
Designed for AI agents to query cross-project known pitfalls with minimal token consumption.
Zero external dependencies - strictly Python standard library.

Usage:
    python kb.py "<query>" [--top 1|2|3] [--tech <tech>] [--domain <domain>] [--json]
    python kb.py query "<query>" [--top 1|2|3] [--tech <tech>] [--domain <domain>] [--json]
    python kb.py get "<id>" [--full] [--json]
    python kb.py list [--categories]
    python kb.py add --title <title> --trigger <text> --action <text> --verify <text>
                     [--id <ID>] [--tech <tech_id> --category <category_id>]
                     [--domain <domain_id>] [--project <name>] [--tags a,b,c]
                     [--aliases a,b,c] [--force]
    python kb.py delete "<id>"
    python kb.py mount "<id>" --tech <tech_id> --category <category_id> [--domain <domain_id>]
    python kb.py mount --new-category <category_id> --name <显示名> --tech <tech_id>
                       [--domain <domain_id>] [--keywords a,b,c] [--prefix X] [--project Y] [--force]
    python kb.py [--root <dir>] demo

mount 两种模式：
  ① 挂卡片：给位置参数 <ID>，把已有卡片挂到指定 tech/category（补孤儿或改归类），
    自动同步 record 的 6 个挂载元数据字段与 index 镜像，并从旧挂载点摘除（保证唯一挂载）。
  ② 建分类：给 --new-category，在指定 tech 下新建 category；tech/domain 不存在时自动创建。
  两者都是原子写，失败逐字节回滚。

add 的挂载规则（挂载即"在 taxonomy.json 里有位置"，没挂载的条目是孤儿）：
  * 给 --tech 就必须给 --category，且 category 必须存在于该 tech 下；否则直接报错退出，
    不再"写进 records/index 但挂载失败"（那正是历史孤儿条目的来源）。
  * 不给 --tech 时只写 database/records/<ID>.json 与 database/index.json，不挂载；
    命令会明确打印这一点，并在最后提示 taxonomy 挂载数与 index 条目数的差额。

写盘安全性：records / index.json / taxonomy.json / taxonomy.yaml 统一走
"同目录临时文件 + os.replace()" 的原子替换，且所有内容先全部序列化成功再统一落盘，
任一文件写失败会把已写文件逐字节回滚并以非零码退出。

检索过滤：--tech / --domain 走 taxonomy.json 的 ID 成员资格（不是 index.json 的字段）。
index.json 里的记录几乎都没有 tech 字段，而它的结构被 verifier / viz 依赖、不许改；
taxonomy 才是"哪个 tech/domain 拥有哪些 ID"的权威来源，所以过滤集合从 taxonomy 现算并缓存。

输出预算：--json 为机读结构化输出，不受文本模式 <100 tokens 预算约束；预算承诺仅针对默认文本输出。
"""

import os
import sys
import re
import json
import tempfile
import argparse
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Set, Tuple

# Ensure UTF-8 output on Windows console
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

CODE_DIR = Path(__file__).resolve().parent
SCRIPT_DIR = CODE_DIR
INDEX_FILE = SCRIPT_DIR / "database" / "index.json"
RECORDS_DIR = SCRIPT_DIR / "database" / "records"
TAXONOMY_FILE = SCRIPT_DIR / "taxonomy.json"
# taxonomy.yaml is a derived mirror of taxonomy.json, written by harvest.write_taxonomy_yaml().
TAXONOMY_YAML_FILE = SCRIPT_DIR / "taxonomy.yaml"

# kbtokens.py 是全工程唯一的 token 计量/裁剪实现（严格口径 count_tokens、
# 保守口径 count_tokens_conservative、裁剪函数内部统一用保守口径）。
# 这里只做转发，不再保留第二份实现：此前 kb.py 与 harvest.py 各抄一套且口径不同，
# 同一张卡片在两处量出不同 token 数，导致"用 harvest 生成、用 kb 验收"永远差几个 token。
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
import kbtokens

# 兼容旧调用点（tests/test_token_budget.py、tests/test_kb.py 都用 kb.count_tokens）：
# 名字保留在 kb 模块上，但实现只有一份（转发到 kbtokens，不复制代码）。
count_tokens = kbtokens.count_tokens
enforce_token_ceiling = kbtokens.enforce_token_ceiling

_INDEX_CACHE: Optional[dict] = None
_TAXONOMY_FILTER_CACHE: Optional[Tuple[dict, dict]] = None
# (id(_INDEX_CACHE), 预降字段视图)；见 _search_view()。
_SEARCH_VIEW_CACHE: Optional[Tuple[int, Dict[str, "_PreparedEntry"]]] = None
# BM25 模糊索引缓存：(id(_INDEX_CACHE), BM25Index)；见 _bm25_index()。
_BM25_CACHE: Optional[Tuple[int, object]] = None


def configure_root(root: Path) -> None:
    """将 kb 的数据路径切换到指定知识库根目录并清空缓存。"""
    global SCRIPT_DIR, INDEX_FILE, RECORDS_DIR, TAXONOMY_FILE, TAXONOMY_YAML_FILE
    root = Path(root).expanduser().resolve()
    SCRIPT_DIR = root
    INDEX_FILE = root / "database" / "index.json"
    RECORDS_DIR = root / "database" / "records"
    TAXONOMY_FILE = root / "taxonomy.json"
    TAXONOMY_YAML_FILE = root / "taxonomy.yaml"
    _invalidate_caches()


def _invalidate_caches() -> None:
    """清空全部进程内缓存（add/delete/写盘失败后调用，防止脏数据残留）。"""
    global _INDEX_CACHE, _TAXONOMY_FILTER_CACHE, _SEARCH_VIEW_CACHE, _BM25_CACHE
    _INDEX_CACHE = None
    _TAXONOMY_FILTER_CACHE = None
    _SEARCH_VIEW_CACHE = None
    _BM25_CACHE = None


def load_index() -> dict:
    """加载 database/index.json，进程内只读一次并缓存。"""
    global _INDEX_CACHE
    if _INDEX_CACHE is None:
        if not INDEX_FILE.exists():
            print(f"[KB Error] Search index not found at {INDEX_FILE}. Run harvest.py first.", file=sys.stderr)
            sys.exit(1)
        with open(INDEX_FILE, "r", encoding="utf-8") as f:
            _INDEX_CACHE = json.load(f)
    return _INDEX_CACHE


def _read_taxonomy() -> Optional[dict]:
    """读取 taxonomy.json；不存在时返回 None（报错文案与退出码由调用方决定）。"""
    if not TAXONOMY_FILE.exists():
        return None
    with open(TAXONOMY_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def _taxonomy_filters() -> Tuple[dict, dict]:
    """从 taxonomy 现算 tech/domain 的 ID 集合及可选值，缓存只读结果。"""
    global _TAXONOMY_FILTER_CACHE
    if _TAXONOMY_FILTER_CACHE is None:
        tax = _read_taxonomy()
        if tax is None:
            raise ValueError("taxonomy.json 不存在，请先运行 harvest.py 构建知识库。")
        techs, domains = {}, {}
        for domain_id, domain in tax.get("domains", {}).items():
            domain_ids = set()
            for tech_id, tech in domain.get("tech_stacks", {}).items():
                ids = {str(eid) for cat in tech.get("categories", {}).values()
                       for eid in cat.get("entries", [])}
                for key in (tech_id, tech.get("name"), tech.get("project_source")):
                    if key:
                        techs[str(key).casefold()] = (ids, tech_id)
                domain_ids.update(ids)
            for key in (domain_id, domain.get("name")):
                if key:
                    domains[str(key).casefold()] = (domain_ids, domain_id)
        _TAXONOMY_FILTER_CACHE = (techs, domains)
    return _TAXONOMY_FILTER_CACHE


def _taxonomy_filter_ids(kind: str, value: str) -> Set[str]:
    """把 --tech/--domain 的任意写法（ID/显示名/项目名）解析成 entry ID 集合；
    未知值抛 ValueError（cmd_query 转成 exit 2）。"""
    techs, domains = _taxonomy_filters()
    choices = techs if kind == "tech" else domains
    key = str(value).strip().casefold()
    if key not in choices:
        canonicals = sorted({canonical for _ids, canonical in choices.values()})
        # 错误也遵守文本预算：最多 8 项，并按实测 token 再收紧。
        for limit in range(min(8, len(canonicals)), 0, -1):
            options = f"可选项（前{limit}/共{len(canonicals)}）：{', '.join(canonicals[:limit])}"
            if len(canonicals) > limit:
                options += "；其余用 python kb.py list 查看"
            message = f"未知 {kind}「{value}」；{options}"
            if count_tokens(message) < 90:  # 为 stderr 的 [KB Error] 前缀留余量
                raise ValueError(message)
        raise ValueError(f"未知 {kind}「{value}」；用 python kb.py list 查看可选项")
    return choices[key][0]


# ---------------------------------------------------------------------------
# 检索：token 化 + 打分
# ---------------------------------------------------------------------------

# CJK 汉字区（不含标点：标点切开才有意义，避免"内存，溢出"粘成一个 bigram）
_CJK_RUN_RE = re.compile(r"[a-zA-Z0-9_\.\-]+|[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]+")

# 字段权重。整词命中远高于子串命中：整词命中几乎必然是同一个概念（"C100" 就是一个错误码），
# 子串命中可能只是撞字（"溢出" 出现在"外溢/溢出"里），两者同权会让排序被字面噪声主导。
_W_ID_EXACT = 2000      # 查询整串 == 某条 ID
_W_ALIAS_EXACT = 500    # 单个 token == 某条别名（或 ID）
_W_ALIAS_SUB = 120      # 单个 token 是某条别名的子串
_W_TITLE = 300
_W_TAG_CAT_PROJ = 40
_W_TRIGGER = 20
_W_ACTION = 10
_W_COVERAGE = 250       # 覆盖率权重（满分 250）
_MIN_RESULT_SCORE = 500  # 低于此分数只算字面噪声，不作为匹配结果
_MIN_DISTINCT_ALIAS_LEN = 8  # 短别名需其他字段佐证，避免 zzz/unknown 这类泛用别名误命中


class _PreparedEntry(NamedTuple):
    """单条 index 记录的检索预降字段（全部小写化，构建一次、查询复用）。

    tagcatproj 把 tags/category/project 用 "\\x00" 拼成单个字符串：
    查询 token 由 _CJK_RUN_RE 产出、绝不含空白与控制符，因此跨界误命中不可能，
    三次子串判断合并为一次，打分内循环少做一批 Python 级 any()。
    """

    cid_lower: str
    alias_set: frozenset
    title_l: str
    tagcatproj_l: str
    trigger_l: str
    action_l: str


def _search_view() -> Dict[str, _PreparedEntry]:
    """按 index 构建并缓存预降字段视图；index 缓存失效（对象重建）时自动重建。

    收益：此前每次 query 都把全库 600+ 条记录的 7 个字段重新 .lower() 一遍，
    同进程多次查询（verify 的地标回归、desktop 常驻进程）是纯浪费。
    """
    global _SEARCH_VIEW_CACHE
    index = load_index()
    if _SEARCH_VIEW_CACHE is not None and _SEARCH_VIEW_CACHE[0] == id(index):
        return _SEARCH_VIEW_CACHE[1]
    view: Dict[str, _PreparedEntry] = {}
    for cid, data in index.items():
        tagcatproj = "\x00".join(
            [str(t).lower() for t in data.get("tags", [])]
            + [data.get("category", "").lower(), data.get("project", "").lower()]
        )
        view[cid] = _PreparedEntry(
            cid_lower=cid.lower(),
            alias_set=frozenset(a.lower() for a in data.get("aliases", [])),
            title_l=data.get("title", "").lower(),
            tagcatproj_l=tagcatproj,
            trigger_l=data.get("trigger_summary", "").lower(),
            action_l=data.get("action_summary", "").lower(),
        )
    _SEARCH_VIEW_CACHE = (id(index), view)
    return view


def _tokenize_query(q: str) -> List[str]:
    """把查询切成检索 token，中文用双字 bigram。

    为什么中文不能用单字切分：单字切分下「内存溢出」变成 内/存/溢/出 四个 token，
    而"内存""溢出"都是超高频词，任何标题里碰巧出现其中一两个字的条目都能拿分，
    真正的 OOM 条目反而被一堆噪声挤下去（实测若干高频通用词条目
    会排到显存/内存条目前面）。bigram（内存/存溢/溢出）自带语义，
    排序立刻贴合意图；单字查询（如"库"）仍按单字匹配，否则会切出空列表。
    """
    tokens = []
    for m in _CJK_RUN_RE.finditer(q):
        s = m.group(0)
        if s[0].isascii():
            tokens.append(s.lower())
        elif len(s) == 1:
            tokens.append(s)
        else:
            tokens.extend(s[i:i + 2] for i in range(len(s) - 1))
    # 去重保序：重复 token 不该让同一个字段被重复计分
    seen, out = set(), []
    for t in tokens:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def search_index_scored(query: str, top_k: int = 3,
                        tech_filter: Optional[str] = None,
                        domain_filter: Optional[str] = None) -> List[Tuple[str, int, dict]]:
    """检索并返回 [(id, score, index_entry), ...]，按分数降序、ID 升序稳定排序。"""
    index = load_index()
    q = query.strip()
    if not q:
        return []
    q_lower = q.lower()
    q_tokens = _tokenize_query(q)
    if not q_tokens:
        return []
    n_tokens = len(q_tokens)

    allowed_ids = index.keys()
    if tech_filter:
        allowed_ids = _taxonomy_filter_ids("tech", tech_filter)
    if domain_filter:
        domain_ids = _taxonomy_filter_ids("domain", domain_filter)
        allowed_ids = allowed_ids & domain_ids

    view = _search_view()
    results = []
    for cid, data in index.items():
        if cid not in allowed_ids:
            continue
        entry = view[cid]
        cid_lower = entry.cid_lower
        alias_set = entry.alias_set

        score = 0
        corroborated = q_lower == cid_lower  # 精确 canonical ID 是最高置信度

        # 1. 查询整串命中 ID / 别名（"C100"、"666660" 这类地标）
        if q_lower == cid_lower or q_lower in alias_set:
            score += _W_ID_EXACT

        # 2. 逐 token 多字段打分
        matched_tokens = 0
        for token in q_tokens:
            token_matched = False
            # 别名：整词命中与子串命中分开计权（子串至少 2 字符，单字子串命中没有区分度）
            if token == cid_lower or token in alias_set:
                score += _W_ALIAS_EXACT
                token_matched = True
            elif len(token) >= 2 and any(token in a for a in alias_set):
                score += _W_ALIAS_SUB
                token_matched = True

            if token in entry.title_l:
                score += _W_TITLE
                token_matched = True
                corroborated = True

            if token in entry.tagcatproj_l:
                score += _W_TAG_CAT_PROJ
                token_matched = True
                corroborated = True

            if token in entry.trigger_l:
                score += _W_TRIGGER
                token_matched = True
                corroborated = True

            if token in entry.action_l:
                score += _W_ACTION
                token_matched = True
                # action 中出现过短 token 仍可能只是示例字面量，不作为置信度佐证。

            if token_matched:
                matched_tokens += 1

        # 3. 覆盖率加权：命中 6/6 个 token 的条目应明显排在只命中 1/6 的前面，
        #    而不是靠"某个字段被命中很多次"把总分堆上去。
        if matched_tokens == 0 and score == 0:
            continue
        score += int(_W_COVERAGE * matched_tokens / n_tokens)
        if score < _MIN_RESULT_SCORE:
            continue
        if n_tokens == 1 and len(q_tokens[0]) < _MIN_DISTINCT_ALIAS_LEN and not corroborated:
            continue
        results.append((cid, score, data))

    results.sort(key=lambda x: (-x[1], x[0]))
    return results[:top_k]


def search_index(query: str, top_k: int = 3,
                 tech_filter: Optional[str] = None,
                 domain_filter: Optional[str] = None) -> List[dict]:
    """兼容入口：只返回 index 条目列表（tests 与旧调用点依赖这个形状）。"""
    return [data for _cid, _score, data in search_index_scored(query, top_k, tech_filter, domain_filter)]


def _bm25_index():
    """按需构建并缓存 BM25 模糊索引（数据源 database/records）。"""
    global _BM25_CACHE
    index = load_index()
    if _BM25_CACHE is not None and _BM25_CACHE[0] == id(index):
        return _BM25_CACHE[1]
    import bm25_search
    records = bm25_search.load_records(RECORDS_DIR)
    bm = bm25_search.BM25Index(records)
    _BM25_CACHE = (id(index), bm)
    return bm


def search_index_bm25_scored(query: str, top_k: int = 3,
                             tech_filter: Optional[str] = None,
                             domain_filter: Optional[str] = None) -> List[Tuple[str, float, dict]]:
    """BM25 模糊检索兜底：把记录 ID 映射回 index 条目，返回与 search_index_scored 同形状的三元组。"""
    q = query.strip()
    if not q:
        return []
    try:
        bm = _bm25_index()
        hits = bm.score_all(q)
    except Exception:
        return []
    if not hits:
        return []
    index = load_index()
    allowed_ids = index.keys()
    if tech_filter:
        allowed_ids = _taxonomy_filter_ids("tech", tech_filter)
    if domain_filter:
        domain_ids = _taxonomy_filter_ids("domain", domain_filter)
        allowed_ids = allowed_ids & domain_ids
    results = []
    for score, rec in hits:
        cid = str(rec.get("id") or "")
        data = index.get(cid)
        if data is None or cid not in allowed_ids:
            continue
        results.append((cid, round(float(score), 4), data))
        if len(results) >= top_k:
            break
    return results


def _entry_payload(cid: str, data: dict, score: Optional[int] = None) -> dict:
    """query/get 的 --json 输出共用的字段投影（键序固定即输出契约）。"""
    payload = {
        "id": cid,
        "title": data.get("title", ""),
        "trigger": data.get("trigger_summary", ""),
        "solution": data.get("action_summary", ""),
        "verify": data.get("verification", ""),
        "compact": data.get("compact_single", ""),
    }
    if score is not None:
        payload["score"] = score
    return payload


def cmd_query(args):
    """Execute search query; default text output stays < 100 tokens (JSON exempt)."""
    try:
        if getattr(args, "bm25", False):
            scored = search_index_bm25_scored(
                args.query, top_k=args.top, tech_filter=args.tech, domain_filter=args.domain)
            if not scored:
                scored = search_index_scored(
                    args.query, top_k=args.top, tech_filter=args.tech, domain_filter=args.domain)
        else:
            scored = search_index_scored(args.query, top_k=args.top, tech_filter=args.tech, domain_filter=args.domain)
            if not scored:
                # BM25 兜底必须过置信度门槛：它对任何查询都会给每个文档算分，
                # 纯噪声串（zzz / 随机 token）也能拿到 5~10 分并被误当命中，
                # 违反"无意义串返回未找到"的契约。合法查询分数普遍 >=19，
                # 实测噪声上限 ~10.2，取 12.0 留出安全边界。显式 --bm25 模式不受此限。
                fuzzy = search_index_bm25_scored(
                    args.query, top_k=args.top, tech_filter=args.tech, domain_filter=args.domain)
                BM25_FALLBACK_MIN_SCORE = 12.0
                scored = [hit for hit in fuzzy if hit[1] >= BM25_FALLBACK_MIN_SCORE]
    except ValueError as exc:
        print(f"[KB Error] {exc}", file=sys.stderr)
        sys.exit(2)

    # 机读模式：只输出 JSON，便于 AI 代理解析；不加 --json 时文本格式一字不动
    # （那套紧凑格式本身是 token 预算契约，不能"美化"）。
    if getattr(args, "json", False):
        payload = [_entry_payload(cid, data, score) for cid, score, data in scored]
        print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
        return

    if not scored:
        print("[KB] 未找到匹配坑点。")
        return
    results = [data for _cid, _score, data in scored]

    # If only 1 result returned or user specifically requested --top 1
    if len(results) == 1:
        out = results[0]["compact_single"]
        print(enforce_token_ceiling(out, ceiling=90))
        return

    # Multiple results (Top-2 or Top-3): format as numbered compact 1-liners
    lines = []
    for idx, r in enumerate(results, 1):
        lines.append(f"{idx}. {r['compact_multi']}")
    output = "\n".join(lines)
    print(enforce_token_ceiling(output, ceiling=90))


def _find_entry(target: str) -> Tuple[Optional[str], Optional[dict]]:
    """按 ID / 别名查 index，返回 (canonical_id, entry) 或 (None, None)。"""
    index = load_index()
    target_id = target.strip().upper()
    if target_id in index:
        return target_id, index[target_id]
    target_lower = target_id.lower()
    for cid, data in index.items():
        if cid.upper() == target_id or target_lower in [a.lower() for a in data.get("aliases", [])]:
            return cid, data
    return None, None


def cmd_get(args):
    """Direct lookup by ID or alias."""
    cid, matched_entry = _find_entry(args.id)
    if not matched_entry:
        print(f"[KB Error] 找不到 ID 或别名为「{args.id}」的坑点记录。", file=sys.stderr)
        sys.exit(1)

    if args.full:
        # Return full JSON card (--full 本身就是机读格式，优先于 --json)
        rec_file = SCRIPT_DIR / matched_entry["record_file"]
        if rec_file.exists():
            with open(rec_file, "r", encoding="utf-8") as f:
                print(f.read())
        else:
            print(json.dumps(matched_entry, ensure_ascii=False, indent=2))
        return

    if getattr(args, "json", False):
        print(json.dumps(_entry_payload(cid, matched_entry), ensure_ascii=False, separators=(",", ":")))
        return

    # Return compact single card (<80 tokens)
    print(enforce_token_ceiling(matched_entry["compact_single"], ceiling=90))


def cmd_list(args):
    """Print high-level summary of knowledge tree taxonomy and counts."""
    tax = _read_taxonomy()
    if tax is None:
        print("[KB] taxonomy.json 不存在，请先运行 harvest.py 构建知识库。")
        return
    total = tax.get("total_entries", 0)
    show_cats = getattr(args, "categories", False)
    print(f"=== AI Knowledge Tree Pitfall Index (Total: {total} entries) ===")
    for d_id, d_data in tax.get("domains", {}).items():
        print(f"\n[{d_data['name']}]" + (f" ({d_id})" if show_cats else ""))
        for t_id, t_data in d_data.get("tech_stacks", {}).items():
            cats = t_data.get("categories", {})
            p_count = sum(len(c["entries"]) for c in cats.values())
            print(f"  • {t_data['name']} ({t_data['project_source']}): {p_count} entries (Prefix: {t_data['prefix']})")
            if show_cats:
                cat_str = ", ".join(f"{c_id}({len(c.get('entries', []))})" for c_id, c in cats.items())
                print(f"    tech_id={t_id} | categories: {cat_str}")


# ---------------------------------------------------------------------------
# add 需要的辅助：harvest 惰性导入、slug、compact、ID 分配、原子写
# ---------------------------------------------------------------------------

def _load_harvest(quiet: bool = False):
    """惰性导入 harvest（query/get/list 不该为 add 的依赖付启动开销）。

    harvest 不 import kb，因此不存在循环导入。导入失败一律返回 None，
    调用方降级处理，绝不让 add 因为 harvest 坏了而挂掉。
    """
    if str(CODE_DIR) not in sys.path:
        sys.path.insert(0, str(CODE_DIR))
    try:
        import harvest as _harvest
        return _harvest
    except Exception as exc:  # only when harvest.py is missing or broken
        if not quiet:
            print(f"[KB Warn] 无法导入 harvest（{exc}）：本次跳过 entries 排序与 taxonomy.yaml 同步，"
                  f"下次请运行 python harvest.py 重建两份镜像。", file=sys.stderr)
        return None


def _compact_fields(title, action, verify, trigger, rid):
    """Build compact_single / compact_multi，统一复用 harvest 的两个生成器。

    背景：kb.py 此前自己拼一套（head/触发/解法/验证，ceiling 90，再截到 85/32），
    harvest 用 distill_compact_single（目标 <=78）与 distill_compact_multi（目标 <=26，
    逐字自适应削减）。两套实现让「harvest 建的卡」和「kb add 建的卡」形状、截断点、
    预算都不同，同一个库里的卡片风格分裂。这里只保留一个极简兜底，供 harvest 缺失时用。
    最后再套一层 85/32 的 enforce：合规时是空操作，不合规时按测试契约收口。
    """
    hv = _load_harvest(quiet=True)
    if hv is not None:
        try:
            single = hv.distill_compact_single(rid, title, trigger, action, verify)
            multi = hv.distill_compact_multi(rid, title, trigger, action)
            return kbtokens.enforce_token_ceiling(single, 85), kbtokens.enforce_token_ceiling(multi, 32)
        except Exception as exc:
            print(f"[KB Warn] harvest.distill_* 生成 compact 失败（{exc}），改用本地兜底。", file=sys.stderr)

    head = f"[{rid}] {title}"
    single = f"{head}\n触发: {trigger}\n解法: {action}\n验证: {verify or '核对编译输出及日志无报错'}"
    core = re.split(r"[；;。]", action)[0] if action else ""
    multi = f"{head}: {core}"
    return kbtokens.enforce_token_ceiling(single, 85), kbtokens.enforce_token_ceiling(multi, 32)


def _make_slug(rid: str) -> str:
    """按 harvest 的 slug 规则生成：DEMO-45 -> demo-045，KB-31 -> kb-031。

    原实现 f"{rid.lower().replace('-', '-')}" 是把 '-' 换成 '-'，纯无效操作，
    于是 kb add 生成的 slug 是 "demo-45"，而 harvest 生成的是 "demo-045"：
    同一 prefix 两套 slug，按 slug 反查/去重全部落空。
    """
    m = re.fullmatch(r"([A-Za-z0-9]+)-(\d+)([A-Za-z]*)", rid)
    if not m:
        return rid.lower()
    return f"{m.group(1).lower()}-{int(m.group(2)):03d}{m.group(3).lower()}"


def _next_id(prefix, tax=None):
    """Return <prefix>-N with the smallest free N (1-based), skipping existing IDs.

    来源三层，全部按结构化字段取，不再用正则扫 taxonomy.json 全文——
    全文扫描会把标题/摘要里提到的 "KB-2" 当成已用 ID（误判），
    而 --force 覆盖过的 ID（records 文件名不变）本来就该继续算"已用"。
    """
    used = set()
    pat = re.compile(rf"^{re.escape(prefix)}-(\d+)[A-Za-z]*$", re.IGNORECASE)
    if RECORDS_DIR.exists():
        for p in RECORDS_DIR.glob("*.json"):
            m = pat.match(p.stem)
            if m:
                used.add(int(m.group(1)))
    try:
        for cid in load_index().keys():
            m = pat.match(cid)
            if m:
                used.add(int(m.group(1)))
    except SystemExit:
        pass  # index 缺失时 add 后续步骤会给出更明确的报错
    if tax is None and TAXONOMY_FILE.exists():
        try:
            with open(TAXONOMY_FILE, "r", encoding="utf-8") as f:
                tax = json.load(f)
        except Exception:
            tax = None
    if tax:
        for d in tax.get("domains", {}).values():
            for t in d.get("tech_stacks", {}).values():
                for cat in t.get("categories", {}).values():
                    for eid in cat.get("entries", []):
                        m = pat.match(str(eid))
                        if m:
                            used.add(int(m.group(1)))
    n = 1
    while n in used:
        n += 1
    return f"{prefix}-{n}"


def _atomic_replace_file(path: Path, data: bytes) -> None:
    """把 data 原子地写到 path：同目录临时文件 + os.replace()。

    为什么必须这样：直接 open(path, "w") 时，进程被中断或抛异常会在磁盘上留下
    半个 JSON，index.json / taxonomy.json 当场读不出来（全库不可用）。工程史上真出现过
    并行测试把半成品 KB-2 写进真库的事故（未隔离沙箱时）。
    os.replace 在同一文件系统内是原子的：目标要么是旧内容，要么是完整的新内容，
    不存在"读到一半"的中间态。
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    with tempfile.NamedTemporaryFile("wb", dir=str(path.parent),
                                     prefix=f".{path.name}.", suffix=".tmp",
                                     delete=False) as f:
        tmp_path = Path(f.name)
        f.write(data)
        f.flush()
        try:
            os.fsync(f.fileno())
        except OSError:
            pass  # 某些文件系统/沙箱不支持 fsync，不影响 os.replace 的原子性
    try:
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _commit_all(writes):
    """writes: [(Path, bytes), ...] 统一落盘；任一步失败则回滚已替换过的文件。

    回滚用"写前快照"（旧字节）恢复，因此失败后库内容与调用前逐字节一致；
    快照为 None 表示该文件原本不存在（新建的 record），回滚时删除。
    """
    snapshots = [(p, (p.read_bytes() if p.exists() else None)) for p, _ in writes]
    for i, (p, data) in enumerate(writes):
        try:
            _atomic_replace_file(p, data)
        except Exception as exc:
            restore_failed = []
            for old_p, old in snapshots[:i]:
                try:
                    if old is None:
                        if old_p.exists():
                            old_p.unlink()
                    else:
                        _atomic_replace_file(old_p, old)
                except Exception as rb_exc:
                    restore_failed.append(f"{old_p.name}({rb_exc})")
            msg = f"写入 {p} 失败：{exc}"
            if restore_failed:
                msg += f"；回滚失败：{', '.join(restore_failed)}"
            else:
                msg += "；已写文件已回滚" if i else ""
            raise RuntimeError(msg) from exc


def _json_bytes(obj) -> bytes:
    """序列化为与旧实现逐字节一致的 JSON（ensure_ascii=False, indent=2）。"""
    return json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")


def _render_taxonomy_yaml(tax) -> bytes:
    """用 harvest.write_taxonomy_yaml 渲染 taxonomy.yaml 到同目录临时文件，读回文本。

    为什么要绕一圈：write_taxonomy_yaml 只接受"写到某路径"，而本项目要求
    "所有内容先序列化成功、再统一原子落盘"，所以先渲染到临时文件拿到字节，
    再由 _commit_all 统一原子替换；渲染失败时真文件一个都没动。
    """
    hv = _load_harvest(quiet=True)
    if hv is None:
        raise RuntimeError("harvest 不可用，无法派生 taxonomy.yaml")
    fd, tmp_name = tempfile.mkstemp(dir=str(SCRIPT_DIR), prefix=".taxonomy.yaml.", suffix=".tmp")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        hv.write_taxonomy_yaml(tax, tmp_path)
        return tmp_path.read_bytes()
    finally:
        try:
            tmp_path.unlink()
        except OSError:
            pass


def _count_mounted(tax) -> int:
    return sum(len(cat.get("entries", []))
               for d in tax.get("domains", {}).values()
               for t in d.get("tech_stacks", {}).values()
               for cat in t.get("categories", {}).values())


_SKIP_AUTO_DASH = False


def _refresh_dashboard():
    """自动刷新当前库的 dashboard.html（同步路径，失败仅告警不阻断）。"""
    if _SKIP_AUTO_DASH:
        return
    try:
        if str(CODE_DIR) not in sys.path:
            sys.path.insert(0, str(CODE_DIR))
        import viz as _viz
        _viz.SCRIPT_DIR = SCRIPT_DIR
        _viz.TAXONOMY_FILE = TAXONOMY_FILE
        _viz.INDEX_FILE = INDEX_FILE
        _viz.RECORDS_DIR = RECORDS_DIR
        _viz.DEFAULT_OUT = SCRIPT_DIR / "dashboard.html"
        rc = _viz.main([])
        if rc == 0:
            print("[KB] dashboard.html 已自动重生成（双击网页即可看到最新数据）。")
        else:
            print("[KB Warn] viz.py 重生成面板返回非零，请手工运行 viz.py。", file=sys.stderr)
    except Exception as exc:
        print(f"[KB Warn] 无法自动重生成 dashboard.html（{exc}）；请手工运行 viz.py。", file=sys.stderr)


# ---------------------------------------------------------------------------
# add / delete
# ---------------------------------------------------------------------------

def cmd_add(args):
    """Incrementally add one pitfall across records / index / taxonomy."""
    global _INDEX_CACHE, _TAXONOMY_FILTER_CACHE
    title = args.title.strip()
    if not title:
        print("[KB Error] --title 不能为空。", file=sys.stderr)
        sys.exit(1)
    action = (args.action or "").strip()
    trigger = (args.trigger or "").strip()
    verify = (args.verify or "").strip()

    # Load taxonomy (needed for default tech/category/domain and prefix).
    if not TAXONOMY_FILE.exists():
        print("[KB Error] taxonomy.json 不存在，请先运行 harvest.py 构建知识库。", file=sys.stderr)
        sys.exit(1)
    with open(TAXONOMY_FILE, "r", encoding="utf-8") as f:
        tax = json.load(f)

    domain_id = args.domain
    tech_id = args.tech
    category_id = args.category
    prefix = None
    tech_name = "General"
    category_name = "General"
    project = (args.project or "manual-add").strip()
    domain_name = "Manually Added"
    tech_obj = None

    if tech_id:
        for d_id, d_data in tax.get("domains", {}).items():
            for t_id, t_data in d_data.get("tech_stacks", {}).items():
                if t_id == tech_id:
                    tech_obj = t_data
                    prefix = t_data.get("prefix")
                    tech_name = t_data.get("name", tech_name)
                    project = (args.project or t_data.get("project_source", project))
                    domain_id = domain_id or d_id
                    domain_name = d_data.get("name", domain_name)
                    break
            if prefix:
                break
        if not prefix or tech_obj is None:
            print(f"[KB Error] 找不到 tech_id「{tech_id}」。", file=sys.stderr)
            sys.exit(2)

    if domain_id and domain_id in tax.get("domains", {}):
        domain_name = tax["domains"][domain_id].get("name", domain_name)

    # ---- 挂载前置校验（bug 修复）----
    # 旧行为：--tech 有、--category 缺失或不存在时照写 records/index，挂载静默失败，
    # 直接产出孤儿条目（index 有、taxonomy 无），total_entries 却照样 +1。
    # 现在：显式报错并退出，把可选 category 列出来，避免用户瞎猜。
    available_cats = list(tech_obj.get("categories", {}).keys()) if tech_obj else []
    if category_id and not tech_id:
        print("[KB Error] --category 必须和 --tech 一起用（分类是 tech 下的子树，单独给无法挂载）。",
              file=sys.stderr)
        sys.exit(2)
    if tech_id and not category_id:
        print(f"[KB Error] 给了 --tech「{tech_id}」就必须给 --category，否则无法挂载；"
              f"可选：{', '.join(available_cats) or '（该 tech 无分类）'}", file=sys.stderr)
        sys.exit(2)
    if tech_id and category_id and category_id not in available_cats:
        print(f"[KB Error] tech「{tech_id}」下没有 category「{category_id}」；"
              f"可选：{', '.join(available_cats) or '（该 tech 无分类）'}", file=sys.stderr)
        sys.exit(2)
    if category_id and tech_obj:
        category_name = tech_obj["categories"][category_id].get("name", category_id)

    if not prefix:
        prefix = "KB"
    rid = args.id.strip().upper() if args.id else _next_id(prefix, tax)
    rec_path = RECORDS_DIR / f"{rid}.json"
    exists_before = rec_path.exists()
    if exists_before and not args.force:
        print(f"[KB Error] ID「{rid}」已存在（{rec_path}）。要覆盖请加 --force。", file=sys.stderr)
        sys.exit(1)

    tags = [t.strip() for t in (args.tags or "").split(",") if t.strip()]
    aliases = [a.strip() for a in (args.aliases or "").split(",") if a.strip()]
    slug = _make_slug(rid)
    # 别名补 slug（demo-045 形态），与 harvest 生成的别名形态一致，按 slug 也能查到
    for a in (rid, rid.lower(), rid.split("-")[-1], slug):
        if a and a not in aliases:
            aliases.append(a)

    compact_single, compact_multi = _compact_fields(title, action, verify, trigger, rid)

    record = {
        "id": rid,
        "slug": slug,
        "original_id": rid.split("-")[-1],
        "project": project,
        "domain": domain_name,
        "domain_id": domain_id or "manual",
        "tech": tech_name,
        "tech_id": tech_id or "manual",
        "category": category_name,
        "category_id": category_id or "manual",
        "title": title,
        "trigger_conditions": trigger,
        "anti_patterns": "",
        "solutions": action,
        "verification_commands": verify,
        "tags": tags,
        "aliases": aliases,
        "compact_single": compact_single,
        "compact_multi": compact_multi,
        "raw": f"- **{rid} {title}**：{trigger}。**怎么做**：{action}。验证：{verify}",
    }

    # ---- 阶段 1：内存里算完并序列化（此时磁盘一个字节都还没动）----
    idx = load_index()
    idx[rid] = {
        "title": title,
        "project": project,
        "domain": domain_name,
        "category": category_name,
        "trigger_summary": str(trigger)[:50],
        "action_summary": str(action)[:60],
        "verification": str(verify)[:40],
        "tags": tags,
        "aliases": aliases,
        "compact_single": compact_single,
        "compact_multi": compact_multi,
        "record_file": f"database/records/{rid}.json",
    }

    mounted = False
    mount_point = None
    if tech_id:
        cat = tech_obj["categories"].get(category_id)
        if cat is not None:
            entries = cat.setdefault("entries", [])
            if rid not in entries:
                entries.append(rid)
            mounted = True
            mount_point = f"{tech_id}/{category_id}"

    # 这里刻意不用 quiet：harvest 缺失必须明确告警，否则用户会以为
    # entries 已排序、taxonomy.yaml 已同步，实际两者都被跳过了（下次 harvest 一跑顺序又变）。
    hv = _load_harvest()
    if hv is not None:
        # 排序保证自然序（DEMO-138 < DEMO-138b < DEMO-139），直接 append 会把新 ID 甩到末尾；
        # 同时把"手工加的"和"harvest 建的"排序规则统一成一套。
        hv.sort_taxonomy_entries(tax)

    # 总数直接重算挂载数，而不是 +1/-1 加减：
    # 旧代码 tax["total_entries"] += (1 if not args.force or rid not in idx else 0)，
    # 而 rid 上一行刚塞进 idx，`rid not in idx` 恒为 False，逻辑纯靠巧合；
    # 且挂载失败时总数照样 +1。重算挂载数是"事实"，永远与 taxonomy 一致。
    prev_total = tax.get("total_entries", 0)
    mounted_total = _count_mounted(tax)
    tax["total_entries"] = mounted_total

    record_bytes = _json_bytes(record)
    index_bytes = _json_bytes(idx)
    tax_bytes = _json_bytes(tax)
    yaml_bytes = None
    if hv is not None:
        try:
            yaml_bytes = _render_taxonomy_yaml(tax)
        except Exception as exc:
            print(f"[KB Warn] taxonomy.yaml 派生失败（{exc}）；taxonomy.json 仍会更新，"
                  f"请稍后运行 python harvest.py 重建 yaml。", file=sys.stderr)

    # ---- 阶段 2：统一原子落盘（失败逐字节回滚 + 非零退出）----
    writes = [(rec_path, record_bytes), (INDEX_FILE, index_bytes), (TAXONOMY_FILE, tax_bytes)]
    if yaml_bytes is not None:
        writes.append((TAXONOMY_YAML_FILE, yaml_bytes))
    try:
        _commit_all(writes)
    except Exception as exc:
        _INDEX_CACHE = None  # 磁盘已回滚，进程内缓存也不能留着这条脏数据
        print(f"[KB Error] {exc}", file=sys.stderr)
        print("[KB Error] 本次 add 未生效：records / index.json / taxonomy.json / taxonomy.yaml 均保持原状。",
              file=sys.stderr)
        sys.exit(1)

    # Invalidate in-process caches so a subsequent query in the same process sees the new entry.
    _INDEX_CACHE = None
    _TAXONOMY_FILTER_CACHE = None

    print(f"[KB] 已{'覆盖' if exists_before else '新增'} {rid} -> {rec_path}")
    if mounted:
        print(f"[KB] 索引与分类已更新（挂载点 {mount_point}），当前总数 {tax['total_entries']}"
              f"（挂载前 {prev_total}）。")
    else:
        print(f"[KB] 索引已更新，但本条【未挂载】到 taxonomy（未指定 --tech/--category）；"
              f"当前总数 {tax['total_entries']}。")
    if tax["total_entries"] != len(idx):
        print(f"[KB Warn] taxonomy 挂载数 {tax['total_entries']} 与 index 条目数 {len(idx)} 不一致"
              f"（{len(idx) - tax['total_entries']} 条记录未挂载）。", file=sys.stderr)
    if yaml_bytes is not None:
        print(f"[KB] taxonomy.yaml 已由 taxonomy.json 同步派生：{TAXONOMY_YAML_FILE.name}")

    # 自动刷新可视化面板：让「双击 dashboard.html」看到的永远是最新数据。
    _refresh_dashboard()


def _tech_domain_of(tax: dict, tech_id: str) -> Optional[str]:
    """Return the domain_id that owns tech_id, or None if no such tech.

    Tech IDs are unique across domains in this knowledge base; the first match
    is authoritative. Kept as a helper so mount mode A/B share one lookup rule.
    """
    for d_id, d in tax.get("domains", {}).items():
        if tech_id in d.get("tech_stacks", {}):
            return d_id
    return None


def _mount_new_category(args, tax, cat_id: str) -> None:
    """Mode B: create <cat_id> under --tech (auto-create tech/domain if absent)."""
    tech_id = (args.tech or "").strip()
    if not tech_id:
        print("[KB Error] 新建分类必须用 --tech 指定所属 tech_id。", file=sys.stderr)
        sys.exit(2)
    name = (args.name or "").strip() or cat_id
    domain_id = (args.domain or "").strip() or None

    owner = _tech_domain_of(tax, tech_id)
    if owner is None:
        if not domain_id:
            known = ", ".join(t for d in tax.get("domains", {}).values()
                              for t in d.get("tech_stacks", {})) or "（无）"
            print(f"[KB Error] tech「{tech_id}」不存在；新建 tech 必须给出 --domain。"
                  f"现有 tech：{known}", file=sys.stderr)
            sys.exit(2)
        dom = tax["domains"].setdefault(domain_id, {"name": domain_id, "tech_stacks": {}})
        prefix = (args.prefix or "").strip() or re.sub(r"[^A-Za-z0-9]", "", tech_id).upper()[:8] or "KB"
        tax["domains"][domain_id]["tech_stacks"][tech_id] = {
            "name": tech_id,
            "project_source": (args.project or "").strip() or tech_id,
            "slug": tech_id.lower(),
            "prefix": prefix,
            "categories": {},
        }
        print(f"[KB] tech「{tech_id}」不存在，已在 domain「{domain_id}」下新建（prefix={prefix}）。")
    else:
        if domain_id and domain_id != owner:
            print(f"[KB Error] tech「{tech_id}」属于 domain「{owner}」，与给定 --domain「{domain_id}」冲突。",
                  file=sys.stderr)
            sys.exit(2)
        domain_id = owner

    tech = tax["domains"][domain_id]["tech_stacks"][tech_id]
    categories = tech.setdefault("categories", {})
    existed = cat_id in categories
    if existed and not args.force:
        print(f"[KB Error] tech「{tech_id}」下已有 category「{cat_id}」；要覆盖请加 --force。",
              file=sys.stderr)
        sys.exit(1)
    keywords = [k.strip() for k in (args.keywords or "").split(",") if k.strip()]
    old_entries = categories.get(cat_id, {}).get("entries", [])
    categories[cat_id] = {"name": name, "keywords": keywords, "entries": old_entries}
    tax["total_entries"] = _count_mounted(tax)  # 新分类无条目，总数逻辑仍保持一致

    hv = _load_harvest(quiet=True)
    if hv is not None:
        hv.sort_taxonomy_entries(tax)
    yaml_bytes = None
    if hv is not None:
        try:
            yaml_bytes = _render_taxonomy_yaml(tax)
        except Exception as exc:
            print(f"[KB Warn] taxonomy.yaml 派生失败（{exc}）。", file=sys.stderr)

    writes = [(TAXONOMY_FILE, _json_bytes(tax))]
    if yaml_bytes is not None:
        writes.append((TAXONOMY_YAML_FILE, yaml_bytes))
    try:
        _commit_all(writes)
    except Exception as exc:
        _invalidate_caches()
        print(f"[KB Error] 新建分类失败：{exc}", file=sys.stderr)
        sys.exit(1)

    _invalidate_caches()
    verb = "重建" if existed else "新建"
    print(f"[KB] 已在 {domain_id}/{tech_id} 下{verb} category「{cat_id}」（{name}）。")
    _refresh_dashboard()


def _mount_card(args, tax) -> None:
    """Mode A: attach an existing card to <tech>/<category> and sync metadata."""
    target = (args.id or "").strip()
    if not target:
        print("[KB Error] 挂载卡片需要位置参数 <ID>（或别名）；新建分类请用 --new-category。",
              file=sys.stderr)
        sys.exit(2)
    cid, _ = _find_entry(target)
    if not cid:
        print(f"[KB Error] 找不到 ID 或别名为「{target}」的坑点记录。", file=sys.stderr)
        sys.exit(1)

    tech_id = (args.tech or "").strip()
    category_id = (args.category or "").strip()
    if not tech_id or not category_id:
        print("[KB Error] 挂载卡片必须同时给 --tech 和 --category。", file=sys.stderr)
        sys.exit(2)

    domain_id = (args.domain or "").strip() or None
    owner = _tech_domain_of(tax, tech_id)
    if owner is None:
        known = ", ".join(t for d in tax.get("domains", {}).values()
                          for t in d.get("tech_stacks", {})) or "（无）"
        print(f"[KB Error] tech「{tech_id}」不存在。现有 tech：{known}", file=sys.stderr)
        sys.exit(2)
    if domain_id and domain_id != owner:
        print(f"[KB Error] tech「{tech_id}」属于 domain「{owner}」，与给定 --domain「{domain_id}」冲突。",
              file=sys.stderr)
        sys.exit(2)
    domain_id = owner

    tech = tax["domains"][domain_id]["tech_stacks"][tech_id]
    categories = tech.get("categories", {})
    if category_id not in categories:
        print(f"[KB Error] tech「{tech_id}」下没有 category「{category_id}」；"
              f"可选：{', '.join(categories) or '（该 tech 无分类）'}", file=sys.stderr)
        sys.exit(2)
    cat = categories[category_id]

    # Detach from every previous mount point, then attach to the target.
    # A card must have exactly one mount for verify Stage 2 to pass.
    old_mounts = 0
    for d in tax.get("domains", {}).values():
        for t in d.get("tech_stacks", {}).values():
            for c in t.get("categories", {}).values():
                entries = c.get("entries", [])
                if cid in entries:
                    c["entries"] = [e for e in entries if e != cid]
                    old_mounts += 1
    cat.setdefault("entries", []).append(cid)
    tax["total_entries"] = _count_mounted(tax)

    rec_path = RECORDS_DIR / f"{cid}.json"
    if not rec_path.exists():
        # tax changed in memory only; nothing written yet — safe to abort.
        print(f"[KB Error] 卡片记录文件不存在：{rec_path}", file=sys.stderr)
        sys.exit(1)
    rec = json.loads(rec_path.read_text(encoding="utf-8"))
    dom = tax["domains"][domain_id]
    # Six placement fields must match the actual mount or verify Stage 2 fails.
    rec.update({
        "domain_id": domain_id, "domain": dom["name"],
        "tech_id": tech_id, "tech": tech["name"],
        "category_id": category_id, "category": cat["name"],
    })

    idx = dict(load_index())
    entry = idx.get(cid)
    if not isinstance(entry, dict):
        print(f"[KB Error] index 中找不到 {cid}，无法同步镜像字段。", file=sys.stderr)
        sys.exit(1)
    entry = dict(entry)  # avoid mutating the cached index object in place
    entry["domain"] = dom["name"]
    entry["category"] = cat["name"]
    idx[cid] = entry

    hv = _load_harvest(quiet=True)
    if hv is not None:
        hv.sort_taxonomy_entries(tax)
    yaml_bytes = None
    if hv is not None:
        try:
            yaml_bytes = _render_taxonomy_yaml(tax)
        except Exception as exc:
            print(f"[KB Warn] taxonomy.yaml 派生失败（{exc}）。", file=sys.stderr)

    writes = [
        (rec_path, _json_bytes(rec)),
        (INDEX_FILE, _json_bytes(idx)),
        (TAXONOMY_FILE, _json_bytes(tax)),
    ]
    if yaml_bytes is not None:
        writes.append((TAXONOMY_YAML_FILE, yaml_bytes))
    try:
        _commit_all(writes)
    except Exception as exc:
        _invalidate_caches()
        print(f"[KB Error] 挂载 {cid} 失败：{exc}", file=sys.stderr)
        sys.exit(1)

    _invalidate_caches()
    print(f"[KB] 已将 {cid} 挂载到 {domain_id}/{tech_id}/{category_id}"
          f"（移除旧挂载 {old_mounts} 处），当前总数 {tax['total_entries']}。")
    _refresh_dashboard()


def cmd_mount(args) -> None:
    """Mount a card into a category, or create a new category node.

    Mode A (default): positional <ID> + --tech/--category -> attach card,
      sync records/index placement metadata, atomic write.
    Mode B (--new-category): create a category under --tech, auto-creating
      the tech/domain when missing. Atomic write, no card touched.
    """
    if not TAXONOMY_FILE.exists():
        print("[KB Error] taxonomy.json 不存在，请先运行 harvest.py 构建知识库。", file=sys.stderr)
        sys.exit(1)
    with open(TAXONOMY_FILE, "r", encoding="utf-8") as f:
        tax = json.load(f)

    new_cat = (args.new_category or "").strip()
    if new_cat:
        _mount_new_category(args, tax, new_cat)
    else:
        _mount_card(args, tax)


def cmd_delete(args):
    """Atomically delete one pitfall across records / index / taxonomy / taxonomy.yaml."""
    global _INDEX_CACHE, _TAXONOMY_FILTER_CACHE
    cid, matched = _find_entry(args.id)
    if not matched:
        print(f"[KB Error] 找不到 ID 或别名为「{args.id}」的坑点记录。", file=sys.stderr)
        sys.exit(1)

    if not TAXONOMY_FILE.exists():
        print("[KB Error] taxonomy.json 不存在。", file=sys.stderr)
        sys.exit(1)
    with open(TAXONOMY_FILE, "r", encoding="utf-8") as f:
        tax = json.load(f)

    idx = dict(load_index())
    idx.pop(cid, None)

    removed_mounts = 0
    for d in tax.get("domains", {}).values():
        for t in d.get("tech_stacks", {}).values():
            for cat in t.get("categories", {}).values():
                entries = cat.get("entries", [])
                if cid in entries:
                    cat["entries"] = [e for e in entries if e != cid]
                    removed_mounts += 1
    tax["total_entries"] = _count_mounted(tax)

    hv = _load_harvest(quiet=True)
    yaml_bytes = None
    if hv is not None:
        try:
            yaml_bytes = _render_taxonomy_yaml(tax)
        except Exception as exc:
            print(f"[KB Warn] taxonomy.yaml 派生失败（{exc}）。", file=sys.stderr)

    writes = [(INDEX_FILE, _json_bytes(idx)), (TAXONOMY_FILE, _json_bytes(tax))]
    if yaml_bytes is not None:
        writes.append((TAXONOMY_YAML_FILE, yaml_bytes))

    rec_path = RECORDS_DIR / f"{cid}.json"
    rec_backup = rec_path.read_bytes() if rec_path.exists() else None
    try:
        _commit_all(writes)
        if rec_path.exists():
            rec_path.unlink()
    except Exception as exc:
        if rec_backup is not None and not rec_path.exists():
            try:
                _atomic_replace_file(rec_path, rec_backup)
            except Exception:
                pass
        _INDEX_CACHE = None
        _TAXONOMY_FILTER_CACHE = None
        print(f"[KB Error] 删除 {cid} 失败：{exc}", file=sys.stderr)
        sys.exit(1)

    _INDEX_CACHE = None
    _TAXONOMY_FILTER_CACHE = None
    print(f"[KB] 已删除 {cid}（移除挂载点 {removed_mounts} 处），当前总数 {tax['total_entries']}。")
    _refresh_dashboard()


_DEMO_DOMAIN_ID = "general_engineering"
_DEMO_DOMAIN_NAME = "General Engineering"
_DEMO_TECH_ID = "sample_stack"
_DEMO_TECH_META = {
    "name": "Sample Stack",
    "project_source": "sample-app",
    "slug": "demo",
    "prefix": "DEMO",
}
_DEMO_CATEGORIES = {
    "encoding_and_io": {
        "name": "Encoding & File I/O",
        "keywords": ["bom", "utf-8", "gbk", "crlf", "lf", "atomic", "encoding"],
    },
    "process_and_runtime": {
        "name": "Process & Runtime",
        "keywords": ["subprocess", "path", "port", "bind", "socket"],
    },
}
_DEMO_CARDS = (
    {
        "id": "DEMO-1",
        "category_id": "encoding_and_io",
        "title": "UTF-8 BOM 编码导致编译或解析失败",
        "trigger": "文件含 utf-8-sig BOM 头 EF BB BF 导致编译或 JSON/Shell 解析失败",
        "action": "统一用无 BOM 的 encoding='utf-8' 读写；检查并剥离前 3 字节 EF BB BF",
        "verify": "python -c \"assert not open(p,'rb').read(3).startswith(b'\\xef\\xbb\\xbf')\"",
        "tags": ["bom", "utf-8", "encoding"],
        "aliases": ["BOM", "utf-8-sig", "EF BB BF"],
    },
    {
        "id": "DEMO-2",
        "category_id": "encoding_and_io",
        "title": "Windows 控制台 GBK 编码导致 stdout 乱码或崩溃",
        "trigger": "Windows 终端 cp936/GBK 下输出 Unicode 字符触发 UnicodeEncodeError",
        "action": "入口处对 sys.stdout/stderr 调用 reconfigure(encoding='utf-8')；状态标记用纯 ASCII",
        "verify": "python -c \"import sys; sys.stdout.reconfigure(encoding='utf-8'); print('OK')\"",
        "tags": ["windows", "gbk", "stdout", "encoding"],
        "aliases": ["GBK", "cp936", "UnicodeEncodeError"],
    },
    {
        "id": "DEMO-3",
        "category_id": "process_and_runtime",
        "title": "subprocess 调用命令时报 FileNotFoundError 或命中错误版本",
        "trigger": "subprocess.run 在未激活 venv 或 PATH 差异下找不到命令或命中旧版",
        "action": "Python 模块改用 [sys.executable, '-m', ...]；外部命令先用 shutil.which 解析完整路径",
        "verify": "python -c \"import shutil, sys; assert shutil.which('python') or sys.executable\"",
        "tags": ["subprocess", "path", "venv"],
        "aliases": ["subprocess", "PATH", "FileNotFoundError"],
    },
    {
        "id": "DEMO-4",
        "category_id": "process_and_runtime",
        "title": "本地服务端口绑定失败或重启报端口被占用",
        "trigger": "绑定 0.0.0.0 暴露服务或重启处于 TIME_WAIT 的端口报 Address already in use",
        "action": "本地工具默认绑定 127.0.0.1 并开启 SO_REUSEADDR，或用 socket 探测空闲端口",
        "verify": "python -c \"import socket; s=socket.socket(); s.bind(('127.0.0.1',0)); s.close()\"",
        "tags": ["port", "socket", "bind"],
        "aliases": ["EADDRINUSE", "TIME_WAIT", "SO_REUSEADDR"],
    },
    {
        "id": "DEMO-5",
        "category_id": "encoding_and_io",
        "title": "Git 跨平台 LF/CRLF 换行符混用导致脚本执行失败",
        "trigger": "Windows autocrlf 将脚本转为 CRLF，在 Linux/WSL 下报 bad interpreter",
        "action": "在 .gitattributes 固定 *.sh/*.py 为 text eol=lf，并在 CI 检查行尾",
        "verify": "python -c \"assert b'\\r\\n' not in open(p,'rb').read()\"",
        "tags": ["git", "crlf", "lf"],
        "aliases": ["CRLF", "autocrlf", "eol=lf"],
    },
    {
        "id": "DEMO-6",
        "category_id": "encoding_and_io",
        "title": "直接写文件导致异常中断后配置或索引被截断",
        "trigger": "open(path, 'w') 原地覆盖关键 JSON/YAML 时崩溃留下半截损坏文件",
        "action": "先写入同目录临时文件并 flush/fsync，再用 os.replace(tmp, path) 原子替换",
        "verify": "python -c \"import os, tempfile; assert hasattr(os, 'replace')\"",
        "tags": ["atomic", "io", "json"],
        "aliases": ["os.replace", "atomic-write"],
    },
)


def _ensure_demo_taxonomy(tax: dict) -> dict:
    """确保 taxonomy 中存在 Demo 示例的 domain / tech / categories 节点（不破坏已有条目）。"""
    tax.setdefault("version", "1.0")
    domains = tax.setdefault("domains", {})
    dom = domains.setdefault(_DEMO_DOMAIN_ID, {"name": _DEMO_DOMAIN_NAME, "tech_stacks": {}})
    dom.setdefault("name", _DEMO_DOMAIN_NAME)
    tech_stacks = dom.setdefault("tech_stacks", {})
    tech = tech_stacks.setdefault(
        _DEMO_TECH_ID,
        {**_DEMO_TECH_META, "categories": {}},
    )
    for k, v in _DEMO_TECH_META.items():
        tech.setdefault(k, v)
    cats = tech.setdefault("categories", {})
    for cat_id, meta in _DEMO_CATEGORIES.items():
        cat = cats.setdefault(
            cat_id,
            {"name": meta["name"], "keywords": list(meta["keywords"]), "entries": []},
        )
        cat.setdefault("name", meta["name"])
        cat.setdefault("keywords", list(meta["keywords"]))
        cat.setdefault("entries", [])
    return cats


def cmd_demo(args):
    """幂等初始化当前 --root 为包含 6 张通用工程避坑示例卡的可检索知识库。"""
    SCRIPT_DIR.mkdir(parents=True, exist_ok=True)
    RECORDS_DIR.mkdir(parents=True, exist_ok=True)

    idx = {}
    if INDEX_FILE.exists():
        with open(INDEX_FILE, "r", encoding="utf-8") as f:
            idx = json.load(f)

    tax = _read_taxonomy()
    if tax is None:
        tax = {"version": "1.0", "total_entries": 0, "domains": {}}

    cats = _ensure_demo_taxonomy(tax)
    mounted_ids = {
        str(eid)
        for d in tax.get("domains", {}).values()
        for t in d.get("tech_stacks", {}).values()
        for c in t.get("categories", {}).values()
        for eid in c.get("entries", [])
    }

    writes = []
    added_count = 0
    for card in _DEMO_CARDS:
        rid = card["id"]
        cat_id = card["category_id"]
        rec_path = RECORDS_DIR / f"{rid}.json"
        if rec_path.exists() and rid in idx and rid in mounted_ids:
            continue

        title = card["title"]
        trigger = card["trigger"]
        action = card["action"]
        verify = card["verify"]
        slug = _make_slug(rid)
        aliases = list(card["aliases"])
        for a in (rid, rid.lower(), rid.split("-")[-1], slug):
            if a and a not in aliases:
                aliases.append(a)

        compact_single, compact_multi = _compact_fields(title, action, verify, trigger, rid)
        cat_name = cats[cat_id]["name"]
        record = {
            "id": rid,
            "slug": slug,
            "original_id": rid.split("-")[-1],
            "project": _DEMO_TECH_META["project_source"],
            "domain": _DEMO_DOMAIN_NAME,
            "domain_id": _DEMO_DOMAIN_ID,
            "tech": _DEMO_TECH_META["name"],
            "tech_id": _DEMO_TECH_ID,
            "category": cat_name,
            "category_id": cat_id,
            "title": title,
            "trigger_conditions": trigger,
            "anti_patterns": "",
            "solutions": action,
            "verification_commands": verify,
            "tags": list(card["tags"]),
            "aliases": aliases,
            "compact_single": compact_single,
            "compact_multi": compact_multi,
            "raw": f"- **{rid} {title}**：{trigger}。**怎么做**：{action}。验证：{verify}",
        }
        idx[rid] = {
            "title": title,
            "project": _DEMO_TECH_META["project_source"],
            "domain": _DEMO_DOMAIN_NAME,
            "category": cat_name,
            "trigger_summary": trigger[:50],
            "action_summary": action[:60],
            "verification": verify[:40],
            "tags": list(card["tags"]),
            "aliases": aliases,
            "compact_single": compact_single,
            "compact_multi": compact_multi,
            "record_file": f"database/records/{rid}.json",
        }
        if rid not in mounted_ids:
            cats[cat_id].setdefault("entries", []).append(rid)
            mounted_ids.add(rid)
        writes.append((rec_path, _json_bytes(record)))
        added_count += 1

    if not writes and INDEX_FILE.exists() and TAXONOMY_FILE.exists() and TAXONOMY_YAML_FILE.exists():
        print(f"[KB] Demo 知识库已就绪（{len(_DEMO_CARDS)}/{len(_DEMO_CARDS)} 条已存在，跳过写入）。")
        if not (SCRIPT_DIR / "dashboard.html").exists():
            _refresh_dashboard()
        return

    hv = _load_harvest(quiet=True)
    if hv is not None:
        hv.sort_taxonomy_entries(tax)
    tax["total_entries"] = _count_mounted(tax)

    writes.append((INDEX_FILE, _json_bytes(idx)))
    writes.append((TAXONOMY_FILE, _json_bytes(tax)))
    if hv is not None:
        try:
            writes.append((TAXONOMY_YAML_FILE, _render_taxonomy_yaml(tax)))
        except Exception as exc:
            print(f"[KB Warn] taxonomy.yaml 派生失败（{exc}）。", file=sys.stderr)

    try:
        _commit_all(writes)
    except Exception as exc:
        _invalidate_caches()
        print(f"[KB Error] demo 初始化失败：{exc}", file=sys.stderr)
        sys.exit(1)

    _invalidate_caches()
    print(f"[KB] Demo 知识库初始化完成：写入 {added_count} 条示例卡片，当前总数 {tax['total_entries']}。")
    _refresh_dashboard()


def _parse_csv_list(raw: Optional[str]) -> List[str]:
    if not raw:
        return []
    return [x.strip() for x in str(raw).split(",") if x.strip()]


def cmd_update(args):
    """原子更新已有卡片字段或追加别名，重算 compact 并同步 index。"""
    if not INDEX_FILE.exists():
        print("[KB Error] 索引文件不存在，无法更新。", file=sys.stderr)
        sys.exit(1)

    cid, _ = _find_entry(args.id)
    if not cid:
        print(f"[KB Error] 未找到条目: {args.id}", file=sys.stderr)
        sys.exit(1)

    rec_path = RECORDS_DIR / f"{cid}.json"
    if not rec_path.exists():
        print(f"[KB Error] 记录文件缺失: {rec_path}", file=sys.stderr)
        sys.exit(1)

    with open(rec_path, "r", encoding="utf-8") as f:
        record = json.load(f)
    with open(INDEX_FILE, "r", encoding="utf-8") as f:
        idx = json.load(f)

    changed = False
    field_map = [
        ("title", "title"),
        ("trigger", "trigger_conditions"),
        ("action", "solutions"),
        ("verify", "verification_commands"),
    ]
    for arg_name, rec_key in field_map:
        val = getattr(args, arg_name, None)
        if val is not None:
            record[rec_key] = val
            changed = True

    if getattr(args, "tags", None) is not None:
        record["tags"] = _parse_csv_list(args.tags)
        changed = True

    if getattr(args, "aliases", None) is not None:
        base_aliases = _parse_csv_list(args.aliases)
        for core in (cid, cid.lower(), record.get("slug", "")):
            if core and core not in base_aliases:
                base_aliases.append(core)
        record["aliases"] = base_aliases
        changed = True

    add_aliases = _parse_csv_list(getattr(args, "add_aliases", None))
    if add_aliases:
        existing = list(record.get("aliases", []))
        for a in add_aliases:
            if a not in existing:
                existing.append(a)
        record["aliases"] = existing
        changed = True

    if not changed:
        print(f"[KB] 未指定任何修改字段，{cid} 保持不变。")
        return

    title = record.get("title", "")
    trigger = record.get("trigger_conditions", "")
    action = record.get("solutions", "")
    verify = record.get("verification_commands", "")
    compact_single, compact_multi = _compact_fields(title, action, verify, trigger, cid)
    record["compact_single"] = compact_single
    record["compact_multi"] = compact_multi

    entry = dict(idx.get(cid, {}))
    entry.update({
        "title": title,
        "project": record.get("project", entry.get("project", "")),
        "domain": record.get("domain", entry.get("domain", "")),
        "category": record.get("category", entry.get("category", "")),
        "trigger_summary": trigger[:50],
        "action_summary": action[:60],
        "verification": verify[:40],
        "tags": list(record.get("tags", [])),
        "aliases": list(record.get("aliases", [])),
        "compact_single": compact_single,
        "compact_multi": compact_multi,
        "record_file": f"database/records/{cid}.json",
    })
    idx[cid] = entry

    try:
        _commit_all([(rec_path, _json_bytes(record)), (INDEX_FILE, _json_bytes(idx))])
    except Exception as exc:
        _invalidate_caches()
        print(f"[KB Error] 更新 {cid} 失败：{exc}", file=sys.stderr)
        sys.exit(1)

    _invalidate_caches()
    print(f"[KB] 已更新 {cid} -> {rec_path}")
    _refresh_dashboard()


def cmd_export(args):
    """导出知识库（支持 --tech / --domain 过滤）为便携 JSON Bundle 或 Markdown。"""
    if not INDEX_FILE.exists():
        print("[KB Error] 索引文件不存在，无法导出。", file=sys.stderr)
        sys.exit(1)

    idx = load_index()
    allowed: Optional[Set[str]] = None
    if getattr(args, "tech", None):
        t_ids = _taxonomy_filter_ids("tech", args.tech)
        allowed = t_ids if allowed is None else (allowed & t_ids)
    if getattr(args, "domain", None):
        d_ids = _taxonomy_filter_ids("domain", args.domain)
        allowed = d_ids if allowed is None else (allowed & d_ids)

    ids = sorted(idx.keys()) if allowed is None else sorted(cid for cid in idx if cid in allowed)
    records = []
    for cid in ids:
        rp = RECORDS_DIR / f"{cid}.json"
        if rp.exists():
            with open(rp, "r", encoding="utf-8") as f:
                records.append(json.load(f))

    fmt = getattr(args, "format", None)
    out_path = getattr(args, "output", None)
    if not fmt:
        fmt = "md" if (out_path and str(out_path).lower().endswith(".md")) else "json"

    if fmt == "md":
        lines = [f"# AI Knowledge Tree Export ({len(records)} entries)", ""]
        for rec in records:
            rid = rec.get("id", "")
            title = rec.get("title", "")
            trig = rec.get("trigger_conditions", "")
            act = rec.get("solutions", "")
            ver = rec.get("verification_commands", "")
            lines.append(f"- **{rid} {title}**: {trig} → **怎么做**：{act} | **验证**：{ver}")
        payload = "\n".join(lines) + "\n"
    else:
        bundle = {
            "version": "1.0",
            "format": "aitree-bundle",
            "count": len(records),
            "records": records,
        }
        payload = json.dumps(bundle, ensure_ascii=False, indent=2) + "\n"

    if out_path:
        p = Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(payload, encoding="utf-8")
        print(f"[KB] 已导出 {len(records)} 条记录 ({fmt}) -> {p}")
    else:
        print(payload, end="")


def cmd_import(args):
    """从导出的 JSON Bundle 导入卡片，按 --on-conflict 处理冲突并保持四向一致。"""
    src = Path(args.file)
    if not src.exists():
        print(f"[KB Error] 导入文件不存在: {src}", file=sys.stderr)
        sys.exit(1)

    data = json.loads(src.read_text(encoding="utf-8"))
    if isinstance(data, dict) and "records" in data:
        records = list(data["records"])
    elif isinstance(data, list):
        records = list(data)
    elif isinstance(data, dict) and "id" in data and "title" in data:
        records = [data]
    else:
        print("[KB Error] 无效的导入格式：需为 aitree-bundle JSON 或记录数组。", file=sys.stderr)
        sys.exit(1)

    SCRIPT_DIR.mkdir(parents=True, exist_ok=True)
    RECORDS_DIR.mkdir(parents=True, exist_ok=True)

    idx = {}
    if INDEX_FILE.exists():
        with open(INDEX_FILE, "r", encoding="utf-8") as f:
            idx = json.load(f)

    tax = _read_taxonomy()
    if tax is None:
        tax = {"version": "1.0", "total_entries": 0, "domains": {}}

    mounted_map: Dict[str, Tuple[str, str, str]] = {}
    for did, dom in tax.get("domains", {}).items():
        for tid, tech in dom.get("tech_stacks", {}).items():
            for cid_cat, cat in tech.get("categories", {}).items():
                for eid in cat.get("entries", []):
                    mounted_map[str(eid)] = (did, tid, cid_cat)

    conflict_mode = getattr(args, "on_conflict", "skip")
    writes = []
    imported = 0
    skipped = 0

    for raw_rec in records:
        rec = dict(raw_rec)
        rid = str(rec.get("id", "")).strip()
        title = str(rec.get("title", "")).strip()
        if not title:
            continue

        did = str(rec.get("domain_id") or "general_engineering")
        dname = str(rec.get("domain") or "General Engineering")
        tid = str(rec.get("tech_id") or "general")
        tname = str(rec.get("tech") or "General")
        cat_id = str(rec.get("category_id") or "general")
        cat_name = str(rec.get("category") or "General")
        proj = str(rec.get("project") or tid)
        prefix = (rid.split("-")[0] if "-" in rid else "KB").upper()

        dom = tax.setdefault("domains", {}).setdefault(did, {"name": dname, "tech_stacks": {}})
        tech = dom.setdefault("tech_stacks", {}).setdefault(tid, {
            "name": tname,
            "project_source": proj,
            "slug": prefix.lower(),
            "prefix": prefix,
            "categories": {},
        })
        cat = tech.setdefault("categories", {}).setdefault(cat_id, {
            "name": cat_name,
            "keywords": [],
            "entries": [],
        })

        exists = bool(rid and ((RECORDS_DIR / f"{rid}.json").exists() or rid in idx))
        if exists:
            if conflict_mode == "skip":
                skipped += 1
                continue
            if conflict_mode == "rename" or not rid:
                rid = _next_id(prefix, tax)
        elif not rid:
            rid = _next_id(prefix, tax)

        slug = _make_slug(rid)
        trigger = str(rec.get("trigger_conditions", "") or "")
        action = str(rec.get("solutions", "") or "")
        verify = str(rec.get("verification_commands", "") or "")
        compact_single, compact_multi = _compact_fields(title, action, verify, trigger, rid)

        aliases = list(rec.get("aliases", []))
        for core in (rid, rid.lower(), slug):
            if core and core not in aliases:
                aliases.append(core)

        rec.update({
            "id": rid,
            "slug": slug,
            "domain_id": did,
            "domain": dom.get("name", dname),
            "tech_id": tid,
            "tech": tech.get("name", tname),
            "category_id": cat_id,
            "category": cat.get("name", cat_name),
            "project": proj,
            "aliases": aliases,
            "compact_single": compact_single,
            "compact_multi": compact_multi,
        })

        idx[rid] = {
            "title": title,
            "project": proj,
            "domain": rec["domain"],
            "category": rec["category"],
            "trigger_summary": trigger[:50],
            "action_summary": action[:60],
            "verification": verify[:40],
            "tags": list(rec.get("tags", [])),
            "aliases": aliases,
            "compact_single": compact_single,
            "compact_multi": compact_multi,
            "record_file": f"database/records/{rid}.json",
        }

        if rid in mounted_map:
            old_d, old_t, old_c = mounted_map[rid]
            if (old_d, old_t, old_c) != (did, tid, cat_id):
                old_entries = tax["domains"][old_d]["tech_stacks"][old_t]["categories"][old_c]["entries"]
                tax["domains"][old_d]["tech_stacks"][old_t]["categories"][old_c]["entries"] = [
                    e for e in old_entries if e != rid
                ]
                cat.setdefault("entries", []).append(rid)
                mounted_map[rid] = (did, tid, cat_id)
        else:
            cat.setdefault("entries", []).append(rid)
            mounted_map[rid] = (did, tid, cat_id)

        writes.append((RECORDS_DIR / f"{rid}.json", _json_bytes(rec)))
        imported += 1

    hv = _load_harvest(quiet=True)
    if hv is not None:
        hv.sort_taxonomy_entries(tax)
    tax["total_entries"] = _count_mounted(tax)

    writes.append((INDEX_FILE, _json_bytes(idx)))
    writes.append((TAXONOMY_FILE, _json_bytes(tax)))
    if hv is not None:
        try:
            writes.append((TAXONOMY_YAML_FILE, _render_taxonomy_yaml(tax)))
        except Exception as exc:
            print(f"[KB Warn] taxonomy.yaml 派生失败（{exc}）。", file=sys.stderr)

    try:
        _commit_all(writes)
    except Exception as exc:
        _invalidate_caches()
        print(f"[KB Error] 导入失败：{exc}", file=sys.stderr)
        sys.exit(1)

    _invalidate_caches()
    print(f"[KB] 导入完成：写入 {imported} 条，跳过 {skipped} 条，当前总数 {tax['total_entries']}。")
    _refresh_dashboard()


def _extract_root_flag(argv: List[str]) -> Tuple[Optional[str], List[str]]:
    """支持在任意位置传入 `--root <dir>` 或 `--root=<dir>`，不影响裸查询语法。"""
    root_val: Optional[str] = None
    rest: List[str] = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == "--root" and i + 1 < len(argv):
            root_val = argv[i + 1]
            i += 2
            continue
        if tok.startswith("--root="):
            root_val = tok.split("=", 1)[1]
            i += 1
            continue
        rest.append(tok)
        i += 1
    return root_val, rest


def main(argv=None):
    # 裸查询允许跟查询选项；仅当首个位置参数不是子命令时补上 query。
    commands = ("query", "get", "list", "add", "delete", "mount", "demo", "update", "export", "import", "help")
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    root_arg, argv_list = _extract_root_flag(raw_argv)
    env_root = os.environ.get("AITREE_ROOT", "").strip()
    if root_arg:
        configure_root(Path(root_arg))
    elif env_root:
        configure_root(Path(env_root))

    if argv_list and not argv_list[0].startswith("-") and argv_list[0] not in commands:
        argv_list.insert(0, "query")

    parser = argparse.ArgumentParser(description="Ultra-Lightweight CLI Query Tool for AI Agents (<100 tokens)")
    parser.add_argument("--root", type=str, default=None, help="Knowledge base root directory (default: repo or AITREE_ROOT)")
    subparsers = parser.add_subparsers(dest="subcommand", help="Available subcommands")

    # Subcommand: query
    query_parser = subparsers.add_parser("query", help="Query pitfall knowledge tree")
    query_parser.add_argument("query", type=str, help="Search keywords or error codes")
    query_parser.add_argument("--top", type=int, default=3, choices=[1, 2, 3], help="Max results (default: 3)")
    query_parser.add_argument("--tech", type=str, default=None, help="Filter by tech stack or project")
    query_parser.add_argument("--domain", type=str, default=None, help="Filter by technical domain")
    query_parser.add_argument("--json", action="store_true",
                              help="Machine-readable JSON output (id/title/trigger/solution/verify/compact/score)；"
                                   "--json 为机读结构化输出，不受文本模式 <100 tokens 预算约束；预算承诺仅针对默认文本输出")
    query_parser.add_argument("--bm25", action="store_true",
                              help="Force BM25 fuzzy search first (falls back to lexical search); "
                                   "default is lexical first, BM25 fallback when no lexical hits")

    # Subcommand: get
    get_parser = subparsers.add_parser("get", help="Get pitfall card by canonical ID")
    get_parser.add_argument("id", type=str, help="Canonical ID (e.g. DEMO-1, KB-1)")
    get_parser.add_argument("--full", action="store_true", help="Print full JSON entity card")
    get_parser.add_argument("--json", action="store_true",
                            help="Machine-readable JSON output (id/title/trigger/solution/verify/compact)；"
                                 "--json 为机读结构化输出，不受文本模式 <100 tokens 预算约束；预算承诺仅针对默认文本输出")

    # Subcommand: list
    list_parser = subparsers.add_parser("list", help="List domains and tech stack summary")
    list_parser.add_argument("--categories", action="store_true",
                             help="Also show tech_id and category_id list for kb add")

    # Subcommand: add (incremental pitfall entry)
    add_parser = subparsers.add_parser(
        "add",
        help="Add one pitfall incrementally",
        description="新增一条坑点。给了 --tech 就必须给存在的 --category（否则显式报错退出，不写孤儿）；"
                    "不给 --tech 只写 records/index、不挂载到 taxonomy。写盘为原子替换，失败自动回滚。",
    )
    add_parser.add_argument("--title", type=str, required=True, help="Pitfall title")
    add_parser.add_argument("--trigger", type=str, default="", help="Trigger condition")
    add_parser.add_argument("--action", type=str, default="", help="Solution / how to fix")
    add_parser.add_argument("--verify", type=str, default="", help="Verification command")
    add_parser.add_argument("--id", type=str, default=None, help="Canonical ID (default: auto <PREFIX>-N)")
    add_parser.add_argument("--tech", type=str, default=None,
                            help="tech_id to mount under (requires --category)")
    add_parser.add_argument("--category", type=str, default=None,
                            help="category_id within the tech stack (required with --tech)")
    add_parser.add_argument("--domain", type=str, default=None, help="domain_id override")
    add_parser.add_argument("--project", type=str, default=None, help="Project/source name")
    add_parser.add_argument("--tags", type=str, default="", help="Comma-separated tags")
    add_parser.add_argument("--aliases", type=str, default="", help="Comma-separated aliases")
    add_parser.add_argument("--force", action="store_true", help="Overwrite an existing ID")

    # Subcommand: delete
    del_parser = subparsers.add_parser("delete", help="Delete one pitfall card by ID or alias")
    del_parser.add_argument("id", type=str, help="Canonical ID or alias to delete")

    # Subcommand: mount (attach a card to a category, or create a category node)
    mount_parser = subparsers.add_parser(
        "mount",
        help="Mount a card into a category, or create a new category node",
        description="两种模式：① 给位置参数 <ID> 把已有卡片挂到 --tech/--category（补孤儿/改归类，"
                    "同步 record/index 元数据）；② 用 --new-category 在指定 tech 下新建分类"
                    "（tech/domain 不存在时自动创建）。均为原子写，失败逐字节回滚。",
    )
    mount_parser.add_argument("id", type=str, nargs="?", default=None,
                              help="Card ID or alias to mount (omit when using --new-category)")
    mount_parser.add_argument("--tech", type=str, default=None,
                              help="Target tech_id (both modes)")
    mount_parser.add_argument("--category", type=str, default=None,
                              help="Target category_id (mode ① mounting a card)")
    mount_parser.add_argument("--domain", type=str, default=None, help="Target domain_id (optional)")
    mount_parser.add_argument("--new-category", type=str, default=None, dest="new_category",
                              help="Mode ②: create this category_id under --tech")
    mount_parser.add_argument("--name", type=str, default=None,
                              help="Display name for a new category (mode ②)")
    mount_parser.add_argument("--keywords", type=str, default="",
                              help="Comma-separated keywords for a new category (mode ②)")
    mount_parser.add_argument("--prefix", type=str, default=None,
                              help="ID prefix when auto-creating a tech (mode ②)")
    mount_parser.add_argument("--project", type=str, default=None,
                              help="project_source when auto-creating a tech (mode ②)")
    mount_parser.add_argument("--force", action="store_true",
                              help="Overwrite an existing category (mode ②)")

    # Subcommand: demo (seed 6 generic demo pitfall cards into target root)
    subparsers.add_parser(
        "demo",
        help="Initialize target root with 6 generic demo pitfall cards (idempotent)",
    )

    # Subcommand: update (granular field / alias update)
    upd_parser = subparsers.add_parser("update", help="Update fields or append aliases on an existing card")
    upd_parser.add_argument("id", type=str, help="Canonical ID or alias")
    upd_parser.add_argument("--title", type=str, default=None, help="New title")
    upd_parser.add_argument("--trigger", type=str, default=None, help="New trigger conditions")
    upd_parser.add_argument("--action", type=str, default=None, help="New solution/action")
    upd_parser.add_argument("--verify", type=str, default=None, help="New verification command")
    upd_parser.add_argument("--tags", type=str, default=None, help="Comma-separated tags (replaces existing)")
    upd_parser.add_argument("--aliases", type=str, default=None, help="Comma-separated aliases (replaces existing)")
    upd_parser.add_argument("--add-aliases", type=str, default=None, dest="add_aliases", help="Comma-separated aliases to append")

    # Subcommand: export
    exp_parser = subparsers.add_parser("export", help="Export cards to a portable JSON bundle or Markdown")
    exp_parser.add_argument("-o", "--output", type=str, default=None, help="Output file path (defaults to stdout)")
    exp_parser.add_argument("--format", choices=["json", "md"], default=None, help="Export format")
    exp_parser.add_argument("--tech", type=str, default=None, help="Filter by tech_id or name")
    exp_parser.add_argument("--domain", type=str, default=None, help="Filter by domain_id or name")

    # Subcommand: import
    imp_parser = subparsers.add_parser("import", help="Import cards from an exported JSON bundle")
    imp_parser.add_argument("file", type=str, help="Path to exported JSON bundle")
    imp_parser.add_argument("--on-conflict", choices=["skip", "overwrite", "rename"], default="skip",
                            dest="on_conflict", help="How to handle existing IDs (default: skip)")

    args = parser.parse_args(argv_list)

    if args.subcommand == "query":
        cmd_query(args)
    elif args.subcommand == "get":
        cmd_get(args)
    elif args.subcommand == "list":
        cmd_list(args)
    elif args.subcommand == "add":
        cmd_add(args)
    elif args.subcommand == "delete":
        cmd_delete(args)
    elif args.subcommand == "mount":
        cmd_mount(args)
    elif args.subcommand == "demo":
        cmd_demo(args)
    elif args.subcommand == "update":
        cmd_update(args)
    elif args.subcommand == "export":
        cmd_export(args)
    elif args.subcommand == "import":
        cmd_import(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
