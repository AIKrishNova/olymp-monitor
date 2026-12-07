#!/usr/bin/env bash
# Olymp Monitor — macOS installer and LaunchAgent registration
# Usage: ./install.sh [--skip-service] [--reinstall]
#
# No administrator rights required.
# No external Python packages required.

set -euo pipefail

TASK_LABEL="com.olympmonitor.agent"
PLIST_DIR="$HOME/Library/LaunchAgents"
PLIST_PATH="$PLIST_DIR/${TASK_LABEL}.plist"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$SCRIPT_DIR"
VENV_DIR="$PROJECT_DIR/venv"
LOG_DIR="$PROJECT_DIR/logs"

SKIP_SERVICE=false
REINSTALL=false
for arg in "$@"; do
    case $arg in
        --skip-service) SKIP_SERVICE=true ;;
        --reinstall)    REINSTALL=true ;;
        --help|-h)
            echo "Usage: $0 [--skip-service] [--reinstall]"
            echo "  --skip-service   Copy config files only, skip LaunchAgent registration."
            echo "  --reinstall      Overwrite an existing LaunchAgent."
            exit 0
            ;;
    esac
done

# ── Colors ────────────────────────────────────────────────────────────────
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
CYAN='\033[0;36m'; GRAY='\033[0;37m'; NC='\033[0m'

ok()   { echo -e "  ${GREEN}[OK]${NC} $1"; }
warn() { echo -e "  ${YELLOW}[!!]${NC} $1"; }
fail() { echo -e "  ${RED}[ERR]${NC} $1" >&2; exit 1; }
info() { echo -e "       ${GRAY}$1${NC}"; }

echo -e "${CYAN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  OLYMP MONITOR — macOS Installer
  Alert-only market indicator monitor
  PROXY DATA — NOT OLYMP TRADE PRICES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"

# ── 1. Find Python 3.9+ ──────────────────────────────────────────────────
echo -e "\n${CYAN}=== Checking Python ===${NC}"

PYTHON=""
# Search common locations including Homebrew (Apple Silicon and Intel)
for cmd in \
    python3.13 python3.12 python3.11 python3.10 python3.9 python3 \
    /opt/homebrew/bin/python3 /usr/local/bin/python3; do
    if command -v "$cmd" &>/dev/null 2>&1; then
        raw_ver=$("$cmd" --version 2>&1 | grep -oE '[0-9]+\.[0-9]+' | head -1)
        major=$(echo "$raw_ver" | cut -d. -f1)
        minor=$(echo "$raw_ver" | cut -d. -f2)
        if [[ "$major" -gt 3 ]] || [[ "$major" -eq 3 && "$minor" -ge 9 ]]; then
            PYTHON="$(command -v "$cmd")"
            break
        fi
    fi
done

if [[ -z "$PYTHON" ]]; then
    fail "Python 3.9 or later not found.\n  Install via Homebrew: brew install python3\n  Or download from: https://python.org"
fi
ok "$("$PYTHON" --version 2>&1) found at: $PYTHON"

# ── 2. Virtual environment ───────────────────────────────────────────────
echo -e "\n${CYAN}=== Virtual environment ===${NC}"

if [[ ! -f "$VENV_DIR/bin/activate" ]]; then
    echo -e "  Creating venv at: $VENV_DIR"
    "$PYTHON" -m venv "$VENV_DIR"
    ok "Virtual environment created."
else
    ok "Virtual environment already exists."
fi

VENV_PYTHON="$VENV_DIR/bin/python3"
[[ -x "$VENV_PYTHON" ]] || fail "venv Python not found at: $VENV_PYTHON"
ok "Service executable: $VENV_PYTHON"

# ── 3. Configuration files ───────────────────────────────────────────────
echo -e "\n${CYAN}=== Configuration files ===${NC}"

if [[ ! -f "$PROJECT_DIR/config.json" ]]; then
    cp "$PROJECT_DIR/config.example.json" "$PROJECT_DIR/config.json"
    ok "config.json created from config.example.json"
    warn "Edit config.json to set instruments, timeframes and alert thresholds."
else
    ok "config.json already exists — not overwritten."
fi

if [[ ! -f "$PROJECT_DIR/.env" ]]; then
    cp "$PROJECT_DIR/.env.example" "$PROJECT_DIR/.env"
    ok ".env created from .env.example"
    warn "Edit .env to add your Telegram credentials (optional)."
else
    ok ".env already exists — not overwritten."
fi

chmod 600 "$PROJECT_DIR/.env"
ok ".env permissions set to 600 (owner read/write only)."

mkdir -p "$LOG_DIR" "$PROJECT_DIR/state"
ok "logs/ and state/ directories ready."

# ── 4. LaunchAgent ───────────────────────────────────────────────────────
if [[ "$SKIP_SERVICE" == "true" ]]; then
    warn "Skipping LaunchAgent registration (--skip-service)."
else
    echo -e "\n${CYAN}=== macOS LaunchAgent ===${NC}"

    mkdir -p "$PLIST_DIR"

    # Unload existing agent before reinstalling
    if launchctl list "$TASK_LABEL" &>/dev/null 2>&1; then
        if [[ "$REINSTALL" == "true" ]]; then
            warn "Existing agent found — unloading before reinstall."
            launchctl bootout "gui/$(id -u)" "$PLIST_PATH" 2>/dev/null \
                || launchctl unload -w "$PLIST_PATH" 2>/dev/null \
                || true
        else
            ok "LaunchAgent '$TASK_LABEL' already registered. Use --reinstall to overwrite."
        fi
    fi

    if ! launchctl list "$TASK_LABEL" &>/dev/null 2>&1 || [[ "$REINSTALL" == "true" ]]; then
        # Write the plist with actual resolved paths
        cat > "$PLIST_PATH" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${TASK_LABEL}</string>

  <key>ProgramArguments</key>
  <array>
    <string>${VENV_PYTHON}</string>
    <string>${PROJECT_DIR}/monitor.py</string>
    <string>--loop</string>
  </array>

  <key>WorkingDirectory</key>
  <string>${PROJECT_DIR}</string>

  <key>RunAtLoad</key>
  <true/>

  <!-- Restart only after a crash (non-zero exit or signal other than SIGTERM).
       launchctl stop sends SIGTERM so manual stops do not trigger a restart. -->
  <key>KeepAlive</key>
  <dict>
    <key>Crashed</key>
    <true/>
  </dict>

  <key>StandardOutPath</key>
  <string>${LOG_DIR}/launchd-stdout.log</string>

  <key>StandardErrorPath</key>
  <string>${LOG_DIR}/launchd-stderr.log</string>

  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
  </dict>

  <key>ThrottleInterval</key>
  <integer>10</integer>
</dict>
</plist>
PLIST
        ok "LaunchAgent plist written to: $PLIST_PATH"

        # Load the agent (bootstrap preferred; fall back to load for older macOS)
        if launchctl bootstrap "gui/$(id -u)" "$PLIST_PATH" 2>/dev/null; then
            ok "LaunchAgent loaded via bootstrap."
        elif launchctl load -w "$PLIST_PATH" 2>/dev/null; then
            ok "LaunchAgent loaded via launchctl load."
        else
            warn "Could not load LaunchAgent now — it will start at next login."
            info "To load manually: launchctl bootstrap gui/\$(id -u) \"$PLIST_PATH\""
        fi

        ok "LaunchAgent registered — starts at login, restarts on crash."
    fi
fi

# ── 5. Done ──────────────────────────────────────────────────────────────
echo -e "${CYAN}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  Installation complete!

  Next steps:
    1. Edit config.json  — set instruments and thresholds
    2. Edit .env         — add Telegram token (optional)
    3. ./start.sh        — start monitoring now
    4. Browser:          http://127.0.0.1:8765/

  The monitor starts automatically at next macOS login.
  ./stop.sh       — stop the monitor
  ./uninstall.sh  — remove the background service entry

  REMINDER: Prices are PROXY DATA from Yahoo Finance.
  They do NOT match Olymp Trade OTC prices.
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
