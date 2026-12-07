# Olymp Monitor

An open-source, **alert-only** technical indicator monitor for financial markets. Runs a lightweight Python engine in the background, computes RSI, Stochastic, and MACD from public Yahoo Finance price data, and delivers configurable alerts via Telegram. A self-contained web dashboard displays live indicators, signal history, charts, and market comparison across up to 19 instruments.

---

> **PROXY DATA — NOT OLYMP TRADE PRICES**
>
> All prices are sourced from Yahoo Finance's free, delayed, public feed.
> They do **not** represent Olymp Trade OTC prices or any broker's live feed.
> This tool is for **educational purposes only**. All alerts are proxy signals.
> **This tool never executes trades. It has no connection to any broker.**

---

## Screenshots

**Overview — live KPI cards, engine status, recent signals**

![Overview dashboard](docs/screenshots/overview.png)

**Charts & Analysis — candlestick chart, indicator panels**

![Charts & Analysis](docs/screenshots/charts.png)

---

## Features

- **Zero external Python dependencies** — stdlib only (`urllib`, `http.server`, `logging`, `json`)
- **Background service** — Windows Task Scheduler or macOS LaunchAgent
- **Auto-start at login** — starts automatically after computer restart
- **Crash recovery** — restarts automatically after unexpected failures
- **10-screen web dashboard** — Overview, Signals, Markets, Charts, Comparison, Alerts, Notifications, History, Engine Monitoring, Settings
- **19 instruments** — Forex, crypto, commodities (configurable)
- **5 timeframes** — 1m, 5m, 15m, 30m, 1H, 1D
- **RSI, Stochastic, MACD** — computed from Yahoo Finance candles
- **Telegram alerts** — optional, configurable per instrument
- **Configurable alert conditions** — RSI thresholds, MACD crossovers, Stochastic crossovers, confluence signals
- **Alert-only** — no trade execution, no broker API, no account access

---

## Requirements

| Requirement | Version |
|-------------|---------|
| Python | 3.9 or later |
| Operating system | Windows 10/11 or macOS 11+ |
| Internet access | Required for Yahoo Finance price feed |
| Telegram bot | Optional (for alerts) |

No pip packages required. All Python modules are from the standard library.

---

## Quick Start

### Windows

```powershell
# 1. Clone the repository
git clone https://github.com/your-username/olymp-monitor.git
cd olymp-monitor

# 2. If scripts are blocked by execution policy, run once:
Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned

# 3. Install and register background service
.\install.ps1

# 4. Edit configuration (see Configuration section below)
notepad config.json
notepad .env

# 5. Start monitoring now
.\start.ps1
```

The monitor starts automatically at every Windows login. You do not need to run `start.ps1` again after a reboot.

### macOS

```bash
# 1. Clone the repository
git clone https://github.com/your-username/olymp-monitor.git
cd olymp-monitor

# 2. Make scripts executable
chmod +x install.sh start.sh stop.sh uninstall.sh

# 3. Install and register background service
./install.sh

# 4. Edit configuration
nano config.json
nano .env

# 5. Start monitoring now
./start.sh
```

The monitor starts automatically at every macOS login via a user-level LaunchAgent. No `sudo` required.

---

## Configuration

### `config.json`

Created automatically from `config.example.json` during installation. Never committed to git.

**Key settings:**

```json
{
  "watch": [
    {"symbol": "EURUSD=X", "timeframe": "1m"},
    {"symbol": "GBPUSD=X", "timeframe": "5m"},
    {"symbol": "BTC-USD",  "timeframe": "5m"},
    {"symbol": "GC=F",     "timeframe": "1h"}
  ],
  "poll_seconds": 60,
  "warmup_candles": 100,
  "api_server": {
    "enabled": true,
    "bind_host": "127.0.0.1",
    "port": 8765
  }
}
```

| Key | Description |
|-----|-------------|
| `watch` | List of `{symbol, timeframe}` pairs to monitor |
| `poll_seconds` | How often to fetch new candles (minimum 60) |
| `warmup_candles` | Candles fetched on first run to populate indicator history |
| `api_server.port` | Dashboard API port (default 8765) |
| `api_server.bind_host` | Bind address — keep `127.0.0.1` for local only |

**Supported Yahoo Finance symbols** (examples):

| Instrument | Symbol |
|------------|--------|
| EUR/USD | `EURUSD=X` |
| GBP/USD | `GBPUSD=X` |
| USD/JPY | `JPY=X` |
| BTC/USD | `BTC-USD` |
| ETH/USD | `ETH-USD` |
| Gold | `GC=F` |
| Oil (WTI) | `CL=F` |
| S&P 500 | `^GSPC` |

**Alert conditions** (in `config.json` → `conditions` array):

```json
{
  "name": "eurusd_rsi_oversold",
  "instrument": "EURUSD=X",
  "timeframe": "1m",
  "type": "rsi_threshold",
  "direction": "below",
  "threshold": 30,
  "label": "BUY",
  "enabled": true,
  "require_candle_close": true,
  "cooldown_seconds": 300
}
```

Condition types: `rsi_threshold`, `stoch_crossover`, `stoch_threshold`, `macd_crossover`, `confluence_bullish`, `confluence_bearish`.

### `.env`

Created automatically from `.env.example` during installation. Never committed to git. Restricted to your user account by the installer.

```env
TELEGRAM_BOT_TOKEN=your-bot-token-here
TELEGRAM_CHAT_ID=your-chat-id-here
```

Telegram credentials are **optional**. The engine and dashboard work without them (alerts are logged but not sent).

**To create a Telegram bot:**
1. Message [@BotFather](https://t.me/BotFather) on Telegram → `/newbot`
2. Copy the bot token into `.env`
3. Get your chat ID: message [@userinfobot](https://t.me/userinfobot)

---

## Commands

### Windows

| Action | Command |
|--------|---------|
| Install (first time) | `.\install.ps1` |
| Start monitor | `.\start.ps1` |
| Start without opening browser | `.\start.ps1 -NoBrowser` |
| Check status | `.\start.ps1 -Status` |
| Stop monitor | `.\stop.ps1` |
| Reinstall / update task | `.\install.ps1 -Reinstall` |
| Remove background service | `.\uninstall.ps1` |
| View logs | `Get-Content logs\monitor.log -Tail 50 -Wait` |
| Task Scheduler GUI | `taskschd.msc` → find `OlympMonitor` |

### macOS

| Action | Command |
|--------|---------|
| Install (first time) | `./install.sh` |
| Start monitor | `./start.sh` |
| Start without opening browser | `./start.sh --no-browser` |
| Check status | `./start.sh --status` |
| Stop monitor | `./stop.sh` |
| Reinstall / update agent | `./install.sh --reinstall` |
| Remove background service | `./uninstall.sh` |
| View logs | `tail -f logs/monitor.log` |
| launchd status | `launchctl list com.olympmonitor.agent` |

### Direct Python (both platforms)

```bash
# Single pass, then exit
python monitor.py --once

# Run the loop directly (no background service)
python monitor.py --loop

# Custom config path
python monitor.py --loop --config /path/to/config.json

# Replay candles from a file (simulation / testing)
python monitor.py --simulate data/candles.json
```

---

## Dashboard

Open **http://127.0.0.1:8765/** in any browser while the monitor is running.

| Screen | Description |
|--------|-------------|
| Overview | Engine status, KPI cards (RSI, Stoch, MACD), recent signals |
| Live Signals | Real-time signal feed with instrument and direction |
| Market Selection | Switch between monitored instruments |
| Charts & Analysis | Candlestick chart + RSI, Stochastic, MACD panels |
| Market Comparison | Side-by-side indicator comparison across instruments |
| Alert Conditions | View and understand configured alert rules |
| Notifications | Unread alert log with read/unread tracking |
| Signal History | Full historical signal record |
| Engine Monitoring | Engine health, API status, instrument list |
| Settings | Timeframe selector, background mode |

The dashboard is served by the Python engine's built-in HTTP server. It requires no web server and works offline (CDN assets are loaded from public URLs — an internet connection is needed for the first load).

---

## API Reference

All endpoints bind to `127.0.0.1` by default. No authentication.

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/` | GET | Redirect to `/terminal` |
| `/terminal` | GET | Web dashboard (single HTML file) |
| `/api/health` | GET | `{"status":"ok"}` — liveness check |
| `/api/status` | GET | Engine state, instrument list, heartbeat |
| `/api/instruments` | GET | Full instrument list with timeframes |
| `/api/snapshot` | GET | Latest indicator values for one instrument |
| `/api/signals` | GET | Recent signals (paginated) |

**`/api/snapshot` parameters:**

| Parameter | Required | Example |
|-----------|----------|---------|
| `symbol` | Yes | `GBPUSD=X` |
| `timeframe` | Yes | `5m` |

**`/api/signals` parameters:**

| Parameter | Required | Default | Description |
|-----------|----------|---------|-------------|
| `symbol` | No | all | Filter by instrument |
| `timeframe` | No | all | Filter by timeframe |
| `limit` | No | 20 | Maximum signals to return |

**Example responses:**

```bash
curl http://127.0.0.1:8765/api/health
# {"status": "ok"}

curl "http://127.0.0.1:8765/api/snapshot?symbol=GBPUSD%3DX&timeframe=5m"
# {"symbol":"GBPUSD=X","timeframe":"5m","rsi":54.2,"stoch_k":61.3,
#  "stoch_d":58.9,"macd_line":0.000041,"macd_signal":0.000038,
#  "macd_hist":0.000003,"candle_count":100,"proxy_notice":"PROXY DATA..."}
```

---

## Indicators

All indicators are computed from Yahoo Finance candle data using pure Python (no external libraries).

### RSI — Relative Strength Index

Measures the speed and magnitude of recent price changes. Ranges from 0 to 100.

| Value | Interpretation |
|-------|----------------|
| > 70 | Overbought |
| 30–70 | Neutral |
| < 30 | Oversold |

Configuration: `indicators.rsi.period` (default 14), `overbought` (70), `oversold` (30).

### Stochastic Oscillator

Compares the closing price to its price range over a period. Ranges from 0 to 100.

| Value | Interpretation |
|-------|----------------|
| > 80 | Overbought |
| 20–80 | Neutral |
| < 20 | Oversold |

Configuration: `indicators.stochastic.k_period` (14), `d_period` (3), `overbought` (80), `oversold` (20).

### MACD — Moving Average Convergence/Divergence

Shows the relationship between two exponential moving averages. The histogram (MACD − signal line) shows momentum direction.

| Condition | Interpretation |
|-----------|----------------|
| Histogram crosses above 0 | Bullish crossover |
| Histogram crosses below 0 | Bearish crossover |

Configuration: `indicators.macd.fast` (12), `slow` (26), `signal_period` (9).

---

## Data Source Limitations

- **Source:** Yahoo Finance free delayed public feed (`finance.yahoo.com`)
- **Delay:** Data may be 15–20 minutes delayed
- **OTC mismatch:** Yahoo Finance prices do NOT match Olymp Trade OTC prices. OTC markets have different spreads, prices, and candle structures.
- **Availability:** Yahoo Finance may rate-limit or temporarily refuse requests. The engine retries automatically.
- **Candle gaps:** Some instruments (especially at non-market hours) may have missing or null candles. The engine skips null OHLC candles automatically.
- **Weekend/holiday:** Some instruments return no data outside trading hours.

**Every API response, dashboard screen, and log entry includes the disclaimer: `PROXY DATA - NOT OLYMP TRADE PRICES`.**

---

## Safety Disclaimer

Olymp Monitor is an **alert-only monitoring tool**. It:

- Has **no connection** to Olymp Trade, any broker, or any trading API
- **Never places orders**, buys, sells, or executes any financial transaction
- **Never stores** account credentials, financial account numbers, or personal identifiers
- **Does not** provide financial advice or investment recommendations
- **Does not** guarantee the accuracy, timeliness, or completeness of any data

All signals are based on delayed proxy data from a public free feed. They are for **educational and informational purposes only**. Never make financial decisions based solely on these alerts.

---

## Troubleshooting

**Dashboard shows "Engine offline"**

The Python engine is not running. Start it:
- Windows: `.\start.ps1`
- macOS: `./start.sh`

Check logs: `tail -50 logs/monitor.log`

**EUR/USD shows "-- NO DATA" for indicators**

Yahoo Finance does not always provide 1-minute candles for EUR/USD during off-hours. This is expected. Try a 5-minute timeframe instead.

**Telegram alerts not received**

1. Verify `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in `.env`
2. Make sure you have started a conversation with your bot on Telegram
3. Check `logs/monitor.log` for `[telegram]` error lines
4. Test with: `python monitor.py --once`

**Windows: "running scripts is disabled on this system"**

```powershell
Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned
```
Or run directly: `powershell -ExecutionPolicy Bypass -File .\install.ps1`

**macOS: "Operation not permitted" on first install**

macOS may require Terminal to have Full Disk Access for some launchctl operations. Go to **System Settings → Privacy & Security → Full Disk Access** and add Terminal.

**Task not starting at login (Windows)**

Open Task Scheduler (`taskschd.msc`), find `OlympMonitor`, right-click → Properties → check that the user account is correct. If using a Microsoft account, the username may need to be in `DOMAIN\user` format.

**LaunchAgent not starting at login (macOS)**

```bash
launchctl list com.olympmonitor.agent     # check if loaded
launchctl start com.olympmonitor.agent    # start manually
cat ~/Library/LaunchAgents/com.olympmonitor.agent.plist   # inspect plist
tail -20 logs/launchd-stderr.log         # check startup errors
```

**Port 8765 already in use**

Change `api_server.port` in `config.json` to any free port (e.g. 8766), then restart the engine.

---

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for how to report bugs, suggest features, and submit pull requests.

---

## License

[MIT License](LICENSE) — Copyright (c) 2026 Olymp Monitor Contributors
