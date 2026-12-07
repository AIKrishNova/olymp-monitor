#!/usr/bin/env python3
"""Stage D3: structured market snapshot creation and validation.

Builds a compact, bounded, validated snapshot of what the Python engine already
knows about one instrument + timeframe, for later (D4+) use as AI context.

Rules enforced here:
  - Uses only data handed in by the Python engine (validated candles, indicator
    values computed by indicators.py, signals/conditions from monitor.py and
    alert_conditions.py). Nothing is fetched, estimated, interpolated or invented.
    Missing indicator values stay null and are listed as unavailable.
  - Stale, missing, malformed or invalid data -> snapshot rejected.
  - Data source is explicit: "proxy", "sample" or "official". Proxy data is
    always labelled as NOT Olymp Trade prices.
  - Unsupported instruments (config "unsupported_instruments") are never snapshotted.
  - No API keys, tokens, credentials, cookies or account data: the snapshot is
    built from an allow-list of fields and then scanned for secret-like content.
  - Independent from claude_analyst.py: this module never imports or calls it.
  - Python is authoritative: "python_signal_eligible" comes only from the
    engine's own signals; nothing in the snapshot can grant eligibility.
  - build_snapshot() never raises. Failures return a structured result so the
    monitoring loop is never interrupted.

Python standard library only.
"""

from __future__ import annotations

import datetime
import json
import logging
import math
import re
from typing import Any, Iterable, Optional

import feed as _fd

SCHEMA_VERSION = "d3.1"
SIGNAL_AUTHORITY = "python_engine"

DATA_SOURCES = {
    "proxy": "PROXY DATA - Yahoo Finance delayed feed. NOT Olymp Trade prices.",
    "sample": "SAMPLE DATA - offline fixture / simulation. NOT live market data.",
    "official": "OFFICIAL DATA - provider confirmed by configuration.",
}

_DEFAULTS = {
    "max_candles": 20,          # OHLC rows included in the summary
    "max_chars": 3500,          # serialized JSON ceiling (~875 tokens at chars/4)
    "future_skew_seconds": 60,  # tolerated clock skew for candle close times
}
_HARD_MAX_CANDLES = 50
_HARD_MAX_CHARS = 8000
_MAX_TEXT = 120
_MAX_CONDITIONS = 25

_SYMBOL_RE = re.compile(r"^[A-Za-z0-9=^._\-]{1,24}$")
_NAME_RE = re.compile(r"[^A-Za-z0-9 _.\-:/=<>()%,+]")

# Key fragments that must never appear in a snapshot (case-insensitive).
_FORBIDDEN_KEY_PARTS = (
    "key", "token", "secret", "password", "passwd", "cookie", "credential",
    "authorization", "oauth", "session", "account", "chat_id", "email", "balance",
)
# Value patterns that look like secrets.
_SECRET_VALUE_RES = (
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"),                 # Anthropic key
    re.compile(r"\b\d{6,12}:[A-Za-z0-9_\-]{30,}\b"),          # Telegram bot token
    re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),  # JWT / Supabase key
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{10,}"),
    re.compile(r"[A-Za-z0-9+/_\-]{48,}"),                     # long opaque blob
)


class SnapshotError(ValueError):
    """Validation failure with a machine-readable code."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


# ---------------------------------------------------------------- small helpers

def _merge_cfg(cfg: dict) -> dict:
    user = cfg.get("market_snapshot", {}) if isinstance(cfg, dict) else {}
    merged = {**_DEFAULTS, **(user if isinstance(user, dict) else {})}
    try:
        merged["max_candles"] = max(1, min(int(merged["max_candles"]), _HARD_MAX_CANDLES))
        merged["max_chars"] = max(500, min(int(merged["max_chars"]), _HARD_MAX_CHARS))
        merged["future_skew_seconds"] = max(0, int(merged["future_skew_seconds"]))
    except (TypeError, ValueError):
        raise SnapshotError("invalid_config", "market_snapshot values must be integers")
    return merged


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _r(v: float, nd: int = 6) -> float:
    """Round for compactness. Pure formatting; no value is created."""
    return float(f"{v:.{nd}g}") if abs(v) >= 1 else round(v, nd + 2)


def _iso(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def _clean_text(s: Any) -> str:
    text = _NAME_RE.sub("", str(s))[:_MAX_TEXT]
    return text.strip()


def _unsupported_symbols(cfg: dict) -> set:
    out = set()
    for entry in cfg.get("unsupported_instruments", []) or []:
        if isinstance(entry, dict) and entry.get("symbol"):
            out.add(str(entry["symbol"]).upper())
        elif isinstance(entry, str):
            out.add(entry.upper())
    return out


# ---------------------------------------------------------------- validators

def _validate_identity(symbol: Any, timeframe: Any, data_source: Any, cfg: dict) -> None:
    if not isinstance(symbol, str) or not _SYMBOL_RE.match(symbol):
        raise SnapshotError("invalid_symbol")
    if symbol.upper() in _unsupported_symbols(cfg):
        raise SnapshotError("unsupported_instrument", symbol)
    if timeframe not in _fd.TIMEFRAMES:
        raise SnapshotError("invalid_timeframe", str(timeframe)[:16])
    if data_source not in DATA_SOURCES:
        raise SnapshotError("invalid_data_source", str(data_source)[:16])


def _validate_candles(candles: Any, timeframe: str, cfg: dict, now_ts: float,
                      skew: int) -> list:
    if not isinstance(candles, list) or not candles:
        raise SnapshotError("missing_candles")

    warmup = cfg.get("warmup_candles", 100)
    if not isinstance(warmup, int) or warmup < 1:
        warmup = 100
    if len(candles) < warmup:
        raise SnapshotError("insufficient_candles", f"{len(candles)}<{warmup}")

    candle_secs = _fd.TIMEFRAMES[timeframe]["candle_secs"]
    prev_t = None
    for i, c in enumerate(candles):
        if not isinstance(c, dict):
            raise SnapshotError("malformed_candle", f"index {i}")
        t = c.get("t")
        if not isinstance(t, int) or isinstance(t, bool) or t <= 0:
            raise SnapshotError("malformed_candle", f"index {i} timestamp")
        o, h, l, cl = (c.get(k) for k in ("o", "h", "l", "c"))
        if not all(_is_num(v) for v in (o, h, l, cl)):
            raise SnapshotError("malformed_candle", f"index {i} OHLC")
        if min(o, h, l, cl) <= 0:
            raise SnapshotError("invalid_candle", f"index {i} non-positive price")
        if h < max(o, cl) or l > min(o, cl):
            raise SnapshotError("invalid_candle", f"index {i} OHLC relationship")
        v = c.get("v", 0)
        if v is not None and not (_is_num(v) and v >= 0):
            raise SnapshotError("malformed_candle", f"index {i} volume")
        if prev_t is not None and t <= prev_t:
            raise SnapshotError("invalid_candle", f"index {i} non-monotonic timestamp")
        if t + candle_secs > now_ts + skew:
            raise SnapshotError("incomplete_candle", f"index {i} not yet closed")
        prev_t = t
    return candles


def _freshness(candles: list, timeframe: str, cfg: dict, now_ts: float) -> dict:
    tf = _fd.TIMEFRAMES[timeframe]
    max_age_min = cfg.get("max_candle_age_minutes")
    if not _is_num(max_age_min) or max_age_min <= 0:
        max_age_min = tf["max_age_mins"]
    last_t = candles[-1]["t"]
    close_ts = last_t + tf["candle_secs"]
    age = max(0, int(now_ts - close_ts))
    if age > max_age_min * 60:
        raise SnapshotError("stale_data", f"last candle closed {age}s ago")
    return {
        "last_candle_open": _iso(last_t),
        "last_candle_close": _iso(close_ts),
        "age_seconds": age,
        "max_age_seconds": int(max_age_min * 60),
        "status": "fresh",
    }


def _ohlc_summary(candles: list, max_rows: int) -> dict:
    window = candles[-max_rows:]
    first_o = window[0]["o"]
    last_c = window[-1]["c"]
    return {
        "candles_available": len(candles),
        "candles_included": len(window),
        "window_start": _iso(window[0]["t"]),
        "window_end": _iso(window[-1]["t"]),
        "window_open": _r(first_o),
        "window_high": _r(max(c["h"] for c in window)),
        "window_low": _r(min(c["l"] for c in window)),
        "last_close": _r(last_c),
        "window_change_pct": round((last_c - first_o) / first_o * 100, 4),
        # rows: [unix_ts, open, high, low, close]  (volume omitted: unreliable on FX proxy)
        "rows": [[c["t"], _r(c["o"]), _r(c["h"]), _r(c["l"]), _r(c["c"])] for c in window],
    }


def _check_range(name: str, v: Any, lo: Optional[float] = None,
                 hi: Optional[float] = None) -> Optional[float]:
    if v is None:
        return None
    if not _is_num(v):
        raise SnapshotError("malformed_indicator", name)
    if (lo is not None and v < lo) or (hi is not None and v > hi):
        raise SnapshotError("invalid_indicator", f"{name} out of range")
    return _r(float(v))


def _tuple(name: str, v: Any, n: int, lo=None, hi=None) -> Optional[list]:
    if v is None:
        return None
    if not isinstance(v, (list, tuple)) or len(v) != n:
        raise SnapshotError("malformed_indicator", name)
    return [_check_range(name, x, lo, hi) if x is not None else
            _raise(name) for x in v]


def _raise(name: str):
    raise SnapshotError("malformed_indicator", f"{name} partial value")


_CORE = ("rsi", "stochastic", "macd")


def _validate_indicators(indicators: Any, cfg: dict) -> tuple[dict, list]:
    if not isinstance(indicators, dict):
        raise SnapshotError("missing_indicators")
    icfg = cfg.get("indicators", {}) or {}
    out: dict = {}

    out["rsi"] = _check_range("rsi", indicators.get("rsi"), 0, 100)
    st = _tuple("stochastic", indicators.get("stochastic"), 2, 0, 100)
    out["stochastic"] = {"k": st[0], "d": st[1]} if st else None
    m = _tuple("macd", indicators.get("macd"), 3)
    out["macd"] = {"line": m[0], "signal": m[1], "histogram": m[2]} if m else None

    for fam in ("ema", "sma"):
        raw = indicators.get(fam)
        if raw is None:
            continue
        if not isinstance(raw, dict):
            raise SnapshotError("malformed_indicator", fam)
        vals = {}
        for p, v in raw.items():
            if not (isinstance(p, int) or (isinstance(p, str) and p.isdigit())):
                raise SnapshotError("malformed_indicator", f"{fam} period")
            vals[str(int(p))] = _check_range(f"{fam}{p}", v, 0)
        out[fam] = vals
    b = _tuple("bollinger", indicators.get("bollinger"), 3)
    if b is not None:
        if not (b[0] >= b[1] >= b[2]):
            raise SnapshotError("invalid_indicator", "bollinger band order")
        out["bollinger"] = {"upper": b[0], "middle": b[1], "lower": b[2]}
    if indicators.get("atr") is not None:
        out["atr"] = _check_range("atr", indicators.get("atr"), 0)
    stv = indicators.get("supertrend")
    if stv is not None:
        if (not isinstance(stv, (list, tuple)) or len(stv) != 2
                or stv[0] not in (1, -1, "bullish", "bearish")):
            raise SnapshotError("malformed_indicator", "supertrend")
        d = stv[0] if isinstance(stv[0], str) else ("bullish" if stv[0] == 1 else "bearish")
        out["supertrend"] = {"direction": d, "line": _check_range("supertrend", stv[1])}
    if indicators.get("parabolic_sar") is not None:
        out["parabolic_sar"] = _check_range("parabolic_sar", indicators["parabolic_sar"], 0)

    enabled_core = [n for n in _CORE if (icfg.get(n, {}) or {}).get("enabled", True)]
    unavailable = [n for n in enabled_core if out.get(n) is None]
    if enabled_core and len(unavailable) == len(enabled_core):
        raise SnapshotError("missing_indicators", "no enabled core indicator has a value")
    return out, unavailable


def _signals_and_conditions(signals: Any, conditions_failed: Any) -> tuple[list, list]:
    if signals is None:
        signals = []
    if conditions_failed is None:
        conditions_failed = []
    if not isinstance(signals, (list, tuple)) or not isinstance(conditions_failed, (list, tuple)):
        raise SnapshotError("malformed_conditions")
    passed = []
    for s in signals:
        name = s[0] if isinstance(s, (list, tuple)) and s else s
        if not isinstance(name, str) or not name:
            raise SnapshotError("malformed_conditions", "signal name")
        passed.append(_clean_text(name))
    failed = []
    for f in conditions_failed:
        if not isinstance(f, (list, tuple)) or len(f) != 2:
            raise SnapshotError("malformed_conditions", "failed entry")
        failed.append({"name": _clean_text(f[0]), "reason": _clean_text(f[1])})
    return sorted(set(passed))[:_MAX_CONDITIONS], failed[:_MAX_CONDITIONS]


# ---------------------------------------------------------------- security scan

def _iter_items(obj: Any, path: str = "") -> Iterable[tuple[str, Any]]:
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield f"{path}.{k}", k
            yield from _iter_items(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            yield from _iter_items(v, f"{path}[{i}]")
    else:
        yield path, obj


def find_sensitive_content(snapshot: Any) -> list:
    """Return paths whose key or value looks like a credential/account field."""
    hits = []
    if isinstance(snapshot, dict):
        stack = [("", snapshot)]
        while stack:
            p, d = stack.pop()
            if isinstance(d, dict):
                for k, v in d.items():
                    kl = str(k).lower()
                    if any(part in kl for part in _FORBIDDEN_KEY_PARTS):
                        hits.append(f"{p}.{k}")
                    stack.append((f"{p}.{k}", v))
            elif isinstance(d, list):
                for i, v in enumerate(d):
                    stack.append((f"{p}[{i}]", v))
    for path, val in _iter_items(snapshot):
        if isinstance(val, str) and any(r.search(val) for r in _SECRET_VALUE_RES):
            hits.append(path)
    return hits


# ---------------------------------------------------------------- public API

def build_snapshot(
    symbol: str,
    timeframe: str,
    candles: list,
    indicators: dict,
    cfg: dict,
    *,
    data_source: str,
    signals: Optional[list] = None,
    conditions_failed: Optional[list] = None,
    now: Optional[float] = None,
    logger: Optional[logging.Logger] = None,
) -> dict:
    """Build and validate a market snapshot. Never raises.

    Returns {"ok": bool, "status": "ok"|"rejected"|"unsupported"|"error",
             "errors": [code, ...], "snapshot": dict|None}
    """
    try:
        snap = _build(symbol, timeframe, candles, indicators, cfg or {},
                      data_source, signals, conditions_failed, now)
        return {"ok": True, "status": "ok", "errors": [], "snapshot": snap}
    except SnapshotError as exc:
        status = "unsupported" if exc.code == "unsupported_instrument" else "rejected"
        if logger:
            logger.info("market-snapshot: %s [%s] %s (%s)",
                        symbol if isinstance(symbol, str) and _SYMBOL_RE.match(symbol) else "?",
                        timeframe if timeframe in _fd.TIMEFRAMES else "?",
                        status, exc.code)
        return {"ok": False, "status": status, "errors": [exc.code], "snapshot": None}
    except Exception as exc:  # safety net: monitoring must continue
        if logger:
            logger.warning("market-snapshot: internal error %s; monitoring unaffected",
                           type(exc).__name__)
        return {"ok": False, "status": "error", "errors": ["internal_error"], "snapshot": None}


def _build(symbol, timeframe, candles, indicators, cfg, data_source,
           signals, conditions_failed, now) -> dict:
    scfg = _merge_cfg(cfg)
    now_ts = float(now) if _is_num(now) else datetime.datetime.now(
        datetime.timezone.utc).timestamp()

    _validate_identity(symbol, timeframe, data_source, cfg)
    _validate_candles(candles, timeframe, cfg, now_ts, scfg["future_skew_seconds"])
    fresh = _freshness(candles, timeframe, cfg, now_ts)
    ind_vals, unavailable = _validate_indicators(indicators, cfg)
    passed, failed = _signals_and_conditions(signals, conditions_failed)

    snapshot = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": _iso(now_ts),
        "instrument": symbol,
        "timeframe": timeframe,
        "data_source": {
            "type": data_source,
            "is_official": data_source == "official",
            "notice": DATA_SOURCES[data_source],
        },
        "freshness": fresh,
        "ohlc": _ohlc_summary(candles, scfg["max_candles"]),
        "indicators": ind_vals,
        "indicators_unavailable": unavailable,
        "conditions": {"passed": passed, "failed": failed},
        "python_signal": {
            "authority": SIGNAL_AUTHORITY,
            "eligible": bool(passed),
            "signals": passed,
        },
    }
    validate_snapshot(snapshot, cfg, now=now_ts)
    return snapshot


def validate_snapshot(snapshot: Any, cfg: Optional[dict] = None,
                      now: Optional[float] = None) -> None:
    """Re-validate a finished snapshot (e.g. before any later AI use).

    Raises SnapshotError on any problem.
    """
    cfg = cfg or {}
    scfg = _merge_cfg(cfg)
    required = {"schema_version", "generated_at", "instrument", "timeframe",
                "data_source", "freshness", "ohlc", "indicators",
                "indicators_unavailable", "conditions", "python_signal"}
    if not isinstance(snapshot, dict):
        raise SnapshotError("malformed_snapshot")
    extra = set(snapshot) - required
    missing = required - set(snapshot)
    if missing or extra:
        raise SnapshotError("malformed_snapshot", "unexpected or missing fields")
    if snapshot["schema_version"] != SCHEMA_VERSION:
        raise SnapshotError("malformed_snapshot", "schema version")
    _validate_identity(snapshot["instrument"], snapshot["timeframe"],
                       (snapshot["data_source"] or {}).get("type"), cfg)
    ds = snapshot["data_source"]
    if ds.get("is_official") is not (ds["type"] == "official") or \
            ds.get("notice") != DATA_SOURCES[ds["type"]]:
        raise SnapshotError("invalid_data_source", "label mismatch")
    ps = snapshot["python_signal"]
    if (not isinstance(ps, dict) or ps.get("authority") != SIGNAL_AUTHORITY
            or ps.get("eligible") is not bool(ps.get("signals"))
            or ps.get("signals") != snapshot["conditions"].get("passed")):
        raise SnapshotError("invalid_signal_authority")
    if now is not None:
        fr = snapshot["freshness"]
        close_ts = datetime.datetime.strptime(
            fr["last_candle_close"], "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=datetime.timezone.utc).timestamp()
        if now - close_ts > fr["max_age_seconds"]:
            raise SnapshotError("stale_data")
    hits = find_sensitive_content(snapshot)
    if hits:
        raise SnapshotError("sensitive_content", f"{len(hits)} field(s)")
    if len(snapshot_to_json(snapshot)) > scfg["max_chars"]:
        raise SnapshotError("snapshot_too_large")


def snapshot_to_json(snapshot: dict) -> str:
    """Deterministic compact serialization (what a later stage would send)."""
    return json.dumps(snapshot, separators=(",", ":"), sort_keys=True,
                      allow_nan=False, ensure_ascii=True)


def data_source_for(cfg: dict, offline: bool = False, simulate: bool = False) -> str:
    """Map engine run mode to a data-source label. Never upgrades to official."""
    if offline or simulate:
        return "sample"
    if (cfg or {}).get("feed", "yahoo") == "yahoo":
        return "proxy"
    # Any other feed is only official when explicitly confirmed in config.
    conf = (cfg or {}).get("market_snapshot", {}) or {}
    return "official" if conf.get("official_feed_confirmed") is True else "proxy"


def collect_indicators(candles: list, cfg: dict) -> dict:
    """Read the latest indicator values from indicators.py for validated candles.

    Calls the existing engine functions with the same config parameters that
    monitor.py uses. Does not alter any calculation. Disabled indicators are
    omitted (core ones set to None) - never estimated.
    """
    import indicators as ind

    if not candles:
        return {"rsi": None, "stochastic": None, "macd": None}
    closes = [c["c"] for c in candles]
    highs = [c["h"] for c in candles]
    lows = [c["l"] for c in candles]
    i = len(candles) - 1
    ic = (cfg or {}).get("indicators", {}) or {}
    g = lambda n: ic.get(n, {}) or {}
    out: dict = {}
    out["rsi"] = (ind.compute_rsi(closes, period=g("rsi").get("period", 14))[i]
                  if g("rsi").get("enabled", True) else None)
    s = g("stochastic")
    out["stochastic"] = (ind.compute_stochastic(highs, lows, closes,
                                                k_period=s.get("k_period", 14),
                                                d_period=s.get("d_period", 3))[i]
                         if s.get("enabled", True) else None)
    m = g("macd")
    out["macd"] = (ind.compute_macd(closes, fast=m.get("fast", 12), slow=m.get("slow", 26),
                                    signal_period=m.get("signal_period", 9))[i]
                   if m.get("enabled", True) else None)
    if g("ema").get("enabled", False):
        out["ema"] = {p: ind.compute_ema(closes, period=p)[i]
                      for p in g("ema").get("periods", [9, 21, 50, 200])}
    if g("sma").get("enabled", False):
        out["sma"] = {p: ind.compute_sma(closes, period=p)[i]
                      for p in g("sma").get("periods", [20, 50, 200])}
    b = g("bollinger")
    if b.get("enabled", False):
        out["bollinger"] = ind.compute_bollinger(closes, period=b.get("period", 20),
                                                 std_devs=b.get("std_devs", 2.0))[i]
    a = g("atr")
    if a.get("enabled", False):
        out["atr"] = ind.compute_atr(highs, lows, closes, period=a.get("period", 14))[i]
    st = g("supertrend")
    if st.get("enabled", False):
        out["supertrend"] = ind.compute_supertrend(highs, lows, closes,
                                                   atr_period=st.get("atr_period", 10),
                                                   multiplier=st.get("multiplier", 3.0))[i]
    ps = g("parabolic_sar")
    if ps.get("enabled", False):
        out["parabolic_sar"] = ind.compute_parabolic_sar(highs, lows,
                                                         step=ps.get("step", 0.02),
                                                         max_step=ps.get("max_step", 0.2))[i]
    return out
