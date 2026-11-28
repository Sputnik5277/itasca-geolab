"""Coupled regression tests for V01 Yu2026 4 minimal patches (7-ch energy, closed-loop dissipation, closeout gate, PAL_JOURNAL)."""
from __future__ import annotations

import math
from pathlib import Path

from itasca_geolab.closeout import evaluate_yu2026_physics_closeout
from itasca_geolab.code.coupled_sav_extractor import build_coupled_helper_script
from itasca_geolab.code.sav_extractor import (
    build_isolated_extract_script,
    build_wave_m1_helper_script,
    extract_sav_isolated,
)
from itasca_geolab.monitor.energy_budget import (
    compute_closed_loop_dissipation_rate,
    compute_energy_budget,
)
from itasca_geolab.plot.journal_palette_preset import (
    JOURNAL_FIGURE_RC,
    PAL_JOURNAL,
    build_lognorm_field_spec,
)


def test_s1_extractors_include_all_7_channels(tmp_path: Path) -> None:
    pfc_py = build_wave_m1_helper_script(tmp_path / "m1")
    cpl_py = build_coupled_helper_script(tmp_path / "cm1")
    dat_txt = build_isolated_extract_script(tmp_path / "dummy.p2sav")
    for blob in (pfc_py, cpl_py, dat_txt):
        for ch in (
            "energy-boundary",
            "energy-strain",
            "energy-pbstrain",
            "energy-slip",
            "energy-kinetic",
            "energy-damp",
            "energy-dashpot",
        ):
            assert ch in blob, f"missing {ch}"


def test_s1_stdout_parser_supports_legacy_5_and_new_7_terms(tmp_path: Path) -> None:
    sav = tmp_path / "case_a.p2sav"
    sav.write_bytes(b"SAV")

    def fake_exec_5(cmd, timeout_sec):
        return 0, "EXTRACT_ENERGY_JSON=100.0,60.0,10.0,0.05,5.0\n", "", False

    r5 = extract_sav_isolated([sav], tmp_path / "out5", runner=fake_exec_5, extract_profile="energy")
    e5 = r5["items"][0]["energies"]
    assert e5["boundary_work"] == 100.0
    assert e5["strain_energy"] == 60.0
    assert "dashpot_energy" not in e5

    def fake_exec_7(cmd, timeout_sec):
        return 0, "EXTRACT_ENERGY_JSON=444.67,324.83,50.0,0.12,30.0,124.79,15.5\n", "", False

    r7 = extract_sav_isolated([sav], tmp_path / "out7", runner=fake_exec_7, extract_profile="energy")
    e7 = r7["items"][0]["energies"]
    assert e7["boundary_work"] == 444.67
    assert e7["strain_pb"] == 124.79
    assert math.isclose(e7["strain_linear"], 200.04, rel_tol=1e-9)
    assert e7["dashpot_energy"] == 15.5
    assert e7["ekin_estrain_ratio"] is not None and e7["ekin_estrain_ratio"] < 0.01


def test_s2_energy_budget_with_dashpot_and_closed_loop_dissipation() -> None:
    b0 = compute_energy_budget(w_boundary=100.0, e_strain=60.0, e_slip=10.0, e_kinetic=0.1, e_damp=5.0)
    assert b0["E_dashpot"] == 0.0
    assert math.isclose(b0["E_break"], 24.9, abs_tol=1e-9)

    b7 = compute_energy_budget(
        w_boundary=100.0, e_strain=60.0, e_slip=10.0, e_kinetic=0.1, e_damp=5.0, e_dashpot=12.4
    )
    assert b7["E_dashpot"] == 12.4
    assert math.isclose(b7["E_break"], 12.5, abs_tol=1e-9)
    assert math.isclose(b7["fractions_pct"]["E_dashpot"], 12.4, abs_tol=1e-9)

    # Same-stress-level closed loop (Yu2026 Fig.24 L1 style)
    s0 = {
        "boundary_work": 10.0, "strain_linear": 4.0, "strain_pb": 2.0,
        "kinetic_energy": 0.01, "slip_energy": 1.0, "damp_energy": 0.5, "dashpot_energy": 0.2,
    }
    s1 = {
        "boundary_work": 50.0, "strain_linear": 24.0, "strain_pb": 12.0,
        "kinetic_energy": 0.01, "slip_energy": 3.0, "damp_energy": 1.0, "dashpot_energy": 0.5,
    }
    res = compute_closed_loop_dissipation_rate(s0, s1, level_label="L1")
    assert res["ok"] is True
    assert math.isclose(res["delta_boundary_work_J"], 40.0)
    assert math.isclose(res["delta_dissipation_residual_J"], 10.0)
    assert math.isclose(res["dissipation_rate_pct"], 25.0)
    assert res["explicit_channels_complete"] is True
    assert math.isclose(res["delta_dissipation_explicit_J"], 2.8)
    assert math.isclose(res["unallocated_residual_J"], 7.2)

    bad = compute_closed_loop_dissipation_rate({"boundary_work": float("nan")}, s1)
    assert bad["ok"] is False and bad["reason"] == "NON_FINITE_ENERGY"


def test_s3_closeout_gate_pass_and_fail_closed_blockers() -> None:
    good = {
        "pre_load_audit": {"reseat_diff": 0},
        "quasi_static": {"max_ek_over_es_pct": 0.149},
        "energy_7ch": {
            "boundary_work": 444.67, "strain_linear": 200.04, "strain_pb": 124.79,
            "slip_energy": 50.0, "dashpot_energy": 15.0, "damp_energy": 20.0, "kinetic_energy": 0.12,
        },
        "balance_check": {
            "peak_mpa_csv": 25.096, "peak_mpa_summary": 25.096,
            "Nf_csv_end": 1824, "Nf_cracks_len": 1824, "pair_sum": 1824,
        },
    }
    out = evaluate_yu2026_physics_closeout(good)
    assert out["ok"] is True and out["blockers"] == []

    bad = {
        "pre_load_audit": {"reseat_diff": 3},
        "quasi_static": {"max_ek_over_es_pct": 1.45},
        "energy_7ch": {"boundary_work": 100.0, "strain_linear": 50.0},
        "balance_check": {"peak_mpa_csv": 25.0, "peak_mpa_summary": 26.2, "Nf_csv_end": 100, "Nf_cracks_len": 98},
    }
    out_bad = evaluate_yu2026_physics_closeout(bad)
    assert out_bad["ok"] is False
    joined = " | ".join(out_bad["blockers"])
    assert "RESEAT_CRACK_DRIFT" in joined
    assert "QUASI_STATIC_VIOLATION" in joined
    assert "ENERGY_7CH_MISSING_CHANNELS" in joined
    assert "BALANCE_PEAK_MISMATCH" in joined
    assert "BALANCE_NF_MISMATCH" in joined


def test_s3_journal_palette_and_lognorm_spec() -> None:
    assert PAL_JOURNAL["navy"] == "#1B3B6F"
    assert JOURNAL_FIGURE_RC["figure.facecolor"] == "#FFFFFF"

    # Yu2026 Fig.21 span: 0.22 Pa .. 3.77e7 Pa (~8.23 decades -> LogNorm)
    spec_log = build_lognorm_field_spec([0.22, 1.5e4, 2.5e6, 3.77e7])
    assert spec_log["ok"] is True
    assert spec_log["scale"] == "log"
    assert spec_log["norm"] == "LogNorm"
    assert spec_log["decades"] > 8.0
    assert spec_log["draw_order"] == "descending_value_weak_on_top"

    spec_lin = build_lognorm_field_spec([10.0, 25.0, 80.0])
    assert spec_lin["ok"] is True and spec_lin["scale"] == "linear"

    assert build_lognorm_field_spec([0.0, -5.0, float("nan")])["ok"] is False
