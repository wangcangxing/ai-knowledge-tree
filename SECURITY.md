# Security Policy

## Local-Only Network Surface
- **MCP Streamable HTTP (`mcp_server.py --http`)**: Binds strictly to `127.0.0.1:8766` by default and does not expose an unauthenticated public listener.
- **Live Dashboard Server (`viz.py --serve`)**: Binds strictly to `127.0.0.1:8765` by default.
- **Offline HTML (`dashboard.html`)**: Self-contained with zero external CDN, font, or telemetry requests (`external_refs == 0`).

## Verifying Release Binaries
`AITree-Portable-SFX.exe` is an unsigned open-source PyInstaller executable; Windows SmartScreen may show an "Unknown publisher" warning on first launch. Always verify the downloaded binary against `SHA256SUMS.txt` attached to each GitHub Release:

```powershell
Get-FileHash .\AITree-Portable-SFX.exe -Algorithm SHA256
```

## Reporting a Vulnerability
Please do **not** open a public issue with exploit details for security vulnerabilities. Open a private GitHub Security Advisory or contact the repository maintainer via GitHub.
