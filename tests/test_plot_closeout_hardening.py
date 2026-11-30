"""Red->Green regression gates for CMP_V03a closeout overwrite, PAR-01 coal leak, TPL-06 ek_eb, and PFC9 render rules."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest


def _write_fake_png(path: Path, tag: bytes) -> str:
    """Create a valid non-monochrome PNG with distinct bytes for SHA-256 verification."""
    from PIL import Image

    path.parent.mkdir(parents=True, exist_ok=True)
    seed = hashlib.sha256(tag).digest()
    img = Image.new("RGB", (64, 48), (255, 255, 255))
    px = img.load()
    for x in range(64):
        for y in range(48):
            px[x, y] = ((x * 3 + seed[0]) % 256, (y * 5 + seed[1]) % 256, ((x + y) * 2 + seed[2]) % 256)
    img.save(path, format="PNG")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _seed_zhu_like_case(case_dir: Path) -> dict[str, str]:
    ext = case_dir / "outputs" / "extract" / "Dry_w000"
    ext.mkdir(parents=True, exist_ok=True)
    (ext / "metrics_Dry_w000.json").write_text(
        json.dumps(
            {
                "condition_id": "Dry_w000",
                "omega_pct": 0.0,
                "peak_sigma_t_mpa": 6.62,
                "target_sigma_t_mpa": 6.81,
                "ek_eb_max_prepeak": 0.005213,
                "ek_eb_at_peak": 1.48e-5,
                "ek_eb_ratio": 0.014806,
                "n_balls": 8585,
                "crack_total": 3465,
            }
        ),
        encoding="utf-8",
    )
    (ext / "stress_strain_table.csv").write_text(
        "step,axial_strain,axial_stress_mpa,crack_total,crack_tension,crack_shear\n"
        "0,0.0,0.0,0,0,0\n"
        "100,0.005,3.5,120,119,1\n"
        "200,0.010,6.62,782,780,2\n"
        "300,0.013,4.20,3465,3462,3\n",
        encoding="utf-8",
    )
    (ext / "load_energy.csv").write_text(
        "cycle,displacement_m,load_N,Ebond_J,cracks,precip_cracks\n"
        "0,0.0,0.0,0.0,0,0\n"
        "100,0.0006,7500.0,1.5,120,105\n"
        "200,0.00127,15598.1,3.63,782,699\n"
        "300,0.00160,9900.0,2.74,3465,3159\n",
        encoding="utf-8",
    )
    # Deliberately shuffled column order vs legacy positional [1,2,3,4] to prove header-aware parsing!
    (ext / "probe_energy_budget.csv").write_text(
        "step,energy_boundary,energy_strain,energy_slip,energy_kinetic,energy_pbstrain,energy_dashpot,energy_damp\n"
        "0,0.001,0.0005,0.0,0.000001,0.0004,0.0,0.0\n"
        "50,1.5,0.6,0.01,0.005,0.8,0.02,0.01\n"
        "100,4.0,1.5,0.05,0.018,2.2,0.08,0.04\n"
        "150,6.5,2.4,0.12,0.0001,3.63,0.15,0.08\n"
        "200,8.38,2.67,0.53,0.12409,2.74,0.52,0.38\n",
        encoding="utf-8",
    )
    (ext / "cracks_dfn.csv").write_text(
        "x,y,z,radius,dip,ddir,age,opening,slip,mode\n"
        "0.001,0.0,0.002,0.001,85,10,0.001,0.0001,0.0,tension\n"
        "-0.002,0.0,-0.003,0.001,80,15,0.002,0.0002,0.0,tension\n"
        "0.009,0.0,0.004,0.001,75,20,0.003,0.0002,0.0,tension\n",
        encoding="utf-8",
    )
    (ext / "contacts.csv").write_text(
        "nx,ny,nz,fn\n"
        "0.1,0.0,0.99,120.0\n"
        "-0.2,0.0,0.98,95.0\n"
        "0.8,0.0,0.60,40.0\n",
        encoding="utf-8",
    )
    crops = case_dir / "inputs" / "paper_crops"
    for fn in (
        "fig9_sensitivity.jpg",
        "fig12_fracture_patterns.jpg",
        "fig13a_load_crack_dry.jpg",
        "fig15_bond_energy.jpg",
        "fig16_contact_force_rose.jpg",
    ):
        _write_fake_png(crops / fn, fn.encode())

    plots = case_dir / "outputs" / "plots"
    shas = {
        "CORE-FLOW-01": _write_fake_png(plots / "CORE-FLOW-01.png", b"zhu-flow-custom"),
        "REPRO-L1-01": _write_fake_png(plots / "REPRO-L1-01.png", b"zhu-fig8-custom"),
        "REPRO-L1-02": _write_fake_png(plots / "REPRO-L1-02.png", b"zhu-fig9-custom-gui"),
        "REPRO-L1-07": _write_fake_png(plots / "REPRO-L1-07.png", b"zhu-fig14-custom-tpl06"),
    }
    plan = {
        "schema_version": "plot_plan.v1",
        "case_id": case_dir.name,
        "figures": [
            {"figure_id": "CORE-FLOW-01", "layer": "CORE_MANDATORY", "template_id": "FLOW-01", "slot": "C", "engine": "matplotlib"},
            {"figure_id": "REPRO-L1-01", "paper_fig_id": "Fig.8", "layer": "L1_paper_1to1", "template_id": "STD-01", "slot": "C", "engine": "matplotlib"},
            {"figure_id": "REPRO-L1-02", "paper_fig_id": "Fig.9", "layer": "L1_paper_1to1", "template_id": "PAR-01", "slot": "A", "engine": "itasca_gui"},
            {"figure_id": "REPRO-L1-07", "paper_fig_id": "Fig.14", "layer": "L1_paper_1to1", "template_id": "TPL-06", "slot": "C", "engine": "matplotlib"},
        ],
    }
    (case_dir / "outputs" / "plot_plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
    receipt = {
        "schema_version": "plot_execution_receipt.v1",
        "ok": True,
        "case_id": case_dir.name,
        "receipts": [
            {
                "figure_id": fid,
                "paper_fig_id": f.get("paper_fig_id"),
                "layer": f["layer"],
                "template_id": f["template_id"],
                "slot": f["slot"],
                "engine": f["engine"],
                "status": "rendered",
                "png_path": str(plots / f"{fid}.png"),
                "size_bytes": (plots / f"{fid}.png").stat().st_size,
                "sha256": shas[fid],
            }
            for f in plan["figures"]
            for fid in [f["figure_id"]]
        ],
    }
    (case_dir / "outputs" / "plot_execution_receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    return shas


def test_closeout_never_overwrites_verified_pngs_and_detects_sha_drift(tmp_path: Path) -> None:
    from itasca_geolab.closeout.closeout_service import reconcile_plot_plan_with_disk
    from itasca_geolab.closeout.png_sanity import assert_plot_plan_fulfilled
    from itasca_geolab.plot.plot_plan_executor import execute_plot_plan

    cdir = tmp_path / "CMP_V03a_Zhu2025_sim"
    shas_before = _seed_zhu_like_case(cdir)
    plots = cdir / "outputs" / "plots"

    # 1. Closeout read-only verifiers MUST NOT touch or overwrite any PNG on disk.
    res1 = assert_plot_plan_fulfilled(cdir, strict=True)
    res2 = reconcile_plot_plan_with_disk(cdir)
    assert res1["missing_l1"] == []
    assert res2["missing"] == []
    for fid, expected_sha in shas_before.items():
        actual_sha = hashlib.sha256((plots / f"{fid}.png").read_bytes()).hexdigest()
        assert actual_sha == expected_sha, f"Read-only closeout overwrote {fid}.png!"

    # 2. Re-running execute_plot_plan without renderers MUST preserve prior receipt-verified PNGs.
    exec_res = execute_plot_plan(cdir, dry_run=False, write_receipt=False)
    assert exec_res["ok"] is True
    for fid, expected_sha in shas_before.items():
        actual_sha = hashlib.sha256((plots / f"{fid}.png").read_bytes()).hexdigest()
        assert actual_sha == expected_sha, f"execute_plot_plan clobbered verified {fid}.png!"

    # 3. Post-hoc PNG overwrite/tampering MUST be caught as PLOT_RECEIPT_SHA_MISMATCH.
    _write_fake_png(plots / "REPRO-L1-01.png", b"clobbered-by-rogue-process")
    rec_drift = reconcile_plot_plan_with_disk(cdir)
    assert any("PLOT_RECEIPT_SHA_MISMATCH" in w for w in rec_drift["warnings"])
    with pytest.raises(ValueError, match="PLOT_RECEIPT_SHA_MISMATCH"):
        assert_plot_plan_fulfilled(cdir, strict=True)


def test_par01_zhu2025_not_misclassified_as_han2022_coal(tmp_path: Path) -> None:
    from itasca_geolab.plot.par01_adapter import discover_paper_crops, is_han2022_coal_case, render_par01_dynamic_from_extract

    cdir = tmp_path / "CMP_V03a_Zhu2025_par"
    _seed_zhu_like_case(cdir)
    crops = discover_paper_crops(cdir)
    # fig9_sensitivity must NOT hijack Han2022 fig9_10 slot or flip is_han2022_coal_case True!
    assert "fig9_10" not in crops
    assert is_han2022_coal_case(crops, [{"sj_broken": 0}]) is False

    out_png = cdir / "outputs" / "plots" / "PAR01_TEST.png"
    res = render_par01_dynamic_from_extract(
        cdir,
        out_png,
        conds=[("Dry_w000", cdir / "outputs" / "extract" / "Dry_w000", {})],
    )
    assert res is not None and out_png.is_file() and out_png.stat().st_size > 10_000


def test_tpl06_and_extract_compat_use_prepeak_ek_eb_and_csv_headers(tmp_path: Path) -> None:
    from itasca_geolab.plot.extract_compat import load_condition_metrics
    from itasca_geolab.plot.matrix_adapters import _resolve_tpl06_ek_prepeak_pct, render_tpl06_2x2_multicond

    cdir = tmp_path / "CMP_V03a_ek"
    _seed_zhu_like_case(cdir)
    sub = cdir / "outputs" / "extract" / "Dry_w000"
    m = load_condition_metrics(sub, "Dry_w000", {}, case_dir=cdir)
    assert m["ek_eb_prepeak_pct"] == pytest.approx(0.5213, abs=1e-3)
    assert m["ek_eb_boundary_final_pct"] == pytest.approx(0.5213, abs=1e-3)
    assert m["ek_eb_postpeak_final_pct"] == pytest.approx(1.4806, abs=1e-3)

    pct = _resolve_tpl06_ek_prepeak_pct(m, None)
    assert pct < 1.0 and pct == pytest.approx(0.5213, abs=1e-3)

    out_png = cdir / "outputs" / "plots" / "TPL06_TEST.png"
    res = render_tpl06_2x2_multicond(cdir, out_png, conds=[("Dry_w000", sub, {})])
    assert res is not None and out_png.is_file() and out_png.stat().st_size > 10_000


def test_rea151_blocks_all_7_cmp_v03a_render_failures() -> None:
    from itasca_geolab.code.rea151_linter import find_rea151_violations

    # Exact 6x failure from CMP_V03a jobs a316b759..677c6af9
    bad_chain = """import itasca as it
it.command("plot 'v2_pub' outline active off title active false title-job active false legend active false")
"""
    v1 = find_rea151_violations(bad_chain, filename="render_bad_chain.py")
    assert any(v["rule"] == "PFC9_PLOT_CHAINED_SUBCOMMANDS" and v["severity"] == "CRITICAL" for v in v1)

    # Exact 1x failure from CMP_V03a job 536df0d6
    bad_size = """import itasca as it
it.command("plot 'v2_pub' legend active true placement left size 22,40")
"""
    v2 = find_rea151_violations(bad_size, filename="render_bad_size.py")
    assert any(v["rule"] == "PFC9_PLOT_LEGEND_SIZE_RANGE" and v["severity"] == "CRITICAL" for v in v2)

    # Valid split commands & in-range size [25, 50] must pass cleanly
    good = """import itasca as it
it.command("plot 'v2_pub' outline active off")
it.command("plot 'v2_pub' title active false")
it.command("plot 'v2_pub' title-job active false")
it.command("plot 'v2_pub' legend active true placement left size 25,40")
"""
    v3 = find_rea151_violations(good, filename="render_good.py")
    assert not any(v["rule"] in ("PFC9_PLOT_CHAINED_SUBCOMMANDS", "PFC9_PLOT_LEGEND_SIZE_RANGE") for v in v3)
