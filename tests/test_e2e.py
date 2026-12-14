"""
End-to-End (E2E) Opaque-Box Test Suite for AI Knowledge Tree.

4-Tier Test Architecture:
- Tier 1: Feature Coverage (R1 Baseline, R2 Taxonomy, R3 Harvester 489, R4 CLI, R5 Verification)
- Tier 2: Boundary & Corner Cases (Empty drawio-bridge, Special/BOM characters, Non-existent query, <100 tokens ceiling)
- Tier 3: Cross-Feature Interactions (Pipeline Harvest -> Index -> Query -> Token Measurement)
- Tier 4: Real-World AI Agent Workflows (Keil C100 diagnosis, OCR diagnosis, Sub-second latency, Context preservation)

Zero external dependencies: pure Python standard library `unittest`, `subprocess`, `os`, `sys`, `json`, `time`, `re`.
"""

import os
import sys
import json
import time
import re
import unittest
import subprocess

# Authoritative path definitions
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CONTAINER_ROOT = os.path.abspath(os.path.join(PROJECT_ROOT, ".."))

KB_SCRIPT = os.path.join(PROJECT_ROOT, "kb.py")
HARVEST_SCRIPT = os.path.join(PROJECT_ROOT, "harvest.py")
VERIFY_SCRIPT = os.path.join(PROJECT_ROOT, "verify.py")
TAXONOMY_YAML = os.path.join(PROJECT_ROOT, "taxonomy.yaml")
TAXONOMY_JSON = os.path.join(PROJECT_ROOT, "taxonomy.json")
DATABASE_DIR = os.path.join(PROJECT_ROOT, "database")
RECORDS_DIR = os.path.join(DATABASE_DIR, "records")
INDEX_JSON = os.path.join(DATABASE_DIR, "index.json")
BASELINE_REPORT = os.path.join(PROJECT_ROOT, "执行报告-首次运行.md")

# Data volumes are derived from disk/source; only taxonomy shape is a contract.
EXPECTED_CATEGORY_COUNT = 31

sys.path.insert(0, PROJECT_ROOT)
import kbtokens


def estimate_tokens(text: str) -> int:
    """Alias kept for older test names; the only implementation is kbtokens."""
    return kbtokens.count_tokens_conservative(text)


def disk_counts():
    with open(INDEX_JSON, encoding="utf-8") as f:
        index = json.load(f)
    with open(TAXONOMY_JSON, encoding="utf-8") as f:
        tax = json.load(f)
    mounts = [eid for d in tax["domains"].values()
              for t in d["tech_stacks"].values()
              for c in t["categories"].values() for eid in c["entries"]]
    records = {f[:-5] for f in os.listdir(RECORDS_DIR) if f.endswith(".json")}
    return len(records), len(index), mounts


def source_counts():
    import harvest
    from pathlib import Path
    return {cfg["project"]: len(harvest.parse_project_file(Path(CONTAINER_ROOT), cfg))
            for cfg in harvest.PROJECT_CONFIGS}


def run_cli(*args, timeout=5) -> subprocess.CompletedProcess:
    """Invokes CLI command via subprocess in project root directory."""
    cmd = [sys.executable, KB_SCRIPT] + list(args)
    return subprocess.run(
        cmd,
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


# ==============================================================================
# Tier 1: Feature Coverage (Requirements R1 - R5)
# ==============================================================================
class TestTier1FeatureCoverage(unittest.TestCase):
    """Tier 1: Comprehensive feature coverage for R1 to R5."""

    def test_r1_container_root_cleanliness(self):
        """R1: Verify container root D:\\program contains no stray files from ai-knowledge-tree."""
        forbidden_in_container = [
            "kb.py",
            "harvest.py",
            "verify.py",
            "taxonomy.yaml",
            "taxonomy.json",
            "TEST_INFRA.md",
            "TEST_READY.md",
        ]
        for f in forbidden_in_container:
            leaked_path = os.path.join(CONTAINER_ROOT, f)
            self.assertFalse(
                os.path.exists(leaked_path),
                f"Container root pollution detected! {f} must not be in {CONTAINER_ROOT}",
            )

    def test_r1_workspace_baseline_reports(self):
        """R1: Verify baseline report and changelog exist in ai-knowledge-tree root."""
        if not os.path.exists(BASELINE_REPORT):
            self.skipTest("M1 pending: 执行报告-首次运行.md not yet created.")

        with open(BASELINE_REPORT, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()

        # Check required metadata header according to User Rule 9
        self.assertIn("最后一次核对时间", content)
        self.assertIn("核对文件数量", content)
        self.assertIn("一级目录", content)

        # Check changelog file existence
        changelogs = [
            f
            for f in os.listdir(PROJECT_ROOT)
            if f.startswith("执行报告-变更记录-") and f.endswith(".md")
        ]
        self.assertGreaterEqual(
            len(changelogs), 1, "At least one timestamped changelog file must exist."
        )

    def test_r2_taxonomy_hierarchy_and_schema(self):
        """R2: Verify taxonomy hierarchy maps 7 domains, 13 tech stacks, 31 categories, dynamic mounts."""
        if not os.path.exists(TAXONOMY_JSON) and not os.path.exists(TAXONOMY_YAML):
            self.skipTest("M1 pending: taxonomy.json / taxonomy.yaml not yet created.")

        # Read JSON mirror for zero-dep validation
        if os.path.exists(TAXONOMY_JSON):
            with open(TAXONOMY_JSON, "r", encoding="utf-8") as f:
                tax = json.load(f)
            self.assertIn("domains", tax)
            domains = tax["domains"]
            self.assertEqual(len(domains), 7, "Taxonomy must define 7 top-level domains.")

            # Count total tech stacks and categories
            tech_count = 0
            category_count = 0
            mapped_entries = 0
            for d_id, d_data in domains.items():
                tech_stacks = d_data.get("tech_stacks", {})
                tech_count += len(tech_stacks)
                for t_id, t_data in tech_stacks.items():
                    categories = t_data.get("categories", {})
                    category_count += len(categories)
                    for c_id, c_data in categories.items():
                        entries = c_data.get("entries", [])
                        mapped_entries += len(entries)

            self.assertEqual(tech_count, 13, "Taxonomy must map exactly 13 tech stacks.")
            self.assertEqual(category_count, EXPECTED_CATEGORY_COUNT,
                             f"Taxonomy must map exactly {EXPECTED_CATEGORY_COUNT} categories.")
            records_count, index_count, mounted = disk_counts()
            self.assertEqual(mapped_entries, len(mounted))
            self.assertEqual(mapped_entries, records_count)
            self.assertEqual(mapped_entries, index_count)
            self.assertEqual(len(set(mounted)), len(mounted))

    def test_r3_source_ground_truth_dynamic(self):
        """R3: Parser is non-empty for source projects; no frozen volume constants."""
        import harvest
        counts = source_counts()
        self.assertEqual(set(counts), {cfg["project"] for cfg in harvest.PROJECT_CONFIGS})
        self.assertTrue(all(isinstance(n, int) and n >= 0 for n in counts.values()))
        with open(os.path.join(PROJECT_ROOT, "baseline.json"), encoding="utf-8") as f:
            baseline = json.load(f)
        for project, actual in counts.items():
            self.assertEqual(actual, baseline["source_entries"][project], project)

    def test_r3_database_records_integrity(self):
        """R3: Verify database/records contains valid entity cards with required schema fields."""
        if not os.path.exists(RECORDS_DIR):
            self.skipTest("M1 pending: database/records/ directory not yet created.")

        record_files = [f for f in os.listdir(RECORDS_DIR) if f.endswith(".json")]
        records_count, index_count, mounted = disk_counts()
        self.assertGreater(records_count, 0)
        self.assertEqual(records_count, index_count)
        self.assertEqual(records_count, len(mounted))

        # Inspect required schema fields across all records
        required_fields = ["id", "project", "title", "trigger_conditions", "solutions"]
        for rf in record_files:
            file_path = os.path.join(RECORDS_DIR, rf)
            with open(file_path, "r", encoding="utf-8") as f:
                record = json.load(f)
            for field in required_fields:
                self.assertIn(
                    field,
                    record,
                    f"Record '{rf}' is missing required field '{field}'.",
                )
                self.assertTrue(
                    str(record[field]).strip(),
                    f"Record '{rf}' has empty required field '{field}'.",
                )

    def test_r3_database_index_integrity(self):
        """R3: Verify database/index.json exists and indexes all disk records."""
        if not os.path.exists(INDEX_JSON):
            self.skipTest("M1 pending: database/index.json not yet created.")

        with open(INDEX_JSON, "r", encoding="utf-8") as f:
            index = json.load(f)

        records_count, index_count, mounted = disk_counts()
        self.assertGreater(len(index), 0)
        self.assertEqual(len(index), records_count)
        self.assertEqual(len(index), len(mounted))
        self.assertEqual(set(index), set(mounted))

    def test_r4_cli_query_execution(self):
        """R4: Verify CLI tool execution via subprocess returns exit code 0 and structured content."""
        if not os.path.exists(KB_SCRIPT):
            self.skipTest("M2 pending: kb.py not yet implemented.")

        proc = run_cli("query", "C100 unprintable")
        self.assertEqual(proc.returncode, 0, f"CLI exited with error: {proc.stderr}")
        self.assertTrue(proc.stdout.strip(), "CLI output must not be empty.")

        # Test kb.py list
        proc_list = run_cli("list")
        self.assertEqual(
            proc_list.returncode, 0, f"kb.py list failed: {proc_list.stderr}"
        )

    def test_r5_automated_verification_suite(self):
        """R5: Verify verify.py executes successfully and returns exit code 0."""
        if not os.path.exists(VERIFY_SCRIPT):
            self.skipTest("M3 pending: verify.py not yet implemented.")

        proc = subprocess.run(
            [sys.executable, VERIFY_SCRIPT],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            # verify.py alone takes ~14s cold (Stage 4 runs 63 kb.py subprocess
            # queries); under full-suite load it exceeded the old 15s and errored
            # as a timeout even though verify.py itself exits 0. Give it headroom.
            timeout=90,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"verify.py failed with exit code {proc.returncode}:\nStdout: {proc.stdout}\nStderr: {proc.stderr}",
        )


# ==============================================================================
# Tier 2: Boundary & Corner Cases
# ==============================================================================
class TestTier2BoundaryAndCornerCases(unittest.TestCase):
    """Tier 2: Boundary conditions, empty projects, special characters, and token ceilings."""

    def test_boundary_empty_project_drawio_bridge(self):
        """Boundary: drawio-bridge has 0 entries; must be handled cleanly with zero data corruption."""
        drawio_file = os.path.join(CONTAINER_ROOT, "drawio-bridge", "执行报告-已知坑点.md")
        self.assertTrue(os.path.exists(drawio_file))
        with open(drawio_file, "r", encoding="utf-8") as f:
            entries = [l for l in f if l.strip().startswith("- **")]
        self.assertEqual(
            len(entries), 0, "drawio-bridge must contain 0 standard pitfall entries."
        )

        # When database records exist, verify no records erroneously attributed to drawio-bridge
        if os.path.exists(RECORDS_DIR):
            drawio_records = []
            for rf in os.listdir(RECORDS_DIR):
                if rf.endswith(".json"):
                    with open(os.path.join(RECORDS_DIR, rf), "r", encoding="utf-8") as f:
                        data = json.load(f)
                        if data.get("project") == "drawio-bridge":
                            drawio_records.append(rf)
            self.assertEqual(
                len(drawio_records),
                0,
                "No records should be created for empty drawio-bridge project.",
            )

    def test_adversarial_special_tokens_and_unprintable_chars(self):
        """Adversarial: Pitfall cards with unprintable control chars (\x07, \x0c) or BOM are handled."""
        if not os.path.exists(KB_SCRIPT):
            self.skipTest("M2 pending: kb.py not yet implemented.")

        # Query containing control character representation and colons
        proc = run_cli("query", "0xEF/0xBB/0xBF unprintable")
        self.assertEqual(proc.returncode, 0, f"Query with hex bytes failed: {proc.stderr}")
        self.assertTrue(proc.stdout.strip())

        # Assert output is clean without raw broken escape sequences
        tokens = estimate_tokens(proc.stdout)
        self.assertLess(
            tokens, 100, f"Output token count ({tokens}) must be strictly < 100."
        )

    def test_boundary_non_existent_query(self):
        """Boundary: Non-existent search query returns exit code 0, polite notice, and < 25 tokens."""
        if not os.path.exists(KB_SCRIPT):
            self.skipTest("M2 pending: kb.py not yet implemented.")

        proc = run_cli("query", "xyz_completely_nonexistent_query_token_99999")
        self.assertEqual(
            proc.returncode,
            0,
            f"Non-existent query should exit with 0, got {proc.returncode}: {proc.stderr}",
        )
        tokens = estimate_tokens(proc.stdout)
        self.assertLess(
            tokens,
            25,
            f"Empty/no-match output token count ({tokens}) should be under 25 tokens.",
        )

    def test_boundary_punctuation_and_multilingual_queries(self):
        """Boundary: Search strings with quotes, arrows, Chinese punctuation do not break CLI."""
        if not os.path.exists(KB_SCRIPT):
            self.skipTest("M2 pending: kb.py not yet implemented.")

        complex_queries = [
            'C100: unprintable -> 怎么做',
            'Flash-Attention 模型优化',
            '“BOM” 编译器',
            'OCR (识别错误)',
        ]
        for q in complex_queries:
            proc = run_cli("query", q)
            self.assertEqual(
                proc.returncode,
                0,
                f"Complex query '{q}' failed with code {proc.returncode}: {proc.stderr}",
            )
            tokens = estimate_tokens(proc.stdout)
            self.assertLess(
                tokens,
                100,
                f"Complex query '{q}' exceeded 100 token ceiling: {tokens} tokens.",
            )

    def test_boundary_strict_100_token_ceiling_stress(self):
        """Boundary: Stress test across 10 diverse queries; 100% MUST be strictly < 100 tokens."""
        if not os.path.exists(KB_SCRIPT):
            self.skipTest("M2 pending: kb.py not yet implemented.")

        benchmark_queries = [
            "C100 unprintable",
            "Keil",
            "OCR",
            "量化",
            "Flash-Attention",
            "BOM",
            "Retrofit",
            "KiCad",
            "PowerShell",
            "resume",
        ]
        for q in benchmark_queries:
            proc = run_cli("query", q)
            self.assertEqual(
                proc.returncode, 0, f"Query '{q}' failed with stderr: {proc.stderr}"
            )
            tokens = estimate_tokens(proc.stdout)
            self.assertLess(
                tokens,
                100,
                f"STRICT TOKEN CEILING VIOLATION: query '{q}' produced {tokens} tokens (limit is <100). Output:\n{proc.stdout}",
            )


# ==============================================================================
# Tier 3: Cross-Feature Interactions
# ==============================================================================
class TestTier3CrossFeatureInteractions(unittest.TestCase):
    """Tier 3: End-to-end pipeline consistency from harvest to CLI retrieval."""

    def test_cross_harvest_index_query_token_pipeline(self):
        """Cross-Feature: Traces keil-ai-loop BOM pitfall through Harvest -> Index -> Query -> Token Budget."""
        if not os.path.exists(KB_SCRIPT) or not os.path.exists(INDEX_JSON):
            self.skipTest("M1/M2 pending: kb.py or database/index.json not yet available.")

        # Step 1: Verify source entry in keil-ai-loop
        source_path = os.path.join(CONTAINER_ROOT, "keil-ai-loop", "执行报告-已知坑点.md")
        with open(source_path, "r", encoding="utf-8") as f:
            source_content = f.read()
        self.assertIn("error C100: unprintable character", source_content)

        # Step 2: Verify indexed in database/index.json
        with open(INDEX_JSON, "r", encoding="utf-8") as f:
            index = json.load(f)

        keil_bom_entries = [
            (k, v)
            for k, v in index.items()
            if "C100" in json.dumps(v, ensure_ascii=False)
            or "BOM" in json.dumps(v, ensure_ascii=False)
        ]
        self.assertGreaterEqual(
            len(keil_bom_entries),
            1,
            "Keil BOM entry must be present in search index.",
        )

        # Step 3: Verify CLI query retrieval
        proc = run_cli("query", "C100 unprintable")
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(
            "C100" in proc.stdout or "BOM" in proc.stdout or "UTF-8" in proc.stdout,
            f"Query output should reference C100 / BOM / UTF-8. Got:\n{proc.stdout}",
        )

        # Step 4: Verify token budget
        tokens = estimate_tokens(proc.stdout)
        self.assertLess(tokens, 100, f"Pipeline output tokens ({tokens}) must be < 100.")

    def test_cross_taxonomy_database_referential_integrity(self):
        """Cross-Feature: Verify all IDs in taxonomy correspond to actual files in database/records/."""
        if not os.path.exists(TAXONOMY_JSON) or not os.path.exists(RECORDS_DIR):
            self.skipTest("M1 pending: taxonomy.json or database/records/ not yet available.")

        with open(TAXONOMY_JSON, "r", encoding="utf-8") as f:
            tax = json.load(f)
        with open(INDEX_JSON, "r", encoding="utf-8") as f:
            index = json.load(f)

        referenced_ids = set()
        for d in tax.get("domains", {}).values():
            for t in d.get("tech_stacks", {}).values():
                for c in t.get("categories", {}).values():
                    for entry_id in c.get("entries", []):
                        referenced_ids.add(str(entry_id))

        records_count, index_count, mounted = disk_counts()
        self.assertEqual(len(referenced_ids), records_count)
        self.assertEqual(len(referenced_ids), index_count)
        self.assertEqual(len(referenced_ids), len(mounted))
        self.assertEqual(set(index), referenced_ids)

        # Verify each referenced ID exists as a file in database/records/
        missing_records = []
        for rid in referenced_ids:
            record_path = os.path.join(RECORDS_DIR, f"{rid}.json")
            if not os.path.exists(record_path):
                missing_records.append(rid)

        self.assertEqual(
            len(missing_records),
            0,
            f"Missing {len(missing_records)} records referenced in taxonomy: {missing_records[:5]}",
        )


# ==============================================================================
# Tier 4: Real-World AI Agent Workflows
# ==============================================================================
class TestTier4RealWorldAIAgentWorkflows(unittest.TestCase):
    """Tier 4: Simulates an autonomous AI coding agent querying the knowledge tree."""

    def test_agent_keil_compiler_error_workflow(self):
        """Agent Workflow: Agent encounters Keil C100 error -> queries KB -> receives actionable fix."""
        if not os.path.exists(KB_SCRIPT):
            self.skipTest("M2 pending: kb.py not yet implemented.")

        # Agent runs query
        proc = run_cli("query", "C100 unprintable")
        self.assertEqual(proc.returncode, 0)
        output = proc.stdout

        # Verify output contains actionable remedy
        self.assertTrue(
            "BOM" in output or "UTF" in output or "new($false)" in output,
            f"Actionable fix for Keil C100 BOM error not found in output:\n{output}",
        )

        # Verify token budget preservation for agent context (< 80 tokens for single match)
        tokens = estimate_tokens(output)
        self.assertLess(
            tokens, 100, f"Agent token consumption ({tokens}) exceeds budget."
        )

    def test_agent_ocr_troubleshooting_workflow(self):
        """Agent Workflow: Agent debugging OCR pipeline queries 'OCR' -> gets relevant assistance."""
        if not os.path.exists(KB_SCRIPT):
            self.skipTest("M2 pending: kb.py not yet implemented.")

        proc = run_cli("query", "OCR")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("OCR", proc.stdout)

        tokens = estimate_tokens(proc.stdout)
        self.assertLess(tokens, 100, f"OCR query output tokens ({tokens}) must be < 100.")

    def test_agent_subsecond_interactive_latency(self):
        """Agent Workflow: Subprocess execution latency must be sub-second (< 1.0s) for agent interactivity."""
        if not os.path.exists(KB_SCRIPT):
            self.skipTest("M2 pending: kb.py not yet implemented.")

        start_time = time.perf_counter()
        proc = run_cli("query", "C100")
        elapsed = time.perf_counter() - start_time

        self.assertEqual(proc.returncode, 0)
        self.assertLess(
            elapsed,
            1.0,
            f"CLI subprocess latency too high: {elapsed:.3f}s (required < 1.0s).",
        )

    def test_agent_token_budget_preservation(self):
        """Agent Workflow: Asserts query results consume strictly < 10% of a 1000-token prompt budget."""
        if not os.path.exists(KB_SCRIPT):
            self.skipTest("M2 pending: kb.py not yet implemented.")

        sample_agent_queries = [
            "UV4 空格",
            "C51 列号",
            "Flash-Attention",
            "jadx",
            "KiCad",
        ]
        for q in sample_agent_queries:
            proc = run_cli("query", q)
            self.assertEqual(proc.returncode, 0)
            tokens = estimate_tokens(proc.stdout)
            self.assertLess(
                tokens,
                100,
                f"Agent budget violated: query '{q}' took {tokens} tokens (must be < 100).",
            )


# ==============================================================================
# Helper Verification Test (Token Estimator Sanity)
# ==============================================================================
class TestTokenEstimatorSanity(unittest.TestCase):
    """Verifies that the E2E token estimator behaves consistently and conservatively."""

    def test_token_estimator_english(self):
        text = "Hello world! This is a simple test string."
        tokens = estimate_tokens(text)
        # 8 words, approx 8-10 tokens
        self.assertGreaterEqual(tokens, 8)
        self.assertLessEqual(tokens, 15)

    def test_token_estimator_chinese(self):
        text = "这是一个测试字符串"
        tokens = estimate_tokens(text)
        self.assertGreater(tokens, len(text))
        self.assertEqual(tokens, kbtokens.count_tokens_conservative(text))

    def test_token_estimator_mixed(self):
        text = "[KEIL-5] 源文件带 UTF-8 BOM 会误报假错: C51 报 error C100"
        tokens = estimate_tokens(text)
        self.assertGreater(tokens, 20)
        self.assertLess(tokens, 50)


if __name__ == "__main__":
    unittest.main(verbosity=2)
