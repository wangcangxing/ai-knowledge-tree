#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kbtokens.py - 全工程唯一的 token 计量与裁剪实现（single source of truth）。

背景
----
本工程此前在 harvest.py / kb.py / verify.py 三处各抄了一份 token 估算与截断代码，
且三份口径并不一致：

  * harvest.py : max(tiktoken, 估算值)  <- 保守，永远不小于真实值
  * kb.py      : tiktoken 优先，否则估算
  * verify.py  : 完全另一套估算公式（CJK*1.5 + 词数）

结果是同一张卡片在不同文件里量出不同 token 数：按 harvest 的保守口径生成的
compact 字段，用 kb 的严格口径量就"超预算"；反之亦然。OPT-170 / OPT-171 这类
"测试永远修不好"的条目就是这一口径分裂的直接后果。

统一契约（改代码前先读这一段）
------------------------------
1. ``estimate_tokens``  : 纯公式估算，不依赖任何第三方包，任何机器结果一致。
2. ``count_tokens``     : **严格口径**。有 tiktoken 就用真实 BPE 计数，否则用估算。
                          用于「对外承诺」的场景（如 verify.py 断言 < 100 tokens）。
3. ``count_tokens_conservative`` : **保守口径** = max(严格, 估算)。
                          用于「内部预算约束」（生成 compact 字段、写库前自检），
                          保证在装了 tiktoken 和没装 tiktoken 的机器上都不越界。
4. 所有裁剪函数（``trim_to_tokens`` / ``enforce_token_ceiling``）内部一律用
   **保守口径**度量。这样「用保守口径生成的产物」一定通过「严格口径的验收」，
   方向是单向安全的。

零第三方依赖：tiktoken 只是可选加速器，缺失时自动降级为估算。
"""

import os
import re
import sys
from typing import List, Optional

__all__ = [
    "TIKTOKEN_AVAILABLE",
    "estimate_tokens",
    "count_tokens",
    "count_tokens_conservative",
    "trim_to_tokens",
    "enforce_token_ceiling",
]

# ---------------------------------------------------------------------------
# tiktoken：可选加速器。不安装也能跑，只是数量退化为估算值。
# ---------------------------------------------------------------------------
TIKTOKEN_AVAILABLE = False
enc = None  # tiktoken.Encoding 实例；未安装时为 None


def _init_tiktoken() -> None:
    """尝试加载 tiktoken 并初始化全局 ``enc`` / ``TIKTOKEN_AVAILABLE``。

    先按正常方式 import；失败则把常见 Windows 安装目录补进 sys.path 再试一次。
    全部失败时保持估算降级，绝不抛异常。
    """
    global TIKTOKEN_AVAILABLE, enc
    try:  # pragma: no cover - 环境相关
        import tiktoken

        enc = tiktoken.get_encoding("cl100k_base")
        TIKTOKEN_AVAILABLE = True
        return
    except Exception:  # pragma: no cover - 环境相关
        pass

    for extra_path in (r"D:\Python312\Lib\site-packages", r"C:\Python312\Lib\site-packages"):
        if os.path.exists(extra_path) and extra_path not in sys.path:
            sys.path.append(extra_path)
    try:  # pragma: no cover - 环境相关
        import tiktoken

        enc = tiktoken.get_encoding("cl100k_base")
        TIKTOKEN_AVAILABLE = True
    except Exception:  # pragma: no cover - 环境相关
        TIKTOKEN_AVAILABLE = False
        enc = None


_init_tiktoken()

# ---------------------------------------------------------------------------
# 正则与估算系数（集中定义，避免各文件各写一份）
# ---------------------------------------------------------------------------

# CJK 字符 + CJK 标点 + 全角符号的字符类
_CJK_CLASS = r"\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff\u3000-\u303f\uff00-\uffef"
_CJK_RE = re.compile("[" + _CJK_CLASS + "]")
_NON_CJK_RE = re.compile("[^" + _CJK_CLASS + "a-zA-Z0-9\\s]")
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_ASCII_WORD_RE = re.compile(r"[a-zA-Z]+")
_DIGITS_RE = re.compile(r"\d+")
_SPACES_RE = re.compile(r"\s+")

# 估算系数：来自 cl100k_base 对中文技术文本的实测校准
_CJK_TOKENS_PER_CHAR = 1.85    # 每个 CJK 字符约 1.85 token
_ASCII_CHARS_PER_TOKEN = 3.5   # 英文单词约 len/3.5 token
_DIGIT_CHARS_PER_TOKEN = 2.0   # 连续数字约 len/2 token
_SPACE_TOKENS_PER_RUN = 0.3    # 每段连续空白按 0.3 token 折算

# 裁剪时允许削掉的尾部标点（中英文都覆盖）
_TRIM_CHARS = "，；。、,.; :："


# ---------------------------------------------------------------------------
# 估算：纯公式，不依赖第三方包，任何机器同输入同输出
# ---------------------------------------------------------------------------

def _ascii_word_tokens(clean: str) -> int:
    """英文单词的估算 token 数：每个单词 max(1, len/3.5 四舍五入)。"""
    return sum(
        max(1, int(len(w) / _ASCII_CHARS_PER_TOKEN + 0.5))
        for w in _ASCII_WORD_RE.findall(clean)
    )


def _digit_tokens(clean: str) -> int:
    """连续数字串的估算 token 数：每串 max(1, len/2 四舍五入)。"""
    return sum(
        max(1, int(len(n) / _DIGIT_CHARS_PER_TOKEN + 0.5))
        for n in _DIGITS_RE.findall(clean)
    )


def estimate_tokens(text: str) -> int:
    """纯公式估算 token 数（不依赖 tiktoken，任何机器同输入同输出）。

    系数来自 cl100k_base 对中文技术文本的实测校准：
      * 每个 CJK 字符约 1.85 token
      * 英文单词约 len/3.5 token
      * 连续数字约 len/2 token
      * 其余符号 1 个 1 token
      * 空白按 0.3 token 折算
    """
    if not text:
        return 0
    clean = _ANSI_RE.sub("", text)
    cjk = len(_CJK_RE.findall(clean))
    syms = len(_NON_CJK_RE.findall(clean))
    spaces = len(_SPACES_RE.findall(clean))
    return (
        int(cjk * _CJK_TOKENS_PER_CHAR)
        + _ascii_word_tokens(clean)
        + _digit_tokens(clean)
        + syms
        + int(spaces * _SPACE_TOKENS_PER_RUN)
    )


# ---------------------------------------------------------------------------
# 计数：严格口径与保守口径
# ---------------------------------------------------------------------------

def _bpe_count(text: str) -> Optional[int]:
    """用 tiktoken 做真实 BPE 计数；不可用或失败时返回 None。"""
    if TIKTOKEN_AVAILABLE and enc is not None:
        try:
            return len(enc.encode(text))
        except Exception:
            return None
    return None


def count_tokens(text: str) -> int:
    """严格口径：有 tiktoken 用真实 BPE 计数，否则退回估算值。"""
    counted = _bpe_count(text)
    if counted is not None:
        return counted
    return estimate_tokens(text)


def count_tokens_conservative(text: str) -> int:
    """保守口径：取 max(严格, 估算)，保证不低估。

    写库 / 生成 compact 字段 / 裁剪循环一律用它，这样产物在任何机器上都合规。
    """
    est = estimate_tokens(text)
    counted = _bpe_count(text)
    if counted is not None:
        return max(counted, est)
    return est


# ---------------------------------------------------------------------------
# 裁剪：一律按保守口径度量，保证单向安全
# ---------------------------------------------------------------------------

def trim_to_tokens(text: str, max_tokens: int) -> str:
    """把 text 截断到严格 <= max_tokens（保守口径）。

    用二分查找把 O(n^2) 的逐字截断降到 O(n log n)；
    截断点按字符边界，不会切坏 UTF-8 多字节序列。
    """
    if max_tokens <= 0:
        return ""
    if count_tokens_conservative(text) <= max_tokens:
        return text

    low, high = 0, len(text)
    best = ""
    while low <= high:
        mid = (low + high) // 2
        candidate = text[:mid].rstrip(_TRIM_CHARS)
        if count_tokens_conservative(candidate) <= max_tokens:
            best = candidate
            low = mid + 1
        else:
            high = mid - 1
    return best if best else text[:1]


def _shrink_longest_line(text: str, ceiling: int) -> Optional[str]:
    """削掉最长一行的一段并加省略号，保证各节都还在。

    单轮最多削该行 40%，避免"溢出很多 -> 一次砍掉几乎整行"的退化行为。
    返回 None 表示没有可削的行（全部由调用方兜底）。
    """
    lines = text.split("\n")
    eligible = [i for i in range(len(lines)) if len(lines[i]) >= 8]
    if not eligible:
        return None
    max_idx = max(eligible, key=lambda i: len(lines[i]))
    cur = lines[max_idx]
    overshoot = count_tokens_conservative(text) - ceiling
    step_cap = max(2, int(len(cur) * 0.4))
    cut = max(2, min(len(cur) - 6, step_cap, max(2, int(overshoot * 1.2))))
    if cur.endswith("…"):
        cur = cur[:-1]
    lines[max_idx] = cur[:-cut].rstrip(_TRIM_CHARS) + "…"
    return "\n".join(lines)


def _drop_numbered_tail(lines: List[str], ceiling: int) -> Optional[str]:
    """编号列表：从尾部整条丢弃，保留完整条目而不是把最后一条切成半句。

    丢到合规就返回结果；丢到只剩一条仍不合规则返回 None，交给后续策略。
    """
    while count_tokens_conservative("\n".join(lines)) > ceiling and len(lines) > 1:
        lines.pop()
    current = "\n".join(lines)
    if count_tokens_conservative(current) <= ceiling:
        return current
    return None


def enforce_token_ceiling(text: str, ceiling: int = 92) -> str:
    """把多行卡片/多行列表硬压到 <= ceiling tokens（保守口径）。

    策略分三层，尽量保住语义结构：
      1. 编号列表（"1. ...\\n2. ..."）：从尾部整条丢弃；
      2. 分节卡片（触发/解法/验证）：逐轮削最长的一行，每行都保留开头；
      3. 兜底：整体二分截断 + 省略号。
    """
    if count_tokens_conservative(text) <= ceiling:
        return text

    lines = text.split("\n")
    # 1) 编号列表
    if len(lines) > 1 and re.match(r"^\d+\.\s+", lines[0]):
        trimmed = _drop_numbered_tail(lines, ceiling)
        if trimmed is not None:
            return trimmed

    # 2) 单行长文本：没有"章节"可削，直接二分截断（否则按行削会把整行砍没）
    if len(lines) == 1:
        return trim_to_tokens(text, max(1, ceiling - 1)) + "…"

    # 2b) 分节卡片：每轮削掉最长一行的一段，保证四节都还在
    guard = 50
    while count_tokens_conservative(text) > ceiling and len(text) > 25 and guard > 0:
        guard -= 1
        shrunk = _shrink_longest_line(text, ceiling)
        if shrunk is None:
            break
        text = shrunk

    # 3) 兜底整体截断
    if count_tokens_conservative(text) > ceiling:
        return trim_to_tokens(text, ceiling - 1) + "…"
    return text
