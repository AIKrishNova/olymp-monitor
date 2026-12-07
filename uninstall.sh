#!/usr/bin/env bash
# Olymp Monitor — remove the macOS background service (LaunchAgent)
# Usage: ./uninstall.sh [--force] [--keep-venv]
#
# Stops the monitor, unloads and removes the LaunchAgent plist.
# Configuration, logs and state data are NEVER deleted automatically.

set -uo pipefail

TASK_LABEL="com.olympmonitor.agent"
PLIST_PATH="$HOME/Library/LaunchAgents/${TASK_LABEL}.plist"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$SCRIPT_DIR"

FORCE=false
KEEP_VENV=false
for arg in "$@"; do
    case $arg in
        --force)      FORCE=true ;;
        --keep-venv)  KEEP_VENV=true ;;
        --help|-h)
            echo "Usage: $0 [--force] [--keep-venv]"
            echo "  --force      Skip confirmation prompts."
            echo "  --keep-venv  Do not offer to remove the venv directory."
            exit 0
            ;;
    esac
done

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; CYAN='\033[0;36m'; GRAY='\033[0;37m'; NC='\033[0m'
ok()   { echo -e "  ${GREEN}[OK]${NC} $1"; }
warn() { echo -e "  ${YELLOW}[!!]${NC} $1"; }
info() { echo -e "       ${GRAY}$1${NC}"; }

echo -e "${CYAN}Olymp Monitor — uninstall${NC}"

# ── Confirm ───────────────────────────────────────────────────────────────
if ! $FORCE; then
    echo ""
    read -r -p "  Remove LaunchAgent '$TASK_LABEL'? [y/N] " confirm
    if [[ "${confirm,,}" != "y" ]]; then
        echo "  Aborted."
        exit 0
    fi
fi

# ── Stop running monitor processes ────────────────────────────────────────
if pids=$(pgrep -f "monitor\.py" 2>/dev/null); then
    for pid in $pids; do
        kill -TERM "$pid" 2>/dev/null && ok "Stopped PID $pid."
    done
    sleep 1
fi

# ── Unload and remove LaunchAgent ─────────────────────────────────────────
if launchctl list "$TASK_LABEL" &>/dev/null 2>&1; then
    launchctl bootout "gui/$(id -u)" "$PLIST_PATH" 2>/dev/null \
        || launchctl unload -w "$PLIST_PATH" 2>/dev/null \
        || warn "Could not unload via launchctl (may already be stopped)."
    ok "LaunchAgent unloaded."
else
    info "LaunchAgent was not loaded."
fi

if [[ -f "$PLIST_PATH" ]]; then
    rm "$PLIST_PATH"
    ok "Plist removed: $PLIST_PATH"
else
    info "Plist not found at: $PLIST_PATH"
fi

# ── Optionally remove virtual environment ────────────────────────────────
if ! $KEEP_VENV && [[ -d "$PROJECT_DIR/venv" ]]; then
    if ! $FORCE; then
        read -r -p "  Remove venv directory ($PROJECT_DIR/venv)? [y/N] " confirm_venv
    else
        confirm_venv="y"
    fi
    if [[ "${confirm_venv,,}" == "y" ]]; then
        rm -rf "$PROJECT_DIR/venv"
        ok "venv removed."
    else
        info "venv kept."
    fi
fi

echo -e "${GRAY}
  Retained (not deleted by this script):
    config.json  — your instrument and alert configuration
    .env         — your Telegram credentials
    logs/        — monitoring history
    state/       — last-processed timestamps

  To delete everything, remove the project folder:
    rm -rf \"$PROJECT_DIR\"

  To reinstall: ./install.sh${NC}"
