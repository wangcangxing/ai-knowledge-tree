# Contributing to AI Knowledge Tree

Thank you for contributing! Please keep these project invariants in mind:

## 1. Zero Personal Data & Sanitization
- Never commit personal workspace paths, local usernames, private project names, or personal `database/` / `taxonomy.*` / `baseline.json` files.
- Keep all test fixtures self-contained inside `tempfile.TemporaryDirectory` or `kb.py --root <tmp>`.

## 2. Core Engineering Constraints
- **Zero third-party core dependencies**: `kb.py`, `harvest.py`, `mcp_server.py`, `repair.py`, `kbtokens.py`, `bm25_search.py`, `viz.py`, and `verify.py` must run on Python 3.10+ standard library alone.
- **Token budget contract**: Default text queries must remain `< 100` tokens (`compact_single <= 85`, `compact_multi <= 32` via `kbtokens.py`).
- **Four-way consistency**: Any write operation must keep `database/records/`, `database/index.json`, `taxonomy.json`, and `taxonomy.yaml` synchronized atomically.

## 3. Running Tests Locally

```bash
python -m unittest discover -s tests -v
```

## 4. License
By contributing, you agree that your contributions will be licensed under the **PolyForm Noncommercial License 1.0.0** ([LICENSE](LICENSE)).
