"""Tests for monitor.py --dashboard-only mode.

Proves the mode starts the existing API server without Telegram credentials,
market-data fetching, run_pass(), simulation or the polling loop, and shuts
the server down cleanly on Ctrl+C. Uses a real server bound to 127.0.0.1 on
an ephemeral port; no external network access.
"""

from __future__ import annotations

import json
import logging
import socket
import sys
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(_ROOT))

import api_server
import monitor


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _cfg(port: int, enabled: bool = True) -> dict:
    return {
        "api_server": {"enabled": enabled, "bind_host": "127.0.0.1", "port": port},
        "unsupported_instruments": [{"symbol": "EURUSD_OTC"}],
        "watch": [{"symbol": "EURUSD=X", "timeframe": "1m"}],
    }


def _get(port: int, path: str) -> dict:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
        return json.loads(r.read().decode())


def _forbidden(name):
    def _boom(*a, **k):
        raise AssertionError(f"{name} must not be called in dashboard-only mode")
    return _boom


class _Guards:
    """Patch every Telegram / market-data / signal entry point to fail loudly."""

    def __enter__(self):
        self._patches = [
            patch.object(monitor.tg, "load_credentials", _forbidden("load_credentials")),
            patch.object(monitor.tg, "send", _forbidden("telegram send")),
            patch.object(monitor.fd, "fetch_candles", _forbidden("fetch_candles")),
            patch.object(monitor, "run_pass", _forbidden("run_pass")),
            patch.object(monitor, "run_simulate", _forbidden("run_simulate")),
            patch.object(monitor, "evaluate_signals", _forbidden("evaluate_signals")),
        ]
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in reversed(self._patches):
            p.stop()


class TestRunDashboardOnly(unittest.TestCase):
    def setUp(self):
        self.logger = logging.getLogger("test-dashboard-only")

    def test_serves_api_then_stops_on_ctrl_c(self):
        port = _free_port()
        seen = {}

        def wait():
            seen["health"] = _get(port, "/api/health")
            seen["status"] = _get(port, "/api/status")
            raise KeyboardInterrupt  # simulate Ctrl+C

        with _Guards():
            code = monitor.run_dashboard_only(_cfg(port), self.logger, wait=wait)

        self.assertEqual(code, 0)
        self.assertTrue(seen["health"]["ok"])
        self.assertIn("unsupported_instruments", seen["status"])
        # Server is shut down: port is free again / connection refused.
        with self.assertRaises(OSError):
            _get(port, "/api/health")

    def test_no_telegram_credentials_needed(self):
        port = _free_port()
        with patch.dict("os.environ", {}, clear=True), _Guards():
            code = monitor.run_dashboard_only(
                _cfg(port), self.logger, wait=lambda: None)
        self.assertEqual(code, 0)

    def test_no_market_data_state_written(self):
        port = _free_port()
        with _Guards():
            def wait():
                st = _get(port, "/api/status")
                self.assertEqual(st.get("instruments", []) or [], [])
            monitor.run_dashboard_only(_cfg(port), self.logger, wait=wait)

    def test_disabled_api_server_returns_error(self):
        with _Guards(), self.assertLogs(self.logger, "ERROR"):
            code = monitor.run_dashboard_only(_cfg(_free_port(), enabled=False),
                                              self.logger, wait=lambda: None)
        self.assertEqual(code, 1)

    def test_port_in_use_returns_error(self):
        blocker = socket.socket()
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        port = blocker.getsockname()[1]
        try:
            with _Guards(), self.assertLogs(self.logger, "ERROR"):
                code = monitor.run_dashboard_only(_cfg(port), self.logger,
                                                  wait=lambda: None)
            self.assertEqual(code, 1)
        finally:
            blocker.close()

    def test_api_module_unavailable_returns_error(self):
        with patch.object(monitor, "_API_AVAILABLE", False), _Guards():
            code = monitor.run_dashboard_only(_cfg(_free_port()), self.logger,
                                              wait=lambda: None)
        self.assertEqual(code, 1)

    def test_stop_called_even_if_wait_errors(self):
        port = _free_port()
        stopped = threading.Event()
        real_stop = api_server.EngineAPIServer.stop

        def spy(self_):
            stopped.set()
            real_stop(self_)

        with patch.object(api_server.EngineAPIServer, "stop", spy), _Guards():
            with self.assertRaises(RuntimeError):
                monitor.run_dashboard_only(
                    _cfg(port), self.logger,
                    wait=lambda: (_ for _ in ()).throw(RuntimeError("x")))
        self.assertTrue(stopped.is_set())

    def test_default_wait_loop_exits_on_ctrl_c(self):
        port = _free_port()
        with _Guards(), patch.object(monitor.time, "sleep",
                                     side_effect=KeyboardInterrupt):
            code = monitor.run_dashboard_only(_cfg(port), self.logger)
        self.assertEqual(code, 0)


class TestMainDashboardOnlyFlag(unittest.TestCase):
    def _main(self, argv, cfg):
        with patch.object(sys, "argv", ["monitor.py", *argv]), \
             patch.object(monitor, "load_config", return_value=cfg), \
             patch.object(monitor, "setup_logging",
                          return_value=logging.getLogger("test-main")):
            return monitor.main()

    def test_main_routes_to_dashboard_without_credentials(self):
        cfg = _cfg(_free_port())
        with _Guards(), patch.object(monitor, "run_dashboard_only",
                                     return_value=0) as rdo:
            with self.assertRaises(SystemExit) as cm:
                self._main(["--dashboard-only"], cfg)
        self.assertEqual(cm.exception.code, 0)
        rdo.assert_called_once()

    def test_flag_is_mutually_exclusive(self):
        with self.assertRaises(SystemExit) as cm, \
             patch("sys.stderr"):
            self._main(["--dashboard-only", "--once"], _cfg(_free_port()))
        self.assertEqual(cm.exception.code, 2)

    def test_existing_once_mode_still_loads_credentials(self):
        cfg = _cfg(_free_port(), enabled=False)
        with patch.object(monitor.tg, "load_credentials",
                          return_value=("t", "c")) as lc, \
             patch.object(monitor, "run_pass", return_value=0) as rp, \
             patch.object(monitor, "run_dashboard_only") as rdo:
            self._main(["--once"], cfg)
        lc.assert_called_once()
        rp.assert_called_once()
        rdo.assert_not_called()


if __name__ == "__main__":
    unittest.main()
