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
    assert "size 25 32 16" in txt_f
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
    assert "porosity 0.2" in txt_p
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
