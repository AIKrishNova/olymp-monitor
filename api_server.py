#!/usr/bin/env python3
"""Lightweight HTTP API server for the Olymp Monitor dashboard.

Runs in a background daemon thread alongside the main monitor loop.
Provides JSON endpoints so the web dashboard can poll live engine state
directly  -  without requiring Supabase.

Endpoints:
  GET /api/status               - Engine status and all instruments
  GET /api/snapshot?symbol=&timeframe=
  GET /api/signals?symbol=&timeframe=&limit=20
  GET /api/instruments          - Available instrument+timeframe pairs
  GET /api/health               - Simple liveness check

Security:
  - Binds to 127.0.0.1 by default (localhost only).
  - No authentication  -  intended for local use only.
  - Set "bind_host": "0.0.0.0" in config to expose on LAN (use firewall).
  - Credential values are never included in any response.
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import pathlib
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional

_TERMINAL_HTML = pathlib.Path(__file__).with_name("terminal.html")

PROXY_NOTICE = "PROXY DATA - NOT OLYMP TRADE PRICES"
_DEFAULT_PORT = 8765
_DEFAULT_HOST = "127.0.0.1"


# ---------------------------------------------------------------- state

class EngineState:
    """Thread-safe container for the latest engine data per instrument+timeframe."""

    def __init__(self, unsupported_instruments: list | None = None):
        self._lock = threading.Lock()
        self._instruments: dict[str, dict] = {}  # key: "SYMBOL|TIMEFRAME"
        self._signals: dict[str, list] = {}       # key: "SYMBOL|TIMEFRAME"
        self._started_at = _now_iso()
        self._engine_version = "1.0.0"
        self._unsupported: list = list(unsupported_instruments or [])

    def _key(self, symbol: str, timeframe: str) -> str:
        return f"{symbol}|{timeframe}"

    def update(self, symbol: str, timeframe: str, candles: list,
               rsi: float | None, stoch: tuple | None, macd: tuple | None,
               signals: list, status: str = "ok",
               error_message: str | None = None) -> None:
        key = self._key(symbol, timeframe)
        last_candle = None
        if candles:
            c = candles[-1]
            last_candle = {
                "t": c["t"],
                "iso": _ts_to_iso(c["t"]),
                "o": c["o"], "h": c["h"], "l": c["l"], "c": c["c"],
                "v": c.get("v", 0),
            }
        snapshot = {
            "symbol": symbol,
            "timeframe": timeframe,
            "status": status,
            "error_message": error_message,
            "last_updated": _now_iso(),
            "candle_count": len(candles),
            "last_candle": last_candle,
            "rsi": round(rsi, 4) if rsi is not None else None,
            "stoch_k": round(stoch[0], 4) if stoch else None,
            "stoch_d": round(stoch[1], 4) if stoch else None,
            "macd_line":   round(macd[0], 8) if macd else None,
            "macd_signal": round(macd[1], 8) if macd else None,
            "macd_hist":   round(macd[2], 8) if macd else None,
            "proxy_notice": PROXY_NOTICE,
        }
        sig_rows = []
        for sig_name, candle_iso, r, s, m in signals:
            sig_rows.append({
                "signal_name": sig_name,
                "candle_iso": candle_iso,
                "rsi": round(r, 4) if r is not None else None,
                "stoch_k": round(s[0], 4) if s else None,
                "stoch_d": round(s[1], 4) if s else None,
                "macd_hist": round(m[2], 8) if m else None,
                "proxy_notice": PROXY_NOTICE,
            })
        with self._lock:
            self._instruments[key] = snapshot
            # Prepend new signals to history (keep last 100 per instrument)
            existing = self._signals.get(key, [])
            self._signals[key] = (sig_rows + existing)[:100]

    def get_snapshot(self, symbol: str, timeframe: str) -> dict | None:
        key = self._key(symbol, timeframe)
        with self._lock:
            return dict(self._instruments.get(key, {})) or None

    def get_signals(self, symbol: str, timeframe: str, limit: int = 20) -> list:
        key = self._key(symbol, timeframe)
        with self._lock:
            return list(self._signals.get(key, []))[:limit]

    def get_status(self) -> dict:
        with self._lock:
            return {
                "started_at": self._started_at,
                "engine_version": self._engine_version,
                "current_time": _now_iso(),
                "proxy_notice": PROXY_NOTICE,
                "instruments": list(self._instruments.values()),
                "unsupported_instruments": list(self._unsupported),
            }

    def get_instruments(self) -> list:
        with self._lock:
            return [
                {"symbol": v["symbol"], "timeframe": v["timeframe"],
                 "status": v["status"], "last_updated": v["last_updated"]}
                for v in self._instruments.values()
            ]


# ---------------------------------------------------------------- HTTP handler

class _Handler(BaseHTTPRequestHandler):

    # engine_state is injected via server attribute
    @property
    def _state(self) -> EngineState:
        return self.server.engine_state  # type: ignore[attr-defined]

    def log_message(self, fmt, *args):
        pass  # Silence default HTTP logging; engine logger handles it

    def _send_json(self, data: dict | list, status: int = 200) -> None:
        body = json.dumps(data, indent=2).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, msg: str, status: int = 400) -> None:
        self._send_json({"error": msg}, status)

    def _send_html_file(self, path: pathlib.Path) -> None:
        try:
            body = path.read_bytes()
        except OSError:
            self._send_error_json("terminal.html not found", 404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/")
        params = urllib.parse.parse_qs(parsed.query)

        def _p(key: str, default: str = "") -> str:
            vals = params.get(key)
            return vals[0] if vals else default

        try:
            if path in ("", "/", "/terminal"):
                self._send_html_file(_TERMINAL_HTML)

            elif path == "/api/health":
                self._send_json({"ok": True, "time": _now_iso()})

            elif path == "/api/status":
                self._send_json(self._state.get_status())

            elif path == "/api/instruments":
                self._send_json(self._state.get_instruments())

            elif path == "/api/snapshot":
                symbol = _p("symbol")
                timeframe = _p("timeframe", "1m")
                if not symbol:
                    self._send_error_json("symbol parameter required")
                    return
                snap = self._state.get_snapshot(symbol, timeframe)
                if snap is None:
                    self._send_error_json(
                        f"No data for {symbol} [{timeframe}]", 404)
                    return
                self._send_json(snap)

            elif path == "/api/signals":
                symbol = _p("symbol")
                timeframe = _p("timeframe", "1m")
                try:
                    limit = min(int(_p("limit", "20")), 100)
                except ValueError:
                    limit = 20
                if not symbol:
                    self._send_error_json("symbol parameter required")
                    return
                self._send_json(
                    self._state.get_signals(symbol, timeframe, limit))

            else:
                self._send_error_json(f"Unknown endpoint: {path}", 404)

        except Exception as exc:
            self._send_error_json(f"Internal error: {type(exc).__name__}", 500)


# ---------------------------------------------------------------- server

class EngineAPIServer:
    """HTTP API server that wraps EngineState and runs in a background thread."""

    def __init__(self, state: EngineState, host: str = _DEFAULT_HOST,
                 port: int = _DEFAULT_PORT, logger: logging.Logger | None = None):
        self.state = state
        self.host = host
        self.port = port
        self.logger = logger or logging.getLogger("olymp-monitor.api")
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Start the HTTP server in a daemon thread. Returns immediately."""
        try:
            server = ThreadingHTTPServer((self.host, self.port), _Handler)
            server.engine_state = self.state  # type: ignore[attr-defined]
            server.daemon_threads = True
            self._server = server
            self._thread = threading.Thread(
                target=server.serve_forever, daemon=True,
                name="olymp-api-server")
            self._thread.start()
            self.logger.info(
                "api-server: listening on http://%s:%d  [local only]",
                self.host, self.port)
        except OSError as exc:
            self.logger.warning(
                "api-server: could not start on %s:%d  -  %s",
                self.host, self.port, exc)

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server = None


# ---------------------------------------------------------------- helpers

def _now_iso() -> str:
    return datetime.datetime.now(
        datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts_to_iso(ts: int) -> str:
    return datetime.datetime.fromtimestamp(
        ts, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- factory

def from_config(cfg: dict, logger: logging.Logger | None = None
                ) -> EngineAPIServer | None:
    """Create and return an EngineAPIServer if api_server.enabled in config."""
    api_cfg = cfg.get("api_server", {})
    if not api_cfg.get("enabled", False):
        return None
    state = EngineState(unsupported_instruments=cfg.get("unsupported_instruments", []))
    host = api_cfg.get("bind_host", _DEFAULT_HOST)
    port = int(api_cfg.get("port", _DEFAULT_PORT))
    return EngineAPIServer(state, host=host, port=port, logger=logger)
