# Contributing to Olymp Monitor

Thank you for your interest in contributing.

## Before you start

- Read the [Security Policy](SECURITY.md) — especially the rules about `.env` and credentials.
- Olymp Monitor is an **alert-only** tool. PRs that add broker API calls, order execution, or automated trading will not be accepted.
- Keep the **PROXY DATA** disclaimer visible on every screen that shows prices or indicators.

## Reporting bugs

Use the [Bug Report template](.github/ISSUE_TEMPLATE/bug_report.md):

1. Click **Issues → New issue → Bug report**.
2. Describe the expected vs. actual behaviour.
3. Include your OS, Python version, and relevant log lines from `logs/monitor.log`.
4. Never paste `.env` contents or API keys.

## Suggesting features

Use the [Feature Request template](.github/ISSUE_TEMPLATE/feature_request.md). Describe the use case, not just the solution.

## Submitting pull requests

1. Fork the repository and create a branch: `git checkout -b feature/my-change`
2. Keep changes focused — one logical change per PR.
3. Test on Windows if the change touches `.ps1` scripts, macOS if it touches `.sh` scripts.
4. Test the Python engine: `python monitor.py --once` should exit cleanly.
5. Test the dashboard: open `http://127.0.0.1:8765/` and verify all 10 screens load.
6. Check that no secrets appear anywhere in the diff: `git diff HEAD`.
7. Open a pull request against `main` with a clear description.

## Code style

- **Python**: stdlib only. No third-party packages in the core engine. PEP 8. Type hints welcome.
- **JavaScript (dashboard)**: inline in `terminal.html`, Babel-transformed JSX. Keep it in one file.
- **PowerShell**: `#Requires -Version 5.1`, `Set-StrictMode -Version Latest`.
- **Shell**: `#!/usr/bin/env bash`, `set -euo pipefail`.
- **Comments**: explain *why*, not *what*. No commented-out code.

## What belongs in which file

| File | Purpose |
|------|---------|
| `monitor.py` | Main engine loop, config loading, orchestration |
| `feed.py` | Yahoo Finance fetcher — no external libs |
| `indicators.py` | RSI, Stochastic, MACD — pure maths, no external libs |
| `alert_conditions.py` | Per-instrument configurable conditions |
| `telegram.py` | Telegram alerter via raw HTTP (no library) |
| `api_server.py` | Lightweight stdlib HTTP server for the dashboard |
| `supabase_publisher.py` | Optional Supabase integration |
| `terminal.html` | Complete single-file web dashboard |

## Running tests

```bash
# Single-pass engine test (requires running engine or offline fixture)
python monitor.py --once

# API health check (while engine is running)
curl http://127.0.0.1:8765/api/health

# Dashboard smoke test
open http://127.0.0.1:8765/   # macOS
start http://127.0.0.1:8765/  # Windows
```

## Licence

By contributing, you agree that your contributions will be licensed under the [MIT License](LICENSE).
