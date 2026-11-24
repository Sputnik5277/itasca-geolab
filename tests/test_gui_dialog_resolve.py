"""Contract tests for the 'Save changes?' dialog resolver and its stop-script switch.

These tests parse and run the real PowerShell scripts, but they never click a real Itasca dialog: a real Qt box is
covered only by revision-2/dialog/ evidence. Static checks guard the safety properties that matter.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts/local-gui-runtime/scripts"
RESOLVE = SCRIPTS / "itasca_dialog_resolve.ps1"
STOP = SCRIPTS / "stop_itasca_mcp_gui.ps1"
POWERSHELL = Path("C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe")
needs_ps = pytest.mark.skipif(sys.platform != "win32" or not POWERSHELL.exists(), reason="Windows PowerShell only")


def text(path):
    return path.read_text(encoding="utf-8")


def test_scripts_are_ascii_without_bom():
    for path in (RESOLVE, STOP):
        raw = path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), path
        raw.decode("ascii")  # PowerShell 5.1 reads BOM-less UTF-8 as GBK


def test_resolver_never_clicks_save_as_or_cancel():
    body = re.sub(r"#.*", "", text(RESOLVE))
    assert "Name -eq 'Discard'" in body
    invokes = re.findall(r"\.Invoke\(\)", body)
    assert len(invokes) == 1
    assert "'Save As" not in body.split("Where-Object")[1] and "'Cancel'" not in body


def test_resolver_searches_only_inside_the_message_box_of_one_pid():
    body = text(RESOLVE)
    assert "ProcessIdProperty), $TargetPid" in body
    assert "QMessageBox" in body
    assert "Save changes" in body  # recognises the question before clicking
    assert "Get-Process -Name" not in body  # never by process name


def test_stop_script_dialog_action_is_off_by_default_and_validated():
    body = text(STOP)
    assert "[ValidateSet('None', 'Discard', 'Refuse')][string]$DialogAction = 'None'" in body
    assert "if ($DialogAction -ne 'None')" in body


@needs_ps
@pytest.mark.parametrize("path", [RESOLVE, STOP])
def test_scripts_parse_without_errors(path):
    code = ("$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile("
            f"'{path}', [ref]$null, [ref]$e); exit $e.Count")
    assert subprocess.run([str(POWERSHELL), "-NoProfile", "-Command", code], timeout=60).returncode == 0


@needs_ps
def test_resolver_on_a_pid_without_dialog_reports_no_dialog_and_does_nothing():
    """The test runner's own pid has no QMessageBox: found=false, clicked=false, exit 0."""
    import os
    r = subprocess.run([str(POWERSHELL), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(RESOLVE),
                        "-TargetPid", str(os.getpid()), "-Action", "Discard", "-WaitSeconds", "1"],
                       capture_output=True, text=True, timeout=60)
    line = next(ln for ln in r.stdout.splitlines() if ln.startswith("DIALOG_RESULT "))
    data = json.loads(line[len("DIALOG_RESULT "):])
    assert r.returncode == 0 and data["found"] is False and data["clicked"] is False
    assert data["reason"] == "no_dialog"


@needs_ps
def test_resolver_on_a_missing_pid_is_an_error_not_a_click():
    r = subprocess.run([str(POWERSHELL), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(RESOLVE),
                        "-TargetPid", "2147483000", "-WaitSeconds", "1"], capture_output=True, text=True, timeout=60)
    data = json.loads(next(ln for ln in r.stdout.splitlines() if ln.startswith("DIALOG_RESULT "))[14:])
    assert r.returncode == 4 and data["clicked"] is False and data["reason"].startswith("error:")


def test_click_branch_is_reachable_only_after_the_question_was_recognised():
    """An unknown QMessageBox (e.g. an error box that also has a 'Discard' button) must never be clicked."""
    body = re.sub(r"#.*", "", text(RESOLVE))
    assert "$isSaveQuestion = ($result.box_text -match 'Save changes') -and ($result.buttons -contains 'Discard')" in body
    chain = body[body.index("if (-not $isSaveQuestion)"):body.index(".Invoke()")]
    assert chain.index("-not $isSaveQuestion") < chain.index("'unrecognised_dialog'") < chain.index("Discard")
    assert "elseif ($Action -eq 'Refuse')" in chain


def test_unresolved_dialog_withholds_the_force_kill():
    """B3: a dialog that was found but not clicked must never be answered by Stop-Process (it would drop the model)."""
    body = re.sub(r"#.*", "", text(STOP))
    # the unresolved flag is derived from the resolver result: found and not clicked, or no parseable result at all
    assert "$d.found -and -not $d.clicked" in body
    assert "$script:holdForce = $true" in body
    # and the only Stop-Process inside Close-Gui is guarded by it (the later orphan sweep is skipped when ExpectedPid is set)
    close_gui = body.split("function Close-Gui", 1)[1].split("function Test-PortFree", 1)[0]
    assert close_gui.count("Stop-Process") == 1
    guard = re.search(r"if \(([^\n]*)\) \{ foreach \(\$proc in \$left\)", body)
    assert guard, "force-kill guard not found"
    assert "$script:holdForce" in guard.group(1) and "$GracefulOnly" in guard.group(1)


def test_unresolved_dialog_is_reported_as_a_failure_not_a_success():
    body = text(STOP)
    assert "force-kill withheld" in body
    assert "[void]$failures.Add(" in body
