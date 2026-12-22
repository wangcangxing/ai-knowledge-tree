#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for kb.py update/export/import and mcp_server.py kb_update."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
KB_SCRIPT = PROJECT_ROOT / "kb.py"
sys.path.insert(0, str(PROJECT_ROOT))

import kbtokens
import mcp_server


def run_kb(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(KB_SCRIPT), "--root", str(root), *args],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )


class TestUpdateExportImport(unittest.TestCase):
    def test_update_cli_and_mcp_tool(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p_demo = run_kb(root, "demo")
            self.assertEqual(p_demo.returncode, 0, p_demo.stderr)

            # CLI update: append alias and update action
            p_upd = run_kb(
                root, "update", "DEMO-1",
                "--add-aliases", "EFBBBF_SENTINEL,bom_custom_tag",
                "--action", "Write files without UTF-8 BOM using utf-8 encoding.",
            )
            self.assertEqual(p_upd.returncode, 0, p_upd.stderr)
            self.assertIn("DEMO-1", p_upd.stdout)

            rec = json.loads((root / "database" / "records" / "DEMO-1.json").read_text(encoding="utf-8"))
            self.assertIn("EFBBBF_SENTINEL", rec["aliases"])
            self.assertIn("Write files without UTF-8 BOM", rec["solutions"])
            self.assertLessEqual(kbtokens.count_tokens_conservative(rec["compact_single"]), 85)
            self.assertLessEqual(kbtokens.count_tokens_conservative(rec["compact_multi"]), 32)

            # Query by newly added alias
            p_q = run_kb(root, "query", "EFBBBF_SENTINEL", "--json")
            self.assertEqual(p_q.returncode, 0, p_q.stderr)
            rows = json.loads(p_q.stdout)
            self.assertTrue(rows and rows[0]["id"] == "DEMO-1", rows)

            # MCP kb_update
            res = mcp_server.call_tool("kb_update", {"id": "DEMO-2", "add_aliases": "MCP_UPDATED_ALIAS"}, root)
            self.assertFalse(res.get("isError"), res)
            rec2 = json.loads((root / "database" / "records" / "DEMO-2.json").read_text(encoding="utf-8"))
            self.assertIn("MCP_UPDATED_ALIAS", rec2["aliases"])

    def test_export_and_import_bundle_conflicts(self):
        with tempfile.TemporaryDirectory() as t1, tempfile.TemporaryDirectory() as t2:
            src = Path(t1)
            dst = Path(t2)
            self.assertEqual(run_kb(src, "demo").returncode, 0)

            bundle_json = src / "export.json"
            bundle_md = src / "export.md"
            p_exp = run_kb(src, "export", "-o", str(bundle_json))
            self.assertEqual(p_exp.returncode, 0, p_exp.stderr)
            p_exp_md = run_kb(src, "export", "--format", "md", "-o", str(bundle_md))
            self.assertEqual(p_exp_md.returncode, 0, p_exp_md.stderr)

            bundle = json.loads(bundle_json.read_text(encoding="utf-8"))
            self.assertEqual(bundle["format"], "aitree-bundle")
            self.assertEqual(bundle["count"], 6)
            self.assertIn("- **DEMO-1", bundle_md.read_text(encoding="utf-8"))

            # Import into empty dst
            p_imp = run_kb(dst, "import", str(bundle_json))
            self.assertEqual(p_imp.returncode, 0, p_imp.stderr)
            tax = json.loads((dst / "taxonomy.json").read_text(encoding="utf-8"))
            idx = json.loads((dst / "database" / "index.json").read_text(encoding="utf-8"))
            self.assertEqual(tax["total_entries"], 6)
            self.assertEqual(len(idx), 6)

            # Re-import with skip (default) -> stays 6
            p_skip = run_kb(dst, "import", str(bundle_json), "--on-conflict", "skip")
            self.assertEqual(p_skip.returncode, 0, p_skip.stderr)
            self.assertIn("跳过 6 条", p_skip.stdout)

            # Re-import with rename -> creates 6 new IDs (total 12)
            p_ren = run_kb(dst, "import", str(bundle_json), "--on-conflict", "rename")
            self.assertEqual(p_ren.returncode, 0, p_ren.stderr)
            tax2 = json.loads((dst / "taxonomy.json").read_text(encoding="utf-8"))
            idx2 = json.loads((dst / "database" / "index.json").read_text(encoding="utf-8"))
            self.assertEqual(tax2["total_entries"], 12)
            self.assertEqual(len(idx2), 12)


if __name__ == "__main__":
    unittest.main(verbosity=2)
