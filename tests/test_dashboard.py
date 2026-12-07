"""Stage E regression tests: data-health panel (E1) and unsupported instruments (E2).

Tests are grouped into four classes:
  TestDashboardHTML              — terminal.html structure for E1 / E2 elements
  TestUnsupportedInstrumentsConfig — config.json validation
  TestAPIServerUnsupported       — api_server.py EngineState exposes unsupported list
  TestUnsupportedSignalIsolation — unsupported symbols never appear in watch list
                                   and never reach evaluate_signals
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

# Project root is two levels up from this test file
_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(_ROOT))


# ---------------------------------------------------------------- helpers

def _html() -> str:
    return (_ROOT / "terminal.html").read_text(encoding="utf-8")


def _config() -> dict:
    """Tracked example configuration.

    Tests use config.example.json (in Git) so they are reproducible on a fresh
    clone. The private config.json is user-specific, gitignored and is checked
    separately by TestPrivateConfigSafeguards only when it exists.
    """
    with open(_ROOT / "config.example.json", encoding="utf-8") as fh:
        return json.load(fh)


# ================================================================ HTML structure

class TestDashboardHTML(unittest.TestCase):
    """terminal.html must contain all required E1 / E2 markers."""

    @classmethod
    def setUpClass(cls):
        cls.html = _html()

    # ---- E1: data-health screen ----------------------------------------

    def test_datahealth_nav_id(self):
        self.assertIn("datahealth", self.html)

    def test_datahealth_nav_label(self):
        self.assertIn("Data Health", self.html)

    def test_datahealth_section_instrument_source(self):
        self.assertIn("INSTRUMENT", self.html)
        self.assertIn("DATA SOURCE", self.html)

    def test_datahealth_section_python_engine(self):
        self.assertIn("PYTHON ENGINE", self.html)

    def test_datahealth_section_candle_data(self):
        self.assertIn("CANDLE DATA", self.html)

    def test_datahealth_section_indicator_status(self):
        self.assertIn("INDICATOR STATUS", self.html)

    def test_datahealth_section_warnings(self):
        self.assertIn("DATA WARNINGS", self.html)

    def test_datahealth_offline_state(self):
        self.assertIn("ENGINE OFFLINE", self.html)

    def test_datahealth_no_data_state(self):
        self.assertIn("NO DATA", self.html)

    def test_datahealth_stale_state(self):
        self.assertIn("STALE", self.html)

    def test_datahealth_proxy_live_state(self):
        self.assertIn("PROXY DATA — LIVE", self.html)

    def test_datahealth_proxy_disclaimer(self):
        self.assertIn("NOT OLYMP TRADE", self.html)
        self.assertIn("PROXY DATA", self.html)

    def test_datahealth_yahoo_finance_named(self):
        self.assertIn("Yahoo Finance", self.html)

    def test_datahealth_no_fabricated_values(self):
        # OTC equivalent must never be shown as available
        self.assertIn("NOT AVAILABLE", self.html)
        self.assertIn("no official feed", self.html)

    def test_datahealth_indicator_offline_placeholder(self):
        self.assertIn("-- OFFLINE", self.html)

    def test_datahealth_no_data_placeholder(self):
        self.assertIn("-- NO DATA", self.html)

    def test_datahealth_sufficient_candles_threshold(self):
        # Warmup threshold (100) must be shown
        self.assertIn("≥100", self.html)

    def test_datahealth_staleness_row(self):
        self.assertIn("Staleness", self.html)

    def test_datahealth_data_freshness_row(self):
        self.assertIn("Data Freshness", self.html)

    def test_datahealth_alert_only_warning(self):
        self.assertIn("Alert-only", self.html)
        self.assertIn("No trades are placed", self.html)

    def test_datahealth_market_hours_warning(self):
        self.assertIn("Market hours", self.html)

    def test_datahealth_advanced_indicators_disabled(self):
        for ind in ("EMA", "Bollinger Bands", "ATR", "Supertrend", "Parabolic SAR"):
            with self.subTest(indicator=ind):
                self.assertIn(ind, self.html)
        self.assertIn("disabled in config", self.html)

    # ---- E2: unsupported instrument cards ------------------------------

    def test_unsupported_tpl2023x_symbol(self):
        self.assertIn("TPL2023_X", self.html)

    def test_unsupported_tpl2023x_display_name(self):
        self.assertIn("Cricket Composite Index", self.html)

    def test_unsupported_asia_x_symbol(self):
        self.assertIn("ASIA_X", self.html)

    def test_unsupported_asia_x_display_name(self):
        self.assertIn("Asia Composite Index", self.html)

    def test_unsupported_eurusd_otc_symbol(self):
        self.assertIn("EURUSD_OTC", self.html)

    def test_unsupported_eurusd_otc_display_name(self):
        self.assertIn("EUR/USD OTC", self.html)

    def test_unsupported_label(self):
        self.assertIn("UNSUPPORTED", self.html)
        self.assertIn("OFFICIAL DATA ACCESS REQUIRED", self.html)

    def test_unsupported_signal_generation_disabled(self):
        self.assertIn("DISABLED", self.html)

    def test_unsupported_no_proxy_substitution(self):
        self.assertIn("No proxy substitution", self.html)

    def test_unsupported_eurusd_otc_distinct_from_regular(self):
        # EURUSD_OTC must be distinct from the regular EURUSD=X proxy symbol
        self.assertIn("EURUSD_OTC", self.html)
        self.assertIn("EURUSD=X", self.html)
        idx_otc = self.html.index("EURUSD_OTC")
        idx_reg = self.html.index("EURUSD=X")
        self.assertNotEqual(idx_otc, idx_reg)

    def test_unsupported_eligible_condition_explained(self):
        self.assertIn("explicitly configured", self.html)

    def test_all_11_original_screens_present(self):
        for screen_id in ("overview", "signals", "markets", "charts", "workspace",
                          "comparison", "alerts", "notifications", "history",
                          "engine", "settings"):
            with self.subTest(screen=screen_id):
                self.assertIn(f"id:'{screen_id}'", self.html)

    def test_datahealth_screen_in_nav(self):
        self.assertIn("id:'datahealth'", self.html)

    def test_proxy_banner_still_present(self):
        # Top-of-page proxy notice must not have been removed
        self.assertIn("PROXY DATA - NOT OLYMP TRADE PRICES", self.html)


# ================================================================ Config validation

class TestUnsupportedInstrumentsConfig(unittest.TestCase):
    """config.example.json must declare unsupported instruments correctly."""

    @classmethod
    def setUpClass(cls):
        cls.cfg = _config()
        cls.unsupported = cls.cfg.get("unsupported_instruments", [])

    def test_unsupported_key_exists(self):
        self.assertIn("unsupported_instruments", self.cfg)

    def test_three_unsupported_instruments(self):
        self.assertEqual(len(self.unsupported), 3)

    def test_tpl2023x_present(self):
        syms = {u["symbol"] for u in self.unsupported}
        self.assertIn("TPL2023_X", syms)

    def test_asia_x_present(self):
        syms = {u["symbol"] for u in self.unsupported}
        self.assertIn("ASIA_X", syms)

    def test_eurusd_otc_present(self):
        syms = {u["symbol"] for u in self.unsupported}
        self.assertIn("EURUSD_OTC", syms)

    def test_all_disabled(self):
        for u in self.unsupported:
            with self.subTest(symbol=u["symbol"]):
                self.assertFalse(u.get("enabled", True),
                                 f"{u['symbol']} must have enabled: false")

    def test_each_has_reason(self):
        for u in self.unsupported:
            with self.subTest(symbol=u["symbol"]):
                self.assertTrue(u.get("reason"), f"{u['symbol']} missing reason")

    def test_each_has_display_name(self):
        for u in self.unsupported:
            with self.subTest(symbol=u["symbol"]):
                self.assertTrue(u.get("display_name"),
                                f"{u['symbol']} missing display_name")

    def test_unsupported_not_in_watch_list(self):
        """Core safety: unsupported symbols must never appear in the watch list."""
        unsup_syms = {u["symbol"] for u in self.unsupported}
        watch_syms = {w["symbol"] for w in self.cfg.get("watch", [])}
        for sym in unsup_syms:
            with self.subTest(symbol=sym):
                self.assertNotIn(sym, watch_syms,
                                 f"{sym} must not be in watch list")

    def test_unsupported_not_in_legacy_symbols(self):
        unsup_syms = {u["symbol"] for u in self.unsupported}
        legacy_syms = set(self.cfg.get("symbols", []))
        for sym in unsup_syms:
            with self.subTest(symbol=sym):
                self.assertNotIn(sym, legacy_syms)

    def test_eurusd_otc_reason_references_eurusd_x(self):
        for u in self.unsupported:
            if u["symbol"] == "EURUSD_OTC":
                self.assertIn("EURUSD=X", u["reason"])
                break


# ================================================================ API server

class TestAPIServerUnsupported(unittest.TestCase):
    """EngineState must expose unsupported_instruments in its status output."""

    def _make_state(self, unsupported=None):
        from api_server import EngineState
        return EngineState(unsupported_instruments=unsupported)

    def test_default_empty_list(self):
        from api_server import EngineState
        state = EngineState()
        self.assertEqual(state.get_status()["unsupported_instruments"], [])

    def test_unsupported_instruments_in_status(self):
        insts = [{"symbol": "TPL2023_X", "enabled": False, "display_name": "Cricket"}]
        state = self._make_state(insts)
        status = state.get_status()
        self.assertIn("unsupported_instruments", status)
        self.assertEqual(status["unsupported_instruments"], insts)

    def test_unsupported_not_in_watched_instruments(self):
        """Unsupported instruments must never appear in the instruments list."""
        insts = [{"symbol": "TPL2023_X", "enabled": False}]
        state = self._make_state(insts)
        watched_syms = [i["symbol"] for i in state.get_status()["instruments"]]
        self.assertNotIn("TPL2023_X", watched_syms)

    def test_unsupported_isolated_from_snapshots(self):
        insts = [{"symbol": "EURUSD_OTC", "enabled": False}]
        state = self._make_state(insts)
        self.assertIsNone(state.get_snapshot("EURUSD_OTC", "1m"))

    def test_from_config_passes_unsupported(self):
        from api_server import from_config
        cfg = {
            "api_server": {"enabled": True},
            "unsupported_instruments": [
                {"symbol": "TPL2023_X", "enabled": False},
                {"symbol": "ASIA_X", "enabled": False},
            ],
        }
        server = from_config(cfg)
        self.assertIsNotNone(server)
        status = server.state.get_status()
        self.assertEqual(len(status["unsupported_instruments"]), 2)
        syms = {u["symbol"] for u in status["unsupported_instruments"]}
        self.assertIn("TPL2023_X", syms)
        self.assertIn("ASIA_X", syms)

    def test_from_config_no_unsupported_key(self):
        from api_server import from_config
        cfg = {"api_server": {"enabled": True}}
        server = from_config(cfg)
        self.assertIsNotNone(server)
        self.assertEqual(server.state.get_status()["unsupported_instruments"], [])

    def test_from_config_full_config(self):
        """from_config with the example config returns all 3 unsupported."""
        from api_server import from_config
        server = from_config(_config())
        self.assertIsNotNone(server)
        syms = {u["symbol"]
                for u in server.state.get_status()["unsupported_instruments"]}
        self.assertIn("TPL2023_X", syms)
        self.assertIn("ASIA_X", syms)
        self.assertIn("EURUSD_OTC", syms)

    def test_proxy_notice_still_in_status(self):
        state = self._make_state()
        self.assertIn("proxy_notice", state.get_status())


# ================================================================ Signal isolation

class TestUnsupportedSignalIsolation(unittest.TestCase):
    """Unsupported symbols must never reach evaluate_signals."""

    def _unsupported_syms(self):
        return {u["symbol"] for u in _config().get("unsupported_instruments", [])}

    def _watch_syms(self):
        return {w["symbol"] for w in _config().get("watch", [])}

    def test_no_unsupported_in_watch(self):
        overlap = self._unsupported_syms() & self._watch_syms()
        self.assertEqual(overlap, set(),
                         f"Unsupported symbols found in watch list: {overlap}")

    def test_evaluate_signals_returns_empty_for_no_candles(self):
        """evaluate_signals must return empty-compatible result for 0 candles."""
        import logging
        from monitor import evaluate_signals
        cfg = _config()
        logger = logging.getLogger("test_null")
        result = evaluate_signals("TPL2023_X", "1m", [], cfg, logger)
        # Either [] or ([], []) — both are falsy / empty
        if isinstance(result, tuple):
            fired, _ = result
            self.assertEqual(fired, [])
        else:
            self.assertEqual(result, [])

    def test_evaluate_signals_no_conditions_for_unsupported(self):
        """Config conditions target only supported (watched) instruments."""
        from alert_conditions import load_conditions
        cfg = _config()
        conditions = load_conditions(cfg)
        unsup = self._unsupported_syms()
        condition_instruments = {c.instrument for c in conditions}
        for sym in unsup:
            with self.subTest(symbol=sym):
                self.assertNotIn(sym, condition_instruments,
                                 f"Condition found for unsupported symbol {sym}")

    def test_tpl2023x_has_no_configured_conditions(self):
        from alert_conditions import load_conditions
        conditions = load_conditions(_config())
        tpl_conds = [c for c in conditions if c.instrument == "TPL2023_X"]
        self.assertEqual(tpl_conds, [])

    def test_asia_x_has_no_configured_conditions(self):
        from alert_conditions import load_conditions
        conditions = load_conditions(_config())
        asia_conds = [c for c in conditions if c.instrument == "ASIA_X"]
        self.assertEqual(asia_conds, [])

    def test_eurusd_otc_has_no_configured_conditions(self):
        from alert_conditions import load_conditions
        conditions = load_conditions(_config())
        otc_conds = [c for c in conditions if c.instrument == "EURUSD_OTC"]
        self.assertEqual(otc_conds, [])


# ================================================================ Private config (optional)

_PRIVATE_CFG = _ROOT / "config.json"


@unittest.skipUnless(_PRIVATE_CFG.is_file(),
                     "private config.json not present (fresh clone / CI)")
class TestPrivateConfigSafeguards(unittest.TestCase):
    """When a local config.json exists, it must keep the same safeguards."""

    @classmethod
    def setUpClass(cls):
        with open(_PRIVATE_CFG, encoding="utf-8") as fh:
            cls.cfg = json.load(fh)
        cls.unsupported = {u["symbol"] for u in cls.cfg.get("unsupported_instruments", [])}

    def test_all_three_unsupported_declared(self):
        self.assertTrue({"TPL2023_X", "ASIA_X", "EURUSD_OTC"} <= self.unsupported)

    def test_unsupported_all_disabled(self):
        for u in self.cfg.get("unsupported_instruments", []):
            with self.subTest(symbol=u.get("symbol")):
                self.assertFalse(u.get("enabled", False))

    def test_no_unsupported_in_watch_or_conditions(self):
        from alert_conditions import load_conditions
        watched = {w["symbol"] if isinstance(w, dict) else w
                   for w in self.cfg.get("watch", [])} | set(self.cfg.get("symbols", []))
        conds = {c.instrument for c in load_conditions(self.cfg)}
        self.assertEqual(self.unsupported & watched, set())
        self.assertEqual(self.unsupported & conds, set())


if __name__ == "__main__":
    unittest.main()
