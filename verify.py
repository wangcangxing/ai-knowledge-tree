#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
verify.py - 端到端自检套件（退出码 0 = 全过，1 = 有失败）

设计原则（为什么这样写）
------------------------
旧版把"每个源项目应该有几条""库里应该有几条"写成了 Python 常量：
    EXPECTED_PROJECT_COUNTS = {"模型优化": 203, ...}   # 13 项手工点数
    EXPECTED_DB_ENTRIES     = 564
这些数字不是不变量，只是某次手工点出来的历史快照。源文件每涨几条、库里每加一张
卡，就必须有人回来改常量；忘了改就红，改错了就成了"假绿"。变更记录里反复出现的
"verify 又红了"全都源于此。

新版把校验拆成两类，且都只依赖**可自动推导的事实**，不再有手写数字：

  * 回归守卫（Stage 1）：用 harvest 的**同一个解析器**现算源文件条目数，与
    baseline.json 里记录的上次基线比对。数据真的变了 -> 显式跑 --update-baseline
    记录新基线；解析器退化了 -> 修 harvest。两者不再混淆。
  * 自洽性（Stage 2）：records / index / taxonomy 四向严格相等，每条记录在
    taxonomy 里恰好挂载一次。这才是"库被写坏"的真信号，与库有多大无关——
    库大库小由数据决定，不设上限。

其余 Stage 是对外契约（compact 字段预算、CLI 查询、token 上限、容器隔离），
阈值属于工程契约，不随数据量变化，因此仍然硬编码，但会注明出处。

用法:
    python verify.py                  # 跑全部 6 个 Stage
    python verify.py --stage 2        # 只跑某一段，便于定位
    python verify.py --update-baseline  # 重新记录基线（源条目数 / 结构形状 / 白名单）
"""

import argparse
import json
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

# Windows 控制台编码：只在 win32 上尝试，失败不影响主流程
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

PROJECT_ROOT = Path(__file__).resolve().parent
CONTAINER_ROOT = PROJECT_ROOT.parent

KB_SCRIPT = PROJECT_ROOT / "kb.py"
INDEX_FILE = PROJECT_ROOT / "database" / "index.json"
RECORDS_DIR = PROJECT_ROOT / "database" / "records"
TAXONOMY_JSON = PROJECT_ROOT / "taxonomy.json"
TAXONOMY_YAML = PROJECT_ROOT / "taxonomy.yaml"
BASELINE_REPORT = PROJECT_ROOT / "执行报告-首次运行.md"
BASELINE_FILE = PROJECT_ROOT / "baseline.json"
BASELINE_VERSION = 1

# token 计量统一走 kbtokens（全工程唯一实现）。
# 旧版在这里另抄了一套估算公式（CJK*1.5 + 词数），与 harvest / kb 的口径都不同，
# 于是同一张卡在三处量出三个数——这正是"永远修不好"的根源之一。
from kbtokens import count_tokens, count_tokens_conservative  # noqa: E402

# --- 工程契约（不是数据量）-------------------------------------------------
# 引用出处：tests/test_token_budget.py 断言 compact_single <= 85 / compact_multi <= 32。
# 这两个上限由「单条输出 < 100 tokens」的对外承诺反推而来，属于产品契约，
# 数据层修好后必须满足，不能为了让输出变绿而放宽。
COMPACT_SINGLE_BUDGET = 85
COMPACT_MULTI_BUDGET = 32

# 对外承诺：任一 kb query 输出严格 < 100 tokens（Stage 4 / Stage 5 使用严格口径）。
QUERY_TOKEN_CEILING = 100

# taxonomy 形状契约：这是**结构**（分区骨架），不是数据量。
# 数据量（挂了多少条）不设上限，由 Stage 2 的四向相等单独保证。
# 31 categories 是**事实**，不是临时偏离：TIKU-35 原先悬空，本轮挂到
# web_frontend_userscript/tampermonkey_dom_automation/manual_additions（该分类为本轮新建）。
# 硬把条目塞进不相关分类来守住"30"才是反模式，所以契约显式变成 31。
# 结构要再演进时必须显式改这里（并在 error 信息里说清是结构变更，不是数据漂移）。
EXPECTED_DOMAIN_COUNT = 7
EXPECTED_TECH_STACK_COUNT = 13
EXPECTED_CATEGORY_COUNT = 31

DEFAULT_TAXONOMY_SHAPE = {
    "domains": EXPECTED_DOMAIN_COUNT,
    "tech_stacks": EXPECTED_TECH_STACK_COUNT,
    "categories": EXPECTED_CATEGORY_COUNT,
}

REQUIRED_RECORD_FIELDS = [
    "id", "project", "title", "trigger_conditions", "solutions",
    "verification_commands", "tags", "aliases", "compact_single", "compact_multi",
]

# 报告输出用的分隔线（集中定义，避免各处粘贴的字面量长度悄悄漂移）。
_SEP = "=================================================================="

# 每个 Stage 失败时收集的问题（不中断后续检查，便于一次看全）
PROBLEMS: List[str] = []
# 当前 Stage 开始时的问题数；用于判断"本段是否干干净净"，
# 而不是看全局 PROBLEMS（否则前面 Stage 红了会连带影响后面 Stage 的 OK 输出）。
_STAGE_START = 0


def fail(stage: str, msg: str) -> None:
    """记录一条失败并立即打印，不抛异常（避免只看得到第一个错误）。"""
    PROBLEMS.append(f"[{stage}] {msg}")
    print(f"  [-] {msg}")


def stage_ok() -> bool:
    """本段没有任何新问题。"""
    return len(PROBLEMS) == _STAGE_START


def warn(msg: str) -> None:
    """打印一条警告（不计入失败）。"""
    print(f"  [WARN] {msg}")


def info(msg: str) -> None:
    """打印一条提示信息（不计入失败）。"""
    print(f"  [i] {msg}")


def log_stage(num: int, title: str) -> None:
    """打印 Stage 标题块。"""
    print(f"\n{_SEP}")
    print(f"  Stage {num}: {title}")
    print(_SEP)


# ---------------------------------------------------------------------------
# 通用小工具：JSON 读取 / 列表摘要 / 子进程
# ---------------------------------------------------------------------------
def read_json(path: Path) -> Any:
    """以 UTF-8 读取 JSON 文件并返回解析结果（异常由调用方处理）。"""
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _preview(items: Sequence[Any], limit: int, sep: str = ", ") -> str:
    """把问题列表压成一行摘要：前 limit 条用 sep 连接，超出部分追加 " ..."。

    所有 fail() 里的明细列表统一走这里，避免四处手写 `join(x[:N]) + (" ..." ...)`。
    """
    return sep.join(map(str, items[:limit])) + (" ..." if len(items) > limit else "")


def _run_subprocess(cmd: List[str], timeout: int) -> "subprocess.CompletedProcess[str]":
    """在工程根目录运行子进程并捕获 UTF-8 输出（退出码由调用方判读）。"""
    return subprocess.run(
        cmd, cwd=str(PROJECT_ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )


# ---------------------------------------------------------------------------
# 基线文件读写
# ---------------------------------------------------------------------------
def load_baseline() -> Optional[dict]:
    """读取 baseline.json；不存在或损坏时返回 None（由调用方降级为 WARN）。"""
    if not BASELINE_FILE.exists():
        return None
    try:
        data = read_json(BASELINE_FILE)
    except Exception as exc:
        warn(f"baseline.json 无法解析（{exc}），按无基线处理")
        return None
    if not isinstance(data, dict):
        warn("baseline.json 结构异常，按无基线处理")
        return None
    return data


# ---------------------------------------------------------------------------
# 源文件条目数：一律走 harvest 的解析器，绝不自己再写一套计数器
# ---------------------------------------------------------------------------
def _counts_via_import() -> Dict[str, int]:
    """优先 import harvest，用 parse_project_file 现算。"""
    import harvest  # 延迟导入：harvest 改动中时不影响其它 Stage 运行

    counts = {}
    for cfg in harvest.PROJECT_CONFIGS:
        counts[cfg["project"]] = len(harvest.parse_project_file(CONTAINER_ROOT, cfg))
    return counts


# 退路：harvest 在本进程 import 失败（例如正被别的进程写坏）时，用同版本的
# 解析器在子进程里跑一遍。仍是"同一个解析器"，不是第二套真相。
_FALLBACK_SNIPPET = r"""
import json, sys
from pathlib import Path
import harvest
container = Path(sys.argv[1])
counts = {}
for cfg in harvest.PROJECT_CONFIGS:
    counts[cfg["project"]] = len(harvest.parse_project_file(container, cfg))
print(json.dumps(counts, ensure_ascii=False))
"""


def _counts_via_subprocess() -> Dict[str, int]:
    """在子进程里跑同一个 harvest 解析器，取 stdout 最后一行 JSON 作为结果。"""
    proc = _run_subprocess(
        [sys.executable, "-c", _FALLBACK_SNIPPET, str(CONTAINER_ROOT)], timeout=300,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"harvest 子进程失败 (exit {proc.returncode}): {proc.stderr.strip()[:300]}")
    # 解析器自身可能往 stdout 打印警告，取最后一行 JSON
    line = [l for l in proc.stdout.strip().splitlines() if l.strip().startswith("{")][-1]
    return json.loads(line)


def collect_source_counts() -> Tuple[Dict[str, int], str]:
    """返回 ({项目名: 源条目数}, 解析口径说明)。失败时抛异常（调用方负责转为 FAIL）。"""
    try:
        return _counts_via_import(), "import harvest.parse_project_file"
    except Exception as exc:  # 语法错误 / 依赖问题 / 解析异常
        info(f"import harvest 不可用（{type(exc).__name__}: {exc}），改用子进程调用同一解析器")
    return _counts_via_subprocess(), "subprocess: harvest.parse_project_file"


# ---------------------------------------------------------------------------
# taxonomy 遍历：骨架尺寸与挂载点共用同一套 domains->tech_stacks->categories 走路逻辑
# ---------------------------------------------------------------------------
def _shape_of(tax: dict) -> Dict[str, int]:
    """统计 taxonomy 骨架尺寸（domains / tech_stacks / categories）。"""
    domains = tax.get("domains", {})
    tech = sum(len(d.get("tech_stacks", {})) for d in domains.values())
    cats = sum(len(t.get("categories", {}))
               for d in domains.values() for t in d.get("tech_stacks", {}).values())
    return {"domains": len(domains), "tech_stacks": tech, "categories": cats}


def taxonomy_shape() -> Tuple[Dict[str, int], dict]:
    """读取 taxonomy.json，返回 (骨架尺寸, 完整 taxonomy 数据)。"""
    tax = read_json(TAXONOMY_JSON)
    return _shape_of(tax), tax


def _iter_mounts(tax: dict) -> Iterator[Tuple[str, str, str, str]]:
    """遍历 domains->tech_stacks->categories->entries，产出 (entry_id, did, tid, catid)。

    挂载计数（_mount_index）与挂载路径（check_metadata_refs）共用这一个遍历器，
    保证两处对"什么算一次挂载"的理解永远一致；空 id 的 entry 统一跳过。
    """
    for did, dom in tax.get("domains", {}).items():
        for tid, tech in dom.get("tech_stacks", {}).items():
            for catid, cat in tech.get("categories", {}).items():
                for entry in cat.get("entries", []):
                    eid = entry.get("id") if isinstance(entry, dict) else entry
                    if eid:
                        yield eid, did, tid, catid


def _mount_index(tax: dict) -> Dict[str, int]:
    """返回 {entry_id: 挂载次数}。"""
    mounts: Dict[str, int] = {}
    for eid, _did, _tid, _catid in _iter_mounts(tax):
        mounts[eid] = mounts.get(eid, 0) + 1
    return mounts


def container_files() -> List[str]:
    """容器根目录 D:\\program 下**直接**存在的文件名集合（只查文件，不查目录）。"""
    return sorted(p.name for p in CONTAINER_ROOT.iterdir() if p.is_file())


def write_baseline() -> int:
    """重建 baseline.json：源条目数 + taxonomy 形状 + 容器白名单，然后退出。"""
    print(_SEP)
    print("  重建基线 baseline.json（--update-baseline）")
    print(_SEP)
    counts, how = collect_source_counts()
    shape, _ = taxonomy_shape()
    payload = {
        "version": BASELINE_VERSION,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "generator": "python verify.py --update-baseline",
        "parser": how,
        "source_entries": counts,
        "source_total": sum(counts.values()),
        "taxonomy_shape": shape,
        # 白名单 = 生成基线那一刻容器根目录里已有的文件。此后新出现的文件视为污染。
        "container_files": container_files(),
    }
    with open(BASELINE_FILE, "w", encoding="utf-8", newline="\n") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")

    print(f"  [+] 已写入 {BASELINE_FILE.name}: {len(counts)} 个项目, 源条目合计 {payload['source_total']}")
    print(f"  [+] taxonomy 形状: {shape['domains']} domains / {shape['tech_stacks']} tech stacks / {shape['categories']} categories")
    print(f"  [+] 容器白名单: {len(payload['container_files'])} 个既有文件")
    print(f"  [i] 解析口径: {how}")
    return 0


# ---------------------------------------------------------------------------
# Stage 1: 源文件解析器回归 + 显式基线
# ---------------------------------------------------------------------------
def stage1_source_regression() -> None:
    """Stage 1：用 harvest 同一解析器现算源条目数，与 baseline.json 逐项目对账。"""
    log_stage(1, "Source Parser Regression vs baseline.json")

    try:
        actual, how = collect_source_counts()
    except Exception as exc:
        fail("Stage1", f"无法用 harvest 解析器统计源条目（{exc}）；解析器不可用时不做回归比对，直接判红")
        return
    info(f"解析口径: {how}")

    baseline = load_baseline()
    if baseline is None:
        warn("未建立基线，跳过回归比对（不判失败）")
        info("建立基线: python verify.py --update-baseline")
        print(f"  [i] 当前实测源条目合计: {sum(actual.values())}（{len(actual)} 个项目）")
        return

    expected = baseline.get("source_entries") or {}
    if not isinstance(expected, dict) or not expected:
        warn("baseline.json 里没有 source_entries，跳过回归比对（不判失败）")
        info("重建基线: python verify.py --update-baseline")
        return

    # 逐项目打印 实测/基线，delta 非零才算回归
    drifted = []
    for proj in sorted(set(actual) | set(expected)):
        got = actual.get(proj)
        exp = expected.get(proj)
        if got is None:
            fail("Stage1", f"{proj}: 基线有记录但本项目已不在 harvest 配置中（配置被删？）")
            continue
        if exp is None:
            drifted.append((proj, got, None, got))
            print(f"  [-] {proj:<28}: {got:>3} / (无基线)  <-- 新增项目，基线里没有")
            continue
        delta = got - exp
        if delta == 0:
            print(f"  [+] {proj:<28}: {got:>3} / {exp:>3}  (PASS)")
        else:
            drifted.append((proj, got, exp, delta))
            print(f"  [-] {proj:<28}: {got:>3} / {exp:>3}  (delta {delta:+d})")

    total_now = sum(actual.values())
    total_exp = baseline.get("source_total")
    if total_exp is not None and total_now != total_exp and not drifted:
        fail("Stage1", f"源条目合计 {total_now} != 基线 source_total {total_exp}（单项都没变却总数不符，基线自身被改过？）")

    if drifted:
        detail = ", ".join(
            f"{p} {g}->基线{e if e is not None else 'N/A'}" for p, g, e, _ in drifted
        )
        fail("Stage1", f"{len(drifted)} 个项目的源条目数与基线不一致: {detail}")
        info("判断指引: 源文件真的变了 -> python verify.py --update-baseline")
        info("          解析器退化了（日志/表格行不再被识别）-> 修 harvest.py 的解析器")
        return

    print(f"\n  [OK] 解析器回归通过: {len(actual)} 个项目源条目与基线完全一致，合计 {total_now} 条。")
    info(f"基线生成于 {baseline.get('generated_at', '?')}（{BASELINE_FILE.name}）")


# ---------------------------------------------------------------------------
# Stage 2: 纯自洽校验（这才是真正该守的不变量）
# ---------------------------------------------------------------------------
def check_metadata_refs(tax: dict, cards: Dict[Any, dict], index_data: Dict[str, Any]) -> None:
    """校验元数据引用、名称，以及声明路径与实际唯一挂载路径一致。

    引用存在不等于挂载正确：声明的分类可以合法，但卡片实际挂在别处。
    因此以 taxonomy 的真实挂载点为 actual，要求 declared 三元组完全相等且仅有一处；
    未挂载或多处挂载同样判红。挂载路径已错的记录不再重复报名称差异，避免同一根因刷屏。
    """
    domains = tax.get("domains", {})
    mount_paths: Dict[str, List[Tuple[str, str, str]]] = {}
    for eid, did, tid, catid in _iter_mounts(tax):
        mount_paths.setdefault(eid, []).append((did, tid, catid))

    bad_ref, bad_mount, bad_name = [], [], []

    for cid, card in cards.items():
        if not isinstance(card, dict):
            continue
        did = card.get("domain_id")
        tid = card.get("tech_id")
        catid = card.get("category_id")
        if not (did and tid and catid):
            continue  # 字段本身缺失由必填字段检查负责，不在此重复报

        dom = domains.get(did)
        if not dom:
            bad_ref.append(f"{cid}: domain_id={did} 不存在")
            continue
        tech = dom.get("tech_stacks", {}).get(tid)
        if not tech:
            bad_ref.append(f"{cid}: tech_id={tid} 不在 domain {did} 下")
            continue
        cat = tech.get("categories", {}).get(catid)
        if not cat:
            bad_ref.append(f"{cid}: category_id={catid} 不在 {did}/{tid} 下")
            continue

        actual = mount_paths.get(cid, [])
        if len(actual) != 1 or actual[0] != (did, tid, catid):
            actual_text = "[" + ", ".join("/".join(path) for path in actual) + "]"
            bad_mount.append(
                f"{cid}: declared={did}/{tid}/{catid} actual={actual_text} (挂载 {len(actual)} 次)")
            continue  # 名称差异由挂载根因触发，修复挂载后再校验，避免重复噪声

        for field, expected in (("domain", dom.get("name")),
                                ("tech", tech.get("name")),
                                ("category", cat.get("name"))):
            got = card.get(field)
            if got and expected and got != expected:
                bad_name.append(f"{cid}.{field}={got!r} != taxonomy {expected!r}")

        entry = index_data.get(cid)
        if isinstance(entry, dict):
            for field, expected in (("domain", dom.get("name")),
                                    ("category", cat.get("name"))):
                got = entry.get(field)
                if got and expected and got != expected:
                    bad_name.append(f"{cid}.index.{field}={got!r} != taxonomy {expected!r}")

    if bad_ref:
        fail("Stage2", f"{len(bad_ref)} 条记录的 domain/tech/category 引用在 taxonomy 中不存在"
                       f"（元数据引用完整性）: {_preview(bad_ref, 8, '; ')}")
    if bad_mount:
        fail("Stage2", f"{len(bad_mount)} 条记录的声明路径与实际唯一挂载路径不一致"
                       f"（元数据挂载契约）: {_preview(bad_mount, 8, '; ')}")
    if bad_name:
        fail("Stage2", f"{len(bad_name)} 处名称与 taxonomy 不一致（元数据引用完整性）: "
                       f"{_preview(bad_name, 8, '; ')}")
    if not bad_ref and not bad_mount and not bad_name:
        print(f"  [+] 元数据引用完整性: {len(cards)} 条记录的 domain/tech/category 均与唯一实际挂载路径一致，"
              f"record 与 index 的名称与 taxonomy 同名")


def check_index_record_mirror(cards: Dict[Any, dict], index_data: Dict[str, Any]) -> None:
    """index.json 必须是 record 的纯派生视图，不允许任何字段漂移。

    `repair.py --apply` 会从 record 重建每个 index 条目；这里用同一口径反向验收。
    只查字段值，不查 token 预算（那是 Stage 3 的职责）。
    """
    bad = []
    for cid, card in cards.items():
        entry = index_data.get(cid)
        if not isinstance(entry, dict):  # ID 集合差集由 Stage2 ③ 负责
            continue
        expected = {
            "title": card.get("title"),
            "project": card.get("project"),
            "domain": card.get("domain"),
            "category": card.get("category"),
            "trigger_summary": str(card.get("trigger_conditions") or "")[:50],
            "action_summary": str(card.get("solutions") or "")[:60],
            "verification": str(card.get("verification_commands") or "")[:40],
            "tags": card.get("tags"),
            "aliases": card.get("aliases"),
            "compact_single": card.get("compact_single"),
            "compact_multi": card.get("compact_multi"),
            "record_file": f"database/records/{cid}.json",
        }
        for field, want in expected.items():
            if entry.get(field) != want:
                bad.append(f"{cid}.{field}={entry.get(field)!r} != record {want!r}")
    if bad:
        fail("Stage2", f"{len(bad)} 处 index 字段与 record 派生值不一致（INDEX-MIRROR）: "
                       f"{_preview(bad, 8, '; ')}")
    else:
        print(f"  [+] index 镜像: {len(cards)} 条记录的 12 个字段均与 record 派生值一致")


def _load_records() -> Tuple[int, List[Any], Dict[Any, dict]]:
    """加载 database/records/*.json 并做逐文件校验。

    返回 (record 文件总数, id 列表, {id: card})。
    解析失败、必填字段缺失/为空、文件名与 canonical ID 不符都会记为 Stage2 失败，
    但不中断后续文件的处理（一次看全所有问题）。
    """
    ids: List[Any] = []
    cards: Dict[Any, dict] = {}
    bad_fields: List[str] = []
    bad_filename_ids: List[str] = []
    record_files = sorted(RECORDS_DIR.glob("*.json"))
    for rf in record_files:
        try:
            card = read_json(rf)
        except Exception as exc:
            fail("Stage2", f"record 无法解析: {rf.name} ({exc})")
            continue
        for field in REQUIRED_RECORD_FIELDS:
            if field not in card or not str(card[field]).strip():
                bad_fields.append(f"{rf.name}:{field}")
        cid = card.get("id")
        if cid is not None and str(cid) != rf.stem:
            bad_filename_ids.append(f"{rf.name}:id={cid}")
        ids.append(cid)
        cards[cid] = card
    if bad_fields:
        fail("Stage2", f"{len(bad_fields)} 个必填字段缺失/为空: {_preview(bad_fields, 10)}")
    if bad_filename_ids:
        fail("Stage2", f"{len(bad_filename_ids)} 个 record 文件名与 canonical ID 不一致: "
                       f"{_preview(bad_filename_ids, 10)}")
    return len(record_files), ids, cards


def stage2_self_consistency() -> None:
    """Stage 2：records / index / taxonomy 四向严格相等 + 唯一挂载 + 派生视图镜像。"""
    log_stage(2, "Data Self-Consistency (records / index / taxonomy 四向严格相等)")

    for path in (RECORDS_DIR, INDEX_FILE, TAXONOMY_JSON, TAXONOMY_YAML):
        if not path.exists():
            fail("Stage2", f"缺少必需路径: {path}")
    if not stage_ok():  # 关键路径缺失时后续统计没有意义
        return

    # --- records/ ---
    n_records, ids, cards = _load_records()

    dup_ids = sorted(cid for cid, n in Counter(ids).items() if n > 1)
    if dup_ids:
        fail("Stage2", f"重复 canonical ID: {', '.join(map(str, dup_ids[:10]))}")
    record_ids = set(ids)

    # --- index.json / taxonomy.json（各只读一次，后续检查共用） ---
    index_data = read_json(INDEX_FILE)
    tax = read_json(TAXONOMY_JSON)
    n_index = len(index_data)
    index_ids = set(index_data.keys())
    mounts = _mount_index(tax)
    tax_mounted = sum(mounts.values())
    tax_total = tax.get("total_entries")

    # ① 四向严格相等：立刻定位"半途写坏"（例如 records 写了 index 没写）
    print(f"  [i] 四向计数: records={n_records}  index={n_index}  "
          f"taxonomy mounted={tax_mounted}  taxonomy.total_entries={tax_total}")
    if not (n_records == n_index == tax_mounted == tax_total):
        fail("Stage2",
             f"四向不相等: records={n_records}, index={n_index}, "
             f"mounted={tax_mounted}, total_entries={tax_total} "
             f"（写库中断或只更新了其中一处）")

    # ② 每条 record 在 taxonomy 中恰好挂载一次
    orphans = sorted(i for i in record_ids if mounts.get(i, 0) == 0)
    multi = sorted(i for i in record_ids if mounts.get(i, 0) >= 2)
    ghost = sorted(i for i in mounts if i not in record_ids)
    if orphans:
        fail("Stage2", f"{len(orphans)} 条记录在 taxonomy 中未挂载（孤儿）: {_preview(orphans, 10)}")
    if multi:
        fail("Stage2", f"{len(multi)} 条记录在 taxonomy 中被重复挂载（>=2 次）: {_preview(multi, 10)}")
    if ghost:
        fail("Stage2", f"{len(ghost)} 个 taxonomy 挂载点在 records/ 中无对应文件（幽灵挂载）: "
                       f"{_preview(ghost, 10)}")

    # ③ index 与 records 的 ID 集合双向差集都必须为空
    only_rec = sorted(record_ids - index_ids)
    only_idx = sorted(index_ids - record_ids)
    if only_rec:
        fail("Stage2", f"{len(only_rec)} 条记录只在 records/ 里、不在 index.json: {_preview(only_rec, 10)}")
    if only_idx:
        fail("Stage2", f"{len(only_idx)} 个 index 条目在 records/ 里找不到文件: {_preview(only_idx, 10)}")

    # ④ index 必须是 record 的纯派生视图
    check_index_record_mirror(cards, index_data)

    # ⑤ 元数据引用完整性（记录里声明的 domain/tech/category 必须真实存在）
    check_metadata_refs(tax, cards, index_data)

    # ⑥ taxonomy 形状契约（结构，不是数据量）
    # 契约只由本文件的常量定义；baseline.json 里的形状只作记录，用来提示"结构变了要重新登记"，
    # 不能用它覆盖契约——否则改 baseline 就等于偷偷改断言。
    # 形状直接从上面已加载的 tax 现算，不再重复读盘。
    shape = _shape_of(tax)
    contract = DEFAULT_TAXONOMY_SHAPE
    print(f"  [i] taxonomy 形状: {shape['domains']} domains / {shape['tech_stacks']} tech stacks / "
          f"{shape['categories']} categories（契约 {contract['domains']}/{contract['tech_stacks']}/{contract['categories']}）")
    for key in ("domains", "tech_stacks", "categories"):
        if shape[key] != contract[key]:
            fail("Stage2",
                 f"taxonomy 的 {key} 数量为 {shape[key]}，结构契约要求 {contract[key]}。"
                 f"这是 taxonomy 结构契约（分区骨架），不是数据漂移，也不是数据量上限——"
                 f"条数多少由数据决定，但分区骨架只能显式变更：确认要改结构就更新本文件常量 "
                 f"DEFAULT_TAXONOMY_SHAPE 并跑 --update-baseline 记录新形状；"
                 f"否则把条目挂回原有分区。")
    recorded_shape = (load_baseline() or {}).get("taxonomy_shape")
    if isinstance(recorded_shape, dict) and recorded_shape != shape:
        info(f"baseline.json 记录的形状 {recorded_shape} 与当前 {shape} 不一致，"
             f"确认结构演进后用 --update-baseline 重新登记")

    if stage_ok():
        print(f"\n  [OK] 自洽性通过: {n_records} 条记录在 records / index / taxonomy 中一一对应，"
              f"每条恰好挂载一次，ID 无重复、必填字段无空值。")
        print(f"  [i] 库大小由数据决定: 本次 {n_records} 条，不设上下限。")


# ---------------------------------------------------------------------------
# Stage 3: compact 字段预算（保守口径 = max(tiktoken, 估算)）
# ---------------------------------------------------------------------------
def stage3_compact_budget() -> None:
    """Stage 3：index 中 compact_single/compact_multi 必须分别在 85/32 tokens 以内。"""
    log_stage(3, f"Compact Field Budget (single<={COMPACT_SINGLE_BUDGET} / multi<={COMPACT_MULTI_BUDGET} tokens)")
    if not INDEX_FILE.exists():
        fail("Stage3", f"缺少 {INDEX_FILE}")
        return
    index_data = read_json(INDEX_FILE)

    viol_single, viol_multi = [], []
    max_single, max_multi = 0, 0
    for cid, data in index_data.items():
        cs = count_tokens_conservative(str(data.get("compact_single", "")))
        cm = count_tokens_conservative(str(data.get("compact_multi", "")))
        max_single = max(max_single, cs)
        max_multi = max(max_multi, cm)
        if cs > COMPACT_SINGLE_BUDGET:
            viol_single.append((cid, cs))
        if cm > COMPACT_MULTI_BUDGET:
            viol_multi.append((cid, cm))

    total = len(index_data)

    for label, viol, budget in (
        ("compact_single", viol_single, COMPACT_SINGLE_BUDGET),
        ("compact_multi", viol_multi, COMPACT_MULTI_BUDGET),
    ):
        if not viol:
            print(f"  [+] {label}: 全部 {total} 条 <= {budget} tokens (PASS)")
            continue
        worst = sorted(viol, key=lambda x: -x[1])[:5]
        fail("Stage3", f"{label} 超预算 {len(viol)}/{total} 条（上限 {budget}），最差: "
                       + ", ".join(f"{cid}={tok}" for cid, tok in worst))

    print(f"  [i] 口径: count_tokens_conservative（max(tiktoken, 估算)），"
          f"最大实测 single={max_single}/{COMPACT_SINGLE_BUDGET}, "
          f"multi={max_multi}/{COMPACT_MULTI_BUDGET}")
    print(f"  [i] 阈值来自 tests/test_token_budget.py（对外承诺的产物契约），不随数据量放宽。")

    # 整改清单：按 ID 排序的 TSV，方便整段复制给下一个人/代理去重算。
    # 之所以单独成块而不是塞进 fail() 的散文里——89+72 条混在句子里根本没法用。
    if viol_single or viol_multi:
        rows = sorted([(cid, "compact_single", tok, COMPACT_SINGLE_BUDGET) for cid, tok in viol_single]
                      + [(cid, "compact_multi", tok, COMPACT_MULTI_BUDGET) for cid, tok in viol_multi],
                      key=lambda r: (r[0], r[1]))
        print(f"\n  [#] 整改清单（TSV: ID <TAB> field <TAB> measured <TAB> limit，共 {len(rows)} 行，按 ID 排序）")
        print("  # ID\tfield\tmeasured\tlimit")  # 以 # 开头，便于 grep -v 过滤表头
        for cid, field, tok, limit in rows:
            print(f"  {cid}\t{field}\t{tok}\t{limit}")
    if stage_ok():
        print(f"\n  [OK] compact 字段预算全部达标。")


# ---------------------------------------------------------------------------
# 子进程调用 kb.py
# ---------------------------------------------------------------------------
def run_kb_subprocess(*args: str) -> str:
    """运行 `python kb.py <args...>` 并返回 stdout；非零退出码抛 RuntimeError。"""
    proc = _run_subprocess([sys.executable, str(KB_SCRIPT)] + list(args), timeout=120)
    if proc.returncode != 0:
        raise RuntimeError(f"kb.py 退出码 {proc.returncode}: {proc.stderr.strip()[:300]}")
    return proc.stdout


# ---------------------------------------------------------------------------
# Stage 4: CLI 查询准确性与地标解析
# ---------------------------------------------------------------------------
def stage4_cli_query_accuracy() -> None:
    """Stage 4：地标查询必须命中预期 ID/关键字，且输出严格 < 100 tokens。"""
    log_stage(4, "CLI Query Accuracy & Landmark Resolution")
    benchmark_queries = [
        ("C100 unprintable", "KEIL-5", "BOM"),
        ("KEIL-5", "KEIL-5", "BOM"),
        ("OCR", "BROWSER-16", "OCR"),
        ("Keil", "KEIL-", "Keil"),
        ("canvas", "SCREEN-", "canvas"),
        ("torch", "OPT-", "torch"),
        ("KiCad", "KICAD-1", "KiCad"),
        ("666660", "KICAD-1", "allusers"),
        ("CRLF", "KEIL-74", "CRLF"),
        ("jadx", "APK-", "jadx"),
    ]

    for q, expected_id_prefix, expected_keyword in benchmark_queries:
        try:
            out = run_kb_subprocess("query", q)
        except Exception as exc:
            fail("Stage4", f"查询 '{q}' 执行失败: {exc}")
            continue
        if expected_id_prefix not in out and expected_keyword.lower() not in out.lower():
            fail("Stage4", f"查询 '{q}' 未命中预期 '{expected_id_prefix}' / '{expected_keyword}'，输出: {out.strip()[:120]!r}")
            continue
        tokens = count_tokens(out)  # 严格口径（对外承诺）
        if tokens >= QUERY_TOKEN_CEILING:
            fail("Stage4", f"查询 '{q}' 输出 {tokens} tokens，超过 {QUERY_TOKEN_CEILING}")
            continue
        first_line = out.strip().split("\n")[0]
        print(f"  [+] 查询 '{q:<20}' -> {first_line[:38]:<38} ({tokens:>2} tokens)")

    if stage_ok():
        print(f"\n  [OK] {len(benchmark_queries)} 个地标查询全部正确解析且未超出 token 上限。")


# ---------------------------------------------------------------------------
# Stage 5: token 上限基准（50+ 多样查询，严格口径 < 100）
# ---------------------------------------------------------------------------
def stage5_token_ceiling_benchmark() -> None:
    """Stage 5：50+ 条多样查询的输出必须全部满足 0 < tokens < 100。"""
    log_stage(5, f"Token Ceiling Benchmark (strict count_tokens < {QUERY_TOKEN_CEILING})")
    diverse_queries = [
        "C100", "C141", "C129", "666660", "10054", "exit 1", "0xEF", "0xBB", "0xBF",
        "KEIL-1", "KEIL-5", "OPT-1", "OPT-168", "SCREEN-73", "DESKTOP-1", "TIKU-35",
        "KICAD-1", "APK-1", "PPT-1",
        "OCR", "Keil", "torch", "KiCad", "Monaco", "jadx", "canvas", "CDP",
        "wrangler", "Cloudflare", "tesseract", "proteus",
        "unprintable", "BOM", "CRLF", "内存泄露", "死循环", "无障碍", "CPU版", "权限",
        "乱码", "路径含空格", "显存暴涨",
        "C100 unprintable", "torch cpu cuda", "monaco line insert delete",
        "kicad silent install", "userscript 正则 exec", "screen ocr 选项 字母",
        "mumu display remote", "cloudflare turnstile hostname",
        "不可打印字符", "跌倒数据集", "图标方块", "倍速播放", "真机调试",
        "C", "A", "nonexistent_query_xyz_999", "**C100** -> 怎么做",
        "UV4.exe 空格", "Qwen2.5 logits 贴顶",
    ]

    violations = []
    max_seen = 0
    for idx, query in enumerate(diverse_queries, 1):
        try:
            out = run_kb_subprocess("query", query)
        except Exception as exc:
            fail("Stage5", f"查询 '{query}' 执行失败: {exc}")
            continue
        tokens = count_tokens(out)
        max_seen = max(max_seen, tokens)
        if tokens >= QUERY_TOKEN_CEILING or tokens <= 0:
            violations.append((query, tokens))
        if idx % 20 == 0 or idx == len(diverse_queries):
            print(f"  [i] 已测 {idx:>2}/{len(diverse_queries)} 条（当前最大 {max_seen} tokens）")

    for q, tok in violations:
        fail("Stage5", f"查询 '{q}' 输出 {tok} tokens（要求 0 < tokens < {QUERY_TOKEN_CEILING}）")
    if not violations:
        print(f"\n  [OK] {len(diverse_queries)} 条查询全部在 {QUERY_TOKEN_CEILING} tokens 以内，最大 {max_seen}。")


# ---------------------------------------------------------------------------
# Stage 6: 工作区整洁 & 容器隔离
# ---------------------------------------------------------------------------
def stage6_workspace_cleanliness() -> None:
    """Stage 6：基线报告/变更记录存在，容器根目录无白名单外的新文件。"""
    log_stage(6, "Workspace Cleanliness & Container Isolation")
    if not BASELINE_REPORT.exists():
        fail("Stage6", f"缺少基线报告: {BASELINE_REPORT.name}")
    changelogs = sorted(PROJECT_ROOT.glob("执行报告-变更记录-*.md"))
    if not changelogs:
        fail("Stage6", "ai-knowledge-tree 根目录缺少 执行报告-变更记录-*.md")
    else:
        print(f"  [+] 变更记录: {changelogs[-1].name}")

    baseline = load_baseline() or {}
    whitelist = baseline.get("container_files")
    current = container_files()
    if not isinstance(whitelist, list):
        warn("baseline.json 里没有 container_files 白名单，只做提示不判失败")
        info("登记白名单: python verify.py --update-baseline")
        print(f"  [i] 容器根目录当前有 {len(current)} 个文件（未比对）")
    else:
        unknown = sorted(set(current) - set(whitelist))
        if unknown:
            fail("Stage6", f"容器根目录 {CONTAINER_ROOT} 出现白名单外的新文件（污染）: {', '.join(unknown)}")
            info("确认这些文件是本工程产物 -> --update-baseline 登记；否则请移到项目目录内")
        else:
            print(f"  [+] 容器根目录无新增文件: {len(current)} 个文件全部在白名单内")
            removed = sorted(set(whitelist) - set(current))
            if removed:
                info(f"白名单里有 {len(removed)} 个文件已不在容器根目录（不判失败）: {', '.join(removed[:5])}")

    if stage_ok():
        print("\n  [OK] 工作区整洁与容器隔离检查通过。")


STAGES = [
    (1, "Source Parser Regression", stage1_source_regression),
    (2, "Data Self-Consistency", stage2_self_consistency),
    (3, "Compact Field Budget", stage3_compact_budget),
    (4, "CLI Query Accuracy", stage4_cli_query_accuracy),
    (5, "Token Ceiling Benchmark", stage5_token_ceiling_benchmark),
    (6, "Workspace Cleanliness", stage6_workspace_cleanliness),
]


def main(argv: Optional[Sequence[str]] = None) -> int:
    """入口：解析参数，按需跑 --update-baseline 或 6 个 Stage，返回退出码。"""
    global _STAGE_START
    parser = argparse.ArgumentParser(
        description="AI Knowledge Tree 自检套件（0 = 全过, 1 = 有失败）")
    parser.add_argument("--stage", type=int, choices=[n for n, _, _ in STAGES],
                        help="只跑指定 Stage（1-6），便于定位问题")
    parser.add_argument("--update-baseline", action="store_true",
                        help="重建 baseline.json（源条目数 / taxonomy 形状 / 容器白名单）后退出")
    args = parser.parse_args(argv)

    if args.update_baseline:
        try:
            return write_baseline()
        except Exception as exc:
            print(f"\n[!] 基线生成失败: {exc}", file=sys.stderr)
            return 1

    print(_SEP)
    print("   AI Knowledge Tree Verification Suite (baseline-driven, 6 stages) ")
    print(_SEP)

    for num, title, fn in STAGES:
        if args.stage is not None and num != args.stage:
            continue
        _STAGE_START = len(PROBLEMS)  # 本段起点，用于 stage_ok()
        try:
            fn()
        except Exception as exc:  # 单段崩溃不影响其它段，记录后继续
            fail(f"Stage{num}", f"{title} 运行异常: {type(exc).__name__}: {exc}")

    print(f"\n{_SEP}")
    if PROBLEMS:
        print(f"   FAILED: {len(PROBLEMS)} 个问题")
        for p in PROBLEMS:
            print(f"   - {p}")
        print(_SEP)
        return 1
    print("   ALL VERIFICATION STAGES PASSED (EXIT CODE 0)")
    print(_SEP)
    return 0


if __name__ == "__main__":
    sys.exit(main())
