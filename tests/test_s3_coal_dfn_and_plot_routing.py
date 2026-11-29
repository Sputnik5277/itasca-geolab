"""Red->Green regression tests for Unit A (S3 coal cleat DFN + SJ moisture coupling)
and Unit B (plot_execute extract-driven archetype adapters + PUB-01 legend auto-crop + 3D cleat highlight).
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from geolab_v2.case_bridge import build_v2_preset_render_code
from itasca_geolab.code.rea151_linter import find_rea151_violations
from itasca_geolab.code.s3_plugins import (
    S3_PLUGIN_REGISTRY,
    get_s3_plugin,
    resolve_and_validate_s3_plugins,
)
from itasca_geolab.code.slot_compiler import compile_five_slot_script
from itasca_geolab.plot.plot_plan_executor import execute_plot_plan


def _write_synthetic_extract(case_dir: Path) -> Path:
    """Create minimal realistic outputs/extract/ layout mirroring CMP_V03b_Han2022_v2."""
    ext = case_dir / "outputs" / "extract"
    conds = {}
    for idx, (cid, omega, sr, sig_pk, cr_tot) in enumerate([
        ("A1", 0.0, 0.0, 1.25, 120),
        ("A3", 4.5, 50.0, 0.92, 95),
        ("A5", 9.0, 100.0, 0.61, 70),
    ]):
        cdir = ext / cid
        cdir.mkdir(parents=True, exist_ok=True)

        # stress_strain_table.csv
        with (cdir / "stress_strain_table.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["step", "axial_force_n", "axial_stress_mpa", "axial_strain", "crack_total", "crack_tension", "crack_shear"])
            for k in range(1, 25):
                frac = k / 24.0
                eps = 0.008 * frac
                sig = sig_pk * np.sin(min(1.0, frac * 1.15) * np.pi / 2.0)
                ct = int(cr_tot * (frac ** 2))
                w.writerow([4500 + k * 100, sig * 1963.5, round(float(sig), 5), round(eps, 6), ct, int(ct * 0.9), ct - int(ct * 0.9)])

        # probe_energy_budget.csv (PFC history export whitespace format)
        with (cdir / "probe_energy_budget.csv").open("w", encoding="utf-8") as f:
            f.write("            Step mechanical... mechanical... mechanical... mechanical... mechanical...\n")
            f.write("   ------------- ------------- ------------- ------------- ------------- -------------\n")
            for k in range(1, 25):
                frac = k / 24.0
                e_str = 0.08 * frac
                e_slp = 0.05 * (frac ** 2)
                e_kin = 0.002 * (frac ** 3)
                e_pb = 0.04 * frac
                e_dp = 0.02 * (frac ** 1.5)
                f.write(f"   {4500 + k * 100:13.6e} {e_str:13.6e} {e_slp:13.6e} {e_kin:13.6e} {e_pb:13.6e} {e_dp:13.6e}\n")

        # energies.json
        (cdir / "energies.json").write_text(
            json.dumps({
                "boundary_work": 0.35 - 0.05 * idx,
                "strain_energy": 0.11 - 0.01 * idx,
                "strain_linear": 0.07 - 0.005 * idx,
                "strain_pb": 0.04 - 0.005 * idx,
                "slip_energy": 0.06,
                "dashpot_energy": 0.03,
                "kinetic_energy": 0.002,
            }),
            encoding="utf-8",
        )

        # ae_events.csv (need >= 100 events for rolling b-value window)
        rng = np.random.default_rng(100 + idx)
        with (cdir / "ae_events.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["event_id", "n_cracks", "tension_cracks", "shear_cracks", "dominant_type", "x", "y", "z", "age_s", "tau_mean", "duration_s", "m0", "mw", "r_val"])
            for eid in range(110):
                tau = eid / 109.0
                ang = rng.uniform(0, 2 * np.pi)
                rad = rng.uniform(0, 0.022)
                x = float(rad * np.cos(ang))
                z = float(rad * np.sin(ang))
                y = float(rng.uniform(-0.011, 0.011))
                m0 = float(10 ** rng.uniform(-1.5, 1.5))
                mw = float((2.0 / 3.0) * np.log10(max(m0, 1e-12)) - 6.0)
                w.writerow([eid, 2, 2 if eid % 5 else 0, 0 if eid % 5 else 2, "tension" if eid % 5 else "shear", x, y, z, 0.001 + 0.01 * tau, tau, 1e-4, m0, mw, 70.0 if eid % 5 else -30.0])

        # cracks_dfn.csv
        with (cdir / "cracks_dfn.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["x", "y", "z", "nx", "ny", "nz", "dip", "ddir", "radius", "opening", "slip", "mode", "age", "dfn_name"])
            for k in range(120):
                ang = rng.uniform(0, 2 * np.pi)
                rad = rng.uniform(0, 0.023)
                w.writerow([
                    float(rad * np.cos(ang)),
                    float(rng.uniform(-0.011, 0.011)),
                    float(rad * np.sin(ang)),
                    0.8, 0.2, 0.5, 60.0, 90.0, 0.0008,
                    float(rng.uniform(1e-6, 5e-5)),
                    float(rng.uniform(1e-6, 4e-5)),
                    "tension" if k % 4 else "shear",
                    0.001 * k,
                    "microcrack",
                ])

        conds[cid] = {
            "omega_pct": omega,
            "sr_pct": sr,
            "peak_sigma_t_mpa": sig_pk,
            "crack_total": cr_tot,
            "extract_dir": str(cdir),
        }

    (ext / "extract_manifest.json").write_text(
        json.dumps({"schema_version": "1.0", "case_id": case_dir.name, "study_preset": "brazilian_fracture_indentation", "conditions": conds}),
        encoding="utf-8",
    )
    return ext


def _make_legend_panel_png(path: Path, *, with_left_legend: bool) -> None:
    """Create synthetic 1200x800 panel mimicking PFC GUI output (with or without left 26% legend block)."""
    im = Image.new("RGB", (1200, 800), (255, 255, 255))
    dr = ImageDraw.Draw(im)
    if with_left_legend:
        # Sparse text/legend in left 0..25%
        dr.rectangle([20, 40, 240, 70], fill=(30, 30, 30))
        dr.rectangle([30, 120, 70, 140], fill=(220, 30, 30))
        dr.rectangle([30, 160, 70, 180], fill=(30, 70, 220))
        # Specimen disc in right region (x=520..980)
        dr.ellipse([520, 170, 980, 630], fill=(225, 200, 160), outline=(80, 50, 20), width=4)
        dr.line([750, 180, 750, 620], fill=(210, 20, 20), width=6)
    else:
        # Frameless centered disc
        dr.ellipse([360, 160, 840, 640], fill=(225, 200, 160), outline=(80, 50, 20), width=4)
        dr.line([600, 170, 600, 630], fill=(210, 20, 20), width=6)
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path)


# ---------------------------------------------------------------------------
# Unit A tests: S3 coal cleat DFN + smoothjoint force zeroing + moisture coupling
# ---------------------------------------------------------------------------

def test_unit_a_coal_cleat_dfn_registered_and_compiles_cleanly():
    assert ("plugin_coal_cleat_dfn", "pfc3d") in S3_PLUGIN_REGISTRY
    assert ("plugin_coal_cleat_dfn", "flac3d") in S3_PLUGIN_REGISTRY

    spec = get_s3_plugin("plugin_coal_cleat_dfn", "pfc3d")
    assert spec.sub_phase == 20
    assert spec.group_slot == "s3_coal_cleat"
    assert "bedding_dfn" in spec.dfn_names
    assert "face_cleat" in spec.dfn_names
    assert "butt_cleat" in spec.dfn_names

    ordered = resolve_and_validate_s3_plugins(
        "pfc3d", ["plugin_moisture_weakening", "plugin_coal_cleat_dfn"]
    )
    assert [sp.plugin_id for sp in ordered] == ["plugin_coal_cleat_dfn", "plugin_moisture_weakening"]

    res = compile_five_slot_script(
        engine="pfc3d",
        loading_mode="bts",
        s3_plugins=("plugin_coal_cleat_dfn", "plugin_moisture_weakening"),
        params={"sr_pct": 80.0, "sj_alpha_t": 1.6, "sj_alpha_c": 1.2, "sj_alpha_k": 0.8},
    )
    script = res["script_text"]
    assert "bedding_dfn" in script
    assert "face_cleat" in script
    assert "butt_cleat" in script
    assert "fracture contact-model model 'smoothjoint' install" in script
    assert "lin_force (0,0,0)" in script
    assert "force-contact multiply 0.0" in script

    # Must pass REA-151 80-rule static linter with zero violations
    violations = find_rea151_violations(script, filename="coal_cleat_bts.p3dat")
    assert violations == [], f"Unexpected REA-151 violations: {violations}"


def test_unit_a_moisture_weakening_couples_smoothjoint_and_preserves_backward_compat():
    moist = get_s3_plugin("plugin_moisture_weakening", "pfc3d")
    for k in ("sj_alpha_t", "sj_alpha_c", "sj_alpha_k"):
        assert k in moist.default_params
        assert moist.default_params[k] == 0.0

    body = "\n".join(moist.lines)
    # Bug fix: must NOT blindly skip bedding/cleat smoothjoint via `!= 'bedding_plane'`
    assert "contact.group(cp, 's3_bedding') != 'bedding_plane'" not in body
    assert "contact.model(cp) == 'smoothjoint'" in body
    assert "contact.prop(cp, 'sj_ten')" in body
    assert "contact.prop(cp, 'sj_coh')" in body
    assert "contact.prop(cp, 'sj_kn')" in body
    assert "contact.prop(cp, 'sj_ks')" in body

    # plugin_bedding_dip should also clear residual linear forces after smoothjoint assignment
    bed = get_s3_plugin("plugin_bedding_dip", "pfc3d")
    bed_body = "\n".join(bed.lines)
    assert "lin_force (0,0,0)" in bed_body


# ---------------------------------------------------------------------------
# Unit B tests: plot_execute extract adapters + PUB-01 auto-crop + 3D cleat highlight
# ---------------------------------------------------------------------------

def test_unit_b_plot_execute_auto_renders_archetypes_from_extract(tmp_path: Path):
    _write_synthetic_extract(tmp_path)
    plot_plan = {
        "case_id": "SMOKE_UNIT_B",
        "figures": [
            {"figure_id": "FIG-TPL05", "template_id": "TPL-05", "engine": "matplotlib", "title": "Crack Evolution"},
            {"figure_id": "FIG-TPL06", "template_id": "TPL-06", "engine": "matplotlib", "title": "Energy Budget"},
            {"figure_id": "FIG-MON01", "template_id": "MON-01", "engine": "matplotlib", "title": "AE Diagnostics"},
            {"figure_id": "FIG-MON01-3D", "template_id": "MON-01-3D", "engine": "matplotlib", "title": "3D AE Bubbles"},
            {"figure_id": "FIG-MON04", "template_id": "MON-04", "engine": "matplotlib", "title": "Crack Aperture KDE"},
        ],
    }
    res = execute_plot_plan(tmp_path, plot_plan=plot_plan, dry_run=False, write_receipt=True)
    assert res["rendered_count"] == 5, f"Expected 5 auto-rendered figures, got {res}"
    assert res["missing_count"] == 0
    for rec in res["receipts"]:
        assert rec["status"] == "rendered"
        assert Path(rec["png_path"]).is_file()
        assert Path(rec["png_path"]).stat().st_size > 10_000


def test_unit_b_pub01_prefers_frameless_and_crops_left_legend_whitespace(tmp_path: Path):
    from itasca_geolab.plot.plot_archetype_adapters import crop_pfc_legend_whitespace

    p_leg = tmp_path / "outputs" / "plots" / "a1_cracks_red_blue_2400x1600.png"
    p_frm = tmp_path / "outputs" / "plots" / "a1_cracks_frameless_2400x1600.png"
    _make_legend_panel_png(p_leg, with_left_legend=True)
    _make_legend_panel_png(p_frm, with_left_legend=False)

    cropped_p = crop_pfc_legend_whitespace(p_leg, out_dir=tmp_path / "cropped")
    assert cropped_p.is_file()
    im_orig = Image.open(p_leg)
    im_crop = Image.open(cropped_p)
    # Cropping left legend + whitespace must substantially narrow width relative to 1200px original
    assert im_crop.width < int(im_orig.width * 0.65)

    # Also test PUB-01 execution via execute_plot_plan auto-selecting frameless / cropping red_blue
    p_leg2 = tmp_path / "outputs" / "plots" / "a3_cracks_red_blue_2400x1600.png"
    p_disp1 = tmp_path / "outputs" / "plots" / "a1_disp.png"
    p_disp2 = tmp_path / "outputs" / "plots" / "a3_disp.png"
    _make_legend_panel_png(p_leg2, with_left_legend=True)
    _make_legend_panel_png(p_disp1, with_left_legend=False)
    _make_legend_panel_png(p_disp2, with_left_legend=False)

    res = execute_plot_plan(
        tmp_path,
        plot_plan={"case_id": "SMOKE_PUB01", "figures": [{"figure_id": "FIG-PUB01", "template_id": "PUB-01", "engine": "matplotlib", "title": "Dual Row"}]},
        panel_specs={
            "FIG-PUB01": {
                "top_cells": [{"path": str(p_disp1), "label": "A1"}, {"path": str(p_disp2), "label": "A3"}],
                "bottom_cells": [{"path": str(p_leg), "label": "A1"}, {"path": str(p_leg2), "label": "A3"}],
                "output_name": "pub01_test.png",
            }
        },
        dry_run=False,
        write_receipt=False,
    )
    assert res["rendered_count"] == 1
    assert Path(res["receipts"][0]["png_path"]).is_file()


def test_unit_b_case_bridge_preserves_cleat_dfn_group_highlights():
    for preset in ("pfc_cracks_red_blue", "pfc_cracks_frameless"):
        py_src = build_v2_preset_render_code(
            "pfc3d",
            preset,
            r"D:\tmp\dummy.p3sav",
            r"D:\tmp\dummy.png",
            "Coal Cleat Cracks",
        )
        assert "label 'tension' active on color 'red'" in py_src
        assert "label 'shear' active on color 'blue'" in py_src
        for grp in ("bedding", "face_cleat", "butt_cleat"):
            assert f"label '{grp}'" in py_src
            assert f"label 'Default={grp}'" in py_src


def test_module_size_hard_gate_under_500_lines():
    root = Path(__file__).resolve().parents[1]
    for rel in (
        "src/itasca_geolab/code/s3_coal_dfn_plugins.py",
        "src/itasca_geolab/code/s3_plugins.py",
        "src/itasca_geolab/plot/plot_archetype_adapters.py",
        "src/itasca_geolab/plot/plot_plan_executor.py",
    ):
        p = root / rel
        assert p.is_file(), f"Missing expected module {rel}"
        n_lines = len(p.read_text(encoding="utf-8").splitlines())
        assert n_lines <= 500, f"{rel} has {n_lines} lines (>500L hard gate)"
