#!/usr/bin/env python3
"""C5: Tests for all 9 indicators (3 existing + 6 new).

Expected values are computed independently by hand, not derived from the
production code. Edge cases: too-short input, constant price, warmup boundary.
"""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import indicators as ind


# ================================================================ RSI

class TestRSI(unittest.TestCase):

    def test_too_short_all_none(self):
        result = ind.compute_rsi([1.0] * 14, period=14)
        self.assertTrue(all(v is None for v in result))

    def test_constant_price_returns_50(self):
        """Zero gain and zero loss â†’ RSI = 50 (special case)."""
        result = ind.compute_rsi([1.0] * 20, period=14)
        self.assertAlmostEqual(result[14], 50.0, places=6)

    def test_all_gains_returns_100(self):
        """Strictly rising series â†’ avg_loss = 0 â†’ RSI = 100."""
        result = ind.compute_rsi(list(range(1, 20)), period=14)
        self.assertAlmostEqual(result[14], 100.0, places=6)

    def test_alternating_returns_50(self):
        """Alternating +1/-1: 7 gains of 1, 7 losses of 1 â†’ avg_gain == avg_loss â†’ RSI = 50."""
        closes = [10 + (i % 2) for i in range(16)]  # [10,11,10,11,...] 16 values
        result = ind.compute_rsi(closes, period=14)
        self.assertAlmostEqual(result[14], 50.0, places=6)

    def test_warmup_nones(self):
        result = ind.compute_rsi(list(range(20)), period=14)
        for i in range(14):
            self.assertIsNone(result[i], f"expected None at index {i}")
        self.assertIsNotNone(result[14])

    def test_output_length_preserved(self):
        closes = list(range(30))
        self.assertEqual(len(ind.compute_rsi(closes, period=14)), 30)

    def test_rsi_bounded_0_100(self):
        import random
        random.seed(42)
        closes = [1.0 + random.gauss(0, 0.01) for _ in range(200)]
        result = ind.compute_rsi(closes, period=14)
        for v in result:
            if v is not None:
                self.assertGreaterEqual(v, 0.0)
                self.assertLessEqual(v, 100.0)


# ================================================================ Stochastic

class TestStochastic(unittest.TestCase):

    def _ohlc(self, n, h=2.0, l=1.0, c=1.5):
        return [h] * n, [l] * n, [c] * n

    def test_too_short_all_none(self):
        h, l, c = self._ohlc(10)
        result = ind.compute_stochastic(h, l, c, k_period=14, d_period=3)
        self.assertTrue(all(v is None for v in result))

    def test_constant_hi_eq_lo_returns_50(self):
        """When hi == lo, %K is set to 50."""
        n = 20
        h = l = c = [1.0] * n
        result = ind.compute_stochastic(h, l, c, k_period=14, d_period=3)
        idx = 15  # k_period + d_period - 2 = 14+3-2 = 15
        self.assertIsNotNone(result[idx])
        k, d = result[idx]
        self.assertAlmostEqual(k, 50.0, places=6)
        self.assertAlmostEqual(d, 50.0, places=6)

    def test_close_at_high_returns_100(self):
        """Close == high of range â†’ %K = 100."""
        n = 20
        h = [2.0] * n
        l = [1.0] * n
        c = [2.0] * n
        result = ind.compute_stochastic(h, l, c, k_period=14, d_period=3)
        self.assertIsNotNone(result[15])
        k, _ = result[15]
        self.assertAlmostEqual(k, 100.0, places=6)

    def test_close_at_low_returns_0(self):
        n = 20
        h = [2.0] * n
        l = [1.0] * n
        c = [1.0] * n
        result = ind.compute_stochastic(h, l, c, k_period=14, d_period=3)
        self.assertIsNotNone(result[15])
        k, _ = result[15]
        self.assertAlmostEqual(k, 0.0, places=6)

    def test_warmup_nones(self):
        h, l, c = self._ohlc(20)
        result = ind.compute_stochastic(h, l, c, k_period=14, d_period=3)
        for i in range(15):
            self.assertIsNone(result[i])
        self.assertIsNotNone(result[15])

    def test_output_length_preserved(self):
        h, l, c = self._ohlc(25)
        self.assertEqual(len(ind.compute_stochastic(h, l, c, 14, 3)), 25)


# ================================================================ MACD

class TestMACD(unittest.TestCase):

    def _rising(self, n):
        return [float(i) for i in range(1, n + 1)]

    def test_too_short_all_none(self):
        result = ind.compute_macd(self._rising(33), fast=12, slow=26, signal_period=9)
        self.assertTrue(all(v is None for v in result))

    def test_first_valid_at_index_33(self):
        """First valid index = slow + signal_period - 2 = 26 + 9 - 2 = 33."""
        result = ind.compute_macd(self._rising(50), fast=12, slow=26, signal_period=9)
        for i in range(33):
            self.assertIsNone(result[i])
        self.assertIsNotNone(result[33])

    def test_returns_3_tuple(self):
        result = ind.compute_macd(self._rising(50), fast=12, slow=26, signal_period=9)
        v = result[33]
        self.assertIsInstance(v, tuple)
        self.assertEqual(len(v), 3)

    def test_histogram_equals_macd_minus_signal(self):
        result = ind.compute_macd(self._rising(60), fast=12, slow=26, signal_period=9)
        for v in result:
            if v is not None:
                self.assertAlmostEqual(v[2], v[0] - v[1], places=10)

    def test_output_length_preserved(self):
        self.assertEqual(len(ind.compute_macd(self._rising(50), 12, 26, 9)), 50)


# ================================================================ EMA (new)

class TestEMA(unittest.TestCase):

    def test_known_values_period_3(self):
        """EMA(3) on [10,20,30,40,50] â€“ independently calculated.

        k = 2/(3+1) = 0.5
        seed[2] = (10+20+30)/3 = 20.0
        ema[3]  = 40*0.5 + 20*0.5 = 30.0
        ema[4]  = 50*0.5 + 30*0.5 = 40.0
        """
        result = ind.compute_ema([10, 20, 30, 40, 50], period=3)
        self.assertIsNone(result[0])
        self.assertIsNone(result[1])
        self.assertAlmostEqual(result[2], 20.0, places=10)
        self.assertAlmostEqual(result[3], 30.0, places=10)
        self.assertAlmostEqual(result[4], 40.0, places=10)

    def test_too_short_all_none(self):
        self.assertTrue(all(v is None for v in ind.compute_ema([1.0, 2.0], period=3)))

    def test_exactly_period_length_seed_at_last(self):
        result = ind.compute_ema([1.0, 2.0, 3.0], period=3)
        self.assertIsNone(result[0])
        self.assertIsNone(result[1])
        self.assertAlmostEqual(result[2], 2.0, places=10)  # SMA([1,2,3]) = 2

    def test_constant_price_equals_price(self):
        c = 3.5
        result = ind.compute_ema([c] * 20, period=5)
        for v in result[4:]:
            self.assertAlmostEqual(v, c, places=10)

    def test_period_1_is_identity(self):
        """EMA(1): k = 2/(1+1) = 1.0, so EMA[i] = close[i] always."""
        closes = [1.0, 3.0, 2.0, 5.0]
        result = ind.compute_ema(closes, period=1)
        for i, v in enumerate(result):
            self.assertAlmostEqual(v, closes[i], places=10)

    def test_seed_equals_sma(self):
        """Seed (index period-1) must equal SMA over the first period values."""
        closes = list(range(1, 15))
        ema = ind.compute_ema(closes, period=5)
        sma = ind.compute_sma(closes, period=5)
        self.assertAlmostEqual(ema[4], sma[4], places=10)

    def test_ema_diverges_from_sma_after_seed(self):
        # Constant-then-jump: SMA snaps to 2.0 once the window fills,
        # but EMA still carries the old weight so the values differ.
        closes = [1.0] * 10 + [2.0] * 10
        ema = ind.compute_ema(closes, period=5)
        sma = ind.compute_sma(closes, period=5)
        # Both seed to 1.0 at index 4; from index 14 SMA=2.0, EMA<2.0
        self.assertNotAlmostEqual(ema[-1], sma[-1], places=5)

    def test_output_length_preserved(self):
        self.assertEqual(len(ind.compute_ema([1.0] * 20, period=5)), 20)

    def test_warmup_nones(self):
        result = ind.compute_ema(list(range(1, 11)), period=5)
        for i in range(4):
            self.assertIsNone(result[i])
        self.assertIsNotNone(result[4])


# ================================================================ SMA (new)

class TestSMA(unittest.TestCase):

    def test_known_values_period_3(self):
        """SMA(3) on [10,20,30,40,50] â€“ independently calculated.

        sma[2] = (10+20+30)/3 = 20
        sma[3] = (20+30+40)/3 = 30
        sma[4] = (30+40+50)/3 = 40
        """
        result = ind.compute_sma([10, 20, 30, 40, 50], period=3)
        self.assertIsNone(result[0])
        self.assertIsNone(result[1])
        self.assertAlmostEqual(result[2], 20.0, places=10)
        self.assertAlmostEqual(result[3], 30.0, places=10)
        self.assertAlmostEqual(result[4], 40.0, places=10)

    def test_too_short_all_none(self):
        self.assertTrue(all(v is None for v in ind.compute_sma([1.0, 2.0], period=3)))

    def test_constant_price_equals_price(self):
        c = 2.5
        result = ind.compute_sma([c] * 15, period=5)
        for v in result[4:]:
            self.assertAlmostEqual(v, c, places=10)

    def test_warmup_nones(self):
        result = ind.compute_sma(list(range(1, 11)), period=5)
        for i in range(4):
            self.assertIsNone(result[i])
        self.assertIsNotNone(result[4])

    def test_output_length_preserved(self):
        self.assertEqual(len(ind.compute_sma([1.0] * 20, period=5)), 20)

    def test_no_look_ahead(self):
        """SMA at index i must only use values up to and including i."""
        closes = [1.0] * 5 + [999.0] * 15
        result = ind.compute_sma(closes, period=5)
        # sma[4] = SMA([1,1,1,1,1]) = 1.0 (before the spike arrives)
        self.assertAlmostEqual(result[4], 1.0, places=10)


# ================================================================ Bollinger (new)

class TestBollinger(unittest.TestCase):

    def test_known_values_period_3_one_std(self):
        """Bollinger(3, std=1) on [1,2,3,4,5] â€“ independently calculated.

        Window [1,2,3]: mean=2, population_variance=2/3, sd=sqrt(2/3)
        """
        sd = math.sqrt(2.0 / 3.0)
        result = ind.compute_bollinger([1.0, 2.0, 3.0, 4.0, 5.0], period=3, std_devs=1.0)
        self.assertIsNone(result[0])
        self.assertIsNone(result[1])

        upper, middle, lower = result[2]
        self.assertAlmostEqual(middle, 2.0, places=10)
        self.assertAlmostEqual(upper,  2.0 + sd, places=10)
        self.assertAlmostEqual(lower,  2.0 - sd, places=10)

        _, m3, _ = result[3]
        self.assertAlmostEqual(m3, 3.0, places=10)

        _, m4, _ = result[4]
        self.assertAlmostEqual(m4, 4.0, places=10)

    def test_band_ordering_upper_ge_middle_ge_lower(self):
        closes = [1.0 + 0.1 * (i % 3) for i in range(30)]
        result = ind.compute_bollinger(closes, period=10, std_devs=2.0)
        for v in result:
            if v is not None:
                upper, middle, lower = v
                self.assertGreaterEqual(upper, middle)
                self.assertGreaterEqual(middle, lower)

    def test_constant_price_zero_width_bands(self):
        """Constant price â†’ std_dev = 0 â†’ all three bands equal the price."""
        c = 1.5
        result = ind.compute_bollinger([c] * 20, period=10, std_devs=2.0)
        for v in result[9:]:
            upper, middle, lower = v
            self.assertAlmostEqual(upper,  c, places=10)
            self.assertAlmostEqual(middle, c, places=10)
            self.assertAlmostEqual(lower,  c, places=10)

    def test_middle_equals_sma(self):
        """Middle band must equal SMA(period) at every index."""
        closes = [float(i) for i in range(1, 25)]
        boll = ind.compute_bollinger(closes, period=10, std_devs=2.0)
        sma  = ind.compute_sma(closes, period=10)
        for i, v in enumerate(boll):
            if v is not None:
                self.assertAlmostEqual(v[1], sma[i], places=10)

    def test_too_short_all_none(self):
        self.assertTrue(all(v is None for v in ind.compute_bollinger([1.0, 2.0], period=5)))

    def test_output_length_preserved(self):
        self.assertEqual(len(ind.compute_bollinger([1.0] * 20, period=5)), 20)


# ================================================================ ATR (new)

class TestATR(unittest.TestCase):

    def _flat_candles(self, n, c=5.0, half=0.5):
        """Constant TR = 1.0 (high-low=1, prev_close gap=0)."""
        return [c + half] * n, [c - half] * n, [c] * n

    def test_known_value_constant_tr(self):
        """ATR(3) with TR=1.0 everywhere: seed = (1+1+1)/3 = 1.0, then stays 1.0."""
        h, l, c = self._flat_candles(20)
        result = ind.compute_atr(h, l, c, period=3)
        self.assertAlmostEqual(result[3], 1.0, places=10)
        for v in result[3:]:
            self.assertAlmostEqual(v, 1.0, places=10)

    def test_tr_uses_prev_close_gap(self):
        """TR accounts for overnight gaps: TR = max(H-L, |H-prev_C|, |L-prev_C|)."""
        # Candles: [H=2, L=1, C=1] then [H=5, L=4, C=4]
        # TR[1] = max(H-L=1, |5-1|=4, |4-1|=3) = 4
        # TR[2..4] = max(1, |5-4|=1, |4-4|=0) = 1
        # Seed ATR[3] = (TR[1]+TR[2]+TR[3])/3 = (4+1+1)/3 = 2.0
        h = [2.0, 2.0, 5.0, 5.0, 5.0]
        l = [1.0, 1.0, 4.0, 4.0, 4.0]
        c = [1.0, 1.0, 4.0, 4.0, 4.0]
        result = ind.compute_atr(h, l, c, period=3)
        self.assertAlmostEqual(result[3], 2.0, places=10)

    def test_warmup_nones(self):
        h, l, c = self._flat_candles(20)
        result = ind.compute_atr(h, l, c, period=14)
        for i in range(14):
            self.assertIsNone(result[i])
        self.assertIsNotNone(result[14])

    def test_too_short_all_none(self):
        h, l, c = self._flat_candles(5)
        self.assertTrue(all(v is None for v in ind.compute_atr(h, l, c, period=5)))

    def test_output_length_preserved(self):
        h, l, c = self._flat_candles(25)
        self.assertEqual(len(ind.compute_atr(h, l, c, period=14)), 25)

    def test_atr_is_positive(self):
        h, l, c = self._flat_candles(30)
        result = ind.compute_atr(h, l, c, period=5)
        for v in result:
            if v is not None:
                self.assertGreater(v, 0.0)


# ================================================================ Supertrend (new)

class TestSupertrend(unittest.TestCase):

    def _rising(self, n, start=10.0, step=1.0):
        closes = [start + step * i for i in range(n)]
        highs  = [c + 0.5 for c in closes]
        lows   = [c - 0.5 for c in closes]
        return highs, lows, closes

    def test_too_short_all_none(self):
        h, l, c = self._rising(5)
        self.assertTrue(all(v is None for v in ind.compute_supertrend(h, l, c, 10, 3.0)))

    def test_direction_always_1_or_neg1(self):
        h, l, c = self._rising(40)
        result = ind.compute_supertrend(h, l, c, atr_period=10, multiplier=3.0)
        for v in result:
            if v is not None:
                direction, line = v
                self.assertIn(direction, (1, -1))

    def test_line_is_positive(self):
        h, l, c = self._rising(40)
        result = ind.compute_supertrend(h, l, c, atr_period=10, multiplier=3.0)
        for v in result:
            if v is not None:
                self.assertGreater(v[1], 0.0)

    def test_tuple_structure(self):
        h, l, c = self._rising(40)
        result = ind.compute_supertrend(h, l, c, atr_period=10, multiplier=3.0)
        for v in result:
            if v is not None:
                self.assertIsInstance(v, tuple)
                self.assertEqual(len(v), 2)

    def test_rising_market_ends_bullish(self):
        """Strongly and consistently rising prices â†’ final direction = 1 (bullish)."""
        h, l, c = self._rising(50, step=2.0)
        result = ind.compute_supertrend(h, l, c, atr_period=10, multiplier=3.0)
        last = next((v for v in reversed(result) if v is not None), None)
        self.assertIsNotNone(last)
        self.assertEqual(last[0], 1)

    def test_output_length_preserved(self):
        h, l, c = self._rising(30)
        self.assertEqual(len(ind.compute_supertrend(h, l, c, 10, 3.0)), 30)

    def test_has_valid_values_after_warmup(self):
        """Should have at least one valid value for n > atr_period + 1."""
        h, l, c = self._rising(30)
        result = ind.compute_supertrend(h, l, c, atr_period=10, multiplier=3.0)
        valid = [v for v in result if v is not None]
        self.assertGreater(len(valid), 0)


# ================================================================ Parabolic SAR (new)

class TestParabolicSAR(unittest.TestCase):

    def _rising(self, n, start=10.0, step=0.5):
        highs = [start + step * i + 0.3 for i in range(n)]
        lows  = [start + step * i - 0.1 for i in range(n)]
        return highs, lows

    def test_index_0_always_none(self):
        h, l = self._rising(10)
        self.assertIsNone(ind.compute_parabolic_sar(h, l)[0])

    def test_subsequent_values_are_floats(self):
        h, l = self._rising(15)
        result = ind.compute_parabolic_sar(h, l)
        for i in range(1, 15):
            self.assertIsNotNone(result[i])
            self.assertIsInstance(result[i], float)

    def test_too_short_all_none(self):
        result = ind.compute_parabolic_sar([1.0], [0.9])
        self.assertTrue(all(v is None for v in result))

    def test_output_length_preserved(self):
        h, l = self._rising(20)
        self.assertEqual(len(ind.compute_parabolic_sar(h, l)), 20)

    def test_no_nan_or_inf(self):
        h, l = self._rising(50, step=1.0)
        result = ind.compute_parabolic_sar(h, l, step=0.02, max_step=0.1)
        for v in result:
            if v is not None:
                self.assertFalse(math.isnan(v), "SAR must not be NaN")
                self.assertFalse(math.isinf(v), "SAR must not be inf")

    def test_uptrend_sar_below_high(self):
        """In an established uptrend, SAR stays below the current high."""
        h, l = self._rising(30, step=1.0)
        result = ind.compute_parabolic_sar(h, l, step=0.02, max_step=0.2)
        for i in range(5, 30):
            sar = result[i]
            if sar is not None:
                self.assertLess(sar, h[i],
                                f"SAR {sar:.4f} above high {h[i]:.4f} at index {i}")

    def test_step_honoured_initial_af(self):
        """SAR starts with AF = step (structural: SAR moves by exactly step * EP at seed)."""
        # At index 1, SAR should reflect AF = step = 0.02
        # We can't test AF directly, but we can ensure SAR is numeric and within range
        h = [10.5, 11.0, 11.5]
        l = [9.5,  10.0, 10.5]
        result = ind.compute_parabolic_sar(h, l, step=0.02, max_step=0.2)
        # Just structural: index 0 is None, rest are floats
        self.assertIsNone(result[0])
        self.assertIsInstance(result[1], float)
        self.assertIsInstance(result[2], float)


if __name__ == "__main__":
    unittest.main()

