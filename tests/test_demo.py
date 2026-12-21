#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for `kb.py demo` and `examples/demo-pitfalls.md`."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import kbtokens

KB_SCRIPT = PROJECT_ROOT / "kb.py"
DEMO_MD = PROJECT_ROOT / "examples" / "demo-pitfalls.md"


def _run_kb(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(KB_SCRIPT), *args],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


class TestDemoCommand(unittest.TestCase):
    def test_demo_seeding_idempotency_consistency_and_query(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            res1 = _run_kb("--root", str(root), "demo")
            self.assertEqual(res1.returncode, 0, msg=res1.stderr or res1.stdout)

            records_dir = root / "database" / "records"
            index_file = root / "database" / "index.json"
            tax_json_file = root / "taxonomy.json"
            tax_yaml_file = root / "taxonomy.yaml"
            dash_file = root / "dashboard.html"

            self.assertTrue(records_dir.is_dir())
            self.assertTrue(index_file.is_file())
            self.assertTrue(tax_json_file.is_file())
            self.assertTrue(tax_yaml_file.is_file())
            if (PROJECT_ROOT / "viz.py").exists():
                self.assertTrue(dash_file.is_file())

            # Idempotency: second run must succeed without duplicating entries
            res2 = _run_kb("--root", str(root), "demo")
            self.assertEqual(res2.returncode, 0, msg=res2.stderr or res2.stdout)

            # 4-way consistency check
            expected_ids = {f"DEMO-{i}" for i in range(1, 7)}
            record_files = sorted(records_dir.glob("*.json"))
            record_ids = {p.stem for p in record_files}
            self.assertEqual(record_ids, expected_ids)

            index_data = json.loads(index_file.read_text(encoding="utf-8"))
            self.assertEqual(set(index_data.keys()), expected_ids)

            tax_data = json.loads(tax_json_file.read_text(encoding="utf-8"))
            mounted_list = []
            mount_meta = {}
            for dom_id, dom in tax_data.get("domains", {}).items():
                for tech_id, tech in dom.get("tech_stacks", {}).items():
                    for cat_id, cat in tech.get("categories", {}).items():
                        for eid in cat.get("entries", []):
                            mounted_list.append(eid)
                            mount_meta[eid] = (
                                dom_id,
                                dom["name"],
                                tech_id,
                                tech["name"],
                                cat_id,
                                cat["name"],
                            )

            self.assertEqual(len(mounted_list), 6)
            self.assertEqual(set(mounted_list), expected_ids)
            self.assertEqual(tax_data.get("total_entries"), 6)

            yaml_text = tax_yaml_file.read_text(encoding="utf-8")
            self.assertIn("total_entries: 6", yaml_text)
            for eid in expected_ids:
                self.assertIn(eid, yaml_text)

            # Record metadata, index mirror, and compact token budgets
            for p in record_files:
                rec = json.loads(p.read_text(encoding="utf-8"))
                eid = rec["id"]
                dom_id, dom_name, tech_id, tech_name, cat_id, cat_name = mount_meta[eid]
                self.assertEqual(rec["domain_id"], dom_id)
                self.assertEqual(rec["domain"], dom_name)
                self.assertEqual(rec["tech_id"], tech_id)
                self.assertEqual(rec["tech"], tech_name)
                self.assertEqual(rec["category_id"], cat_id)
                self.assertEqual(rec["category"], cat_name)

                idx_entry = index_data[eid]
                self.assertEqual(idx_entry["title"], rec["title"])
                self.assertEqual(idx_entry["domain"], rec["domain"])
                self.assertEqual(idx_entry["category"], rec["category"])
                self.assertEqual(idx_entry["compact_single"], rec["compact_single"])
                self.assertEqual(idx_entry["compact_multi"], rec["compact_multi"])

                self.assertLessEqual(
                    kbtokens.count_tokens_conservative(rec["compact_single"]),
                    85,
                    msg=f"{eid} compact_single exceeded 85 tokens",
                )
                self.assertLessEqual(
                    kbtokens.count_tokens_conservative(rec["compact_multi"]),
                    32,
                    msg=f"{eid} compact_multi exceeded 32 tokens",
                )

            # Query "BOM" must hit DEMO-1 and stay strictly < 100 tokens
            q_res = _run_kb("--root", str(root), "query", "BOM")
            self.assertEqual(q_res.returncode, 0, msg=q_res.stderr or q_res.stdout)
            out = q_res.stdout.strip()
            self.assertIn("DEMO-1", out)
            self.assertLess(kbtokens.count_tokens(out), 100)
            self.assertLess(kbtokens.count_tokens_conservative(out), 100)

    def test_demo_pitfalls_markdown_exists_and_formatted(self):
        self.assertTrue(DEMO_MD.is_file())
        text = DEMO_MD.read_text(encoding="utf-8")
        cards = [line for line in text.splitlines() if line.startswith("- **")]
        self.assertGreaterEqual(len(cards), 6)
        self.assertLessEqual(len(cards), 8)
        for line in cards:
            self.assertIn("**怎么做**", line)


if __name__ == "__main__":
    unittest.main()
