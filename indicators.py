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


def compute_ema(closes: list, period: int) -> list:
    """Exponential Moving Average.

    Returns one float per input close, None for the first period-1 values.
    Uses SMA seed then k = 2 / (period + 1). Same formula as the internal
    EMA used by compute_macd.
    """
    n = len(closes)
    out: list = [None] * n
    if n < period:
        return out
    k = 2.0 / (period + 1)
    out[period - 1] = sum(closes[:period]) / period
    for i in range(period, n):
        out[i] = closes[i] * k + out[i - 1] * (1.0 - k)
    return out


def compute_sma(closes: list, period: int) -> list:
    """Simple Moving Average.

    Returns one float per input close, None for the first period-1 values.
    """
    n = len(closes)
    out: list = [None] * n
    if n < period:
        return out
    for i in range(period - 1, n):
        out[i] = sum(closes[i - period + 1:i + 1]) / period
    return out


def compute_bollinger(closes: list, period: int = 20,
                      std_devs: float = 2.0) -> list:
    """Bollinger Bands.

    Returns list of (upper, middle, lower) tuples or None.
    Middle is SMA(period). Upper/lower are ±std_devs * population std_dev.
    """
    import math
    n = len(closes)
    out: list = [None] * n
    if n < period:
        return out
    for i in range(period - 1, n):
        window = closes[i - period + 1:i + 1]
        mean = sum(window) / period
        variance = sum((x - mean) ** 2 for x in window) / period
        sd = math.sqrt(variance)
        out[i] = (mean + std_devs * sd, mean, mean - std_devs * sd)
    return out


def compute_atr(highs: list, lows: list, closes: list,
                period: int = 14) -> list:
    """Average True Range using Wilder smoothing.

    Returns one float per input, None for the first period values.
    TR = max(high - low, |high - prev_close|, |low - prev_close|)
    """
    n = len(closes)
    assert len(highs) == n and len(lows) == n, "highs/lows/closes must be same length"
    out: list = [None] * n
    if n < period + 1:
        return out
    tr: list = [None] * n
    for i in range(1, n):
        tr[i] = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
    # Seed ATR with SMA of first period true ranges (indices 1..period inclusive)
    out[period] = sum(tr[1:period + 1]) / period
    for i in range(period + 1, n):
        out[i] = (out[i - 1] * (period - 1) + tr[i]) / period
    return out


def compute_supertrend(highs: list, lows: list, closes: list,
                       atr_period: int = 10, multiplier: float = 3.0) -> list:
    """Supertrend indicator.

    Returns list of (direction, line) tuples or None.
    direction: 1 = bullish (close above line), -1 = bearish (close below line).
    line: the current Supertrend support/resistance value.
    """
    atr = compute_atr(highs, lows, closes, atr_period)
    n = len(closes)
    out: list = [None] * n

    first = next((i for i in range(n) if atr[i] is not None), None)
    if first is None or first + 1 >= n:
        return out

    b_upper: list = [None] * n
    b_lower: list = [None] * n
    for i in range(first, n):
        if atr[i] is None:
            continue
        hl2 = (highs[i] + lows[i]) / 2.0
        b_upper[i] = hl2 + multiplier * atr[i]
        b_lower[i] = hl2 - multiplier * atr[i]

    f_upper: list = [None] * n
    f_lower: list = [None] * n
    st_line: list = [None] * n

    f_upper[first] = b_upper[first]
    f_lower[first] = b_lower[first]
    if closes[first] >= f_lower[first]:
        st_line[first] = f_lower[first]
        out[first] = (1, f_lower[first])
    else:
        st_line[first] = f_upper[first]
        out[first] = (-1, f_upper[first])

    for i in range(first + 1, n):
        if b_upper[i] is None:
            continue
        f_upper[i] = (b_upper[i]
                      if b_upper[i] < f_upper[i - 1] or closes[i - 1] > f_upper[i - 1]
                      else f_upper[i - 1])
        f_lower[i] = (b_lower[i]
                      if b_lower[i] > f_lower[i - 1] or closes[i - 1] < f_lower[i - 1]
                      else f_lower[i - 1])

        prev_st = st_line[i - 1]
        if prev_st == f_upper[i - 1]:      # was bearish
            if closes[i] > f_upper[i]:
                st_line[i] = f_lower[i]
                out[i] = (1, f_lower[i])
            else:
                st_line[i] = f_upper[i]
                out[i] = (-1, f_upper[i])
        else:                               # was bullish
            if closes[i] < f_lower[i]:
                st_line[i] = f_upper[i]
                out[i] = (-1, f_upper[i])
            else:
                st_line[i] = f_lower[i]
                out[i] = (1, f_lower[i])

    return out


def compute_parabolic_sar(highs: list, lows: list,
                          step: float = 0.02, max_step: float = 0.2) -> list:
    """Parabolic SAR.

    Returns list of floats (SAR value) or None.
    SAR is below price in an uptrend; above price in a downtrend.
    Compare against close: close > SAR → bullish trend.
    """
    n = len(highs)
    assert len(lows) == n, "highs/lows must be same length"
    out: list = [None] * n
    if n < 2:
        return out

    bull = True
    sar  = lows[0]
    ep   = highs[0]
    af   = step

    for i in range(1, n):
        prev_sar = sar
        if bull:
            sar = prev_sar + af * (ep - prev_sar)
            sar = min(sar, lows[i - 1])
            if i >= 2:
                sar = min(sar, lows[i - 2])
            if lows[i] < sar:
                bull = False
                sar  = ep
                ep   = lows[i]
                af   = step
            else:
                if highs[i] > ep:
                    ep = highs[i]
                    af = min(af + step, max_step)
        else:
            sar = prev_sar + af * (ep - prev_sar)
            sar = max(sar, highs[i - 1])
            if i >= 2:
                sar = max(sar, highs[i - 2])
            if highs[i] > sar:
                bull = True
                sar  = ep
                ep   = highs[i]
                af   = step
            else:
                if lows[i] < ep:
                    ep = lows[i]
                    af = min(af + step, max_step)
        out[i] = sar

    return out
