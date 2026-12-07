#!/usr/bin/env python3
"""Supabase publisher for olymp-monitor.

Publishes indicator snapshots, signals, and engine heartbeat to Supabase
via outbound HTTPS only.  Called by monitor.py:run_pass() after signal
evaluation.  Never raises; all errors are caught and logged.

Configuration  (olymp-monitor/config.json):
  "supabase": {
    "enabled": false,           // set true to activate
    "publish_snapshots": true   // false to skip indicator_snapshots rows
  }

Environment variables  (olymp-monitor/.env):
  SUPABASE_URL=https://<project-ref>.supabase.co
  SUPABASE_SERVICE_ROLE_KEY=eyJ...

Security:
  - The service-role key is NEVER written to any log file.
  - Payloads are logged only by table name and row count, not by value.
  - The key MUST remain on the Windows machine and MUST NOT be placed
    in the mobile application.
  - All network errors are caught; they never propagate to the caller.

PROXY DATA NOTICE: All prices and indicators originate from the Yahoo
Finance free delayed feed.  They do NOT match Olymp Trade OTC prices.
Every row published to Supabase carries proxy_notice = PROXY_NOTICE.
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

import indicators as ind

PROXY_NOTICE    = "PROXY DATA - NOT OLYMP TRADE PRICES"
ENGINE_VERSION  = "1.0.0"

_TIMEOUT_S   = 10
_MAX_RETRIES = 3
_BACKOFF     = (1.0, 2.0, 4.0)   # seconds between successive attempts

_ENV_URL = "SUPABASE_URL"
_ENV_KEY = "SUPABASE_SERVICE_ROLE_KEY"


# ---------------------------------------------------------------- credentials

def _load_creds() -> tuple[str | None, str | None]:
    """Return (base_url, service_role_key) or (None, None) if either is absent."""
    url = os.environ.get(_ENV_URL, "").strip().rstrip("/")
    key = os.environ.get(_ENV_KEY, "").strip()
    if not url or not key:
        return None, None
    return url, key


# ---------------------------------------------------------------- HTTP

def _post(url: str, key: str, payload: list | dict,
          prefer: str, logger: logging.Logger) -> bool:
    """POST JSON to a Supabase REST endpoint.  Returns True on success.

    'prefer' must be 'resolution=merge-duplicates' (upsert / overwrite on
    conflict) or 'resolution=ignore-duplicates' (insert; skip on conflict).

    The Authorization header is set but NEVER written to any log output.
    """
    data = json.dumps(payload).encode()

    # Safe name for log messages: table name only, no credentials or secrets
    table = url.split("/rest/v1/")[-1].split("?")[0] if "/rest/v1/" in url else url

    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type":  "application/json",
            "apikey":        key,
            "Authorization": f"Bearer {key}",
            "Prefer":        f"return=minimal,{prefer}",
        },
        method="POST",
    )

    for attempt in range(_MAX_RETRIES):
        try:
            with urllib.request.urlopen(req, timeout=_TIMEOUT_S) as resp:
                if resp.status in (200, 201, 204):
                    logger.debug("supabase: upserted %s (HTTP %d)", table, resp.status)
                    return True
                logger.warning("supabase: unexpected HTTP %d for %s",
                               resp.status, table)
                return False

        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode(errors="replace")[:200]
            except Exception:
                pass
            logger.warning("supabase: HTTP %d on %s  -  %s", exc.code, table, body)
            if exc.code in (400, 403, 404, 422):
                return False   # client error  -  retrying will not help

        except Exception as exc:
            logger.warning("supabase: network error (attempt %d/%d)  -  %s",
                           attempt + 1, _MAX_RETRIES, type(exc).__name__)

        if attempt < _MAX_RETRIES - 1:
            time.sleep(_BACKOFF[attempt])

    logger.error("supabase: gave up after %d attempts on %s", _MAX_RETRIES, table)
    return False


# ---------------------------------------------------------------- timestamp helpers

def _now_iso() -> str:
    return datetime.datetime.now(
        datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts_to_iso(ts: int) -> str:
    return datetime.datetime.fromtimestamp(
        ts, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- per-table helpers

def _upsert_instrument(base: str, key: str, symbol: str,
                       logger: logging.Logger) -> bool:
    """Ensure the instrument row exists; create or update it."""
    url = base + "/rest/v1/instruments?" + urllib.parse.urlencode(
        {"on_conflict": "id"})
    return _post(url, key, [{
        "id":           symbol,
        "display_name": symbol,
        "feed_source":  "yahoo_proxy",
        "proxy_notice": PROXY_NOTICE,
    }], "resolution=merge-duplicates", logger)


def _upsert_heartbeat(base: str, key: str, symbol: str,
                      candles: list, status: str,
                      error_message: str | None,
                      cfg: dict, logger: logging.Logger) -> bool:
    """Update engine heartbeat for this instrument."""
    url = base + "/rest/v1/engine_heartbeat?" + urllib.parse.urlencode(
        {"on_conflict": "instrument_id"})
    last_candle_iso = _ts_to_iso(candles[-1]["t"]) if candles else None
    now = _now_iso()
    return _post(url, key, [{
        "instrument_id":  symbol,
        "last_seen_at":   now,
        "last_candle_ts": last_candle_iso,
        "status":         status,
        "error_message":  error_message,
        "poll_seconds":   cfg.get("poll_seconds", 60),
        "engine_version": ENGINE_VERSION,
        "updated_at":     now,
    }], "resolution=merge-duplicates", logger)


def _upsert_snapshot(base: str, key: str, symbol: str,
                     candle: dict, rsi, stoch, macd,
                     logger: logging.Logger) -> bool:
    """Upsert one indicator_snapshots row for the given completed candle."""
    url = base + "/rest/v1/indicator_snapshots?" + urllib.parse.urlencode(
        {"on_conflict": "instrument_id,candle_ts"})
    return _post(url, key, [{
        "instrument_id": symbol,
        "candle_ts":     _ts_to_iso(candle["t"]),
        "rsi":           round(rsi,      2) if rsi   is not None else None,
        "stoch_k":       round(stoch[0], 2) if stoch is not None else None,
        "stoch_d":       round(stoch[1], 2) if stoch is not None else None,
        "macd_line":     round(macd[0],  8) if macd  is not None else None,
        "macd_signal":   round(macd[1],  8) if macd  is not None else None,
        "macd_hist":     round(macd[2],  8) if macd  is not None else None,
        "proxy_notice":  PROXY_NOTICE,
    }], "resolution=merge-duplicates", logger)


def _insert_signals(base: str, key: str, symbol: str,
                    signals: list, logger: logging.Logger) -> bool:
    """Insert signals with ON CONFLICT DO NOTHING (idempotent)."""
    if not signals:
        return True
    url = base + "/rest/v1/signals?" + urllib.parse.urlencode(
        {"on_conflict": "instrument_id,signal_name,candle_ts"})
    rows = []
    for sig_name, candle_iso, rsi, stoch, macd in signals:
        rows.append({
            "instrument_id": symbol,
            "signal_name":   sig_name,
            "candle_ts":     candle_iso,
            "rsi":           round(rsi,      2) if rsi   is not None else None,
            "stoch_k":       round(stoch[0], 2) if stoch is not None else None,
            "stoch_d":       round(stoch[1], 2) if stoch is not None else None,
            "macd_hist":     round(macd[2],  8) if macd  is not None else None,
            "proxy_notice":  PROXY_NOTICE,
        })
    return _post(url, key, rows, "resolution=ignore-duplicates", logger)


# ---------------------------------------------------------------- indicator recompute

def _latest_indicators(candles: list, cfg: dict) -> tuple:
    """Recompute RSI, Stochastic, and MACD for the latest candle.

    Runs indicators.py independently of monitor.py so signal-generation
    logic is never touched.  Returns (rsi, stoch, macd); each element is
    a float / tuple / None.
    """
    if not candles:
        return None, None, None

    closes = [c["c"] for c in candles]
    highs  = [c["h"] for c in candles]
    lows   = [c["l"] for c in candles]
    idx    = len(candles) - 1

    icfg      = cfg.get("indicators", {})
    rsi_cfg   = icfg.get("rsi",        {})
    stoch_cfg = icfg.get("stochastic", {})
    macd_cfg  = icfg.get("macd",       {})

    rsi = ind.compute_rsi(
        closes, period=rsi_cfg.get("period", 14))[idx] \
        if rsi_cfg.get("enabled", True) else None

    stoch = ind.compute_stochastic(
        highs, lows, closes,
        k_period=stoch_cfg.get("k_period", 14),
        d_period=stoch_cfg.get("d_period", 3))[idx] \
        if stoch_cfg.get("enabled", True) else None

    macd = ind.compute_macd(
        closes,
        fast=macd_cfg.get("fast", 12),
        slow=macd_cfg.get("slow", 26),
        signal_period=macd_cfg.get("signal_period", 9))[idx] \
        if macd_cfg.get("enabled", True) else None

    return rsi, stoch, macd


# ---------------------------------------------------------------- public entry point

def publish(symbol: str, candles: list, signals: list,
            cfg: dict, logger: logging.Logger,
            status: str = "ok",
            error_message: str | None = None) -> None:
    """Publish indicator snapshot, signals, and engine heartbeat to Supabase.

    Never raises.  All network and HTTP errors are caught and logged at
    WARNING/ERROR.  Credentials are never written to any log.

    Args:
        symbol:        Yahoo Finance symbol (e.g. "EURUSD=X")
        candles:       Validated candle list, oldest first.  May be empty
                       when called on a feed error.
        signals:       Output of evaluate_signals()   -   list of tuples
                       (signal_name, candle_iso, rsi, stoch, macd).
                       All detected signals, before Telegram dedup.
        cfg:           Config dict from config.json.
        logger:        Logger instance (olymp-monitor logger).
        status:        "ok" | "feed_error" | "telegram_error".
        error_message: Short safe error class name only.  MUST NOT contain
                       credentials, URLs with tokens, or any secret.
    """
    pub_cfg = cfg.get("supabase", {})
    if not pub_cfg.get("enabled", False):
        return

    base, key = _load_creds()
    if base is None:
        logger.warning(
            "supabase: %s and/or %s not set  -  publishing disabled",
            _ENV_URL, _ENV_KEY)
        return

    # Instrument row must exist before any FK inserts.
    if not _upsert_instrument(base, key, symbol, logger):
        logger.error(
            "supabase: instrument upsert failed for %s  -  skipping pass", symbol)
        return

    # Heartbeat: always publish, even when candles is empty (feed error).
    _upsert_heartbeat(base, key, symbol, candles, status, error_message,
                      cfg, logger)

    if not candles:
        return   # nothing more to publish without candle data

    # Indicator snapshot for the latest completed candle.
    if pub_cfg.get("publish_snapshots", True):
        rsi, stoch, macd = _latest_indicators(candles, cfg)
        ok = _upsert_snapshot(base, key, symbol, candles[-1],
                              rsi, stoch, macd, logger)
        if not ok:
            logger.warning("supabase: snapshot upsert failed for %s %s",
                           symbol, _ts_to_iso(candles[-1]["t"]))

    # Signals: insert-ignore so calling publish twice is a no-op.
    if signals:
        ok = _insert_signals(base, key, symbol, signals, logger)
        if ok:
            logger.info("supabase: published %d signal(s) for %s  [%s]",
                        len(signals), symbol, PROXY_NOTICE)
        else:
            logger.warning("supabase: signals publish failed for %s", symbol)
