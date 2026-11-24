"""Batch 2 (P1) Poteto red-to-green regression gates for算力调度, P9 assert, gui_plot, P10 closeout, and twophase template."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from itasca_personal import case_closeout, case_workflow, gui_plot


def test_p9_staged_assert_gate_rejects_unasserted_multi_solve() -> None:
    """Multi-stage scripts (>=2 model solve) without assert must be blocked by P9 gate."""
    bad = """
def run():
    cmd1 = "model solve ratio-average 1e-5"
    cmd2 = "model solve fish-halt @ucs_halt"
"""
    with pytest.raises(case_workflow.WorkflowError, match="P9"):
        case_workflow.check_staged_assert_gate(bad)

    good = """
def run():
    cmd1 = "model solve ratio-average 1e-5"
    assert n_rock > 0
    cmd2 = "model solve fish-halt @ucs_halt"
"""
    case_workflow.check_staged_assert_gate(good)


def test_case_workflow_inject_program_threads_8() -> None:
    """inject_program_threads must prepend 'program threads 8' when missing."""
    raw = "model new\nmodel solve ratio-average 1e-5\n"
    out = case_workflow.inject_program_threads(raw, threads=8)
    assert out.splitlines()[0] == "program threads 8"
    # Idempotent if already present
    assert case_workflow.inject_program_threads(out, threads=8).count("program threads") == 1


def test_gui_plot_paired_p3prj_gate_and_y_headroom(tmp_path: Path) -> None:
    """ensure_paired_p3prj must fail when .p3prj is missing, and compute_y_axis_headroom adds ~5%."""
    png = tmp_path / "fig.png"
    png.write_bytes(b"png")
    with pytest.raises(ValueError, match="p3prj"):
        gui_plot.ensure_paired_p3prj(png)

    p3 = tmp_path / "fig.p3prj"
    p3.write_bytes(b"prj")
    assert gui_plot.ensure_paired_p3prj(png) == p3

    lo, hi = gui_plot.compute_y_axis_headroom([0.0, 69.3], pct=0.05)
    assert lo == 0.0
    assert hi >= 72.7


def test_case_closeout_supports_own_case_s03(tmp_path: Path) -> None:
    """closeout_own_case must verify results_summary.json, paired .png+.p3prj, and autoloop-closeout.json."""
    case_dir = tmp_path / "S03_Test"
    (case_dir / "outputs" / "plots").mkdir(parents=True)
    (case_dir / "evidence").mkdir(parents=True)
    with pytest.raises(ValueError, match="results_summary"):
        case_closeout.closeout_own_case(case_dir)

    (case_dir / "outputs" / "results_summary.json").write_text(json.dumps({"case_id": "S-03"}), encoding="utf-8")
    (case_dir / "outputs" / "plots" / "p1.png").write_bytes(b"png")
    (case_dir / "outputs" / "plots" / "p1.p3prj").write_bytes(b"prj")
    (case_dir / "evidence" / "autoloop-closeout.json").write_text(json.dumps({"accepted": True}), encoding="utf-8")

    res = case_closeout.closeout_own_case(case_dir)
    assert res["accepted"] is True
    assert res["paired_plots"] == 1


def test_twophase_freeze_thaw_template_exists_and_clean() -> None:
    """Standard two-phase safe specimen template must exist with threads=8, rgap, lin_mode 0, no bond_break FISH."""
    tpl = Path(r"D:\CodexSidecars\itasca-mcp\own-library\templates\template_pfc9_twophase_freeze_thaw_specimen.p3dat")
    assert tpl.is_file()
    txt = tpl.read_text(encoding="utf-8")
    assert "program threads 8" in txt
    assert "rgap" in txt
    assert "lin_mode 0" in txt
    assert "ratio-average 1e-5" in txt
    assert "event bond_break" not in txt
