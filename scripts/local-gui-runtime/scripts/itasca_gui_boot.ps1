# Shared post-launch bootstrap for the 9.0 GUI launchers.
#
# Dot-source this file, then call Invoke-ItascaGuiBoot. It does the two things
# the launchers used to fake:
#   1. real split screen  (Codex left half, product right half)
#   2. real plot visibility (the named dock is actually visible)
#
# The plot name defaults to "MCP Live Model"; pass -PlotName to front a plot
# that the loaded project already defines (for example "PFC2D Combined").
#
# ASCII only, no BOM: PowerShell 5.1 reads BOM-less UTF-8 as GBK and would eat
# quotes inside Chinese comments.

function Invoke-ItascaGuiBoot {
    param(
        [Parameter(Mandatory = $true)][string]$Product,
        [Parameter(Mandatory = $true)][int]$Port,
        [string]$RuntimeRoot = "",
        [string]$PlotName = "MCP Live Model",
        [int]$Attempts = 3,
        [int]$SettleMilliseconds = 1200
    )

    if (-not $RuntimeRoot) {
        $RuntimeRoot = Split-Path -Parent $PSScriptRoot
    }
    $layout = Join-Path $PSScriptRoot "itasca_gui_layout.ps1"
    $frontScript = Join-Path $PSScriptRoot "itasca_plot_front.py"
    if (-not (Test-Path -LiteralPath $layout)) {
        throw "layout script missing: $layout"
    }
    if (-not (Test-Path -LiteralPath $frontScript)) {
        throw "plot front script missing: $frontScript"
    }

    $python = $env:ITASCA_MCP_PYTHON
    if (-not $python -or -not (Test-Path -LiteralPath $python)) {
        $python = Join-Path $RuntimeRoot "mcp-venv\Scripts\python.exe"
    }
    if (-not (Test-Path -LiteralPath $python)) {
        throw "MCP-capable python not found; set ITASCA_MCP_PYTHON."
    }

    $tileLog = New-Object System.Collections.ArrayList
    $plotDetail = $null
    $plotVisible = $false
    $codexTiled = $false
    $jsonPath = Join-Path $env:TEMP ("itasca_plot_front_{0}_{1}.json" -f $Product, $Port)

    # Callers run with $ErrorActionPreference = 'Stop'; native tools that write
    # to stderr (python logging, powershell -File) would then abort the boot.
    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'

    for ($attempt = 1; $attempt -le $Attempts; $attempt++) {
        $tileOut = & powershell -NoProfile -ExecutionPolicy Bypass -File $layout -Action tile -AutoCodex -Product $Product 2>&1
        foreach ($line in $tileOut) { [void]$tileLog.Add([string]$line) }
        $codexTiled = [bool]($tileOut | Where-Object { $_ -match '^codex\s+.*->' })

        Start-Sleep -Milliseconds $SettleMilliseconds

        if (Test-Path -LiteralPath $jsonPath) { Remove-Item -LiteralPath $jsonPath -Force -ErrorAction SilentlyContinue }
        & $python -X utf8 $frontScript --port $Port --product $Product --name $PlotName --json-out $jsonPath 2>&1 | Out-Null
        if (Test-Path -LiteralPath $jsonPath) {
            try { $plotDetail = Get-Content -LiteralPath $jsonPath -Raw | ConvertFrom-Json } catch { $plotDetail = $null }
        }
        if ($plotDetail -and $plotDetail.plot -and $plotDetail.plot.visible) {
            $plotVisible = $true
            break
        }
        Start-Sleep -Milliseconds 800
    }

    $ErrorActionPreference = $previousPreference

    if (Test-Path -LiteralPath $jsonPath) { Remove-Item -LiteralPath $jsonPath -Force -ErrorAction SilentlyContinue }

    return [PSCustomObject]@{
        Product        = $Product
        Port           = $Port
        CodexTiled     = $codexTiled
        PlotVisible    = $plotVisible
        PlotName       = $PlotName
        PlotState      = if ($plotDetail -and $plotDetail.plot) { $plotDetail.plot.state } else { "" }
        PlotRestored   = if ($plotDetail -and $plotDetail.plot) { $plotDetail.plot.restored } else { $false }
        PlotError      = if ($plotDetail -and $plotDetail.plot) { $plotDetail.plot.error } else { "no probe output" }
        TileOutput     = @($tileLog)
    }
}
