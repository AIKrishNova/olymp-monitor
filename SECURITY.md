# Security Policy

## What this project stores

Olymp Monitor is an **alert-only** background service. It never:

- Connects to Olymp Trade or any broker API
- Stores or transmits account credentials
- Executes trades or sends orders
- Stores financial account numbers or personal identifiers

It **does** store:

| File | Location | Contains | In git? |
|------|----------|----------|---------|
| `.env` | project root | Telegram bot token and chat ID | **No** — excluded by `.gitignore` |
| `config.json` | project root | Instrument list, alert thresholds | **No** — excluded by `.gitignore` |
| `logs/monitor.log` | `logs/` | Price feed warnings, signal events | **No** — excluded |
| `state/*.json` | `state/` | Last-processed timestamps | **No** — excluded |

## Credentials in `.env`

The `.env` file holds your Telegram bot token and optionally a Supabase service-role key.

**Rules that must never be broken:**

1. Never commit `.env` to git.
2. Never pass `.env` values as command-line arguments (they appear in process lists).
3. Never log credential values anywhere.
4. The Supabase **service-role key** bypasses Row Level Security — keep it on the Windows/Mac machine only. Never put it in a mobile app or public repo.
5. After creating `.env`, restrict its permissions:
   - **Windows:** `python install_task.py --secure-env`
   - **macOS/Linux:** `chmod 600 .env`

## Responsible disclosure

If you discover a security vulnerability in this project, please report it privately:

1. **Do not** open a public GitHub issue.
2. Email a description of the issue to the repository maintainer (see GitHub profile).
3. Include: affected file(s), reproduction steps, potential impact.
4. Allow reasonable time for a fix before public disclosure.

## Supported versions

| Version | Security fixes |
|---------|---------------|
| Latest (`main`) | Yes |
| Older commits | No — please update |

## What is NOT in scope

- Yahoo Finance data quality or availability
- Telegram's platform security
- Supabase's platform security
- Financial losses from using indicator signals
