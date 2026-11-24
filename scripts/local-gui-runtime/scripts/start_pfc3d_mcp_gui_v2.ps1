param([string]$PlotName = "MCP Live Model")

$ErrorActionPreference = "Stop"

$runtime = Split-Path -Parent $PSScriptRoot
$guiExe = "D:\Program Files\Itasca\ItascaSoftware900\exe64\pfc3d900_gui.exe"
$bridgeDat = Join-Path $PSScriptRoot "start_bridge_pfc3d_gui_v2.dat"
$productRoot = Join-Path $runtime "products\pfc3d"
$runLog = Join-Path $runtime "logs\pfc3d-gui-v2-launch.log"
$bridgeLog = Join-Path $runtime "logs\pfc3d-bridge-9012-gui-v2.log"
$healthUri = "http://127.0.0.1:9012/health"
function Write-RunLog([string]$Message) {
    $line = "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss.fff"), $Message
    $line | Tee-Object -FilePath $runLog -Append
}

New-Item -ItemType Directory -Force -Path (Split-Path -Parent $runLog) | Out-Null
New-Item -ItemType Directory -Force -Path $productRoot | Out-Null
Write-RunLog "START version=v2 auto_plot='MCP Live Model' item=ball"

if (Get-Process -Name "pfc3d900_gui" -ErrorAction SilentlyContinue) {
    throw "PFC3D 9.0 GUI is already running; refusing to start a second session."
}

if (Get-NetTCPConnection -LocalPort 9012 -State Listen -ErrorAction SilentlyContinue) {
    throw "Port 9012 is already in use."
}

if (-not (Test-Path -LiteralPath $guiExe)) {
    throw "PFC3D GUI not found: $guiExe"
}

if (-not (Test-Path -LiteralPath $bridgeDat)) {
    throw "Bridge data file not found: $bridgeDat"
}

$argument = 'call "{0}"' -f $bridgeDat
$process = Start-Process -FilePath $guiExe -ArgumentList $argument -WorkingDirectory $productRoot -PassThru
Write-RunLog "GUI_STARTED pid=$($process.Id) dat=$bridgeDat"

$deadline = (Get-Date).AddSeconds(75)
$health = $null
$earlyDocked = $false
$layoutScript = Join-Path $PSScriptRoot "itasca_gui_layout.ps1"
while ((Get-Date) -lt $deadline) {
    $process.Refresh()
    if ($process.HasExited) {
        throw "PFC3D GUI exited before the Bridge became healthy (exit=$($process.ExitCode))."
    }
    if (-not $earlyDocked -and $process.MainWindowHandle -ne [IntPtr]::Zero -and (Test-Path -LiteralPath $layoutScript)) {
        $earlyDocked = $true
        try {
            & powershell -NoProfile -ExecutionPolicy Bypass -File $layoutScript -Action tile -AutoCodex -Product pfc3d -LayoutMode side 2>&1 | Out-Null
        } catch { }
    }

    try {
        $health = Invoke-RestMethod -Uri $healthUri -TimeoutSec 2
    }
    catch {
        $health = $null
    }

    if ($health) {
        break
    }

    Start-Sleep -Milliseconds 500
}

if (-not $health) {
    throw "PFC3D GUI is running, but the Bridge did not become healthy within 75 seconds."
}

if ($health.version -notmatch '^0\.6\.(1[2-9]|[2-9]\d)$' -or $health.runtime_mode -ne "gui") {
    throw "Unexpected Bridge state: version=$($health.version), runtime_mode=$($health.runtime_mode)."
}

. (Join-Path $PSScriptRoot "itasca_gui_boot.ps1")
$boot = Invoke-ItascaGuiBoot -Product "pfc3d" -Port 9012 -RuntimeRoot $runtime -PlotName $PlotName

$process.Refresh()
Write-RunLog ("BRIDGE_HEALTHY pid={0} version={1} runtime_mode={2} codex_tiled={3} plot_visible={4}" -f $process.Id, $health.version, $health.runtime_mode, $boot.CodexTiled, $boot.PlotVisible)
foreach ($tileLine in $boot.TileOutput) { Write-RunLog ("TILE " + $tileLine) }
if ($boot.PlotError) { Write-RunLog ("PLOT_FRONT_ERROR " + $boot.PlotError) }

if (-not $boot.PlotVisible) {
    throw ("PFC3D bridge is healthy but the '{0}' plot is not visible " +
        "(state={1}, error={2}). Run stop_itasca_mcp_gui.ps1 -Product pfc3d and retry." -f $PlotName, $boot.PlotState, $boot.PlotError)
}

[PSCustomObject]@{
    ProcessId = $process.Id
    WindowTitle = $process.MainWindowTitle
    MainWindowHandle = $process.MainWindowHandle
    Responding = $process.Responding
    BridgeVersion = $health.version
    RuntimeMode = $health.runtime_mode
    PlotName = $PlotName
    PlotItem = "ball"
    PlotReady = $boot.PlotVisible
    PlotVisible = $boot.PlotVisible
    CodexTiled = $boot.CodexTiled
    Health = $healthUri
    BridgeLog = $bridgeLog
    KeptOpen = $true
}
