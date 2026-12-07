#!/usr/bin/env python3
"""Anthropic API client for Olymp Monitor — secure, rate-limited, failure-isolated.

Python standard library only (urllib.request). No third-party dependencies.

Security:
  - ANTHROPIC_API_KEY is read from .env or os.environ. Never logged or returned.
  - API key never stored in config.json, HTML, API responses, or Git.
  - Credential handling mirrors telegram.py exactly.

Failure isolation:
  - call_api() never raises. All failures return a structured result dict.
  - Python monitoring engine continues if this module is unavailable or errors.

Usage (D3+ attaches actual market analysis prompts):
  from claude_analyst import call_api, get_service_status

  result = call_api(
      messages=[{"role": "user", "content": "..."}],
      cfg=cfg,
      logger=logger,
  )
  if result["available"]:
      text = result["content"]
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import socket
import threading
import time
import urllib.error
import urllib.request

ANTHROPIC_API_URL     = "https://api.anthropic.com/v1/messages"
ANTHROPIC_API_VERSION = "2023-06-01"

# Token-cost estimates (USD per million tokens, Haiku-class model approximation).
# Used for cost-warning purposes only. Actual pricing: https://www.anthropic.com/pricing
_INPUT_PRICE_PER_MTok  = 0.80
_OUTPUT_PRICE_PER_MTok = 4.00

_DEFAULTS: dict = {
    "enabled":                 False,
    "model":                   "claude-haiku-5-5",
    "max_input_tokens":        1000,
    "max_output_tokens":       400,
    "request_timeout_seconds": 20,
    "max_retries":             1,
    "retry_delay_seconds":     5,
    "rate_limit": {
        "max_requests_per_minute": 3,
        "max_requests_per_day":    100,
        "max_requests_per_month":  1000,
    },
    "budget": {
        "warn_usd_per_day":      0.10,
        "hard_stop_usd_per_day": 0.50,
    },
}


# ---------------------------------------------------------------- credentials

def _load_env_file(path: str) -> None:
    """Parse KEY=VALUE lines from a .env file into os.environ. Never logged."""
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
        pass


def _load_api_key(env_file: str | None = None) -> str | None:
    """Return ANTHROPIC_API_KEY from .env or os.environ. Never logs the value.

    Returns None if the key is absent or empty.
    """
    if env_file and os.path.isfile(env_file):
        _load_env_file(env_file)
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    return key if key else None


# ---------------------------------------------------------------- rate limiter

class _RateLimiter:
    """Thread-safe request-count limiter (per minute / per day / per month)."""

    def __init__(self) -> None:
        self._lock        = threading.Lock()
        self._min_count   = 0
        self._min_reset   = 0.0   # time.monotonic() of last minute reset
        self._day_count   = 0
        self._day_key     = ""    # "YYYY-MM-DD"
        self._month_count = 0
        self._month_key   = ""    # "YYYY-MM"

    def _refresh(self) -> None:
        """Advance windows to current time. Must be called under self._lock."""
        now   = time.monotonic()
        today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
        month = today[:7]

        if now - self._min_reset >= 60.0:
            self._min_count = 0
            self._min_reset = now

        if today != self._day_key:
            self._day_count = 0
            self._day_key   = today

        if month != self._month_key:
            self._month_count = 0
            self._month_key   = month

    def check_and_increment(
        self,
        max_per_minute: int,
        max_per_day:    int,
        max_per_month:  int,
    ) -> tuple[bool, str]:
        """Check all limits. If allowed, increment and return (True, "").

        Returns (False, reason_string) when any limit is exceeded.
        """
        with self._lock:
            self._refresh()
            if self._month_count >= max_per_month:
                return False, (
                    f"monthly limit reached ({self._month_count}/{max_per_month})")
            if self._day_count >= max_per_day:
                return False, (
                    f"daily limit reached ({self._day_count}/{max_per_day})")
            if self._min_count >= max_per_minute:
                return False, (
                    f"per-minute limit reached ({self._min_count}/{max_per_minute})")
            self._min_count   += 1
            self._day_count   += 1
            self._month_count += 1
            return True, ""

    def daily_count(self) -> int:
        with self._lock:
            self._refresh()
            return self._day_count

    def monthly_count(self) -> int:
        with self._lock:
            self._refresh()
            return self._month_count

    def reset(self) -> None:
        """Reset all counters. For testing only."""
        with self._lock:
            self._min_count   = 0
            self._min_reset   = 0.0
            self._day_count   = 0
            self._day_key     = ""
            self._month_count = 0
            self._month_key   = ""


# ---------------------------------------------------------------- usage tracker

class _UsageTracker:
    """Thread-safe daily token-usage and cost estimator (in-memory, resets at UTC midnight)."""

    def __init__(self) -> None:
        self._lock          = threading.Lock()
        self._day_key       = ""
        self._input_tokens  = 0
        self._output_tokens = 0

    def record(self, input_tokens: int, output_tokens: int) -> float:
        """Record token usage. Returns updated estimated daily cost (USD)."""
        with self._lock:
            today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
            if today != self._day_key:
                self._input_tokens  = 0
                self._output_tokens = 0
                self._day_key       = today
            self._input_tokens  += input_tokens
            self._output_tokens += output_tokens
            return self._cost()

    def estimated_daily_cost(self) -> float:
        with self._lock:
            today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
            if today != self._day_key:
                return 0.0
            return self._cost()

    def _cost(self) -> float:
        return (self._input_tokens  * _INPUT_PRICE_PER_MTok  / 1_000_000
              + self._output_tokens * _OUTPUT_PRICE_PER_MTok / 1_000_000)

    def reset(self) -> None:
        """Reset for testing."""
        with self._lock:
            self._day_key       = ""
            self._input_tokens  = 0
            self._output_tokens = 0


# Module-level singletons (one instance per process)
_rate_limiter  = _RateLimiter()
_usage_tracker = _UsageTracker()


# ---------------------------------------------------------------- helpers

def _merge_cfg(cfg: dict) -> dict:
    """Merge cfg["claude_ai"] over _DEFAULTS. Nested dicts merged one level deep."""
    ai_cfg = cfg.get("claude_ai", {})
    merged = {**_DEFAULTS, **ai_cfg}
    for key in ("rate_limit", "budget"):
        merged[key] = {**_DEFAULTS.get(key, {}), **ai_cfg.get(key, {})}
    return merged


def _estimate_input_tokens(messages: list[dict], system: str | None) -> int:
    """Rough token estimate: total characters ÷ 4.

    Conservative approximation used as a pre-flight guard against oversized payloads.
    Actual token count may differ — this is not a tokeniser.
    """
    total = sum(len(str(m.get("content", ""))) for m in messages)
    if system:
        total += len(system)
    return max(total // 4, 1)


def _safe_result(
    available:  bool,
    status:     str,
    content:    str | None  = None,
    usage:      dict | None = None,
    model:      str | None  = None,
    error_code: int | None  = None,
) -> dict:
    """Build a normalised result dict. All fields are always present."""
    return {
        "available":  available,
        "status":     status,
        # status values:
        #   ok | disabled | no_key | rate_limited | budget_exceeded |
        #   token_limit_exceeded | timeout | http_error |
        #   invalid_response | network_error
        "content":    content,
        "usage":      usage,
        "model":      model,
        "error_code": error_code,
    }


# ---------------------------------------------------------------- HTTP

def _do_request(
    api_key: str,
    body:    bytes,
    timeout: int,
    logger:  logging.Logger,
) -> dict:
    """Execute one HTTP POST to the Anthropic API. Never raises. Never logs api_key."""
    headers = {
        "x-api-key":         api_key,            # never logged
        "anthropic-version": ANTHROPIC_API_VERSION,
        "content-type":      "application/json",
    }
    req = urllib.request.Request(
        ANTHROPIC_API_URL, data=body, headers=headers, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")

    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            logger.warning("claude-analyst: rate limited by Anthropic API (HTTP 429)")
            return _safe_result(False, "rate_limited", error_code=429)
        if exc.code == 401:
            logger.error(
                "claude-analyst: authentication failed (HTTP 401) — verify ANTHROPIC_API_KEY")
            return _safe_result(False, "http_error", error_code=401)
        logger.error("claude-analyst: HTTP %d from Anthropic API", exc.code)
        return _safe_result(False, "http_error", error_code=exc.code)

    except urllib.error.URLError as exc:
        if isinstance(exc.reason, socket.timeout):
            logger.warning("claude-analyst: request timed out after %ds", timeout)
            return _safe_result(False, "timeout")
        logger.warning(
            "claude-analyst: network error — %s", type(exc.reason).__name__)
        return _safe_result(False, "network_error")

    except Exception as exc:
        logger.warning(
            "claude-analyst: unexpected connection error — %s", type(exc).__name__)
        return _safe_result(False, "network_error")

    # --- Parse response body ---
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("claude-analyst: invalid JSON in API response")
        return _safe_result(False, "invalid_response")

    try:
        blocks = data.get("content", [])
        if not blocks or not isinstance(blocks, list):
            raise ValueError("empty content array")
        text = blocks[0].get("text", "")
        if not isinstance(text, str) or not text:
            raise ValueError("empty text block")
        usage_raw = data.get("usage", {})
        usage = {
            "input_tokens":  int(usage_raw.get("input_tokens",  0)),
            "output_tokens": int(usage_raw.get("output_tokens", 0)),
        }
        model = str(data.get("model", ""))
    except (KeyError, ValueError, IndexError, TypeError, AttributeError) as exc:
        logger.warning(
            "claude-analyst: unexpected response structure — %s", type(exc).__name__)
        return _safe_result(False, "invalid_response")

    return _safe_result(True, "ok", content=text, usage=usage, model=model)


# ---------------------------------------------------------------- main public API

def call_api(
    messages: list[dict],
    cfg:      dict,
    logger:   logging.Logger,
    env_file: str | None = None,
    system:   str | None = None,
) -> dict:
    """Call the Anthropic Messages API securely.

    Args:
        messages:  List of {"role": str, "content": str} dicts.
        cfg:       Full project config dict. Reads cfg["claude_ai"] block.
        logger:    For safe (key-free) diagnostic messages.
        env_file:  Optional path to .env file for ANTHROPIC_API_KEY.
        system:    Optional system prompt string.

    Returns a result dict:
        {
          "available":   bool,
          "status":      str,   # see _safe_result() docstring for all values
          "content":     str | None,
          "usage":       {"input_tokens": int, "output_tokens": int} | None,
          "model":       str | None,
          "error_code":  int | None,
        }

    Never raises. Never logs ANTHROPIC_API_KEY.
    """
    try:
        return _call_api(messages, cfg, logger, env_file, system)
    except Exception as exc:
        # Safety net — should never reach here given internal error handling
        logger.error(
            "claude-analyst: internal error — %s. "
            "Python monitoring is unaffected.", type(exc).__name__)
        return _safe_result(False, "network_error")


def _call_api(
    messages: list[dict],
    cfg:      dict,
    logger:   logging.Logger,
    env_file: str | None,
    system:   str | None,
) -> dict:
    """Inner implementation; call_api() wraps this in a safety try/except."""
    ai_cfg = _merge_cfg(cfg)

    if not ai_cfg.get("enabled", False):
        return _safe_result(False, "disabled")

    api_key = _load_api_key(env_file)
    if not api_key:
        logger.warning(
            "claude-analyst: ANTHROPIC_API_KEY not configured — "
            "set it in .env or as an environment variable")
        return _safe_result(False, "no_key")

    # Token pre-flight
    max_input = int(ai_cfg.get("max_input_tokens", 1000))
    estimated = _estimate_input_tokens(messages, system)
    if estimated > max_input:
        logger.warning(
            "claude-analyst: estimated input (~%d tokens) exceeds limit (%d) — skipping",
            estimated, max_input,
        )
        return _safe_result(False, "token_limit_exceeded")

    # Rate limits
    rl      = ai_cfg.get("rate_limit", {})
    allowed, reason = _rate_limiter.check_and_increment(
        max_per_minute = int(rl.get("max_requests_per_minute", 3)),
        max_per_day    = int(rl.get("max_requests_per_day",    100)),
        max_per_month  = int(rl.get("max_requests_per_month",  1000)),
    )
    if not allowed:
        logger.warning("claude-analyst: request blocked — %s", reason)
        return _safe_result(False, "rate_limited")

    # Daily budget hard stop
    bgt        = ai_cfg.get("budget", {})
    hard_stop  = float(bgt.get("hard_stop_usd_per_day", 0.50))
    daily_cost = _usage_tracker.estimated_daily_cost()
    if daily_cost >= hard_stop:
        logger.warning(
            "claude-analyst: daily cost ceiling reached ($%.4f >= $%.2f) — "
            "pausing until tomorrow UTC",
            daily_cost, hard_stop,
        )
        return _safe_result(False, "budget_exceeded")

    # Build request
    max_output  = int(ai_cfg.get("max_output_tokens", 400))
    model       = str(ai_cfg.get("model", "claude-haiku-5-5"))
    timeout     = int(ai_cfg.get("request_timeout_seconds", 20))
    max_retries = int(ai_cfg.get("max_retries", 1))
    retry_delay = float(ai_cfg.get("retry_delay_seconds", 5))

    payload: dict = {"model": model, "max_tokens": max_output, "messages": messages}
    if system:
        payload["system"] = system
    body = json.dumps(payload).encode("utf-8")

    # Request with bounded retry (only on timeout, network error, 5xx)
    result = _safe_result(False, "network_error")
    for attempt in range(max_retries + 1):
        result = _do_request(api_key, body, timeout, logger)

        retryable = (
            result["status"] in ("timeout", "network_error")
            or (result["status"] == "http_error"
                and isinstance(result.get("error_code"), int)
                and result["error_code"] >= 500)
        )
        if not retryable or attempt >= max_retries:
            break

        logger.info(
            "claude-analyst: retrying in %gs (attempt %d/%d, last_status=%s)",
            retry_delay, attempt + 1, max_retries, result["status"],
        )
        time.sleep(retry_delay)

    # Record usage on success
    if result["available"] and result.get("usage"):
        u        = result["usage"]
        warn_usd = float(bgt.get("warn_usd_per_day", 0.10))
        new_cost = _usage_tracker.record(u["input_tokens"], u["output_tokens"])
        logger.info(
            "claude-analyst: response ok (model=%s, %d+%d tokens, "
            "est. daily cost $%.4f)",
            result.get("model", "?"),
            u["input_tokens"], u["output_tokens"], new_cost,
        )
        if new_cost >= warn_usd:
            logger.warning(
                "claude-analyst: daily cost estimate $%.4f approaching "
                "hard stop $%.2f",
                new_cost, hard_stop,
            )

    return result


# ---------------------------------------------------------------- service status

def get_service_status(cfg: dict, env_file: str | None = None) -> dict:
    """Return a public status dict safe to log or display. Never includes API key value."""
    ai_cfg  = _merge_cfg(cfg)
    enabled = ai_cfg.get("enabled", False)
    has_key = _load_api_key(env_file) is not None
    rl      = ai_cfg.get("rate_limit", {})
    bgt     = ai_cfg.get("budget", {})
    return {
        "enabled":                  enabled,
        "has_key":                  has_key,
        "model":                    ai_cfg.get("model", _DEFAULTS["model"]),
        "daily_requests":           _rate_limiter.daily_count(),
        "max_requests_per_day":     int(rl.get("max_requests_per_day", 100)),
        "monthly_requests":         _rate_limiter.monthly_count(),
        "max_requests_per_month":   int(rl.get("max_requests_per_month", 1000)),
        "estimated_daily_cost_usd": round(_usage_tracker.estimated_daily_cost(), 6),
        "warn_usd_per_day":         float(bgt.get("warn_usd_per_day", 0.10)),
        "hard_stop_usd_per_day":    float(bgt.get("hard_stop_usd_per_day", 0.50)),
        "status": (
            "ready"    if (enabled and has_key) else
            "no_key"   if enabled else
            "disabled"
        ),
    }


# ---------------------------------------------------------------- testing helpers

def reset_state() -> None:
    """Reset rate limiter and usage tracker to initial state. For testing only."""
    _rate_limiter.reset()
    _usage_tracker.reset()
