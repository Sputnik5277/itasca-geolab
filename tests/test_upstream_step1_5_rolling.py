"""Rolling /cross-verify regression suite for Upstream Step 1 -> Step 5 root-cause fixes."""
from __future__ import annotations

from pathlib import Path


def test_step1_backbone_flac_dp_and_pfc_dense_packing() -> None:
    from geolab_v2.admission import AdmissionPipeline
    from itasca_geolab.code.slot_compiler import compile_five_slot_script

    res_f = compile_five_slot_script(
        engine="flac3d",
        loading_mode="ucs",
        params={"constitutive_model": "drucker-prager", "r_front": 0.015, "sr_pct": 40.0},
        s3_plugins=["plugin_moisture_weakening"],
    )
    txt_f = res_f["script_text"]
    assert "zone cmodel assign drucker-prager" in txt_f
    assert "zone create cylindrical-shell" in txt_f and "fill on" in txt_f and "size 20 36 14 6" in txt_f
    assert "r_rad >= 0.015" in txt_f
    assert "math.exp(" in txt_f
    assert "position-z 0.0 0.20" not in txt_f

    res_p = compile_five_slot_script(
        engine="pfc3d",
        loading_mode="ucs",
        params={"r_front": 0.015, "sr_pct": 40.0},
        s3_plugins=["plugin_moisture_weakening"],
    )
    txt_p = res_p["script_text"]
    assert "porosity 0.15" in txt_p
    assert "_s1_trim_cylinder" in txt_p
    assert "lin_force (0,0,0) lin_mode 1" in txt_p
    assert "_s2_apply_het" in txt_p
    assert "math.exp(" in txt_p

    adm = AdmissionPipeline()
    assert adm.evaluate(product="flac3d", script_text=txt_f, operation="solve", language="dat").admitted
    assert adm.evaluate(product="pfc3d", script_text=txt_p, operation="solve", language="dat").admitted

    tpl = Path(r"D:\CodexSidecars\itasca-mcp\own-library\templates\template_pfc9_moisture_weakening_specimen.p3dat")
    if tpl.is_file():
        t = tpl.read_text(encoding="utf-8")
        assert "porosity 0.20" in t
        assert "porosity 0.36" not in t


def test_step2_calibrate_stage_and_micro_skeleton_guards(tmp_path: Path) -> None:
    from geolab_v2.admission import AdmissionPipeline
    from geolab_v2.mcp_server import build_v2_server

    # 1. Admission static guards: RED on loose PFC porosity=0.36 and coarse FLAC size 8 16 8
    adm = AdmissionPipeline()
    bad_pfc = adm.evaluate(
        product="pfc3d",
        script_text="program threads 8\nmodel new\nball distribute porosity 0.36 radius 0.0018 0.0024 box -0.025 0.025 -0.025 0.025 -0.05 0.05\n",
        operation="solve",
        language="dat",
    )
    assert not bad_pfc.admitted
    assert any(v.rule_id == "V2_PFC_POROSITY_TOO_HIGH" for v in bad_pfc.violations)

    bad_flac = adm.evaluate(
        product="flac3d",
        script_text="program threads 8\nmodel new\nmodel large-strain on\nzone create cylinder point 0 (0,0,0) point 1 (0,0.025,0) point 2 (0,0,0.1) point 3 (0.025,0,0) size 8 16 8\n",
        operation="solve",
        language="dat",
    )
    assert not bad_flac.admitted
    assert any(v.rule_id == "V2_FLAC_RADIAL_MESH_TOO_COARSE" for v in bad_flac.violations)

    # 2. MCP itasca_pipeline(stage="calibrate"): RED on porosity=0.35 / Z=7.86, GREEN on porosity=0.20 / Z=9.8 / het=0.30
    import asyncio
    mcp = build_v2_server()
    pipe_fn = asyncio.run(mcp.get_tool("itasca_pipeline")).fn

    targets = [{"name": "ucs_mpa", "target": 58.84, "tolerance": 0.05}]
    history = [{"params": {"pb_ten": 12.0e6}, "observed": {"ucs_mpa": 48.0}}]

    red = pipe_fn(
        stage="calibrate",
        case_id="CMP_CAL_TEST",
        params={
            "case_dir": str(tmp_path),
            "action": "propose",
            "skeleton": {"porosity": 0.35, "coordination_number": 7.86, "het_spread": 0.0},
            "targets": targets,
            "history": history,
            "param_to_metric": {"pb_ten": "ucs_mpa"},
        },
        write_outputs=False,
    )
    assert not red["ok"]
    assert "porosity" in str(red).lower()

    green = pipe_fn(
        stage="calibrate",
        case_id="CMP_CAL_TEST",
        params={
            "case_dir": str(tmp_path),
            "action": "propose",
            "skeleton": {"porosity": 0.20, "coordination_number": 9.8, "het_spread": 0.30},
            "targets": targets,
            "history": history,
            "param_to_metric": {"pb_ten": "ucs_mpa"},
        },
        write_outputs=False,
    )
    assert green["ok"]
    assert green["skeleton_guard"]["ok"]
    assert green["calibration"]["ok"]
    assert green["calibration"]["data"]["next_params"]["pb_ten"] > 12.0e6


def test_step3_wave_m1_4of4_ae_dthresh_and_table2_stresses(tmp_path: Path) -> None:
    import asyncio
    import csv
    import json
    from geolab_v2.mcp_server import build_v2_server
    from itasca_geolab.closeout.closeout_service import check_table2_stress_completeness
    from itasca_geolab.monitor.moment_tensor_ae import invert_cracks_to_ae_events
    from itasca_geolab.monitor.table2_stresses import extract_table2_characteristic_stresses

    # 1. Real V2 cracks_Dry_0pct.csv (read-only) with d_thresh=0.0025 recovers n_events >= 500 (vs 159 collapsed)
    real_csv = Path(r"D:\CodexSidecars\itasca-mcp\own-library\cases\CMP_V02_Ding2026_v2\outputs\sim\phase2_pfc3d\cracks_Dry_0pct.csv")
    if real_csv.is_file():
        with real_csv.open("r", encoding="utf-8") as fh:
            rows = [
                {k: (r[k] if k == "mode" else float(r[k])) for k in ("x", "y", "z", "nx", "ny", "nz", "radius", "opening", "slip", "mode", "age")}
                for r in csv.DictReader(fh)
            ]
        evs = invert_cracks_to_ae_events(rows, d_thresh=0.0025, dt_thresh=None, young_modulus=10.19e9, poisson_ratio=0.22)
        assert len(evs) >= 500, f"Expected >=500 AE events at d_thresh=2.5mm, got {len(evs)}"

    # 2. Table 2 characteristic stresses (nu, sigma_ci, sigma_cd, UCS, E)
    ss_rows = []
    for i in range(1, 21):
        eps = i * 0.0004
        sig = min(60.0, 10000.0 * eps) if i <= 15 else 60.0 - (i - 15) * 3.0
        # Lateral strain starts linear nu=0.22 then dilates after i=12 (sigma_cd)
        lat = -(0.22 * eps if i <= 12 else 0.22 * eps + 0.65 * (eps - 12 * 0.0004))
        crk = 0 if i < 7 else (i - 6) * 20
        ss_rows.append({"axial_stress_mpa": sig, "axial_strain": eps, "lateral_strain": lat, "crack_total": crk})
    t2 = extract_table2_characteristic_stresses(ss_rows)
    assert t2["ok"]
    assert 58.0 <= t2["ucs_mpa"] <= 62.0
    assert 9.5 <= t2["young_gpa"] <= 10.5
    assert t2["poisson_ratio"] is not None and 0.18 <= t2["poisson_ratio"] <= 0.26
    assert t2["sigma_ci_mpa"] is not None and 20.0 <= t2["sigma_ci_mpa"] <= 35.0
    assert t2["sigma_cd_mpa"] is not None and 40.0 <= t2["sigma_cd_mpa"] <= 56.0

    # 3. Closeout Table 2 completeness check catches missing nu/sigma_ci/sigma_cd
    p2_dir = tmp_path / "outputs" / "sim" / "phase2_pfc3d"
    p2_dir.mkdir(parents=True)
    (p2_dir / "phase2_summary.json").write_text(json.dumps({"conditions": [{"ucs_mpa": 57.3}]}), encoding="utf-8")
    chk = check_table2_stress_completeness(tmp_path)
    assert chk["checked"]
    assert set(chk["missing_fields"]) == {"poisson_ratio", "sigma_ci_mpa", "sigma_cd_mpa"}

    # 4. MCP stage="postprocess" defaults to CORE_WAVE_M1_MODULES 4/4 and returns table2_stresses
    ext_dir = tmp_path / "extract"
    ext_dir.mkdir()
    (ext_dir / "wave_m1_manifest.json").write_text(json.dumps({"step": 1000, "n_balls": 8000, "n_balls_c0": 0}), encoding="utf-8")
    (ext_dir / "cracks_dfn.csv").write_text(
        "x,y,z,nx,ny,nz,radius,opening,slip,mode,age\n0.01,0.01,0.05,1,0,0,0.0015,1e-5,0,tension,0.001\n",
        encoding="utf-8",
    )
    (ext_dir / "contacts.csv").write_text(
        "nx,ny,nz,fn,fs,fx,fy,fz,pb_state\n0,0,1,100.0,10.0,10.0,0.0,100.0,3\n1,0,0,50.0,5.0,50.0,5.0,0.0,3\n0,1,0,60.0,6.0,0.0,60.0,6.0,3\n",
        encoding="utf-8",
    )
    (ext_dir / "energies.json").write_text(
        json.dumps({"boundary_energy": 20.0, "strain_energy": 18.0, "kinetic_energy": 0.02, "slip_energy": 0.8, "damp_energy": 0.3}),
        encoding="utf-8",
    )
    mcp = build_v2_server()
    pipe_fn = asyncio.run(mcp.get_tool("itasca_pipeline")).fn
    res = pipe_fn(
        stage="postprocess",
        case_id="CMP_S3_TEST",
        params={"case_dir": str(tmp_path), "extract_dir": str(ext_dir), "render_plots": False, "stress_strain_rows": ss_rows},
        write_outputs=False,
    )
    assert res["ok"], res
    assert res["core_4of4_modules"] == ["ae", "rose_3d", "sff", "energy"]
    assert res["core_4of4_complete"]
    assert res["table2_stresses"]["ok"]
    assert res["table2_stresses"]["poisson_ratio"] is not None


def test_step4_contour_curve_peak_consistency_gate(tmp_path: Path) -> None:
    import json
    from itasca_geolab.closeout.closeout_service import check_contour_curve_peak_consistency

    ev_dir = tmp_path / "evidence"
    ev_dir.mkdir(parents=True)
    (ev_dir / "render-review.json").write_text(
        json.dumps({"peak_checks": [{"figure": "phase1_flac3d_imb40_sigma1.png", "contour_peak": 0.655, "curve_peak": 0.833}]}),
        encoding="utf-8",
    )
    red = check_contour_curve_peak_consistency(tmp_path, max_rel_diff_pct=10.0)
    assert red["checked"]
    assert len(red["mismatches"]) == 1
    assert red["mismatches"][0]["rel_diff_pct"] > 20.0
    assert any("contour_curve_peak_mismatch" in w for w in red["warnings"])

    (ev_dir / "render-review.json").write_text(
        json.dumps({"peak_checks": [{"figure": "phase1_flac3d_imb40_sigma1.png", "contour_peak": 0.810, "curve_peak": 0.833}]}),
        encoding="utf-8",
    )
    green = check_contour_curve_peak_consistency(tmp_path, max_rel_diff_pct=10.0)
    assert green["checked"]
    assert green["mismatches"] == []
    assert green["warnings"] == []
