"""Red->Green coupled E2E regression tests for Tri-Case Audit MCP fixes (D1-D8)."""
from __future__ import annotations

import json
from pathlib import Path


def test_d1_python_reset_state_ssot_and_probe_fabric_self_lint() -> None:
    """D1: Real Itasca 9.00.184 accepts bare 'python-reset-state false' and rejects program/model prefixes."""
    from itasca_geolab.code.rea151_linter import find_rea151_violations
    from itasca_geolab.monitor.hook_probe_registry import PROBE_REGISTRY
    from geolab_v2.drivers.gui_render_sidecar import GuiRenderSidecarDriver

    # 1. Valid 9.00.184 syntax must NOT trigger CRITICAL violation
    for fn in ("run.f3dat", "run.p3dat", "run.dat"):
        ok_v = find_rea151_violations("model new\npython-reset-state false\n", filename=fn)
        assert not [v for v in ok_v if v["severity"] == "CRITICAL"], f"{fn} false positive: {ok_v}"

    # 2. Invalid 'program python-reset-state' & 'model python-reset-state' MUST be caught CRITICAL
    for bad_cmd in ("program python-reset-state false\n", "model python-reset-state false\n"):
        for fn in ("run.f3dat", "run.p3dat"):
            bad_v = find_rea151_violations(bad_cmd, filename=fn)
            rules = {v["rule"] for v in bad_v if v["severity"] == "CRITICAL"}
            assert "FLAC3D_PYTHON_RESET_STATE_SCOPE" in rules, f"{bad_cmd!r} missed on {fn}: {bad_v}"

    # 3. Coupled check: M4 probe_force_chain_fabric hooks must pass linter & emit valid single-line python exec
    for eng, fn in (("pfc3d", "a.p3dat"), ("flac3d", "a.f3dat")):
        spec = PROBE_REGISTRY[("probe_force_chain_fabric", eng)]
        script = "model new\n" + "\n".join(spec.hooks.get("post_stop", ())) + "\n"
        assert "program python-reset-state" not in script
        assert "python-reset-state false" in script
        v = find_rea151_violations(script, filename=fn)
        crit = [x for x in v if x["severity"] == "CRITICAL"]
        assert not crit, f"M4 probe_force_chain_fabric({eng}) fails own linter: {crit}"

    # 4. Warm cleanup code in GuiRenderSidecarDriver must use valid python-reset-state false
    clean = GuiRenderSidecarDriver._build_warm_cleanup_code()
    assert "program python-reset-state" not in clean
    assert "python-reset-state false" in clean


def test_d2_flac3d_energy_probe_and_linter_tightening() -> None:
    """D2: FLAC3D energy requires 'zone mechanical energy active true' (not PFC 'model energy mechanical on')."""
    from itasca_geolab.code.rea151_linter import find_rea151_violations
    from itasca_geolab.monitor.hook_probe_registry import PROBE_REGISTRY

    # 1. M4 probe_energy_budget(flac3d) must emit valid FLAC3D 9.0 syntax and pass own linter
    spec = PROBE_REGISTRY[("probe_energy_budget", "flac3d")]
    pre = "\n".join(spec.hooks.get("pre_load", ()))
    assert "zone mechanical energy active true" in pre.lower()
    assert "model energy mechanical on" not in pre.lower()
    assert "mechanical energy-elastic" not in pre.lower()
    assert "fish history name '201'" in pre and "history id 201 fish" not in pre
    full_dat = "model new\nmodel large-strain off\n" + pre + "\n" + "\n".join(spec.hooks.get("post_stop", ())) + "\n"
    crit = [v for v in find_rea151_violations(full_dat, filename="t.f3dat") if v["severity"] == "CRITICAL"]
    assert not crit, f"probe_energy_budget(flac3d) fails own linter: {crit}"

    # 2. Using PFC 'model energy mechanical on' in FLAC3D before reading zone.mech.energy MUST still fail #63
    bad_f3 = "model new\nmodel energy mechanical on\nfish define _f\n  local e = zone.mech.energy.elastic(z)\nend\n"
    rules = {v["rule"] for v in find_rea151_violations(bad_f3, filename="bad.f3dat")}
    assert "FLAC3D_ENERGY_WITHOUT_ACTIVE" in rules, f"False negative on model energy mechanical on: {rules}"

    # 3. Invalid FLAC3D 'history id 201 mechanical energy-elastic' MUST be blocked (#65)
    bad_hist = "model new\nzone mechanical energy active true\nhistory id 201 mechanical energy-elastic\n"
    rules_h = {v["rule"] for v in find_rea151_violations(bad_hist, filename="bad_h.f3dat")}
    assert "FLAC3D_INVALID_ENERGY_HISTORY" in rules_h, f"Missed invalid FLAC3D energy history: {rules_h}"


def test_d4_new_static_rules_red_to_green() -> None:
    """D4: Catch ball.create kwargs, bare python block in .dat, and inline zonearray.vol()."""
    from itasca_geolab.code.rea151_linter import find_rea151_violations

    # 1. PFC9 ball.create kwargs
    bad_ball = "import itasca as it\nb = it.ball.create(radius=0.002, pos=(0,0,0))\n"
    assert "PFC9_BALL_CREATE_KWARGS" in {v["rule"] for v in find_rea151_violations(bad_ball, filename="gen.py")}
    ok_ball = "import itasca as it\nb = it.ball.create(0.002, (0,0,0))\n"
    assert "PFC9_BALL_CREATE_KWARGS" not in {v["rule"] for v in find_rea151_violations(ok_ball, filename="gen.py")}

    # 2. Bare 'python' block line in .f3dat/.dat (triggers NameError: name 'python' is not defined)
    bad_pyblk = "model new\npython\nimport os\nend\n"
    assert "ITASCA_BARE_PYTHON_BLOCK_IN_DAT" in {v["rule"] for v in find_rea151_violations(bad_pyblk, filename="a.f3dat")}
    ok_pyexec = "model new\npython exec(open(r'D:/a.py', encoding='utf-8').read())\n"
    assert "ITASCA_BARE_PYTHON_BLOCK_IN_DAT" not in {v["rule"] for v in find_rea151_violations(ok_pyexec, filename="a.f3dat")}

    # 3. zonearray.vol() in both .py and .f3dat
    for fn in ("a.py", "a.f3dat"):
        bad_vol = "import itasca as it\nv = it.zonearray.vol()\n"
        assert "FLAC3D_ZONEARRAY_GHOST_API" in {v["rule"] for v in find_rea151_violations(bad_vol, filename=fn)}


def test_stage1_cross_verify_m3_m4_assembled_scripts_zero_critical() -> None:
    """Stage 1 /cross-verify: REAL M3/M4 compile_five_slot_script for FLAC3D & PFC3D must pass rea151_linter with 0 CRITICAL."""
    from itasca_geolab.code.slot_compiler import compile_five_slot_script
    from itasca_geolab.code.rea151_linter import find_rea151_violations

    for eng, ext in (("flac3d", ".f3dat"), ("pfc3d", ".p3dat")):
        comp = compile_five_slot_script(
            engine=eng,
            loading_mode="ucs",
            s3_plugins=("plugin_moisture_weakening",),
            probe_ids=("probe_stress_strain", "probe_energy_budget", "probe_crack_dfn", "probe_force_chain_fabric"),
            case_id=f"SMOKE_CROSSVERIFY_{eng}",
        )
        script = comp.get("script_text") or comp.get("script") or comp.get("assembled_script") or ""
        assert script, f"Empty assembled script for {eng}"
        crit = [v for v in find_rea151_violations(script, filename=f"assembled{ext}") if v["severity"] == "CRITICAL"]
        assert not crit, f"M3/M4 assembled {eng} script failed own linter: {crit}"


def test_d3_flac3d_render_presets_and_rule64_coupled_with_stage1_linter() -> None:
    """Stage 2 /cross-verify coupled with Stage 1: ALL built-in render presets pass rea151_linter, and #64 blocks broken FLAC3D zone syntax."""
    from geolab_v2.case_bridge import VALID_V2_PRESETS, build_v2_preset_render_code
    from geolab_v2.drivers.gui_render_sidecar import GuiRenderSidecarDriver
    from itasca_geolab.code.rea151_linter import find_rea151_violations

    # 1. #64 catches exact crashed commands from CMP_V02_v3 (6ae5a343, 6d8a2ad1) & V04 (f35278ca, 996fd65f)
    for bad_cmd in (
        "plot 'v2_pub' item create zone active on contour stress quantity maximum color-options scaled ramp blue-white-red\n",
        "plot 'v2_pub' item create zone active on contour stress quantity maximum ramp blue-white-red\n",
        "plot 'v2_pub' item create zone active on color-by state\n",
        "plot 'v2_pub' item create zone active on label state cut plane origin (0,0,0) normal (0,1,0)\n",
    ):
        rules = {v["rule"] for v in find_rea151_violations(bad_cmd, filename="render.f3dat")}
        assert "FLAC3D_PLOT_INVALID_ZONE_SYNTAX" in rules, f"#64 missed: {bad_cmd}"

    # 2. #64 must NOT false-positive on PFC3D ball color-options/blue-white-red or valid FLAC3D zone syntax
    ok_pfc_ball = "plot 'v2_pub' item create ball active on color-by numeric-attribute 'extra' 1 color-options scaled ramp blue-white-red\n"
    assert "FLAC3D_PLOT_INVALID_ZONE_SYNTAX" not in {v["rule"] for v in find_rea151_violations(ok_pfc_ball, filename="render.p3dat")}
    ok_flac_zone = "plot 'v2_pub' item create zone active on contour stress quantity maximum method average ramp rainbow range group 'keep_3q' slot 'v2_cutaway'\n"
    assert "FLAC3D_PLOT_INVALID_ZONE_SYNTAX" not in {v["rule"] for v in find_rea151_violations(ok_flac_zone, filename="render.f3dat")}

    # 3. COUPLED GATE: Every built-in preset across ALL 5 engines + default/cleanup code must pass Stage 1+2 linter with 0 CRITICAL!
    for prod, presets in VALID_V2_PRESETS.items():
        for preset in presets:
            code = build_v2_preset_render_code(prod, preset, "C:/a.sav", "C:/a.png", "Title")
            # Strip expected model restore inside GUI bridge python (which runs in bridge MainThreadExecutor, not console call)
            vs = [
                v for v in find_rea151_violations(code, filename=f"{prod}_{preset}.py")
                if v["severity"] == "CRITICAL" and v["rule"] != "PFC9_EMBEDDED_PY_MODEL_RESET"
            ]
            assert not vs, f"Built-in preset {prod}/{preset} failed linter: {vs}"

    # Verify flac_s1_cutaway & flac_s3_cutaway & flac_plastic use valid FLAC3D 9.00.184 syntax
    s1_code = build_v2_preset_render_code("flac3d", "flac_s1_cutaway", "C:/a.sav", "C:/a.png", "S1")
    s3_code = build_v2_preset_render_code("flac3d", "flac_s3_cutaway", "C:/a.sav", "C:/a.png", "S3")
    pl_code = build_v2_preset_render_code("flac3d", "flac_plastic", "C:/a.sav", "C:/a.png", "PL")
    assert "ramp rainbow" in s1_code and "color-options" not in s1_code
    assert "quantity minimum" in s3_code and "ramp rainbow" in s3_code
    assert "label state" in pl_code and "color-by state" not in pl_code


def test_d5_post_export_gui_crash_classification(tmp_path: Path) -> None:
    """D5: Classify WinError 10054 after valid PNG write as POST_EXPORT_GUI_CRASH without swallowing error."""
    import struct
    from geolab_v2.drivers.gui_render_sidecar import GuiRenderSidecarDriver

    valid_png = tmp_path / "ok.png"
    # Minimal valid PNG header with IHDR 2400x1600
    ihdr_data = struct.pack(">IIBBBBB", 2400, 1600, 8, 2, 0, 0, 0)
    valid_png.write_bytes(b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + ihdr_data + b"\x00\x00\x00\x00")

    diag_post = GuiRenderSidecarDriver._classify_sidecar_crash(
        valid_png, "ConnectionResetError: [WinError 10054] remote host closed connection"
    )
    assert diag_post["crash_stage"] == "POST_EXPORT_GUI_CRASH"
    assert diag_post["png_valid_on_disk"] is True
    assert diag_post["png_width"] == 2400 and diag_post["png_height"] == 1600

    missing_png = tmp_path / "missing.png"
    diag_pre = GuiRenderSidecarDriver._classify_sidecar_crash(missing_png, "ConnectionResetError: [WinError 10054]")
    assert diag_pre["crash_stage"] == "PRE_EXPORT_CRASH"
    assert diag_pre["png_valid_on_disk"] is False


def test_d6_full_mode_requires_auditor_verdict_and_enforces_2x_redline(tmp_path: Path) -> None:
    """D6: mode='full' requires auditor_verdict.json, and >2x / Tier-3 breaches veto unless certified in numeric_counterproof."""
    from geolab_v2.rsi_live_hook import evaluate_auditor_verdict
    from itasca_geolab.closeout.assertions import check_error_tiers_and_2x_redline

    # 1. Missing auditor_verdict.json in full mode -> BLOCKING_FAIL veto
    cdir = tmp_path / "V09_MissingAuditor"
    (cdir / "evidence").mkdir(parents=True)
    res_miss = evaluate_auditor_verdict(cdir, require_present=True)
    assert res_miss["vetoed"] is True
    assert res_miss["effective_verdict"] == "BLOCKING_FAIL"
    assert "auditor_verdict_missing_in_full_mode" in res_miss["reasons"]

    # 2. >2x sigma1_peak breach (like CMP_V02_v3 1.42 vs 0.60 MPa = 2.37x) WITHOUT counterproof -> VETOED
    summary_2x = {
        "case_id": "V09_Test",
        "product": "flac3d",
        "dry_ucs_err_pct": 1.15,
        "flac3d_summary": {"imb_40pct": {"sigma1_peak_mpa": 1.42, "target_sigma1_peak_mpa": 0.60}},
    }
    chk_uncert = check_error_tiers_and_2x_redline(summary_2x, product="flac3d", auditor_doc=None)
    assert chk_uncert["vetoed"] is True
    assert any("2.37x" in r for r in chk_uncert["reasons"])

    # 3. Same >2x breach WITH certified PASS_WITH_PAPER_DISCREPANCY + numeric_counterproof covering sigma1_peak -> PASS
    aud_cert = {
        "schema_version": "auditor_verdict.v1",
        "verdict": "PASS_WITH_PAPER_DISCREPANCY",
        "disc_confirmed": True,
        "numeric_counterproof": {
            "sigma1_peak_dilation": "Associated flow q_psi=q_phi produces sigma1_peak=1.42 MPa vs COMSOL 0.60 MPa (2.37x)."
        },
    }
    chk_cert = check_error_tiers_and_2x_redline(summary_2x, product="flac3d", auditor_doc=aud_cert)
    assert chk_cert["vetoed"] is False
    assert len(chk_cert["certified_outliers"]) == 1

    # 4. Tier-2 dry benchmark FLAC > 3.0% breach -> VETOED
    chk_dry = check_error_tiers_and_2x_redline({"product": "flac3d", "dry_ucs_err_pct": 4.2}, product="flac3d")
    assert chk_dry["vetoed"] is True


def test_d8_sff_anisotropy_plot_long_label_no_clip_real_png(tmp_path: Path) -> None:
    """D8a: Real render_sff_coordination_figure with 29-char label produces valid non-empty PNG without error."""
    from itasca_geolab.plot.sff_anisotropy_plot import render_sff_coordination_figure

    spec = {
        "items": [
            {
                "case_label": "CMP_V02_Ding2026_v3 (Imb 40%)",
                "sff": {"a_c": 0.12, "a_n": 0.45, "a_t": 0.18, "contrib_ac": 0.048, "contrib_an": 0.18, "contrib_at": 0.108, "eta_sff": 0.336},
                "coordination": {
                    "c_n": 9.8,
                    "c_m": 10.6,
                    "slip_ratio_pct": 14.2,
                    "rattler_pct": 0.5,
                    "coord_prob": {0: 0.005, 6: 0.12, 10: 0.55, 12: 0.325},
                },
            }
        ]
    }
    out_png = tmp_path / "sff_long_label.png"
    res = render_sff_coordination_figure(spec, out_png)
    assert out_png.is_file() and res["size_bytes"] > 10_000


def test_d6_e2e_run_v2_case_closeout_full_pipeline_enforces_auditor_and_2x(tmp_path: Path) -> None:
    """Real E2E integration: run_v2_case_closeout(mode='full') with plot_execution_receipt.json vetoes missing auditor_verdict.json and uncertified >2x."""
    from PIL import Image
    from geolab_v2.case_bridge import run_v2_case_closeout

    cases_root = tmp_path / "cases"
    cdir = cases_root / "CMP_V99_E2E_D6"
    (cdir / "outputs" / "plots").mkdir(parents=True)
    (cdir / "evidence").mkdir(parents=True)
    im = Image.new("RGB", (800, 600), (255, 255, 255))
    for x in range(100, 700):
        for y in range(100, 500):
            im.putpixel((x, y), (20, 80, 160))
    im.save(cdir / "outputs" / "plots" / "fig1.png")
    (cdir / "outputs" / "plots" / "fig1.p3prj").write_text("prj", encoding="utf-8")
    (cdir / "outputs" / "plot_execution_receipt.json").write_text(json.dumps({"ok": True, "l1_1to1_coverage_pct": 100.0}), encoding="utf-8")
    (cdir / "evidence" / "render-review.json").write_text(json.dumps({"user_figures": {"fig1.png": {"status": "PASS"}}}), encoding="utf-8")
    (cdir / "evidence" / "autoloop-closeout.json").write_text("{}", encoding="utf-8")
    (cdir / "outputs" / "results_summary.json").write_text(
        json.dumps({"case_id": "CMP_V99_E2E_D6", "product": "flac3d", "peak_stress_mpa": 58.6, "sigma1_peak_mpa": 1.42, "target_sigma1_peak_mpa": 0.60}),
        encoding="utf-8",
    )

    # 1. Missing auditor_verdict.json -> VETOED by both D6a (missing auditor) and D6b (2.37x uncertified)
    r_miss = run_v2_case_closeout("CMP_V99_E2E_D6", mode="full", write_back=False, cases_root=cases_root, db_path=tmp_path / "wf.sqlite3")
    assert r_miss["accepted"] is False
    warns = r_miss.get("closeout_warnings") or (r_miss.get("closeout") or {}).get("closeout_warnings") or []
    assert any("auditor_verdict_missing_in_full_mode" in w for w in warns), r_miss
    assert any("2.37x" in w for w in warns), r_miss

    # 2. Add certified PASS_WITH_PAPER_DISCREPANCY covering sigma1_peak -> ACCEPTED!
    (cdir / "evidence" / "auditor_verdict.json").write_text(
        json.dumps({
            "schema_version": "auditor_verdict.v1",
            "case_id": "CMP_V99_E2E_D6",
            "verdict": "PASS_WITH_PAPER_DISCREPANCY",
            "disc_confirmed": True,
            "ocr_source_coords": ["Table 3 L246"],
            "numeric_counterproof": {"sigma1_peak": "Associated flow q_psi=q_phi yields 1.42 vs 0.60 MPa (2.37x)."},
            "figure_jpg_check": "All 1 PNGs verified via native read_file.",
            "bypassed_mcp": False,
            "ocr_4node_checked": True,
            "p0_falsification_cleared": True,
            "blocking_reasons": [],
        }),
        encoding="utf-8",
    )
    r_ok = run_v2_case_closeout("CMP_V99_E2E_D6", mode="full", write_back=False, cases_root=cases_root, db_path=tmp_path / "wf.sqlite3")
    assert r_ok["accepted"] is True, r_ok
