"""Golden native-recipe in-memory regression + S3 P0/P1 red->green guards (Scheme A)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest


def _compile_and_admit(engine: str, loading_mode: str, s3_plugins: tuple[str, ...] = ("plugin_moisture_weakening",)):
    from geolab_v2.admission import AdmissionPipeline
    from itasca_geolab.code.slot_compiler import compile_five_slot_script

    res = compile_five_slot_script(
        engine=engine,
        loading_mode=loading_mode,
        s3_plugins=list(s3_plugins),
        case_dir=None,
    )
    adm = AdmissionPipeline().evaluate(
        product=engine,
        script_text=res["script_text"],
        operation="solve",
        record_decision=False,
    )
    return res, adm


def test_scheme_a_golden_native_recipes_admitted_and_bts_radial_axis() -> None:
    """Scheme A (~80ms): 4 core native recipes pass AdmissionPipeline cleanly & use correct radial plane."""
    from itasca_geolab.code.rule_catalog import RULE_CATALOG

    # 1. PFC3D UCS -> x^2 + y^2, zero CRITICAL, zero Rule #73
    res_pfc_ucs, adm_pfc_ucs = _compile_and_admit("pfc3d", "ucs")
    assert adm_pfc_ucs.admitted, f"PFC3D UCS rejected: {adm_pfc_ucs.violations}"
    assert "comp.x(pos) * comp.x(pos) + comp.y(pos) * comp.y(pos)" in res_pfc_ucs["script_text"]
    assert adm_pfc_ucs.lineage_receipt["rea151_rules_evaluated"] == len(RULE_CATALOG)
    assert adm_pfc_ucs.lineage_receipt["rules_evaluated"] >= len(RULE_CATALOG)
    assert not any(v.rule_id == "PFC9_PB_STRENGTH_ONLY_NO_STIFFNESS" for v in adm_pfc_ucs.violations)

    # 2. PFC3D BTS -> x^2 + z^2 (disc axis is Y)
    res_pfc_bts, adm_pfc_bts = _compile_and_admit("pfc3d", "bts")
    assert adm_pfc_bts.admitted, f"PFC3D BTS rejected: {adm_pfc_bts.violations}"
    assert "comp.x(pos) * comp.x(pos) + comp.z(pos) * comp.z(pos)" in res_pfc_bts["script_text"]
    assert "comp.x(pos) * comp.x(pos) + comp.y(pos) * comp.y(pos)" not in res_pfc_bts["script_text"]

    # 3. FLAC3D BTS -> x^2 + z^2 & dead _s5_flac_isrm removed
    res_flac_bts, adm_flac_bts = _compile_and_admit("flac3d", "bts")
    assert adm_flac_bts.admitted, f"FLAC3D BTS rejected: {adm_flac_bts.violations}"
    assert "comp.x(pos) * comp.x(pos) + comp.z(pos) * comp.z(pos)" in res_flac_bts["script_text"]
    assert "comp.x(pos) * comp.x(pos) + comp.y(pos) * comp.y(pos)" not in res_flac_bts["script_text"]
    assert "comp.x(gpos) * comp.x(gpos) + comp.z(gpos) * comp.z(gpos)" in res_flac_bts["script_text"]
    assert "comp.x(gpos) * comp.x(gpos) + comp.y(gpos) * comp.y(gpos)" not in res_flac_bts["script_text"]
    assert "zone reflect normal (1,0,0)" in res_flac_bts["script_text"]
    assert "zone reflect normal (0,0,1)" in res_flac_bts["script_text"]
    assert "zone gridpoint merge" in res_flac_bts["script_text"]
    assert "_s5_flac_isrm" not in res_flac_bts["script_text"]
    assert "s5_isrm_sign" not in res_flac_bts["script_text"]

    # 4. FLAC3D Triaxial -> x^2 + y^2 & dead _s5_flac_isrm removed
    res_flac_tri, adm_flac_tri = _compile_and_admit("flac3d", "triaxial")
    assert adm_flac_tri.admitted, f"FLAC3D Triaxial rejected: {adm_flac_tri.violations}"
    assert "comp.x(pos) * comp.x(pos) + comp.y(pos) * comp.y(pos)" in res_flac_tri["script_text"]
    assert "_s5_flac_isrm" not in res_flac_tri["script_text"]


def test_p0_2_supervisor_dual_host_lock_non_conflict_exception_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """P0-2: Non-DualHostLockConflict exception (e.g. ValueError on corrupt expires_at) must reject submit."""
    import itasca_geolab.code.dual_host_lock as dhl
    from geolab_v2.supervisor import OutOfProcessSupervisor

    def _boom(*args: Any, **kwargs: Any) -> None:
        raise ValueError("invalid literal for float(): 'corrupt_ts'")

    monkeypatch.setattr(dhl, "assert_host_lock_available", _boom)
    sup = OutOfProcessSupervisor(runtime_dir=tmp_path / "rt", enforce_dual_host_lock=True)
    res = sup.submit_job(
        product="pfc3d",
        script_text="model new\nmodel deterministic on\n",
        operation="solve",
        work_dir=tmp_path / "work",
    )
    assert res["admitted"] is False
    assert res["job_id"] is None
    assert "ADMISSION_REJECTED" in str(res.get("error", {}).get("code", ""))
    assert "corrupt_ts" in str(res.get("error", {}).get("message", ""))


def test_p1_5_admission_flac3d_bts_y_axis_cylinder_coarse_mesh_blocked() -> None:
    """P1-5: FLAC3D BTS cylinder (point 3 along Z: (0, -0.0125, 0.025)) with size 10 must be blocked."""
    from geolab_v2.admission import AdmissionPipeline

    script = (
        "model new\n"
        "zone create cylinder point 0 (0,-0.0125,0) point 1 (0,0.0125,0) "
        "point 2 (0.025,-0.0125,0) point 3 (0,-0.0125,0.025) size 10 8 10\n"
        "model solve cycles 100\n"
    )
    adm = AdmissionPipeline().evaluate(
        product="flac3d",
        script_text=script,
        operation="solve",
        record_decision=False,
    )
    assert adm.admitted is False
    assert any(v.rule_id == "V2_FLAC_RADIAL_MESH_TOO_COARSE" for v in adm.violations)


def test_p1_3_admission_corrupt_assembly_manifest_fails_closed(tmp_path: Path) -> None:
    """P1-3: Corrupt assembly_manifest.json must fail-closed instead of silently skipping phase gates."""
    from geolab_v2.admission import AdmissionPipeline

    am = tmp_path / "assembly_manifest.json"
    am.write_text("{broken json!!!", encoding="utf-8")
    adm = AdmissionPipeline().evaluate(
        product="pfc3d",
        script_text="model new\nmodel deterministic on\n",
        work_dir=tmp_path,
        operation="solve",
        record_decision=False,
    )
    assert adm.admitted is False
    assert any(v.rule_id == "ASSEMBLY_MANIFEST_CORRUPT" for v in adm.violations)


def test_c1_rule73_critical_and_rule74_warning() -> None:
    """C1=A: Rule #73 upgraded to CRITICAL (blocks check_rea151_gate); Rule #74 remains WARNING."""
    from itasca_geolab.code.rea151_linter import check_rea151_gate, find_rea151_violations
    from itasca_geolab.code.rule_catalog import RULE_CATALOG

    by_rule = {r["rule"]: r for r in RULE_CATALOG}
    assert by_rule["PFC9_PB_STRENGTH_ONLY_NO_STIFFNESS"]["severity"] == "CRITICAL"
    assert by_rule["PERF_CONTACT_LIST_IN_STEP_LOOP"]["severity"] == "WARNING"

    py_bad = (
        "import itasca as it\n"
        "for c in it.contact.list('ball-ball'):\n"
        "    c.set_prop('pb_coh', 12.0e6)\n"
        "    c.set_prop('pb_ten', 6.0e6)\n"
    )
    viols = [v for v in find_rea151_violations(py_bad, filename="weaken.py") if v["rule"] == "PFC9_PB_STRENGTH_ONLY_NO_STIFFNESS"]
    assert len(viols) == 1 and viols[0]["severity"] == "CRITICAL"
    with pytest.raises(ValueError, match="PFC9_PB_STRENGTH_ONLY_NO_STIFFNESS"):
        check_rea151_gate(py_bad, filename="weaken.py")


def test_c2_mcp_server_defaults_and_require_audit_gallery_exposed() -> None:
    """C2=A: mcp_server restores require_native_3c default=True & exposes require_audit_gallery=False."""
    mcp_src = (Path(__file__).resolve().parents[1] / "src" / "geolab_v2" / "mcp_server.py").read_text(encoding="utf-8")
    assert 'bool(p.get("require_native_3c", True))' in mcp_src
    assert 'bool(p.get("require_native_3c", False))' not in mcp_src
    assert "require_audit_gallery: bool = False" in mcp_src
    assert "require_audit_gallery=require_audit_gallery" in mcp_src


def test_c3_and_p1_3_conditional_closeout_gates_and_corrupt_metadata_warning(tmp_path: Path) -> None:
    """C3=A + P1-3: Product-driven conditional closeout gates veto failing physics/gradient/midline artifacts and warn on corrupt v2_manifest."""
    from geolab_v2.case_bridge import run_v2_case_closeout

    cases_root = tmp_path / "cases"
    cdir = cases_root / "SMOKE_C3_CONDITIONAL"
    out_dir = cdir / "outputs"
    ev_dir = cdir / "evidence"
    out_dir.mkdir(parents=True)
    ev_dir.mkdir(parents=True)
    (ev_dir / "autoloop-closeout.json").write_text(json.dumps({"accepted": True, "status": "PASS"}), encoding="utf-8")
    (out_dir / "results_summary.json").write_text(
        json.dumps({
            "case_id": "SMOKE_C3_CONDITIONAL",
            "product": "pfc3d",
            "ucs_mpa": 25.0,
            "peak_stress_mpa": 25.0,
            "crack_total": 120,
            "e_eff_gpa": 7.5,
            "mode": "headless_numeric",
            "verdict": "PASS",
            "physical_checks": {"quasi_static_ok": True, "sign_convention": "ISRM_compression_positive"},
        }),
        encoding="utf-8",
    )

    # 1. Corrupt v2_manifest.json must emit explicit warning (never silent swallow)
    (out_dir / "v2_manifest.json").write_text("{not valid json", encoding="utf-8")
    r_base = run_v2_case_closeout(
        "SMOKE_C3_CONDITIONAL",
        cases_root=cases_root,
        mode="headless_numeric",
        write_back=False,
        db_path=tmp_path / "wf.sqlite3",
    )
    warns = r_base.get("closeout_warnings") or []
    assert any("v2_manifest.json" in str(w) for w in warns), f"Expected corrupt manifest warning, got {warns}"
    assert "conditional_physics_gates" not in r_base or not r_base["conditional_physics_gates"].get("checked")

    # Clean v2_manifest.json -> baseline must PASS before conditional gates trigger
    (out_dir / "v2_manifest.json").write_text(json.dumps({"runs": [{"product": "pfc3d"}]}), encoding="utf-8")
    r_clean = run_v2_case_closeout(
        "SMOKE_C3_CONDITIONAL",
        cases_root=cases_root,
        mode="headless_numeric",
        write_back=False,
        db_path=tmp_path / "wf.sqlite3",
    )
    assert r_clean["accepted"] is True, f"Clean baseline should pass: {r_clean}"
    assert "conditional_physics_gates" not in r_clean

    # 2. Failing yu2026_physics_metrics.json must VETO closeout
    (out_dir / "yu2026_physics_metrics.json").write_text(
        json.dumps({
            "pre_load_audit": {"reseat_diff": 3},
            "quasi_static": {"max_ek_over_es_pct": 0.12},
            "energy_7ch": {
                "boundary_work": 100.0, "strain_linear": 20.0, "strain_pb": 30.0,
                "slip_energy": 10.0, "dashpot_energy": 5.0, "damp_energy": 5.0, "kinetic_energy": 0.05,
            },
            "balance_check": {"peak_mpa_csv": 25.0, "peak_mpa_summary": 25.0, "Nf_csv_end": 100, "Nf_cracks_len": 100},
        }),
        encoding="utf-8",
    )
    r_yu = run_v2_case_closeout(
        "SMOKE_C3_CONDITIONAL",
        cases_root=cases_root,
        mode="headless_numeric",
        write_back=False,
        db_path=tmp_path / "wf.sqlite3",
    )
    assert r_yu["accepted"] is False
    assert r_yu["conditional_physics_gates"]["yu2026_physics"]["ok"] is False
    (out_dir / "yu2026_physics_metrics.json").unlink()

    # 3. Failing gradient_convergence.json must VETO closeout
    (out_dir / "gradient_convergence.json").write_text(
        json.dumps({
            "coarse_metrics": {"e_eff_gpa": 10.0, "sigma1_max_mpa": 1.0},
            "fine_metrics": {"e_eff_gpa": 10.05, "sigma1_max_mpa": 2.0},
        }),
        encoding="utf-8",
    )
    r_grad = run_v2_case_closeout(
        "SMOKE_C3_CONDITIONAL",
        cases_root=cases_root,
        mode="headless_numeric",
        write_back=False,
        db_path=tmp_path / "wf.sqlite3",
    )
    assert r_grad["accepted"] is False
    assert r_grad["conditional_physics_gates"]["gradient_convergence"]["all_converged"] is False
    (out_dir / "gradient_convergence.json").unlink()

    # 4. Failing midline_interface.json must VETO closeout
    (out_dir / "midline_interface.json").write_text(
        json.dumps({
            "r_mm": [0.0, 5.0, 10.0, 20.0],
            "sigma1_mpa": [0.25, 0.20, 0.15, 0.10],
            "is_uniform_wet": True,
        }),
        encoding="utf-8",
    )
    r_mid = run_v2_case_closeout(
        "SMOKE_C3_CONDITIONAL",
        cases_root=cases_root,
        mode="headless_numeric",
        write_back=False,
        db_path=tmp_path / "wf.sqlite3",
    )
    assert r_mid["accepted"] is False
    assert r_mid["conditional_physics_gates"]["midline_interface"]["ok"] is False


def test_contact_rose_3d_uniform_quads_zero_mplot3d_overflow(tmp_path: Path) -> None:
    """Prevent matplotlib 3.11+ Poly3DCollection mixed 3/4-vertex np.empty heap garbage overflow."""
    import warnings
    from itasca_geolab.monitor.wave_m1_runner import load_contacts_csv
    from itasca_geolab.plot.contact_rose_3d_plot import (
        build_contact_rose_3d_spec,
        build_rose_3d_polygons,
        render_contact_rose_3d_suite,
    )
    from tests.test_wave_m1_mcp_runner import _seed_extract_dir

    ext = _seed_extract_dir(tmp_path / "ext")
    sp = build_contact_rose_3d_spec(load_contacts_csv(ext / "contacts.csv"), case_label="StressTest")
    polys, vals = build_rose_3d_polygons(sp["all_rose"], include_walls=True)
    assert polys and len(polys) == len(vals)
    assert all(len(poly) == 4 for poly in polys), "All 3D rose polygons must be uniform 4-vertex quads"

    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        for i in range(10):
            res = render_contact_rose_3d_suite([sp, sp], tmp_path / f"rose_{i}.png")
            assert res["size_bytes"] > 10_000


def test_rule80_flac3d_quarter_cylinder_no_reflect_negative_range_red_green() -> None:
    """Rule #80: quarter-cylinder without zone reflect + negative axis range must be CRITICAL; reflected 360-deg passes."""
    from itasca_geolab.code.rea151_linter import check_rea151_gate, find_rea151_violations
    from itasca_geolab.code.rule_catalog import RULE_CATALOG

    assert any(
        r["rule"] == "FLAC3D_CYLINDER_QUARTER_NO_REFLECT_NEGATIVE_RANGE" and r["severity"] == "CRITICAL"
        for r in RULE_CATALOG
    )

    bad_f3 = (
        "program threads 8\n"
        "model new\n"
        "model large-strain on\n"
        "zone create cylinder point 0 (0,0,0) point 1 (0.025,0,0) point 2 (0,0.025,0) point 3 (0,0,0.025) size 25 14 25\n"
        "zone face skin\n"
        "zone face group 'BotStrip' range position-z -0.025 -0.024 position-x -0.003 0.003\n"
    )
    viols = [
        v for v in find_rea151_violations(bad_f3, filename="bad_bts.f3dat")
        if v["rule"] == "FLAC3D_CYLINDER_QUARTER_NO_REFLECT_NEGATIVE_RANGE"
    ]
    assert len(viols) == 1 and viols[0]["severity"] == "CRITICAL"
    with pytest.raises(ValueError, match="FLAC3D_CYLINDER_QUARTER_NO_REFLECT_NEGATIVE_RANGE"):
        check_rea151_gate(bad_f3, filename="bad_bts.f3dat")

    good_f3 = (
        "program threads 8\n"
        "model new\n"
        "model large-strain on\n"
        "zone create cylinder point 0 (0,0,0) point 1 (0.025,0,0) point 2 (0,0.025,0) point 3 (0,0,0.025) size 25 14 25\n"
        "zone reflect normal (1,0,0)\n"
        "zone reflect normal (0,0,1)\n"
        "zone gridpoint merge\n"
        "zone face skin\n"
        "zone face group 'BotStrip' range position-z -0.025 -0.024 position-x -0.003 0.003\n"
    )
    assert not [
        v for v in find_rea151_violations(good_f3, filename="good_bts.f3dat")
        if v["rule"] == "FLAC3D_CYLINDER_QUARTER_NO_REFLECT_NEGATIVE_RANGE"
    ]
