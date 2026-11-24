"""P1-1 regression tests: DK.06 Grade-A pb_coh lock (red->green), holdout isolation, 3-round fuse & MCP tool."""
from __future__ import annotations

import asyncio

from itasca_personal.code.calibrate_3pass import (
    CalibrationSample,
    MetricTarget,
    propose_constrained_update,
    propose_next_calibration_params,
)
from itasca_personal.code.calibrate_tools import run_calibrate_action


def test_dk06_grade_a_pb_coh_lock_red_to_green() -> None:
    # RED (legacy behavior documented): old propose_next_calibration_params scales pb_coh proportionally
    legacy = propose_next_calibration_params(
        [CalibrationSample(1, emod_gpa=15.0, pb_ten_mpa=100.0, pb_coh_mpa=100.0, obs_e_gpa=15.0, obs_ucs_mpa=209.27)],
        target_e_gpa=15.0,
        target_ucs_mpa=50.0,
    )
    assert legacy["next_params"]["pb_coh_mpa"] < 50.0  # legacy mutated Grade-A pb_coh!

    # GREEN: constrained update with locked_params={'pb_coh'} holds pb_coh strictly invariant at 100.0 MPa
    targets = [
        MetricTarget(name="peak_stress_sp2", target=50.0, unit="MPa", tolerance=0.10, split="calibration"),
        MetricTarget(name="sp3_holdout_peak", target=44.0, unit="MPa", tolerance=0.12, split="holdout"),
    ]
    history = [
        {
            "params": {"pb_ten_scale": 100.0, "pb_coh": 100.0},
            "observed": {"peak_stress_sp2": 209.27, "sp3_holdout_peak": 180.0},
        }
    ]
    res = propose_constrained_update(
        history,
        targets,
        param_to_metric={"pb_ten_scale": "peak_stress_sp2"},
        locked_params={"pb_coh"},
        max_log_step=1.0,
    )
    assert res["action"] == "RECALIBRATE"
    assert res["next_params"]["pb_coh"] == 100.0  # strictly invariant (delta == 0.0)
    assert res["next_params"]["pb_ten_scale"] < 100.0
    disc = {d["param"]: d for d in res["scaling_disclosure"]}
    assert disc["pb_coh"]["status"] == "LOCKED_GRADE_A"
    assert disc["pb_coh"]["factor"] == 1.0
    # Holdout evaluated separately without leaking into calibration score
    assert res["verdict"]["holdout_passed"] is False


def test_deterioration_rollback_and_3round_fuse() -> None:
    targets = [MetricTarget(name="ucs", target=50.0, unit="MPa", tolerance=0.05)]
    hist2 = [
        {"params": {"pb_ten": 20.0, "pb_coh": 100.0}, "observed": {"ucs": 60.0}},
        {"params": {"pb_ten": 15.0, "pb_coh": 100.0}, "observed": {"ucs": 80.0}},  # worsened
    ]
    r2 = propose_constrained_update(
        hist2, targets, param_to_metric={"pb_ten": "ucs"}, locked_params={"pb_coh"}, max_rounds=3
    )
    assert r2["action"] == "RECALIBRATE"
    assert r2["deteriorated"] is True
    assert r2["step_shrink"] == 0.5
    assert r2["next_params"]["pb_coh"] == 100.0

    # Round 3 still unconverged -> hard FUSE_ESCALATE
    hist3 = hist2 + [{"params": {"pb_ten": 18.0, "pb_coh": 100.0}, "observed": {"ucs": 70.0}}]
    r3 = propose_constrained_update(
        hist3, targets, param_to_metric={"pb_ten": "ucs"}, locked_params={"pb_coh"}, max_rounds=3
    )
    assert r3["action"] == "FUSE_ESCALATE"
    assert r3["next_params"] is None


def test_itasca_calibrate_mcp_tool_and_registration() -> None:
    import itasca_personal.server as srv
    tool_names = [t.name for t in asyncio.run(srv.mcp.list_tools())]
    assert "itasca_calibrate" in tool_names

    out = run_calibrate_action(
        action="evaluate",
        targets=[{"name": "ucs", "target": 50.0, "unit": "MPa", "tolerance": 0.10}],
        observed={"ucs": 49.7},
    )
    assert out["ok"] is True
    assert out["schema_version"] == "2.0"
    assert out["data"]["passed"] is True
