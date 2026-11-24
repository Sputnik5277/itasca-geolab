<#
Resolve the "Save changes to the current project?" QMessageBox of one Itasca GUI process.

Why this exists: stop_itasca_mcp_gui.ps1 only calls CloseMainWindow(). A GUI whose title ends in '*' answers with a
modal QMessageBox (buttons: Save As... / Discard / Cancel) and never exits, so the stop script waits and then kills it.

Scope, by design:
  * exactly one process (-TargetPid), never by name;
  * the button is searched ONLY inside the QMessageBox descendant of that process' main window, because the main
    window has other buttons such as 'Save (CTRL+S)';
  * -Action Discard clicks 'Discard'. -Action Refuse clicks nothing and reports (used when a caller wants to keep the
    model). 'Save As...' is never clicked here: it opens a file chooser and needs a path decision.
  * Cancel is never clicked.

Output: one line  DIALOG_RESULT {json}  with found / clicked / button / reason / box_text.
Exit 0 when nothing was wrong (no dialog, or the action was performed); 3 when a dialog was found but not resolved.
ASCII only, no BOM.
#>
param(
    [Parameter(Mandatory = $true)][int]$TargetPid,
    [ValidateSet('Discard', 'Refuse')][string]$Action = 'Discard',
    [int]$WaitSeconds = 3
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$AE = [System.Windows.Automation.AutomationElement]
$TS = [System.Windows.Automation.TreeScope]

$result = [ordered]@{ pid = $TargetPid; action = $Action; found = $false; clicked = $false; button = $null;
                      reason = $null; box_title = $null; box_text = $null; buttons = @() }
try {
    $proc = Get-Process -Id $TargetPid -ErrorAction Stop
    $tops = @()
    $deadline = (Get-Date).AddSeconds($WaitSeconds)
    $box = $null
    do {
        $pc = New-Object System.Windows.Automation.PropertyCondition ($AE::ProcessIdProperty), $TargetPid
        $tops = @($AE::RootElement.FindAll($TS::Children, $pc))
        foreach ($t in $tops) {
            $cc = New-Object System.Windows.Automation.PropertyCondition ($AE::ClassNameProperty), 'QMessageBox'
            $hit = $t.FindFirst($TS::Descendants, $cc)
            if ($hit) { $box = $hit; break }
            if ($t.Current.ClassName -eq 'QMessageBox') { $box = $t; break }
        }
        if ($box) { break }
        Start-Sleep -Milliseconds 250
    } while ((Get-Date) -lt $deadline)

    if (-not $box) {
        $result.reason = 'no_dialog'
    } else {
        $result.found = $true
        $result.box_title = $box.Current.Name
        $bc = New-Object System.Windows.Automation.PropertyCondition ($AE::ControlTypeProperty), ([System.Windows.Automation.ControlType]::Button)
        $buttons = @($box.FindAll($TS::Descendants, $bc))
        $result.buttons = @($buttons | ForEach-Object { $_.Current.Name })
        $tc = New-Object System.Windows.Automation.PropertyCondition ($AE::ControlTypeProperty), ([System.Windows.Automation.ControlType]::Text)
        $result.box_text = (@($box.FindAll($TS::Descendants, $tc) | ForEach-Object { $_.Current.Name }) -join ' | ')
        $isSaveQuestion = ($result.box_text -match 'Save changes') -and ($result.buttons -contains 'Discard')
        if (-not $isSaveQuestion) {
            $result.reason = 'unrecognised_dialog'
        } elseif ($Action -eq 'Refuse') {
            $result.reason = 'refused_by_caller'
        } else {
            $target = $buttons | Where-Object { $_.Current.Name -eq 'Discard' } | Select-Object -First 1
            if (-not $target -or -not $target.Current.IsEnabled) {
                $result.reason = 'discard_button_unavailable'
            } else {
                $pattern = $target.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
                $pattern.Invoke()
                $result.clicked = $true
                $result.button = 'Discard'
                $result.reason = 'invoked'
            }
        }
    }
} catch {
    $result.reason = 'error: ' + $_.Exception.Message
}
Write-Output ('DIALOG_RESULT ' + ($result | ConvertTo-Json -Compress))
if ($result.found -and -not $result.clicked) { exit 3 }
if ($result.reason -like 'error:*') { exit 4 }
exit 0
