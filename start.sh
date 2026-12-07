#!/usr/bin/env bash
# Olymp Monitor — start the background service (macOS)
# Usage: ./start.sh [--no-browser] [--status]

set -uo pipefail

TASK_LABEL="com.olympmonitor.agent"
PLIST_PATH="$HOME/Library/LaunchAgents/${TASK_LABEL}.plist"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$SCRIPT_DIR"
API_URL="http://127.0.0.1:8765/api/health"
DASH_URL="http://127.0.0.1:8765/"

NO_BROWSER=false
STATUS_ONLY=false
for arg in "$@"; do
    case $arg in
        --no-browser) NO_BROWSER=true ;;
        --status)     STATUS_ONLY=true ;;
    esac
done

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; CYAN='\033[0;36m'; GRAY='\033[0;37m'; NC='\033[0m'
ok()   { echo -e "  ${GREEN}[OK]${NC} $1"; }
warn() { echo -e "  ${YELLOW}[!!]${NC} $1"; }
info() { echo -e "       ${GRAY}$1${NC}"; }

echo -e "${CYAN}Olymp Monitor — start${NC}"

# ── Status-only mode ─────────────────────────────────────────────────────
if $STATUS_ONLY; then
    echo ""
    if launchctl list "$TASK_LABEL" &>/dev/null 2>&1; then
        ok "LaunchAgent '$TASK_LABEL' is loaded."
        launchctl list "$TASK_LABEL" 2>/dev/null | while IFS= read -r line; do info "$line"; done
    else
        warn "LaunchAgent '$TASK_LABEL' is NOT loaded."
        info "Run ./install.sh first."
    fi
    echo ""
    if pids=$(pgrep -f "monitor\.py" 2>/dev/null); then
        ok "monitor.py is running: PID(s) $pids"
    else
        warn "monitor.py is not running."
    fi
    echo ""
    if curl -sf "$API_URL" -o /dev/null 2>/dev/null; then
        ok "API responding at $DASH_URL"
    else
        warn "API not responding at $DASH_URL"
    fi
    exit 0
fi

# ── Ensure LaunchAgent is loaded ─────────────────────────────────────────
if ! launchctl list "$TASK_LABEL" &>/dev/null 2>&1; then
    if [[ -f "$PLIST_PATH" ]]; then
        info "LaunchAgent not loaded — loading now..."
        launchctl bootstrap "gui/$(id -u)" "$PLIST_PATH" 2>/dev/null \
            || launchctl load -w "$PLIST_PATH" 2>/dev/null \
            || warn "Could not load LaunchAgent. Run ./install.sh first."
    else
        warn "LaunchAgent not registered. Run ./install.sh first."
        exit 1
    fi
fi

# ── Check if already running ─────────────────────────────────────────────
if pids=$(pgrep -f "monitor\.py" 2>/dev/null); then
    ok "Monitor is already running (PID $(echo "$pids" | head -1))."
else
    info "Starting service..."
    launchctl kickstart -k "gui/$(id -u)/$TASK_LABEL" 2>/dev/null \
        || launchctl start "$TASK_LABEL" 2>/dev/null \
        || warn "Could not start via launchctl."
    sleep 2
    if pids=$(pgrep -f "monitor\.py" 2>/dev/null); then
        ok "Monitor started (PID $(echo "$pids" | head -1))."
    else
        warn "Process not detected yet — it may still be starting."
    fi
fi

# ── Wait for API (up to 15 seconds) ──────────────────────────────────────
ready=false
for i in $(seq 1 15); do
    if curl -sf "$API_URL" -o /dev/null 2>/dev/null; then
        ready=true; break
    fi
    sleep 1
done

if $ready; then
    ok "Dashboard ready at $DASH_URL"
else
    warn "API not responding yet — monitor may still be starting."
    info "Check logs: tail -f $PROJECT_DIR/logs/monitor.log"
fi

# ── Open browser ─────────────────────────────────────────────────────────
if ! $NO_BROWSER && $ready; then
    open "$DASH_URL" 2>/dev/null || info "Open manually: $DASH_URL"
    info "Dashboard opened in browser."
fi
