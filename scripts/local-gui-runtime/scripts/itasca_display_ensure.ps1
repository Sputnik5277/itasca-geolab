<#
 Ensure the PRIMARY display runs at the fixed working resolution (default 2560x1440).

 Why: the split-screen layout needs a 2560-wide desktop. On this machine a remote-session
 switch (GameViewer) re-enumerates the displays and the desktop silently falls back to
 1024x768, after which no side-by-side or stacked layout can fit.

 Contract (one JSON line "DISPLAY_JSON {...}" plus exit code):
   exit 0  ok=true   resolution is, or was changed to, the target (read back after the change)
   exit 3  ok=false  could not reach the target; "reason" says why. Nothing else is touched.
 -CheckOnly  : read and report, never change anything.
 The change is dynamic (CDS_FULLSCREEN is NOT used, CDS_UPDATEREGISTRY is NOT used): it is not
 written to the registry and does not outlive the logon session. ASCII only, PowerShell 5.1.
#>
param(
  [int]$Width = 2560,
  [int]$Height = 1440,
  [switch]$CheckOnly,
  [int]$SettleMs = 1500
)
$ErrorActionPreference = 'Stop'
Add-Type @"
using System; using System.Runtime.InteropServices;
[StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
public struct DEVMODE { [MarshalAs(UnmanagedType.ByValTStr, SizeConst=32)] public string dmDeviceName; public short dmSpecVersion, dmDriverVersion, dmSize, dmDriverExtra; public int dmFields; public int dmPositionX, dmPositionY; public int dmDisplayOrientation, dmDisplayFixedOutput; public short dmColor, dmDuplex, dmYResolution, dmTTOption, dmCollate; [MarshalAs(UnmanagedType.ByValTStr, SizeConst=32)] public string dmFormName; public short dmLogPixels; public int dmBitsPerPel, dmPelsWidth, dmPelsHeight, dmDisplayFlags, dmDisplayFrequency, dmICMMethod, dmICMIntent, dmMediaType, dmDitherType, dmReserved1, dmReserved2, dmPanningWidth, dmPanningHeight; }
public class DispEnsure {
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern bool EnumDisplaySettings(string d, int m, ref DEVMODE dm);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int ChangeDisplaySettingsEx(string d, ref DEVMODE dm, IntPtr h, uint f, IntPtr l);
  [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr c);
  [DllImport("user32.dll")] public static extern int GetSystemMetrics(int i);
}
"@
Add-Type -AssemblyName System.Windows.Forms
[void][DispEnsure]::SetProcessDpiAwarenessContext([IntPtr](-4))   # PerMonitorV2, so metrics are physical

function New-Mode { $m = New-Object DEVMODE; $m.dmSize = 220; return $m }
function Emit([bool]$ok, [string]$reason, $extra) {
  $o = [ordered]@{ ok = $ok; reason = $reason; target = "${Width}x${Height}"; check_only = [bool]$CheckOnly }
  foreach ($k in $extra.Keys) { $o[$k] = $extra[$k] }
  Write-Output ("DISPLAY_JSON " + ($o | ConvertTo-Json -Compress -Depth 5))
}
function Read-Primary {
  $dev = [System.Windows.Forms.Screen]::PrimaryScreen.DeviceName
  $m = New-Mode
  if (-not [DispEnsure]::EnumDisplaySettings($dev, -1, [ref]$m)) { throw "EnumDisplaySettings failed for $dev" }
  return [pscustomobject]@{ Device = $dev; W = $m.dmPelsWidth; H = $m.dmPelsHeight; Hz = $m.dmDisplayFrequency; Mode = $m
    MetricsW = [DispEnsure]::GetSystemMetrics(0); MetricsH = [DispEnsure]::GetSystemMetrics(1)
    Monitors = [DispEnsure]::GetSystemMetrics(80) }
}

try {
  $before = Read-Primary
  $info = @{ device = $before.Device; before = "$($before.W)x$($before.H)@$($before.Hz)"; metrics_before = "$($before.MetricsW)x$($before.MetricsH)"; monitors = $before.Monitors }
  if ($before.W -eq $Width -and $before.H -eq $Height) { $info.changed = $false; Emit $true 'already_at_target' $info; exit 0 }
  if ($CheckOnly) { $info.changed = $false; Emit $false 'below_target_check_only' $info; exit 3 }

  # Pick a listed mode: exact size, highest refresh not above the current one when possible.
  $cands = @()
  for ($k = 0; $k -lt 4000; $k++) {
    $mm = New-Mode
    if (-not [DispEnsure]::EnumDisplaySettings($before.Device, $k, [ref]$mm)) { break }
    if ($mm.dmPelsWidth -eq $Width -and $mm.dmPelsHeight -eq $Height -and $mm.dmBitsPerPel -ge 24) { $cands += $mm }
  }
  if ($cands.Count -eq 0) { $info.changed = $false; Emit $false 'target_mode_not_listed_by_driver' $info; exit 3 }
  $pick = ($cands | Sort-Object { [math]::Abs($_.dmDisplayFrequency - 60) } | Select-Object -First 1)
  $pick.dmFields = 0x80000 -bor 0x100000 -bor 0x400000 -bor 0x40000   # DM_PELSWIDTH|DM_PELSHEIGHT|DM_DISPLAYFREQUENCY|DM_BITSPERPEL
  $info.picked = "$($pick.dmPelsWidth)x$($pick.dmPelsHeight)@$($pick.dmDisplayFrequency)"

  $test = [DispEnsure]::ChangeDisplaySettingsEx($before.Device, [ref]$pick, [IntPtr]::Zero, 0x2, [IntPtr]::Zero)  # CDS_TEST
  $info.cds_test = $test
  if ($test -ne 0) { $info.changed = $false; Emit $false 'driver_rejected_mode_test' $info; exit 3 }
  $res = [DispEnsure]::ChangeDisplaySettingsEx($before.Device, [ref]$pick, [IntPtr]::Zero, 0, [IntPtr]::Zero)      # dynamic, no registry write
  $info.cds_apply = $res
  Start-Sleep -Milliseconds $SettleMs
  $after = Read-Primary
  $info.after = "$($after.W)x$($after.H)@$($after.Hz)"; $info.metrics_after = "$($after.MetricsW)x$($after.MetricsH)"
  $ok = ($res -eq 0 -and $after.W -eq $Width -and $after.H -eq $Height -and $after.MetricsW -eq $Width -and $after.MetricsH -eq $Height)
  $info.changed = $ok
  if ($ok) { Emit $true 'changed_to_target' $info; exit 0 }
  Emit $false 'read_back_does_not_match_target' $info; exit 3
} catch {
  Emit $false ('exception: ' + $_.Exception.Message) @{}
  exit 3
}
