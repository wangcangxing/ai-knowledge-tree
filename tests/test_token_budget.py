#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Token contracts: one implementation, conservative internal budgets."""

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import kbtokens


class TestTokenSemantics(unittest.TestCase):
    def test_conservative_is_never_below_strict(self):
        for text in ("", "hello world", "中文技术术语", "C100 编译器 BOM" * 100):
            with self.subTest(text=text[:30]):
                self.assertGreaterEqual(
                    kbtokens.count_tokens_conservative(text),
                    kbtokens.count_tokens(text),
                )

    def test_trim_boundaries(self):
        for budget in (-1, 0):
            self.assertEqual(kbtokens.trim_to_tokens("中文abc", budget), "")
        for text in ("short", "abc", "这是一段很长很长的中文技术说明" * 30, "word " * 500):
            for budget in (1, 2, 8, 20):
                with self.subTest(budget=budget, text=text[:10]):
                    trimmed = kbtokens.trim_to_tokens(text, budget)
                    self.assertLessEqual(kbtokens.count_tokens_conservative(trimmed), budget)
                    self.assertTrue(text.startswith(trimmed))

    def test_enforce_three_structures(self):
        cases = {
            "numbered": "\n".join(f"{i}. 第{i}条很长的技术说明" for i in range(1, 15)),
            "sections": "[X] 标题\n触发: " + "触发条件" * 40 + "\n解法: " + "解决方案" * 40 + "\n验证: " + "验证命令" * 40,
            "single_line": "单行长文本" * 300,
        }
        for name, text in cases.items():
            with self.subTest(kind=name):
                out = kbtokens.enforce_token_ceiling(text, 60)
                self.assertLessEqual(kbtokens.count_tokens_conservative(out), 60)

    def test_kb_reexports_same_functions(self):
        import kb
        self.assertIs(kb.count_tokens, kbtokens.count_tokens)
        self.assertIs(kb.enforce_token_ceiling, kbtokens.enforce_token_ceiling)


class TestDataTokenBudget(unittest.TestCase):
    def test_all_indexed_compacts_within_contract(self):
        import subprocess
        import tempfile
        import kb

        if (PROJECT_ROOT / "database" / "index.json").exists():
            kb.configure_root(PROJECT_ROOT)
            index_data = kb.load_index()
        else:
            with tempfile.TemporaryDirectory() as tmp:
                proc = subprocess.run(
                    [sys.executable, str(PROJECT_ROOT / "kb.py"), "--root", tmp, "demo"],
                    cwd=str(PROJECT_ROOT),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    check=True,
                )
                self.assertEqual(proc.returncode, 0)
                kb.configure_root(Path(tmp))
                try:
                    index_data = kb.load_index()
                finally:
                    kb.configure_root(PROJECT_ROOT)

        self.assertGreater(len(index_data), 0)
        for cid, data in index_data.items():
            with self.subTest(cid=cid, field="compact_single"):
                self.assertLessEqual(kbtokens.count_tokens_conservative(data["compact_single"]), 85)
            with self.subTest(cid=cid, field="compact_multi"):
                self.assertLessEqual(kbtokens.count_tokens_conservative(data["compact_multi"]), 32)


if __name__ == "__main__":
    unittest.main()
