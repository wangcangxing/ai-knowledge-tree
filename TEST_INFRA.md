# Test Infrastructure Specification: AI Knowledge Tree

## 1. Test Philosophy & Principles

### 1.1 Requirement-Driven & Opaque-Box Testing
The AI Knowledge Tree E2E test suite adheres to a requirement-driven, opaque-box testing philosophy. The target system is designed to serve as an ultra-fast, low-overhead knowledge retrieval engine for autonomous AI agents. Accordingly, tests evaluate the system from the external vantage point of an AI agent consumer:
- **CLI Subprocess Invocation**: CLI commands are invoked as external operating system processes (`python kb.py query "..."` or `python kb.py get "<id>"`).
- **Observable Output Verification**: Exit codes, stdout content, stderr emptiness, execution latency, and token consumption are measured directly from the subprocess.
- **No White-Box Facades**: Internal private classes, monkey patching, and artificial mocks are avoided. Tests verify real disk artifacts (`database/`, `taxonomy.yaml`, `taxonomy.json`, baseline reports) and real subprocess outputs.

### 1.2 Deterministic Ground Truth & Authoritative Output Derivation
Every test assertion is grounded in verifiable, authoritative sources:
1. **Source Pitfall Corpus (Ground Truth = 489 Entries)**:
   The 13 project directories under `D:\program` contain exactly 489 pitfall entries across their respective `执行报告-已知坑点.md` files:
   - `模型优化`: 168 entries
   - `keil-ai-loop`: 100 entries
   - `screen-ocr-assistant`: 73 entries
   - `resume-site`: 43 entries
   - `tikuhai-ai-userscript`: 35 entries
   - `desktop-ocr-assistant`: 23 entries
   - `browser-ocr-assistant`: 16 entries
   - `globalSpeed-master`: 9 entries
   - `kicad-autoflow`: 7 entries
   - `apk-analysis`: 6 entries
   - `proteus-bridge`: 6 entries
   - `marxism_social_practice_ppt`: 3 entries
   - `drawio-bridge`: 0 entries (valid 0-entry empty baseline)
   **Total Ground Truth: 489 entries.**
2. **Landmark Query Mappings**:
   - Query: `C100 unprintable` -> Must map to Keil BOM pitfall (`keil-loop-005` / `KEIL-5`), outputting actionable solution (`UTF-8 no BOM`, `[System.Text.UTF8Encoding]::new($false)`) and verification check.
3. **Strict Token Ceiling (< 100 Tokens)**:
   - Total output tokens for any single query result or top-3 multi-match MUST strictly satisfy `tokens < 100`.
4. **Workspace Discipline Baseline (User Rule 9)**:
   - `D:\program\ai-knowledge-tree\执行报告-首次运行.md` and initial changelog `执行报告-变更记录-*.md` must exist.
   - `D:\program\` container root must remain completely unpolluted by `ai-knowledge-tree` artifacts.

### 1.3 Progressive Testability & Self-Containment
- **Isolation**: Each test case sets up its own preconditions, runs independently of test execution order, and operates idempotently.
- **Progressive Testability**: The test suite cleanly distinguishes between invariant ground truth tests (source files in `D:\program`, container hygiene, tokenizer bounds) which execute immediately, and milestone implementation features (M1 Harvester/Taxonomy, M2 CLI tool, M3 Verification suite). As implementation milestones complete, milestone-specific test suites verify the live artifacts without code changes.

---

## 2. 4-Tier Test Architecture

```
====================================================================================
                        4-TIER E2E TEST ARCHITECTURE
====================================================================================
 Tier 4: Real-World AI Agent Workflows
   ├── Agent Keil C100 compiler error troubleshooting workflow
   ├── Agent OCR / Vision failure resolution workflow
   ├── Sub-second interactive latency validation (< 1.0s roundtrip)
   └── Token budget conservation (leaving >90% prompt budget intact)
------------------------------------------------------------------------------------
 Tier 3: Cross-Feature Interactions
   ├── Harvest -> Index Build -> CLI Retrieval -> Token Measurement Pipeline
   ├── Taxonomy <-> Database Record <-> Index Consistency Audit
   └── Field completeness propagation across all 489 records
------------------------------------------------------------------------------------
 Tier 2: Boundary & Corner Cases
   ├── Empty project handling (drawio-bridge: 0 entries, graceful no-op)
   ├── Special tokens & unprintable characters (\x07, \x0c, BOM bytes, asterisks **)
   ├── Non-existent query strings (clean empty message, exit 0, no exceptions)
   ├── Punctuation & multi-symbol queries (quotes, colons, arrows, Chinese punctuation)
   └── Exact 100 token ceiling stress test across dense query outputs
------------------------------------------------------------------------------------
 Tier 1: Feature Coverage (Requirements R1 - R5)
   ├── R1: Workspace baseline reports & container root cleanliness
   ├── R2: Taxonomy mapping (7 domains, 13 tech stacks, 28 categories)
   ├── R3: Harvester 489 entry extraction & database card generation
   ├── R4: Ultra-lightweight CLI query execution & structured stdout
   └── R5: verify.py automated verification suite execution
====================================================================================
```

### 2.1 Tier 1: Feature Coverage (R1 - R5)
- **TC-1.1 (R1 - Workspace Baseline & Container Cleanliness)**:
  - Asserts `ai-knowledge-tree/执行报告-首次运行.md` exists and contains required metadata headers (`最后一次核对时间`, `核对文件数量`, `一级目录`).
  - Asserts initial timestamped changelog `执行报告-变更记录-*.md` exists in project root.
  - Asserts container directory `D:\program` contains no stray project files from `ai-knowledge-tree`.
- **TC-1.2 (R2 - Taxonomy Hierarchy & Schema)**:
  - Verifies `taxonomy.yaml` and/or `taxonomy.json` exist.
  - Verifies presence of 7 Domains, 13 Tech Stacks, and 28 Categories.
  - Validates entry counts mapped in taxonomy aggregate to 489.
- **TC-1.3 (R3 - Harvester 489 Entry Extraction)**:
  - Programmatically audits all 13 project directories, verifying exact matching counts (total 489).
  - Asserts `database/records/` contains 489 entity cards with non-empty `id`, `project`, `title`, `trigger_conditions`, `solutions`.
  - Asserts `database/index.json` contains index entries for all 489 records.
- **TC-1.4 (R4 - CLI Query Tool Invocation)**:
  - Executes `python kb.py query "<keyword>"` via subprocess.
  - Verifies returncode == 0, stdout non-empty, stderr clean.
  - Tests `python kb.py get "<id>"` and `python kb.py list`.
- **TC-1.5 (R5 - Automated Verification Suite Execution)**:
  - Invokes `python verify.py` via subprocess.
  - Asserts returncode == 0 and all verification stages pass.

### 2.2 Tier 2: Boundary & Corner Cases
- **TC-2.1 (Empty Project Invariant)**:
  - Verifies `drawio-bridge` contains 0 entries and does not crash the harvester, index builder, or taxonomy aggregator.
- **TC-2.2 (Adversarial Characters, Control Codes & Escaping)**:
  - Tests pitfalls containing unprintable characters (`\x07` bell, `\x0c` form feed), UTF-8 BOM bytes (`EF BB BF`), and nested markdown asterisks (`**`).
  - Asserts CLI parser does not corrupt, crash, or misinterpret these characters.
- **TC-2.3 (Non-Existent Query Handling)**:
  - Queries `xyznonexistentquery99999`.
  - Asserts exit code 0, polite human/agent-readable message, and token count < 25 tokens.
- **TC-2.4 (Punctuation & Complex Search Strings)**:
  - Queries containing quotes, colons, hyphens, and Chinese punctuation (`"C100: unprintable -> 怎么做"`).
  - Asserts robust query parsing without regex or shell escaping errors.
- **TC-2.5 (100 Token Ceiling Stress Test)**:
  - Runs query battery over top-3 search outputs.
  - Asserts strict compliance: `tokens < 100` across 100% of responses.

### 2.3 Tier 3: Cross-Feature Interactions
- **TC-3.1 (End-to-End Pipeline Coherence)**:
  - Verifies data continuity: `执行报告-已知坑点.md` (Raw) -> `harvest.py` -> `database/records/<id>.json` -> `database/index.json` -> `python kb.py query "..."`.
  - Asserts information fidelity across transformations.
- **TC-3.2 (Taxonomy <-> Database Index Referential Integrity)**:
  - Verifies that every ID referenced in `taxonomy.json` maps to a physical record in `database/records/` and an entry in `database/index.json`.

### 2.4 Tier 4: Real-World AI Agent Workflows
- **TC-4.1 (Keil Compiler Error Diagnostic Workflow)**:
  - Agent queries: `python kb.py query "C100 unprintable"`.
  - Returns pitfall `KEIL-5` with actionable fix (`[System.Text.UTF8Encoding]::new($false)`).
- **TC-4.2 (OCR System Failure Diagnostic Workflow)**:
  - Agent queries: `python kb.py query "OCR"`.
  - Returns top matching OCR pitfalls with actionable solution summaries.
- **TC-4.3 (Interactive Sub-Second Latency)**:
  - Measures wall-clock execution time of CLI query subprocess.
  - Asserts total roundtrip latency < 1.0 second (ensuring fast real-time tool calls for LLM agents).
- **TC-4.4 (Agent Token Budget Conservation)**:
  - Asserts that agent queries consume strictly < 100 tokens, preserving >90% of a 1000-token prompt tool budget.

---

## 3. Token Measurement Specification

Standardized token counting is critical for guaranteeing the < 100 token constraint. Since the CLI operates in a pure Python standard library environment with zero external dependencies, the E2E test suite incorporates a deterministic, conservative token estimation algorithm matching Byte-Pair Encoding (BPE / cl100k / o200k / LLaMA):

```python
def estimate_tokens(text: str) -> int:
    """Conservative token estimator for mixed Chinese/English CLI outputs.
    - CJK characters: 1.5 tokens each on average (UTF-8 3-byte characters)
    - Latin words: ~1 token per 3.5 characters (minimum 1 per word)
    - Symbols, digits, punctuation: ~1 token each
    """
    import re
    if not text:
        return 0
    clean_text = re.sub(r'\x1b\[[0-9;]*m', '', text)
    cjk_matches = re.findall(r'[\u4e00-\u9fff\u3400-\u4dbf\u3000-\u303f\uff00-\uffef]', clean_text)
    cjk_count = len(cjk_matches)
    non_cjk = re.sub(r'[\u4e00-\u9fff\u3400-\u4dbf\u3000-\u303f\uff00-\uffef]', ' ', clean_text)
    words = non_cjk.split()
    non_cjk_tokens = sum(max(1, int(len(w) / 3.5 + 0.5)) for w in words)
    return int(cjk_count * 1.5) + non_cjk_tokens
```

---

## 4. Test Execution Guidelines

### 4.1 Running the E2E Test Suite
Execute the entire test suite from the project root:
```powershell
cd D:\program\ai-knowledge-tree
python -m unittest tests/test_e2e.py -v
```

Or run all discovered tests in the repository:
```powershell
cd D:\program\ai-knowledge-tree
python -m unittest discover -s tests -v
```

### 4.2 Verifying Independent Opaque-Box Execution
Tests run as isolated processes without mocks. Any failure immediately points to a violation of the specifications documented in `PROJECT.md` and `ORIGINAL_REQUEST.md`.
