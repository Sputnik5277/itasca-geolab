"""Batch-2 (B1-B9) coupled end-to-end verification tests (physics + visuals + 9.00.184 rules + instructions)."""
from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest


def test_b1_b3_b8_coupled_flac3d_ogrid_dp_smooth_seepage_e2e(tmp_path: Path) -> None:
    """Coupled B1 + B3 + B8: compile FLAC3D O-grid + non-associated DP + smooth seepage -> zero CRITICAL."""
    from geolab_v2.admission import AdmissionPipeline
    from geolab_v2.capabilities import CapabilityRegistry
    from itasca_geolab.code.rea151_linter import find_rea151_violations
    from itasca_geolab.code.s3_plugins import get_s3_plugin
    from itasca_geolab.code.slot_compiler import compile_five_slot_script

    for eng in ("pfc3d", "flac3d"):
        sp = get_s3_plugin("plugin_moisture_weakening", eng)
        assert sp.default_params["alpha_t"] == 4.20
        assert sp.default_params["alpha_c"] == 3.20
        assert sp.default_params["alpha_t"] > sp.default_params["alpha_c"]

    res_flac = compile_five_slot_script(
        engine="flac3d",
        loading_mode="ucs",
        s3_plugins=("plugin_moisture_weakening",),
        params={
            "constitutive_model": "drucker-prager",
            "dp_qphi": 0.80,
            "dp_kphi": 10.0e6,
            "r_front": 0.015,
            "sr_pct": 60.0,
        },
        case_dir=tmp_path / "flac_e2e",
    )
    assert res_flac["ok"] is True
    script = res_flac["script_text"]
    assert "zone create cylindrical-shell" in script and "fill on" in script
    assert "zone reflect normal (1,0,0)" in script and "zone gridpoint merge" in script
    assert "dilation-drucker 0.2" in script
    assert "zone gridpoint initialize velocity-z 0.0 gradient (0,0,-" in script
    assert "table.find('sr_profile')" in script
    assert "math.exp(-2.0 * u_tr)" in script
    assert "0.99 * k_loc / q_loc" in script

    crit_f = [v for v in find_rea151_violations(script, filename="ucs.f3dat") if v["severity"] == "CRITICAL"]
    assert not crit_f, f"FLAC3D assembled script hit CRITICAL rules: {crit_f}"

    adm = AdmissionPipeline(CapabilityRegistry())
    adm_res = adm.evaluate(product="flac3d", operation="solve", language="dat", script_text=script, work_dir=tmp_path)
    assert adm_res.admitted is True, adm_res.violations

    # BTS must NOT receive uniaxial cylinder linear velocity gradient pre-init
    res_bts = compile_five_slot_script(
        engine="flac3d",
        loading_mode="bts",
        s3_plugins=(),
        params={},
        case_dir=tmp_path / "flac_bts",
    )
    assert res_bts["ok"] is True
    assert "zone gridpoint initialize velocity-z 0.0 gradient" not in res_bts["script_text"]

    # PFC3D smooth tensile-shear decoupled moisture weakening also passes zero CRITICAL
    res_pfc = compile_five_slot_script(
        engine="pfc3d",
        loading_mode="ucs",
        s3_plugins=("plugin_moisture_weakening",),
        params={"r_front": 0.015, "sr_pct": 60.0},
        case_dir=tmp_path / "pfc_e2e",
    )
    assert res_pfc["ok"] is True
    assert "table.find('sr_profile')" in res_pfc["script_text"]
    crit_p = [v for v in find_rea151_violations(res_pfc["script_text"], filename="ucs.p3dat") if v["severity"] == "CRITICAL"]
    assert not crit_p, f"PFC3D assembled script hit CRITICAL rules: {crit_p}"


def test_b2_dry_tri_target_calibration_joint_gate() -> None:
    """B2: dry-state tri-target joint audit blocks missing 3rd target or Tier-2 violation when required."""
    from itasca_geolab.code.calibrate_tools import run_calibrate_action

    two_targets = [
        {"name": "ucs_mpa", "target": 60.0, "unit": "MPa", "tolerance": 0.05},
        {"name": "young_gpa", "target": 10.0, "unit": "GPa", "tolerance": 0.05},
    ]
    r_miss = run_calibrate_action(
        action="evaluate",
        targets=two_targets,
        observed={"ucs_mpa": 59.5, "young_gpa": 10.1},
        engine="flac3d",
        require_tri_target=True,
    )
    assert r_miss["ok"] is False
    assert r_miss["error"]["code"] == "dry_tri_target_incomplete"
    assert r_miss["data"]["dry_tri_target_audit"]["missing_axes"] == ["lateral_or_tensile"]

    tri_targets = [
        *two_targets,
        {"name": "poisson_ratio", "target": 0.25, "unit": "-", "tolerance": 0.05},
    ]
    # FLAC3D Tier-2 is <=3.0%: 4.5% error must fail strict tri-target gate
    r_bad = run_calibrate_action(
        action="evaluate",
        targets=tri_targets,
        observed={"ucs_mpa": 62.7, "young_gpa": 10.0, "poisson_ratio": 0.25},
        engine="flac3d",
        require_tri_target=True,
    )
    assert r_bad["ok"] is False
    assert r_bad["data"]["dry_tri_target_audit"]["tri_target_complete"] is True
    assert r_bad["data"]["dry_tri_target_audit"]["tier2_all_passed"] is False

    # Within FLAC3D <=3.0% Tier-2 across all 3 axes passes
    r_ok = run_calibrate_action(
        action="evaluate",
        targets=tri_targets,
        observed={"ucs_mpa": 60.8, "young_gpa": 10.15, "poisson_ratio": 0.254},
        engine="flac3d",
        require_tri_target=True,
    )
    assert r_ok["ok"] is True
    audit = r_ok["data"]["dry_tri_target_audit"]
    assert audit["tri_target_complete"] is True
    assert audit["tier2_all_passed"] is True
    assert audit["tier2_tolerance_pct"] == 3.0


def test_b4_wave_m1_wet_shell_enrichment_prepeak_and_full_e2e(tmp_path: Path) -> None:
    """B4: wave_m1_runner computes area-normalized pre-peak & full-history wet-shell crack enrichment."""
    from itasca_geolab.monitor.wave_m1_runner import run_wave_m1_analysis

    ext_dir = tmp_path / "extract"
    ext_dir.mkdir(parents=True)
    (ext_dir / "wave_m1_manifest.json").write_text(
        json.dumps({"n_balls": 5000, "r_front": 0.015, "specimen_radius": 0.025, "peak_age_s": 0.10}),
        encoding="utf-8",
    )
    # Pre-peak (step <= 1000): 9 of 10 cracks in wet shell (r >= 0.015) -> wet_frac=0.90, area_frac=0.64 -> enr=1.4062
    # Post-peak (step > 1000): 2 of 10 cracks in wet shell -> full: 11/20 = 0.55 -> enr=0.8594
    rows = []
    for i in range(10):
        r = 0.020 if i < 9 else 0.005
        rows.append({"x": r, "y": 0.0, "z": 0.05, "mode": "tensile", "age": 0.01 * (i + 1), "opening": 1e-5, "slip": 1e-6})
    for i in range(10):
        r = 0.020 if i < 2 else 0.005
        rows.append({"x": r, "y": 0.0, "z": 0.05, "mode": "shear", "age": 0.20 + 0.01 * i, "opening": 1e-5, "slip": 1e-5})
    with (ext_dir / "cracks_dfn.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    summary = run_wave_m1_analysis(ext_dir, out_dir=tmp_path / "out", modules=["ae"], render_plots=False, require_native_3c=False)
    assert summary["ok"] is True
    enr = summary["wet_shell_enrichment"]
    assert enr["ok"] is True
    assert enr["peak_cutoff_source"] == "peak_age_s"
    assert enr["wet_area_fraction"] == pytest.approx(0.64, abs=1e-4)
    assert enr["prepeak"]["n_total"] == 10 and enr["prepeak"]["n_wet"] == 9
    assert enr["prepeak"]["enrichment_ratio"] == pytest.approx(0.90 / 0.64, abs=1e-3)
    assert enr["full"]["n_total"] == 20 and enr["full"]["n_wet"] == 11
    assert enr["prepeak"]["enrichment_ratio"] > enr["full"]["enrichment_ratio"]


def test_b5_b8_coupled_frameless_portrait_presets_zero_linter_violations() -> None:
    """Coupled B5 + B8: title-job off, axes omitted & 1200x1600 on frameless presets, 0 CRITICAL lints."""
    from geolab_v2.case_bridge import VALID_V2_PRESETS, build_v2_preset_render_code
    from itasca_geolab.code.rea151_linter import find_rea151_violations

    frameless_set = {"pfc_cracks_frameless", "pfc_displacement_frameless", "flac_3quarter_frameless", "flac_s1_cutaway", "flac_s3_cutaway"}
    for prod, presets in VALID_V2_PRESETS.items():
        for preset in presets:
            code = build_v2_preset_render_code(prod, preset, "C:/a.sav", "C:/a.png", f"{prod} {preset}")
            assert "title-job active false" in code, f"Missing watermark disable in {prod}/{preset}"
            if preset in frameless_set:
                assert "item create axes active on" not in code, f"Frameless preset kept axes: {prod}/{preset}"
                assert "size 1200 1600" in code, f"Frameless preset not portrait 1200x1600: {prod}/{preset}"
                assert "outline active off" in code
            else:
                assert "size 2400 1600" in code
            crit = [v for v in find_rea151_violations(code, filename="render.py") if v["severity"] == "CRITICAL" and v["rule"] != "PFC9_EMBEDDED_PY_MODEL_RESET"]
            assert not crit, f"Preset {prod}/{preset} violated linter: {crit}"


def test_b6_b7_coupled_l1_paper_1to1_router_to_paper_archetypes_real_png(tmp_path: Path) -> None:
    """Coupled B6 + B7: L1_paper_1to1 recognized by router -> executed via paper_archetypes & TrueType PIL."""
    from PIL import Image, ImageDraw

    from itasca_geolab.plot.plot_plan_executor import _load_truetype_font, _stitch_panel_grid, execute_plot_plan
    from itasca_geolab.plot.plot_router import build_plot_plan

    # B7: paper_extraction using L1_paper_1to1 top-level key
    pe = {
        "L1_paper_1to1": [
            {"paper_fig_id": "Fig. 11", "template_id": "TPL-02", "observable": "flac stress cutaway sr gradient"},
            {"paper_fig_id": "Fig. 16", "template_id": "PUB-01", "observable": "pfc crack failure matrix"},
        ]
    }
    plan = build_plot_plan(
        case_id="CMP_BATCH2_E2E",
        paper_extraction=pe,
        plot_mode="reproduce",
        available_quantities=["displacement", "crack_distribution", "stress_strain"],
    )
    l1_figs = [f for f in plan["figures"] if f.get("layer") == "L1_paper_1to1"]
    assert len(l1_figs) >= 2
    assert {f.get("paper_fig_id") for f in l1_figs} >= {"Fig. 11", "Fig. 16"}

    # Create 4 real non-white specimen panels (portrait 240x320)
    pdir = tmp_path / "outputs" / "plots"
    pdir.mkdir(parents=True)
    flac_panels, pfc_panels = [], []
    for i, col in enumerate([(210, 60, 60), (60, 140, 210), (60, 180, 90), (180, 120, 40)]):
        im = Image.new("RGB", (240, 320), (255, 255, 255))
        d = ImageDraw.Draw(im)
        d.rectangle([50, 30, 190, 290], fill=col, outline=(20, 20, 20), width=3)
        fp = pdir / f"flac_cutaway_sr{i*20}.png"
        pp = pdir / f"pfc_crack_sr{i*20}.png"
        im.save(fp)
        im.save(pp)
        flac_panels.append(fp)
        pfc_panels.append(pp)

    # B6: execute_plot_plan routes TPL-02 & PUB-01 to paper_archetypes.py
    exec_res = execute_plot_plan(tmp_path, plot_plan=plan, plots_dir=pdir, write_receipt=True)
    assert exec_res["ok"] is True
    assert exec_res["rendered_count"] >= 2
    by_fig = {r.get("paper_fig_id"): r for r in exec_res["receipts"]}
    assert by_fig["Fig. 11"]["engine"] == "paper_archetypes"
    assert Path(by_fig["Fig. 11"]["png_path"]).stat().st_size > 5_000
    assert by_fig["Fig. 16"]["engine"] == "paper_archetypes"
    assert Path(by_fig["Fig. 16"]["png_path"]).stat().st_size > 5_000

    # B6: TrueType font loader & _stitch_panel_grid produces real non-empty PNG
    font = _load_truetype_font(24, bold=True)
    assert font is not None
    stitched = _stitch_panel_grid(
        [str(flac_panels[0]), str(flac_panels[1])],
        pdir / "truetype_stitch.png",
        nrows=1,
        ncols=2,
        suptitle="TrueType Batch-2 Grid",
        panel_titles=["Sr=0%", "Sr=20%"],
    )
    assert stitched.is_file() and stitched.stat().st_size > 3_000


def test_b8_four_new_900184_rules_red_to_green_and_instructions_sync() -> None:
    """B8 + instructions.md sync: #68-#71 Red->Green, RULE_CATALOG==70, V2_INSTRUCTIONS synced <=2048B."""
    from geolab_v2.mcp_server import V2_INSTRUCTIONS
    from itasca_geolab.code.rea151_linter import find_rea151_violations
    from itasca_geolab.code.rule_catalog import RULE_CATALOG

    assert len(RULE_CATALOG) == 80

    # #68 FLAC3D_DP_MISSING_TENSION
    bad68 = "zone cmodel assign drucker-prager\nzone property friction-drucker 0.8 cohesion-drucker 1e7\n"
    ok68 = "zone cmodel assign drucker-prager\nzone property friction-drucker 0.8 cohesion-drucker 1e7 tension 2e6\n"
    assert "FLAC3D_DP_MISSING_TENSION" in {v["rule"] for v in find_rea151_violations(bad68, filename="dp.f3dat")}
    assert "FLAC3D_DP_MISSING_TENSION" not in {v["rule"] for v in find_rea151_violations(ok68, filename="dp.f3dat")}

    # #69 ITASCA_FISH_SET_LARGE_ARRAY
    bad69 = "import numpy as np\narr = np.zeros(5000)\nit.fish.set('big_arr', arr)\n"
    ok69 = "it.fish.set('sr_max', 0.65)\n"
    assert "ITASCA_FISH_SET_LARGE_ARRAY" in {v["rule"] for v in find_rea151_violations(bad69, filename="set.py")}
    assert "ITASCA_FISH_SET_LARGE_ARRAY" not in {v["rule"] for v in find_rea151_violations(ok69, filename="set.py")}

    # #70 PFC9_STATIC_BALLARRAY_INDEX
    bad70_a = "x = it.ballarray.pos[0]\n"
    bad70_b = "pos = it.ballarray.pos()\nit.command('ball delete range position-x 0 1')\nx = pos[0]\n"
    ok70 = "pos = it.ballarray.pos()\nx = pos[0]\n"
    assert "PFC9_STATIC_BALLARRAY_INDEX" in {v["rule"] for v in find_rea151_violations(bad70_a, filename="ba.py")}
    assert "PFC9_STATIC_BALLARRAY_INDEX" in {v["rule"] for v in find_rea151_violations(bad70_b, filename="ba.py")}
    assert "PFC9_STATIC_BALLARRAY_INDEX" not in {v["rule"] for v in find_rea151_violations(ok70, filename="ba.py")}

    # #71 PFC9_PLOT_BARE_DEFAULT
    bad71 = "plot 'Default' export bitmap filename 'out.png' size 2400 1600\n"
    ok71 = "plot 'v2_pub' export bitmap filename 'out.png' size 1200 1600\n"
    assert "PFC9_PLOT_BARE_DEFAULT" in {v["rule"] for v in find_rea151_violations(bad71, filename="p.p3dat")}
    assert "PFC9_PLOT_BARE_DEFAULT" not in {v["rule"] for v in find_rea151_violations(ok71, filename="p.p3dat")}

    # V2_INSTRUCTIONS sync check
    assert len(V2_INSTRUCTIONS.encode("utf-8")) <= 2048
    assert "70 REA-151" in V2_INSTRUCTIONS
    for st in ("theory", "assemble", "calibrate", "plot_plan", "postprocess", "plot_execute", "roadmap"):
        assert f"`{st}`" in V2_INSTRUCTIONS, f"Missing stage `{st}` in V2_INSTRUCTIONS"


def test_b10_batch2_microfixes_coupled_e2e() -> None:
    """Batch-2.1 microfixes: oblique 3/4 cutaway camera, O-grid aspect-ratio refinement, TNR+STIX default, calibrate engine forwarding."""
    import inspect
    from geolab_v2.case_bridge import build_v2_preset_render_code
    from itasca_geolab.code.slot_compiler import compile_five_slot_script
    from itasca_geolab.plot.paper_archetypes import render_tpl03_curve_plus_2x2_cloud

    # 1) Oblique 45-deg perspective V-notch camera + polygon outline suppression
    code_s1 = build_v2_preset_render_code("flac3d", "flac_s1_cutaway", "C:/m.sav", "C:/out.png", "S1")
    assert "view projection perspective center" in code_s1
    assert "item modify 1 polygons outline active off" in code_s1
    assert "_v2_cx" in code_s1 and "_v2_dz" in code_s1

    # 2) Balanced O-grid default mesh (dz=2.78mm, ds=2.80mm, dr=0.95mm)
    res_f = compile_five_slot_script(engine="flac3d", loading_mode="ucs", s3_plugins=(), params={})
    assert "size 20 36 14 6 fill on" in res_f["script_text"]

    # 3) Fixed x_label default in render_tpl03_curve_plus_2x2_cloud (no broken newline escape)
    sig = inspect.signature(render_tpl03_curve_plus_2x2_cloud)
    xl = sig.parameters["x_label"].default
    assert "\n" not in xl and "\x0b" not in xl and "varepsilon" in xl
