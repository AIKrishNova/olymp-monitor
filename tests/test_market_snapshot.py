"""Stage D3 tests: structured market snapshot creation and validation.

No network, no Anthropic API calls. Candles are synthetic fixtures with a
fixed 'now' so freshness checks are deterministic.
"""

from __future__ import annotations

import copy
import json
import logging
import math
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(_ROOT))

import market_snapshot as ms
from market_snapshot import (
    SnapshotError, build_snapshot, collect_indicators, data_source_for,
    find_sensitive_content, snapshot_to_json, validate_snapshot,
)

NOW = 1_800_000_000          # fixed "now" (UTC epoch), aligned to minutes
TF = "1m"


def make_candles(n=120, tf_secs=60, end_close=NOW - 30, base=1.1, step=0.0002):
    """n completed candles; the last one closed at end_close."""
    last_open = end_close - tf_secs
    out = []
    for i in range(n):
        t = last_open - (n - 1 - i) * tf_secs
        o = base + math.sin(i / 5.0) * 0.01 + i * step
        c = o + (0.0005 if i % 2 else -0.0004)
        out.append({"t": int(t), "o": o, "h": max(o, c) + 0.0003,
                    "l": min(o, c) - 0.0003, "c": c, "v": 0.0})
    return out


def cfg(**extra):
    base = {
        "warmup_candles": 100,
        "feed": "yahoo",
        "indicators": {"rsi": {"enabled": True}, "stochastic": {"enabled": True},
                       "macd": {"enabled": True}},
        "unsupported_instruments": [
            {"symbol": "TPL2023_X"}, {"symbol": "ASIA_X"}, {"symbol": "EURUSD_OTC"}],
    }
    base.update(extra)
    return base


IND = {"rsi": 45.2, "stochastic": (33.1, 40.0), "macd": (0.0001, 0.00005, 0.00005)}


def build(**kw):
    args = dict(symbol="EURUSD=X", timeframe=TF, candles=make_candles(),
                indicators=dict(IND), cfg=cfg(), data_source="proxy",
                signals=[], conditions_failed=[], now=NOW)
    args.update(kw)
    return build_snapshot(args.pop("symbol"), args.pop("timeframe"),
                          args.pop("candles"), args.pop("indicators"),
                          args.pop("cfg"), **args)


class TestValidSnapshot(unittest.TestCase):
    def test_ok_structure(self):
        r = build()
        self.assertTrue(r["ok"], r)
        s = r["snapshot"]
        for k in ("schema_version", "generated_at", "instrument", "timeframe",
                  "data_source", "freshness", "ohlc", "indicators",
                  "indicators_unavailable", "conditions", "python_signal"):
            self.assertIn(k, s)
        self.assertEqual(s["instrument"], "EURUSD=X")
        self.assertEqual(s["timeframe"], "1m")

    def test_timestamps_and_freshness(self):
        s = build()["snapshot"]
        self.assertEqual(s["freshness"]["status"], "fresh")
        self.assertEqual(s["freshness"]["age_seconds"], 30)
        self.assertTrue(s["generated_at"].endswith("Z"))
        self.assertTrue(s["freshness"]["last_candle_close"].endswith("Z"))

    def test_ohlc_bounded_default(self):
        s = build()["snapshot"]
        self.assertEqual(s["ohlc"]["candles_available"], 120)
        self.assertEqual(s["ohlc"]["candles_included"], 20)
        self.assertEqual(len(s["ohlc"]["rows"]), 20)

    def test_ohlc_bound_configurable_and_hard_capped(self):
        s = build(cfg=cfg(market_snapshot={"max_candles": 5}))["snapshot"]
        self.assertEqual(len(s["ohlc"]["rows"]), 5)
        r = build(cfg=cfg(market_snapshot={"max_candles": 10_000, "max_chars": 8000}))
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(r["snapshot"]["ohlc"]["rows"]), ms._HARD_MAX_CANDLES)

    def test_ohlc_values_come_from_input(self):
        candles = make_candles()
        s = build(candles=candles)["snapshot"]
        win = candles[-20:]
        self.assertEqual(s["ohlc"]["rows"][-1][0], candles[-1]["t"])
        self.assertAlmostEqual(s["ohlc"]["window_high"], max(c["h"] for c in win), places=5)
        self.assertAlmostEqual(s["ohlc"]["window_low"], min(c["l"] for c in win), places=5)
        self.assertAlmostEqual(s["ohlc"]["last_close"], candles[-1]["c"], places=5)

    def test_indicators_passed_through(self):
        s = build()["snapshot"]
        self.assertAlmostEqual(s["indicators"]["rsi"], 45.2)
        self.assertEqual(s["indicators"]["stochastic"], {"k": 33.1, "d": 40.0})
        self.assertEqual(set(s["indicators"]["macd"]), {"line", "signal", "histogram"})
        self.assertEqual(s["indicators_unavailable"], [])

    def test_missing_indicator_reported_not_invented(self):
        ind = dict(IND, rsi=None)
        s = build(indicators=ind)["snapshot"]
        self.assertIsNone(s["indicators"]["rsi"])
        self.assertEqual(s["indicators_unavailable"], ["rsi"])

    def test_optional_indicators_only_when_given(self):
        s = build()["snapshot"]
        for k in ("ema", "sma", "bollinger", "atr", "supertrend", "parabolic_sar"):
            self.assertNotIn(k, s["indicators"])

    def test_optional_indicators_validated(self):
        ind = dict(IND, ema={9: 1.1, 21: 1.09}, bollinger=(1.2, 1.1, 1.0), atr=0.001,
                   supertrend=(1, 1.05), parabolic_sar=1.08)
        s = build(indicators=ind)["snapshot"]
        self.assertEqual(s["indicators"]["supertrend"]["direction"], "bullish")
        self.assertEqual(set(s["indicators"]["ema"]), {"9", "21"})

    def test_deterministic_json(self):
        a = snapshot_to_json(build()["snapshot"])
        b = snapshot_to_json(build()["snapshot"])
        self.assertEqual(a, b)
        json.loads(a)

    def test_within_size_limit(self):
        s = build()["snapshot"]
        self.assertLessEqual(len(snapshot_to_json(s)), ms._DEFAULTS["max_chars"])

    def test_other_timeframes(self):
        r = build(timeframe="5m", candles=make_candles(tf_secs=300))
        self.assertTrue(r["ok"], r)


class TestRejection(unittest.TestCase):
    def assertRejected(self, r, code):
        self.assertFalse(r["ok"])
        self.assertIsNone(r["snapshot"])
        self.assertIn(code, r["errors"])

    def test_stale(self):
        self.assertRejected(build(now=NOW + 3 * 3600), "stale_data")

    def test_stale_respects_config_override(self):
        self.assertRejected(build(cfg=cfg(max_candle_age_minutes=0.1), now=NOW + 60),
                            "stale_data")

    def test_missing_candles(self):
        self.assertRejected(build(candles=[]), "missing_candles")
        self.assertRejected(build(candles=None), "missing_candles")

    def test_insufficient_candles(self):
        self.assertRejected(build(candles=make_candles(50)), "insufficient_candles")

    def test_open_candle_rejected(self):
        self.assertRejected(build(candles=make_candles(end_close=NOW + 120)),
                            "incomplete_candle")

    def test_malformed_candles(self):
        for mutate in (lambda c: c.update(o=None), lambda c: c.update(c="1.1"),
                       lambda c: c.update(h=float("nan")), lambda c: c.update(t="x"),
                       lambda c: c.pop("l"), lambda c: c.update(t=True),
                       lambda c: c.update(v=-1)):
            candles = make_candles()
            mutate(candles[60])
            self.assertRejected(build(candles=candles), "malformed_candle")

    def test_invalid_candles(self):
        candles = make_candles(); candles[10]["h"] = candles[10]["l"] - 0.1
        self.assertRejected(build(candles=candles), "invalid_candle")
        candles = make_candles(); candles[10]["o"] = -1.0
        self.assertRejected(build(candles=candles), "invalid_candle")
        candles = make_candles(); candles[11]["t"] = candles[10]["t"]
        self.assertRejected(build(candles=candles), "invalid_candle")

    def test_non_dict_candle(self):
        candles = make_candles(); candles[5] = [1, 2, 3]
        self.assertRejected(build(candles=candles), "malformed_candle")

    def test_indicators_missing_entirely(self):
        self.assertRejected(build(indicators=None), "missing_indicators")
        self.assertRejected(build(indicators={"rsi": None, "stochastic": None,
                                              "macd": None}), "missing_indicators")

    def test_malformed_or_invalid_indicators(self):
        self.assertRejected(build(indicators=dict(IND, rsi="45")), "malformed_indicator")
        self.assertRejected(build(indicators=dict(IND, rsi=float("inf"))), "malformed_indicator")
        self.assertRejected(build(indicators=dict(IND, rsi=150)), "invalid_indicator")
        self.assertRejected(build(indicators=dict(IND, stochastic=(10,))), "malformed_indicator")
        self.assertRejected(build(indicators=dict(IND, stochastic=(10, None))),
                            "malformed_indicator")
        self.assertRejected(build(indicators=dict(IND, macd=(1, 2))), "malformed_indicator")
        self.assertRejected(build(indicators=dict(IND, bollinger=(1.0, 1.1, 1.2))),
                            "invalid_indicator")
        self.assertRejected(build(indicators=dict(IND, supertrend=(0, 1.0))),
                            "malformed_indicator")

    def test_invalid_identity(self):
        self.assertRejected(build(symbol="../etc"), "invalid_symbol")
        self.assertRejected(build(symbol=None), "invalid_symbol")
        self.assertRejected(build(timeframe="2m"), "invalid_timeframe")
        self.assertRejected(build(data_source="live"), "invalid_data_source")
        self.assertRejected(build(data_source=None), "invalid_data_source")

    def test_malformed_conditions(self):
        self.assertRejected(build(signals="rsi"), "malformed_conditions")
        self.assertRejected(build(conditions_failed=[("only_name",)]), "malformed_conditions")
        self.assertRejected(build(signals=[(None,)]), "malformed_conditions")

    def test_bad_snapshot_config(self):
        self.assertRejected(build(cfg=cfg(market_snapshot={"max_candles": "lots"})),
                            "invalid_config")

    def test_too_large(self):
        self.assertRejected(build(cfg=cfg(market_snapshot={"max_candles": 50,
                                                           "max_chars": 500})),
                            "snapshot_too_large")


class TestUnsupportedInstruments(unittest.TestCase):
    def test_each_unsupported_excluded(self):
        for sym in ("TPL2023_X", "ASIA_X", "EURUSD_OTC", "eurusd_otc"):
            r = build(symbol=sym)
            self.assertEqual(r["status"], "unsupported", sym)
            self.assertIsNone(r["snapshot"])
            self.assertEqual(r["errors"], ["unsupported_instrument"])

    def test_regular_eurusd_not_confused_with_otc(self):
        self.assertTrue(build(symbol="EURUSD=X")["ok"])

    def test_string_form_unsupported_list(self):
        r = build(symbol="ABC", cfg=cfg(unsupported_instruments=["ABC"]))
        self.assertEqual(r["status"], "unsupported")


class TestDataSources(unittest.TestCase):
    def test_labels_distinct(self):
        notices = set()
        for src in ("proxy", "sample", "official"):
            s = build(data_source=src)["snapshot"]
            self.assertEqual(s["data_source"]["type"], src)
            self.assertEqual(s["data_source"]["is_official"], src == "official")
            notices.add(s["data_source"]["notice"])
        self.assertEqual(len(notices), 3)

    def test_proxy_notice_disclaims_olymp(self):
        n = build()["snapshot"]["data_source"]["notice"]
        self.assertIn("PROXY", n)
        self.assertIn("NOT Olymp Trade", n)

    def test_data_source_for(self):
        self.assertEqual(data_source_for({"feed": "yahoo"}), "proxy")
        self.assertEqual(data_source_for({"feed": "yahoo"}, offline=True), "sample")
        self.assertEqual(data_source_for({}, simulate=True), "sample")
        self.assertEqual(data_source_for({"feed": "other"}), "proxy")
        self.assertEqual(data_source_for({"feed": "other", "market_snapshot":
                                          {"official_feed_confirmed": True}}), "official")
        # yahoo can never be relabelled official
        self.assertEqual(data_source_for({"feed": "yahoo", "market_snapshot":
                                          {"official_feed_confirmed": True}}), "proxy")

    def test_tampered_label_rejected(self):
        s = build()["snapshot"]
        s["data_source"]["is_official"] = True
        with self.assertRaises(SnapshotError) as cm:
            validate_snapshot(s, cfg())
        self.assertEqual(cm.exception.code, "invalid_data_source")


class TestSignalAuthority(unittest.TestCase):
    def test_no_signals_not_eligible(self):
        ps = build()["snapshot"]["python_signal"]
        self.assertEqual(ps, {"authority": "python_engine", "eligible": False, "signals": []})

    def test_engine_signals_make_eligible(self):
        sig = [("rsi_oversold", "2027-01-15T08:00:00Z", 25.0, None, None),
               ("custom_eurusd_rsi_oversold_1m", "x", 25.0, None, None)]
        s = build(signals=sig, conditions_failed=[("eurusd_macd_bull_1m",
                                                   "MACD hist not crossing")])["snapshot"]
        self.assertTrue(s["python_signal"]["eligible"])
        self.assertEqual(s["conditions"]["passed"],
                         ["custom_eurusd_rsi_oversold_1m", "rsi_oversold"])
        self.assertEqual(s["conditions"]["failed"][0]["name"], "eurusd_macd_bull_1m")

    def test_tampered_eligibility_rejected(self):
        s = build()["snapshot"]
        s["python_signal"]["eligible"] = True
        with self.assertRaises(SnapshotError) as cm:
            validate_snapshot(s, cfg())
        self.assertEqual(cm.exception.code, "invalid_signal_authority")

    def test_tampered_authority_rejected(self):
        s = build()["snapshot"]
        s["python_signal"]["authority"] = "claude"
        with self.assertRaises(SnapshotError):
            validate_snapshot(s, cfg())

    def test_condition_text_sanitised_and_bounded(self):
        fails = [("cond name " * 60, "reason\n<script>") for _ in range(40)]
        s = build(conditions_failed=fails,
                  cfg=cfg(market_snapshot={"max_chars": 8000}))
        self.assertTrue(s["ok"], s)
        f = s["snapshot"]["conditions"]["failed"]
        self.assertLessEqual(len(f), ms._MAX_CONDITIONS)
        self.assertNotIn("\n", f[0]["reason"])
        self.assertLessEqual(len(f[0]["name"]), ms._MAX_TEXT)


class TestSecurity(unittest.TestCase):
    # Synthetic secret-shaped strings, assembled at runtime so no literal
    # credential-looking value is stored in the repository.
    SECRETS = (
        "-".join(("sk", "ant", "api03", "T" * 24)),                 # Anthropic-key shape
        str(10 ** 8 + 23456789) + ":" + "F" * 6 + "x" * 29,          # Telegram bot-token shape
        ".".join(("eyJ" + "a" * 20, "eyJ" + "b" * 30, "c" * 12)),    # JWT shape
    )

    def test_no_secret_fields_in_valid_snapshot(self):
        s = build()["snapshot"]
        self.assertEqual(find_sensitive_content(s), [])

    def test_config_secrets_never_copied(self):
        c = cfg(telegram={"token": self.SECRETS[1]}, api_key=self.SECRETS[0],
                supabase={"service_role_key": self.SECRETS[2]})
        r = build(cfg=c)
        self.assertTrue(r["ok"])
        text = snapshot_to_json(r["snapshot"])
        for sec in self.SECRETS:
            self.assertNotIn(sec, text)

    def test_env_secrets_never_read(self):
        with patch.dict("os.environ", {"ANTHROPIC_API_KEY": self.SECRETS[0],
                                       "TELEGRAM_BOT_TOKEN": self.SECRETS[1]}):
            text = snapshot_to_json(build()["snapshot"])
        for sec in self.SECRETS:
            self.assertNotIn(sec, text)

    def test_secret_in_condition_text_rejected(self):
        for sec in self.SECRETS:
            r = build(conditions_failed=[("leak", sec)])
            self.assertFalse(r["ok"], sec)
            self.assertIn("sensitive_content", r["errors"])

    def test_forbidden_keys_detected(self):
        for k in ("api_key", "token", "cookie", "password", "account_id", "chat_id",
                  "session", "Authorization"):
            self.assertTrue(find_sensitive_content({"x": {k: 1}}), k)

    def test_extra_fields_rejected(self):
        s = build()["snapshot"]
        s["cookies"] = "a=b"
        with self.assertRaises(SnapshotError):
            validate_snapshot(s, cfg())

    def test_no_secret_in_logs(self):
        logger = logging.getLogger("snap-test")
        with self.assertLogs(logger, level="INFO") as cm:
            build(conditions_failed=[("leak", self.SECRETS[0])], logger=logger)
        self.assertNotIn(self.SECRETS[0], "\n".join(cm.output))


class TestIndependenceAndIsolation(unittest.TestCase):
    def test_does_not_import_claude_analyst(self):
        import ast
        tree = ast.parse((_ROOT / "market_snapshot.py").read_text(encoding="utf-8"))
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                mods.add((node.module or "").split(".")[0])
        for banned in ("claude_analyst", "urllib", "http", "socket", "requests",
                       "telegram", "supabase_publisher", "api_server", "os"):
            self.assertNotIn(banned, mods)

    def test_no_network_during_build(self):
        with patch("urllib.request.urlopen", side_effect=AssertionError("network")):
            self.assertTrue(build()["ok"])

    def test_never_raises_on_garbage(self):
        for args in ((None, None, None, None, None), (1, 2, 3, 4, 5),
                     ("EURUSD=X", "1m", [object()] * 200, object(), [])):
            r = build_snapshot(*args, data_source=object())
            self.assertFalse(r["ok"])

    def test_internal_error_contained(self):
        logger = logging.getLogger("snap-iso")
        with patch.object(ms, "_ohlc_summary", side_effect=RuntimeError("boom")):
            with self.assertLogs(logger, level="WARNING") as cm:
                r = build(logger=logger)
        self.assertEqual(r["status"], "error")
        self.assertEqual(r["errors"], ["internal_error"])
        self.assertIn("monitoring unaffected", cm.output[0])

    def test_inputs_not_mutated(self):
        candles = make_candles(); ind = dict(IND); c = cfg()
        before = copy.deepcopy((candles, ind, c))
        build(candles=candles, indicators=ind, cfg=c)
        self.assertEqual(before, (candles, ind, c))

    def test_monitor_module_untouched(self):
        import monitor
        self.assertFalse(hasattr(monitor, "market_snapshot"))


class TestCollectIndicators(unittest.TestCase):
    def test_matches_indicators_module(self):
        import indicators as ind
        candles = make_candles()
        got = collect_indicators(candles, cfg())
        closes = [c["c"] for c in candles]
        self.assertEqual(got["rsi"], ind.compute_rsi(closes, 14)[-1])
        self.assertEqual(got["macd"], ind.compute_macd(closes)[-1])
        r = build(candles=candles, indicators=got)
        self.assertTrue(r["ok"], r)

    def test_disabled_core_is_none_and_optional_omitted(self):
        c = cfg(); c["indicators"]["rsi"]["enabled"] = False
        got = collect_indicators(make_candles(), c)
        self.assertIsNone(got["rsi"])
        self.assertNotIn("ema", got)
        s = build(indicators=got, cfg=c)["snapshot"]
        self.assertNotIn("rsi", s["indicators_unavailable"])  # disabled != unavailable

    def test_optional_enabled_validates(self):
        c = cfg(); c["indicators"].update({
            "ema": {"enabled": True, "periods": [9, 21]},
            "bollinger": {"enabled": True}, "atr": {"enabled": True},
            "supertrend": {"enabled": True}, "parabolic_sar": {"enabled": True}})
        got = collect_indicators(make_candles(), c)
        r = build(indicators=got, cfg=c)
        self.assertTrue(r["ok"], r)

    def test_empty_candles(self):
        self.assertEqual(collect_indicators([], cfg()),
                         {"rsi": None, "stochastic": None, "macd": None})


if __name__ == "__main__":
    unittest.main()
