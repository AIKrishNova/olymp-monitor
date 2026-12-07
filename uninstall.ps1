#Requires -Version 5.1
<#
.SYNOPSIS
    Olymp Monitor — remove the Windows background service registration.
.DESCRIPTION
    Stops the OlympMonitor scheduled task, unregisters it from Task Scheduler,
    and optionally removes the virtual environment. Configuration, logs and
    state are never deleted automatically.

.PARAMETER Force
    Skip confirmation prompts.

.PARAMETER KeepVenv
    Do not offer to remove the virtual environment directory.
#>
param(
    [switch]$Force,
    [switch]$KeepVenv
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "SilentlyContinue"

$TASK_NAME   = "OlympMonitor"
$SCRIPT_DIR  = Split-Path -Parent $MyInvocation.MyCommand.Definition
$PROJECT_DIR = $SCRIPT_DIR

function ok($msg)   { Write-Host "  [OK] $msg"  -ForegroundColor Green  }
function warn($msg) { Write-Host "  [!!] $msg"  -ForegroundColor Yellow }
function info($msg) { Write-Host "       $msg"  -ForegroundColor Gray   }

Write-Host "Olymp Monitor — uninstall" -ForegroundColor Cyan

# ── Confirm ───────────────────────────────────────────────────────────────
if (-not $Force) {
    $confirm = Read-Host "`n  Remove Task Scheduler entry '$TASK_NAME'? [y/N]"
    if ($confirm -notmatch '^[Yy]') {
        Write-Host "  Aborted." -ForegroundColor Gray
        exit 0
    }
}

# ── Stop running monitor processes ────────────────────────────────────────
$procs = Get-WmiObject Win32_Process -Filter "Name LIKE 'python%'" -ErrorAction SilentlyContinue |
         Where-Object { $_.CommandLine -like "*$PROJECT_DIR*" -and $_.CommandLine -like "*monitor.py*" }
foreach ($p in $procs) {
    $p.Terminate() | Out-Null
    ok "Stopped PID $($p.ProcessId)"
}

# ── Unregister scheduled task ─────────────────────────────────────────────
$task = Get-ScheduledTask -TaskName $TASK_NAME -ErrorAction SilentlyContinue
if ($task) {
    Unregister-ScheduledTask -TaskName $TASK_NAME -Confirm:$false -ErrorAction SilentlyContinue
    ok "Task '$TASK_NAME' removed from Task Scheduler."
} else {
    info "Task '$TASK_NAME' was not registered."
}

# ── Optionally remove virtual environment ────────────────────────────────
if (-not $KeepVenv) {
    $venvPath = Join-Path $PROJECT_DIR "venv"
    if (Test-Path $venvPath) {
        $removeVenv = if ($Force) { "y" } else { Read-Host "`n  Remove venv directory ($(Split-Path $venvPath))? [y/N]" }
        if ($removeVenv -match '^[Yy]') {
            Remove-Item -Recurse -Force $venvPath -ErrorAction SilentlyContinue
            ok "venv removed."
        } else {
            info "venv kept at: $venvPath"
        }
    }
}

Write-Host @"

  Retained (not deleted by this script):
    config.json  — your instrument and alert configuration
    .env         — your Telegram credentials
    logs/        — monitoring history
    state/       — last-processed timestamps

  To delete everything, remove the project folder:
    Remove-Item -Recurse -Force "$PROJECT_DIR"

  To reinstall: .\install.ps1
"@ -ForegroundColor Gray
