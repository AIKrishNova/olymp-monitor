#!/usr/bin/env python3
"""Print Windows Task Scheduler setup instructions and the schtasks command.

This script does NOT execute the Task Scheduler command itself.
It prints the exact command for you to run, and applies .env file permissions
using icacls if you pass --secure-env.

Usage:
    python install_task.py --print           # print instructions and command
    python install_task.py --secure-env      # restrict .env to current user only
    python install_task.py --remove          # print the removal command
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.dirname(_HERE)
_MONITOR = os.path.join(_HERE, "monitor.py")
_ENV = os.path.join(_HERE, ".env")


def _python_exe() -> str:
    return os.path.join(os.path.dirname(sys.executable), "pythonw.exe")


def print_instructions():
    python = _python_exe()
    print("""
==========================================================================
  Olymp Trade Alert Monitor  -  Windows Task Scheduler setup
  PROXY DATA ONLY: prices do NOT match Olymp Trade OTC prices
==========================================================================

BEFORE YOU RUN THE TASK:
  1. Copy olymp-monitor\\.env.example  ->  olymp-monitor\\.env
  2. Fill in your TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env
  3. Run:  python olymp-monitor\\install_task.py --secure-env
     This restricts .env so only your Windows account can read it.
  4. Copy olymp-monitor\\config.example.json -> olymp-monitor\\config.json
     Edit config.json with your symbol list and thresholds.

RECOMMENDED TASK ACCOUNT:
  Run the task as YOUR OWN named Windows user account (not SYSTEM).
  SYSTEM cannot access .env files in your user profile.
  When prompted "Run as user", enter your Windows username.
  When prompted for a password, enter your Windows login password.
  Task Scheduler stores the password securely in the Windows credential store.

TASK SCHEDULER SETTINGS:
  Name:    OlympMonitor
  Trigger: At system startup; repeat every 1 minute if already running = no;
           Stop the task if it runs longer than: 3 days (keeps it alive)
  Action:  Start a program
""")
    print(f"  Program:  {python}")
    print(f"  Arguments: {_MONITOR} --loop")
    print(f"  Start in: {_REPO}")
    print("""
  Security: Run whether user is logged on or not = YES
            Do not store password = NO (must store password for background run)
            Run with highest privileges = NO (not required)

EXACT schtasks COMMAND (run this in an elevated Command Prompt):
""")
    print(f'  schtasks /Create /TN "OlympMonitor" /TR "\\"{python}\\" \\"{_MONITOR}\\" --loop" '
          f'/SC ONSTART /DELAY 0001:00 /RL HIGHEST /F')
    print("""
  Then open Task Scheduler, find OlympMonitor, open Properties:
    General tab -> "Run whether user is logged on or not"
                -> "Run only when user is logged on" = uncheck
    Enter your Windows password when prompted and click OK.

REMOVAL COMMAND:
  schtasks /Delete /TN "OlympMonitor" /F

NOTE: Telegram credentials are read from olymp-monitor\\.env at runtime.
They are never passed as command-line arguments or logged.
==========================================================================
""")


def secure_env():
    if not os.path.isfile(_ENV):
        print(f"ERROR: {_ENV} not found. Copy .env.example to .env first.")
        sys.exit(1)
    username = os.environ.get("USERNAME", "")
    if not username:
        print("ERROR: cannot determine current username from %USERNAME%")
        sys.exit(1)
    cmd = ["icacls", _ENV,
           "/inheritance:r",
           "/grant:r", f"{username}:R"]
    print(f"Running: {' '.join(cmd)}")
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode == 0:
        print(f"SUCCESS: .env is now readable only by {username}")
        print(result.stdout.strip())
    else:
        print(f"ERROR (exit {result.returncode}):")
        print(result.stderr.strip() or result.stdout.strip())
        sys.exit(result.returncode)


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--print",      action="store_true",
                       help="print setup instructions")
    group.add_argument("--secure-env", action="store_true",
                       help="restrict .env to current user (icacls)")
    group.add_argument("--remove",     action="store_true",
                       help="print the task removal command")
    args = parser.parse_args()

    if args.print:
        print_instructions()
    elif args.secure_env:
        secure_env()
    elif args.remove:
        print('schtasks /Delete /TN "OlympMonitor" /F')


if __name__ == "__main__":
    main()
