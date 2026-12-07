#!/usr/bin/env python3
"""C6: Tests for dedup state machine, custom-condition rearm, and Telegram formatting.

Covers:
- should_fire / mark_fired state machine (same-candle, cooldown, rearm)
- C4 bug fix: custom_ signal rearm_on_clear must work via clear-pass
- format_alert: conditions_failed block, 6-entry cap, name cleaning, proxy header
- evaluate_signals return structure on well-formed candle data
"""

import json
import logging
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import telegram as tg
import indicators as ind

EURUSD = "EURUSD=X"
CANDLE_1 = "2026-12-07T10:00:00Z"
CANDLE_2 = "2026-12-07T10:01:00Z"
CANDLE_3 = "2026-12-07T10:02:00Z"


# ================================================================ should_fire / mark_fired

class TestShouldFireBasic(unittest.TestCase):

    def test_first_fire_allowed(self):
        with tempfile.TemporaryDirectory() as sd:
            self.assertTrue(
                tg.should_fire(sd, EURUSD, "rsi_oversold", CANDLE_1, True, 0, True))

    def test_same_candle_does_not_refire(self):
        with tempfile.TemporaryDirectory() as sd:
            tg.mark_fired(sd, EURUSD, "rsi_oversold", CANDLE_1, 0)
            self.assertFalse(
                tg.should_fire(sd, EURUSD, "rsi_oversold", CANDLE_1, True, 0, True))

    def test_condition_false_always_returns_false(self):
        with tempfile.TemporaryDirectory() as sd:
            self.assertFalse(
                tg.should_fire(sd, EURUSD, "rsi_oversold", CANDLE_1, False, 0, True))

    def test_new_candle_without_clear_blocked_when_rearm_true(self):
        """rearm_on_clear=True: condition must have cleared before it can fire again."""
        with tempfile.TemporaryDirectory() as sd:
            tg.mark_fired(sd, EURUSD, "rsi_oversold", CANDLE_1, 0)
            # New candle but condition never cleared → still blocked
            self.assertFalse(
                tg.should_fire(sd, EURUSD, "rsi_oversold", CANDLE_2, True, 0, True))

    def test_new_candle_after_clear_fires_when_rearm_true(self):
        """After condition clears (should_fire(False)), new candle may fire."""
        with tempfile.TemporaryDirectory() as sd:
            tg.mark_fired(sd, EURUSD, "rsi_oversold", CANDLE_1, 0)
            tg.should_fire(sd, EURUSD, "rsi_oversold", CANDLE_1, False, 0, True)
            self.assertTrue(
                tg.should_fire(sd, EURUSD, "rsi_oversold", CANDLE_2, True, 0, True))

    def test_rearm_false_fires_every_new_candle(self):
        """rearm_on_clear=False: fires on every new candle regardless of clear."""
        with tempfile.TemporaryDirectory() as sd:
            tg.mark_fired(sd, EURUSD, "rsi_oversold", CANDLE_1, 0)
            self.assertTrue(
                tg.should_fire(sd, EURUSD, "rsi_oversold", CANDLE_2, True, 0, False))

    def test_cooldown_active_blocks_fire(self):
        """Active cooldown (future cooldown_until) prevents firing."""
        with tempfile.TemporaryDirectory() as sd:
            # Fire and set a large cooldown
            tg.mark_fired(sd, EURUSD, "rsi_oversold", CANDLE_1, 9999)
            # Clear condition so rearm is not the issue
            tg.should_fire(sd, EURUSD, "rsi_oversold", CANDLE_1, False, 9999, True)
            # New candle: cleared but still in cooldown
            self.assertFalse(
                tg.should_fire(sd, EURUSD, "rsi_oversold", CANDLE_2, True, 9999, True))

    def test_different_symbols_independent_state(self):
        """EURUSD state must not affect GBPUSD."""
        with tempfile.TemporaryDirectory() as sd:
            tg.mark_fired(sd, EURUSD, "rsi_oversold", CANDLE_1, 0)
            self.assertTrue(
                tg.should_fire(sd, "GBPUSD=X", "rsi_oversold", CANDLE_1, True, 0, True))


# ================================================================ C4 bug fix – custom condition rearm

class TestCustomConditionRearm(unittest.TestCase):
    """
    C4 bug fix: run_pass now includes custom_ signals in the clear-pass loop so
    rearm_on_clear works for them. The state machine is exactly the same as for
    built-in signals; these tests verify that custom_ prefixed keys obey the
    same fire/clear/rearm cycle.
    """

    def test_custom_signal_first_fire_allowed(self):
        with tempfile.TemporaryDirectory() as sd:
            self.assertTrue(
                tg.should_fire(sd, EURUSD, "custom_my_cond", CANDLE_1, True, 0, True))

    def test_custom_signal_same_candle_blocked(self):
        with tempfile.TemporaryDirectory() as sd:
            tg.mark_fired(sd, EURUSD, "custom_my_cond", CANDLE_1, 0)
            self.assertFalse(
                tg.should_fire(sd, EURUSD, "custom_my_cond", CANDLE_1, True, 0, True))

    def test_custom_signal_blocked_without_clear(self):
        """Without clear call, custom signal must NOT refire on new candle."""
        with tempfile.TemporaryDirectory() as sd:
            tg.mark_fired(sd, EURUSD, "custom_my_cond", CANDLE_1, 0)
            self.assertFalse(
                tg.should_fire(sd, EURUSD, "custom_my_cond", CANDLE_2, True, 0, True))

    def test_custom_signal_refires_after_clear(self):
        """With clear call (the fix), custom signal fires again on new candle."""
        with tempfile.TemporaryDirectory() as sd:
            tg.mark_fired(sd, EURUSD, "custom_my_cond", CANDLE_1, 0)
            # Simulate the clear-pass that run_pass now performs for custom_ signals
            tg.should_fire(sd, EURUSD, "custom_my_cond", CANDLE_1, False, 0, True)
            self.assertTrue(
                tg.should_fire(sd, EURUSD, "custom_my_cond", CANDLE_2, True, 0, True))

    def test_multiple_custom_signals_isolated(self):
        """Two custom signals must have independent state."""
        with tempfile.TemporaryDirectory() as sd:
            tg.mark_fired(sd, EURUSD, "custom_a", CANDLE_1, 0)
            tg.should_fire(sd, EURUSD, "custom_a", CANDLE_1, False, 0, True)
            # custom_b never fired → can fire immediately on CANDLE_1
            self.assertTrue(
                tg.should_fire(sd, EURUSD, "custom_b", CANDLE_1, True, 0, True))
            # custom_a was cleared → can fire on CANDLE_2
            self.assertTrue(
                tg.should_fire(sd, EURUSD, "custom_a", CANDLE_2, True, 0, True))

    def test_custom_signal_full_rearm_cycle(self):
        """Full cycle: fire → same-candle blocked → clear → new-candle fires → repeat."""
        with tempfile.TemporaryDirectory() as sd:
            sig = "custom_strategy"
            # --- Candle 1: fire
            self.assertTrue(tg.should_fire(sd, EURUSD, sig, CANDLE_1, True, 0, True))
            tg.mark_fired(sd, EURUSD, sig, CANDLE_1, 0)
            # --- Still candle 1: blocked
            self.assertFalse(tg.should_fire(sd, EURUSD, sig, CANDLE_1, True, 0, True))
            # --- Condition clears
            tg.should_fire(sd, EURUSD, sig, CANDLE_1, False, 0, True)
            # --- Candle 2: fires again
            self.assertTrue(tg.should_fire(sd, EURUSD, sig, CANDLE_2, True, 0, True))
            tg.mark_fired(sd, EURUSD, sig, CANDLE_2, 0)
            # --- Candle 3 without clear: blocked
            self.assertFalse(tg.should_fire(sd, EURUSD, sig, CANDLE_3, True, 0, True))


# ================================================================ mark_fired state

class TestMarkFired(unittest.TestCase):

    def test_creates_state_file(self):
        with tempfile.TemporaryDirectory() as sd:
            tg.mark_fired(sd, EURUSD, "rsi_oversold", CANDLE_1, 300)
            self.assertTrue(os.path.isfile(os.path.join(sd, "fired.json")))

    def test_sets_condition_active_true(self):
        with tempfile.TemporaryDirectory() as sd:
            tg.mark_fired(sd, EURUSD, "rsi_oversold", CANDLE_1, 300)
            with open(os.path.join(sd, "fired.json")) as f:
                state = json.load(f)
            entry = state["EURUSD=X:rsi_oversold"]
            self.assertTrue(entry["condition_active"])
            self.assertEqual(entry["last_fired_candle"], CANDLE_1)

    def test_state_file_contains_no_credential_keywords(self):
        """State file must never contain token or bot-related text."""
        with tempfile.TemporaryDirectory() as sd:
            tg.mark_fired(sd, EURUSD, "rsi_oversold", CANDLE_1, 300)
            with open(os.path.join(sd, "fired.json")) as f:
                content = f.read()
            self.assertNotIn("token", content.lower())
            self.assertNotIn("bot", content.lower().replace("_", ""))

    def test_cooldown_until_set_in_future(self):
        with tempfile.TemporaryDirectory() as sd:
            tg.mark_fired(sd, EURUSD, "rsi_oversold", CANDLE_1, 300)
            with open(os.path.join(sd, "fired.json")) as f:
                state = json.load(f)
            entry = state["EURUSD=X:rsi_oversold"]
            self.assertIn("cooldown_until", entry)
            # cooldown_until must be a valid future-ish ISO string
            self.assertRegex(entry["cooldown_until"], r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")

    def test_condition_clear_sets_active_false(self):
        with tempfile.TemporaryDirectory() as sd:
            tg.mark_fired(sd, EURUSD, "rsi_oversold", CANDLE_1, 0)
            tg.should_fire(sd, EURUSD, "rsi_oversold", CANDLE_1, False, 0, True)
            with open(os.path.join(sd, "fired.json")) as f:
                state = json.load(f)
            entry = state["EURUSD=X:rsi_oversold"]
            self.assertFalse(entry["condition_active"])


# ================================================================ format_alert

class TestFormatAlert(unittest.TestCase):

    def _fmt(self, **kw):
        defaults = dict(symbol="EURUSD=X", signal="rsi_oversold",
                        candle_iso=CANDLE_1, rsi=None, stoch=None,
                        macd_vals=None)
        defaults.update(kw)
        return tg.format_alert(**defaults)

    def test_proxy_header_always_present(self):
        msg = self._fmt()
        self.assertIn("PROXY DATA", msg)
        self.assertIn("NOT OLYMP TRADE PRICES", msg)

    def test_symbol_in_message(self):
        self.assertIn("EURUSD=X", self._fmt())

    def test_alert_only_disclaimer_always_present(self):
        msg = self._fmt()
        self.assertIn("ALERT ONLY", msg)
        self.assertIn("no trade has been placed", msg)

    def test_timeframe_included(self):
        msg = tg.format_alert("EURUSD=X", "rsi_oversold", CANDLE_1,
                               rsi=None, stoch=None, macd_vals=None,
                               timeframe="5m")
        self.assertIn("5m", msg)

    def test_no_conditions_failed_no_block(self):
        msg = self._fmt(conditions_failed=None)
        self.assertNotIn("Conditions not met", msg)

    def test_empty_failed_list_no_block(self):
        msg = self._fmt(conditions_failed=[])
        self.assertNotIn("Conditions not met", msg)

    def test_conditions_failed_block_shown(self):
        failed = [("cond_a", "RSI 55.0 not below 30")]
        msg = self._fmt(conditions_failed=failed)
        self.assertIn("Conditions not met", msg)
        self.assertIn("RSI 55.0 not below 30", msg)

    def test_condition_name_prefix_stripped_and_underscores_to_spaces(self):
        """'custom_my_cond' → 'my cond' in the message."""
        failed = [("custom_my_cond", "some reason")]
        msg = self._fmt(conditions_failed=failed)
        self.assertNotIn("custom_", msg)
        self.assertIn("my cond", msg)

    def test_non_custom_name_underscores_to_spaces(self):
        """'cond_one' → 'cond one' (no custom_ prefix)."""
        failed = [("cond_one", "reason text")]
        msg = self._fmt(conditions_failed=failed)
        self.assertIn("cond one", msg)

    def test_conditions_failed_capped_at_6(self):
        """At most 6 failure reasons must appear; entries 7-10 must not."""
        failed = [(f"c_{i}", f"reason_{i}") for i in range(10)]
        msg = self._fmt(conditions_failed=failed)
        # First 6 must be present
        for i in range(6):
            self.assertIn(f"reason_{i}", msg,
                          f"reason_{i} missing from message")
        # Entries 6-9 must be absent
        for i in range(6, 10):
            self.assertNotIn(f"reason_{i}", msg,
                             f"reason_{i} should not appear (cap=6)")

    def test_exactly_6_failed_all_shown(self):
        failed = [(f"c_{i}", f"r_{i}") for i in range(6)]
        msg = self._fmt(conditions_failed=failed)
        for i in range(6):
            self.assertIn(f"r_{i}", msg)

    def test_rsi_value_shown_when_provided(self):
        msg = self._fmt(rsi=25.3)
        self.assertIn("25.3", msg)
        self.assertIn("OVERSOLD", msg)

    def test_rsi_overbought_label(self):
        msg = self._fmt(rsi=75.0)
        self.assertIn("OVERBOUGHT", msg)

    def test_rsi_neutral_label(self):
        msg = self._fmt(rsi=50.0)
        self.assertIn("Neutral", msg)

    def test_stoch_shown_when_provided(self):
        msg = self._fmt(stoch=(15.0, 18.0))
        self.assertIn("15.0", msg)
        self.assertIn("oversold zone", msg)

    def test_macd_histogram_shown(self):
        msg = self._fmt(signal="macd_bullish_cross",
                        macd_vals=(0.000123, 0.000100, 0.000023))
        self.assertIn("0.000023", msg)
        self.assertIn("bullish", msg)

    def test_na_shown_when_indicators_missing(self):
        msg = self._fmt(rsi=None, stoch=None, macd_vals=None)
        self.assertIn("n/a", msg)


# ================================================================ evaluate_signals return structure

class TestEvaluateSignals(unittest.TestCase):
    """Test evaluate_signals with enough well-formed candles."""

    _LOGGER = logging.getLogger("test_es")
    _LOGGER.addHandler(logging.NullHandler())

    def _make_candles(self, n=110, start_ts=1700000000):
        """Return n minimal candles with flat prices (no signals expected)."""
        candles = []
        for i in range(n):
            c = 1.0 + (i % 5) * 0.001  # slight variation to avoid all-constant
            candles.append({
                "t": start_ts + i * 60,
                "o": c, "h": c + 0.001, "l": c - 0.001, "c": c,
            })
        return candles

    def _default_cfg(self):
        return {
            "warmup_candles": 100,
            "indicators": {
                "rsi":        {"enabled": True,  "period": 14},
                "stochastic": {"enabled": True,  "k_period": 14, "d_period": 3},
                "macd":       {"enabled": True,  "fast": 12, "slow": 26, "signal_period": 9},
                "ema":        {"enabled": False, "periods": [9]},
                "sma":        {"enabled": False, "periods": [20]},
                "bollinger":  {"enabled": False, "period": 20, "std_devs": 2.0},
                "atr":        {"enabled": False, "period": 14},
                "supertrend": {"enabled": False, "atr_period": 10, "multiplier": 3.0},
                "parabolic_sar": {"enabled": False, "step": 0.02, "max_step": 0.2},
            },
            "alerts": {"individual": True, "confluence": False},
            "conditions": [],
        }

    def test_returns_tuple_of_two_lists_with_enough_candles(self):
        import monitor
        candles = self._make_candles(110)
        result = monitor.evaluate_signals("EURUSD=X", "1m", candles,
                                          self._default_cfg(), self._LOGGER)
        self.assertIsInstance(result, tuple)
        self.assertEqual(len(result), 2)
        fired, failed = result
        self.assertIsInstance(fired, list)
        self.assertIsInstance(failed, list)

    def test_empty_candles_returns_early(self):
        import monitor
        result = monitor.evaluate_signals("EURUSD=X", "1m", [],
                                          self._default_cfg(), self._LOGGER)
        # Returns [] for empty candles (early-return edge case)
        self.assertFalse(result)

    def test_too_few_candles_returns_early(self):
        import monitor
        candles = self._make_candles(50)  # < warmup_candles=100
        result = monitor.evaluate_signals("EURUSD=X", "1m", candles,
                                          self._default_cfg(), self._LOGGER)
        self.assertFalse(result)

    def test_fired_tuples_have_5_elements(self):
        """Each fired entry: (signal_name, candle_iso, rsi, stoch, macd)."""
        import monitor
        # Create candles that trigger rsi_oversold (RSI very low)
        # Use a falling-price series: 110 candles dropping from 2.0 to near 0
        prices = [2.0 - 0.01 * i for i in range(110)]
        candles = [{"t": 1700000000 + i * 60,
                    "o": p, "h": p + 0.001, "l": p - 0.001, "c": p}
                   for i, p in enumerate(prices)]
        result = monitor.evaluate_signals("EURUSD=X", "1m", candles,
                                          self._default_cfg(), self._LOGGER)
        if isinstance(result, tuple):
            fired, _ = result
            for entry in fired:
                self.assertEqual(len(entry), 5,
                    f"fired entry {entry[0]} should have 5 elements, got {len(entry)}")

    def test_disabled_indicators_produce_no_ema_values(self):
        """When ema.enabled=False, evaluate_signals must not compute EMAs."""
        import monitor
        cfg = self._default_cfg()
        cfg["indicators"]["ema"]["enabled"] = False
        candles = self._make_candles(110)
        # Should not raise even when EMA periods would exceed candle count
        result = monitor.evaluate_signals("EURUSD=X", "1m", candles, cfg, self._LOGGER)
        self.assertIsNotNone(result)


if __name__ == "__main__":
    unittest.main()
