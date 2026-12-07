#!/usr/bin/env python3
"""User-configurable alert conditions for olymp-monitor.

Conditions are loaded from config.json under the "conditions" key.
Each condition specifies an instrument, timeframe, indicator type, direction,
and threshold. The engine evaluates conditions and returns triggered ones.

This module contains no I/O  -  all functions are pure with respect to state.
State (cooldown, dedup) is managed by telegram.py's existing should_fire/mark_fired.

Example config entry:
{
  "name": "eurusd_rsi_oversold",
  "instrument": "EURUSD=X",
  "timeframe": "1m",
  "type": "rsi_threshold",
  "direction": "below",
  "threshold": 30,
  "label": "BUY",
  "enabled": true,
  "require_candle_close": true,
  "cooldown_seconds": 300
}
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


PROXY_NOTICE = "PROXY DATA - NOT OLYMP TRADE PRICES"

# Supported condition types
CONDITION_TYPES = frozenset({
    "rsi_threshold",       # RSI crosses above/below threshold
    "stoch_crossover",     # Stochastic K crosses above/below D
    "stoch_threshold",     # Stochastic K above/below threshold
    "macd_crossover",      # MACD line crosses signal line
    "confluence_bullish",  # All three indicators bullish simultaneously
    "confluence_bearish",  # All three indicators bearish simultaneously
})


@dataclass
class AlertCondition:
    name: str
    instrument: str
    timeframe: str
    type: str
    direction: str             # 'above', 'below', 'bullish', 'bearish', 'any'
    threshold: Optional[float] = None
    label: str = "INFO"        # 'BUY', 'SELL', 'INFO'
    enabled: bool = True
    require_candle_close: bool = True
    cooldown_seconds: int = 300

    def __post_init__(self):
        if self.type not in CONDITION_TYPES:
            raise ValueError(
                f"Unknown condition type '{self.type}'. "
                f"Valid: {sorted(CONDITION_TYPES)}"
            )
        if self.label not in ("BUY", "SELL", "INFO"):
            raise ValueError(f"Invalid label '{self.label}'. Use BUY, SELL, or INFO.")
        if self.direction not in ("above", "below", "bullish", "bearish", "any"):
            raise ValueError(f"Invalid direction '{self.direction}'.")


def load_conditions(cfg: dict) -> list[AlertCondition]:
    """Parse conditions list from config dict. Returns only enabled conditions.

    Silently skips entries that fail validation (logs via caller if needed).
    """
    raw = cfg.get("conditions", [])
    conditions = []
    for entry in raw:
        try:
            cond = AlertCondition(
                name=entry["name"],
                instrument=entry["instrument"],
                timeframe=entry["timeframe"],
                type=entry["type"],
                direction=entry["direction"],
                threshold=entry.get("threshold"),
                label=entry.get("label", "INFO"),
                enabled=entry.get("enabled", True),
                require_candle_close=entry.get("require_candle_close", True),
                cooldown_seconds=entry.get("cooldown_seconds", 300),
            )
            if cond.enabled:
                conditions.append(cond)
        except (KeyError, ValueError):
            pass
    return conditions


@dataclass
class ConditionResult:
    condition_name: str
    label: str           # BUY / SELL / INFO
    signal_type: str     # maps to signal_name for dedup
    description: str     # human-readable trigger description
    rsi: Optional[float]
    stoch: Optional[tuple]
    macd: Optional[tuple]


def evaluate_conditions(
    conditions: list[AlertCondition],
    symbol: str,
    timeframe: str,
    rsi: Optional[float],
    stoch: Optional[tuple],     # (k, d) or None
    macd: Optional[tuple],      # (line, signal, hist) or None
    prev_macd: Optional[tuple] = None,
    prev_stoch: Optional[tuple] = None,
) -> list[ConditionResult]:
    """Evaluate all conditions for the given instrument and timeframe.

    Returns a list of ConditionResult for every condition that is currently true.
    Does NOT check cooldown or dedup  -  that is the caller's responsibility.
    """
    results = []
    for cond in conditions:
        if cond.instrument != symbol or cond.timeframe != timeframe:
            continue
        result = _eval_one(cond, rsi, stoch, macd, prev_macd, prev_stoch)
        if result is not None:
            results.append(result)
    return results


def _eval_one(
    cond: AlertCondition,
    rsi: Optional[float],
    stoch: Optional[tuple],
    macd: Optional[tuple],
    prev_macd: Optional[tuple],
    prev_stoch: Optional[tuple],
) -> Optional[ConditionResult]:
    """Return ConditionResult if condition fires, None otherwise."""
    fired = False
    description = ""

    if cond.type == "rsi_threshold":
        if rsi is None:
            return None
        thr = cond.threshold or 50.0
        if cond.direction == "below" and rsi < thr:
            fired = True
            description = f"RSI {rsi:.1f} < {thr}"
        elif cond.direction == "above" and rsi > thr:
            fired = True
            description = f"RSI {rsi:.1f} > {thr}"

    elif cond.type == "stoch_threshold":
        if stoch is None:
            return None
        k, _ = stoch
        thr = cond.threshold or 50.0
        if cond.direction == "below" and k < thr:
            fired = True
            description = f"Stoch K {k:.1f} < {thr}"
        elif cond.direction == "above" and k > thr:
            fired = True
            description = f"Stoch K {k:.1f} > {thr}"

    elif cond.type == "stoch_crossover":
        if stoch is None or prev_stoch is None:
            return None
        k, d = stoch
        pk, pd = prev_stoch
        if cond.direction == "bullish" and pk < pd and k >= d:
            fired = True
            description = f"Stoch K({k:.1f}) crossed above D({d:.1f})"
        elif cond.direction == "bearish" and pk > pd and k <= d:
            fired = True
            description = f"Stoch K({k:.1f}) crossed below D({d:.1f})"

    elif cond.type == "macd_crossover":
        if macd is None or prev_macd is None:
            return None
        curr_hist = macd[2]
        prev_hist = prev_macd[2]
        if cond.direction == "bullish" and prev_hist < 0 and curr_hist >= 0:
            fired = True
            description = f"MACD hist crossed +0 ({curr_hist:+.5f})"
        elif cond.direction == "bearish" and prev_hist > 0 and curr_hist <= 0:
            fired = True
            description = f"MACD hist crossed -0 ({curr_hist:+.5f})"

    elif cond.type == "confluence_bullish":
        rsi_bull = rsi is not None and rsi < (cond.threshold or 30.0)
        stoch_bull = stoch is not None and stoch[0] < 20.0
        macd_bull = (macd is not None and prev_macd is not None
                     and prev_macd[2] < 0 and macd[2] >= 0)
        if rsi_bull and stoch_bull and macd_bull:
            fired = True
            description = "RSI + Stoch + MACD all bullish"

    elif cond.type == "confluence_bearish":
        rsi_bear = rsi is not None and rsi > (cond.threshold or 70.0)
        stoch_bear = stoch is not None and stoch[0] > 80.0
        macd_bear = (macd is not None and prev_macd is not None
                     and prev_macd[2] > 0 and macd[2] <= 0)
        if rsi_bear and stoch_bear and macd_bear:
            fired = True
            description = "RSI + Stoch + MACD all bearish"

    if not fired:
        return None

    return ConditionResult(
        condition_name=cond.name,
        label=cond.label,
        signal_type=f"{cond.type}_{cond.direction}",
        description=description,
        rsi=rsi,
        stoch=stoch,
        macd=macd,
    )


def default_conditions_for(symbol: str, timeframe: str) -> list[AlertCondition]:
    """Return a sensible default set of conditions for a symbol+timeframe.

    These are examples only  -  not trading recommendations.
    """
    prefix = f"{symbol.replace('=', '').replace('-', '')}_{timeframe}"
    return [
        AlertCondition(
            name=f"{prefix}_rsi_oversold",
            instrument=symbol, timeframe=timeframe,
            type="rsi_threshold", direction="below",
            threshold=30, label="BUY", enabled=True, cooldown_seconds=300,
        ),
        AlertCondition(
            name=f"{prefix}_rsi_overbought",
            instrument=symbol, timeframe=timeframe,
            type="rsi_threshold", direction="above",
            threshold=70, label="SELL", enabled=True, cooldown_seconds=300,
        ),
        AlertCondition(
            name=f"{prefix}_macd_bullish",
            instrument=symbol, timeframe=timeframe,
            type="macd_crossover", direction="bullish",
            label="BUY", enabled=True, cooldown_seconds=300,
        ),
        AlertCondition(
            name=f"{prefix}_macd_bearish",
            instrument=symbol, timeframe=timeframe,
            type="macd_crossover", direction="bearish",
            label="SELL", enabled=True, cooldown_seconds=300,
        ),
    ]
