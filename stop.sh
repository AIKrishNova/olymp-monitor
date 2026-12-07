#!/usr/bin/env bash
# Olymp Monitor — stop the background service (macOS)
# Usage: ./stop.sh
#
# Sends SIGTERM to monitor.py via launchctl stop.
# Because KeepAlive.Crashed is used (not KeepAlive:true), launchd will NOT
# automatically restart the process after a clean SIGTERM stop.
# The LaunchAgent entry is kept — the monitor will restart at next login.
# To remove the startup entry entirely, use ./uninstall.sh.

set -uo pipefail

TASK_LABEL="com.olympmonitor.agent"

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; CYAN='\033[0;36m'; GRAY='\033[0;37m'; NC='\033[0m'
ok()   { echo -e "  ${GREEN}[OK]${NC} $1"; }
warn() { echo -e "  ${YELLOW}[!!]${NC} $1"; }
info() { echo -e "       ${GRAY}$1${NC}"; }

echo -e "${CYAN}Olymp Monitor — stop${NC}"

stopped=false

# Stop via launchctl (sends SIGTERM; KeepAlive.Crashed will not restart on clean exit)
if launchctl list "$TASK_LABEL" &>/dev/null 2>&1; then
    launchctl stop "$TASK_LABEL" 2>/dev/null && ok "Service stopped via launchctl." || true
    stopped=true
fi

# Kill any remaining monitor.py processes (belt-and-suspenders)
if pids=$(pgrep -f "monitor\.py" 2>/dev/null); then
    for pid in $pids; do
        kill -TERM "$pid" 2>/dev/null && ok "Sent SIGTERM to PID $pid."
    done
    sleep 1
    # Force if still alive
    for pid in $pids; do
        if kill -0 "$pid" 2>/dev/null; then
            kill -KILL "$pid" 2>/dev/null && warn "Sent SIGKILL to PID $pid (did not exit cleanly)."
        fi
    done
    stopped=true
fi

$stopped || info "Monitor was not running."
info "To restart: ./start.sh"
info "To remove startup registration: ./uninstall.sh"
