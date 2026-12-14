#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Edge-case & boundary coverage for kb.py CLI and kbtokens.

Areas intentionally NOT duplicated from the existing suites (test_kb /
test_contracts / test_e2e / test_token_budget):

- Exit-code contract from AGENTS.md rule 8: ``get`` unknown id -> exit 1,
  unknown ``--tech`` / ``--domain`` -> exit 2, argparse rejection -> exit 2.
- Boundary inputs through the real CLI: empty / whitespace-only / pure
  punctuation / regex metacharacters / control characters / very long query.
- ``--json`` machine-readable mode: shape on hit, ``[]`` on miss, single line.
- Filter acceptance by tech display name / project name (case-insensitive)
  and tech+domain intersection semantics.
- Token budget boundary values (exact-budget trim, contract ceilings).
- Query determinism: same query twice -> identical stdout.

Every CLI invocation is read-only (query / get / list). No test touches
kb.py add/delete, harvest, repair --apply, database/, taxonomy or the
dashboard.
"""

import json
import os
import subprocess
import sys
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
KB_SCRIPT = os.path.join(PROJECT_ROOT, "kb.py")

sys.path.insert(0, PROJECT_ROOT)
import kb
import kbtokens


def run_cli(*args, timeout=15):
    """Read-only CLI invocation against the real project root."""
    return subprocess.run(
        [sys.executable, KB_SCRIPT, *args],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


# ==============================================================================
# 1. Exit-code contract (AGENTS.md rule 8)
# ==============================================================================
class TestCLIExitCodeContract(unittest.TestCase):
    def test_get_unknown_id_exits_1(self):
        proc = run_cli("get", "NOPE-999999")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("NOPE-999999", proc.stderr)
        self.assertEqual(proc.stdout.strip(), "")

    def test_get_case_insensitive_id_hits(self):
        proc = run_cli("get", "keil-5")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("KEIL-5", proc.stdout)

    def test_query_unknown_tech_exits_exactly_2_with_options(self):
        proc = run_cli("query", "C100", "--tech", "missing_tech_xyz")
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("missing_tech_xyz", proc.stderr)
        # 必须列出可选项而不是静默失败
        self.assertIn("可选项", proc.stderr)

    def test_query_unknown_domain_exits_2_and_lists_known_domain(self):
        proc = run_cli("query", "C100", "--domain", "missing_domain_xyz")
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("missing_domain_xyz", proc.stderr)
        # 只有 7 个 domain，全部在“前 8”窗口内，必出现已知项
        self.assertIn("ai_ml_optimization", proc.stderr)

    def test_top_out_of_choices_rejected_by_argparse(self):
        for bad in ("0", "4", "-1"):
            with self.subTest(top=bad):
                proc = run_cli("query", "C100", "--top", bad)
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertIn("invalid choice", proc.stderr)


# ==============================================================================
# 2. Boundary inputs through the real CLI
# ==============================================================================
class TestCLIBoundaryInputs(unittest.TestCase):
    def test_empty_query_exits_0_with_polite_notice(self):
        proc = run_cli("query", "")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("未找到", proc.stdout)
        self.assertLess(kbtokens.count_tokens_conservative(proc.stdout), 25)

    def test_whitespace_only_query(self):
        proc = run_cli("query", "   \t  ")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("未找到", proc.stdout)
        self.assertLess(kbtokens.count_tokens_conservative(proc.stdout), 25)

    def test_pure_punctuation_queries_do_not_crash(self):
        # 以 '-' 开头的串（如 '---'）会被 argparse 当作选项，裸传会 exit 2
        # （AGENTS.md 规则 8：argparse rejection -> exit 2），这是 CLI 契约而非崩溃。
        # 用 '--' 结束选项解析，才能真正把这类串作为位置参数交给检索层。
        for q in ("!!!???", "---", "***", "。。。，，", "::;;"):
            with self.subTest(query=q):
                proc = run_cli("query", "--", q)
                self.assertEqual(proc.returncode, 0, f"{q!r}: {proc.stderr}")
                self.assertNotIn("Traceback", proc.stderr)
                self.assertLess(kbtokens.count_tokens_conservative(proc.stdout), 100)

    def test_regex_metacharacters_treated_literally(self):
        q = ".*+?[](){}^$|\\"
        proc = run_cli("query", q)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)

    def test_control_characters_in_query(self):
        q = "C100\x07\x0c unprintable"
        proc = run_cli("query", q)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertLess(kbtokens.count_tokens_conservative(proc.stdout), 100)

    def test_very_long_query_stays_within_budget(self):
        q = "C100 unprintable BOM " + "填充噪声 " * 500  # ~4000 字符
        proc = run_cli("query", q, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertLess(kbtokens.count_tokens_conservative(proc.stdout), 100)

    def test_single_cjk_char_query(self):
        # 单字中文走单字匹配路径（bigram 切不出来），必须不崩且守预算
        proc = run_cli("query", "库")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertLess(kbtokens.count_tokens_conservative(proc.stdout), 100)

    def test_top2_multi_result_numbering(self):
        proc = run_cli("query", "OCR", "--top", "2")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = [l for l in proc.stdout.strip().splitlines() if l.strip()]
        self.assertEqual(len(lines), 2, proc.stdout)
        self.assertTrue(lines[0].startswith("1. ") and lines[1].startswith("2. "))
        self.assertLess(kbtokens.count_tokens_conservative(proc.stdout), 100)


# ==============================================================================
# 3. --json machine-readable mode
# ==============================================================================
class TestJSONMode(unittest.TestCase):
    def test_query_json_hit_shape(self):
        proc = run_cli("query", "C100 unprintable", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(proc.stdout.strip().splitlines()), 1, "JSON must be single-line")
        rows = json.loads(proc.stdout)
        self.assertIsInstance(rows, list)
        self.assertGreaterEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], "KEIL-5")
        for key in ("id", "title", "trigger", "solution", "verify", "compact", "score"):
            self.assertIn(key, rows[0])

    def test_query_json_miss_is_empty_array(self):
        proc = run_cli("query", "nonexistent_query_xyz_999", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), [])

    def test_get_json_shape(self):
        proc = run_cli("get", "KEIL-5", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        card = json.loads(proc.stdout)
        self.assertEqual(card["id"], "KEIL-5")
        for key in ("title", "trigger", "solution", "verify", "compact"):
            self.assertTrue(card[key], f"empty field: {key}")

    def test_get_full_is_valid_json_card(self):
        proc = run_cli("get", "KEIL-5", "--full")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        card = json.loads(proc.stdout)
        for field in ("id", "project", "title", "trigger_conditions", "solutions"):
            self.assertTrue(str(card.get(field, "")).strip(), f"empty field: {field}")

    def test_get_full_missing_id_still_exits_1(self):
        proc = run_cli("get", "NOPE-999999", "--full")
        self.assertEqual(proc.returncode, 1)


# ==============================================================================
# 4. Filter aliases & intersection semantics
# ==============================================================================
class TestFilterAliasesAndIntersection(unittest.TestCase):
    def test_tech_filter_accepts_project_name(self):
        proc = run_cli("query", "OCR", "--tech", "screen-ocr-assistant", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rows = json.loads(proc.stdout)
        self.assertTrue(rows)
        self.assertTrue(all(r["id"].startswith("SCREEN-") for r in rows), rows)

    def test_tech_filter_accepts_display_name_casefold(self):
        # tech 显示名 "Keil C51 & Automation Bridge"；过滤匹配是 casefold 的
        proc = run_cli("query", "C100", "--tech", "keil c51 & automation bridge", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rows = json.loads(proc.stdout)
        self.assertTrue(rows)
        self.assertTrue(all(r["id"].startswith("KEIL-") for r in rows), rows)

    def test_tech_domain_intersection_consistent(self):
        proc = run_cli("query", "OCR", "--tech", "android_screen_ocr",
                       "--domain", "ocr_computer_vision", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rows = json.loads(proc.stdout)
        self.assertTrue(rows)
        self.assertTrue(all(r["id"].startswith("SCREEN-") for r in rows), rows)

    def test_tech_domain_mismatch_yields_empty_not_error(self):
        # 两者各自合法但交集为空：exit 0 + 空结果，而不是报错
        proc = run_cli("query", "OCR", "--tech", "keil_c51_automation",
                       "--domain", "ocr_computer_vision", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), [])


# ==============================================================================
# 5. Token budget boundary values (unit-level)
# ==============================================================================
class TestTokenBudgetBoundaries(unittest.TestCase):
    def test_trim_at_exact_budget_returns_text_unchanged(self):
        for text in ("short text", "这是一段中文说明", "C100 BOM " * 10):
            exact = kbtokens.count_tokens_conservative(text)
            with self.subTest(text=text[:12]):
                self.assertEqual(kbtokens.trim_to_tokens(text, exact), text)

    def test_enforce_at_contract_ceilings(self):
        text = "\n".join(f"{i}. [KB-{i}] 第{i}条很长的技术坑点说明文字" for i in range(1, 20))
        # 契约承诺的口径是 compact single<=85 / multi<=32 / 默认文本<100；
        # enforce 的兜底为了保住语义标识至少留 "1…"（2 tokens），ceiling=1 不在
        # 合同范围内，不能用它断言。只测有实际承诺意义的阈值。
        for ceiling in (2, 32, 85, 92, 99, 100):
            with self.subTest(ceiling=ceiling):
                out = kbtokens.enforce_token_ceiling(text, ceiling)
                self.assertLessEqual(kbtokens.count_tokens_conservative(out), ceiling)

    def test_count_tokens_empty_string_is_zero(self):
        self.assertEqual(kbtokens.count_tokens_conservative(""), 0)
        self.assertEqual(kbtokens.count_tokens(""), 0)

    def test_index_compacts_fit_internal_cli_ceiling(self):
        # CLI 文本输出统一过 enforce_token_ceiling(ceiling=90)；compact 数据必须
        # 低于该值，否则 90 的内部上限会先咬掉内容（比 <100 的对外承诺更紧）。
        for cid, data in kb.load_index().items():
            with self.subTest(cid=cid):
                self.assertLessEqual(
                    kbtokens.count_tokens_conservative(data["compact_single"]), 85)


# ==============================================================================
# 6. Search unit-level boundaries
# ==============================================================================
class TestSearchUnitBoundaries(unittest.TestCase):
    def test_tokenize_dedups_and_keeps_order(self):
        tokens = kb._tokenize_query("内存 溢出 内存")
        self.assertEqual(tokens, sorted(tokens, key=tokens.index))  # 顺序稳定
        self.assertEqual(len(tokens), len(set(tokens)))

    def test_tokenize_single_cjk_char_not_dropped(self):
        self.assertEqual(kb._tokenize_query("库"), ["库"])

    def test_tokenize_punctuation_only_is_empty(self):
        # '-' 与 '.' 是合法 token 字符（技术名如 keil-uvsc-mcp、版本号 1.2 要用），
        # 所以 "---" 会被保留；这里用不含这两类字符的纯标点验证"全丢弃"。
        self.assertEqual(kb._tokenize_query("!!!***???。。。，，"), [])
        self.assertEqual(kb._tokenize_query("---"), ["---"])  # 连字符是合法检索字符

    def test_search_whitespace_only_returns_empty(self):
        self.assertEqual(kb.search_index("   "), [])

    def test_search_top_k_zero_returns_empty(self):
        self.assertEqual(kb.search_index_scored("C100", top_k=0), [])

    def test_unknown_tech_filter_raises_valueerror(self):
        with self.assertRaises(ValueError) as caught:
            kb.search_index_scored("C100", tech_filter="missing_tech_xyz")
        self.assertIn("missing_tech_xyz", str(caught.exception))

    def test_unknown_domain_filter_raises_valueerror(self):
        with self.assertRaises(ValueError) as caught:
            kb.search_index_scored("C100", domain_filter="missing_domain_xyz")
        self.assertIn("missing_domain_xyz", str(caught.exception))

    def test_results_sorted_by_score_desc_then_id(self):
        scored = kb.search_index_scored("OCR", top_k=3)
        self.assertGreaterEqual(len(scored), 2)
        for a, b in zip(scored, scored[1:]):
            self.assertTrue(a[1] > b[1] or (a[1] == b[1] and a[0] < b[0]),
                            f"unstable ordering: {a[0]}={a[1]} vs {b[0]}={b[1]}")


# ==============================================================================
# 7. Determinism
# ==============================================================================
class TestDeterminism(unittest.TestCase):
    def test_same_query_twice_identical_output(self):
        a = run_cli("query", "C100 unprintable")
        b = run_cli("query", "C100 unprintable")
        self.assertEqual(a.returncode, b.returncode)
        self.assertEqual(a.stdout, b.stdout)

    def test_json_mode_deterministic(self):
        a = run_cli("query", "OCR", "--json")
        b = run_cli("query", "OCR", "--json")
        self.assertEqual(a.stdout, b.stdout)


if __name__ == "__main__":
    unittest.main()
