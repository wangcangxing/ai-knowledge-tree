[中文](README.md) | English

# ai-knowledge-tree

Harvest, classify, and distill cross-project pitfall notes into **ultra-low-token cards** so AI coding agents can look up past fixes in one query before starting work—**never hit the same pitfall twice**.

> Default text query hard cap: **< 100 tokens** (`compact_single <= 85`, `compact_multi <= 32`). Supports CLI, `stdio / Streamable HTTP MCP`, an offline interactive dashboard with **Graph HUD**, and a native Desktop Workbench. **Zero third-party dependencies** for the core engine (pure Python standard library).

---

## Preview

### Desktop Workbench & Dashboard

![Workbench](docs/screenshots/workbench.png)

### Force-Directed Graph View (Graph HUD)

![Graph HUD](docs/screenshots/graph-hud.png)

---

## 1. What Problem It Solves

AI coding agents have a predictable failure mode: when hitting a compiler error, dependency conflict, or build failure, they guess, try, and guess again from scratch—burning context repeatedly on the exact same issue across different projects.

This repository turns "previously solved issues" into a single sub-100-token lookup:

| Without `ai-knowledge-tree` | With `ai-knowledge-tree` |
|---|---|
| Reading source/logs/search results, burning hundreds or thousands of tokens for a guess | `python kb.py "BOM"` → `< 100` tokens for **Trigger + Fix + Verify** |
| Fixing the same bug repeatedly across projects | Cards organized by Domain / Tech Stack / Category for cross-project reuse |
| Lessons scattered in project docs that nobody reads | One index + one offline dashboard shared by humans and agents |

It is not a documentation site; it is a **retrieval layer** compact enough to drop straight into system prompts or tool outputs.

---

## 2. 10-Second Demo Setup & 30-Second Quickstart

Right after cloning, initialize a sample knowledge base (`DEMO-1` to `DEMO-6`) in 10 seconds with `kb.py demo`—no personal data required—and immediately try retrieval, the dashboard, and Graph HUD:

```bash
cd /path/to/ai-knowledge-tree

# Initialize demo data in 10 seconds (writes database/, taxonomy.json/.yaml, and dashboard.html)
python kb.py demo
# Or target a custom directory with --root:
# python kb.py --root ~/.pitfall-tree demo
```

Common CLI query and maintenance commands:

```bash
python kb.py "BOM"                                   # Default query (most common usage)
python kb.py query "OOM" --top 3                     # Explicit result count (1/2/3)
python kb.py query "BOM" --tech sample_stack         # Filter by tech stack ID, name, or source project
python kb.py query "BOM" --domain general_engineering  # Filter by domain
python kb.py query "BOM" --json                      # Single-line machine-readable JSON (exempt from <100 token text cap)
python kb.py get DEMO-1                              # Fetch compact card by ID
python kb.py get DEMO-1 --full                       # Fetch full JSON card by ID
python kb.py list                                    # List domains → tech stacks → counts (--categories shows IDs)
python kb.py update DEMO-1 --add-aliases "EFBBBF"    # Granular field update or alias append
python kb.py export -o bundle.json                   # Export portable JSON bundle (or --format md)
python kb.py import bundle.json --on-conflict skip   # Import & merge (skip / overwrite / rename)
python kb.py delete DEMO-99                          # Atomically delete a card and sync index, taxonomy, and dashboard
```

> See [`AGENTS_EN.md`](AGENTS_EN.md) for the English agent integration contract. When downloading `AITree-Portable-SFX.exe` on Windows, verify its hash against `SHA256SUMS.txt` (see [`SECURITY.md`](SECURITY.md)).

View the visual dashboard (including category browser and force-directed Graph HUD) in either mode:

- **Offline**: Double-click `dashboard.html` in your file manager (self-contained single HTML file, zero external resources).
- **Live**: Run the local server so the page auto-refreshes whenever data changes:

```bash
python viz.py --serve --port 8765
# Open http://127.0.0.1:8765/ in your browser
```

Add a manual card (writes atomically to records + index + taxonomy and regenerates `dashboard.html`):

```bash
python kb.py add --title "xxx error" --trigger "..." --action "..." --verify "..." \
  --tech sample_stack --category general
# --tech requires --category; omitting it prints an error listing valid categories for that tech
```

### MCP Integration (Claude Code / Codex / Cursor / Antigravity)

Includes a zero-dependency MCP server (`mcp_server.py`, supporting both `stdio` and `Streamable HTTP`, exposing 6 tools: `kb_query`, `kb_get`, `kb_list`, `kb_add`, `kb_delete`, `kb_create_category`):

```bash
# stdio mode (recommended, on-demand, no resident port)
python mcp_server.py --root /path/to/ai-knowledge-tree

# Streamable HTTP mode (default endpoint: http://127.0.0.1:8766/mcp)
python mcp_server.py --http --port 8766
```

Full integration guides are in [`examples/`](examples/): [`query-in-agent.md`](examples/query-in-agent.md) walks through an end-to-end agent lookup, [`hook-example.md`](examples/hook-example.md) shows how to wire `kb.py` / `verify.py` into agent loops, pre-commit, and CI, and [`mcp-and-cli.md`](examples/mcp-and-cli.md) provides ready-to-use configs for **Claude Code, Codex, Cursor, and Antigravity**.

---

## 2.5 Cross-Platform Source Setup & Desktop Workbench

### Requirements

- **Python >= 3.10** (macOS / Linux / Windows)
- **Core CLI / MCP / Offline Dashboard / Harvester / Verifier**: **Zero third-party dependencies**—runs out of the box with the Python standard library.
- **Desktop Workbench (optional)**: Uses `pywebview`, `PyQt5`, and `PyQtWebEngine` (plus `pyinstaller` for packaging), defined in [`pyproject.toml`](pyproject.toml) and [`requirements-desktop.txt`](requirements-desktop.txt).

### Running from Source (macOS / Linux / Windows)

```bash
git clone https://github.com/<your-org>/ai-knowledge-tree.git
cd ai-knowledge-tree

# Option A: Run directly with zero dependencies (recommended)
python3 kb.py demo          # macOS / Linux
# python kb.py demo         # Windows

# Option B: Editable install (registers aitree-kb, aitree-mcp, aitree-viz entry points)
pip install -e .

# Option C: Editable install with Desktop Workbench dependencies
pip install -e ".[desktop]"
# Or install directly from the desktop requirements file:
# pip install -r requirements-desktop.txt
```

> **Windows note**: If multiple Python installations or MSYS2 exist on your `PATH`, ensure `python` points to Python 3.10+ (or use `py -3`). On Windows, the desktop workbench prefers Edge WebView2; on macOS / Linux it uses `pywebview` + QtWebEngine, falling back to the system browser if unavailable.

### Desktop Workbench & Packaging (Zero Bundled Data)

```bash
python desktop.py              # Launch Desktop Workbench
python desktop.py --selftest   # Headless self-test
python packaging/build_desktop.py
```

Build outputs go to `release/`: portable directory bundle, single-file executable, portable zip, and the `packaging/AITree.iss` Inno Setup script.

Key design guarantee: **the packaged desktop app contains code only—zero knowledge-base data**. On first launch it initializes an empty database at `~/.pitfall-tree/`, supporting custom categories, full CRUD, card previews, interactive Graph HUD, one-click copy of fix/verify commands, and personal `dashboard.html` generation. The build script enforces a zero-data-leakage gate.

---

## 3. Output Format

Sample output of `python kb.py "BOM"`:

```text
[DEMO-1] UTF-8 BOM in source files
触发: Compiler treats the 3-byte BOM as unprintable characters
解法: Always write source files without BOM
验证: Check that the first 3 bytes are not EF BB BF
```

Fixed 4-line structure: `[ID] Title` / `Trigger` / `Fix` / `Verify`. Each section is truncated to stay within the token budget; **full untruncated fields live in `database/records/DEMO-1.json`** (`trigger_conditions` / `solutions` / `verification_commands`).

Each card stores two compressed forms:

| Field | Use Case | Budget | Format |
|---|---|---|---|
| `compact_single` | Single hit, `kb.py get`, or 1 search match | ≤ 85 tokens | 4 lines including full Verify step |
| `compact_multi` | List item for multi-hit results | ≤ 32 tokens | 1 line `[ID] Title: First fix sentence` |

Multi-hit list output:

```text
1. [DEMO-13] VRAM OOM triage: Lower batch size first
2. [DEMO-21] Shared VRAM threshold: Watch actual usage ceiling
3. [DEMO-12] Frame sampling memory cap: Limit concurrent decoders
```

---

## 4. Data Pipeline & Multi-Project Harvesting

```text
<workspace>/<project>/执行报告-已知坑点.md
        │  python harvest.py (parse → classify → compress, non-destructive rebuild)
        ├──> database/records/<ID>.json     Full card JSON
        ├──> database/index.json            Search index (ID → compact entry)
        └──> taxonomy.json ──derived──> taxonomy.yaml
                     │
                     └── python viz.py (read-only over records/index/taxonomy)
                                   │
                                   └──> dashboard.html
```

Source entries follow `- **<N> <Title>**: <Trigger> → **怎么做**：<Action>`.

### Multi-Project Configuration (`local_projects.example.json`)

The repository includes [`local_projects.example.json`](local_projects.example.json) as a template. To harvest pitfall logs from your own local projects, copy it to `local_projects.json` (git-ignored) and customize your project paths, ID prefixes, and default category mappings:

```bash
cp local_projects.example.json local_projects.json   # macOS / Linux
# copy local_projects.example.json local_projects.json  # Windows
```

`harvest.py` loads `local_projects.json` if present, or falls back to `harvest.py :: PROJECT_CONFIGS`.

Note that total DB entries ≠ source entries: manual cards added via `kb.py add` and preserved cards exist only in the database, so a difference between the two counts is expected.

### Non-Destructive `harvest.py` Rebuilds

`harvest.py` performs a **non-destructive rebuild**:

1. Only records parsed from current source files are overwritten; existing records not found in sources are marked `preserved` and **kept intact**.
2. `taxonomy.json` is rebuilt incrementally from its existing state: newly parsed cards are mounted first, then `preserved` cards are re-mounted using their anchors or previous positions.
3. `database/index.json` is rebuilt from all records; `expected_count` mismatches emit a `WARN` unless `--strict` is passed.
4. Before writing, ID uniqueness and 4-way counts are verified; JSON files are replaced atomically via temp file + `os.replace`.

Recommended rebuild sequence:

```bash
python harvest.py
python repair.py --apply    # Reconcile mounts + sync metadata + re-derive taxonomy.yaml
python viz.py               # Regenerate dashboard.html
python verify.py            # All 6 verification stages must pass
```

To add a single card without re-harvesting, use `kb.py add`. Use `python harvest.py --check` for a read-only diff between source files and the database.

---

## 5. Repository Structure

| Path | Responsibility |
|---|---|
| `harvest.py` | Harvester: parses configured source markdown files → classifies → compresses → writes records, index, `taxonomy.json`, and `taxonomy.yaml` |
| `kb.py` | CLI: `demo` / `query` / `get` / `list [--categories]` / `add` / `delete` / `mount`; atomic writes + auto-regenerates dashboard |
| `mcp_server.py` | Zero-dependency MCP server supporting `stdio` and `Streamable HTTP` with 6 tools |
| `verify.py` | 6-stage verifier: source parse regression, 4-way consistency, compact budgets, query accuracy, strict token cap, workspace isolation |
| `viz.py` | Dashboard generator: exports self-contained `dashboard.html` (with Graph HUD); `--serve` starts a live auto-reloading local server |
| `repair.py` | Data repair: orphans, ghosts, duplicate mounts, metadata drift, count mismatches; dry-run by default (`--apply` to write, `--regen-compacts` to re-compress) |
| `kbtokens.py` | Single source of truth for token counting & binary-search truncation (strict / conservative modes) |
| `dev.py` | Unified dev runner: `python dev.py <test\|verify\|dashboard\|repair\|selftest\|all>` |
| `desktop.py` | Desktop Workbench: empty-DB init, custom categories, full CRUD, card viewer, copy buttons, personal dashboard |
| `pyproject.toml` | PEP 621 metadata, optional `[desktop]` extras, and `aitree-*` CLI entry points |
| `requirements-desktop.txt` | Optional dependency list for running and packaging the Desktop Workbench |
| `local_projects.example.json` | Template for local multi-project harvesting (copy to `local_projects.json`) |
| `packaging/` | Desktop build scripts and Inno Setup installer script (outputs to git-ignored `release/`) |
| `taxonomy.json` | Authoritative category tree: Domain → Tech Stack → Category → mounted IDs (`total_entries`) |
| `taxonomy.yaml` | Derived human-readable mirror of `taxonomy.json` (do not edit manually) |
| `database/index.json` | Search index: `ID → 12-field compact entry` loaded into memory at startup |
| `database/records/<ID>.json` | Full pitfall card: 20 fields including `raw` source text |
| `dashboard.html` | `viz.py` output: inline CSS/JS/data, zero external assets |
| `baseline.json` | Regression baseline (`python verify.py --update-baseline` to rebuild) |
| `tests/` | Unit & E2E tests: harvester, kb ranking/add, demo seeding, token budgets, viz |
| `docs/screenshots/` | README preview screenshots (`workbench.png`, `graph-hud.png`) |
| `执行报告-*.md` | Local-only engineering logs & pitfall notes (git-ignored) |
| `_archive/` | Local historical backups (git-ignored) |

---

## 6. Verification & Tests

```bash
python verify.py                     # Run all 6 stages
python verify.py --stage 2           # Run a single stage
python verify.py --update-baseline   # Rebuild baseline.json after adding source entries
python dev.py all                    # verify → unit tests → desktop selftest
```

| Stage | What It Checks | Typical Cause of Failure |
|---|---|---|
| 1. Source parse regression | Re-parses source files and compares counts against `baseline.json` | Source files changed (update baseline) or parser regression |
| 2. 4-way consistency | `records` count == `index` keys == `taxonomy` mounts == `total_entries`; no orphans/ghosts/duplicates; metadata matches mount | Partial write; run `repair.py --apply` |
| 3. Compact budget | Every `compact_single` ≤ 85 and `compact_multi` ≤ 32 (conservative mode) | Compression rule or oversized entry |
| 4. Query accuracy | Canonical queries hit expected IDs or keywords | Index, alias, or ranking regression |
| 5. Token cap | Batch queries measured in **strict mode** must be `< 100` tokens | Truncation guard broken |
| 6. Workspace isolation | Parent container directory has no stray artifacts | Script wrote outside repo root |

---

## 7. Design Constraints

- **Zero third-party core dependencies**: Standard library only so it works on air-gapped or minimal Python environments. `tiktoken` is purely an optional accelerator.
- **Single-file offline HTML**: `dashboard.html` inlines all CSS, JS, and data (`window.KB_DATA`) with zero CDN or external links (`external_refs == 0` enforced by `viz.py`).
- **Token budget as a contract**: Text output is hard-capped (`compact_single <= 85`, `compact_multi <= 32`, query output `< 100`). `--json` and `get --full` are explicit structured APIs exempt from the text cap.
- **No hardcoded expected counts**: `baseline.json` tracks source regression while DB checks enforce 4-way consistency without fixed ceilings.
- **Non-destructive defaults**: `repair.py` defaults to dry-run; `viz.py` is read-only; `harvest.py` preserves non-source records and uses atomic `os.replace` writes.

---

## 8. License

Licensed under the **[PolyForm Noncommercial License 1.0.0](LICENSE)** (noncommercial use only).

> Card counts grow with your projects—check `python verify.py` for live counts.
