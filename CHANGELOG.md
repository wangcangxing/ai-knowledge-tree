# Changelog

All notable changes to this project will be documented in this file.

## [Unreleased]
### Added
- `kb.py update <ID>` and MCP tool `kb_update` for granular field updates and alias appending (`--add-aliases`).
- `kb.py export` (portable JSON bundle or Markdown) and `kb.py import` (`--on-conflict skip|overwrite|rename`).
- `AGENTS_EN.md` English AI agent integration contract.
- Community & automation files: `CONTRIBUTING.md`, `SECURITY.md`, `CHANGELOG.md`, GitHub Issue/PR templates, and `.github/workflows/release.yml`.

## [1.0.0] - 2026-12-21
### Added
- Initial public release under **PolyForm Noncommercial License 1.0.0** (code-only / zero-data distribution).
- Low-token CLI (`kb.py`) with `< 100` token default output, BM25 fallback search, and `kb.py demo` 10-second initialization.
- Zero-dependency MCP server (`mcp_server.py`) supporting `stdio` and Streamable HTTP (`127.0.0.1:8766/mcp`).
- Offline HTML workbench & force-directed Graph HUD (`viz.py` / `desktop.py`), plus portable Windows SFX executable (`AITree-Portable-SFX.exe`).
- Standard Python packaging (`pyproject.toml`, `requirements-desktop.txt`), bilingual READMEs (`README.md`, `README_EN.md`), and GitHub Actions CI.
