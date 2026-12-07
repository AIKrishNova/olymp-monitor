#!/usr/bin/env python3
"""RSI, Stochastic, and MACD calculations. Standard library only. Pure functions  -  no I/O.

Each function accepts a list of floats and returns a list of the same length.
Values are None until enough candles have accumulated for a stable result.
Callers must supply at least warmup_candles (default 100) before trusting any value.
"""

from __future__ import annotations


def compute_rsi(closes: list, period: int = 14) -> list:
    """Relative Strength Index using Wilder smoothing.

    Returns one float per input close, None for the first `period` values.
    Values: 0.0 – 100.0. Returns 50.0 on a constant-price series (no gain, no loss).
    """
    n = len(closes)
    out: list = [None] * n
    if n < period + 1:
        return out

    gains = []
    losses = []
    for i in range(1, n):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))

    # Seed with simple average over first period
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    def _rsi(avg_g, avg_l):
        if avg_g + avg_l == 0.0:
            return 50.0
        return 100.0 - 100.0 / (1.0 + avg_g / avg_l) if avg_l != 0.0 else 100.0

    out[period] = _rsi(avg_gain, avg_loss)

    for i in range(period + 1, n):
        avg_gain = (avg_gain * (period - 1) + gains[i - 1]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i - 1]) / period
        out[i] = _rsi(avg_gain, avg_loss)

    return out


def compute_stochastic(highs: list, lows: list, closes: list,
                       k_period: int = 14, d_period: int = 3) -> list:
    """Stochastic Oscillator. Returns list of (pct_k, pct_d) tuples or None.

    %K = (close - lowest_low) / (highest_high - lowest_low) * 100
    %D = simple moving average of %K over d_period
    """
    n = len(closes)
    assert len(highs) == n and len(lows) == n, "highs/lows/closes must be same length"
    out: list = [None] * n
    if n < k_period:
        return out

    k_values: list = [None] * n
    for i in range(k_period - 1, n):
        lo = min(lows[i - k_period + 1: i + 1])
        hi = max(highs[i - k_period + 1: i + 1])
        if hi == lo:
            k_values[i] = 50.0
        else:
            k_values[i] = (closes[i] - lo) / (hi - lo) * 100.0

    for i in range(k_period + d_period - 2, n):
        window = [k_values[j] for j in range(i - d_period + 1, i + 1)
                  if k_values[j] is not None]
        if len(window) == d_period:
            out[i] = (k_values[i], sum(window) / d_period)

    return out


def compute_macd(closes: list, fast: int = 12, slow: int = 26,
                 signal_period: int = 9) -> list:
    """MACD using exponential moving averages.

    Returns list of (macd_line, signal_line, histogram) or None.
    None until slow + signal_period - 1 values are available.
    """
    n = len(closes)
    out: list = [None] * n
    if n < slow + signal_period - 1:
        return out

    def _ema_series(values, period):
        result = [None] * len(values)
        k = 2.0 / (period + 1)
        # Seed with SMA of first `period` values
        start = period - 1
        result[start] = sum(values[:period]) / period
        for i in range(start + 1, len(values)):
            result[i] = values[i] * k + result[i - 1] * (1.0 - k)
        return result

    fast_ema = _ema_series(closes, fast)
    slow_ema = _ema_series(closes, slow)

    macd_line = [None] * n
    for i in range(slow - 1, n):
        if fast_ema[i] is not None and slow_ema[i] is not None:
            macd_line[i] = fast_ema[i] - slow_ema[i]

    # Signal EMA seeded from first valid macd_line value
    first_valid = slow - 1
    valid_macd = [macd_line[i] for i in range(first_valid, n)
                  if macd_line[i] is not None]
    if len(valid_macd) < signal_period:
        return out

    sig_seed_idx = first_valid + signal_period - 1
    sig_k = 2.0 / (signal_period + 1)
    signal_line = [None] * n
    signal_line[sig_seed_idx] = sum(valid_macd[:signal_period]) / signal_period
    for i in range(sig_seed_idx + 1, n):
        if macd_line[i] is not None:
            signal_line[i] = macd_line[i] * sig_k + signal_line[i - 1] * (1.0 - sig_k)

    for i in range(sig_seed_idx, n):
        if macd_line[i] is not None and signal_line[i] is not None:
            out[i] = (macd_line[i], signal_line[i], macd_line[i] - signal_line[i])

    return out
