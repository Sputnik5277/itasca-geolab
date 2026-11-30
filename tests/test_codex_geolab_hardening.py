"""Red-to-Green tests for codex-geolab-hardening (Batch B + 3-core adapters & extract_compat)."""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import pytest


def _make_dummy_png(path: Path, color: tuple[int, int, int] = (40, 120, 200)) -> Path:
    from PIL import Image

    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (320, 240), color).save(path)
    return path


def _make_load_energy_extract_case(case_dir: Path, *, with_sj: bool = False) -> Path:
    ext = case_dir / "outputs" / "extract"
    for cid, scale in [("dry_r3", 1.0), ("natural_r3", 0.72), ("saturated_r3", 0.45)]:
        sub = ext / cid
        sub.mkdir(parents=True, exist_ok=True)
        n = 20
        disp = np.linspace(0.0, 0.002, n)
        load = np.sin(np.linspace(0.0, np.pi * 0.85, n)) * (16000.0 * scale)
        with (sub / "load_energy.csv").open("w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow([
                "displacement_m", "load_N", "Ekin_J", "Elinear_J", "Ebond_J",
                "cracks", "precip_cracks", "tensile_cracks", "shear_cracks",
                "center_xx_Pa", "top_N", "bottom_N", "cycle", "age_s",
            ])
            for i in range(n):
                cr = int(i * 450 * scale)
                ten = int(cr * 0.92)
                shr = cr - ten
                w.writerow([
                    f"{disp[i]:.6e}", f"{load[i]:.4f}", "1e-4", f"{0.5*i:.4f}", f"{0.3*i:.4f}",
                    cr, int(cr * 0.8), ten, shr, "0.0", f"{load[i]:.4f}", f"{-load[i]:.4f}",
                    1000 + i * 100, f"{i*0.002:.5f}",
                ])
        metrics = {
            "bts_MPa": 6.8 * scale,
            "m4_crack_total": int(8500 * scale),
            "peak_Ek_over_Eelastic": 0.0004,
            "trial": cid,
        }
        if with_sj:
            metrics["sj_broken"] = int(120 * scale)
            metrics["sj_broken_pct"] = 12.0 * scale
        (sub / "metrics.json").write_text(json.dumps(metrics), encoding="utf-8")
        (sub / "preload.json").write_text(json.dumps({"n_particle": 28291}), encoding="utf-8")
        _make_dummy_png(sub / "native_displacement.png", (30, 90, 210))
        _make_dummy_png(sub / "native_cracks.png", (210, 40, 40))

        # Minimal contacts.csv + cracks_dfn.csv for wave_m1_composite / par01
        with (sub / "contacts.csv").open("w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["x", "y", "z", "nx", "ny", "nz", "fn", "fs", "b1_id", "b2_id"])
            for j in range(18):
                ang = j * np.pi / 9.0
                w.writerow([0.001 * j, 0.0, 0.001 * (j % 5), np.cos(ang), 0.0, np.sin(ang), 10.0 + j, 2.0, j + 1, j + 2])
        with (sub / "cracks_dfn.csv").open("w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["x", "y", "z", "age", "radius", "opening", "slip", "mode"])
            for j in range(25):
                w.writerow([
                    (j - 12) * 0.001, 0.0, (j % 7 - 3) * 0.003,
                    0.001 * (j + 1), 0.0015, 1e-4, 2e-5,
                    "tension" if j % 4 else "shear",
                ])
    return ext


def test_plot_execute_default_blocks_unproven_existing_and_prefers_adapter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from itasca_geolab.plot.plot_plan_executor import execute_plot_plan

    cdir = tmp_path / "SMOKE_BYPASS_BLOCK"
    pdir = cdir / "outputs" / "plots"
    _make_dummy_png(pdir / "FLOW-01.png", (200, 50, 50))
    _make_dummy_png(pdir / "PUB-01.png", (50, 200, 50))

    plan = {
        "case_id": "SMOKE_BYPASS_BLOCK",
        "figures": [
            {"fig_id": "CORE-FLOW-01", "template_id": "FLOW-01", "layer": "CORE_MANDATORY", "slot_kind": "C"},
            {"fig_id": "REPRO-L1-01", "paper_fig_id": "Fig. 3", "template_id": "PUB-01", "layer": "L1_paper_1to1", "slot_kind": "C"},
        ],
    }
    monkeypatch.setattr("itasca_geolab.plot.plot_archetype_adapters.render_archetype_from_extract", lambda *a, **kw: None)
    res = execute_plot_plan(cdir, plot_plan=plan, plots_dir=pdir, dry_run=False, write_receipt=True)
    assert res["ok"] is False
    assert res["unverified_existing_count"] >= 1
    assert any("EXISTING_PNG_BYPASS_DETECTED" in r for r in res.get("blocking_reasons", []))

    # Official extract-driven adapter must run BEFORE _match_existing_png even if PNG exists
    cdir2 = tmp_path / "SMOKE_ADAPTER_FIRST"
    pdir2 = cdir2 / "outputs" / "plots"
    _make_dummy_png(pdir2 / "CORE-FLOW-01.png", (10, 10, 10))
    called = []

    def fake_adapter(tid, case_dir, out_png, **kw):
        called.append(tid)
        _make_dummy_png(Path(out_png), (25, 160, 90))
        return Path(out_png), "std01_adapter"

    monkeypatch.setattr("itasca_geolab.plot.plot_archetype_adapters.render_archetype_from_extract", fake_adapter)
    res2 = execute_plot_plan(
        cdir2,
        plot_plan={"case_id": "SMOKE_ADAPTER_FIRST", "figures": [{"fig_id": "CORE-FLOW-01", "template_id": "FLOW-01", "layer": "CORE_MANDATORY", "slot_kind": "C"}]},
        plots_dir=pdir2,
        dry_run=False,
        write_receipt=True,
    )
    assert called == ["FLOW-01"]
    assert res2["ok"] is True
    assert res2["rendered_count"] == 1
    assert res2["receipts"][0]["status"] == "rendered"
    assert res2["receipts"][0].get("sha256")


def test_build_plot_plan_injects_core_mandatory_3_figures() -> None:
    from itasca_geolab.plot.plot_router import CORE_MANDATORY_TEMPLATES, build_plot_plan

    plan = build_plot_plan(
        case_id="CMP_CORE3_TEST",
        plot_mode="reproduce",
        paper_extraction={"figure_triage_table": [{"paper_fig_id": "Fig. 3", "template_id": "PUB-01", "observable": "crack failure"}]},
    )
    assert plan["slot_validator_ok"] is True
    tids = {f["template_id"] for f in plan["figures"]}
    assert set(CORE_MANDATORY_TEMPLATES).issubset(tids)


def test_extract_compat_dual_schema_and_5_adapters(tmp_path: Path) -> None:
    from itasca_geolab.plot.extract_compat import load_condition_metrics, load_stress_strain_compat
    from itasca_geolab.plot.matrix_adapters import render_tpl05_1x3_with_tensile_shear
    from itasca_geolab.plot.par01_adapter import render_par01_dynamic_from_extract
    from itasca_geolab.plot.plot_archetype_adapters import discover_extract_conditions, render_archetype_from_extract
    from itasca_geolab.plot.std01_adapter import render_flow01_from_extract, render_std01_fusion_from_extract
    from itasca_geolab.plot.wave_m1_composite import render_wavem1_3x5_from_extract

    cdir = tmp_path / "CMP_ZHU_DUAL"
    _make_load_energy_extract_case(cdir, with_sj=False)
    _, conds = discover_extract_conditions(cdir)
    assert len(conds) == 3

    m0 = load_condition_metrics(conds[0][1], conds[0][0], conds[0][2])
    assert m0["n_balls"] == 28291
    assert m0["peak_sigma_t_mpa"] == pytest.approx(6.8, rel=1e-4)
    ss0 = load_stress_strain_compat(conds[0][1], m0)
    assert ss0 is not None and len(ss0["strain"]) == 20 and float(ss0["stress_mpa"].max()) > 0.0

    for tid, fn in [
        ("FLOW-01", render_flow01_from_extract),
        ("STD-01", render_std01_fusion_from_extract),
        ("PAR-01", render_par01_dynamic_from_extract),
        ("TPL-05", render_tpl05_1x3_with_tensile_shear),
        ("WAVE-M1", render_wavem1_3x5_from_extract),
    ]:
        out_p = cdir / "outputs" / "plots" / f"{tid}.png"
        res_p = fn(cdir, out_p, conds=conds)
        assert res_p is not None and Path(res_p).is_file() and Path(res_p).stat().st_size > 10_000

    # Also verify plot_archetype_adapters TPL-05 single-cond fallback uses load_energy compat
    out_single = cdir / "outputs" / "plots" / "TPL-05-single.png"
    res_single = render_archetype_from_extract("TPL-05", cdir, out_single, extract_dir=cdir / "outputs" / "extract")
    assert res_single is not None and out_single.stat().st_size > 10_000


def test_discover_paper_crops_zhu2025_9_of_9_and_han2022_compat(tmp_path: Path) -> None:
    from itasca_geolab.plot.par01_adapter import discover_paper_crops

    cdir = tmp_path / "CMP_ZHU_CROPS"
    crops_dir = cdir / "inputs" / "paper_crops"
    zhu_names = ["Fig3a.jpg", "Fig3b.jpg", "Fig3c.jpg", "Fig12.jpg", "Fig13a.jpg", "Fig13b.jpg", "Fig13c.jpg", "Fig15.jpg", "Fig16.jpg"]
    for nm in zhu_names:
        _make_dummy_png(crops_dir / nm, (120, 120, 120))
    found = discover_paper_crops(cdir)
    for k in ["fig3a", "fig3b", "fig3c", "fig12", "fig13a", "fig13b", "fig13c", "fig15", "fig16"]:
        assert k in found, f"Missing {k} in {sorted(found)}"

    cdir_han = tmp_path / "CMP_HAN_CROPS"
    for nm in ["fig4.png", "fig5b.png", "fig6.png", "fig7.png", "fig9_10.png", "fig13.png"]:
        _make_dummy_png(cdir_han / "paper_crops" / nm, (80, 80, 80))
    found_han = discover_paper_crops(cdir_han)
    for k in ["fig4", "fig5b", "fig6", "fig7", "fig9_10", "fig13"]:
        assert k in found_han


def test_discover_extract_conditions_filters_smoke_and_accepts_load_energy(tmp_path: Path) -> None:
    from itasca_geolab.plot.plot_archetype_adapters import discover_extract_conditions

    cdir = tmp_path / "CMP_FILTER"
    ext = cdir / "outputs" / "extract"
    (ext / "dry_r1").mkdir(parents=True)
    (ext / "dry_r1" / "preload.json").write_text("{}", encoding="utf-8")
    (ext / "dry_r2").mkdir(parents=True)
    (ext / "dry_r2" / "load_energy.csv").write_text("displacement_m,load_N\n", encoding="utf-8")
    (ext / "export_smoke2").mkdir(parents=True)
    (ext / "export_smoke2" / "load_energy.csv").write_text("displacement_m,load_N\n0,0\n0.001,100\n", encoding="utf-8")
    _make_load_energy_extract_case(cdir)
    _, conds = discover_extract_conditions(cdir)
    assert [c[0] for c in conds] == ["dry_r3", "natural_r3", "saturated_r3"]

    cdir_only = tmp_path / "CMP_LOAD_ONLY"
    sub_only = cdir_only / "outputs" / "extract" / "dry_only"
    sub_only.mkdir(parents=True)
    (sub_only / "load_energy.csv").write_text("displacement_m,load_N\n0.0,0.0\n0.001,100.0\n0.002,200.0\n", encoding="utf-8")
    _, conds_only = discover_extract_conditions(cdir_only)
    assert [c[0] for c in conds_only] == ["dry_only"]


def test_slot_backbone_bond_gap_parameterized() -> None:
    from itasca_geolab.code.slot_backbone_specs import _DEFAULT_PFC_PARAMS, _pfc_s2_flatjoint, _pfc_s2_pbond
    from itasca_geolab.code.slot_compiler import compile_five_slot_script

    assert _DEFAULT_PFC_PARAMS["bond_gap"] == pytest.approx(3e-4)
    for fn in (_pfc_s2_pbond, _pfc_s2_flatjoint):
        spec = fn("TEST-S2")
        assert "bond_gap" in spec.required_params
        joined = "\n".join(spec.lines)
        assert "{bond_gap}" in joined
        assert "bond gap 3e-4" not in joined

    compiled = compile_five_slot_script(engine="pfc3d", loading_mode="ucs", params={"bond_gap": 5e-4})
    assert "bond gap 0.0005" in compiled["script_text"] or "bond gap 5e-4" in compiled["script_text"]


def test_energy_suite_propagates_dashpot_energy() -> None:
    from itasca_geolab.monitor.energy_budget import summarize_energy_suite

    suite = summarize_energy_suite([{
        "case_label": "dry_r3",
        "boundary_work": 10.0,
        "strain_energy": 4.0,
        "slip_energy": 2.0,
        "break_energy": 1.49,
        "damp_energy": 1.0,
        "dashpot_energy": 1.5,
        "kinetic_energy": 0.01,
    }])
    assert suite["items"][0]["E_dashpot"] == pytest.approx(1.5, rel=1e-6)
    assert suite["max_closure_error_pct"] == pytest.approx(0.0, abs=1e-6)


def test_rea151_blocks_it_fracture_list_crash() -> None:
    from itasca_geolab.code.rea151_linter import find_rea151_violations

    bad = "import itasca as it\nfor f in it.fracture.list():\n    pass\n"
    vs = find_rea151_violations(bad, filename="probe.py")
    assert any(v["rule"] == "PFC9_FRACTURE_LIST_CRASH" and v["severity"] == "CRITICAL" for v in vs)

    bad2 = "import itasca\nfs = itasca.fracture.list()\n"
    vs2 = find_rea151_violations(bad2, filename="probe2.py")
    assert any(v["rule"] == "PFC9_FRACTURE_LIST_CRASH" and v["severity"] == "CRITICAL" for v in vs2)

    safe = 'note = "it.fracture.list() crashes"\n# it.fracture.list()\nfr = [f for d in it.dfn.list() for f in d.fractures()]\n'
    vs_safe = find_rea151_violations(safe, filename="safe.py")
    assert not any(v["rule"] == "PFC9_FRACTURE_LIST_CRASH" for v in vs_safe)


def test_extract_compat_no_artificial_scaling_and_real_geometry_moisture(tmp_path: Path) -> None:
    import math
    from itasca_geolab.plot.extract_compat import load_condition_metrics, load_stress_strain_compat

    cdir = tmp_path / "CMP_ZHU_PHYS"
    out = cdir / "outputs"
    sub = out / "extract" / "natural_r3"
    sub.mkdir(parents=True)
    pe = {
        "geometry": {"diameter_m": 0.05, "thickness_m": 0.03, "loading_mode": "brazilian"},
        "conditions": [
            {"id": "dry", "w_pct": 0.0, "lab_mean_MPa": 6.81},
            {"id": "natural", "w_pct": 0.82, "lab_mean_MPa": 5.15},
            {"id": "saturated", "w_pct": 2.04, "lab_mean_MPa": 3.42},
        ],
    }
    (out / "paper_extraction.json").write_text(json.dumps(pe), encoding="utf-8")
    (out / "results_summary.json").write_text(json.dumps({
        "conditions": [{"state_label": "natural", "trial": "natural_r3", "lab_mpa": 5.15}]
    }), encoding="utf-8")
    with (sub / "load_energy.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["displacement_m", "load_N", "cracks", "tensile_cracks", "shear_cracks", "cycle"])
        w.writerow(["0.0", "0.0", "0", "0", "0", "100"])
        w.writerow(["0.002", "16241.311743", "500", "480", "20", "200"])

    # Deliberately mismatched scalar bts_MPa=9.99 must NOT rescale curve
    (sub / "metrics.json").write_text(json.dumps({"bts_MPa": 9.99}), encoding="utf-8")
    m = load_condition_metrics(sub, "natural_r3", case_dir=cdir)
    assert m["omega_pct"] == pytest.approx(0.82, abs=1e-6)
    assert m["target_sigma_t_mpa"] == pytest.approx(5.15, abs=1e-6)

    ss = load_stress_strain_compat(sub, m, case_dir=cdir)
    assert ss is not None
    expected_bts = 2.0 * 16241.311743 / (math.pi * 0.05 * 0.03) / 1e6
    assert float(ss["stress_mpa"].max()) == pytest.approx(expected_bts, rel=1e-5)

    # Non-BTS UCS mode must use axial area pi * R^2, not 2/(pi*D*t)
    cdir_ucs = tmp_path / "CMP_UCS_PHYS"
    sub_ucs = cdir_ucs / "outputs" / "extract" / "dry"
    sub_ucs.mkdir(parents=True)
    (cdir_ucs / "outputs" / "paper_extraction.json").write_text(
        json.dumps({"geometry": {"diameter_m": 0.05, "height_m": 0.10, "loading_mode": "ucs"}}),
        encoding="utf-8",
    )
    with (sub_ucs / "load_energy.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["displacement_m", "load_N", "cracks", "cycle"])
        w.writerow(["0.0", "0.0", "0", "10"])
        w.writerow(["0.001", "100000.0", "10", "20"])
    ss_ucs = load_stress_strain_compat(sub_ucs, {}, case_dir=cdir_ucs)
    expected_ucs = 100000.0 / (math.pi * 0.025**2) / 1e6
    assert float(ss_ucs["stress_mpa"].max()) == pytest.approx(expected_ucs, rel=1e-5)
    assert float(ss_ucs["strain"].max()) == pytest.approx(0.001 / 0.10, rel=1e-5)


def test_flow01_dynamic_geometry_no_hardcoded_t25() -> None:
    from itasca_geolab.plot import std01_adapter

    src = Path(std01_adapter.__file__).read_text(encoding="utf-8")
    assert "t=25\\ \\mathrm{mm}" not in src
    line = std01_adapter.format_geometry_anchor({"geometry": {"diameter_m": 0.05, "thickness_m": 0.03, "loading_mode": "brazilian"}})
    assert "t=30" in line and "D=50" in line
    line_ucs = std01_adapter.format_geometry_anchor({"geometry": {"diameter_m": 0.05, "height_m": 0.10, "loading_mode": "ucs"}})
    assert "H=100" in line_ucs and "D=50" in line_ucs


def test_par01_no_mismatched_crop_fallback(tmp_path: Path) -> None:
    from itasca_geolab.plot.par01_adapter import discover_paper_crops, resolve_par01_row_crop

    cdir = tmp_path / "CMP_NO_MISMATCH"
    for nm in ("Fig12.jpg", "Fig16.jpg"):
        _make_dummy_png(cdir / "inputs" / "paper_crops" / nm)
    crops = discover_paper_crops(cdir)
    assert resolve_par01_row_crop("fig7", crops) is None
    assert resolve_par01_row_crop("fig9_10", crops) is None


def test_par01_adapter_source_no_mismatched_fig3a_or_fig13b() -> None:
    from itasca_geolab.plot import extract_compat, par01_adapter, par01_generic_rows

    src = Path(par01_adapter.__file__).read_text(encoding="utf-8")
    assert 'crops.get("fig3a")' not in src
    assert 'crops.get("fig13b")' not in src
    assert hasattr(extract_compat, "load_load_energy_channels")
    assert hasattr(par01_generic_rows, "render_generic_par01_board")


def test_par01_generic_zhu2025_renders_1to1_rows(tmp_path: Path) -> None:
    from PIL import Image
    from itasca_geolab.plot.par01_adapter import render_par01_dynamic_from_extract
    from itasca_geolab.plot.plot_archetype_adapters import discover_extract_conditions

    cdir = tmp_path / "CMP_ZHU_PAR01_1TO1"
    _make_load_energy_extract_case(cdir, with_sj=False)
    (cdir / "outputs" / "paper_extraction.json").write_text(json.dumps({
        "geometry": {"diameter_m": 0.05, "thickness_m": 0.03, "loading_mode": "brazilian"},
        "conditions": [
            {"id": "dry", "w_pct": 0.0, "lab_mean_MPa": 6.81},
            {"id": "natural", "w_pct": 0.82, "lab_mean_MPa": 5.04},
            {"id": "saturated", "w_pct": 2.04, "lab_mean_MPa": 3.41},
        ],
    }), encoding="utf-8")
    crops_dir = cdir / "inputs" / "paper_crops"
    for nm in ["Fig3a.jpg", "Fig3b.jpg", "Fig3c.jpg", "Fig12.jpg", "Fig13a.jpg", "Fig13b.jpg", "Fig13c.jpg", "Fig15.jpg", "Fig16.jpg"]:
        _make_dummy_png(crops_dir / nm, (180, 190, 200))

    _, conds = discover_extract_conditions(cdir)
    out_p = cdir / "outputs" / "plots" / "PAR-01-generic.png"
    res = render_par01_dynamic_from_extract(cdir, out_p, conds=conds)
    assert res is not None and out_p.is_file() and out_p.stat().st_size > 20_000
    im = Image.open(out_p)
    # 5-6 rows should be substantially taller than 3 rows (~2900px)
    assert im.height >= 3600, f"Expected >=5-row generic PAR-01 board, got height={im.height}"
