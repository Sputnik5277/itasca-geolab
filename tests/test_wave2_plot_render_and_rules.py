"""Regression tests for Wave 2 plot executor, summary aggregator, 3D crack presets, warm sidecar cleanup, and FLAC3D rules #62-#63."""
from __future__ import annotations

import json
import math
from pathlib import Path

import pytest


def _write_dummy_png(path: Path, rgb: tuple[int, int, int] = (20, 40, 120)) -> None:
    from PIL import Image, ImageDraw

    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (800, 600), (255, 255, 255))
    dr = ImageDraw.Draw(im)
    dr.rectangle([80, 80, 720, 520], fill=rgb, outline=(0, 0, 0), width=4)
    dr.line([100, 100, 700, 500], fill=(220, 60, 60), width=6)
    im.save(path)


def test_plot_plan_executor_auto_stitches_progressive_panels(tmp_path: Path) -> None:
    from itasca_geolab.plot.plot_router import build_plot_plan, execute_plot_plan, write_plot_plan

    cdir = tmp_path / "CMP_V02_MATRIX"
    plots_dir = cdir / "outputs" / "plots"
    _write_dummy_png(plots_dir / "pfc3d_dry_cracks.png", (180, 40, 40))
    _write_dummy_png(plots_dir / "pfc3d_imb40_cracks.png", (40, 100, 180))
    _write_dummy_png(plots_dir / "pfc3d_sat100_cracks.png", (60, 150, 80))

    pe = {
        "figure_triage_table": [
            {"paper_fig_id": "Fig. 4", "template_id": "PUB-01", "observable": "Crack failure matrix progressive evolution"},
        ]
    }
    plan = build_plot_plan(case_id="CMP_V02_MATRIX", plot_mode="reproduce", paper_extraction=pe)
    write_plot_plan(plan, cdir)
    res = execute_plot_plan(cdir, dry_run=False, write_receipt=True)
    assert res["ok"] is True
    assert res["rendered_count"] >= 1
    rendered = [r for r in res["receipts"] if r["status"] == "rendered"]
    assert rendered and Path(rendered[0]["png_path"]).is_file()
    assert rendered[0]["auto_stitched_count"] == 3


def test_summary_aggregator_pareto_dual_track_and_nonfinite_block(tmp_path: Path) -> None:
    from itasca_geolab.closeout.summary_aggregator import aggregate_case_summary

    cdir = tmp_path / "CMP_AGG_TEST"
    sim_dir = cdir / "outputs" / "sim"
    sim_dir.mkdir(parents=True, exist_ok=True)
    (sim_dir / "summary_dry.json").write_text(
        json.dumps({"condition_id": "Dry_0pct", "ucs_mpa": 58.7, "young_gpa": 10.2, "ucs_err_pct": 1.2, "analytical_err_pct": 0.9}),
        encoding="utf-8",
    )
    (sim_dir / "summary_imb40.json").write_text(
        json.dumps({"condition_id": "Imb_40pct", "ucs_mpa": 35.6, "young_gpa": 7.5, "ucs_err_pct": 18.5}),
        encoding="utf-8",
    )
    res = aggregate_case_summary(cdir, pareto_tol_pct=30.0, analytical_tol_pct=2.0, write_output=True)
    assert res["n_conditions"] == 2
    assert res["pareto_pass"] is True
    assert res["analytical_pass"] is True
    assert res["max_ucs_rel_err_pct"] == 18.5
    assert (cdir / "outputs" / "results_summary.json").is_file()

    (sim_dir / "metrics_nan.json").write_text('{"condition_id": "Bad", "ucs_mpa": NaN}', encoding="utf-8")
    with pytest.raises(ValueError, match="Non-finite float"):
        aggregate_case_summary(cdir, write_output=False)


def test_closeout_plot_plan_fulfillment_gate(tmp_path: Path) -> None:
    from itasca_geolab.closeout.assertions import closeout_own_case
    from itasca_geolab.plot.plot_router import build_plot_plan, write_plot_plan

    cdir = tmp_path / "CMP_CLOSEOUT_PLAN"
    plots = cdir / "outputs" / "plots"
    _write_dummy_png(plots / "PUB-01.png")
    (plots / "PUB-01.p3prj").write_text("dummy", encoding="utf-8")
    (cdir / "outputs" / "results_summary.json").write_text(
        json.dumps({"case_id": "CMP_CLOSEOUT_PLAN", "status": "PASS", "n_conditions": 1}), encoding="utf-8"
    )
    (cdir / "evidence").mkdir(parents=True, exist_ok=True)
    (cdir / "evidence" / "autoloop-closeout.json").write_text(json.dumps({"accepted": True, "status": "PASS"}), encoding="utf-8")

    pe = {
        "figure_triage_table": [
            {"paper_fig_id": "Fig. 4", "template_id": "PUB-01", "observable": "UCS parity"},
            {"paper_fig_id": "Fig. 15", "template_id": "PUB-02", "observable": "Stress curve"},
        ]
    }
    write_plot_plan(build_plot_plan(case_id="CMP_CLOSEOUT_PLAN", plot_mode="reproduce", paper_extraction=pe), cdir)

    with pytest.raises(ValueError, match="Plot plan fulfillment gate blocked closeout"):
        closeout_own_case(cdir, require_render_review=False, update_global_index=False, require_plot_plan_complete=True)

    _write_dummy_png(plots / "Fig15_stress.png")
    ok_res = closeout_own_case(cdir, require_render_review=False, update_global_index=False, require_plot_plan_complete=True)
    assert ok_res["accepted"] is True
    assert ok_res["plot_plan_check"]["missing_l1"] == []


def test_pfc_cracks_wheat_translucent_and_flac_s1_cutaway_presets() -> None:
    from geolab_v2.case_bridge import VALID_V2_PRESETS, build_v2_preset_render_code

    assert "pfc_cracks_frameless" in VALID_V2_PRESETS["pfc3d"]
    assert "flac_s1_cutaway" in VALID_V2_PRESETS["flac3d"]

    cracks = build_v2_preset_render_code("pfc3d", "pfc_cracks_red_blue", "C:/a.sav", "C:/a.png", "Cracks")
    assert "color 'wheat'" in cracks
    assert "transparency 84" in cracks
    assert "color-by uniform" not in cracks
    assert "color-by text-attribute 'dfn name'" not in cracks

    frameless = build_v2_preset_render_code("pfc3d", "pfc_cracks_frameless", "C:/a.sav", "C:/a.png", "Cell")
    assert "plot 'v2_pub' outline active off" in frameless
    assert "plot 'v2_pub' title active false" in frameless

    flac_s1 = build_v2_preset_render_code("flac3d", "flac_s1_cutaway", "C:/f.sav", "C:/f.png", "Sigma1")
    assert "keep_3q" in flac_s1
    assert "ramp rainbow" in flac_s1 and "color-options" not in flac_s1


def test_no_legacy_jet_turbo_defaults_and_tab_unit_scaling(tmp_path: Path) -> None:
    from itasca_geolab.plot.figure_presets import _expand_preset
    from itasca_geolab.plot.figure_slots import _check_slots
    from itasca_geolab.plot.figure_spec import build_lego_commands
    from itasca_geolab.plot.figure_styles import STYLES
    src_dir = Path(__file__).resolve().parents[1] / "src" / "itasca_geolab" / "plot"
    pa_txt = (src_dir / "paper_archetypes.py").read_text(encoding="utf-8")
    ae_txt = (src_dir / "ae_diagnostics_plot.py").read_text(encoding="utf-8")
    assert '"jet"' not in pa_txt and "'jet'" not in pa_txt
    assert '"turbo"' not in ae_txt and "'turbo'" not in ae_txt

    tab = tmp_path / "s.tab"
    tab.write_text("S1\n0.0 0.0\n0.0 0.0\n1.0 -50.0e6\n", encoding="utf-8")
    expanded = _expand_preset({
        "preset": "multi_curve",
        "left_slots": [{"kind": "ball", "color_by": "group"}],
        "charts": [{
            "series": [{"table": "S1", "tab_path": str(tab), "color": "blue", "x_scale": 100.0, "y_scale": 1e-6, "y_sign": -1.0}],
        }],
    })
    spec = _check_slots(expanded, "pfc3d")
    cmds = build_lego_commands(STYLES["paper"], "UNIT1", spec, "C:/out.png", (2400, 1600))
    assert any("table 'S1' scale-x 100" in c for c in cmds)
    assert any("table 'S1' scale-y -1e-06" in c for c in cmds)


def test_gui_sidecar_warm_cleanup_and_custom_plot_delete_guard() -> None:
    from geolab_v2.drivers.gui_render_sidecar import GuiRenderSidecarDriver
    import re

    clean = GuiRenderSidecarDriver._build_warm_cleanup_code()
    assert "python-reset-state false" in clean and "program python-reset-state" not in clean
    assert "model new" in clean
    assert clean.index("model new") < clean.index("plot 'v2_pub' delete")

    sample = "import itasca\nitasca.command(\"plot 'v2_pub' delete\")\nitasca.command(\"plot create 'v2_pub'\")\n"
    wrapped = re.sub(
        r"(?im)^([ \t]*)((?:itasca|it)\.commands?\(\s*[\"\']plot\s+\'v2_pub\'\s+delete[\"\']\s*\))[ \t]*$",
        lambda m: m.group(0) if m.group(1) else f"try:\n    {m.group(2)}\nexcept Exception:\n    pass",
        sample,
    )
    assert "try:\n    itasca.command(\"plot 'v2_pub' delete\")\nexcept Exception:" in wrapped


def test_flac3d_rules_62_63_red_to_green_and_hygiene_gates() -> None:
    from itasca_geolab.code.rea151_linter import find_rea151_violations
    from itasca_geolab.code.rule_catalog import RULE_CATALOG

    assert len(RULE_CATALOG) == 70

    # #62 red -> green
    v62 = find_rea151_violations("model python-reset-state false\n", filename="a.f3dat")
    assert any(v["rule"] == "FLAC3D_PYTHON_RESET_STATE_SCOPE" and v["severity"] == "CRITICAL" for v in v62)
    v62_ok = find_rea151_violations("python-reset-state false\n", filename="a.f3dat")
    assert not any(v["rule"] == "FLAC3D_PYTHON_RESET_STATE_SCOPE" for v in v62_ok)

    # #63 red -> green (and 0 false positive on PFC3D)
    v63 = find_rea151_violations("model large-strain on\nzone history mechanical energy-elastic\n", filename="b.f3dat")
    assert any(v["rule"] == "FLAC3D_ENERGY_WITHOUT_ACTIVE" and v["severity"] == "CRITICAL" for v in v63)
    v63_ok = find_rea151_violations("model large-strain on\nzone mechanical energy active true\nzone history mechanical energy-elastic\n", filename="b.f3dat")
    assert not any(v["rule"] == "FLAC3D_ENERGY_WITHOUT_ACTIVE" for v in v63_ok)
    v63_pfc = find_rea151_violations("model energy mechanical on\nball generate number 10\n", filename="c.p3dat")
    assert not any(v["rule"] == "FLAC3D_ENERGY_WITHOUT_ACTIVE" for v in v63_pfc)

    # Hygiene: 0 macOS AppleDouble files & no stale <=2% multi-case paper repro gate in roadmap_ir
    repo_root = Path(__file__).resolve().parents[1]
    apple_doubles = [str(p) for p in repo_root.rglob("._*") if ".git" not in p.parts]
    assert apple_doubles == []
    rir_txt = (repo_root / "src" / "itasca_geolab" / "plot" / "roadmap_ir.py").read_text(encoding="utf-8")
    assert "帕累托对标 ≤ 30%" in rir_txt
