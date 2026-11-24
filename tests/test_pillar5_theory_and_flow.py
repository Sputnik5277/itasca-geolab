"""Red->Green tests for Pillar 5: theory_oracle, workflow-DAG preflight gate, and FLOW-01/02 renderers + FTS5."""
from __future__ import annotations

from pathlib import Path

from itasca_personal.bricks.theory_oracle import check_phase_plan_requirements
from itasca_personal.bricks.fts_adapter import sync_parity_bricks_to_fts
from itasca_personal.bricks.theory_oracle import (
    ding2026_imbibition_props,
    export_oracle_pfc9_tab,
    fang2026_triaxial_damage,
    hondros_brazilian_bts,
    newman_2d_3d_diffusion,
    xrd_4x4_cohesion_mean,
)
from itasca_personal.knowledge import fts_store
from itasca_personal.plot.flow_archetypes import render_flow01_coupling_loop, render_flow02_calibration_loop


def test_theory_oracles_and_pfc9_tab_export(tmp_path: Path) -> None:
    nm = newman_2d_3d_diffusion(diffusivity_2d=2.5e-8, hours=[0.0, 1.0, 10.0])
    assert 2.30 < nm["geom_ratio"] < 2.38
    assert 1.55 < nm["points"][1][1] < 1.68
    tab = export_oracle_pfc9_tab(tmp_path / "newman.tab", nm["points"], table_name="NM2D")
    assert tab.is_file() and tab.read_text(encoding="utf-8").splitlines()[1] == "3 0.0"

    assert 30.0 < xrd_4x4_cohesion_mean(sw_frac=0.0) < 30.6
    assert 16.0 < xrd_4x4_cohesion_mean(sw_frac=1.0) < 17.0

    d_dry = ding2026_imbibition_props(0.0)
    d_wet = ding2026_imbibition_props(77.0)
    assert d_dry["e_gpa"] > 10.0 and d_wet["e_gpa"] < 6.3
    assert d_dry["sigma3_est_mpa"] < -54.0 and d_wet["sigma3_est_mpa"] > -36.0

    assert abs(hondros_brazilian_bts(peak_load_n=10000.0, diameter_m=0.05, thickness_m=0.025) - 5.093) < 0.01

    fg = fang2026_triaxial_damage(
        strains=[0.0, 0.001, 0.004, 0.008],
        e0_mpa=1500.0, e_p_mpa=8000.0, eps_cc=0.0015, a_gumbel=0.0006, b_gumbel=0.0003,
        s_wri=0.25, p_weibull=0.007, k_weibull=2.5,
    )
    assert len(fg) == 4 and fg[2][1] > fg[1][1]


def test_workflow_dag_phase_plan_gate_red_then_green() -> None:
    bad_monotonic = "model new\nwall attribute velocity-z -0.02\nmodel solve cycles 5000\n"
    r_red = check_phase_plan_requirements(bad_monotonic, ["CYCLIC_LOAD", "ENERGY_ON"])
    assert r_red["ok"] is False and {m["phase"] for m in r_red["missing"]} == {"CYCLIC_LOAD", "ENERGY_ON"}

    good_cyclic = "model energy mechanical on\n# Level 1 load up then unload to 5 MPa floor\nstage_peak = 0.0\n"
    r_green = check_phase_plan_requirements(good_cyclic, ["CYCLIC_LOAD", "ENERGY_ON"])
    assert r_green["ok"] is True and r_green["missing"] == []


def test_flow01_flow02_render_and_fts5_searchable(tmp_path: Path) -> None:
    f1 = tmp_path / "flow01.png"
    r1 = render_flow01_coupling_loop(
        title="FLOW-01 Test",
        init_blocks=[{"title": "DEM Init", "body": "Assign minerals"}, {"title": "FVM Init", "body": "Grid + D"}],
        loop_condition="Time t < T?",
        loop_steps=[
            {"title": "FVM PDE", "body": "dw/dt = div(D grad w)"},
            {"title": "Map to DEM", "body": "w_c = (w1+w2)/2"},
            {"title": "Soften", "body": "pb_coh, pb_ten *= exp(-K*w)"},
            {"title": "Equil", "body": "Local mechanical solve"},
        ],
        loop_update_label="t = t + dt",
        exit_blocks=[{"title": "Pre-damaged", "body": "Save state"}, {"title": "Cyclic Load"}, {"title": "End"}],
        out_png=f1,
    )
    assert r1["ok"] and f1.is_file() and f1.stat().st_size > 20_000

    f2 = tmp_path / "flow02.png"
    r2 = render_flow02_calibration_loop(
        title="FLOW-02 Test",
        stages=[
            {"title": "BTS Stage", "body": "Lock pb_ten(Sr)"},
            {"title": "UCS Stage", "body": "Fix pb_ten, calibrate pb_coh(Sr)"},
        ],
        convergence_question="Err <= 5%?",
        feedback_label="Update params",
        validation_stage={"title": "Blind Validation", "body": "Predict H30/H40"},
        out_png=f2,
    )
    assert r2["ok"] and f2.is_file() and f2.stat().st_size > 20_000

    pb_root = tmp_path / "pb"
    pb_root.mkdir()
    db = tmp_path / "flow_fts.sqlite3"
    sync_parity_bricks_to_fts(db_path=db, parity_bricks_root=pb_root)
    assert fts_store.search_fts("FLOW-01 coupling_loop", db_path=db)[0]["id"] == "FLOW-01"
    assert fts_store.search_fts("FLOW-02 calibration_loop", db_path=db)[0]["id"] == "FLOW-02"
