#Requires -Version 5.1
<#
.SYNOPSIS
    Olymp Monitor - start the background service and open the dashboard.
.PARAMETER NoBrowser
    Start the service without opening a browser window.
.PARAMETER Status
    Show service status only. Do not start anything.
#>
param(
    [switch]$NoBrowser,
    [switch]$Status
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "SilentlyContinue"

$TASK_NAME   = "OlympMonitor"
$SCRIPT_DIR  = Split-Path -Parent $MyInvocation.MyCommand.Definition
$PROJECT_DIR = $SCRIPT_DIR
$API_URL     = "http://127.0.0.1:8765/api/health"
$DASH_URL    = "http://127.0.0.1:8765/"

function ok($msg)   { Write-Host "  [OK] $msg"  -ForegroundColor Green  }
function warn($msg) { Write-Host "  [!!] $msg"  -ForegroundColor Yellow }
function info($msg) { Write-Host "       $msg"  -ForegroundColor Gray   }

Write-Host "Olymp Monitor - start" -ForegroundColor Cyan

# --- Check task is installed ---
$task = Get-ScheduledTask -TaskName $TASK_NAME -ErrorAction SilentlyContinue
if (-not $task) {
    warn "Task '$TASK_NAME' not found. Run .\install.ps1 first."
    exit 1
}

# --- Status-only mode ---
if ($Status) {
    $taskInfo = Get-ScheduledTask -TaskName $TASK_NAME | Get-ScheduledTaskInfo
    $procs = Get-WmiObject Win32_Process -Filter "Name LIKE 'python%'" -ErrorAction SilentlyContinue |
             Where-Object { $_.CommandLine -like "*$PROJECT_DIR*" -and $_.CommandLine -like "*monitor.py*" }
    $procList = if ($procs) {
        ($procs | ForEach-Object { 'PID ' + $_.ProcessId }) -join ', '
    } else {
        'none found'
    }
    ok "Task state   : $($task.State)"
    info "Last run     : $($taskInfo.LastRunTime)"
    info "Last result  : $($taskInfo.LastTaskResult)"
    info "Process(es)  : $procList"
    exit 0
}

# --- Check if already running ---
$procs = Get-WmiObject Win32_Process -Filter "Name LIKE 'python%'" -ErrorAction SilentlyContinue |
         Where-Object { $_.CommandLine -like "*$PROJECT_DIR*" -and $_.CommandLine -like "*monitor.py*" }

if ($procs) {
    ok "Monitor is already running (PID $($procs | Select-Object -First 1 -ExpandProperty ProcessId))."
} else {
    info "Starting Task Scheduler task..."
    Start-ScheduledTask -TaskName $TASK_NAME -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    ok "Task started."
}

# --- Wait for API (up to 15 seconds) ---
$ready = $false
for ($i = 0; $i -lt 15; $i++) {
    try {
        $r = Invoke-WebRequest -Uri $API_URL -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop
        if ($r.StatusCode -eq 200) {
            $ready = $true
            break
        }
    } catch {
        # not ready yet
    }
    Start-Sleep -Milliseconds 1000
}

if ($ready) {
    ok "Dashboard ready at $DASH_URL"
} else {
    warn "API not responding yet - monitor may still be starting."
    info "Check: .\start.ps1 -Status"
    info "Logs:  Get-Content logs\monitor.log -Tail 20"
}

# --- Task last run info ---
$taskInfo = Get-ScheduledTask -TaskName $TASK_NAME | Get-ScheduledTaskInfo -ErrorAction SilentlyContinue
if ($taskInfo) {
    info "Task state: $($task.State)  |  Last result: $($taskInfo.LastTaskResult)"
}

# --- Open browser ---
if (-not $NoBrowser -and $ready) {
    Start-Process $DASH_URL
    info "Dashboard opened in browser."
}
