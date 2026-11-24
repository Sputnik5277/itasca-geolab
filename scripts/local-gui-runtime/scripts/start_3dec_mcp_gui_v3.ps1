param([string]$PlotName = "MCP Live Model")

$ErrorActionPreference = "Stop"

$runtime = Split-Path -Parent $PSScriptRoot
$guiExe = "D:\Program Files\Itasca\ItascaSoftware900\exe64\3dec900_gui.exe"
$bridgeDat = Join-Path $PSScriptRoot "start_bridge_3dec_gui_v3.dat"
$productRoot = Join-Path $runtime "products\3dec"
$runLog = Join-Path $runtime "logs\3dec-gui-v3-launch.log"
$bridgeLog = Join-Path $runtime "logs\3dec-bridge-9013-gui-v3.log"
$healthUri = "http://127.0.0.1:9013/health"
function Write-RunLog([string]$Message) {
    $line = "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss.fff"), $Message
    $line | Tee-Object -FilePath $runLog -Append
}

New-Item -ItemType Directory -Force -Path (Split-Path -Parent $runLog) | Out-Null
Write-RunLog "START version=v3 auto_plot='MCP Live Model' item=block"

if (Get-Process -Name "3dec900_gui" -ErrorAction SilentlyContinue) {
    throw "3DEC 9.0 GUI is already running; refusing to start a second session."
}

if (Get-NetTCPConnection -LocalPort 9013 -State Listen -ErrorAction SilentlyContinue) {
    throw "Port 9013 is already in use."
}

if (-not (Test-Path -LiteralPath $guiExe)) {
    throw "3DEC GUI not found: $guiExe"
}

if (-not (Test-Path -LiteralPath $bridgeDat)) {
    throw "Bridge data file not found: $bridgeDat"
}

$argument = 'call "{0}"' -f $bridgeDat
$process = Start-Process -FilePath $guiExe -ArgumentList $argument -WorkingDirectory $productRoot -PassThru
Write-RunLog "GUI_STARTED pid=$($process.Id) dat=$bridgeDat"

$deadline = (Get-Date).AddSeconds(90)
$health = $null
while ((Get-Date) -lt $deadline) {
    $process.Refresh()
    if ($process.HasExited) {
        throw "3DEC GUI exited before the Bridge became healthy (exit=$($process.ExitCode))."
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
    throw "3DEC GUI is running, but the Bridge did not become healthy within 90 seconds."
}

if ($health.version -ne "0.6.12" -or $health.runtime_mode -ne "gui") {
    throw "Unexpected Bridge state: version=$($health.version), runtime_mode=$($health.runtime_mode)."
}

. (Join-Path $PSScriptRoot "itasca_gui_boot.ps1")
$boot = Invoke-ItascaGuiBoot -Product "3dec" -Port 9013 -RuntimeRoot $runtime -PlotName $PlotName

$process.Refresh()
Write-RunLog ("BRIDGE_HEALTHY pid={0} version={1} runtime_mode={2} codex_tiled={3} plot_visible={4}" -f $process.Id, $health.version, $health.runtime_mode, $boot.CodexTiled, $boot.PlotVisible)
foreach ($tileLine in $boot.TileOutput) { Write-RunLog ("TILE " + $tileLine) }
if ($boot.PlotError) { Write-RunLog ("PLOT_FRONT_ERROR " + $boot.PlotError) }

if (-not $boot.PlotVisible) {
    throw ("3DEC bridge is healthy but the '{0}' plot is not visible " +
        "(state={1}, error={2}). Run stop_itasca_mcp_gui.ps1 -Product 3dec and retry." -f $PlotName, $boot.PlotState, $boot.PlotError)
}

[PSCustomObject]@{
    ProcessId = $process.Id
    WindowTitle = $process.MainWindowTitle
    MainWindowHandle = $process.MainWindowHandle
    Responding = $process.Responding
    BridgeVersion = $health.version
    RuntimeMode = $health.runtime_mode
    PlotName = $PlotName
    PlotItem = "block"
    PlotReady = $boot.PlotVisible
    PlotVisible = $boot.PlotVisible
    CodexTiled = $boot.CodexTiled
    Health = $healthUri
    BridgeLog = $bridgeLog
    KeptOpen = $true
}
