# AGENTS_EN.md — AI Coding Agent Integration Contract

This file is written for **AI coding agents**. Before debugging an unfamiliar build error, environment quirk, or tool failure from scratch, query the knowledge tree first.

- **Token budget**: Default text queries are capped at **< 100 tokens** (`compact_single <= 85`, `compact_multi <= 32`). `--json` and `get --full` are explicit machine-readable APIs exempt from text truncation.
- **Zero core dependencies**: Works out of the box with Python 3.10+ standard library.

---

## 1. Three-Step Workflow

```bash
# 1. Query using the most distinctive error token
python kb.py "error C100"

# 2. Fetch the full card before applying a fix (compact output is truncated)
python kb.py get DEMO-1 --full

# 3. Miss -> solve -> verify -> record back atomically
python kb.py add --title "..." --trigger "..." --action "..." --verify "..." \
                 --tech sample_stack --category general
```

Rule: **If a verified card hits, follow it. If you solve a new reproducible pitfall, write it back.**

---

## 2. CLI Quick Reference

| Goal | Command | Notes |
|---|---|---|
| Quick search | `python kb.py "<keyword>"` | Top-3 compact list (`< 100` tokens) |
| Top-N search | `python kb.py query "BOM" --top 1` | `1`, `2`, or `3` |
| Filter by tech | `python kb.py query "BOM" --tech sample_stack` | Accepts `tech_id`, display name, or project name |
| Filter by domain | `python kb.py query "BOM" --domain general_engineering` | Accepts `domain_id` or display name |
| Fetch full card | `python kb.py get DEMO-1 --full` | Full JSON card |
| Machine-readable | `python kb.py query "BOM" --json` | Single-line JSON (`[]` on miss) |
| List taxonomy | `python kb.py list --categories` | Domains -> tech stacks -> `tech_id/category_id` |
| Granular update | `python kb.py update DEMO-1 --add-aliases "EFBBBF,bom-err"` | Updates fields/aliases & rebuilds compacts |
| Export / Import | `python kb.py export -o bundle.json` / `python kb.py import bundle.json` | Portable JSON bundle or Markdown |
| Delete card | `python kb.py delete DEMO-99` | Atomically removes from records/index/taxonomy |
| Seed demo data | `python kb.py demo` | Idempotently seeds 6 generic `DEMO-1..6` cards |

---

## 3. When to Write Back (`kb.py add` / `kb.py update`)

Record a new card only when **all three** hold:
1. First time encountering this pitfall in the knowledge base.
2. You have a working, verified fix.
3. There is a reproducible verification command or criterion.

If an existing card works but missed a keyword, use `kb.py update <ID> --add-aliases "..."` (or MCP `kb_update`) instead of creating a duplicate card.
