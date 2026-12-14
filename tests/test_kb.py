#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for kb.py search ranking and CLI interfaces (self-contained fixture)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import kb


class TestKBQuery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        root = Path(cls._tmp.name)
        (root / "database" / "records").mkdir(parents=True, exist_ok=True)
        taxonomy = {
            "version": "1.0",
            "total_entries": 3,
            "domains": {
                "general_engineering": {
                    "name": "General Engineering",
                    "tech_stacks": {
                        "sample_stack": {
                            "name": "Sample Stack",
                            "project_source": "sample-app",
                            "slug": "demo",
                            "prefix": "DEMO",
                            "categories": {
                                "general": {
                                    "name": "General",
                                    "keywords": ["bom", "encoding"],
                                    "entries": ["DEMO-1", "DEMO-2"],
                                }
                            },
                        },
                        "ocr_stack": {
                            "name": "OCR Stack",
                            "project_source": "ocr-demo",
                            "slug": "ocr",
                            "prefix": "OCR",
                            "categories": {
                                "capture": {
                                    "name": "Capture",
                                    "keywords": ["ocr", "canvas"],
                                    "entries": ["OCR-1"],
                                }
                            },
                        },
                    },
                }
            },
        }
        (root / "taxonomy.json").write_text(json.dumps(taxonomy, ensure_ascii=False, indent=2), encoding="utf-8")

        records = [
            {
                "id": "DEMO-1",
                "slug": "demo-001",
                "project": "sample-app",
                "domain": "General Engineering",
                "domain_id": "general_engineering",
                "tech": "Sample Stack",
                "tech_id": "sample_stack",
                "category": "General",
                "category_id": "general",
                "title": "源文件带 UTF-8 BOM 导致编译失败",
                "trigger_conditions": "C100 unprintable character 0xEF",
                "solutions": "无 BOM 写入源文件",
                "verification_commands": "检查前 3 字节非 EF BB BF",
                "tags": ["bom", "encoding"],
                "aliases": ["C100", "unprintable", "BOM", "DEMO-1"],
                "compact_single": "[DEMO-1] 源文件带 UTF-8 BOM\n触发: C100 unprintable\n解法: 无 BOM 写入\n验证: 前 3 字节非 EF",
                "compact_multi": "[DEMO-1] 源文件带 UTF-8 BOM: 无 BOM 写入",
            },
            {
                "id": "DEMO-2",
                "slug": "demo-002",
                "project": "sample-app",
                "domain": "General Engineering",
                "domain_id": "general_engineering",
                "tech": "Sample Stack",
                "tech_id": "sample_stack",
                "category": "General",
                "category_id": "general",
                "title": "GPU 显存 OOM 排查",
                "trigger_conditions": "CUDA out of memory",
                "solutions": "减小 batch size",
                "verification_commands": "nvidia-smi 显存稳定",
                "tags": ["oom"],
                "aliases": ["OOM", "DEMO-2"],
                "compact_single": "[DEMO-2] GPU 显存 OOM 排查\n触发: CUDA out of memory\n解法: 减小 batch size\n验证: 显存稳定",
                "compact_multi": "[DEMO-2] GPU 显存 OOM 排查: 减小 batch size",
            },
            {
                "id": "OCR-1",
                "slug": "ocr-001",
                "project": "ocr-demo",
                "domain": "General Engineering",
                "domain_id": "general_engineering",
                "tech": "OCR Stack",
                "tech_id": "ocr_stack",
                "category": "Capture",
                "category_id": "capture",
                "title": "OCR 识别区域偏移",
                "trigger_conditions": "OCR canvas DPI scaling mismatch",
                "solutions": "乘以 devicePixelRatio",
                "verification_commands": "核对截图框坐标",
                "tags": ["ocr", "canvas"],
                "aliases": ["OCR", "OCR-1"],
                "compact_single": "[OCR-1] OCR 识别区域偏移\n触发: DPI scaling\n解法: 乘以 DPR\n验证: 核对坐标",
                "compact_multi": "[OCR-1] OCR 识别区域偏移: 乘以 DPR",
            },
        ]
        index = {}
        for rec in records:
            (root / "database" / "records" / f"{rec['id']}.json").write_text(
                json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            index[rec["id"]] = {
                "title": rec["title"],
                "project": rec["project"],
                "domain": rec["domain"],
                "category": rec["category"],
                "trigger_summary": rec["trigger_conditions"][:50],
                "action_summary": rec["solutions"][:60],
                "verification": rec["verification_commands"][:40],
                "tags": rec["tags"],
                "aliases": rec["aliases"],
                "compact_single": rec["compact_single"],
                "compact_multi": rec["compact_multi"],
                "record_file": f"database/records/{rec['id']}.json",
            }
        (root / "database" / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")

        cls._orig_root = kb.TAXONOMY_FILE.parent
        kb.configure_root(root)
        cls.index = kb.load_index()

    @classmethod
    def tearDownClass(cls):
        kb.configure_root(cls._orig_root)
        cls._tmp.cleanup()

    def test_c100_unprintable_landmark(self):
        """Test the landmark query 'C100 unprintable' returns DEMO-1."""
        results = kb.search_index("C100 unprintable", top_k=3)
        self.assertTrue(len(results) > 0, "No results returned for C100 unprintable")
        top1 = results[0]
        self.assertEqual(top1["record_file"], "database/records/DEMO-1.json")
        self.assertIn("BOM", top1["title"])

    def test_exact_canonical_id_query(self):
        """Test exact ID search for DEMO-1, DEMO-2, OCR-1."""
        for cid in ["DEMO-1", "DEMO-2", "OCR-1"]:
            results = kb.search_index(cid, top_k=1)
            self.assertEqual(len(results), 1)
            self.assertIn(cid.lower(), results[0]["record_file"].lower() or results[0]["compact_single"].lower())

    def test_tech_stack_filter(self):
        """Test filtering query results by tech stack."""
        results = kb.search_index("OCR", top_k=3, tech_filter="ocr_stack")
        self.assertTrue(len(results) >= 1)
        for r in results:
            self.assertEqual(r["project"], "ocr-demo")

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
        self.assertIn("[DEMO-1]", cs)
        self.assertIn("触发:", cs)
        self.assertIn("解法:", cs)
        self.assertIn("验证:", cs)


class TestKBAdd(unittest.TestCase):
    """Tests for the incremental `kb.py add` subcommand helpers."""

    def test_compact_fields_shape(self):
        single, multi = kb._compact_fields("测试标题", "这样做", "这样验证", "触发条件", "KB-9")
        self.assertIn("[KB-9] 测试标题", single)
        self.assertIn("触发:", single)
        self.assertIn("解法:", single)
        self.assertIn("验证:", single)
        self.assertTrue(multi.startswith("[KB-9]"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
