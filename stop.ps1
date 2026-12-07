#Requires -Version 5.1
<#
.SYNOPSIS
    Olymp Monitor — stop the background monitoring service.
.DESCRIPTION
    Stops the OlympMonitor scheduled task and kills any running monitor.py
    processes that belong to this project. Does not uninstall the task;
    the monitor will restart at next login. Use .\uninstall.ps1 to remove
    the startup registration permanently.
#>

Set-StrictMode -Version Latest
$ErrorActionPreference = "SilentlyContinue"

$TASK_NAME   = "OlympMonitor"
$SCRIPT_DIR  = Split-Path -Parent $MyInvocation.MyCommand.Definition
$PROJECT_DIR = $SCRIPT_DIR

function ok($msg)   { Write-Host "  [OK] $msg"  -ForegroundColor Green  }
function warn($msg) { Write-Host "  [!!] $msg"  -ForegroundColor Yellow }
function info($msg) { Write-Host "       $msg"  -ForegroundColor Gray   }

Write-Host "Olymp Monitor — stop" -ForegroundColor Cyan

$stopped = $false

# ── Stop the scheduled task ───────────────────────────────────────────────
$task = Get-ScheduledTask -TaskName $TASK_NAME -ErrorAction SilentlyContinue
if ($task) {
    Stop-ScheduledTask -TaskName $TASK_NAME -ErrorAction SilentlyContinue
    ok "Task '$TASK_NAME' stopped."
    $stopped = $true
} else {
    info "Task '$TASK_NAME' is not registered."
}

# ── Kill any running monitor.py processes for this project ────────────────
$procs = Get-WmiObject Win32_Process -Filter "Name LIKE 'python%'" -ErrorAction SilentlyContinue |
         Where-Object { $_.CommandLine -like "*$PROJECT_DIR*" -and $_.CommandLine -like "*monitor.py*" }

foreach ($p in $procs) {
    $p.Terminate() | Out-Null
    ok "Killed PID $($p.ProcessId)"
    $stopped = $true
}

if (-not $stopped) {
    info "Monitor was not running."
}

info "To restart: .\start.ps1"
info "To remove startup registration: .\uninstall.ps1"
