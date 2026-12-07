#!/usr/bin/env python3
"""C6: Tests for alert condition evaluation.

Covers all 12 condition types, pass/fail return contract, param_period,
instrument/timeframe isolation, disabled-indicator safeguards (None data →
no failure counted), and load_conditions parsing.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from alert_conditions import (
    AlertCondition, ConditionResult, evaluate_conditions,
    load_conditions, CONDITION_TYPES,
)


# ---------------------------------------------------------------- helpers

def _cond(**kwargs):
    defaults = dict(
        name="test",
        instrument="EURUSD=X",
        timeframe="1m",
        type="rsi_threshold",
        direction="below",
        threshold=30.0,
        label="BUY",
        enabled=True,
        cooldown_seconds=300,
    )
    defaults.update(kwargs)
    return AlertCondition(**defaults)


EURUSD = "EURUSD=X"
TF = "1m"


def _eval(cond_or_list, **kw):
    conds = cond_or_list if isinstance(cond_or_list, list) else [cond_or_list]
    defaults = dict(symbol=EURUSD, timeframe=TF, rsi=None, stoch=None, macd=None)
    defaults.update(kw)
    return evaluate_conditions(conds, **defaults)


# ================================================================ registration

class TestConditionTypes(unittest.TestCase):

    def test_all_12_types_registered(self):
        expected = {
            "rsi_threshold", "stoch_crossover", "stoch_threshold",
            "macd_crossover", "confluence_bullish", "confluence_bearish",
            "ema_cross", "sma_cross", "bollinger_band",
            "atr_threshold", "supertrend_direction", "parabolic_sar",
        }
        self.assertEqual(CONDITION_TYPES, expected)

    def test_invalid_type_raises_value_error(self):
        with self.assertRaises(ValueError):
            _cond(type="unknown_type")

    def test_invalid_direction_raises_value_error(self):
        with self.assertRaises(ValueError):
            _cond(direction="sideways")

    def test_invalid_label_raises_value_error(self):
        with self.assertRaises(ValueError):
            _cond(label="HOLD")


# ================================================================ return contract

class TestReturnContract(unittest.TestCase):

    def test_returns_tuple_of_two_lists(self):
        c = _cond(type="rsi_threshold", direction="below", threshold=30.0)
        result = _eval(c, rsi=50.0)
        self.assertIsInstance(result, tuple)
        fired, failed = result
        self.assertIsInstance(fired, list)
        self.assertIsInstance(failed, list)

    def test_failed_entries_are_name_reason_tuples(self):
        c = _cond(name="my_cond", type="rsi_threshold", direction="below", threshold=30.0)
        _, failed = _eval(c, rsi=50.0)
        self.assertEqual(len(failed), 1)
        name, reason = failed[0]
        self.assertEqual(name, "my_cond")
        self.assertIsInstance(reason, str)
        self.assertGreater(len(reason), 0)

    def test_fired_result_has_correct_fields(self):
        c = _cond(name="my_buy", type="rsi_threshold", direction="below",
                  threshold=30.0, label="BUY")
        fired, _ = _eval(c, rsi=20.0)
        self.assertEqual(len(fired), 1)
        r = fired[0]
        self.assertIsInstance(r, ConditionResult)
        self.assertEqual(r.condition_name, "my_buy")
        self.assertEqual(r.label, "BUY")
        self.assertIsInstance(r.description, str)
        self.assertGreater(len(r.description), 0)

    def test_empty_conditions_returns_empty_pair(self):
        fired, failed = evaluate_conditions([], EURUSD, TF, rsi=50.0, stoch=None, macd=None)
        self.assertEqual(fired, [])
        self.assertEqual(failed, [])


# ================================================================ rsi_threshold

class TestRSIThreshold(unittest.TestCase):

    def test_below_threshold_fires(self):
        fired, failed = _eval(_cond(direction="below", threshold=30.0), rsi=25.0)
        self.assertEqual(len(fired), 1)
        self.assertEqual(len(failed), 0)

    def test_above_threshold_fires(self):
        c = _cond(direction="above", threshold=70.0)
        fired, failed = _eval(c, rsi=75.0)
        self.assertEqual(len(fired), 1)
        self.assertEqual(len(failed), 0)

    def test_equal_to_threshold_does_not_fire_below(self):
        _, failed = _eval(_cond(direction="below", threshold=30.0), rsi=30.0)
        self.assertEqual(len(failed), 1)

    def test_fail_reason_contains_rsi_value(self):
        _, failed = _eval(_cond(direction="below", threshold=30.0), rsi=55.0)
        _, reason = failed[0]
        self.assertIn("55.0", reason)

    def test_missing_rsi_no_data_no_failure(self):
        """rsi=None → data unavailable → not counted as failure."""
        fired, failed = _eval(_cond(direction="below", threshold=30.0), rsi=None)
        self.assertEqual(len(fired), 0)
        self.assertEqual(len(failed), 0)


# ================================================================ stoch_threshold

class TestStochThreshold(unittest.TestCase):

    def test_fires_when_k_below_threshold(self):
        c = _cond(type="stoch_threshold", direction="below", threshold=20.0)
        fired, _ = _eval(c, stoch=(15.0, 18.0))
        self.assertEqual(len(fired), 1)

    def test_missing_stoch_no_data(self):
        c = _cond(type="stoch_threshold", direction="below", threshold=20.0)
        fired, failed = _eval(c, stoch=None)
        self.assertEqual(len(fired) + len(failed), 0)


# ================================================================ stoch_crossover

class TestStochCrossover(unittest.TestCase):

    def test_bullish_cross_fires(self):
        c = _cond(type="stoch_crossover", direction="bullish")
        # prev K(10) < prev D(15); curr K(25) >= curr D(20) → bullish cross
        fired, _ = _eval(c, stoch=(25.0, 20.0), prev_stoch=(10.0, 15.0))
        self.assertEqual(len(fired), 1)

    def test_bearish_cross_fires(self):
        c = _cond(type="stoch_crossover", direction="bearish")
        # prev K(90) > prev D(85); curr K(78) <= curr D(82) → bearish cross
        fired, _ = _eval(c, stoch=(78.0, 82.0), prev_stoch=(90.0, 85.0))
        self.assertEqual(len(fired), 1)

    def test_no_cross_fails(self):
        c = _cond(type="stoch_crossover", direction="bullish")
        # prev K(30) > prev D(15) → was already above, no cross
        _, failed = _eval(c, stoch=(25.0, 20.0), prev_stoch=(30.0, 15.0))
        self.assertEqual(len(failed), 1)

    def test_missing_prev_stoch_no_data(self):
        c = _cond(type="stoch_crossover", direction="bullish")
        fired, failed = _eval(c, stoch=(25.0, 20.0), prev_stoch=None)
        self.assertEqual(len(fired) + len(failed), 0)


# ================================================================ macd_crossover

class TestMACDCrossover(unittest.TestCase):

    def test_bullish_cross_fires(self):
        c = _cond(type="macd_crossover", direction="bullish")
        fired, _ = _eval(c,
                         macd=(0.001, 0.0005, 0.0005),
                         prev_macd=(-0.001, -0.0005, -0.0005))
        self.assertEqual(len(fired), 1)

    def test_bearish_cross_fires(self):
        c = _cond(type="macd_crossover", direction="bearish")
        fired, _ = _eval(c,
                         macd=(-0.001, -0.0005, -0.0005),
                         prev_macd=(0.001, 0.0005, 0.0005))
        self.assertEqual(len(fired), 1)

    def test_no_cross_fails(self):
        c = _cond(type="macd_crossover", direction="bullish")
        # Both negative → no zero cross
        _, failed = _eval(c,
                          macd=(-0.0005, -0.0003, -0.0002),
                          prev_macd=(-0.001, -0.0008, -0.0002))
        self.assertEqual(len(failed), 1)

    def test_missing_prev_macd_no_data(self):
        c = _cond(type="macd_crossover", direction="bullish")
        fired, failed = _eval(c, macd=(0.001, 0.0005, 0.0005), prev_macd=None)
        self.assertEqual(len(fired) + len(failed), 0)


# ================================================================ confluence_bullish / bearish

class TestConfluence(unittest.TestCase):

    def test_confluence_bullish_all_met_fires(self):
        c = _cond(type="confluence_bullish", direction="bullish", threshold=30.0)
        fired, failed = _eval(c,
            rsi=25.0,
            stoch=(15.0, 18.0),
            macd=(0.001, 0.0, 0.001),
            prev_macd=(-0.001, 0.0, -0.001))
        self.assertEqual(len(fired), 1)
        self.assertEqual(len(failed), 0)

    def test_confluence_bullish_macd_no_cross_fails(self):
        c = _cond(type="confluence_bullish", direction="bullish", threshold=30.0)
        # prev hist already > 0 → no cross → macd_bull = False
        _, failed = _eval(c,
            rsi=25.0,
            stoch=(15.0, 18.0),
            macd=(0.001, 0.0, 0.001),
            prev_macd=(0.0005, 0.0, 0.0005))
        self.assertEqual(len(failed), 1)
        _, reason = failed[0]
        self.assertIn("MACD no cross", reason)

    def test_confluence_bearish_all_met_fires(self):
        c = _cond(type="confluence_bearish", direction="bearish", threshold=70.0)
        fired, _ = _eval(c,
            rsi=75.0,
            stoch=(85.0, 82.0),
            macd=(-0.001, 0.0, -0.001),
            prev_macd=(0.001, 0.0, 0.001))
        self.assertEqual(len(fired), 1)

    def test_confluence_bearish_partial_fails_lists_missing(self):
        c = _cond(type="confluence_bearish", direction="bearish", threshold=70.0)
        # RSI neutral → not bearish
        _, failed = _eval(c,
            rsi=50.0,
            stoch=(85.0, 82.0),
            macd=(-0.001, 0.0, -0.001),
            prev_macd=(0.001, 0.0, 0.001))
        self.assertEqual(len(failed), 1)
        _, reason = failed[0]
        self.assertIn("50.0", reason)


# ================================================================ ema_cross

class TestEMACross(unittest.TestCase):

    def test_bullish_fires_close_above_ema(self):
        c = _cond(type="ema_cross", direction="bullish", param_period=9)
        fired, _ = _eval(c, ema_values={9: 1.0500}, close=1.0510)
        self.assertEqual(len(fired), 1)
        self.assertIn("1.05100", fired[0].description)

    def test_bearish_fires_close_below_ema(self):
        c = _cond(type="ema_cross", direction="bearish", param_period=9)
        fired, _ = _eval(c, ema_values={9: 1.0500}, close=1.0490)
        self.assertEqual(len(fired), 1)

    def test_equal_to_ema_does_not_fire_bullish(self):
        c = _cond(type="ema_cross", direction="bullish", param_period=9)
        _, failed = _eval(c, ema_values={9: 1.0500}, close=1.0500)
        self.assertEqual(len(failed), 1)

    def test_fail_reason_contains_period_and_values(self):
        c = _cond(type="ema_cross", direction="bullish", param_period=9)
        _, failed = _eval(c, ema_values={9: 1.0600}, close=1.0500)
        _, reason = failed[0]
        self.assertIn("EMA(9)", reason)
        self.assertIn("1.05000", reason)

    def test_missing_period_in_ema_values_no_data(self):
        c = _cond(type="ema_cross", direction="bullish", param_period=9)
        fired, failed = _eval(c, ema_values={21: 1.05}, close=1.06)
        self.assertEqual(len(fired) + len(failed), 0)

    def test_missing_close_no_data(self):
        c = _cond(type="ema_cross", direction="bullish", param_period=9)
        fired, failed = _eval(c, ema_values={9: 1.05}, close=None)
        self.assertEqual(len(fired) + len(failed), 0)

    def test_param_period_none_defaults_to_9(self):
        c = _cond(type="ema_cross", direction="bullish")  # param_period defaults to None
        fired, _ = _eval(c, ema_values={9: 1.0500}, close=1.0510)
        self.assertEqual(len(fired), 1)

    def test_none_ema_values_dict_no_data(self):
        c = _cond(type="ema_cross", direction="bullish", param_period=9)
        fired, failed = _eval(c, ema_values=None, close=1.06)
        self.assertEqual(len(fired) + len(failed), 0)


# ================================================================ sma_cross

class TestSMACross(unittest.TestCase):

    def test_bullish_fires(self):
        c = _cond(type="sma_cross", direction="bullish", param_period=20)
        fired, _ = _eval(c, sma_values={20: 1.0500}, close=1.0510)
        self.assertEqual(len(fired), 1)

    def test_bearish_fires(self):
        c = _cond(type="sma_cross", direction="bearish", param_period=20)
        fired, _ = _eval(c, sma_values={20: 1.0500}, close=1.0490)
        self.assertEqual(len(fired), 1)

    def test_missing_period_no_data(self):
        c = _cond(type="sma_cross", direction="bullish", param_period=20)
        fired, failed = _eval(c, sma_values={50: 1.05}, close=1.06)
        self.assertEqual(len(fired) + len(failed), 0)

    def test_param_period_none_defaults_to_20(self):
        c = _cond(type="sma_cross", direction="bullish")  # param_period=None
        fired, _ = _eval(c, sma_values={20: 1.0500}, close=1.0510)
        self.assertEqual(len(fired), 1)


# ================================================================ bollinger_band

class TestBollingerBand(unittest.TestCase):

    BANDS = (1.06, 1.05, 1.04)  # (upper, middle, lower)

    def test_above_upper_fires(self):
        c = _cond(type="bollinger_band", direction="above")
        fired, _ = _eval(c, bollinger=self.BANDS, close=1.07)
        self.assertEqual(len(fired), 1)

    def test_below_lower_fires(self):
        c = _cond(type="bollinger_band", direction="below")
        fired, _ = _eval(c, bollinger=self.BANDS, close=1.03)
        self.assertEqual(len(fired), 1)

    def test_inside_band_does_not_fire(self):
        c = _cond(type="bollinger_band", direction="above")
        _, failed = _eval(c, bollinger=self.BANDS, close=1.055)
        self.assertEqual(len(failed), 1)

    def test_fail_reason_includes_upper_lower(self):
        c = _cond(type="bollinger_band", direction="above")
        _, failed = _eval(c, bollinger=self.BANDS, close=1.055)
        _, reason = failed[0]
        self.assertIn("upper", reason)
        self.assertIn("lower", reason)

    def test_missing_bollinger_no_data(self):
        c = _cond(type="bollinger_band", direction="above")
        fired, failed = _eval(c, bollinger=None, close=1.07)
        self.assertEqual(len(fired) + len(failed), 0)

    def test_missing_close_no_data(self):
        c = _cond(type="bollinger_band", direction="above")
        fired, failed = _eval(c, bollinger=self.BANDS, close=None)
        self.assertEqual(len(fired) + len(failed), 0)


# ================================================================ atr_threshold

class TestATRThreshold(unittest.TestCase):

    def test_above_fires(self):
        c = _cond(type="atr_threshold", direction="above", threshold=0.001)
        fired, _ = _eval(c, atr=0.002)
        self.assertEqual(len(fired), 1)

    def test_below_fires(self):
        c = _cond(type="atr_threshold", direction="below", threshold=0.005)
        fired, _ = _eval(c, atr=0.001)
        self.assertEqual(len(fired), 1)

    def test_equal_does_not_fire_above(self):
        c = _cond(type="atr_threshold", direction="above", threshold=0.001)
        _, failed = _eval(c, atr=0.001)
        self.assertEqual(len(failed), 1)

    def test_missing_atr_no_data(self):
        c = _cond(type="atr_threshold", direction="above", threshold=0.001)
        fired, failed = _eval(c, atr=None)
        self.assertEqual(len(fired) + len(failed), 0)


# ================================================================ supertrend_direction

class TestSupertrendDirection(unittest.TestCase):

    def test_bullish_fires_when_direction_1(self):
        c = _cond(type="supertrend_direction", direction="bullish")
        fired, _ = _eval(c, supertrend=(1, 1.0450))
        self.assertEqual(len(fired), 1)

    def test_bearish_fires_when_direction_neg1(self):
        c = _cond(type="supertrend_direction", direction="bearish")
        fired, _ = _eval(c, supertrend=(-1, 1.0550))
        self.assertEqual(len(fired), 1)

    def test_mismatch_fails_with_reason(self):
        c = _cond(type="supertrend_direction", direction="bullish")
        _, failed = _eval(c, supertrend=(-1, 1.0550))
        self.assertEqual(len(failed), 1)
        _, reason = failed[0]
        self.assertIn("bearish", reason)

    def test_missing_supertrend_no_data(self):
        c = _cond(type="supertrend_direction", direction="bullish")
        fired, failed = _eval(c, supertrend=None)
        self.assertEqual(len(fired) + len(failed), 0)


# ================================================================ parabolic_sar

class TestParabolicSARCondition(unittest.TestCase):

    def test_above_sar_fires_bullish(self):
        c = _cond(type="parabolic_sar", direction="above")
        fired, _ = _eval(c, psar=1.0450, close=1.0500)
        self.assertEqual(len(fired), 1)
        self.assertIn("bullish", fired[0].description)

    def test_below_sar_fires_bearish(self):
        c = _cond(type="parabolic_sar", direction="below")
        fired, _ = _eval(c, psar=1.0550, close=1.0500)
        self.assertEqual(len(fired), 1)
        self.assertIn("bearish", fired[0].description)

    def test_equal_to_sar_does_not_fire_above(self):
        c = _cond(type="parabolic_sar", direction="above")
        _, failed = _eval(c, psar=1.0500, close=1.0500)
        self.assertEqual(len(failed), 1)

    def test_missing_psar_no_data(self):
        c = _cond(type="parabolic_sar", direction="above")
        fired, failed = _eval(c, psar=None, close=1.05)
        self.assertEqual(len(fired) + len(failed), 0)

    def test_missing_close_no_data(self):
        c = _cond(type="parabolic_sar", direction="above")
        fired, failed = _eval(c, psar=1.04, close=None)
        self.assertEqual(len(fired) + len(failed), 0)


# ================================================================ instrument/timeframe isolation

class TestIsolation(unittest.TestCase):

    def test_different_instrument_not_evaluated(self):
        c = _cond(instrument="GBPUSD=X", type="rsi_threshold",
                  direction="below", threshold=30.0)
        fired, failed = evaluate_conditions([c], "EURUSD=X", "1m",
                                            rsi=20.0, stoch=None, macd=None)
        self.assertEqual(len(fired) + len(failed), 0)

    def test_different_timeframe_not_evaluated(self):
        c = _cond(timeframe="5m", type="rsi_threshold",
                  direction="below", threshold=30.0)
        fired, failed = evaluate_conditions([c], EURUSD, "1m",
                                            rsi=20.0, stoch=None, macd=None)
        self.assertEqual(len(fired) + len(failed), 0)

    def test_only_matching_instrument_fires(self):
        c1 = _cond(name="c1", instrument="EURUSD=X", type="rsi_threshold",
                   direction="below", threshold=30.0)
        c2 = _cond(name="c2", instrument="GBPUSD=X", type="rsi_threshold",
                   direction="below", threshold=30.0)
        fired, _ = evaluate_conditions([c1, c2], "EURUSD=X", TF,
                                       rsi=20.0, stoch=None, macd=None)
        self.assertEqual(len(fired), 1)
        self.assertEqual(fired[0].condition_name, "c1")

    def test_multiple_conditions_mix_fired_failed(self):
        c_fire = _cond(name="fire", direction="below", threshold=30.0)
        c_fail = _cond(name="fail", direction="above", threshold=70.0)
        fired, failed = evaluate_conditions([c_fire, c_fail], EURUSD, TF,
                                            rsi=20.0, stoch=None, macd=None)
        self.assertEqual(len(fired), 1)
        self.assertEqual(len(failed), 1)
        self.assertEqual(fired[0].condition_name, "fire")
        self.assertEqual(failed[0][0], "fail")


# ================================================================ load_conditions

class TestLoadConditions(unittest.TestCase):

    def _entry(self, name="cond", **overrides):
        base = dict(name=name, instrument="EURUSD=X", timeframe="1m",
                    type="rsi_threshold", direction="below",
                    threshold=30, enabled=True)
        base.update(overrides)
        return base

    def test_loads_enabled_conditions_only(self):
        cfg = {"conditions": [
            self._entry("a", enabled=True),
            self._entry("b", enabled=False),
        ]}
        conditions = load_conditions(cfg)
        self.assertEqual(len(conditions), 1)
        self.assertEqual(conditions[0].name, "a")

    def test_loads_param_period(self):
        cfg = {"conditions": [
            self._entry("ema9", type="ema_cross", direction="bullish",
                        param_period=9),
        ]}
        conditions = load_conditions(cfg)
        self.assertEqual(conditions[0].param_period, 9)

    def test_invalid_entry_skipped_silently(self):
        cfg = {"conditions": [
            self._entry("bad", type="unknown_type"),
            self._entry("good"),
        ]}
        conditions = load_conditions(cfg)
        self.assertEqual(len(conditions), 1)
        self.assertEqual(conditions[0].name, "good")

    def test_empty_config_returns_empty(self):
        self.assertEqual(load_conditions({}), [])

    def test_missing_conditions_key_returns_empty(self):
        self.assertEqual(load_conditions({"other_key": []}), [])

    def test_cooldown_seconds_loaded(self):
        cfg = {"conditions": [self._entry("x", cooldown_seconds=600)]}
        conditions = load_conditions(cfg)
        self.assertEqual(conditions[0].cooldown_seconds, 600)


if __name__ == "__main__":
    unittest.main()
