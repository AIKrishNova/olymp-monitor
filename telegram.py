#!/usr/bin/env python3
"""Telegram alert delivery with persistent duplicate prevention.

Credentials are read from environment variables or a .env file.
Credential values are NEVER written to logs or returned from any function.

State file: {state_dir}/fired.json
  One entry per "{symbol}:{signal}" key:
  {
    "EURUSD=X:rsi_oversold": {
      "last_fired_candle": "2026-12-05T10:01:00Z",
      "last_fired_at":     "2026-12-05T10:01:47Z",
      "cooldown_until":    "2026-12-05T10:06:47Z",
      "condition_active":  true
    }
  }
"""

from __future__ import annotations

import datetime
import json
import os
import urllib.error
import urllib.parse
import urllib.request

PROXY_HEADER = "PROXY DATA - NOT OLYMP TRADE PRICES"
PROXY_FOOTER = ("Source: free delayed proxy feed.\n"
                "Prices do NOT match Olymp Trade OTC prices.\n"
                "Do NOT treat this as a live Olymp Trade signal.")

_STATE_FILE = "fired.json"


# ---------------------------------------------------------------- credentials

def load_credentials(env_file: str | None = None) -> tuple[str, str]:
    """Return (bot_token, chat_id). Reads .env file then os.environ.

    Raises RuntimeError with a safe message if either is missing.
    Never logs or returns credential values.
    """
    if env_file and os.path.isfile(env_file):
        _load_env_file(env_file)

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

    missing = []
    if not token:
        missing.append("TELEGRAM_BOT_TOKEN")
    if not chat_id:
        missing.append("TELEGRAM_CHAT_ID")
    if missing:
        raise RuntimeError(
            f"Missing credentials: {', '.join(missing)}. "
            "Set them in olymp-monitor/.env or as environment variables."
        )
    return token, chat_id


def _load_env_file(path: str) -> None:
    """Parse KEY=VALUE lines from a .env file into os.environ (never logged)."""
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = val
    except OSError:
        pass  # file unreadable  -  fall through to env vars


# ---------------------------------------------------------------- send

def send(token: str, chat_id: str, text: str, logger=None) -> bool:
    """POST a message to Telegram. Returns True on success, False on failure.

    Never raises. Never logs the token value.
    """
    url = f"https://api.telegram.org/bot[REDACTED]/sendMessage"
    # Build the actual URL without logging it
    actual_url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps({"chat_id": chat_id, "text": text,
                          "parse_mode": "HTML"}).encode()
    req = urllib.request.Request(actual_url, data=payload,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            if logger:
                logger.info("telegram: message delivered (HTTP %d)", resp.status)
            return True
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode(errors="replace")[:200]
        except Exception:
            pass
        if logger:
            logger.error("telegram: HTTP %d  -  %s", exc.code, body)
        return False
    except Exception as exc:
        if logger:
            logger.error("telegram: delivery failed  -  %s", type(exc).__name__)
        return False


def format_alert(symbol: str, signal: str, candle_iso: str,
                 rsi: float | None, stoch: tuple | None,
                 macd_vals: tuple | None, timeframe: str = "1m") -> str:
    """Build a Telegram message string with proxy disclaimer."""
    lines = [
        PROXY_HEADER,
        f"<b>{symbol}  {_signal_label(signal)}</b>",
        f"Candle: {candle_iso} UTC ({timeframe}, completed)",
    ]
    if rsi is not None:
        lines.append(f"RSI = {rsi:.1f}")
    if stoch is not None:
        lines.append(f"Stoch %K = {stoch[0]:.1f}  %D = {stoch[1]:.1f}")
    if macd_vals is not None:
        lines.append(f"MACD = {macd_vals[0]:.5f}  Signal = {macd_vals[1]:.5f}  "
                     f"Hist = {macd_vals[2]:.5f}")
    lines.append("")
    lines.append(PROXY_FOOTER)
    return "\n".join(lines)


def _signal_label(signal: str) -> str:
    return {
        "rsi_oversold":          "RSI OVERSOLD",
        "rsi_overbought":        "RSI OVERBOUGHT",
        "stoch_oversold_cross":  "STOCH OVERSOLD CROSS",
        "stoch_overbought_cross":"STOCH OVERBOUGHT CROSS",
        "macd_bullish_cross":    "MACD BULLISH CROSS",
        "macd_bearish_cross":    "MACD BEARISH CROSS",
        "confluence_bullish":    "CONFLUENCE BULLISH (all 3 agree)",
        "confluence_bearish":    "CONFLUENCE BEARISH (all 3 agree)",
    }.get(signal, signal.upper())


# ---------------------------------------------------------------- duplicate prevention

def _state_path(state_dir: str) -> str:
    return os.path.join(state_dir, _STATE_FILE)


def _load_state(state_dir: str) -> dict:
    path = _state_path(state_dir)
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (json.JSONDecodeError, OSError):
        return {}


def _save_state(state_dir: str, state: dict) -> None:
    os.makedirs(state_dir, exist_ok=True)
    path = _state_path(state_dir)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2)


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso_to_ts(iso: str) -> float:
    """Parse an ISO-8601 Z string to a Unix timestamp."""
    dt = datetime.datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ")
    return dt.replace(tzinfo=datetime.timezone.utc).timestamp()


def should_fire(state_dir: str, symbol: str, signal: str,
                candle_iso: str, condition_true: bool,
                cooldown_seconds: int = 300,
                rearm_on_clear: bool = True) -> bool:
    """Return True if this alert should be sent now.

    Updates the state file as a side effect when condition_true is False
    (to track that the condition cleared). Call mark_fired() after sending.
    """
    key = f"{symbol}:{signal}"
    state = _load_state(state_dir)
    entry = state.get(key, {})

    if not condition_true:
        # Condition is not active  -  record that it cleared (enables rearm)
        if entry.get("condition_active", False):
            entry["condition_active"] = False
            state[key] = entry
            _save_state(state_dir, state)
        return False

    # Condition is true  -  check if we should fire
    now_iso = _now_iso()
    now_ts = _iso_to_ts(now_iso)

    # Same completed candle already fired?
    if entry.get("last_fired_candle") == candle_iso:
        return False

    # Cooldown active?
    cooldown_until = entry.get("cooldown_until", "")
    if cooldown_until:
        try:
            if now_ts < _iso_to_ts(cooldown_until):
                return False
        except ValueError:
            pass

    # Rearm check: condition must have cleared since last fire (if rearm_on_clear)
    if rearm_on_clear and entry.get("last_fired_candle") and not entry.get("condition_active") is False:
        # condition_active being True means it never cleared  -  do not re-fire
        if entry.get("condition_active", False):
            return False

    return True


def mark_fired(state_dir: str, symbol: str, signal: str,
               candle_iso: str, cooldown_seconds: int = 300) -> None:
    """Record that the alert fired. Must be called after a successful send."""
    key = f"{symbol}:{signal}"
    state = _load_state(state_dir)
    now_iso = _now_iso()
    now_ts = _iso_to_ts(now_iso)
    cooldown_until = datetime.datetime.fromtimestamp(
        now_ts + cooldown_seconds, tz=datetime.timezone.utc
    ).strftime("%Y-%m-%dT%H:%M:%SZ")

    state[key] = {
        "last_fired_candle":  candle_iso,
        "last_fired_at":      now_iso,
        "cooldown_until":     cooldown_until,
        "condition_active":   True,
    }
    _save_state(state_dir, state)
