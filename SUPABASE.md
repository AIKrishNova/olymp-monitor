# Supabase Integration  -  olymp-monitor Phase 1

PROXY DATA NOTICE: All prices and indicators originate from the Yahoo Finance
free delayed feed.  They do NOT match Olymp Trade OTC prices.  This notice
appears on every row published to Supabase and must be surfaced in any UI.

---

## Required environment variables

Add the following to `olymp-monitor/.env` (never commit `.env`):

```
SUPABASE_URL=https://your-project-ref.supabase.co
SUPABASE_SERVICE_ROLE_KEY=eyJ...your-service-role-key...
```

After editing `.env`, restrict permissions to your Windows account:

```
icacls olymp-monitor\.env /inheritance:r /grant:r "%USERNAME%:R"
```

The service-role key bypasses Supabase Row Level Security.
It MUST remain on the Windows machine and MUST NEVER be placed in the
mobile application, committed to git, or logged anywhere.

---

## How to apply the SQL migration

The migration file is `supabase/migrations/001_initial_schema.sql`.

**Option A  -  Supabase SQL Editor (recommended for initial setup)**

1. Open your Supabase project → SQL Editor → New query.
2. Paste the full contents of `001_initial_schema.sql`.
3. Click Run.  All tables, indexes, and RLS policies will be created.

**Option B  -  Supabase CLI**

```
supabase login
supabase link --project-ref <your-project-ref>
supabase db push
```

Requires `supabase/config.toml` (not included in Phase 1).

Do NOT apply the migration to a live project with existing data without
reviewing the `IF NOT EXISTS` guards in the script.

---

## How to configure the publisher

In `olymp-monitor/config.json`, add or update the `supabase` section:

```json
"supabase": {
  "enabled": true,
  "publish_snapshots": true
}
```

| Key                  | Type    | Default | Description                                              |
|----------------------|---------|---------|----------------------------------------------------------|
| `enabled`            | boolean | `false` | Master switch.  Set `false` to disable all publishing.  |
| `publish_snapshots`  | boolean | `true`  | Also publish per-candle indicator values to `indicator_snapshots`. Set `false` to publish only signals and heartbeat. |

The `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` environment variables must
also be set for publishing to function.

---

## How to test publishing safely

**Step 1  -  Dry run (no network)**

Keep `"enabled": false` in `config.json`.  Run the monitor normally.
The publisher will not make any network calls.

**Step 2  -  Test with a temporary Supabase project**

1. Create a free Supabase project at supabase.com.
2. Apply `001_initial_schema.sql` via the SQL Editor.
3. Copy the project URL and service-role key (Settings → API).
4. Add them to `olymp-monitor/.env`.
5. Set `"supabase": {"enabled": true}` in `config.json`.
6. Run: `python olymp-monitor/monitor.py --once --offline tests/fixtures/olymp-monitor`
7. Check the Supabase Table Editor for rows in `instruments`, `engine_heartbeat`,
   `indicator_snapshots`, and `signals`.

**Step 3  -  Verify no duplicates**

Run `--once` a second time with the same offline fixture.  Row counts in
`indicator_snapshots` and `signals` must not increase.  Verify with:

```sql
SELECT COUNT(*) FROM indicator_snapshots;
SELECT COUNT(*) FROM signals;
```

Run once, note the counts, run again, counts must be identical.

---

## How to disable the publisher

There are two ways to disable publishing:

**A  -  Config switch (preferred)**

In `olymp-monitor/config.json`:
```json
"supabase": { "enabled": false }
```
The publisher module is still imported but exits immediately.

**B  -  Omit credentials**

Leave `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` blank in `.env`.
The publisher logs a WARNING and exits without making any network calls.

**C  -  Remove the import (nuclear option)**

Remove the `import supabase_publisher` block from `monitor.py`.  Not
recommended; the config switch is cleaner and reversible.

---

## How to verify no duplicate signals are inserted

The `signals` table has `UNIQUE (instrument_id, signal_name, candle_ts)`.
The publisher uses `Prefer: resolution=ignore-duplicates` for signal inserts,
which maps to `INSERT ... ON CONFLICT DO NOTHING`.

To verify manually:

```sql
-- Count rows; run before and after a repeated --once pass.
SELECT instrument_id, signal_name, candle_ts, COUNT(*) AS n
FROM   signals
GROUP  BY instrument_id, signal_name, candle_ts
HAVING COUNT(*) > 1;
-- Must return zero rows.
```

The `indicator_snapshots` table uses `resolution=merge-duplicates` (upsert),
so a repeated pass will update existing rows rather than insert new ones.
Row count will not change.

---

## Tables: who reads and who writes

| Table                 | Publisher writes | Mobile app reads | Notes                                    |
|-----------------------|:----------------:|:----------------:|------------------------------------------|
| `instruments`         | ✓                | ✓ (authenticated)| Upserted on every pass.                  |
| `engine_heartbeat`    | ✓                | ✓ (authenticated)| One row per symbol; always upserted.     |
| `indicator_snapshots` | ✓                | ✓ (authenticated)| One row per (symbol, candle). `publish_snapshots` can disable. |
| `signals`             | ✓                | ✓ (authenticated)| Insert-ignore; no duplicates possible.   |

The publisher uses the **service-role key** (bypasses RLS).
The mobile app uses the **anon key** governed by RLS policies that require
Supabase Auth (`authenticated` role).  No anonymous reads are permitted.

---

## Network and retry behaviour

- Each HTTP call has a 10-second timeout.
- Up to 3 attempts are made with 1 s / 2 s back-off between them.
- Maximum blocking time per publish call: ~37 seconds.
  With the default `poll_seconds: 60`, this leaves at least 23 seconds of
  idle time.  Do not set `poll_seconds` below 60 when publishing is enabled.
- If all attempts fail, an ERROR is logged and the monitoring pass continues.
  Telegram alerts are unaffected.
- Missed publishes (e.g. during an outage) are not queued or replayed.
  The heartbeat will show the last-seen time, allowing the app to detect gaps.
  A file-based queue for offline resilience is planned for a later phase.
