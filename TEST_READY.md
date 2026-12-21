# TEST_READY: AI Knowledge Tree Test Suite

## Status: READY & VERIFIED

The unit, contract, MCP, desktop, and E2E test suites use Python standard library `unittest` (zero third-party dependencies).

## How to Execute Tests

```powershell
python -m unittest discover -s tests -v
```

Or run the verification suite:

```powershell
python verify.py
```

All tests that write to a knowledge base operate inside isolated temporary directories (`tempfile.TemporaryDirectory`) and never mutate the repository's working tree.
