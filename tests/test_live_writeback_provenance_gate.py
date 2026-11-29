"""Regression tests for live write-back provenance guard against synthetic V05+ benchmarks."""
from __future__ import annotations

from pathlib import Path

import pytest

from itasca_geolab import errors as err_mod, patterns as pat_mod
from itasca_geolab.bricks.theory_workbench import run_theory_workbench
from itasca_geolab.closeout.contracts import CloseoutInput
from itasca_geolab.closeout.writeback import emit_closeout_writeback


def _minimal_theory_inputs(case_id: str, **extra_spec):
    spec = {
        "schema_version": "theory_spec.v1",
        "case_id": case_id,
        "paper_id": "SYNTH-TOY",
        "title": "Synthetic Check",
        "variables": {"x": {"unit": "fraction", "physical_bounds": [0.0, 1.0]}},
        "constants": {"a": 1.0},
        "equations": [{
            "eq_id": "EQ1",
            "name": "Linear",
            "expr": "a * (1.0 - 0.2 * x)",
            "output_unit": "MPa",
            "physical_bounds": [0.1, 10.0],
            "sweep": {"var": "x", "values": [0.0, 0.5, 1.0], "unit": "fraction"},
            "assertions": [{"kind": "assert_monotonic", "direction": "non_increasing"}],
        }],
        "plots": [{
            "plot_id": "P1", "title": "T", "xlabel": "x (-)", "ylabel": "y (MPa)",
            "series": [{"eq_id": "EQ1", "label": "y", "semantic": "damage_failure", "marker": "o"}],
        }],
    }
    spec.update(extra_spec)
    hoff = {
        "schema_version": "theory_to_sim_handoff.v1",
        "case_id": case_id,
        "paper_id": "SYNTH-TOY",
        "engine": "pfc3d",
        "loading_mode": "bts",
        "engines": ["pfc3d"],
        "slots": {
            "S1_geometry": [{"param": "D=50mm", "tier": "A", "engine_bindings": {"pfc3d": "wall generate"}}],
            "S2_constitutive": [{"param": "linearpbond", "tier": "A", "engine_bindings": {"pfc3d": "contact cmat"}}],
            "S3_field_or_defect_plugin": [{"param": "none", "tier": "B", "engine_bindings": {"pfc3d": "none"}}],
            "S4_boundary": [{"param": "platens", "tier": "A", "engine_bindings": {"pfc3d": "wall generate"}}],
            "S5_loading": [{"param": "quasi-static", "tier": "A", "engine_bindings": {"pfc3d": "wall attribute"}}],
        },
        "required_monitor_probes": [{"probe_id": "probe_stress_strain", "hook_stage": "during_step", "quantities": ["stress_strain"], "target_slot": "S5_loading", "unit": "MPa", "purpose": "curve"}],
        "relaxed_assumptions": [{"assumption": "elastic", "impact": "low", "mitigation": "none"}],
        "pending_c_tier_calibration": [],
    }
    return spec, hoff


def test_synthetic_v05_blocked_in_theory_and_closeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ITASCA_ENFORCE_PROVENANCE_GATE", "1")
    monkeypatch.setattr(pat_mod, "PATTERNS_DIR", str(tmp_path / "patterns"))
    monkeypatch.setattr(err_mod, "ERRORS_DIR", str(tmp_path / "errors"))
    case_dir = tmp_path / "V05_Synthetic_Toy"
    pb_root = tmp_path / "parity-bricks"
    spec, hoff = _minimal_theory_inputs("V05_Synthetic_Toy")
    with pytest.raises(ValueError, match="PROVENANCE_REJECTED"):
        run_theory_workbench(spec, case_dir=case_dir, handoff_spec=hoff, parity_bricks_root=pb_root, write_back=True, force_subprocess_plot=False)

    receipts = emit_closeout_writeback(
        CloseoutInput(case_id="V05_Synthetic_Toy", case_dir=str(case_dir), product="pfc3d", write_back=True),
        verdict="PASS",
        summary_text="synthetic",
        parity_bricks_root=pb_root,
        fts_db_path=tmp_path / "fts.sqlite3",
        db_path=tmp_path / "hist.sqlite3",
    )
    assert receipts[0].substore == "unverified_provenance_blocked"
    assert receipts[0].skip_reason == "missing_paper_or_lab_provenance"


def test_real_paper_or_lab_provenance_allowed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ITASCA_ENFORCE_PROVENANCE_GATE", "1")
    monkeypatch.setattr(pat_mod, "PATTERNS_DIR", str(tmp_path / "patterns"))
    monkeypatch.setattr(err_mod, "ERRORS_DIR", str(tmp_path / "errors"))
    case_dir = tmp_path / "V05_Real_Paper"
    pb_root = tmp_path / "parity-bricks"
    fts_db = tmp_path / "fts.sqlite3"
    spec, hoff = _minimal_theory_inputs("V05_Real_Paper", doi="10.1016/j.tafmec.2022.103636")
    res = run_theory_workbench(spec, case_dir=case_dir, handoff_spec=hoff, parity_bricks_root=pb_root, fts_db_path=fts_db, write_back=True, force_subprocess_plot=False)
    assert res["ok"] is True and res["bundle"]["bundle_id"] == "TBUNDLE-V05"
