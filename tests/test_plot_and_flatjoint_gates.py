"""Red->Green tests for PAR-01 paper_crops auto-scan, SHA256 executor gate, and Flat-Joint/Smooth-Joint router."""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
from PIL import Image


def _make_solid_png(path: Path, color: tuple[int, int, int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 48), color=color).save(path, format="PNG")


def _write_minimal_par01_case(case_dir: Path) -> None:
    ext = case_dir / "outputs" / "extract"
    sub = ext / "A1"
    sub.mkdir(parents=True, exist_ok=True)
    with (sub / "stress_strain_table.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["axial_strain", "axial_stress_mpa", "crack_total", "crack_tension", "crack_shear"])
        for i in range(1, 12):
            w.writerow([round(i * 0.0005, 6), round(i * 0.4, 4), i * 3, i * 2, i])
    (sub / "metrics_A1.json").write_text(
        json.dumps({"omega_pct": 0.0, "peak_sigma_t_mpa": 4.4, "target_sigma_t_mpa": 4.5}),
        encoding="utf-8",
    )


def test_par01_auto_discovers_paper_crops_directories(tmp_path: Path) -> None:
    from itasca_geolab.plot.par01_adapter import discover_paper_crops, render_par01_dynamic_from_extract

    case_dir = tmp_path / "SMOKE_PAR01_CROPS"
    _write_minimal_par01_case(case_dir)

    _make_solid_png(case_dir / "inputs" / "paper_crops" / "Fig4_stress_strain.png", (220, 40, 40))
    _make_solid_png(case_dir / "outputs" / "paper_crops" / "fig5b_strength.jpg", (40, 180, 40))
    _make_solid_png(case_dir / "paper_crops" / "fig13_cleat.png", (40, 40, 220))
    # inputs/ has priority over root paper_crops/ for the same key
    _make_solid_png(case_dir / "paper_crops" / "fig4_fallback.png", (10, 10, 10))
    explicit = case_dir / "custom_fig6.png"
    _make_solid_png(explicit, (200, 160, 20))

    discovered = discover_paper_crops(case_dir, {"fig6": str(explicit)})
    assert set(["fig4", "fig5b", "fig6", "fig13"]).issubset(discovered.keys())
    assert discovered["fig4"].parent.name == "paper_crops"
    assert discovered["fig4"].parent.parent.name == "inputs"
    assert discovered["fig6"] == explicit

    out_png = tmp_path / "PAR-01.png"
    res = render_par01_dynamic_from_extract(
        case_dir,
        out_png,
        conds=[("A1", case_dir / "outputs" / "extract" / "A1", {"omega_pct": 0.0})],
        p_spec=None,
    )
    assert res == out_png
    assert out_png.is_file() and out_png.stat().st_size > 10_000


def test_plot_plan_executor_sha256_gate_pass_and_reject(tmp_path: Path) -> None:
    from itasca_geolab.plot.plot_plan_executor import execute_plot_plan

    cdir = tmp_path / "SMOKE_SHA256_PASS"
    pdir = cdir / "outputs" / "plots"
    _make_solid_png(pdir / "FIG-01.png", (255, 0, 0))
    _make_solid_png(pdir / "FIG-02.png", (0, 255, 0))
    plan = {
        "case_id": "SMOKE_SHA256_PASS",
        "figures": [
            {"figure_id": "FIG-01", "slot": "C", "engine": "matplotlib"},
            {"figure_id": "FIG-02", "slot": "C", "engine": "matplotlib"},
        ],
    }
    res_ok = execute_plot_plan(cdir, plot_plan=plan, plots_dir=pdir, dry_run=False, write_receipt=True, allow_unproven_existing=True)
    assert res_ok["ok"] is True
    assert res_ok["duplicate_sha256_check"]["ok"] is True
    assert res_ok["duplicate_sha256_check"]["checked"] == 2
    rec = json.loads((cdir / "outputs" / "plot_execution_receipt.json").read_text(encoding="utf-8"))
    assert rec["duplicate_sha256_check"]["ok"] is True

    # Identical bytes under two distinct filenames -> must flag ok=False
    cdir_bad = tmp_path / "SMOKE_SHA256_DUP"
    pdir_bad = cdir_bad / "outputs" / "plots"
    _make_solid_png(pdir_bad / "FIG-A.png", (123, 45, 67))
    (pdir_bad / "FIG-B.png").write_bytes((pdir_bad / "FIG-A.png").read_bytes())
    plan_bad = {
        "case_id": "SMOKE_SHA256_DUP",
        "figures": [
            {"figure_id": "FIG-A", "slot": "C", "engine": "matplotlib"},
            {"figure_id": "FIG-B", "slot": "C", "engine": "matplotlib"},
        ],
    }
    res_bad = execute_plot_plan(cdir_bad, plot_plan=plan_bad, plots_dir=pdir_bad, dry_run=False, write_receipt=True, allow_unproven_existing=True)
    assert res_bad["ok"] is False
    assert res_bad["duplicate_sha256_check"]["ok"] is False
    assert len(res_bad["duplicate_sha256_check"]["duplicates"]) == 1
    rec_bad = json.loads((cdir_bad / "outputs" / "plot_execution_receipt.json").read_text(encoding="utf-8"))
    assert rec_bad["ok"] is False


def test_constitutive_router_matrix_and_smoothjoint_rules() -> None:
    from itasca_geolab.code.constitutive_router import select_pfc_constitutive_and_s3

    r_brittle = select_pfc_constitutive_and_s3(
        engine="pfc3d", loading_mode="ucs", params={"ucs_mpa": 45.0, "bts_mpa": 4.0}
    )
    assert r_brittle["matrix_model"] == "flatjoint"
    assert r_brittle["fj_nal"] == 3
    assert r_brittle["ucs_bts_ratio"] == 11.25

    r_coal = select_pfc_constitutive_and_s3(
        engine="pfc3d", loading_mode="bts", params={"rock_type": "coal with bedding cleat"}
    )
    assert r_coal["matrix_model"] == "flatjoint"
    assert r_coal["fj_nal"] == 3
    assert r_coal["auto_s3_plugins"] == ["plugin_coal_cleat_dfn"]

    r_granite = select_pfc_constitutive_and_s3(
        engine="pfc3d", loading_mode="ucs", params={"rock_type": "intact granite"}
    )
    assert r_granite["matrix_model"] == "flatjoint"
    assert r_granite["auto_s3_plugins"] == []

    r_low = select_pfc_constitutive_and_s3(
        engine="pfc3d", loading_mode="ucs", params={"ucs_mpa": 20.0, "bts_mpa": 4.0}
    )
    assert r_low["matrix_model"] == "linearpbond"

    r_smoke = select_pfc_constitutive_and_s3(
        engine="pfc3d", loading_mode="ucs", params={"rock_type": "coal", "fast_smoke": True}
    )
    assert r_smoke["matrix_model"] == "linearpbond"

    r_bedding = select_pfc_constitutive_and_s3(
        engine="pfc3d", loading_mode="triaxial", params={"rock_type": "layered shale", "weak_plane_type": "bedding dip 30"}
    )
    assert "plugin_bedding_dip" in r_bedding["auto_s3_plugins"]

    r_flaw = select_pfc_constitutive_and_s3(
        engine="pfc3d", loading_mode="ucs", params={"defect_type": "pre-existing flaw joint"}
    )
    assert "plugin_prefab_flaw" in r_flaw["auto_s3_plugins"]


def test_compile_flatjoint_nal3_and_override(tmp_path: Path) -> None:
    from itasca_geolab.code.slot_compiler import compile_five_slot_script

    res = compile_five_slot_script(
        engine="pfc3d",
        loading_mode="bts",
        params={"rock_type": "coal"},
        case_id="SMOKE_FJ_COAL",
        case_dir=tmp_path,
    )
    script = res["script_text"]
    assert "model flatjoint" in script
    assert "fj_nal 3" in script
    assert "fj_ten" in script and "fj_coh" in script and "fj_fa" in script and "fj_fric" in script
    assert "plugin_coal_cleat_dfn" in res["assembly_manifest"]["s3_plugin_ids"]
    assert res["assembly_manifest"]["gate_verification"]["passed"] is True
    assert res["assembly_manifest"]["constitutive_routing"]["matrix_model"] == "flatjoint"

    res_ovr = compile_five_slot_script(
        engine="pfc3d",
        loading_mode="ucs",
        params={"rock_type": "granite"},
        constitutive_model="linearpbond",
    )
    assert "model linearpbond" in res_ovr["script_text"]
    assert "fj_nal" not in res_ovr["script_text"]
    assert res_ovr["assembly_manifest"]["constitutive_routing"]["matrix_model"] == "linearpbond"
