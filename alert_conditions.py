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
    "rsi_threshold",       # RSI above/below threshold
    "stoch_crossover",     # Stochastic K crosses D (bullish/bearish)
    "stoch_threshold",     # Stochastic K above/below threshold
    "macd_crossover",      # MACD histogram crosses zero (bullish/bearish)
    "confluence_bullish",  # All three indicators bullish simultaneously
    "confluence_bearish",  # All three indicators bearish simultaneously
    "ema_cross",           # Close above/below EMA(param_period)
    "sma_cross",           # Close above/below SMA(param_period)
    "bollinger_band",      # Close above upper band or below lower band
    "atr_threshold",       # ATR above/below threshold (volatility filter)
    "supertrend_direction",# Supertrend direction bullish or bearish
    "parabolic_sar",       # Close above/below Parabolic SAR
})


@dataclass
class AlertCondition:
    name: str
    instrument: str
    timeframe: str
    type: str
    direction: str             # 'above', 'below', 'bullish', 'bearish', 'any'
    threshold: Optional[float] = None
    param_period: Optional[int] = None   # EMA/SMA period for ema_cross, sma_cross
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
                param_period=entry.get("param_period"),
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
    stoch: Optional[tuple],       # (k, d) or None
    macd: Optional[tuple],        # (line, signal, hist) or None
    prev_macd: Optional[tuple] = None,
    prev_stoch: Optional[tuple] = None,
    ema_values: Optional[dict] = None,     # {period: float} current EMA values
    sma_values: Optional[dict] = None,     # {period: float} current SMA values
    bollinger: Optional[tuple] = None,     # (upper, middle, lower) or None
    atr: Optional[float] = None,
    supertrend: Optional[tuple] = None,    # (direction, line) or None
    psar: Optional[float] = None,
    close: Optional[float] = None,
    prev_close: Optional[float] = None,
) -> tuple:
    """Evaluate all conditions for the given instrument and timeframe.

    Returns (fired, failed) where:
      fired: list[ConditionResult] for every condition that is currently true.
      failed: list[tuple[str, str]] of (condition_name, reason) for checked but not fired.

    Does NOT check cooldown or dedup  -  that is the caller's responsibility.
    """
    fired = []
    failed = []
    for cond in conditions:
        if cond.instrument != symbol or cond.timeframe != timeframe:
            continue
        result, fail_reason = _eval_one(
            cond, rsi, stoch, macd, prev_macd, prev_stoch,
            ema_values=ema_values, sma_values=sma_values,
            bollinger=bollinger, atr=atr, supertrend=supertrend,
            psar=psar, close=close, prev_close=prev_close,
        )
        if result is not None:
            fired.append(result)
        elif fail_reason is not None:
            failed.append((cond.name, fail_reason))
        # fail_reason is None → data unavailable, not counted as a failure
    return fired, failed


def _eval_one(
    cond: AlertCondition,
    rsi: Optional[float],
    stoch: Optional[tuple],
    macd: Optional[tuple],
    prev_macd: Optional[tuple],
    prev_stoch: Optional[tuple],
    ema_values: Optional[dict] = None,
    sma_values: Optional[dict] = None,
    bollinger: Optional[tuple] = None,
    atr: Optional[float] = None,
    supertrend: Optional[tuple] = None,
    psar: Optional[float] = None,
    close: Optional[float] = None,
    prev_close: Optional[float] = None,
) -> tuple:
    """Return (ConditionResult, None) if fires, (None, reason) if checked but failed,
    or (None, None) if data was unavailable to evaluate the condition.
    """
    fired = False
    description = ""
    fail_reason = None

    if cond.type == "rsi_threshold":
        if rsi is None:
            return None, None
        thr = cond.threshold or 50.0
        if cond.direction == "below" and rsi < thr:
            fired = True
            description = f"RSI {rsi:.1f} < {thr}"
        elif cond.direction == "above" and rsi > thr:
            fired = True
            description = f"RSI {rsi:.1f} > {thr}"
        else:
            fail_reason = f"RSI {rsi:.1f} not {cond.direction} {thr}"

    elif cond.type == "stoch_threshold":
        if stoch is None:
            return None, None
        k, _ = stoch
        thr = cond.threshold or 50.0
        if cond.direction == "below" and k < thr:
            fired = True
            description = f"Stoch K {k:.1f} < {thr}"
        elif cond.direction == "above" and k > thr:
            fired = True
            description = f"Stoch K {k:.1f} > {thr}"
        else:
            fail_reason = f"Stoch K {k:.1f} not {cond.direction} {thr}"

    elif cond.type == "stoch_crossover":
        if stoch is None or prev_stoch is None:
            return None, None
        k, d = stoch
        pk, pd = prev_stoch
        if cond.direction == "bullish" and pk < pd and k >= d:
            fired = True
            description = f"Stoch K({k:.1f}) crossed above D({d:.1f})"
        elif cond.direction == "bearish" and pk > pd and k <= d:
            fired = True
            description = f"Stoch K({k:.1f}) crossed below D({d:.1f})"
        else:
            fail_reason = f"Stoch K({k:.1f})/D({d:.1f}) no {cond.direction} cross"

    elif cond.type == "macd_crossover":
        if macd is None or prev_macd is None:
            return None, None
        curr_hist = macd[2]
        prev_hist = prev_macd[2]
        if cond.direction == "bullish" and prev_hist < 0 and curr_hist >= 0:
            fired = True
            description = f"MACD hist crossed above 0 ({curr_hist:+.6f})"
        elif cond.direction == "bearish" and prev_hist > 0 and curr_hist <= 0:
            fired = True
            description = f"MACD hist crossed below 0 ({curr_hist:+.6f})"
        else:
            fail_reason = f"MACD hist {curr_hist:+.6f} no {cond.direction} zero cross"

    elif cond.type == "confluence_bullish":
        rsi_bull = rsi is not None and rsi < (cond.threshold or 30.0)
        stoch_bull = stoch is not None and stoch[0] < 20.0
        macd_bull = (macd is not None and prev_macd is not None
                     and prev_macd[2] < 0 and macd[2] >= 0)
        if rsi_bull and stoch_bull and macd_bull:
            fired = True
            description = "RSI + Stoch + MACD all bullish"
        else:
            parts = []
            if not rsi_bull:
                parts.append(f"RSI {rsi:.1f}" if rsi is not None else "RSI missing")
            if not stoch_bull:
                parts.append(f"Stoch {stoch[0]:.1f}" if stoch else "Stoch missing")
            if not macd_bull:
                parts.append("MACD no cross")
            fail_reason = "confluence not met: " + ", ".join(parts)

    elif cond.type == "confluence_bearish":
        rsi_bear = rsi is not None and rsi > (cond.threshold or 70.0)
        stoch_bear = stoch is not None and stoch[0] > 80.0
        macd_bear = (macd is not None and prev_macd is not None
                     and prev_macd[2] > 0 and macd[2] <= 0)
        if rsi_bear and stoch_bear and macd_bear:
            fired = True
            description = "RSI + Stoch + MACD all bearish"
        else:
            parts = []
            if not rsi_bear:
                parts.append(f"RSI {rsi:.1f}" if rsi is not None else "RSI missing")
            if not stoch_bear:
                parts.append(f"Stoch {stoch[0]:.1f}" if stoch else "Stoch missing")
            if not macd_bear:
                parts.append("MACD no cross")
            fail_reason = "confluence not met: " + ", ".join(parts)

    elif cond.type == "ema_cross":
        period = cond.param_period or 9
        ema_val = (ema_values or {}).get(period)
        if ema_val is None or close is None:
            return None, None
        if cond.direction == "bullish" and close > ema_val:
            fired = True
            description = f"Close {close:.5f} above EMA({period}) {ema_val:.5f}"
        elif cond.direction == "bearish" and close < ema_val:
            fired = True
            description = f"Close {close:.5f} below EMA({period}) {ema_val:.5f}"
        else:
            fail_reason = f"Close {close:.5f} not {cond.direction} EMA({period}) {ema_val:.5f}"

    elif cond.type == "sma_cross":
        period = cond.param_period or 20
        sma_val = (sma_values or {}).get(period)
        if sma_val is None or close is None:
            return None, None
        if cond.direction == "bullish" and close > sma_val:
            fired = True
            description = f"Close {close:.5f} above SMA({period}) {sma_val:.5f}"
        elif cond.direction == "bearish" and close < sma_val:
            fired = True
            description = f"Close {close:.5f} below SMA({period}) {sma_val:.5f}"
        else:
            fail_reason = f"Close {close:.5f} not {cond.direction} SMA({period}) {sma_val:.5f}"

    elif cond.type == "bollinger_band":
        if bollinger is None or close is None:
            return None, None
        upper, middle, lower = bollinger
        if cond.direction == "above" and close > upper:
            fired = True
            description = f"Close {close:.5f} above upper band {upper:.5f}"
        elif cond.direction == "below" and close < lower:
            fired = True
            description = f"Close {close:.5f} below lower band {lower:.5f}"
        else:
            fail_reason = (f"Close {close:.5f} not {cond.direction} Bollinger "
                           f"(upper {upper:.5f}, lower {lower:.5f})")

    elif cond.type == "atr_threshold":
        if atr is None:
            return None, None
        thr = cond.threshold or 0.0
        if cond.direction == "above" and atr > thr:
            fired = True
            description = f"ATR {atr:.6f} > {thr} (high volatility)"
        elif cond.direction == "below" and atr < thr:
            fired = True
            description = f"ATR {atr:.6f} < {thr} (low volatility)"
        else:
            fail_reason = f"ATR {atr:.6f} not {cond.direction} {thr}"

    elif cond.type == "supertrend_direction":
        if supertrend is None:
            return None, None
        direction_val, st_line = supertrend
        if cond.direction == "bullish" and direction_val == 1:
            fired = True
            description = f"Supertrend bullish (line {st_line:.5f})"
        elif cond.direction == "bearish" and direction_val == -1:
            fired = True
            description = f"Supertrend bearish (line {st_line:.5f})"
        else:
            dir_label = "bullish" if direction_val == 1 else "bearish"
            fail_reason = f"Supertrend is {dir_label}, not {cond.direction}"

    elif cond.type == "parabolic_sar":
        if psar is None or close is None:
            return None, None
        if cond.direction == "above" and close > psar:
            fired = True
            description = f"Close {close:.5f} above SAR {psar:.5f} (bullish)"
        elif cond.direction == "below" and close < psar:
            fired = True
            description = f"Close {close:.5f} below SAR {psar:.5f} (bearish)"
        else:
            fail_reason = f"Close {close:.5f} not {cond.direction} SAR {psar:.5f}"

    if not fired:
        return None, fail_reason

    return ConditionResult(
        condition_name=cond.name,
        label=cond.label,
        signal_type=f"{cond.type}_{cond.direction}",
        description=description,
        rsi=rsi,
        stoch=stoch,
        macd=macd,
    ), None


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
