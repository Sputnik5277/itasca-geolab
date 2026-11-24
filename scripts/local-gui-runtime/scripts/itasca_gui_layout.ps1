<#
Itasca GUI window layout / activation / capture.

This script is the single place that decides WHERE the windows go, so it also owns
the coordinate system they are placed in. Windows virtualizes every coordinate a
DPI-unaware process reads: GetWindowRect, monitor work areas and CopyFromScreen all
come back in scaled "logical" pixels -- which is how a 2560x1440 desktop was once
measured as 1024x768. Placing windows from those numbers puts them somewhere other
than where the caller asked, and the caller cannot tell, because the numbers look
self-consistent.

So DPI awareness is established BEFORE any geometry is read, the achieved level is
read back rather than assumed, and every reported rect is labelled with the space it
is measured in. When Per-Monitor V2 cannot be reached the run says so in
LAYOUT_JSON.dpi and does not claim a physical-pixel split.

Actions:
  list     list DPI context, monitors, and the four 9.0 product windows
  tile     place Alma on the left and the product(s) on the right of the monitor
           that hosts them (side by side, falling back to stacked)
  focus    bring one product to the real foreground (AttachThreadInput)
  capture  focus then grab the window's visible frame to PNG
  desktop  grab the whole virtual desktop to PNG (evidence, never cropped)

Output contract: the human lines are unchanged for older callers (a 'codex pid=..'
line and a '<product> pid=.. -> x,y wxh' line), and one
  LAYOUT_JSON {...}
line carries everything a verifier needs: dpi mode and level, the target monitor with
its work area, per-window rects, the requested rects, and the checks. A caller must
recompute the checks from the rects -- the booleans are a cross-check, not the evidence.

Exit codes: 0 = applied and verified; 3 = applied but verification failed (do NOT
report this as a split); 4 = no product window to place.

ASCII only, no BOM: PowerShell 5.1 reads BOM-less UTF-8 as GBK and would eat quotes.

Examples:
  powershell -NoProfile -File itasca_gui_layout.ps1 -Action list
  powershell -NoProfile -File itasca_gui_layout.ps1 -Action tile -AutoCodex -Product pfc3d
  powershell -NoProfile -File itasca_gui_layout.ps1 -Action desktop -Out D:\tmp\desk.png
#>
[CmdletBinding()]
param(
  [ValidateSet('list','tile','focus','capture','desktop')][string]$Action = 'list',
  [ValidateSet('pfc2d','pfc3d','flac3d','3dec','')][string]$Product = '',
  [string]$Out = '',
  [int]$CodexPid = 0,
  [switch]$AutoCodex,
  [switch]$NoFocus,
  [ValidateSet('auto','side','stack')][string]$LayoutMode = 'auto',
  [int]$GapPx = 0,
  [int]$TolerancePx = 1,
  [int]$MinWidth = 320,
  [int]$MinHeight = 240
)

$ErrorActionPreference = 'Stop'

# Contract bounds. These exist so a caller cannot widen a tolerance until a bad
# layout passes: the numbers below are the whole legal range, not a default.
if ($TolerancePx -lt 0 -or $TolerancePx -gt 4) { throw "TolerancePx must be 0..4 (got $TolerancePx)" }
if ($GapPx -lt 0 -or $GapPx -gt 200) { throw "GapPx must be 0..200 (got $GapPx)" }
if ($MinWidth -lt 100 -or $MinWidth -gt 4000) { throw "MinWidth must be 100..4000 (got $MinWidth)" }
if ($MinHeight -lt 100 -or $MinHeight -gt 4000) { throw "MinHeight must be 100..4000 (got $MinHeight)" }

Add-Type -AssemblyName System.Drawing | Out-Null

Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;

public class Win32Layout {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
  [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
  public struct MONITORINFOEXW {
    public int cbSize; public RECT rcMonitor; public RECT rcWork; public uint dwFlags;
    [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string szDevice;
  }
  public delegate bool MonitorEnumProc(IntPtr hMon, IntPtr hdc, IntPtr lprc, IntPtr data);
  public delegate bool EnumWindowsProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc proc, IntPtr data);

  [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr ctx);
  [DllImport("user32.dll")] public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr ctx);
  [DllImport("user32.dll")] public static extern IntPtr GetThreadDpiAwarenessContext();
  [DllImport("user32.dll")] public static extern int GetAwarenessFromDpiAwarenessContext(IntPtr ctx);
  [DllImport("user32.dll")] public static extern bool AreDpiAwarenessContextsEqual(IntPtr a, IntPtr b);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
  [DllImport("user32.dll")] public static extern uint GetDpiForWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern uint GetDpiForSystem();
  [DllImport("user32.dll")] public static extern int GetSystemMetrics(int i);
  [DllImport("user32.dll")] public static extern bool EnumDisplayMonitors(IntPtr hdc, IntPtr clip, MonitorEnumProc proc, IntPtr data);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern bool GetMonitorInfoW(IntPtr h, ref MONITORINFOEXW mi);
  [DllImport("user32.dll")] public static extern IntPtr MonitorFromWindow(IntPtr h, uint flags);
  [DllImport("user32.dll")] public static extern IntPtr MonitorFromPoint(POINT p, uint flags);
  [DllImport("shcore.dll")] public static extern int GetDpiForMonitor(IntPtr h, int type, out uint dx, out uint dy);
  [DllImport("dwmapi.dll")] public static extern int DwmGetWindowAttribute(IntPtr h, int attr, out RECT r, int cb);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int cx, int cy, uint flags);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
  [DllImport("user32.dll")] public static extern bool IsZoomed(IntPtr h);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint a, uint b, bool f);
  [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
  [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
  [DllImport("kernel32.dll")] public static extern uint GetLastError();

  public static int MonitorDpiX(IntPtr hMon) {
    uint dx = 0; uint dy = 0;
    try { GetDpiForMonitor(hMon, 0, out dx, out dy); } catch { return 0; }
    return (int)dx;
  }

  static string Fmt(IntPtr hMon) {
    MONITORINFOEXW mi = new MONITORINFOEXW();
    mi.cbSize = Marshal.SizeOf(typeof(MONITORINFOEXW));
    if (!GetMonitorInfoW(hMon, ref mi)) return "";
    bool primary = (mi.dwFlags & 1) == 1;
    int mw = mi.rcMonitor.R - mi.rcMonitor.L; int mh = mi.rcMonitor.B - mi.rcMonitor.T;
    int ww = mi.rcWork.R - mi.rcWork.L; int wh = mi.rcWork.B - mi.rcWork.T;
    return string.Format("{0}|{1}|{2}|{3}|{4}|{5}|{6}|{7}|{8}|{9}|{10}",
      mi.szDevice, primary ? "1" : "0",
      mi.rcMonitor.L, mi.rcMonitor.T, mw, mh,
      mi.rcWork.L, mi.rcWork.T, ww, wh, MonitorDpiX(hMon));
  }

  public static string[] Monitors() {
    System.Collections.Generic.List<string> list = new System.Collections.Generic.List<string>();
    MonitorEnumProc proc = delegate(IntPtr hMon, IntPtr hdc, IntPtr lprc, IntPtr data) {
      string s = Fmt(hMon);
      if (s.Length > 0) list.Add(s);
      return true;
    };
    EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero, proc, IntPtr.Zero);
    return list.ToArray();
  }

  public static string MonitorOfWindow(IntPtr hwnd) {
    IntPtr h = MonitorFromWindow(hwnd, 2);
    if (h == IntPtr.Zero) return "";
    return Fmt(h);
  }

  public static string MonitorOfPoint(int x, int y) {
    POINT p = new POINT(); p.X = x; p.Y = y;
    IntPtr h = MonitorFromPoint(p, 2);
    if (h == IntPtr.Zero) return "";
    return Fmt(h);
  }

  public static int[] WindowRectArr(IntPtr h) {
    RECT r; GetWindowRect(h, out r);
    return new int[] { r.L, r.T, r.R, r.B };
  }

  public static bool HasVisibleFrame(IntPtr h) {
    RECT r;
    return DwmGetWindowAttribute(h, 9, out r, Marshal.SizeOf(typeof(RECT))) == 0;
  }

  public static int[] VisibleFrameArr(IntPtr h) {
    RECT r;
    if (DwmGetWindowAttribute(h, 9, out r, Marshal.SizeOf(typeof(RECT))) == 0)
      return new int[] { r.L, r.T, r.R, r.B };
    return WindowRectArr(h);
  }

  public static string[] OwnedTopLevel(uint want, IntPtr exclude) {
    // Every visible top-level window of one process, minus the main window. A
    // Start-up dialog is such a window: it has no owner, is visible, and can sit
    // across the seam while the two main frames do not overlap at all. Checking
    // only the two frames therefore cannot see it.
    System.Collections.Generic.List<string> rows = new System.Collections.Generic.List<string>();
    EnumWindows(delegate(IntPtr h, IntPtr l) {
      uint pid = 0; GetWindowThreadProcessId(h, out pid);
      if (pid != want) return true;
      if (h == exclude) return true;
      if (!IsWindowVisible(h)) return true;
      RECT r; GetWindowRect(h, out r);
      int w = r.R - r.L; int ht = r.B - r.T;
      if (w <= 1 || ht <= 1) return true;
      rows.Add(string.Format("{0}|{1}|{2}|{3}|{4}", r.L, r.T, w, ht, IsIconic(h) ? "1" : "0"));
      return true;
    }, IntPtr.Zero);
    return rows.ToArray();
  }

  public static IntPtr FirstVisibleWindow(uint want) {
    IntPtr found = IntPtr.Zero;
    EnumWindows(delegate(IntPtr h, IntPtr l) {
      uint pid = 0; GetWindowThreadProcessId(h, out pid);
      if (pid != want) return true;
      if (!IsWindowVisible(h)) return true;
      RECT r; GetWindowRect(h, out r);
      if ((r.R - r.L) <= 1 || (r.B - r.T) <= 1) return true;
      found = h;
      return false;
    }, IntPtr.Zero);
    return found;
  }

  public static int[] VirtualScreen() {
    return new int[] {
      GetSystemMetrics(76), GetSystemMetrics(77), GetSystemMetrics(78), GetSystemMetrics(79) };
  }
}
"@

# --- DPI context: establish BEFORE any geometry is read -----------------------

function Get-AwarenessNow {
  $ctx = [Win32Layout]::GetThreadDpiAwarenessContext()
  $code = [Win32Layout]::GetAwarenessFromDpiAwarenessContext($ctx)
  $level = 'Code' + $code
  if ($code -eq 0) { $level = 'Unaware' }
  elseif ($code -eq 1) { $level = 'System' }
  elseif ($code -eq 2) {
    if ([Win32Layout]::AreDpiAwarenessContextsEqual($ctx, [IntPtr](-4))) { $level = 'PerMonitorV2' }
    elseif ([Win32Layout]::AreDpiAwarenessContextsEqual($ctx, [IntPtr](-3))) { $level = 'PerMonitorV1' }
    else { $level = 'PerMonitor' }
  }
  return @{ Level = $level; Code = $code }
}

function Initialize-Dpi {
  # Order matters. SetProcessDpiAwarenessContext only works before the process
  # context is fixed (often by the first UI call), so a failure here is normal
  # for a host process and the thread-scoped call is the documented escape hatch.
  # Every step is verified by READING the level back; a non-throwing call proves
  # nothing.
  $steps = New-Object System.Collections.ArrayList
  $now = Get-AwarenessNow
  [void]$steps.Add(@{ method = 'initial'; level = $now.Level; code = $now.Code; ok = $true })

  $result = @{ Level = $now.Level; Code = $now.Code; Method = 'pre-existing'; Steps = $steps }
  if ($now.Level -eq 'PerMonitorV2') { return $result }

  foreach ($attempt in @(
      @{ name = 'process-pmv2'; scope = 'process'; ctx = -4 },
      @{ name = 'thread-pmv2'; scope = 'thread'; ctx = -4 },
      @{ name = 'thread-permonitor-v1'; scope = 'thread'; ctx = -3 })) {
    $ok = $false; $err = 0
    try {
      if ($attempt.scope -eq 'process') {
        $ok = [Win32Layout]::SetProcessDpiAwarenessContext([IntPtr]$attempt.ctx)
        if (-not $ok) { $err = [int][Win32Layout]::GetLastError() }
      }
      else {
        [void][Win32Layout]::SetThreadDpiAwarenessContext([IntPtr]$attempt.ctx)
        $ok = $true
      }
    }
    catch { $ok = $false; $err = -1 }
    $after = Get-AwarenessNow
    [void]$steps.Add(@{ method = $attempt.name; level = $after.Level; code = $after.Code; ok = $ok; error = $err })
    if ($attempt.ctx -eq -4 -and $after.Level -eq 'PerMonitorV2') {
      $result.Level = 'PerMonitorV2'; $result.Code = 2; $result.Method = $attempt.name
      return $result
    }
    if ($attempt.ctx -eq -3 -and $after.Code -ge 2) {
      $result.Level = $after.Level; $result.Code = 2; $result.Method = 'thread-permonitor-v1'
      return $result
    }
  }

  $okSys = $false
  try { $okSys = [Win32Layout]::SetProcessDPIAware() } catch { $okSys = $false }
  $afterSys = Get-AwarenessNow
  [void]$steps.Add(@{ method = 'process-system'; level = $afterSys.Level; code = $afterSys.Code; ok = $okSys })
  $result.Level = $afterSys.Level; $result.Code = $afterSys.Code; $result.Method = 'process-system'
  return $result
}

$dpi = Initialize-Dpi
# Coordinate space every number below is measured in. Mixing the two is the bug
# this script exists to prevent, so it is stated once and carried everywhere.
$coordSpace = 'logical'
if ($dpi.Code -ge 2) { $coordSpace = 'physical' }

# --- products, windows --------------------------------------------------------

$PortOf  = @{ flac3d = 9011; pfc3d = 9012; '3dec' = 9013; pfc2d = 9014 }
$ExeOf   = @{ flac3d = 'flac3d900'; pfc3d = 'pfc3d900'; '3dec' = '3dec900'; pfc2d = 'pfc2d900' }
$TokenOf = @{ flac3d = 'FLAC3D'; pfc3d = 'PFC3D'; '3dec' = '3DEC'; pfc2d = 'PFC2D' }
$Order   = @('flac3d','pfc3d','3dec','pfc2d')

function Get-ProductPid([string]$name) {
  $port = $PortOf[$name]
  $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($conn) { return [int]$conn.OwningProcess }
  $netstat = "$env:SystemRoot\System32\netstat.exe"
  $line = (& $netstat -ano | Select-String 'LISTENING' | Select-String ":$port\s") | Select-Object -First 1
  if ($line -and $line.Line -match '\s(\d+)\s*$') { return [int]$Matches[1] }
  return 0
}

function Get-ProductWindow([string]$name) {
  # Prefer the bridge listener's pid (that is the process the MCP talks to), then
  # any live product executable that owns a real top-level window.
  $procId = Get-ProductPid $name
  if ($procId) {
    $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
    if ($proc -and $proc.MainWindowHandle -ne [IntPtr]::Zero) {
      return @{ Name = $name; Pid = $procId; Handle = $proc.MainWindowHandle;
                Title = [string]$proc.MainWindowTitle; Source = 'port' }
    }
    $fallbackHwnd = [Win32Layout]::FirstVisibleWindow([uint32]$procId)
    if ($fallbackHwnd -ne [IntPtr]::Zero) {
      return @{ Name = $name; Pid = $procId; Handle = $fallbackHwnd;
                Title = $(if ($proc) { [string]$proc.MainWindowTitle } else { '' }); Source = 'port_enum' }
    }
  }
  $exe = $ExeOf[$name]
  $token = $TokenOf[$name]
  $best = $null
  foreach ($proc in (Get-Process -ErrorAction SilentlyContinue)) {
    if ($proc.MainWindowHandle -eq [IntPtr]::Zero) { continue }
    if ($proc.ProcessName -notlike ($exe + '*')) { continue }
    $title = ''
    try { $title = [string]$proc.MainWindowTitle } catch { $title = '' }
    $rank = 0
    if ($title -match $token) { $rank = 2 } elseif ($title) { $rank = 1 }
    if ($rank -eq 0) { continue }
    $r = [Win32Layout]::VisibleFrameArr($proc.MainWindowHandle)
    $area = ($r[2] - $r[0]) * ($r[3] - $r[1])
    if ($area -le 0) { continue }
    if (-not $best -or $rank -gt $best.Rank -or ($rank -eq $best.Rank -and $area -gt $best.Area)) {
      $best = @{ Name = $name; Pid = $proc.Id; Handle = $proc.MainWindowHandle;
                 Title = $title; Rank = $rank; Area = $area; Source = 'process' }
    }
  }
  if ($best) { return $best }
  return @{ Name = $name; Pid = 0; Handle = [IntPtr]::Zero; Title = ''; Source = 'none' }
}

function Find-AlmaWindow {
  # Alma ranks first by process name. The same function used to look for
  # 'ChatGPT' / 'codex'; those entries stay so an older host still tiles.
  $candidates = @()
  foreach ($proc in (Get-Process -ErrorAction SilentlyContinue)) {
    if ($proc.MainWindowHandle -eq [IntPtr]::Zero) { continue }
    if ($proc.Id -eq $PID) { continue }
    $name = $proc.ProcessName
    $title = ''
    try { $title = [string]$proc.MainWindowTitle } catch { $title = '' }
    $rank = 0
    if ($name -eq 'Alma' -or $title -match '^Alma') { $rank = 5 }
    elseif ($name -eq 'ChatGPT') { $rank = 4 }
    elseif ($name -eq 'Antigravity' -or $title -match 'Antigravity') { $rank = 3 }
    elseif ($name -in @('Cursor', 'Code', 'Claude', 'OpenCode', 'opencode', 'WindowsTerminal') -or $title -match 'Claude|OpenCode|Cursor') { $rank = 2 }
    elseif ($name -eq 'codex' -and $title) { $rank = 2 }
    elseif ($title -match 'Codex') { $rank = 1 }
    if ($rank -eq 0) { continue }
    $r = [Win32Layout]::VisibleFrameArr($proc.MainWindowHandle)
    $area = ($r[2] - $r[0]) * ($r[3] - $r[1])
    if ($area -le 0) { continue }
    $candidates += @{ Rank = $rank; Area = $area; Pid = $proc.Id;
                      Handle = $proc.MainWindowHandle; Title = $title }
  }
  if ($candidates.Count -eq 0) { return $null }
  return ($candidates |
    Sort-Object -Property @{Expression = 'Rank'; Descending = $true}, @{Expression = 'Area'; Descending = $true} |
    Select-Object -First 1)
}

# --- geometry helpers ---------------------------------------------------------

function Parse-Monitor([string]$line) {
  if (-not $line) { return $null }
  $f = $line.Split('|')
  if ($f.Length -lt 11) { return $null }
  return @{
    Device = $f[0]; Primary = ($f[1] -eq '1')
    X = [int]$f[2]; Y = [int]$f[3]; Width = [int]$f[4]; Height = [int]$f[5]
    WorkX = [int]$f[6]; WorkY = [int]$f[7]; WorkWidth = [int]$f[8]; WorkHeight = [int]$f[9]
    Dpi = [int]$f[10]
  }
}

function RectOf([int[]]$arr) {
  return @{ L = $arr[0]; T = $arr[1]; R = $arr[2]; B = $arr[3];
            W = ($arr[2] - $arr[0]); H = ($arr[3] - $arr[1]) }
}

function Get-WindowState($win) {
  $h = $win.Handle
  $exists = ($h -ne [IntPtr]::Zero)
  $state = @{
    Name = $win.Name; Pid = $win.Pid; Handle = $h; Title = $win.Title; Source = $win.Source
    Exists = $exists; Visible = $false; Minimized = $false
    Window = $null; Frame = $null; FrameExact = $false; Dpi = 0
  }
  if (-not $exists) { return $state }
  $state.Visible = [bool]([Win32Layout]::IsWindowVisible($h))
  $state.Minimized = [bool]([Win32Layout]::IsIconic($h))
  $state.Window = RectOf([Win32Layout]::WindowRectArr($h))
  $state.FrameExact = [bool]([Win32Layout]::HasVisibleFrame($h))
  $state.Frame = RectOf([Win32Layout]::VisibleFrameArr($h))
  $state.Dpi = [int][Win32Layout]::GetDpiForWindow($h)
  return $state
}

function RectStr($r) {
  if (-not $r) { return 'none' }
  return ("{0},{1} {2}x{3}" -f $r.L, $r.T, $r.W, $r.H)
}

function Get-Insets($state) {
  # Window rect -> visible frame delta (drop shadow + resize border). Placing by
  # the visible frame is what makes "no overlap" mean what a person sees.
  if (-not $state.Window -or -not $state.Frame) {
    return @{ L = 0; T = 0; R = 0; B = 0 }
  }
  return @{ L = ($state.Frame.L - $state.Window.L); T = ($state.Frame.T - $state.Window.T);
            R = ($state.Window.R - $state.Frame.R); B = ($state.Window.B - $state.Frame.B) }
}

function Set-VisibleRect($handle, $target, $insets) {
  if ([Win32Layout]::IsIconic($handle) -or [Win32Layout]::IsZoomed($handle)) { [void][Win32Layout]::ShowWindow($handle, 9) }
  # NOZORDER | NOACTIVATE | SHOWWINDOW: move and show, never steal focus.
  $x = $target.L - $insets.L
  $y = $target.T - $insets.T
  $cx = $target.W + $insets.L + $insets.R
  $cy = $target.H + $insets.T + $insets.B
  $ok = [Win32Layout]::SetWindowPos($handle, [IntPtr]::Zero, $x, $y, $cx, $cy, 0x0014 -bor 0x0040)
  return @{ Ok = [bool]$ok; Requested = @{ X = $x; Y = $y; CX = $cx; CY = $cy } }
}

function Test-Placement($alma, $prod, [string]$mode, $monitor, [int]$gap, [int]$tol, [int]$minw, [int]$minh) {
  # Every check below is recomputed from the rects that were read back, in the
  # same coordinate space they were written in. Tolerance is the number of pixels
  # a window manager may legitimately disagree by (border rounding); it is never
  # widened to make a particular run pass.
  $checks = [ordered]@{
    alma_exists = [bool]$alma.Exists
    alma_visible = [bool]$alma.Visible
    alma_not_minimized = (-not [bool]$alma.Minimized)
    product_exists = [bool]$prod.Exists
    product_visible = [bool]$prod.Visible
    product_not_minimized = (-not [bool]$prod.Minimized)
    frame_exact = ([bool]$alma.FrameExact -and [bool]$prod.FrameExact)
    size_ok = $true
    inside_work = $true
    no_overlap = $true
    gap_ok = $true
    aligned = $true
    no_offscreen = $true
  }
  $reasons = New-Object System.Collections.ArrayList

  if (-not $checks.alma_exists) { [void]$reasons.Add('alma window not found') }
  if (-not $checks.product_exists) { [void]$reasons.Add('product window not found') }
  if (-not $alma.Exists -or -not $prod.Exists) { return @{ Checks = $checks; Reasons = $reasons } }

  if (-not $checks.alma_visible) { [void]$reasons.Add('alma window is not visible') }
  if (-not $checks.alma_not_minimized) { [void]$reasons.Add('alma window is minimized') }
  if (-not $checks.product_visible) { [void]$reasons.Add('product window is not visible') }
  if (-not $checks.product_not_minimized) { [void]$reasons.Add('product window is minimized') }
  if (-not $checks.frame_exact) { [void]$reasons.Add('a window has no DWM visible frame; rect is the outer window') }

  $a = $alma.Frame; $b = $prod.Frame
  if ($a.W -lt $minw -or $a.H -lt $minh) {
    $checks.size_ok = $false
    [void]$reasons.Add("alma frame $($a.W)x$($a.H) below minimum $minw`x$minh")
  }
  if ($b.W -lt $minw -or $b.H -lt $minh) {
    $checks.size_ok = $false
    [void]$reasons.Add("product frame $($b.W)x$($b.H) below minimum $minw`x$minh")
  }

  $wx = $monitor.WorkX; $wy = $monitor.WorkY; $ww = $monitor.WorkWidth; $wh = $monitor.WorkHeight
  foreach ($pair in @(@{ n = 'alma'; r = $a }, @{ n = 'product'; r = $b })) {
    $r = $pair.r
    if ($r.L -lt ($wx - $tol) -or $r.T -lt ($wy - $tol) -or
        $r.R -gt ($wx + $ww + $tol) -or $r.B -gt ($wy + $wh + $tol)) {
      $checks.inside_work = $false
      [void]$reasons.Add("$($pair.n) frame $(RectStr $r) outside work area $wx,$wy ${ww}x${wh}")
    }
  }

  # Overlap as intersection area, not as "one origin is left of the other".
  $ix = [Math]::Min($a.R, $b.R) - [Math]::Max($a.L, $b.L)
  $iy = [Math]::Min($a.B, $b.B) - [Math]::Max($a.T, $b.T)
  if ($ix -gt $tol -and $iy -gt $tol) {
    $checks.no_overlap = $false
    [void]$reasons.Add("windows overlap ${ix}x${iy} px")
  }

  if ($mode -eq 'side') {
    $actualGap = $b.L - $a.R
    if ([Math]::Abs($actualGap - $gap) -gt $tol) {
      $checks.gap_ok = $false
      [void]$reasons.Add("horizontal gap $actualGap px, requested $gap")
    }
    if ([Math]::Abs($a.T - $b.T) -gt $tol) {
      $checks.aligned = $false
      [void]$reasons.Add("top edges differ: $($a.T) vs $($b.T)")
    }
  }
  elseif ($mode -eq 'stack') {
    $actualGap = $b.T - $a.B
    if ([Math]::Abs($actualGap - $gap) -gt $tol) {
      $checks.gap_ok = $false
      [void]$reasons.Add("vertical gap $actualGap px, requested $gap")
    }
    if ([Math]::Abs($a.L - $b.L) -gt $tol) {
      $checks.aligned = $false
      [void]$reasons.Add("left edges differ: $($a.L) vs $($b.L)")
    }
  }

  # A rect may be inside the work area and still be the size of the screen minus
  # the taskbar: check the frame really is on the monitor that owns it.
  $almaMon = Parse-Monitor ([Win32Layout]::MonitorOfWindow($alma.Handle))
  $prodMon = Parse-Monitor ([Win32Layout]::MonitorOfWindow($prod.Handle))
  if (-not $almaMon -or -not $prodMon) {
    $checks.no_offscreen = $false
    [void]$reasons.Add('could not resolve the monitor of a window')
  }
  elseif ($almaMon.Device -ne $monitor.Device -or $prodMon.Device -ne $monitor.Device) {
    $checks.no_offscreen = $false
    [void]$reasons.Add("windows are not on the target monitor $($monitor.Device)")
  }
  return @{ Checks = $checks; Reasons = $reasons }
}

function New-LayoutJson {
  param($Extra = @{})
  $obj = [ordered]@{
    script = 'itasca_gui_layout'
    action = $Action
    coord_space = $coordSpace
    dpi = [ordered]@{ level = $dpi.Level; awareness_code = $dpi.Code; method = $dpi.Method; steps = @($dpi.Steps) }
    tolerance_px = $TolerancePx
    gap_px = $GapPx
  }
  foreach ($k in $Extra.Keys) { $obj[$k] = $Extra[$k] }
  return ('LAYOUT_JSON ' + ($obj | ConvertTo-Json -Depth 8 -Compress))
}

function Format-MonitorLine($m) {
  if (-not $m) { return 'MONITOR none' }
  return ("MONITOR {0} primary={1} bounds={2},{3} {4}x{5} work={6},{7} {8}x{9} dpi={10}" -f `
    $m.Device, $m.Primary, $m.X, $m.Y, $m.Width, $m.Height, `
    $m.WorkX, $m.WorkY, $m.WorkWidth, $m.WorkHeight, $m.Dpi)
}

function Split-RectToken {
  # "x,y wxh" -> the n-th token (0=x, 1=y, 2=w, 3=h). The human lines the launchers
  # have always parsed keep their shape; the numbers come from the verified frame.
  param([string]$Text, [int]$Index)
  $m = [regex]::Match($Text, '(-?\d+),(-?\d+) (\d+)x(\d+)')
  if (-not $m.Success) { return 0 }
  return [int]$m.Groups[$Index + 1].Value
}

function TilePlacement {
  <#
    Place one role pair in `mode`, read the frames back, and verify from the rects.

    Returns the verdict plus every number it used. The caller decides what to do
    with a failure; this function never converts a failed check into success and
    never repacks reasons as a reason string for a success path.
  #>
  param(
    [string]$Mode,
    [hashtable]$AlmaTarget,
    [hashtable]$ProductTarget,
    $AlmaWin,
    $ProductWin,
    $Monitor,
    [int]$Attempt
  )
  $almaBefore = if ($AlmaWin) { (Get-WindowState $AlmaWin).Frame } else { $null }
  $prodState = Get-WindowState $ProductWin
  $prodBefore = $prodState.Frame

  # One write per window per attempt, then a bounded settle. No focus change:
  # NOACTIVATE means a retry cannot steal the user's typing.
  $prodApplied = Set-VisibleRect $ProductWin.Handle $ProductTarget (Get-Insets $prodState)
  $almaApplied = $null
  if ($AlmaWin) {
    $almaApplied = Set-VisibleRect $AlmaWin.Handle $AlmaTarget (Get-Insets (Get-WindowState $AlmaWin))
  }
  Start-Sleep -Milliseconds 250

  $afterProd = Get-WindowState (Get-ProductWindow $ProductWin.Name)
  $afterAlma = $null
  if ($AlmaWin) {
    $p = Get-Process -Id $AlmaWin.Pid -ErrorAction SilentlyContinue
    if ($p -and $p.MainWindowHandle -ne [IntPtr]::Zero) {
      $afterAlma = Get-WindowState @{ Name = 'alma'; Pid = $AlmaWin.Pid; Handle = $p.MainWindowHandle;
                                     Title = [string]$p.MainWindowTitle; Source = $AlmaWin.Source }
    }
  }

  $verdict = $null
  if ($afterAlma) {
    $verdict = Test-Placement $afterAlma $afterProd $Mode $Monitor $GapPx $TolerancePx $MinWidth $MinHeight
    # The requested rect is part of the contract: an application minimum size can
    # accept a SetWindowPos and still refuse the size, which the placement above
    # would report as "placed". Compare, and treat a miss as a failed check.
    foreach ($pair in @(@{ n = 'alma'; want = $AlmaTarget; got = $afterAlma.Frame },
                        @{ n = 'product'; want = $ProductTarget; got = $afterProd.Frame })) {
      $dw = [Math]::Abs($pair.got.W - $pair.want.W)
      $dh = [Math]::Abs($pair.got.H - $pair.want.H)
      if ($dw -gt $TolerancePx -or $dh -gt $TolerancePx) {
        $verdict.Checks.requested_size_met = $false
        [void]$verdict.Reasons.Add("$($pair.n) frame $($pair.got.W)x$($pair.got.H) does not match the requested $($pair.want.W)x$($pair.want.H)")
      }
    }
  }

  return @{
    Mode = $Mode; Attempt = $Attempt
    alma_before = $(if ($almaBefore) { RectStr $almaBefore } else { $null })
    product_before = $(if ($prodBefore) { RectStr $prodBefore } else { $null })
    alma_after = $(if ($afterAlma) { RectStr $afterAlma.Frame } else { $null })
    product_after = RectStr $afterProd.Frame
    alma_window = $(if ($afterAlma) { RectStr $afterAlma.Window } else { $null })
    product_window = RectStr $afterProd.Window
    requested = @{ alma = $AlmaTarget; product = $ProductTarget }
    applied = @{ alma = $(if ($almaApplied) { $almaApplied.Requested } else { $null }); product = $prodApplied.Requested }
    insets = @{ alma = $(if ($afterAlma) { Get-Insets $afterAlma } else { $null }); product = (Get-Insets $afterProd) }
    checks = $(if ($verdict) { $verdict.Checks } else { [ordered]@{} })
    reasons = @($(if ($verdict) { $verdict.Reasons } else { @() }))
    states = @{
      alma = @{ exists = [bool]$afterAlma; visible = $(if ($afterAlma) { [bool]$afterAlma.Visible } else { $false });
                minimized = $(if ($afterAlma) { [bool]$afterAlma.Minimized } else { $false });
                frame_exact = $(if ($afterAlma) { [bool]$afterAlma.FrameExact } else { $false }) }
      product = @{ exists = [bool]$afterProd.Exists; visible = [bool]$afterProd.Visible;
                   minimized = [bool]$afterProd.Minimized; frame_exact = [bool]$afterProd.FrameExact }
    }
  }
}

function Test-VerdictOk($verdict) {
  if (-not $verdict) { return $false }
  foreach ($v in $verdict.checks.Values) { if (-not $v) { return $false } }
  foreach ($s in $verdict.states.Values) { if (-not ($s.exists -and $s.visible -and (-not $s.minimized))) { return $false } }
  return $true
}

# --- report what we have -----------------------------------------------------

$monitors = @([Win32Layout]::Monitors() | ForEach-Object { Parse-Monitor $_ } | Where-Object { $_ })
$virtual = [Win32Layout]::VirtualScreen()

function Show-CurrentState {
  Write-Output ("DPI level={0} code={1} method={2} space={3}" -f $dpi.Level, $dpi.Code, $dpi.Method, $coordSpace)
  Write-Output ("VIRTUAL {0},{1} {2}x{3}" -f $virtual[0], $virtual[1], $virtual[2], $virtual[3])
  foreach ($m in $monitors) { Write-Output (Format-MonitorLine $m) }
  $fg = [Win32Layout]::GetForegroundWindow()
  $fgPid = 0
  [void][Win32Layout]::GetWindowThreadProcessId($fg, [ref]$fgPid)
  $fgName = ''
  if ($CodexPid -and $fgPid -eq $CodexPid) { $fgName = 'codex' }
  if (-not $fgName) { foreach ($n in $Order) { if ((Get-ProductPid $n) -eq $fgPid) { $fgName = $n } } }
  Write-Output ("FOREGROUND pid={0} name={1}" -f $fgPid, $fgName)
  foreach ($name in $Order) {
    $win = Get-ProductWindow $name
    if (-not $win.Pid) { Write-Output ("{0,-7} DOWN" -f $name); continue }
    $s = Get-WindowState $win
    $mon = Parse-Monitor ([Win32Layout]::MonitorOfWindow($win.Handle))
    Write-Output ("{0,-7} pid={1} hwnd={2} rect={3},{4} {5}x{6} visible={7} min={8} dpi={9} mon={10} title={11}" -f `
      $name, $s.Pid, $s.Handle, $s.Frame.L, $s.Frame.T, $s.Frame.W, $s.Frame.H, `
      $s.Visible, $s.Minimized, $s.Dpi, $(if ($mon) { $mon.Device } else { '?' }), $s.Title)
  }
}

# --- actions -----------------------------------------------------------------

switch ($Action) {

  'list' {
    Show-CurrentState
    $windows = [ordered]@{}
    foreach ($name in $Order) {
      $win = Get-ProductWindow $name
      $s = Get-WindowState $win
      $windows[$name] = [ordered]@{
        exists = $s.Exists; pid = $s.Pid; visible = $s.Visible; minimized = $s.Minimized
        dpi = $s.Dpi; frame = $(if ($s.Frame) { RectStr $s.Frame } else { $null })
      }
    }
    Write-Output (New-LayoutJson @{ monitors = $monitors; virtual_screen = [ordered]@{
        x = $virtual[0]; y = $virtual[1]; width = $virtual[2]; height = $virtual[3] }; windows = $windows })
  }

  'tile' {
    $almaPid = 0
    if ($CodexPid) { $almaPid = $CodexPid }
    elseif ($AutoCodex) {
      $found = Find-AlmaWindow
      if ($found) { $almaPid = $found.Pid }
    }
    $targets = if ($Product) { @($Product) } else { $Order }

    $placed = New-Object System.Collections.ArrayList
    $failed = New-Object System.Collections.ArrayList
    $exitCode = 0

    foreach ($name in $targets) {
      $win = Get-ProductWindow $name
      if (-not $win.Pid -or $win.Handle -eq [IntPtr]::Zero) {
        Write-Output ("{0,-7} DOWN" -f $name)
        [void]$failed.Add(@{ name = $name; mode = 'none'; reason = 'product window not found' })
        continue
      }

      $state = Get-WindowState $win
      # Target monitor = the monitor the product window ALREADY occupies. Using
      # the primary screen would move a window off the display the user put it on,
      # and on a multi-monitor setup with negative coordinates that is a real jump.
      $mon = Parse-Monitor ([Win32Layout]::MonitorOfWindow($win.Handle))
      if (-not $mon) { $mon = $monitors | Where-Object { $_.Primary } | Select-Object -First 1 }
      if (-not $mon) {
        Write-Output ("{0,-7} MONITOR_UNRESOLVED" -f $name)
        [void]$failed.Add(@{ name = $name; mode = 'none'; reason = 'monitor unresolved' })
        continue
      }

      $workW = $mon.WorkWidth; $workH = $mon.WorkHeight
      $wx = $mon.WorkX; $wy = $mon.WorkY

      # Candidate geometry, always derived from the work area - never from a
      # hard-coded 1024/2560 or a fixed window width.
      $sideA = $null; $sideB = $null; $stackA = $null; $stackB = $null
      $halfW = [int][Math]::Floor(($workW - $GapPx) / 2)
      if ($halfW -ge $MinWidth) {
        $sideA = @{ L = $wx; T = $wy; W = $halfW; H = $workH }
        $sideB = @{ L = ($wx + $halfW + $GapPx); T = $wy; W = $halfW; H = $workH }
      }
      $halfH = [int][Math]::Floor(($workH - $GapPx) / 2)
      if ($halfH -ge $MinHeight) {
        $stackA = @{ L = $wx; T = $wy; W = $workW; H = $halfH }
        $stackB = @{ L = $wx; T = ($wy + $halfH + $GapPx); W = $workW; H = $halfH }
      }

      $almaWin = $null
      if ($almaPid) {
        $proc = Get-Process -Id $almaPid -ErrorAction SilentlyContinue
        if ($proc -and $proc.MainWindowHandle -ne [IntPtr]::Zero) {
          $almaWin = @{ Name = 'alma'; Pid = $almaPid; Handle = $proc.MainWindowHandle;
                       Title = [string]$proc.MainWindowTitle; Source = 'auto' }
        }
      }

      # Other visible top-level windows owned by the SAME process. A Start-up /
      # welcome dialog is exactly this: no owner, visible, and it can straddle the
      # seam while both main frames are clean. Placement alone cannot make the desktop
      # usable, so this is measured and reported - not silently ignored.
      $overlays = @()
      foreach ($row in [Win32Layout]::OwnedTopLevel([uint32]$win.Pid, $win.Handle)) {
        $f = $row.Split('|')
        $overlays += @{ rect = @{ L = [int]$f[0]; T = [int]$f[1]; W = [int]$f[2]; H = [int]$f[3] };
                        minimized = ($f[4] -eq '1') }
      }

      if (-not $almaWin) {
        $prodTarget = if ($sideB) { $sideB } elseif ($stackB) { $stackB } else { @{ L = $wx; T = $wy; W = $workW; H = $workH } }
        $prodApplied = Set-VisibleRect $win.Handle $prodTarget (Get-Insets $state)
        Start-Sleep -Milliseconds 250
        $afterProd = Get-WindowState (Get-ProductWindow $win.Name)
        $pf = $afterProd.Frame
        $prodVisibleOk = [bool]($afterProd.Exists -and $afterProd.Visible -and (-not $afterProd.Minimized))
        $prodInWork = [bool]($pf -and $pf.W -ge $MinWidth -and $pf.H -ge $MinHeight -and
          $pf.L -ge ($wx - $TolerancePx) -and $pf.T -ge ($wy - $TolerancePx) -and
          ($pf.L + $pf.W) -le ($wx + $workW + $TolerancePx) -and
          ($pf.T + $pf.H) -le ($wy + $workH + $TolerancePx))
        $prodMon = if ($afterProd.Handle -ne [IntPtr]::Zero) { Parse-Monitor ([Win32Layout]::MonitorOfWindow($afterProd.Handle)) } else { $null }
        $prodOnMon = [bool]($prodMon -and $prodMon.Device -eq $mon.Device)
        if ($prodVisibleOk -and $prodInWork -and $prodOnMon) {
          Write-Output ("{0,-7} pid={1} -> {2},{3} {4}x{5}" -f $name, $win.Pid, $pf.L, $pf.T, $pf.W, $pf.H)
          Write-Output (New-LayoutJson @{
            layout = 'product-only'
            mode = 'none'
            split_ok = $false
            monitor = $mon
            work = @{ x = $wx; y = $wy; width = $workW; height = $workH }
            product_rect = (RectStr $pf)
            after = @{ product = (RectStr $pf); product_window = (RectStr $afterProd.Window) }
            states = @{
              product = @{ exists = [bool]$afterProd.Exists; visible = [bool]$afterProd.Visible;
                           minimized = [bool]$afterProd.Minimized; frame_exact = [bool]$afterProd.FrameExact }
            }
            reason = 'no Alma window found'
            overlays = $overlays
            overlays_note = $(if ($overlays.Count) {
                'visible top-level window(s) of the same process beyond the main window'
              } else { 'none' })
          })
          [void]$placed.Add($name)
          continue
        }
        $poReasons = New-Object System.Collections.ArrayList
        if (-not $prodVisibleOk) { [void]$poReasons.Add('product window is not visible or is minimized') }
        if (-not $prodInWork) { [void]$poReasons.Add('product frame is outside the work area or below minimum size') }
        if (-not $prodOnMon) { [void]$poReasons.Add("product window is not on target monitor $($mon.Device)") }
        Write-Output (New-LayoutJson @{
          layout = 'failed'
          mode = 'none'
          split_ok = $false
          monitor = $mon
          work = @{ x = $wx; y = $wy; width = $workW; height = $workH }
          product_rect = $(if ($pf) { RectStr $pf } else { $null })
          states = @{
            product = @{ exists = [bool]$afterProd.Exists; visible = [bool]$afterProd.Visible;
                         minimized = [bool]$afterProd.Minimized; frame_exact = [bool]$afterProd.FrameExact }
          }
          reasons = @($poReasons)
          reason = ($poReasons -join '; ')
        })
        [void]$failed.Add(@{ name = $name; mode = 'none'; reason = ($poReasons -join '; ') })
        $exitCode = 3
        if ($Product) { exit 3 }
        continue
      }

      # Explicit side / stack keep their meaning: one mode, one attempt, and a
      # failure is a failure. `auto` is the mode that retries - a product window
      # can accept SetWindowPos and still refuse the width the app enforces, which
      # is exactly the case where side-by-side fails after a successful move.
      if ($LayoutMode -eq 'side') { $order = @('side') }
      elseif ($LayoutMode -eq 'stack') { $order = @('stack') }
      else { $order = @('side','side','stack') }

      $attempts = New-Object System.Collections.ArrayList
      $accepted = $null
      foreach ($mode in $order) {
        if ($mode -eq 'side' -and -not $sideA) {
          [void]$attempts.Add(@{ mode = 'side'; attempt = 0; skipped = 'side geometry not viable (half width below MinWidth)' })
          continue
        }
        if ($mode -eq 'stack' -and -not $stackA) {
          [void]$attempts.Add(@{ mode = 'stack'; attempt = 0; skipped = 'stack geometry not viable (half height below MinHeight)' })
          continue
        }
        if ($mode -eq 'side' -and $attempts.Count -gt 0) {
          Start-Sleep -Milliseconds 250
          $win = Get-ProductWindow $win.Name
        }
        $almaTarget = if ($mode -eq 'side') { $sideA } else { $stackA }
        $prodTarget = if ($mode -eq 'side') { $sideB } else { $stackB }
        $verdict = TilePlacement -Mode $mode -AlmaTarget $almaTarget -ProductTarget $prodTarget `
                    -AlmaWin $almaWin -ProductWin $win -Monitor $mon -Attempt ($attempts.Count + 1)
        [void]$attempts.Add($verdict)
        if (Test-VerdictOk $verdict) { $accepted = $verdict; break }
        # A retry always re-reads state first; the loop above did that by starting
        # from Get-ProductWindow, and each attempt re-measures insets and frames.
      }

      if (-not $accepted) {
        $last = if ($attempts.Count) { $attempts[$attempts.Count - 1] } else { $null }
        Write-Output ("{0,-7} LAYOUT_FAILED work={1}x{2} min={3}x{4} gap={5}" -f $name, $workW, $workH, $MinWidth, $MinHeight, $GapPx)
        foreach ($a in $attempts) {
          if ($a.skipped) { Write-Output ("  {0,-5} skipped: {1}" -f $a.mode, $a.skipped) }
          else {
            Write-Output ("  {0,-5} attempt {1}: product={2} alma={3} reasons={4}" -f `
              $a.mode, $a.attempt, $a.product_after, $a.alma_after, ($(if ($a.reasons.Count) { $a.reasons -join '; ' } else { 'checks failed' })))
          }
        }
        $checksOut = if ($last) { $last.checks } else { [ordered]@{} }
        # Reasons must name why each mode was not accepted. When every mode was
        # skipped for geometry there is no verdict to quote, so the skip texts
        # become the reasons - a null entry is not an explanation.
        $reasonOut = New-Object System.Collections.ArrayList
        foreach ($a in $attempts) {
          if ($a.skipped) { [void]$reasonOut.Add(("{0}: {1}" -f $a.mode, $a.skipped)); continue }
          foreach ($r in @($a.reasons)) { if ($r) { [void]$reasonOut.Add(("{0}: {1}" -f $a.mode, $r)) } }
          if (-not $a.reasons -or @($a.reasons).Count -eq 0) {
            [void]$reasonOut.Add(("{0}: placement checks did not all pass" -f $a.mode))
          }
        }
        if ($reasonOut.Count -eq 0) { [void]$reasonOut.Add('no viable layout for this work area') }
        Write-Output (New-LayoutJson @{
          layout = 'failed'; mode = 'none'; split_ok = $false
          monitor = $mon; work = @{ x = $wx; y = $wy; width = $workW; height = $workH }
          attempts = @($attempts)
          requested_modes = @($order)
          checks = $checksOut
          reasons = @($reasonOut)
          states = @{ product = @{ exists = [bool]$state.Exists; visible = [bool]$state.Visible;
                                   minimized = [bool]$state.Minimized } }
          reason = 'no mode satisfied placement verification'
        })
        [void]$failed.Add(@{ name = $name; mode = 'none'; reason = 'no mode satisfied placement verification' })
        $exitCode = 3
        if ($Product) { exit 3 }
        continue
      }

      # Accepted. Report the frames that were actually read back, and the evidence
      # for existence / visibility / not-minimized separately - a rect alone does
      # not prove a window is showing.
      Write-Output ("codex   pid={0} -> {1},{2} {3}x{4}" -f $almaWin.Pid,
        (Split-RectToken $accepted.alma_after 0), (Split-RectToken $accepted.alma_after 1),
        (Split-RectToken $accepted.alma_after 2), (Split-RectToken $accepted.alma_after 3))
      Write-Output ("{0,-7} pid={1} -> {2},{3} {4}x{5}" -f $name, $win.Pid,
        (Split-RectToken $accepted.product_after 0), (Split-RectToken $accepted.product_after 1),
        (Split-RectToken $accepted.product_after 2), (Split-RectToken $accepted.product_after 3))

      Write-Output (New-LayoutJson @{
        layout = $accepted.mode; mode = $accepted.mode; split_ok = $true
        monitor = $mon; work = @{ x = $wx; y = $wy; width = $workW; height = $workH }
        requested_modes = @($order)
        attempts = @($attempts)
        requested = $accepted.requested
        applied = $accepted.applied
        before = @{ alma = $accepted.alma_before; product = $accepted.product_before }
        after = @{ alma = $accepted.alma_after; product = $accepted.product_after;
                   alma_window = $accepted.alma_window; product_window = $accepted.product_window }
        insets = $accepted.insets
        states = $accepted.states
        checks = $accepted.checks
        reasons = @($accepted.reasons)
        overlays = $overlays
        overlays_note = $(if ($overlays.Count) {
            'visible top-level window(s) of the same process beyond the main window; the frames do not overlap but these may cover either of them'
          } else { 'none' })
      })
      [void]$placed.Add($name)
    }

    if ($placed.Count -eq 0) {
      if ($failed.Count -eq 0) {
        Write-Output 'no product window to place'
        Write-Output (New-LayoutJson @{ split_ok = $false; reason = 'no product window' })
      }
      exit $(if ($exitCode) { $exitCode } else { 4 })
    }
    if ($exitCode) { exit $exitCode }
  }

  'focus' {
    if (-not $Product) { throw 'focus needs -Product' }
    $win = Get-ProductWindow $Product
    if (-not $win.Pid) { throw "$Product is not running" }
    $fg = [Win32Layout]::GetForegroundWindow()
    $fgPid = 0
    [void][Win32Layout]::GetWindowThreadProcessId($fg, [ref]$fgPid)
    if ([Win32Layout]::IsIconic($win.Handle)) { [void][Win32Layout]::ShowWindow($win.Handle, 9) }
    [Win32Layout]::keybd_event(0x12, 0, 0, [UIntPtr]::Zero)
    Start-Sleep -Milliseconds 60
    [Win32Layout]::keybd_event(0x12, 0, 2, [UIntPtr]::Zero)
    $fgThread = [Win32Layout]::GetWindowThreadProcessId($fg, [ref]$fgPid)
    $curThread = [Win32Layout]::GetCurrentThreadId()
    [void][Win32Layout]::AttachThreadInput($curThread, $fgThread, $true)
    [void][Win32Layout]::BringWindowToTop($win.Handle)
    [void][Win32Layout]::SetForegroundWindow($win.Handle)
    [void][Win32Layout]::AttachThreadInput($curThread, $fgThread, $false)
    Start-Sleep -Milliseconds 400
    $now = 0
    [void][Win32Layout]::GetWindowThreadProcessId([Win32Layout]::GetForegroundWindow(), [ref]$now)
    Write-Output ("focus {0}: before={1} after={2} want={3} ok={4}" -f $Product, $fgPid, $now, $win.Pid, ($now -eq $win.Pid))
    Write-Output (New-LayoutJson @{ focused = ($now -eq $win.Pid); product = $Product; before = $fgPid; after = $now })
    if ($now -ne $win.Pid) { exit 1 }
  }

  'capture' {
    if (-not $Product -or -not $Out) { throw 'capture needs -Product and -Out' }
    $win = Get-ProductWindow $Product
    if (-not $win.Pid) { throw "$Product is not running" }
    if (-not $NoFocus) {
      $fg = [Win32Layout]::GetForegroundWindow()
      [void][Win32Layout]::SetForegroundWindow($win.Handle)
      Start-Sleep -Milliseconds 400
    }
    $s = Get-WindowState $win
    $r = $s.Frame
    $w = $r.W; $h = $r.H
    $bmp = New-Object System.Drawing.Bitmap $w, $h
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    # Same coordinate space the rect was read in: physical under PMv2, logical
    # otherwise, which is exactly what CopyFromScreen expects for this process.
    $g.CopyFromScreen($r.L, $r.T, 0, 0, (New-Object System.Drawing.Size $w, $h))
    $dir = Split-Path -Parent $Out
    if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    $bmp.Save($Out, [System.Drawing.Imaging.ImageFormat]::Png)
    $g.Dispose(); $bmp.Dispose()
    Write-Output ("capture {0}: pid={1} -> {2} {3}x{4}" -f $Product, $s.Pid, $Out, $w, $h)
    Write-Output (New-LayoutJson @{ product = $Product; pid = $s.Pid; out = $Out; rect = RectStr $r;
      dpi_window = $s.Dpi; frame_exact = $s.FrameExact })
  }

  'desktop' {
    if (-not $Out) { throw 'desktop needs -Out' }
    $w = $virtual[2]; $h = $virtual[3]
    if ($w -le 0 -or $h -le 0) { throw "virtual screen has no extent: $w x $h" }
    $bmp = New-Object System.Drawing.Bitmap $w, $h
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    # Whole virtual desktop, from its own origin: a window that hangs off a
    # monitor edge is still in the picture. Cropping it would hide the very
    # thing this evidence exists to show.
    $g.CopyFromScreen($virtual[0], $virtual[1], 0, 0, (New-Object System.Drawing.Size $w, $h))
    $dir = Split-Path -Parent $Out
    if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    $bmp.Save($Out, [System.Drawing.Imaging.ImageFormat]::Png)
    $g.Dispose(); $bmp.Dispose()
    Write-Output ("desktop -> {0} {1}x{2} at {3},{4}" -f $Out, $w, $h, $virtual[0], $virtual[1])
    Write-Output (New-LayoutJson @{ out = $Out; virtual_screen = [ordered]@{
      x = $virtual[0]; y = $virtual[1]; width = $w; height = $h } })
  }
}
