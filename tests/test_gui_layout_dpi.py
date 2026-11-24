"""GUI layout: DPI context, adaptive placement, and verification from reported evidence.

Correction to what this file used to say. It originally claimed the layout script
read 1024x768 because it was DPI-unaware, and that this proved the placement math
wrong. A direct measurement of the old script's DPI path (revision-1/logs/
00-old-dpi-path.txt) shows otherwise: the old script reached System awareness
(``awarenessCode=1``, ``PMv2=False``) and ``PrimaryScreen`` reported the correct
2560x1440 on this machine. The 1024x768 figure came from a *different* query
process that never called any awareness API (``awarenessCode=0``). That is a real
DPI trap, but it is not what the layout script was doing, and blaming it there
sent the first revision after the wrong defect.

What the real defects were, and what these tests pin:

* the script only reached System awareness and never read the level back, so a
  mixed-DPI multi-monitor setup would be scaled by the primary monitor's ratio
  and nothing would notice;
* the target monitor was hard-coded to the primary screen before any window was
  examined, so a window on another display was moved to the primary;
* the verification compared origins (``right[0] <= left[0]``), which a pair of
  genuinely overlapping windows satisfies.

Revision 1 adds, and this file now covers:

* a corrupt or wrongly-typed structured line is an error, never a fall-through
  to the legacy text path (which would otherwise accept it);
* ``split_ok=false`` and recorded failing checks/reasons are surfaced as failures,
  while ``split_ok=true`` never substitutes for recomputing the geometry;
* existence / visibility / not-minimized come from reported state evidence,
  because a rect alone is returned for a hidden or minimized window too;
* the tolerance is contract-bounded; huge, negative and non-integer values are
  rejected instead of silently widening the allowance;
* the requested rect is compared with the achieved one, so an application minimum
  size that refuses the move is a failure and not "placed";
* ``product-only`` degradation is itself verified (exists, visible, sized, inside
  the work area) rather than accepted on the ``layout`` field alone;
* a DPI downgrade that cannot guarantee one coordinate space is refused instead of
  being relabelled.

Scope of the word "independent": the geometry conditions below are recomputed in
Python from the rects the script read back. The rects themselves come from the
script, so this is independent *arithmetic*, not an independent measurement of the
desktop. The one real desktop run is in revision-1/logs.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from itasca_personal import gui_workflow as workflow  # noqa: E402
from itasca_personal.gui_workflow import LayoutContractError  # noqa: E402

LAYOUT_SCRIPT = REPO_ROOT / "scripts" / "local-gui-runtime" / "scripts" / "itasca_gui_layout.ps1"
POWERSHELL = str(Path("C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"))


# --- fixtures that look like what the script actually writes -------------------

def _rect(left: int, top: int, width: int, height: int) -> dict:
    return {"L": left, "T": top, "R": left + width, "B": top + height, "W": width, "H": height}


def _rect_text(r: dict) -> str:
    return f"{r['L']},{r['T']} {r['W']}x{r['H']}"


def _monitor(x: int = 0, y: int = 0, width: int = 2560, height: int = 1440,
             work_height: int | None = None, dpi: int = 96, primary: bool = True) -> dict:
    work_h = height if work_height is None else work_height
    return {
        "Device": "\\\\.\\DISPLAY1", "Primary": primary, "Dpi": dpi,
        "X": x, "Y": y, "Width": width, "Height": height,
        "WorkX": x, "WorkY": y, "WorkWidth": width, "WorkHeight": work_h,
    }


def _states(alma_visible: bool = True, alma_minimized: bool = False,
            product_visible: bool = True, product_minimized: bool = False,
            product_exists: bool = True, alma_exists: bool = True) -> dict:
    return {
        "alma": {"exists": alma_exists, "visible": alma_visible,
                 "minimized": alma_minimized, "frame_exact": True},
        "product": {"exists": product_exists, "visible": product_visible,
                    "minimized": product_minimized, "frame_exact": True},
    }


def _payload(monitor: dict, alma: dict, product: dict, *, mode: str = "side",
             split_ok: bool = True, level: str = "PerMonitorV2", code: int = 2,
             space: str | None = None, gap: int = 0, tolerance: int = 1,
             states: dict | None = None, checks: dict | None = None,
             reasons: list | None = None, requested: bool = True,
             layout: str | None = None) -> str:
    """A LAYOUT_JSON line shaped exactly as revision-1's script writes it."""
    body = {
        "script": "itasca_gui_layout",
        "action": "tile",
        "coord_space": space if space is not None else ("physical" if code >= 2 else "logical"),
        "dpi": {"level": level, "awareness_code": code, "method": "process-pmv2"},
        "tolerance_px": tolerance,
        "gap_px": gap,
        "layout": layout or mode,
        "mode": mode,
        "monitor": monitor,
        "before": {"alma": "0,0 100x100", "product": "0,0 100x100"},
        "after": {"alma": _rect_text(alma), "product": _rect_text(product)},
        "insets": {"alma": {"L": 0, "T": 0, "R": 0, "B": 0}, "product": {"L": 0, "T": 0, "R": 0, "B": 0}},
        "states": _states() if states is None else states,
        "checks": checks if checks is not None else {
            "alma_exists": True, "alma_visible": True, "alma_not_minimized": True,
            "product_exists": True, "product_visible": True, "product_not_minimized": True,
            "frame_exact": True, "size_ok": True, "inside_work": True,
            "no_overlap": True, "gap_ok": True, "aligned": True, "no_offscreen": True,
            "requested_size_met": True,
        },
        "reasons": reasons if reasons is not None else [],
        "split_ok": split_ok,
    }
    if requested:
        body["requested"] = {"alma": {"L": alma["L"], "T": alma["T"], "W": alma["W"], "H": alma["H"]},
                             "product": {"L": product["L"], "T": product["T"],
                                         "W": product["W"], "H": product["H"]}}
    return workflow.LAYOUT_JSON_PREFIX + json.dumps(body, separators=(",", ":"))


def _side_split(monitor: dict | None = None) -> tuple[dict, dict, dict]:
    monitor = monitor or _monitor()
    half = monitor["WorkWidth"] // 2
    return monitor, _rect(monitor["WorkX"], monitor["WorkY"], half, monitor["WorkHeight"]), \
        _rect(monitor["WorkX"] + half, monitor["WorkY"], half, monitor["WorkHeight"])


# --- the script's own contract -------------------------------------------------

@pytest.mark.skipif(not LAYOUT_SCRIPT.is_file(), reason="layout script not present")
def test_layout_script_is_ascii_without_bom() -> None:
    """PowerShell 5.1 reads BOM-less UTF-8 as GBK and would eat quotes in comments."""
    raw = LAYOUT_SCRIPT.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    raw.decode("ascii")


@pytest.mark.skipif(not Path(POWERSHELL).is_file(), reason="Windows PowerShell only")
def test_layout_script_reports_dpi_level_and_coord_space() -> None:
    completed = subprocess.run(
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", str(LAYOUT_SCRIPT), "-Action", "list"],
        capture_output=True, text=True, timeout=120,
    )
    assert completed.returncode == 0, completed.stderr[-800:]
    payload = workflow._parse_layout(completed.stdout)
    assert payload is not None, f"no LAYOUT_JSON line in:\n{completed.stdout[-800:]}"
    assert payload["dpi"]["level"] in {"PerMonitorV2", "PerMonitorV1", "PerMonitor", "System", "Unaware"}
    assert payload["coord_space"] in {"physical", "logical"}
    if payload["coord_space"] == "physical":
        assert payload["dpi"]["awareness_code"] >= 2
    else:
        assert payload["dpi"]["awareness_code"] < 2
    assert payload["monitors"], "no monitor enumerated"
    for monitor in payload["monitors"]:
        assert monitor["WorkWidth"] > 0 and monitor["WorkHeight"] > 0
        assert monitor["WorkHeight"] <= monitor["Height"]


@pytest.mark.skipif(not Path(POWERSHELL).is_file(), reason="Windows PowerShell only")
def test_layout_script_rejects_out_of_contract_tolerances() -> None:
    """The bounds are the whole legal range: a caller cannot widen them."""
    for bad, flag in (("-3", "-TolerancePx"), ("500", "-TolerancePx"),
                      ("-5", "-GapPx"), ("9000", "-MinWidth")):
        completed = subprocess.run(
            [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(LAYOUT_SCRIPT), "-Action", "list", flag, bad],
            capture_output=True, text=True, timeout=120,
        )
        assert completed.returncode != 0, f"{flag} {bad} was accepted"
        assert "must be" in (completed.stderr + completed.stdout)


# --- malformed / degraded structured lines ------------------------------------

def test_a_corrupt_structured_line_is_an_error_not_a_fall_through() -> None:
    """A present-but-broken line must not be treated as "no line" and pass on text."""
    output = (
        "codex pid=12 -> 0,0 1280x1392\n"
        "pfc3d pid=34 -> 1280,0 1280x1392\n"
        + workflow.LAYOUT_JSON_PREFIX + '{"script": broken json,,,'
    )
    with pytest.raises(LayoutContractError, match="unparseable"):
        workflow._check_split(output, "pfc3d")


def test_a_structured_line_that_is_not_an_object_is_an_error() -> None:
    output = workflow.LAYOUT_JSON_PREFIX + '["not", "an", "object"]'
    with pytest.raises(LayoutContractError, match="not an object"):
        workflow._check_split(output, "pfc3d")


def test_a_structured_line_missing_required_fields_is_an_error() -> None:
    body = {"script": "itasca_gui_layout", "action": "tile"}
    output = workflow.LAYOUT_JSON_PREFIX + json.dumps(body)
    with pytest.raises(LayoutContractError, match="missing required field"):
        workflow._check_split(output, "pfc3d")


def test_split_ok_false_is_not_repacked_as_a_success() -> None:
    monitor, alma, prod = _side_split()
    line = _payload(monitor, alma, prod, split_ok=False, reasons=["work area too small"])
    with pytest.raises(LayoutContractError, match="split_ok=false"):
        workflow._check_split(line, "pfc3d")


def test_a_recorded_failing_check_is_not_rescued_by_healthy_rects() -> None:
    """The script said a check failed; the rects still look fine; that is still a failure."""
    monitor, alma, prod = _side_split()
    checks = {"no_overlap": True, "inside_work": True, "gap_ok": False}
    line = _payload(monitor, alma, prod, checks=checks, reasons=["horizontal gap 0 px, requested 8"])
    with pytest.raises(LayoutContractError, match="failed check"):
        workflow._check_split(line, "pfc3d")


def test_a_recorded_reason_fails_even_when_every_check_is_true() -> None:
    monitor, alma, prod = _side_split()
    line = _payload(monitor, alma, prod, reasons=["frame has no DWM visible frame"])
    with pytest.raises(LayoutContractError, match="failure reason"):
        workflow._check_split(line, "pfc3d")


def test_split_ok_true_does_not_skip_the_geometry_recomputation() -> None:
    """The script's own success claim cannot talk the verifier out of an overlap."""
    monitor, alma, prod = _side_split()
    overlapping = _rect(0, 0, 1400, 1392)
    line = _payload(monitor, overlapping, _rect(1200, 0, 1360, 1392), split_ok=True)
    with pytest.raises(LayoutContractError, match="overlap"):
        workflow._check_split(line, "pfc3d")


def test_a_legacy_printout_without_a_structured_line_returns_none() -> None:
    """None means "no structured claim was made", which is reported as legacy."""
    output = "codex pid=12 -> 0,0 1280x1392\npfc3d pid=34 -> 1280,0 1280x1392"
    assert workflow._check_split(output, "pfc3d") is None


def test_a_legacy_printout_with_overlapping_windows_still_fails() -> None:
    output = "codex pid=12 -> 0,0 1400x1392\npfc3d pid=34 -> 1200,0 1360x1392"
    with pytest.raises(RuntimeError, match="overlap 200x1392"):
        workflow._check_split(output, "pfc3d")


# --- tolerance contract -------------------------------------------------------

@pytest.mark.parametrize("bad", [5000, -3, 7, "5000", "1.5", True, None])
def test_an_out_of_contract_tolerance_is_rejected(bad) -> None:
    """Integers out of range count too - a string-only sample misses the real hole.

    The first version of this test passed strings, so the type check rejected them
    and the *range* check was never exercised: a mutant that deleted the range check
    survived. 5000 / -3 / 7 are the integers that make it fail.
    """
    monitor, alma, prod = _side_split()
    body = json.loads(_payload(monitor, alma, prod, requested=False).split(" ", 1)[1])
    body["tolerance_px"] = bad
    with pytest.raises(LayoutContractError, match="tolerance_px"):
        workflow._check_layout(body, "pfc3d")


def test_a_huge_tolerance_cannot_make_an_overlap_pass() -> None:
    """Even at the contract ceiling, a real overlap stays a failure."""
    monitor, alma, prod = _side_split()
    line = _payload(monitor, _rect(0, 0, 1400, 1392), _rect(1200, 0, 1360, 1392),
                    tolerance=workflow.LAYOUT_TOLERANCE_MAX_PX)
    with pytest.raises(LayoutContractError, match="overlap"):
        workflow._check_split(line, "pfc3d")


# --- geometry -----------------------------------------------------------------

def test_a_genuine_side_by_side_split_verifies() -> None:
    monitor, alma, prod = _side_split()
    result = workflow._check_split(_payload(monitor, alma, prod), "pfc3d")
    assert result["split_ok"] is True
    assert result["layout"] == "side"
    assert result["gap_px"] == 0
    # What was recomputed vs merely reported is stated, not implied.
    assert "overlap_area" in result["recomputed"]
    assert result["states"]["product"]["visible"] is True


def test_side_by_side_is_scaled_to_the_work_area_not_a_constant() -> None:
    for width in (1280, 1920, 2560, 3840):
        monitor = _monitor(width=width)
        half = width // 2
        alma = _rect(0, 0, half, monitor["WorkHeight"])
        prod = _rect(half, 0, width - half, monitor["WorkHeight"])
        result = workflow._check_split(_payload(monitor, alma, prod), "pfc3d")
        assert result["split_ok"] is True, width


def test_a_monitor_with_negative_coordinates_is_honoured() -> None:
    monitor = _monitor(x=-1920, width=1920, height=1080, work_height=1040, primary=False)
    half = monitor["WorkWidth"] // 2
    alma = _rect(-1920, 0, half, 1040)
    prod = _rect(-1920 + half, 0, half, 1040)
    result = workflow._check_split(_payload(monitor, alma, prod), "pfc3d")
    assert result["split_ok"] is True


def test_a_window_outside_the_work_area_is_rejected() -> None:
    monitor = _monitor(height=1440, work_height=1392)
    with pytest.raises(LayoutContractError, match="outside the work area"):
        workflow._check_split(
            _payload(monitor, _rect(0, 0, 1280, 1392), _rect(1280, 0, 1280, 1440)), "pfc3d"
        )


def test_a_wrong_gap_is_rejected() -> None:
    monitor = _monitor()
    alma = _rect(0, 0, 1200, 1392)
    prod = _rect(1240, 0, 1200, 1392)  # 40 px gap where 0 was requested
    with pytest.raises(LayoutContractError, match="does not match the requested"):
        workflow._check_split(_payload(monitor, alma, prod, gap=0), "pfc3d")


def test_a_requested_size_that_was_not_achieved_is_rejected() -> None:
    """Placement succeeded, the app refused the width: that is a failure, not "placed"."""
    monitor = _monitor()
    body = json.loads(_payload(monitor, _rect(0, 0, 1280, 1392),
                               _rect(1280, 0, 1280, 1392)).split(" ", 1)[1])
    body["requested"]["product"]["W"] = 1400  # asked for 1400, got 1280
    with pytest.raises(LayoutContractError, match="does not match the requested"):
        workflow._check_layout(body, "pfc3d")


def test_a_degenerate_rect_is_rejected_instead_of_called_a_split() -> None:
    monitor = _monitor()
    with pytest.raises(LayoutContractError, match="degenerate"):
        workflow._check_split(_payload(monitor, _rect(0, 0, 1280, 1392), _rect(1280, 0, 0, 1392)), "pfc3d")


def test_unparseable_rects_are_an_error_not_a_silent_pass() -> None:
    body = json.loads(_payload(_monitor(), _rect(0, 0, 1280, 1392),
                               _rect(1280, 0, 1280, 1392)).split(" ", 1)[1])
    body["after"]["product"] = "1280,0 1280.5x1392"
    with pytest.raises(LayoutContractError, match="is not a rect"):
        workflow._check_layout(body, "pfc3d")


def test_a_missing_monitor_makes_the_claim_unverifiable() -> None:
    body = json.loads(_payload(_monitor(), _rect(0, 0, 1280, 1392),
                               _rect(1280, 0, 1280, 1392)).split(" ", 1)[1])
    body["monitor"] = {}
    with pytest.raises(LayoutContractError, match="no target monitor"):
        workflow._check_layout(body, "pfc3d")


# --- window state (not inferable from a rect) ---------------------------------

@pytest.mark.parametrize("field,value,message", [
    ("visible", False, "not visible"),
    ("minimized", True, "is minimized"),
    ("exists", False, "does not exist"),
])
def test_a_hidden_minimized_or_missing_product_is_rejected(field, value, message) -> None:
    monitor, alma, prod = _side_split()
    states = _states(**{f"product_{field}": value})
    with pytest.raises(LayoutContractError, match=message):
        workflow._check_split(_payload(monitor, alma, prod, states=states), "pfc3d")


def test_absent_state_evidence_is_an_error_not_an_assumption() -> None:
    """No states object at all: visibility cannot be proven, so the claim fails."""
    monitor, alma, prod = _side_split()
    body = json.loads(_payload(monitor, alma, prod).split(" ", 1)[1])
    del body["states"]
    with pytest.raises(LayoutContractError, match="no window states"):
        workflow._check_layout(body, "pfc3d")


def test_non_boolean_state_is_rejected() -> None:
    monitor, alma, prod = _side_split()
    body = json.loads(_payload(monitor, alma, prod).split(" ", 1)[1])
    body["states"]["product"]["visible"] = "yes"
    with pytest.raises(LayoutContractError, match="not a boolean"):
        workflow._check_layout(body, "pfc3d")


# --- product-only degradation -------------------------------------------------

def test_product_only_is_verified_not_trusted() -> None:
    """A degradation still has to prove the product window exists, shows, and fits."""
    body = {
        "script": "itasca_gui_layout", "action": "tile", "coord_space": "physical",
        "dpi": {"level": "PerMonitorV2", "awareness_code": 2, "method": "process-pmv2"},
        "tolerance_px": 1, "gap_px": 0, "layout": "product-only", "mode": "none",
        "monitor": _monitor(),
        "product_rect": _rect_text(_rect(1280, 0, 1280, 1392)),
        "states": {"product": {"exists": True, "visible": True, "minimized": False}},
        "split_ok": False, "reason": "no Alma window found",
    }
    result = workflow._check_layout(body, "pfc3d")
    assert result["split_ok"] is False
    assert result["layout"] == "product-only"
    assert result["verified"].startswith("product placement only")


def test_product_only_with_a_hidden_product_is_rejected() -> None:
    body = {
        "script": "itasca_gui_layout", "action": "tile", "coord_space": "physical",
        "dpi": {"level": "PerMonitorV2", "awareness_code": 2, "method": "process-pmv2"},
        "tolerance_px": 1, "gap_px": 0, "layout": "product-only", "mode": "none",
        "monitor": _monitor(),
        "product_rect": _rect_text(_rect(1280, 0, 1280, 1392)),
        "states": {"product": {"exists": True, "visible": False, "minimized": False}},
        "split_ok": False,
    }
    with pytest.raises(LayoutContractError, match="not visible"):
        workflow._check_layout(body, "pfc3d")


def test_product_only_outside_the_work_area_is_rejected() -> None:
    body = {
        "script": "itasca_gui_layout", "action": "tile", "coord_space": "physical",
        "dpi": {"level": "PerMonitorV2", "awareness_code": 2, "method": "process-pmv2"},
        "tolerance_px": 1, "gap_px": 0, "layout": "product-only", "mode": "none",
        "monitor": _monitor(height=1440, work_height=1392),
        "product_rect": _rect_text(_rect(1280, 0, 1280, 1440)),
        "states": {"product": {"exists": True, "visible": True, "minimized": False}},
        "split_ok": False,
    }
    with pytest.raises(LayoutContractError, match="outside the work area"):
        workflow._check_layout(body, "pfc3d")


# --- DPI coordinate space -----------------------------------------------------

def test_a_physical_claim_without_per_monitor_awareness_is_refused() -> None:
    """A 'physical' label on a System-aware run cannot be verified, so it is refused."""
    monitor, alma, prod = _side_split()
    line = _payload(monitor, alma, prod, level="System", code=1, space="physical")
    with pytest.raises(LayoutContractError, match="requires per-monitor awareness"):
        workflow._check_split(line, "pfc3d")


def test_a_logical_label_with_per_monitor_awareness_is_refused() -> None:
    monitor, alma, prod = _side_split()
    line = _payload(monitor, alma, prod, level="PerMonitorV2", code=2, space="logical")
    with pytest.raises(LayoutContractError, match="contradicts"):
        workflow._check_split(line, "pfc3d")


def test_a_coherent_downgrade_is_refused_due_to_unverifiable_coordinates() -> None:
    """Logical / degraded DPI cannot prove unified coordinates across DWM frames and work area."""
    monitor = _monitor(width=1024, height=768)
    alma = _rect(0, 0, 512, 768)
    prod = _rect(512, 0, 512, 768)
    line = _payload(monitor, alma, prod, level="System", code=1)
    with pytest.raises(LayoutContractError, match="cannot guarantee unified coordinates"):
        workflow._check_split(line, "pfc3d")


def test_a_missing_requested_block_is_rejected() -> None:
    monitor, alma, prod = _side_split()
    body = json.loads(_payload(monitor, alma, prod, requested=False).split(" ", 1)[1])
    with pytest.raises(LayoutContractError, match="requested"):
        workflow._check_layout(body, "pfc3d")


def test_a_missing_requested_role_or_coord_is_rejected() -> None:
    monitor, alma, prod = _side_split()
    body = json.loads(_payload(monitor, alma, prod).split(" ", 1)[1])
    del body["requested"]["product"]["L"]
    with pytest.raises(LayoutContractError, match="is not an integer"):
        workflow._check_layout(body, "pfc3d")


def test_a_requested_position_not_achieved_is_rejected() -> None:
    monitor, alma, prod = _side_split()
    body = json.loads(_payload(monitor, alma, prod).split(" ", 1)[1])
    body["requested"]["product"]["L"] = 1200  # requested 1200 but actual frame is 1280
    with pytest.raises(LayoutContractError, match="does not match the requested"):
        workflow._check_layout(body, "pfc3d")


def test_an_unknown_coord_space_is_rejected() -> None:
    monitor, alma, prod = _side_split()
    body = json.loads(_payload(monitor, alma, prod).split(" ", 1)[1])
    body["coord_space"] = "unknown"
    with pytest.raises(LayoutContractError, match="coord_space"):
        workflow._check_layout(body, "pfc3d")


# --- prepare_gui wiring -------------------------------------------------------

def _display_ok() -> str:
    return 'DISPLAY_JSON {"ok":true,"reason":"already_at_target","target":"2560x1440"}'


def _run_after_display(*layout_replies):
    """_run answers the display check first, then the launcher/layout calls in order."""
    return AsyncMock(side_effect=[_display_ok(), *layout_replies])


def _stub_route(monkeypatch) -> None:
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(workflow, "RUNTIME", workflow.HELPERS.parent)
    monkeypatch.setattr(workflow.sys, "platform", "win32")
    monkeypatch.setattr(workflow, "_health", AsyncMock(return_value={"runtime_mode": "gui", "version": "0.6.12"}))


def test_prepare_gui_reports_the_verified_placement(monkeypatch) -> None:
    import asyncio

    _stub_route(monkeypatch)
    monitor, alma, prod = _side_split()
    monkeypatch.setattr(workflow, "_run", _run_after_display(_payload(monitor, alma, prod)))
    monkeypatch.setattr(workflow, "_front_plot", AsyncMock())

    route = asyncio.run(workflow.prepare_gui("http://127.0.0.1:9012"))

    assert route["placement"]["split_ok"] is True
    assert route["placement"]["layout"] == "side"


def test_prepare_gui_does_not_call_a_legacy_printout_a_verified_split(monkeypatch) -> None:
    import asyncio

    _stub_route(monkeypatch)
    monkeypatch.setattr(workflow, "_run", _run_after_display(
        "codex pid=12 -> 0,0 1280x1392\npfc3d pid=34 -> 1280,0 1280x1392"
    ))
    monkeypatch.setattr(workflow, "_front_plot", AsyncMock())

    route = asyncio.run(workflow.prepare_gui("http://127.0.0.1:9012"))

    assert route["placement"]["layout"] == "legacy"
    assert route["placement"]["split_ok"] is False
    assert "human lines only" in route["placement"]["verified"]


def test_prepare_gui_refuses_an_unverified_layout(monkeypatch) -> None:
    import asyncio

    _stub_route(monkeypatch)
    monitor = _monitor()
    monkeypatch.setattr(workflow, "_run", _run_after_display(
        _payload(monitor, _rect(0, 0, 1400, 1392), _rect(1200, 0, 1360, 1392))
    ))
    front = AsyncMock()
    monkeypatch.setattr(workflow, "_front_plot", front)

    with pytest.raises(LayoutContractError, match="overlap"):
        asyncio.run(workflow.prepare_gui("http://127.0.0.1:9012"))
    front.assert_not_awaited()


# --- fixed 2560x1440 working resolution ---------------------------------------

def test_prepare_gui_pins_the_working_resolution_before_anything_else(monkeypatch) -> None:
    import asyncio

    _stub_route(monkeypatch)
    monitor, alma, prod = _side_split()
    run = _run_after_display(_payload(monitor, alma, prod))
    monkeypatch.setattr(workflow, "_run", run)
    monkeypatch.setattr(workflow, "_front_plot", AsyncMock())

    asyncio.run(workflow.prepare_gui("http://127.0.0.1:9012"))

    first = run.await_args_list[0].args
    assert first[-4:] == ("-Width", "2560", "-Height", "1440")
    assert first[-5].endswith("itasca_display_ensure.ps1")


def test_prepare_gui_refuses_when_the_display_cannot_reach_the_target(monkeypatch) -> None:
    import asyncio

    _stub_route(monkeypatch)
    bad = 'DISPLAY_JSON {"ok":false,"reason":"target_mode_not_listed_by_driver"}'
    run = AsyncMock(side_effect=RuntimeError("powershell.exe exited 3: " + bad))
    monkeypatch.setattr(workflow, "_run", run)
    front = AsyncMock()
    monkeypatch.setattr(workflow, "_front_plot", front)
    health = AsyncMock()
    monkeypatch.setattr(workflow, "_health", health)

    with pytest.raises(RuntimeError, match="not 2560x1440.*target_mode_not_listed_by_driver"):
        asyncio.run(workflow.prepare_gui("http://127.0.0.1:9012"))
    assert run.await_count == 1          # nothing was launched or tiled after the refusal
    health.assert_not_awaited()
    front.assert_not_awaited()


def test_a_display_check_that_prints_nothing_is_not_a_pass(monkeypatch) -> None:
    import asyncio

    _stub_route(monkeypatch)
    monkeypatch.setattr(workflow, "_run", AsyncMock(return_value="all good"))
    with pytest.raises(RuntimeError, match="cannot confirm 2560x1440"):
        asyncio.run(workflow.prepare_gui("http://127.0.0.1:9012"))


def test_a_display_json_that_says_not_ok_is_not_a_pass(monkeypatch) -> None:
    import asyncio

    _stub_route(monkeypatch)
    monkeypatch.setattr(workflow, "_run", AsyncMock(
        return_value='DISPLAY_JSON {"ok":false,"reason":"read_back_does_not_match_target"}'))
    with pytest.raises(RuntimeError, match="read_back_does_not_match_target"):
        asyncio.run(workflow.prepare_gui("http://127.0.0.1:9012"))


@pytest.mark.parametrize("pathext,expect_default", [
    (None, True), (".CPL", True), ("", True), (".COM;.EXE;.BAT", False)])
def test_subprocess_always_gets_a_pathext_that_can_run_exe(monkeypatch, pathext, expect_default) -> None:
    """PowerShell cannot run "& python.exe" without .EXE in PATHEXT (CantActivateDocumentInPipeline)."""
    import asyncio

    seen = {}

    class _Proc:
        returncode = 0

        async def communicate(self):
            return b"", b""

    async def fake_exec(*args, **kwargs):
        seen.update(kwargs["env"])
        return _Proc()

    if pathext is None:
        monkeypatch.delenv("PATHEXT", raising=False)
    else:
        monkeypatch.setenv("PATHEXT", pathext)
    monkeypatch.setattr(workflow.asyncio, "create_subprocess_exec", fake_exec)
    asyncio.run(workflow._run("x.exe", timeout=5))

    assert ".EXE" in seen["PATHEXT"].upper()
    if not expect_default:
        assert seen["PATHEXT"] == pathext


# --- overlays: a separated pair is not the same claim as a usable desktop -------

def test_a_dialog_straddling_the_seam_is_reported_as_unusable() -> None:
    """The frames do not overlap; a same-process dialog still covers both halves.

    This is the case the first revision's screenshot showed and its report called
    a clean split. Separate frames and a usable desktop are two facts.
    """
    monitor, alma, prod = _side_split()
    body = json.loads(_payload(monitor, alma, prod).split(" ", 1)[1])
    # A 664x364 dialog centred on the seam, as PFC3D's Start-up window was measured.
    body["overlays"] = [{"rect": {"L": 1072, "T": 557, "W": 664, "H": 364}, "minimized": False}]
    result = workflow._check_layout(body, "pfc3d")
    assert result["split_ok"] is True, "the frames really are separated"
    assert result["usable"] is False, "but the desktop is not usable"
    assert "1 straddle the seam" in result["overlays_note"]
    assert result["overlays"][0]["straddles_seam"] is True


def test_a_dialog_over_one_half_only_is_reported_without_failing_the_split() -> None:
    monitor, alma, prod = _side_split()
    body = json.loads(_payload(monitor, alma, prod).split(" ", 1)[1])
    body["overlays"] = [{"rect": {"L": 100, "T": 100, "W": 300, "H": 200}, "minimized": False}]
    result = workflow._check_layout(body, "pfc3d")
    assert result["split_ok"] is True
    assert result["usable"] is True
    assert result["overlays"][0]["covers_alma"] is True
    assert result["overlays"][0]["straddles_seam"] is False


def test_no_overlay_is_reported_as_none_rather_than_silence() -> None:
    monitor, alma, prod = _side_split()
    result = workflow._check_split(_payload(monitor, alma, prod), "pfc3d")
    assert result["overlays"] == []
    assert result["overlays_note"] == "none"
    assert result["usable"] is True


def test_a_malformed_overlay_rect_is_an_error() -> None:
    monitor, alma, prod = _side_split()
    body = json.loads(_payload(monitor, alma, prod).split(" ", 1)[1])
    body["overlays"] = [{"rect": {"L": "left", "T": 0, "W": 10, "H": 10}}]
    with pytest.raises(LayoutContractError, match="overlay rect is malformed"):
        workflow._check_layout(body, "pfc3d")


def test_the_measured_startup_dialog_covers_both_halves() -> None:
    """The PFC3D Start-up dialog measured on this desktop: 664x364 at 1072,557.

    Its left edge is 208 px inside Alma's frame and its right edge is 456 px inside
    the product's, so it straddles the seam. Numbers taken from the real run in
    revision-1/logs/11-tile-with-overlays.txt, not invented here.
    """
    monitor, alma, prod = _side_split()
    body = json.loads(_payload(monitor, alma, prod).split(" ", 1)[1])
    body["overlays"] = [{"rect": {"L": 1072, "T": 557, "W": 664, "H": 364}, "minimized": False}]
    result = workflow._check_layout(body, "pfc3d")
    assert result["overlays"][0]["covers_alma"] is True
    assert result["overlays"][0]["covers_product"] is True
    # Widths confirm the geometry rather than just naming it.
    alma_covered = alma["R"] - 1072
    product_covered = (1072 + 664) - prod["L"]
    assert alma_covered == 208
    assert product_covered == 456


def test_layout_script_implements_product_only_and_multi_agent_hosts() -> None:
    text = LAYOUT_SCRIPT.read_text(encoding="ascii")
    assert "layout = 'product-only'" in text
    assert "reason = 'no Alma window found'" in text
    for agent in ("Antigravity", "Cursor", "Claude", "OpenCode", "WindowsTerminal"):
        assert agent in text

