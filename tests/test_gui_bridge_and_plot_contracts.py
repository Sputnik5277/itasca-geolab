"""Red->Green property & contract tests for GUI bridge, 3+7 adapters, M0 scaling, and paper_fig_spec (Track C)."""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import pytest


def test_plot_render_bridge_scans_local_sav_and_never_silently_skips(tmp_path: Path):
    from geolab_v2.plot_render_bridge import run_plot_execute_stage

    cdir = tmp_path / "CMP_TEST_GUI"
    (cdir / "outputs" / "sim" / "Dry_w000").mkdir(parents=True)
    (cdir / "outputs" / "sim" / "Saturated_w204").mkdir(parents=True)
    sav1 = cdir / "outputs" / "sim" / "Dry_w000" / "final.p3sav"
    sav2 = cdir / "outputs" / "sim" / "Saturated_w204" / "final.p3sav"
    sav1.write_bytes(b"FAKE_PFC3D_SAV_DRY")
    sav2.write_bytes(b"FAKE_PFC3D_SAV_SAT")
    (cdir / "outputs" / "v2_manifest.json").write_text(
        json.dumps({"runs": [{"product": "pfc3d", "status": "SUCCEEDED", "cas_hashes": {}}]}),
        encoding="utf-8",
    )
    plan = {
        "schema_version": "plot_plan.v1",
        "case_id": "CMP_TEST_GUI",
        "figures": [
            {"figure_id": "OPT-PUB-01", "template_id": "PUB-01", "slot_kind": "A", "engine": "itasca_gui", "observable": "displacement and cracks"},
        ],
    }

    submitted = []

    class _FakeCAS:
        def put_file(self, p: Path, ext: str):
            return f"sha_{p.parent.name}"

    class _FakeSup:
        cas = _FakeCAS()
        runtime_dir = tmp_path / "rt"
        def submit_job(self, **kw):
            submitted.append(kw)
            return {"admitted": True, "job_id": f"jid_{len(submitted)}", "status": "QUEUED"}

    res = run_plot_execute_stage(
        sup=_FakeSup(), cdir=cdir, cid="CMP_TEST_GUI", eff_trace="tr1",
        params={"plot_plan": plan, "chain_gui_renders": True}, write_outputs=True,
    )
    assert len(submitted) >= 2, f"Expected multi-condition GUI dispatch, got {submitted}"
    assert len(res["chained_gui_renders"]) >= 2

    # Now test missing .sav -> MUST NOT silently continue; must report explicit error & RSI signal
    cdir_empty = tmp_path / "CMP_TEST_NO_SAV"
    (cdir_empty / "outputs").mkdir(parents=True)
    (cdir_empty / "outputs" / "v2_manifest.json").write_text(
        json.dumps({"runs": [{"product": "pfc3d", "status": "SUCCEEDED", "cas_hashes": {}}]}),
        encoding="utf-8",
    )
    res2 = run_plot_execute_stage(
        sup=_FakeSup(), cdir=cdir_empty, cid="CMP_TEST_NO_SAV", eff_trace="tr2",
        params={"plot_plan": plan, "chain_gui_renders": True}, write_outputs=True,
    )
    assert len(res2.get("gui_render_errors") or []) >= 1
    assert res2["gui_render_errors"][0]["status"] == "gui_render_blocked_missing_sav"


def test_plot_plan_executor_does_not_let_edt_hijack_itasca_gui_and_pub01_scans_gui_cells(tmp_path: Path):
    from PIL import Image
    from itasca_geolab.plot.plot_plan_executor import execute_plot_plan
    from itasca_geolab.plot.pub01_adapter import _collect_pub01_cells

    cdir = tmp_path / "case_gui"
    pdir = cdir / "outputs" / "plots"
    gdir = pdir / "gui_cells"
    gdir.mkdir(parents=True)

    # Without GUI cells, engine='itasca_gui' with template_id='STD-01' or 'PUB-01' must stay requires_gui_sidecar
    plan = {
        "schema_version": "plot_plan.v1",
        "case_id": "case_gui",
        "figures": [
            {"figure_id": "GUI-01", "template_id": "PUB-01", "slot_kind": "A", "engine": "itasca_gui"},
        ],
    }
    out = execute_plot_plan(cdir, plot_plan=plan, dry_run=False, write_receipt=False)
    assert out["receipts"][0]["status"] == "requires_gui_sidecar"

    # Put native PNGs inside gui_cells/ and confirm _collect_pub01_cells discovers them
    for name in ("Dry_disp_frameless.png", "Dry_cracks_frameless.png", "Sat_disp_frameless.png", "Sat_cracks_frameless.png"):
        Image.new("RGB", (64, 64), (100, 120, 140)).save(gdir / name)
    top_c, bot_c = _collect_pub01_cells(cdir, pdir, [("Dry", cdir, {}), ("Sat", cdir, {})], {}, False)
    assert len(top_c) == 2 and len(bot_c) == 2


@pytest.mark.parametrize("scale", [1e-13, 1e-10, 1e-6, 1e-2, 50.0])
def test_ae_3d_bubble_plot_never_clamps_small_m0_or_formats_zero(scale: float):
    from itasca_geolab.plot.ae_3d_bubble_plot import _normalize_events, format_m0_label

    evs = [
        {"x": 0.0, "y": 0.0, "z": 0.0, "m0": scale * 1.0, "tau_mean": 0.5, "n_cracks": 1},
        {"x": 0.01, "y": 0.0, "z": 0.01, "m0": scale * 50.0, "tau_mean": 0.99, "n_cracks": 3},
    ]
    ae = _normalize_events(evs, loading_mode="brazilian")
    assert ae["m0"][0] == pytest.approx(scale * 1.0, rel=1e-6)
    assert ae["m0"][1] == pytest.approx(scale * 50.0, rel=1e-6)
    assert ae["m0"][1] > ae["m0"][0] * 10.0
    lbl = format_m0_label(float(ae["m0"].max()))
    assert lbl != "0.0" and not lbl.startswith("0.0 ")


def test_mon01_discovers_postprocess_ae_and_tpl05_aligns_crack_total_and_paper_fig_contract(tmp_path: Path):
    from itasca_geolab.plot.plot_archetype_adapters import resolve_ae_events_csv
    from itasca_geolab.plot.paper_fig_contract import validate_paper_fig_spec

    cdir = tmp_path / "case_ae"
    ext_sub = cdir / "outputs" / "extract" / "Dry_w000"
    pp_sub = cdir / "outputs" / "postprocess" / "Dry_w000"
    ext_sub.mkdir(parents=True)
    pp_sub.mkdir(parents=True)
    ae_p = pp_sub / "ae_events.csv"
    ae_p.write_text("x,y,z,m0,tau_mean,n_cracks\n0,0,0,1e-10,0.5,1\n", encoding="utf-8")

    found = resolve_ae_events_csv(cdir, ext_sub, "Dry_w000")
    assert found == ae_p

    # Paper fig contract must reject 1-curve plot claiming to be 8-curve Fig.11
    bad = validate_paper_fig_spec(
        {"paper_fig_id": "Fig.11", "expected_curve_count": 8, "expected_subplots": 1},
        delivered={"curve_count": 1, "subplot_count": 1},
    )
    assert bad["ok"] is False
    assert any("curve_count" in v for v in bad["violations"])

    good = validate_paper_fig_spec(
        {"paper_fig_id": "Fig.13", "expected_curve_count": 3, "expected_subplots": 3},
        delivered={"curve_count": 3, "subplot_count": 3},
    )
    assert good["ok"] is True


@pytest.mark.parametrize(
    "geom,is_bts,expected_r,expected_h",
    [
        ({"diameter_m": 0.05, "thickness_m": 0.03}, True, 25.0, 30.0),
        ({"diameter_m": 0.05, "thickness_m": 0.025}, True, 25.0, 25.0),
        ({"diameter_m": 50.0, "thickness_m": 30.0}, True, 25.0, 30.0),
        ({}, True, 25.0, 25.0),
        ({}, False, 25.0, 100.0),
    ],
)
def test_resolve_specimen_geometry_mm_reads_real_case_dimensions_with_unit_guard(
    tmp_path: Path, geom: dict, is_bts: bool, expected_r: float, expected_h: float
):
    from itasca_geolab.plot.matrix_adapters import resolve_specimen_geometry_mm

    cdir = tmp_path / "case_geom"
    (cdir / "outputs").mkdir(parents=True)
    (cdir / "outputs" / "results_summary.json").write_text(
        json.dumps({"geometry": geom}), encoding="utf-8"
    )
    r_mm, h_mm = resolve_specimen_geometry_mm(cdir, is_bts=is_bts, spec={})
    assert r_mm == pytest.approx(expected_r, rel=1e-4)
    assert h_mm == pytest.approx(expected_h, rel=1e-4)


def test_ae_log_bounds_do_not_crush_1e13_events_into_bottom_blue_dots():
    from itasca_geolab.plot.matrix_adapters import compute_ae_log_m0_bounds

    # Empirical Zhu2025_v4 distribution: 95% of events are 1.3e-13..6.7e-13 + 1 outlier mainshock 4.6e-10
    m0s = [1.3e-13 + i * 2e-15 for i in range(300)] + [1.5e-12] * 10 + [4.6e-10]
    lo, hi = compute_ae_log_m0_bounds(m0s)
    assert lo < -12.5, f"log_min={lo} crushed 1e-13 events (old 1e-12 clamp regression!)"
    assert hi < -10.5, f"log_max={hi} let single outlier compress 95% of bubbles"
    vals = np.asarray(m0s, dtype=float)
    lv = np.clip((np.log10(np.maximum(vals, 1e-18)) - lo) / max(hi - lo, 1e-6), 0.0, 1.0)
    # Median must sit comfortably inside colormap, not pinned at 0.0!
    assert 0.15 <= float(np.median(lv)) <= 0.85, f"median normalized lv={np.median(lv):.3f} collapsed!"
