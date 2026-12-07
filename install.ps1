#Requires -Version 5.1
<#
.SYNOPSIS
    Olymp Monitor — Windows installer and background service registration.
.DESCRIPTION
    Checks Python 3.9+, creates a virtual environment, copies default config
    files, and registers a Windows Task Scheduler task that starts the
    monitoring engine at login and restarts it on failure.

    No administrator rights required.
    No external Python packages required.

.PARAMETER SkipService
    Copy config files only. Skip Task Scheduler registration.

.PARAMETER Reinstall
    Overwrite an existing Task Scheduler entry.

.EXAMPLE
    .\install.ps1
    .\install.ps1 -SkipService
    .\install.ps1 -Reinstall
#>
param(
    [switch]$SkipService,
    [switch]$Reinstall
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$TASK_NAME   = "OlympMonitor"
$SCRIPT_DIR  = Split-Path -Parent $MyInvocation.MyCommand.Definition
$PROJECT_DIR = $SCRIPT_DIR

# ── Helpers ──────────────────────────────────────────────────────────────
function Write-Banner($msg) { Write-Host "`n=== $msg ===" -ForegroundColor Cyan }
function ok($msg)   { Write-Host "  [OK] $msg"   -ForegroundColor Green  }
function warn($msg) { Write-Host "  [!!] $msg"   -ForegroundColor Yellow }
function fail($msg) { Write-Host "  [ERR] $msg"  -ForegroundColor Red; exit 1 }

Write-Host @"
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  OLYMP MONITOR — Windows Installer
  Alert-only market indicator monitor
  PROXY DATA — NOT OLYMP TRADE PRICES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
"@ -ForegroundColor Cyan

# ── 1. Find Python 3.9+ ──────────────────────────────────────────────────
Write-Banner "Checking Python"

function Find-Python39 {
    $candidates = @("python", "python3", "py")
    foreach ($cmd in $candidates) {
        $exe = Get-Command $cmd -ErrorAction SilentlyContinue
        if (-not $exe) { continue }
        $ver = & $exe.Source --version 2>&1
        if ($ver -match "Python (\d+)\.(\d+)") {
            if ([int]$Matches[1] -gt 3 -or ([int]$Matches[1] -eq 3 -and [int]$Matches[2] -ge 9)) {
                return $exe.Source
            }
        }
    }
    # Windows py launcher
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        $ver = & py -3 --version 2>&1
        if ($ver -match "Python (\d+)\.(\d+)") {
            if ([int]$Matches[1] -gt 3 -or ([int]$Matches[1] -eq 3 -and [int]$Matches[2] -ge 9)) {
                $path = & py -3 -c "import sys; print(sys.executable)" 2>&1
                return $path.Trim()
            }
        }
    }
    return $null
}

$pythonExe = Find-Python39
if (-not $pythonExe) {
    fail "Python 3.9 or later not found in PATH.`n  Download: https://www.python.org/downloads/`n  During install, check 'Add Python to PATH'."
}
$pythonVersion = & $pythonExe --version 2>&1
ok "$pythonVersion — $pythonExe"

# ── 2. Virtual environment ───────────────────────────────────────────────
Write-Banner "Virtual environment"

$venvDir  = Join-Path $PROJECT_DIR "venv"
$venvMark = Join-Path $venvDir "Scripts\activate"

if (-not (Test-Path $venvMark)) {
    Write-Host "  Creating venv..." -NoNewline
    & $pythonExe -m venv $venvDir 2>&1 | Out-Null
    Write-Host " done."
    ok "Virtual environment created at: $venvDir"
} else {
    ok "Virtual environment already exists."
}

# Prefer pythonw.exe (no console window) for background service
$venvPythonW = Join-Path $venvDir "Scripts\pythonw.exe"
$venvPython  = Join-Path $venvDir "Scripts\python.exe"
$serviceExe  = if (Test-Path $venvPythonW) { $venvPythonW } else { $venvPython }
ok "Service executable: $serviceExe"

# ── 3. Configuration ─────────────────────────────────────────────────────
Write-Banner "Configuration files"

$configDst = Join-Path $PROJECT_DIR "config.json"
$configSrc = Join-Path $PROJECT_DIR "config.example.json"
if (-not (Test-Path $configDst)) {
    Copy-Item $configSrc $configDst
    ok "config.json created from config.example.json"
    warn "Edit config.json to set instruments, timeframes and alert thresholds."
} else {
    ok "config.json already exists — not overwritten."
}

$envDst = Join-Path $PROJECT_DIR ".env"
$envSrc = Join-Path $PROJECT_DIR ".env.example"
if (-not (Test-Path $envDst)) {
    Copy-Item $envSrc $envDst
    ok ".env created from .env.example"
    warn "Edit .env to add your Telegram bot token and chat ID (optional)."
} else {
    ok ".env already exists — not overwritten."
}

# Secure .env to current user only
try {
    & icacls $envDst /inheritance:r /grant:r "${env:USERNAME}:R" 2>&1 | Out-Null
    ok ".env permissions restricted to: $env:USERNAME"
} catch {
    warn "Could not restrict .env permissions. Run manually: icacls .env /inheritance:r /grant:r `"${env:USERNAME}:R`""
}

# Runtime directories
foreach ($dir in @("logs", "state")) {
    $path = Join-Path $PROJECT_DIR $dir
    if (-not (Test-Path $path)) {
        New-Item -ItemType Directory $path | Out-Null
        ok "Created: $dir/"
    }
}

# ── 4. Task Scheduler registration ───────────────────────────────────────
if ($SkipService) {
    warn "Skipping Task Scheduler registration (-SkipService)."
} else {
    Write-Banner "Windows Task Scheduler"

    $monitorScript = Join-Path $PROJECT_DIR "monitor.py"
    $existing      = Get-ScheduledTask -TaskName $TASK_NAME -ErrorAction SilentlyContinue

    if ($existing -and -not $Reinstall) {
        ok "Task '$TASK_NAME' is already registered. Use -Reinstall to overwrite."
        ok "Current state: $($existing.State)"
    } else {
        if ($existing) {
            # Stop before updating
            Stop-ScheduledTask -TaskName $TASK_NAME -ErrorAction SilentlyContinue
        }

        $action = New-ScheduledTaskAction `
            -Execute          "`"$serviceExe`"" `
            -Argument         "`"$monitorScript`" --loop" `
            -WorkingDirectory $PROJECT_DIR

        $trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME

        $settings = New-ScheduledTaskSettingsSet `
            -ExecutionTimeLimit ([TimeSpan]::Zero) `
            -RestartCount       10 `
            -RestartInterval    (New-TimeSpan -Minutes 1) `
            -MultipleInstances  IgnoreNew `
            -StartWhenAvailable

        Register-ScheduledTask `
            -TaskName  $TASK_NAME `
            -TaskPath  "\" `
            -Action    $action `
            -Trigger   $trigger `
            -Settings  $settings `
            -RunLevel  Limited `
            -Force | Out-Null

        ok "Task '$TASK_NAME' registered."
        ok "Starts at login for user: $env:USERNAME"
        ok "Restarts on failure (up to 10 times, 1-minute interval)."
    }
}

# ── 5. Done ──────────────────────────────────────────────────────────────
Write-Host @"

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  Installation complete!

  Next steps:
    1. Edit config.json — set instruments and thresholds
    2. Edit .env        — add Telegram token (optional)
    3. .\start.ps1      — start monitoring now
    4. Browser:         http://127.0.0.1:8765/

  The monitor starts automatically at next Windows login.
  .\stop.ps1       — stop the monitor
  .\uninstall.ps1  — remove the background service entry

  REMINDER: Prices are PROXY DATA from Yahoo Finance.
  They do NOT match Olymp Trade OTC prices.
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
"@ -ForegroundColor Cyan
