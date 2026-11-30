"""Red->Green regression tests for M1 (title-swapped body clone guard) & M2 (schema fallbacks)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from itasca_geolab.closeout.audit_gallery_template import AUDIT_GALLERY_CSS
from itasca_geolab.closeout.assertions import closeout_own_case
from itasca_geolab.monitor.energy_budget import summarize_energy_suite
from itasca_geolab.plot.par01_adapter import assert_no_duplicate_sha256_outputs
from itasca_geolab.plot.std01_adapter import render_flow01_from_extract


def _make_chart(path: Path, title_text: str, accent: tuple[int, int, int]) -> None:
    im = Image.new("RGB", (900, 660), (255, 255, 255))
    dr = ImageDraw.Draw(im)
    dr.text((40, 18), title_text, fill=(0, 0, 0))
    dr.rectangle([90, 160, 810, 580], fill=(241, 245, 249), outline=(30, 41, 59), width=4)
    dr.line([(120, 540), (450, 260), (780, 380)], fill=accent, width=10)
    im.save(path)


def test_m1_blocks_title_swapped_clones_and_allows_distinct_bodies(tmp_path: Path) -> None:
    p1 = tmp_path / "Fig8.png"
    p2 = tmp_path / "Fig10.png"
    p3 = tmp_path / "Fig12.png"
    _make_chart(p1, "Title A: Siliceous Sandstone", (37, 99, 235))
    _make_chart(p2, "Title B: Dual Phase Cement", (37, 99, 235))
    # Distinct body line geometry
    im3 = Image.new("RGB", (900, 660), (255, 255, 255))
    dr3 = ImageDraw.Draw(im3)
    dr3.text((40, 18), "Title C: Distinct Curve", (0, 0, 0))
    dr3.rectangle([90, 160, 810, 580], fill=(254, 242, 242), outline=(30, 41, 59), width=4)
    dr3.line([(120, 200), (420, 520), (780, 190)], fill=(220, 38, 38), width=10)
    im3.save(p3)

    assert hashlib.sha256(p1.read_bytes()).hexdigest() != hashlib.sha256(p2.read_bytes()).hexdigest()
    chk_dup = assert_no_duplicate_sha256_outputs([p1, p2], raise_on_duplicate=False)
    assert chk_dup["ok"] is False and any(k.startswith(("body_clone:", "visual_clone:")) for k in chk_dup["duplicates"])

    chk_ok = assert_no_duplicate_sha256_outputs([p1, p3], raise_on_duplicate=False)
    assert chk_ok["ok"] is True


def test_m2_energy_aliases_and_closeout_stem_keys(tmp_path: Path) -> None:
    suite = summarize_energy_suite([{
        "case_label": "Dry",
        "energy_boundary": 8.0,
        "energy_strain": 5.0,
        "energy_slip": 1.2,
        "energy_break": 0.8,
        "energy_kinetic": 0.01,
        "energy_damp": 0.5,
        "energy_dashpot": 0.49,
    }])
    assert suite["n_cases"] == 1
    assert suite["items"][0]["W_b"] == 8.0
    assert suite["items"][0]["E_strain"] == 5.0
    assert suite["items"][0]["quasi_static_ok"] is True

    raw_pfc = summarize_energy_suite([{
        "case_label": "Dry_raw",
        "energy_boundary": 8.38121,
        "energy_strain": 2.668921,
        "energy_pbstrain": 2.740545,
        "energy_slip": 0.5287652,
        "energy_kinetic": 0.1240905,
        "energy_damp": 0.3781403,
        "energy_dashpot": 0.5224385,
    }])["items"][0]
    assert abs(raw_pfc["E_strain"] - 5.409466) < 1e-6
    assert raw_pfc["closure_error_pct"] == 0.0

    # closeout_own_case should match render-review keys without .png extension
    cdir = tmp_path / "SMOKE_STEM_KEY"
    (cdir / "outputs" / "plots").mkdir(parents=True)
    (cdir / "evidence").mkdir(parents=True)
    png_p = cdir / "outputs" / "plots" / "REPRO-L1-01.png"
    _make_chart(png_p, "Genuine Render", (16, 185, 129))
    png_p.with_suffix(".p3prj").write_text("<Project/>", encoding="utf-8")
    sha = hashlib.sha256(png_p.read_bytes()).hexdigest()
    (cdir / "outputs" / "results_summary.json").write_text(
        json.dumps({"case_id": cdir.name, "peak_sigma_t_mpa": 6.62}), encoding="utf-8"
    )
    (cdir / "evidence" / "autoloop-closeout.json").write_text(
        json.dumps({"accepted": True, "verdict": "PASS"}), encoding="utf-8"
    )
    (cdir / "evidence" / "render-review.json").write_text(
        json.dumps({"user_figures": {"REPRO-L1-01": {"status": "PASS", "sha256": sha}}}), encoding="utf-8"
    )
    res = closeout_own_case(cdir, require_render_review=True)
    assert res["accepted"] is True


def test_m2_pfc_render_preset_rad_fallback_and_flow01_dynamic_halt(tmp_path: Path) -> None:
    from geolab_v2.pfc_render_presets import build_pfc_extract_replay_3c_2curve_code

    code = build_pfc_extract_replay_3c_2curve_code(str(tmp_path / "ext"), str(tmp_path / "out.png"))
    assert 'npz["radius"] if "radius" in npz.files else npz["rad"]' in code
    assert 'r.get("radius") or r.get("rad")' in code

    cdir = tmp_path / "SMOKE_HALT"
    sub = cdir / "outputs" / "extract" / "Dry"
    sub.mkdir(parents=True)
    (cdir / "outputs" / "results_summary.json").write_text(
        json.dumps({"case_id": cdir.name, "geometry": {"post_peak_halt_ratio": 0.70}}), encoding="utf-8"
    )
    (sub / "metrics.json").write_text(json.dumps({"peak_sigma_t_mpa": 6.62, "post_peak_halt_ratio": 0.70}), encoding="utf-8")
    out_png = cdir / "outputs" / "plots" / "FLOW-01.png"
    assert render_flow01_from_extract(cdir, out_png, conds=[("Dry", sub, {})]) == out_png
    assert out_png.is_file() and out_png.stat().st_size > 10_000
    assert "table-layout: fixed" in AUDIT_GALLERY_CSS


def test_m2_wave_m1_infers_n_balls_from_npz(tmp_path: Path) -> None:
    from itasca_geolab.monitor.wave_m1_runner import run_wave_m1_analysis

    ext = tmp_path / "extract" / "Dry"
    ext.mkdir(parents=True)
    np.savez(ext / "balls_endstate.npz", pos=np.zeros((12, 3), dtype=float), radius=np.ones(12), u_mag=np.zeros(12), coord=np.full(12, 9.0))
    (ext / "cracks_dfn.csv").write_text("x,y,z,nx,ny,nz,dip,ddir,radius,opening,slip,mode,age\n", encoding="utf-8")
    (ext / "energies.json").write_text(json.dumps({"boundary_work": 1.0, "strain_energy": 0.9, "slip_energy": 0.05, "kinetic_energy": 0.001}), encoding="utf-8")
    (ext / "wave_m1_manifest.json").write_text(json.dumps({"n_balls_c0": 0, "step": 100}), encoding="utf-8")

    res = run_wave_m1_analysis(ext, modules=("ae", "energy"), render_plots=False, require_native_3c=False)
    assert res["ok"] is True
    assert res["monitor_snapshot"]["channels"]["n_balls"] == 12
