import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bm25_search import BM25Index, load_records, tokenize


SAMPLE_RECORDS = [
    {
        "id": "NODE-1",
        "title": "ERR_ASSERTION in node --test",
        "trigger_conditions": "AssertionError [ERR_ASSERTION] when comparing innerHTML",
        "solutions": "Use createElement and textContent instead of innerHTML",
        "tech": "Node.js",
        "category": "Testing",
        "tags": ["node", "ERR_ASSERTION"],
    },
    {
        "id": "FLASH-1",
        "title": "STC 串口 COM3 握手超时",
        "trigger_conditions": "stcgal 等待单片机冷启动 timeout on COM3",
        "solutions": "检查波特率与冷启动断电重启",
        "tech": "Embedded",
        "category": "STC",
        "tags": ["COM3", "stcgal"],
    },
    {
        "id": "FLASH-2",
        "title": "STM32 SWD 探针连接失败",
        "trigger_conditions": "pyocd 无法识别探针或目标芯片",
        "solutions": "确认 SWDIO/SWCLK 接线与 3.3V 供电",
        "tech": "Embedded",
        "category": "STM32",
        "tags": ["pyocd", "SWD"],
    },
    {
        "id": "DEMO-4",
        "title": "C 编译器报错 C202 undefined identifier",
        "trigger_conditions": "编译报 error C202: undefined identifier",
        "solutions": "检查头文件包含与宏定义",
        "tech": "C Compiler",
        "category": "Build",
        "tags": ["C202", "compiler"],
    },
]


class TestBM25Search(unittest.TestCase):
    def test_tokenize_mixed_cjk_and_error_codes(self):
        toks = tokenize("串口 COM3 报错 ERR_ASSERTION 和 C202")
        self.assertIn("com3", toks)
        self.assertIn("err_assertion", toks)
        self.assertIn("assertion", toks)
        self.assertIn("c202", toks)
        self.assertIn("串口", toks)

    def test_exact_and_fuzzy_ranking(self):
        idx = BM25Index(SAMPLE_RECORDS)
        res_err = idx.search("ERR_ASSERTION", top_k=3)
        self.assertGreaterEqual(len(res_err), 1)
        self.assertEqual(res_err[0]["id"], "NODE-1")

        res_c202 = idx.search("编译报错 C202", top_k=3)
        self.assertEqual(res_c202[0]["id"], "DEMO-4")

        res_com3 = idx.search("单片机 COM3 冷启动超时", top_k=3)
        self.assertEqual(res_com3[0]["id"], "FLASH-1")

    def test_recommend_related_excludes_self(self):
        idx = BM25Index(SAMPLE_RECORDS)
        rel = idx.recommend_related("FLASH-1", top_k=2)
        self.assertTrue(len(rel) >= 1)
        self.assertNotIn("FLASH-1", [r["id"] for r in rel])

    def test_real_records_and_cli_json(self):
        if not (ROOT / "database" / "index.json").exists():
            self.skipTest("private database/index.json not present in public clone")
        records = load_records(ROOT / "database" / "records")
        self.assertGreater(len(records), 100)
        proc = subprocess.run(
            [sys.executable, str(ROOT / "bm25_search.py"), "jadx decompile", "--top-k", "3", "--json"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        data = json.loads(proc.stdout)
        self.assertEqual(data["mode"], "search")
        self.assertGreaterEqual(len(data["results"]), 1)

    def test_kb_query_falls_back_to_bm25_when_lexical_empty(self):
        import kb

        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(
                [sys.executable, str(ROOT / "kb.py"), "--root", tmp, "demo"],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            kb.configure_root(Path(tmp))
            try:
                q = "flush fsync 覆盖 半截 损坏"
                self.assertEqual(kb.search_index_scored(q, top_k=3), [])
                self.assertGreaterEqual(len(kb.search_index_bm25_scored(q, top_k=3)), 1)
            finally:
                kb.configure_root(ROOT)

            proc = subprocess.run(
                [sys.executable, str(ROOT / "kb.py"), "--root", tmp, "query", q],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertNotIn("未找到", proc.stdout)
            self.assertIn("[DEMO-", proc.stdout)

    def test_kb_query_bm25_flag_forces_fuzzy_search(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(
                [sys.executable, str(ROOT / "kb.py"), "--root", tmp, "demo"],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            proc = subprocess.run(
                [sys.executable, str(ROOT / "kb.py"), "--root", tmp, "query", "BOM encoding", "--bm25", "--json"],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            self.assertGreaterEqual(len(data), 1)
            self.assertTrue(data[0]["id"].startswith("DEMO-"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
