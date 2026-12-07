#!/usr/bin/env python3
"""Olymp Trade Alert Monitor  -  proxy-only technical indicator alerter.

PROXY DATA NOTICE: All prices come from a free delayed public feed (Yahoo Finance).
They do NOT match Olymp Trade OTC prices. These alerts are educational proxy signals
only. Never use them as verified live Olymp Trade or OTC trading signals.

Usage:
    python monitor.py --loop           # run forever, poll every poll_seconds
    python monitor.py --once           # single pass, then exit
    python monitor.py --simulate FILE  # replay candles from FILE, then exit
    python monitor.py --dashboard-only # serve the local dashboard/API only
    python monitor.py --config PATH    # override config path
    python monitor.py --offline DIR    # read candles from DIR instead of network
"""

from __future__ import annotations

import argparse
import datetime
import json
import logging
import logging.handlers
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

import indicators as ind
import feed as fd
import telegram as tg

try:
    import supabase_publisher as _pub
    _PUB_AVAILABLE = True
except ImportError:
    _PUB_AVAILABLE = False

try:
    import api_server as _api
    _API_AVAILABLE = True
except ImportError:
    _API_AVAILABLE = False

try:
    import alert_conditions as _ac
    _AC_AVAILABLE = True
except ImportError:
    _AC_AVAILABLE = False

PROXY_NOTICE = "PROXY DATA - NOT OLYMP TRADE PRICES"
DEFAULT_CONFIG = os.path.join(_HERE, "config.json")
DEFAULT_ENV = os.path.join(_HERE, ".env")


# ---------------------------------------------------------------- config

def load_config(path: str) -> dict:
    if not os.path.isfile(path):
        example = path.replace("config.json", "config.example.json")
        raise SystemExit(
            f"Config not found: {path}\n"
            f"Copy {example} to {path} and edit it."
        )
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _normalize_watch_list(cfg: dict) -> list[dict]:
    """Return a list of {symbol, timeframe} dicts from config.

    Supports both new 'watch' list and legacy 'symbols' list.
    """
    # New format: watch list with explicit timeframes
    if "watch" in cfg and cfg["watch"]:
        result = []
        for entry in cfg["watch"]:
            if isinstance(entry, dict):
                result.append({
                    "symbol": entry["symbol"],
                    "timeframe": entry.get("timeframe", "1m"),
                })
            elif isinstance(entry, str):
                result.append({"symbol": entry, "timeframe": "1m"})
        return result

    # Legacy format: symbols list (all assumed 1m)
    symbols = cfg.get("symbols", [])
    return [{"symbol": s, "timeframe": "1m"} for s in symbols]


# ---------------------------------------------------------------- logging

def setup_logging(log_file: str, max_kb: int, backups: int) -> logging.Logger:
    os.makedirs(os.path.dirname(os.path.abspath(log_file)), exist_ok=True)
    logger = logging.getLogger("olymp-monitor")
    logger.setLevel(logging.DEBUG)

    fmt = logging.Formatter("%(asctime)sZ %(levelname)s [%(name)s] %(message)s",
                            datefmt="%Y-%m-%dT%H:%M:%S")

    fh = logging.handlers.RotatingFileHandler(
        log_file, maxBytes=max_kb * 1024, backupCount=backups, encoding="utf-8"
    )
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    sh = logging.StreamHandler(sys.stdout)
    sh.setLevel(logging.INFO)
    sh.setFormatter(fmt)
    logger.addHandler(sh)

    return logger


# ---------------------------------------------------------------- candle timestamp helper

def _candle_iso(ts: int) -> str:
    return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- signal evaluation

def evaluate_signals(symbol: str, timeframe: str, candles: list,
                     cfg: dict, logger: logging.Logger) -> list:
    """Compute indicators and return list of signal tuples.

    Returns: list of (signal_name, candle_iso, rsi, stoch, macd) tuples.
    """
    if not candles:
        return []

    warmup = cfg.get("warmup_candles", 100)
    if len(candles) < warmup:
        logger.warning("%s [%s]: only %d valid candles, need %d for warm-up  -  skipping",
                       symbol, timeframe, len(candles), warmup)
        return []

    closes = [c["c"] for c in candles]
    highs  = [c["h"] for c in candles]
    lows   = [c["l"] for c in candles]

    icfg = cfg.get("indicators", {})
    rsi_cfg   = icfg.get("rsi",        {})
    stoch_cfg = icfg.get("stochastic", {})
    macd_cfg  = icfg.get("macd",       {})

    rsi_vals   = ind.compute_rsi(closes, period=rsi_cfg.get("period", 14)) \
                 if rsi_cfg.get("enabled", True) else [None] * len(closes)
    stoch_vals = ind.compute_stochastic(highs, lows, closes,
                                        k_period=stoch_cfg.get("k_period", 14),
                                        d_period=stoch_cfg.get("d_period", 3)) \
                 if stoch_cfg.get("enabled", True) else [None] * len(closes)
    macd_vals  = ind.compute_macd(closes, fast=macd_cfg.get("fast", 12),
                                  slow=macd_cfg.get("slow", 26),
                                  signal_period=macd_cfg.get("signal_period", 9)) \
                 if macd_cfg.get("enabled", True) else [None] * len(closes)

    idx = len(candles) - 1
    if idx < 1:
        return []

    rsi   = rsi_vals[idx]
    stoch = stoch_vals[idx]
    macd  = macd_vals[idx]
    prev_macd = macd_vals[idx - 1]
    prev_stoch = stoch_vals[idx - 1] if idx > 0 else None

    latest_ts = candles[idx]["t"]
    candle_iso = _candle_iso(latest_ts)

    rsi_ob = rsi_cfg.get("overbought", 70)
    rsi_os = rsi_cfg.get("oversold", 30)
    st_ob  = stoch_cfg.get("overbought", 80)
    st_os  = stoch_cfg.get("oversold", 20)

    fired: list = []
    individual_bullish = []
    individual_bearish = []

    # --- Built-in conditions (always evaluated regardless of "conditions" config) ---

    alerts_cfg = cfg.get("alerts", {})

    # RSI
    if rsi is not None and alerts_cfg.get("individual", True):
        if rsi < rsi_os:
            fired.append(("rsi_oversold", candle_iso, rsi, stoch, macd))
            individual_bullish.append("rsi")
        elif rsi > rsi_ob:
            fired.append(("rsi_overbought", candle_iso, rsi, stoch, macd))
            individual_bearish.append("rsi")

    # Stochastic
    if stoch is not None and alerts_cfg.get("individual", True):
        k, d = stoch
        if stoch_cfg.get("enabled", True):
            if k < st_os and prev_stoch is not None and k > prev_stoch[1]:
                fired.append(("stoch_oversold_cross", candle_iso, rsi, stoch, macd))
                individual_bullish.append("stoch")
            elif k > st_ob and prev_stoch is not None and k < prev_stoch[1]:
                fired.append(("stoch_overbought_cross", candle_iso, rsi, stoch, macd))
                individual_bearish.append("stoch")

    # MACD crossover
    if macd is not None and prev_macd is not None and macd_cfg.get("enabled", True):
        curr_hist = macd[2]
        prev_hist = prev_macd[2]
        if prev_hist < 0 and curr_hist >= 0:
            fired.append(("macd_bullish_cross", candle_iso, rsi, stoch, macd))
            individual_bullish.append("macd")
        elif prev_hist > 0 and curr_hist <= 0:
            fired.append(("macd_bearish_cross", candle_iso, rsi, stoch, macd))
            individual_bearish.append("macd")

    # Confluence
    if alerts_cfg.get("confluence", False):
        if len(individual_bullish) == 3:
            fired.append(("confluence_bullish", candle_iso, rsi, stoch, macd))
        elif len(individual_bearish) == 3:
            fired.append(("confluence_bearish", candle_iso, rsi, stoch, macd))

    # --- New indicators (EMA, SMA, Bollinger, ATR, Supertrend, Parabolic SAR) ---
    icfg2     = cfg.get("indicators", {})
    ema_cfg   = icfg2.get("ema",          {})
    sma_cfg   = icfg2.get("sma",          {})
    boll_cfg  = icfg2.get("bollinger",    {})
    atr_cfg   = icfg2.get("atr",          {})
    st_cfg    = icfg2.get("supertrend",   {})
    psar_cfg  = icfg2.get("parabolic_sar",{})

    ema_values: dict = {}
    if ema_cfg.get("enabled", False):
        for period in ema_cfg.get("periods", [9, 21, 50, 200]):
            vals = ind.compute_ema(closes, period=period)
            ema_values[period] = vals[idx]

    sma_values: dict = {}
    if sma_cfg.get("enabled", False):
        for period in sma_cfg.get("periods", [20, 50, 200]):
            vals = ind.compute_sma(closes, period=period)
            sma_values[period] = vals[idx]

    bollinger_val = None
    if boll_cfg.get("enabled", False):
        boll_series = ind.compute_bollinger(
            closes,
            period=boll_cfg.get("period", 20),
            std_devs=boll_cfg.get("std_devs", 2.0))
        bollinger_val = boll_series[idx]

    atr_val = None
    if atr_cfg.get("enabled", False):
        atr_series = ind.compute_atr(highs, lows, closes,
                                     period=atr_cfg.get("period", 14))
        atr_val = atr_series[idx]

    supertrend_val = None
    if st_cfg.get("enabled", False):
        st_series = ind.compute_supertrend(
            highs, lows, closes,
            atr_period=st_cfg.get("atr_period", 10),
            multiplier=st_cfg.get("multiplier", 3.0))
        supertrend_val = st_series[idx]

    psar_val = None
    if psar_cfg.get("enabled", False):
        psar_series = ind.compute_parabolic_sar(
            highs, lows,
            step=psar_cfg.get("step", 0.02),
            max_step=psar_cfg.get("max_step", 0.2))
        psar_val = psar_series[idx]

    close_val     = closes[idx]
    prev_close_val = closes[idx - 1] if idx > 0 else None

    # --- User-configurable conditions ---
    conditions_failed: list = []
    if _AC_AVAILABLE:
        conditions_list = _ac.load_conditions(cfg)
        condition_results, conditions_failed = _ac.evaluate_conditions(
            conditions_list, symbol, timeframe,
            rsi, stoch, macd, prev_macd, prev_stoch,
            ema_values=ema_values or None,
            sma_values=sma_values or None,
            bollinger=bollinger_val,
            atr=atr_val,
            supertrend=supertrend_val,
            psar=psar_val,
            close=close_val,
            prev_close=prev_close_val,
        )
        for cr in condition_results:
            sig_name = f"custom_{cr.condition_name}"
            fired.append((sig_name, candle_iso, cr.rsi, cr.stoch, cr.macd))

    rsi_str   = f"{rsi:.1f}" if rsi is not None else "n/a"
    stoch_str = f"{stoch[0]:.1f}/{stoch[1]:.1f}" if stoch else "n/a"
    macd_str  = f"{macd[0]:.5f}" if macd else "n/a"
    logger.info("%s [%s] pass: RSI=%s Stoch=%s MACD=%s signals=%d failed_conditions=%d  [%s]",
                symbol, timeframe, rsi_str, stoch_str, macd_str,
                len(fired), len(conditions_failed), PROXY_NOTICE)

    return fired, conditions_failed


# ---------------------------------------------------------------- one-pass logic

def run_pass(symbol: str, cfg: dict, token: str, chat_id: str,
             logger: logging.Logger, offline_dir: str | None = None,
             candle_override: list | None = None,
             timeframe: str = "1m",
             api_state=None) -> int:
    """Run one monitoring pass for a symbol+timeframe. Returns count of alerts sent."""
    state_dir = cfg.get("state_dir", os.path.join(_HERE, "state"))
    dedup = cfg.get("dedup", {})
    cooldown = dedup.get("cooldown_seconds", 300)
    rearm = dedup.get("rearm_on_clear", True)
    max_age = cfg.get("max_candle_age_minutes", None)

    if candle_override is not None:
        candles = candle_override
    else:
        try:
            candles = fd.fetch_candles(symbol, timeframe=timeframe,
                                       offline_dir=offline_dir,
                                       max_age_minutes=max_age,
                                       logger=logger)
        except fd.FeedError as exc:
            logger.error("%s [%s]: feed error  -  %s", symbol, timeframe, exc)
            if _PUB_AVAILABLE:
                _pub.publish(symbol, [], [], cfg, logger,
                             status="feed_error",
                             error_message=type(exc).__name__)
            if api_state is not None:
                api_state.update(symbol, timeframe, [], None, None, None, [],
                                 status="feed_error",
                                 error_message=type(exc).__name__)
            return 0

    last_ts = fd.load_last_processed_ts(state_dir, symbol, timeframe)
    new_candles = [c for c in candles if c["t"] > last_ts]

    if not new_candles and candle_override is None:
        logger.info("%s [%s]: no new completed candles since last pass", symbol, timeframe)
        if _PUB_AVAILABLE:
            _pub.publish(symbol, candles, [], cfg, logger)
        if api_state is not None:
            # Still update state with current indicator values
            _update_api_state(api_state, symbol, timeframe, candles, [], cfg)
        return 0

    signals, conditions_failed = evaluate_signals(
        symbol, timeframe, candles, cfg, logger)

    # Update API state with latest indicators
    if api_state is not None:
        _update_api_state(api_state, symbol, timeframe, candles, signals, cfg)

    sent = 0
    for sig_name, candle_iso, rsi, stoch, macd in signals:
        condition_true = True
        sig_cooldown = cooldown
        # For custom conditions, use the condition's own cooldown if available
        if _AC_AVAILABLE and sig_name.startswith("custom_"):
            custom_conditions = _ac.load_conditions(cfg)
            cond_name = sig_name[len("custom_"):]
            matching = [c for c in custom_conditions if c.name == cond_name]
            if matching:
                sig_cooldown = matching[0].cooldown_seconds

        if tg.should_fire(state_dir, symbol, sig_name, candle_iso,
                          condition_true, sig_cooldown, rearm):
            msg = tg.format_alert(symbol, sig_name, candle_iso, rsi, stoch, macd,
                                  timeframe=timeframe,
                                  conditions_failed=conditions_failed)
            ok = tg.send(token, chat_id, msg, logger=logger)
            if ok:
                tg.mark_fired(state_dir, symbol, sig_name, candle_iso, sig_cooldown)
                sent += 1
            else:
                logger.error("%s [%s]: failed to send alert for %s",
                             symbol, timeframe, sig_name)

    # Mark signals that are NOT active (clear rearm state so they can re-fire)
    # Bug fix: include custom condition names so rearm_on_clear works for them too
    all_signal_names = [
        "rsi_oversold", "rsi_overbought",
        "stoch_oversold_cross", "stoch_overbought_cross",
        "macd_bullish_cross", "macd_bearish_cross",
        "confluence_bullish", "confluence_bearish",
    ]
    if _AC_AVAILABLE:
        all_signal_names += [
            f"custom_{c.name}"
            for c in _ac.load_conditions(cfg)
            if c.instrument == symbol and c.timeframe == timeframe
        ]
    fired_names = {s[0] for s in signals}
    latest_candle_iso = _candle_iso(candles[-1]["t"]) if candles else ""
    for sig_name in all_signal_names:
        if sig_name not in fired_names:
            tg.should_fire(state_dir, symbol, sig_name, latest_candle_iso,
                           False, cooldown, rearm)

    if candles:
        fd.save_last_processed_ts(state_dir, symbol, candles[-1]["t"], timeframe)

    if _PUB_AVAILABLE:
        _pub.publish(symbol, candles, signals, cfg, logger)

    return sent


def _update_api_state(api_state, symbol: str, timeframe: str,
                      candles: list, signals: list, cfg: dict) -> None:
    """Recompute latest indicators and push to API state (best-effort)."""
    try:
        if not candles:
            api_state.update(symbol, timeframe, [], None, None, None, signals)
            return
        import indicators as ind
        closes = [c["c"] for c in candles]
        highs  = [c["h"] for c in candles]
        lows   = [c["l"] for c in candles]
        idx    = len(candles) - 1
        icfg   = cfg.get("indicators", {})
        rsi_cfg   = icfg.get("rsi",        {})
        stoch_cfg = icfg.get("stochastic", {})
        macd_cfg  = icfg.get("macd",       {})
        rsi = ind.compute_rsi(closes, period=rsi_cfg.get("period", 14))[idx] \
            if rsi_cfg.get("enabled", True) else None
        stoch = ind.compute_stochastic(highs, lows, closes,
                                       k_period=stoch_cfg.get("k_period", 14),
                                       d_period=stoch_cfg.get("d_period", 3))[idx] \
            if stoch_cfg.get("enabled", True) else None
        macd = ind.compute_macd(closes, fast=macd_cfg.get("fast", 12),
                                slow=macd_cfg.get("slow", 26),
                                signal_period=macd_cfg.get("signal_period", 9))[idx] \
            if macd_cfg.get("enabled", True) else None
        api_state.update(symbol, timeframe, candles, rsi, stoch, macd, signals)
    except Exception:
        pass


# ---------------------------------------------------------------- simulate mode

def run_simulate(fixture_path: str, cfg: dict, token: str, chat_id: str,
                 logger: logging.Logger, timeframe: str = "1m") -> None:
    """Replay candles from fixture one by one, printing what would fire."""
    with open(fixture_path, encoding="utf-8") as fh:
        raw = json.load(fh)

    all_candles = fd.validate_candles(raw, symbol="SIMULATE",
                                      max_age_minutes=600 * 24 * 7)
    logger.info("simulate: loaded %d valid candles from %s",
                len(all_candles), fixture_path)

    watch = _normalize_watch_list(cfg)
    symbol = watch[0]["symbol"] if watch else "EURUSD=X"
    warmup = cfg.get("warmup_candles", 100)
    total_sent = 0

    for end_idx in range(warmup, len(all_candles) + 1):
        window = all_candles[:end_idx]
        sent = run_pass(symbol, cfg, token, chat_id, logger,
                        candle_override=window, timeframe=timeframe)
        total_sent += sent

    logger.info("simulate: finished  -  %d alert(s) would have fired", total_sent)


# ---------------------------------------------------------------- dashboard-only mode

def run_dashboard_only(cfg: dict, logger: logging.Logger, wait=None) -> int:
    """Serve the existing local API/dashboard only. Returns a process exit code.

    No Telegram credentials are loaded, no market data is fetched, run_pass()
    is never called and no signals are generated. The server runs until
    Ctrl+C (KeyboardInterrupt) and is then shut down cleanly.

    wait: optional blocking callable used instead of the default sleep loop
          (tests inject one; it may raise KeyboardInterrupt).
    """
    if not _API_AVAILABLE:
        logger.error("dashboard-only: api_server module unavailable")
        return 1
    srv = _api.from_config(cfg, logger)
    if srv is None:
        logger.error("dashboard-only: api_server.enabled is false in config  -  "
                     "nothing to serve")
        return 1
    srv.start()
    if getattr(srv, "_server", None) is None:
        logger.error("dashboard-only: API server failed to start on %s:%d "
                     "(port in use?)", srv.host, srv.port)
        return 1

    logger.info("dashboard-only: open http://%s:%d/  |  no market data, "
                "no signals, no Telegram  |  Ctrl+C to stop", srv.host, srv.port)
    try:
        if wait is not None:
            wait()
        else:
            while True:
                time.sleep(1)
    except KeyboardInterrupt:
        logger.info("dashboard-only: Ctrl+C received, shutting down")
    finally:
        srv.stop()
        logger.info("dashboard-only: API server stopped")
    return 0


# ---------------------------------------------------------------- main loop

def main():
    parser = argparse.ArgumentParser(description="Olymp Trade proxy alert monitor")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--loop",     action="store_true", help="poll forever")
    group.add_argument("--once",     action="store_true", help="single pass")
    group.add_argument("--simulate", metavar="FILE",      help="replay fixture file")
    group.add_argument("--dashboard-only", action="store_true",
                       help="serve the local dashboard/API only: no Telegram, "
                            "no market data, no signals")
    parser.add_argument("--config",  default=DEFAULT_CONFIG)
    parser.add_argument("--offline", default=None, metavar="DIR",
                        help="read candles from DIR/yahoo-SYMBOL.json instead of network")
    parser.add_argument("--timeframe", default=None,
                        help="override timeframe for --simulate mode (default: 1m)")
    args = parser.parse_args()

    cfg = load_config(args.config)
    log_cfg = {"log_file": cfg.get("log_file", os.path.join(_HERE, "logs", "monitor.log")),
               "max_kb":   cfg.get("log_max_kb", 512),
               "backups":  cfg.get("log_backups", 3)}
    logger = setup_logging(log_cfg["log_file"], log_cfg["max_kb"], log_cfg["backups"])

    logger.info("=" * 60)
    logger.info("olymp-monitor starting  |  %s", PROXY_NOTICE)
    logger.info("Yahoo Finance feed is a free delayed proxy. "
                "Prices do NOT match Olymp Trade OTC prices.")
    logger.info("=" * 60)

    if args.dashboard_only:
        # Must stay before credential loading: this mode needs no Telegram.
        sys.exit(run_dashboard_only(cfg, logger))

    env_file = os.path.join(_HERE, ".env")
    try:
        token, chat_id = tg.load_credentials(env_file=env_file)
        logger.info("credentials: TELEGRAM_BOT_TOKEN present, TELEGRAM_CHAT_ID present")
    except RuntimeError as exc:
        logger.error("credentials: %s", exc)
        sys.exit(1)

    watch = _normalize_watch_list(cfg)
    if not watch:
        logger.error("No symbols configured in config.json (use 'watch' or 'symbols')")
        sys.exit(1)

    logger.info("watching %d instrument(s): %s",
                len(watch),
                ", ".join(f"{w['symbol']}[{w['timeframe']}]" for w in watch))

    # Start API server if configured
    api_state = None
    if _API_AVAILABLE:
        api_srv = _api.from_config(cfg, logger)
        if api_srv is not None:
            api_srv.start()
            api_state = api_srv.state

    if args.simulate:
        sim_tf = args.timeframe or "1m"
        run_simulate(args.simulate, cfg, token, chat_id, logger, timeframe=sim_tf)
        return

    poll_seconds = cfg.get("poll_seconds", 60)

    while True:
        for w in watch:
            run_pass(w["symbol"], cfg, token, chat_id, logger,
                     offline_dir=args.offline,
                     timeframe=w["timeframe"],
                     api_state=api_state)

        if args.once:
            break

        logger.info("sleeping %d seconds until next poll", poll_seconds)
        time.sleep(poll_seconds)


if __name__ == "__main__":
    main()
