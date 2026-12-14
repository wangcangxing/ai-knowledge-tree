# Test Infrastructure Specification

## 1. Test Principles
- **Zero third-party dependencies**: All tests run with Python's built-in `unittest`.
- **Workspace isolation**: Tests that create, update, or delete pitfall cards run inside temporary directories (`tempfile.TemporaryDirectory`) or `kb.py --root <tmp>` and never touch the workspace database.
- **Contract-first**: Token budgets (`compact_single <= 85`, `compact_multi <= 32`, default query `< 100` tokens), four-way integrity (`records == index == taxonomy == mounts`), MCP protocol compliance, and desktop API safety are verified on every run.

## 2. Test Suites (`tests/`)
- `tests/test_kb.py` — CLI `query`, `get`, `list`, `add`, `delete`, and `--root` isolation.
- `tests/test_harvester.py` — Markdown pitfall parser, continuation-line merging, and alias extraction.
- `tests/test_contracts.py` — Parser, natural sorting, repair rebuild, and token-budget invariants.
- `tests/test_edge_cases.py` — Empty queries, punctuation, case-insensitive IDs, and boundary inputs.
- `tests/test_token_budget.py` — `kbtokens.py` consistency and ceiling enforcement.
- `tests/test_mcp.py` — MCP `stdio` and Streamable HTTP (`127.0.0.1`) tool/protocol contracts.
- `tests/test_desktop.py` — Desktop workbench API, HUD integration, and empty-vault creation.
- `tests/test_viz.py` — Offline HTML dashboard generation and ASCII-safe console output.
- `tests/test_e2e.py` — End-to-end CLI, pipeline, and latency checks.

## 3. Running Tests

```bash
python -m unittest discover -s tests -v
```
