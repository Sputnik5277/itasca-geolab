"""Red-to-Green tests for deterministic 3-pass calibration against real 11-21 Round 1-4 data."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from itasca_geolab.code.calibrate_3pass import CalibrationSample, evaluate_calibration_window, propose_next_calibration_params


def test_red_rejects_blindtest_round1_round2_round3_and_converges_round4():
    # Real 11-21 Round 1 (unseated) & Round 2 (9.6 GPa / 31.3 MPa -> 14.744 / 126.707) -> FAIL
    r2 = CalibrationSample(1, 9.6, 31.3, 28.2, 14.744, 126.707, seating_preload_mpa=0.5)
    res2 = propose_next_calibration_params([r2], mode="pareto")
    assert res2["action"] == "RECALIBRATE"
    assert res2["verdict"]["passed"] is False
    assert 3.5 <= res2["next_params"]["emod_gpa"] <= 4.6
    assert 17.0 <= res2["next_params"]["pb_ten_mpa"] <= 20.5

    # Real 11-21 Round 3 (4.0 GPa / 18.8 MPa -> 6.921 / 90.705) -> FAIL in strict/pareto (+12.5% / +19.2%)
    r3 = CalibrationSample(2, 4.0, 18.8, 16.94, 6.921, 90.705, seating_preload_mpa=0.5)
    res3 = propose_next_calibration_params([r2, r3], mode="pareto")
    assert res3["action"] == "RECALIBRATE"
    assert res3["method"] == "pass3_secant_coupling"
    assert 3.0 <= res3["next_params"]["emod_gpa"] <= 3.7
    assert 13.5 <= res3["next_params"]["pb_ten_mpa"] <= 16.0

    # Real 11-21 Round 4 (3.55 GPa / 15.8 MPa -> 5.910 / 70.60) -> PASS in Pareto window (+/-12%)
    r4 = CalibrationSample(3, 3.55, 15.8, 14.2, 5.910, 70.60, seating_preload_mpa=0.5)
    res4 = propose_next_calibration_params([r2, r3, r4], mode="pareto")
    assert res4["action"] == "ACCEPT"
    assert res4["verdict"]["passed"] is True


def test_boundary_drift_raises_error():
    r1 = CalibrationSample(1, 34.0, 20.0, 18.0, 21.716, 48.561, seating_preload_mpa=0.0)
    r2 = CalibrationSample(2, 9.6, 31.3, 28.2, 14.744, 126.707, seating_preload_mpa=0.5)
    with pytest.raises(ValueError, match="Boundary condition drift"):
        propose_next_calibration_params([r1, r2])
