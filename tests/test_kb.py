#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for kb.py search ranking and CLI interfaces."""

import unittest
import sys
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import kb

class TestKBQuery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Ensure index is loaded
        cls.index = kb.load_index()

    def test_c100_unprintable_landmark(self):
        """Test the landmark query 'C100 unprintable' returns KEIL-5."""
        results = kb.search_index("C100 unprintable", top_k=3)
        self.assertTrue(len(results) > 0, "No results returned for C100 unprintable")
        top1 = results[0]
        # Must map to KEIL-5
        self.assertEqual(top1["record_file"], "database/records/KEIL-5.json")
        self.assertIn("BOM", top1["title"])

    def test_exact_canonical_id_query(self):
        """Test exact ID search for KEIL-5, OPT-1, KICAD-1."""
        for cid in ["KEIL-5", "OPT-1", "KICAD-1"]:
            results = kb.search_index(cid, top_k=1)
            self.assertEqual(len(results), 1)
            self.assertIn(cid.lower(), results[0]["record_file"].lower() or results[0]["compact_single"].lower())

    def test_tech_stack_filter(self):
        """Test filtering query results by tech stack."""
        results = kb.search_index("OCR", top_k=3, tech_filter="android_screen_ocr")
        for r in results:
            self.assertEqual(r["project"], "screen-ocr-assistant")

    def test_empty_and_unknown_query(self):
        """Test empty query and query with no matches."""
        empty_res = kb.search_index("", top_k=3)
        self.assertEqual(len(empty_res), 0)

        unknown_res = kb.search_index("xyz_unmatched_gibberish_9999", top_k=3)
        self.assertEqual(len(unknown_res), 0)

    def test_single_match_format_includes_verification(self):
        """Test single match query contains Title, 触发, 解法, and 验证 sections."""
        results = kb.search_index("C100 unprintable", top_k=1)
        self.assertEqual(len(results), 1)
        cs = results[0]["compact_single"]
        self.assertIn("[KEIL-5]", cs)
        self.assertIn("触发:", cs)
        self.assertIn("解法:", cs)
        self.assertIn("验证:", cs)

class TestKBAdd(unittest.TestCase):
    """Tests for the incremental `kb.py add` subcommand helpers."""

    def test_compact_fields_shape(self):
        single, multi = kb._compact_fields("测试标题", "这样做", "这样验证", "触发条件", "KB-9")
        self.assertIn("[KB-9]", single)
        self.assertIn("触发:", single)
        self.assertIn("解法:", single)
        self.assertIn("验证:", single)
        self.assertIn("[KB-9]", multi)
        self.assertLessEqual(kb.count_tokens(single), 90)

    def test_next_id_skips_existing(self):
        nid = kb._next_id("KB")
        self.assertTrue(nid.startswith("KB-"))
        self.assertTrue(nid.split("-")[-1].isdigit())

    def test_add_subcommand_registered(self):
        self.assertTrue(hasattr(kb, "cmd_add"), "cmd_add not implemented")

if __name__ == "__main__":
    unittest.main()
