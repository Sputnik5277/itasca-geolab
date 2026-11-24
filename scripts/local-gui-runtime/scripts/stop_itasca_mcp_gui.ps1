<#
Close Itasca GUIs and prove the ports went quiet.

Every session ends here. A GUI left behind keeps the port, keeps the model in
RAM, and makes the next launcher refuse to start ("already running").

Usage:
  powershell -NoProfile -File stop_itasca_mcp_gui.ps1 -Product pfc2d
  powershell -NoProfile -File stop_itasca_mcp_gui.ps1 -Product all
  powershell -NoProfile -File stop_itasca_mcp_gui.ps1 -Product all -IncludeLegacy

Exit code 0 only when every selected GUI is gone and its port is free.
ASCII only, no BOM (PowerShell 5.1 reads BOM-less UTF-8 as GBK).
#>
param(
    [ValidateSet('pfc2d', 'pfc3d', 'flac3d', '3dec', 'all')][string]$Product = 'all',
    [int]$GracefulSeconds = 8,
    [switch]$IncludeLegacy,
    [switch]$KeepOrphans,
    [int]$ExpectedPid = 0,
    [switch]$GracefulOnly,
    [ValidateSet('None', 'Discard', 'Refuse')][string]$DialogAction = 'None'
)

$ErrorActionPreference = "Stop"
if ($ExpectedPid -and ($Product -eq 'all' -or $IncludeLegacy)) {
    throw "ExpectedPid requires exactly one current product."
}

$Spec = @{
    flac3d = @{ Proc = 'flac3d900_gui'; Port = 9011 }
    pfc3d  = @{ Proc = 'pfc3d900_gui'; Port = 9012 }
    '3dec' = @{ Proc = '3dec900_gui'; Port = 9013 }
    pfc2d  = @{ Proc = 'pfc2d900_gui'; Port = 9014 }
}
$Order = @('flac3d', 'pfc3d', '3dec', 'pfc2d')
$LegacyNames = @('pfc2d700_gui', 'pfc3d700_gui', 'flac3d700_gui', 'flac2d700_gui', '3dec700_gui')

$selected = @()
if ($Product -eq 'all') { $selected = @($Order) } else { $selected = @($Product) }
$report = New-Object System.Collections.ArrayList
$failures = New-Object System.Collections.ArrayList
$closeRequests = New-Object System.Collections.ArrayList

function Close-Gui([string]$name, [int]$gracefulSeconds) {
    $procs = @(Get-Process -Name $name -ErrorAction SilentlyContinue)
    if ($ExpectedPid -and ($procs.Count -ne 1 -or $procs[0].Id -ne $ExpectedPid)) {
        throw "Expected exactly one $name process with PID $ExpectedPid."
    }
    if ($procs.Count -eq 0) {
        [void]$report.Add(("proc  {0,-14} ALREADY_DOWN" -f $name))
        return
    }
    foreach ($proc in $procs) {
        $submitted = $null
        $submitError = $null
        try { $submitted = [bool]$proc.CloseMainWindow() } catch { $submitError = $_.Exception.Message }
        $dialog = $null
        $dialogUnresolved = $false
        if ($DialogAction -ne 'None') {
            # The 'Save changes?' QMessageBox appears only after CloseMainWindow(); resolve it for THIS pid only.
            $resolver = Join-Path $PSScriptRoot 'itasca_dialog_resolve.ps1'
            $line = (& powershell -NoProfile -ExecutionPolicy Bypass -File $resolver -TargetPid $proc.Id -Action $DialogAction -WaitSeconds 4 2>&1 | Out-String)
            $dialog = ($line -split "`n" | Where-Object { $_ -like 'DIALOG_RESULT *' } | Select-Object -First 1)
            if ($dialog) { $dialog = $dialog.Trim().Substring(14) }
            # A dialog that was found but not resolved (unrecognised box, disabled button, UIA error, Refuse) must never
            # be answered by killing the process: that would silently throw away the model.
            if ($dialog) {
                try { $d = $dialog | ConvertFrom-Json; if ($d.found -and -not $d.clicked) { $dialogUnresolved = $true } } catch { $dialogUnresolved = $true }
            } else { $dialogUnresolved = $true }
            if ($dialogUnresolved) { $script:holdForce = $true }
        }
        [void]$closeRequests.Add(@{ pid = $proc.Id; submitted = $submitted; error = $submitError; dialog = $dialog })
    }
    $deadline = (Get-Date).AddSeconds($gracefulSeconds)
    while ((Get-Date) -lt $deadline) {
        if (-not (Get-Process -Name $name -ErrorAction SilentlyContinue)) { break }
        Start-Sleep -Milliseconds 250
    }
    $left = @(Get-Process -Name $name -ErrorAction SilentlyContinue)
    $forced = $false
    if (-not $GracefulOnly -and -not $script:holdForce) { foreach ($proc in $left) {
        try { Stop-Process -Id $proc.Id -Force -ErrorAction Stop; $forced = $true } catch { }
    } }
    $wait = (Get-Date).AddSeconds(10)
    while ((Get-Date) -lt $wait) {
        if (-not (Get-Process -Name $name -ErrorAction SilentlyContinue)) { break }
        Start-Sleep -Milliseconds 250
    }
    $final = @(Get-Process -Name $name -ErrorAction SilentlyContinue)
    $ids = ($procs | ForEach-Object { $_.Id }) -join ','
    if ($final.Count -eq 0) {
        [void]$report.Add(("proc  {0,-14} CLOSED pid={1} forced={2}" -f $name, $ids, $forced))
    } else {
        [void]$report.Add(("proc  {0,-14} STILL_RUNNING pid={1}" -f $name, (($final | ForEach-Object { $_.Id }) -join ',')))
        [void]$failures.Add("$name still running" + $(if ($script:holdForce) { ' (dialog not resolved; force-kill withheld)' } else { '' }))
    }
}

function Test-PortFree([int]$port) {
    $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($conn) {
        [void]$report.Add(("port  {0} LISTENING pid={1}" -f $port, $conn.OwningProcess))
        return $false
    }
    $netstat = "$env:SystemRoot\System32/netstat.exe"
    if (Test-Path $netstat) {
        $line = (& $netstat -ano | Select-String 'LISTENING' | Select-String ":$port\s") | Select-Object -First 1
    } else {
        $line = $null
    }
    if ($line) {
        [void]$report.Add(("port  {0} LISTENING (netstat) {1}" -f $port, $line.Line.Trim()))
        return $false
    }
    [void]$report.Add(("port  {0} FREE" -f $port))
    return $true
}

foreach ($item in $selected) {
    $entry = $Spec[$item]
    if (-not $entry) { throw ("unknown product in selection: [{0}] of [{1}]" -f $item, ($selected -join ',')) }
    if ($ExpectedPid) {
        $owners = @(Get-NetTCPConnection -LocalPort $entry.Port -State Listen -ErrorAction SilentlyContinue |
            Select-Object -ExpandProperty OwningProcess -Unique)
        if ($owners.Count -ne 1 -or $owners[0] -ne $ExpectedPid) {
            throw "Port $($entry.Port) does not belong to PID $ExpectedPid."
        }
    }
    Close-Gui ([string]$entry.Proc) $GracefulSeconds
    if (-not (Test-PortFree ([int]$entry.Port))) { [void]$failures.Add("$item port $($entry.Port) still listening") }
}

if ($IncludeLegacy) {
    foreach ($name in $LegacyNames) { Close-Gui $name $GracefulSeconds }
}

if (-not $KeepOrphans -and -not $GracefulOnly -and -not $ExpectedPid) {
    # The stdio bridge client runs as python.exe -m itasca_personal.server, so its
    # process name is "python", never "itasca_personal.server". Match on command
    # line instead, otherwise the orphan sweep silently matches nothing.
    $clients = @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and ($_.CommandLine -like '*itasca_personal.server*') })
    $orphans = @()
    $live = 0
    foreach ($client in $clients) {
        $parentId = [int]$client.ParentProcessId
        $parentAlive = $false
        if ($parentId -gt 0) {
            $parentAlive = [bool](Get-Process -Id $parentId -ErrorAction SilentlyContinue)
        }
        if ($parentAlive) { $live++ } else { $orphans += $client.ProcessId }
    }
    foreach ($orphanId in $orphans) {
        try { Stop-Process -Id $orphanId -Force -ErrorAction Stop } catch { }
    }
    [void]$report.Add(("client itasca_personal.server live={0} orphan_cleared={1}" -f $live, $orphans.Count))
    $stillOrphan = 0
    foreach ($left in @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
            Where-Object { $_.CommandLine -and ($_.CommandLine -like '*itasca_personal.server*') })) {
        $leftParent = [int]$left.ParentProcessId
        $leftAlive = $false
        if ($leftParent -gt 0) { $leftAlive = [bool](Get-Process -Id $leftParent -ErrorAction SilentlyContinue) }
        if (-not $leftAlive) { $stillOrphan++ }
    }
    [void]$report.Add(("client itasca_personal.server orphan_remaining={0}" -f $stillOrphan))
}

$report | ForEach-Object { Write-Output $_ }

$evidence = [PSCustomObject]@{
    Product   = $Product
    Legacy    = [bool]$IncludeLegacy
    Ok        = ($failures.Count -eq 0)
    Failures  = @($failures)
    CloseRequests = @($closeRequests)
    At        = (Get-Date -Format "yyyy-MM-dd HH:mm:ss")
}
Write-Output ("STOP_RESULT " + ($evidence | ConvertTo-Json -Compress -Depth 5))

if ($failures.Count -gt 0) { exit 1 }
exit 0
