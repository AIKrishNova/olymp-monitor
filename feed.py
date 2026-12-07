#!/usr/bin/env python3
"""OHLC candle feed from Yahoo Finance (proxy only) with multi-timeframe support.

PROXY DATA NOTICE: Yahoo Finance prices are a free delayed feed. They do NOT
match Olymp Trade OTC prices. Never use these signals as verified Olymp Trade signals.

Supported timeframes: 1m, 5m, 15m, 30m, 1h, 1d
"""

from __future__ import annotations

import datetime
import json
import os
import time
import urllib.error
import urllib.request

PROXY_NOTICE = "PROXY DATA - NOT OLYMP TRADE PRICES"

UA = "Mozilla/5.0 (compatible; olymp-monitor/1.0 proxy-only; free-delayed-feed)"
PAUSE = 0.5
BACKOFF = 2.0
YAHOO_HOSTS = ("query2.finance.yahoo.com", "query1.finance.yahoo.com")

# Timeframe -> (yahoo_interval, yahoo_range, candle_duration_seconds, default_max_age_minutes)
TIMEFRAMES: dict[str, dict] = {
    "1m":  {"interval": "1m",  "range": "1d",  "candle_secs": 60,    "max_age_mins": 90},
    "5m":  {"interval": "5m",  "range": "5d",  "candle_secs": 300,   "max_age_mins": 2880},
    "15m": {"interval": "15m", "range": "5d",  "candle_secs": 900,   "max_age_mins": 2880},
    "30m": {"interval": "30m", "range": "1mo", "candle_secs": 1800,  "max_age_mins": 7200},
    "1h":  {"interval": "60m", "range": "1mo", "candle_secs": 3600,  "max_age_mins": 44640},
    "1d":  {"interval": "1d",  "range": "3mo", "candle_secs": 86400, "max_age_mins": 129600},
}


class FeedError(Exception):
    pass


# ---------------------------------------------------------------- fetch

def _yahoo_url(host: str, symbol: str, timeframe: str = "1m") -> str:
    tf = TIMEFRAMES.get(timeframe, TIMEFRAMES["1m"])
    return (f"https://{host}/v8/finance/chart/{symbol}"
            f"?interval={tf['interval']}&range={tf['range']}&includePrePost=false")


def _fetch_yahoo(symbol: str, timeframe: str = "1m") -> list:
    """Fetch raw candles from Yahoo Finance. Returns list of raw dicts."""
    last_exc = None
    for attempt, host in enumerate(YAHOO_HOSTS):
        url = _yahoo_url(host, symbol, timeframe)
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = json.loads(resp.read().decode())
                return _parse_yahoo(raw, symbol)
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code == 429:
                time.sleep(BACKOFF)
                continue
            if exc.code >= 500 and attempt == 0:
                time.sleep(BACKOFF)
                continue
            raise FeedError(f"{symbol}: HTTP {exc.code} from {host}") from exc
        except urllib.error.URLError as exc:
            last_exc = exc
            if attempt == 0:
                time.sleep(BACKOFF)
                continue
            raise FeedError(f"{symbol}: network error - {type(exc).__name__}") from exc
    raise FeedError(f"{symbol}: all hosts failed - {type(last_exc).__name__}")


def _parse_yahoo(raw: dict, symbol: str) -> list:
    try:
        result = raw["chart"]["result"][0]
        timestamps = result["timestamp"]
        q = result["indicators"]["quote"][0]
        opens = q["open"]
        highs = q["high"]
        lows = q["low"]
        closes = q["close"]
        volumes = q.get("volume", [None] * len(timestamps))
    except (KeyError, IndexError, TypeError) as exc:
        raise FeedError(f"{symbol}: unexpected Yahoo response shape") from exc

    candles = []
    for i, ts in enumerate(timestamps):
        candles.append({
            "t": int(ts),
            "o": opens[i],
            "h": highs[i],
            "l": lows[i],
            "c": closes[i],
            "v": volumes[i] if volumes[i] is not None else 0,
        })
    return candles


def _load_offline(symbol: str, offline_dir: str, timeframe: str = "1m") -> list:
    """Load candles from an offline fixture file."""
    # Try timeframe-specific file first, fall back to legacy format
    tf_fname = os.path.join(offline_dir, f"yahoo-{symbol}-{timeframe}.json")
    fname = os.path.join(offline_dir, f"yahoo-{symbol}.json")
    path = tf_fname if os.path.isfile(tf_fname) else fname
    if not os.path.isfile(path):
        raise FeedError(f"offline fixture not found: {path}")
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    if isinstance(raw, list):
        return raw
    return _parse_yahoo(raw, symbol)


# ---------------------------------------------------------------- validate

def validate_candles(candles: list, symbol: str = "",
                     max_age_minutes: int = 90,
                     candle_secs: int = 60,
                     logger=None) -> list:
    """Reject stale, duplicate, incomplete, and invalid candles.

    Returns a new list containing only valid, completed candles, oldest first.
    The current open candle (last candle whose close_time > now) is excluded.

    candle_secs: duration of one candle in seconds (60 for 1m, 300 for 5m, etc.)
    """
    now_ts = int(datetime.datetime.now(datetime.timezone.utc).timestamp())
    stale_cutoff = (now_ts - max_age_minutes * 60) if max_age_minutes is not None else None
    complete_cutoff = now_ts - candle_secs

    seen_ts: set = set()
    valid = []
    prev_ts = None

    for c in candles:
        ts = c.get("t")
        o, h, l, cl = c.get("o"), c.get("h"), c.get("l"), c.get("c")

        def _warn(msg):
            if logger:
                logger.warning("candle rejected [%s ts=%s]: %s", symbol, ts, msg)

        if ts is None or not isinstance(ts, (int, float)):
            _warn("missing or non-numeric timestamp")
            continue
        ts = int(ts)

        if stale_cutoff is not None and ts < stale_cutoff:
            _warn("stale (older than max_age_minutes)")
            continue

        if ts > complete_cutoff:
            continue

        if ts in seen_ts:
            _warn("duplicate timestamp")
            continue

        if prev_ts is not None and ts <= prev_ts:
            _warn("non-monotonic timestamp")
            continue

        if any(v is None for v in (o, h, l, cl)):
            _warn("null OHLC value")
            continue

        try:
            o, h, l, cl = float(o), float(h), float(l), float(cl)
        except (TypeError, ValueError):
            _warn("non-numeric OHLC value")
            continue

        if o <= 0 or h <= 0 or l <= 0 or cl <= 0:
            _warn("non-positive price")
            continue

        if h < o or h < cl or l > o or l > cl:
            _warn(f"OHLC relationship violated o={o} h={h} l={l} c={cl}")
            continue

        seen_ts.add(ts)
        prev_ts = ts
        valid.append({"t": ts, "o": o, "h": h, "l": l, "c": cl, "v": float(c.get("v") or 0)})

    return valid


# ---------------------------------------------------------------- last-processed state

def load_last_processed_ts(state_dir: str, symbol: str, timeframe: str = "1m") -> int:
    """Return the Unix timestamp of the last processed candle, or 0."""
    path = _state_path(state_dir, symbol, timeframe)
    if not os.path.isfile(path):
        return 0
    try:
        with open(path, encoding="utf-8") as fh:
            return int(json.load(fh).get("last_processed_ts", 0))
    except (json.JSONDecodeError, ValueError, OSError):
        return 0


def save_last_processed_ts(state_dir: str, symbol: str, ts: int,
                            timeframe: str = "1m") -> None:
    os.makedirs(state_dir, exist_ok=True)
    path = _state_path(state_dir, symbol, timeframe)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"last_processed_ts": ts, "timeframe": timeframe}, fh)


def _state_path(state_dir: str, symbol: str, timeframe: str = "1m") -> str:
    safe_sym = symbol.replace("/", "-").replace("\\", "-").replace("=", "_")
    safe_tf = timeframe.replace("/", "-")
    return os.path.join(state_dir, f"feed-{safe_sym}-{safe_tf}.json")


# ---------------------------------------------------------------- public entry point

def fetch_candles(symbol: str, timeframe: str = "1m",
                  offline_dir: str | None = None,
                  max_age_minutes: int | None = None,
                  logger=None) -> list:
    """Fetch, validate and return completed candles for the given timeframe, oldest first.

    Uses Yahoo Finance (free delayed proxy feed) or an offline fixture.
    Raises FeedError on irrecoverable failure.

    timeframe: one of TIMEFRAMES keys ('1m', '5m', '15m', '30m', '1h', '1d')
    """
    if timeframe not in TIMEFRAMES:
        raise FeedError(
            f"{symbol}: unsupported timeframe '{timeframe}'. "
            f"Supported: {', '.join(TIMEFRAMES)}"
        )

    tf = TIMEFRAMES[timeframe]
    candle_secs = tf["candle_secs"]
    if max_age_minutes is None:
        max_age_minutes = tf["max_age_mins"]

    if logger:
        logger.info("%s [%s]: fetching candles (%s)", symbol, timeframe, PROXY_NOTICE)

    if offline_dir:
        raw = _load_offline(symbol, offline_dir, timeframe)
    else:
        raw = _fetch_yahoo(symbol, timeframe)
        time.sleep(PAUSE)

    return validate_candles(raw, symbol=symbol,
                            max_age_minutes=max_age_minutes,
                            candle_secs=candle_secs,
                            logger=logger)
