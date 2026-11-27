<#
.SYNOPSIS
Safely hard-kill python v2_supervisor_service.py processes, verify port 19080 is free,
relaunch GeoLabV2SupervisorS1 in Session 1, and verify /health returns session_id=1.
Fail-closed aborts (exit 2) if any live RUNNING job exists in v2-workflow.sqlite3 unless -Force is set.
#>
param(
    [switch]$Force,
    [switch]$CheckOnly,
    [string]$DbPath = "D:\CodexSidecars\itasca-geolab\runtime\v2-supervisor\v2-workflow.sqlite3"
)
$ErrorActionPreference = "Stop"

$pyExe = "D:\CodexSidecars\itasca-mcp\upstream\.venv\Scripts\python.exe"
$guardScript = Join-Path $PSScriptRoot "check_running_jobs_guard.py"

if (-not $Force) {
    if (-not (Test-Path $guardScript)) {
        throw "Fail-closed: missing running-job guard script at $guardScript"
    }
    $guardOut = & $pyExe $guardScript --db $DbPath
    $guardRc = $LASTEXITCODE
    foreach ($line in $guardOut) { Write-Output $line }
    if ($CheckOnly) {
        exit $guardRc
    }
    if ($guardRc -ne 0) {
        Write-Error "ABORTED_ACTIVE_RUNNING_JOBS: Refusing to restart :19080 while active RUNNING job(s) exist. Wait for completion or re-run with -Force."
        exit 2
    }
} elseif ($CheckOnly) {
    Write-Output "[WARN] -CheckOnly with -Force skips active RUNNING job check"
    exit 0
}

$before = Get-CimInstance Win32_Process | Where-Object {
    $_.Name -like 'python*' -and $_.CommandLine -like '*v2_supervisor_service.py*'
}
$beforePids = ($before | ForEach-Object { $_.ProcessId }) -join ','
Write-Output "BEFORE_PY_PIDS=$beforePids"

foreach ($p in $before) {
    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
}
foreach ($c in (Get-NetTCPConnection -LocalPort 19080 -State Listen -ErrorAction SilentlyContinue)) {
    if ($c.OwningProcess -ne $PID) {
        Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue
    }
}
Start-Sleep -Seconds 2

$remProcs = @(Get-CimInstance Win32_Process | Where-Object {
    $_.Name -like 'python*' -and $_.CommandLine -like '*v2_supervisor_service.py*'
}).Count
$remPort = @(Get-NetTCPConnection -LocalPort 19080 -State Listen -ErrorAction SilentlyContinue).Count
Write-Output "AFTER_KILL_PY_PROCS=$remProcs"
Write-Output "AFTER_KILL_PORT19080=$remPort"
if ($remProcs -ne 0 -or $remPort -ne 0) {
    throw "Failed to clear supervisor processes or port 19080 (procs=$remProcs, port=$remPort)"
}

Start-ScheduledTask -TaskName 'GeoLabV2SupervisorS1'
Start-Sleep -Seconds 4

$health = Invoke-RestMethod -Uri 'http://100.68.108.108:19080/health' -TimeoutSec 5
Write-Output ("HEALTH=" + ($health | ConvertTo-Json -Compress))
if ($health.session_id -ne 1 -or $health.status -ne 'ok') {
    throw "Unexpected health payload: $($health | ConvertTo-Json -Compress)"
}
