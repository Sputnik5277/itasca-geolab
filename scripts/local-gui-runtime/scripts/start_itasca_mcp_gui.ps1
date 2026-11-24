[CmdletBinding()]
param(
    [ValidateSet("FLAC3D", "PFC3D", "3DEC", "PFC2D")]
    [string]$Product,

    [switch]$ListOnly
)

$ErrorActionPreference = "Stop"

$itascaRoot = "D:\Program Files\Itasca\"
$officialSupportPath = "ItascaSoftware900\exe64\Tools\TechnicalSupport.exe"

function Test-ItascaGuiProcess {
    param($Process)

    try {
        if ($Process.MainWindowHandle -eq 0 -or [string]::IsNullOrWhiteSpace($Process.Path)) {
            return $false
        }

        if (-not $Process.Path.StartsWith($itascaRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
            return $false
        }

        $relativePath = $Process.Path.Substring($itascaRoot.Length).Replace("/", "\")
        if ($relativePath -ieq $officialSupportPath) {
            return $false
        }

        return $true
    }
    catch {
        return $false
    }
}

$routes = [ordered]@{
    FLAC3D = [pscustomobject]@{
        Product = "FLAC3D 9.0"
        Port = 9011
        Launcher = Join-Path $PSScriptRoot "start_flac3d_mcp_gui_v2.ps1"
        BridgeVersion = "0.6.13"
    }
    PFC3D = [pscustomobject]@{
        Product = "PFC3D 9.0"
        Port = 9012
        Launcher = Join-Path $PSScriptRoot "start_pfc3d_mcp_gui_v2.ps1"
        BridgeVersion = "0.6.13"
    }
    "3DEC" = [pscustomobject]@{
        Product = "3DEC 9.0"
        Port = 9013
        Launcher = Join-Path $PSScriptRoot "start_3dec_mcp_gui_v3.ps1"
        BridgeVersion = "0.6.13"
    }
    PFC2D = [pscustomobject]@{
        Product = "PFC2D 9.0"
        Port = 9014
        Launcher = Join-Path $PSScriptRoot "start_pfc2d_mcp_gui_v2.ps1"
        BridgeVersion = "0.6.13"
    }
}

if ($ListOnly) {
    $selected = if ($Product) {
        @($routes[$Product])
    }
    else {
        @($routes.Values)
    }

    $selected | Select-Object Product, Port, BridgeVersion, Launcher
    return
}

if (-not $Product) {
    throw "Specify -Product FLAC3D, PFC3D, 3DEC or PFC2D. Use -ListOnly to inspect the canonical routes."
}

$route = $routes[$Product]
if (-not (Test-Path -LiteralPath $route.Launcher)) {
    throw "Canonical launcher not found: $($route.Launcher)"
}

$runningGui = @(Get-Process -ErrorAction SilentlyContinue | Where-Object {
    Test-ItascaGuiProcess $_
})
if ($runningGui.Count -gt 0) {
    $details = $runningGui |
        Select-Object Id, ProcessName, MainWindowTitle |
        Format-Table -AutoSize |
        Out-String
    throw "Another Itasca GUI is already running. Close it before starting $($route.Product).`n$details"
}

$occupiedPorts = @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue |
    Where-Object { $_.LocalPort -in 9011, 9012, 9013, 9014 })
if ($occupiedPorts.Count -gt 0) {
    $details = $occupiedPorts |
        Select-Object LocalAddress, LocalPort, OwningProcess |
        Format-Table -AutoSize |
        Out-String
    throw "An Itasca MCP port is already in use. Confirm the previous process has fully exited.`n$details"
}

Write-Verbose "Starting $($route.Product) through $($route.Launcher)"
& $route.Launcher
