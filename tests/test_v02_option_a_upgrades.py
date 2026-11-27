"""Coupled regression tests for Option A upgrades (A1 per-crack M0(age) & E(r), A2 O-grid 3D Poisson vgrad, A3 audit gallery builder & gate)."""
from __future__ import annotations

import math
from pathlib import Path

import pytest


# ---------------------------------------------------------------------------
# Stage A1: per-crack pure_slip M0(age) timeseries & local E(r) weighting
# ---------------------------------------------------------------------------

def test_a1_per_crack_m0_timeseries_distinct_from_union_find_cluster() -> None:
    from itasca_geolab.monitor.moment_tensor_ae import (
        compute_per_crack_m0_timeseries,
        invert_cracks_to_ae_events,
    )

    # Construct a macro-cluster where an early single large crack dominates cluster t_peak_m0,
    # while the bulk of micro-crack M0 release occurs later (post-peak).
    cracks = [
        {"x": 0.0, "y": 0.0, "z": 0.0, "nx": 0.0, "ny": 0.0, "nz": 1.0,
         "opening": 2.0e-5, "slip": 1.0e-5, "radius": 0.0020, "mode": "tension", "age": 0.0010},
    ]
    for i in range(12):
        cracks.append({
            "x": 0.0005 * (i % 3), "y": 0.0005 * (i // 3), "z": 0.0,
            "nx": 0.0, "ny": 0.0, "nz": 1.0,
            "opening": 1.2e-5, "slip": 0.6e-5, "radius": 0.0014,
            "mode": "tension", "age": 0.0090 + i * 0.00005,
        })

    events = invert_cracks_to_ae_events(cracks, d_thresh=0.05, dt_thresh=0.02, young_modulus=10.0e9)
    assert len(events) == 1
    assert events[0]["t_peak_m0"] == pytest.approx(0.0010)

    ts = compute_per_crack_m0_timeseries(
        cracks, n_bins=20, young_modulus=10.0e9, poisson_ratio=0.25, t_peak_stress=0.0080
    )
    assert ts["aggregation_scope"] == "per_crack_pure_slip"
    assert "t_peak_m0" in ts["distinct_from_cluster_metric"]
    assert "45 dB" in ts["distinct_from_cluster_metric"]
    assert ts["n_cracks_total"] == 13
    assert ts["n_cracks_in_window"] == 13
    assert len(ts["bin_t"]) == 20
    assert len(ts["m0_crack_rate"]) == 20
    assert ts["crack_cum"][-1] == 13
    assert ts["m0_crack_cum"][-1] == pytest.approx(ts["sum_m0_crack_nm"], rel=1e-9)
    # Per-crack peak M0 bin occurs in the dense post-peak burst (~0.009s), NOT collapsed to 0.001s
    assert ts["t_peak_m0_crack_s"] > 0.0085
    assert ts["lag_m0_crack_pct_of_tpeak"] > 0.0


def test_a1_per_crack_pure_slip_and_local_modulus_weighting() -> None:
    from itasca_geolab.monitor.moment_tensor_ae import (
        compute_per_crack_m0_timeseries,
        invert_cracks_to_ae_events,
    )

    # Wet outer shell (r >= 0.015 m) has half the modulus of dry core (5 GPa vs 10 GPa)
    cracks = [
        {"x": 0.002, "y": 0.0, "z": 0.0, "nx": 0.0, "ny": 0.0, "nz": 1.0,
         "opening": 5.0e-5, "slip": 1.0e-5, "radius": 0.0015, "mode": "shear", "age": 0.002},
        {"x": 0.020, "y": 0.0, "z": 0.0, "nx": 0.0, "ny": 0.0, "nz": 1.0,
         "opening": 5.0e-5, "slip": 1.0e-5, "radius": 0.0015, "mode": "shear", "age": 0.008},
    ]

    def e_local(x: float, y: float, z: float) -> float:
        r = math.hypot(x, y)
        return 5.0e9 if r >= 0.015 else 10.0e9

    ts_const = compute_per_crack_m0_timeseries(cracks, n_bins=10, young_modulus=10.0e9, shear_opening_mode="pure_slip")
    ts_raw = compute_per_crack_m0_timeseries(cracks, n_bins=10, young_modulus=10.0e9, shear_opening_mode="raw")
    ts_local = compute_per_crack_m0_timeseries(
        cracks, n_bins=10, young_modulus=10.0e9, shear_opening_mode="pure_slip", young_modulus_fn=e_local
    )
    # pure_slip zeroes spurious normal contact gap on shear cracks -> strictly smaller M0 than raw
    assert ts_const["sum_m0_crack_nm"] < ts_raw["sum_m0_crack_nm"]
    # Local E(r) halves the outer-shell crack M0 -> total is exactly 0.75x constant-E total
    assert ts_local["used_local_modulus_fn"] is True
    assert ts_local["sum_m0_crack_nm"] == pytest.approx(0.75 * ts_const["sum_m0_crack_nm"], rel=1e-9)

    # Coupled check: invert_cracks_to_ae_events also accepts young_modulus_fn
    ev_const = invert_cracks_to_ae_events([cracks[1]], young_modulus=10.0e9)
    ev_local = invert_cracks_to_ae_events([cracks[1]], young_modulus=10.0e9, young_modulus_fn=e_local)
    assert ev_local[0]["m0"] == pytest.approx(0.5 * ev_const[0]["m0"], rel=1e-9)


def test_a1_per_crack_rejects_invalid_inputs() -> None:
    from itasca_geolab.monitor.moment_tensor_ae import compute_per_crack_m0_timeseries

    with pytest.raises(ValueError):
        compute_per_crack_m0_timeseries([], n_bins=0)
    with pytest.raises(ValueError):
        compute_per_crack_m0_timeseries([], shear_opening_mode="bogus")
    with pytest.raises(ValueError):
        compute_per_crack_m0_timeseries(
            [{"x": 0.0, "y": 0.0, "z": 0.0, "age": 0.001, "slip": 1e-5}],
            young_modulus_fn=lambda x, y, z: -1.0,
        )
    empty = compute_per_crack_m0_timeseries([], n_bins=5)
    assert empty["n_cracks_total"] == 0
    assert empty["sum_m0_crack_nm"] == 0.0
    assert len(empty["bin_t"]) == 5


# ---------------------------------------------------------------------------
# Stage A2: O-grid triaxial Poisson-compatible linear velocity gradient init
# ---------------------------------------------------------------------------

def test_a2_flac3d_triaxial_poisson_vgrad_in_compiled_ucs_backbone() -> None:
    from itasca_geolab.code.slot_backbone import derive_backbone_computed_params
    from itasca_geolab.code.slot_backbone_flac_presets import render_flac_init_velocity_block
    from itasca_geolab.code.slot_compiler import compile_five_slot_script

    # Default mode remains axial for full backward compatibility
    p_axial = derive_backbone_computed_params(
        "flac3d", "ucs", {"load_vel": 2e-6, "height": 0.10, "poisson": 0.25}
    )
    assert p_axial["init_velocity_mode"] == "axial"
    assert p_axial["load_vgrad"] == pytest.approx(2e-5)
    assert p_axial["load_vgrad_lat"] == pytest.approx(5e-6)

    res_axial = compile_five_slot_script(
        engine="flac3d", loading_mode="ucs",
        params={"load_vel": 2e-6, "height": 0.10, "poisson": 0.25},
    )
    assert "zone gridpoint initialize velocity-z 0.0 gradient (0,0,-2e-05)" in res_axial["script_text"]
    assert "velocity-x 0.0 gradient" not in res_axial["script_text"]

    # Opt-in triaxial_poisson mode injects Poisson-compatible v_x, v_y alongside v_z
    res_tri = compile_five_slot_script(
        engine="flac3d", loading_mode="ucs",
        params={
            "load_vel": 2e-6,
            "height": 0.10,
            "poisson": 0.25,
            "init_velocity_mode": "triaxial_poisson",
        },
    )
    txt = res_tri["script_text"]
    assert "zone create cylindrical-shell" in txt and "fill on" in txt
    assert "zone gridpoint initialize velocity-z 0.0 gradient (0,0,-2e-05)" in txt
    assert "zone gridpoint initialize velocity-x 0.0 gradient (5e-06,0,0)" in txt
    assert "zone gridpoint initialize velocity-y 0.0 gradient (0,5e-06,0)" in txt


    # Coupled static gate: compiled triaxial_poisson script must pass rea151_linter with 0 blocking issues
    from itasca_geolab.code.rea151_linter import check_rea151_gate
    check_rea151_gate(txt, filename="ucs_triaxial_poisson.f3dat")

    # Shorthand boolean ogrid_poisson_vgrad=True promotes mode to triaxial_poisson
    res_short = compile_five_slot_script(
        engine="flac3d", loading_mode="triaxial",
        params={"load_vel": 2e-6, "height": 0.10, "poisson": 0.25, "ogrid_poisson_vgrad": True},
    )
    assert "zone gridpoint initialize velocity-x 0.0 gradient (5e-06,0,0)" in res_short["script_text"]

    # BTS disc does NOT emit uniaxial cylinder velocity gradient
    res_bts = compile_five_slot_script(
        engine="flac3d", loading_mode="bts",
        params={"load_vel": 2e-6, "height": 0.10, "poisson": 0.25, "init_velocity_mode": "triaxial_poisson"},
    )
    assert "velocity-x 0.0 gradient" not in res_bts["script_text"]

    # Invalid mode or non-physical Poisson ratio fails closed
    with pytest.raises(ValueError):
        render_flac_init_velocity_block("invalid_mode", load_vgrad=1e-5, load_vgrad_lat=2.5e-6)
    with pytest.raises(ValueError):
        derive_backbone_computed_params("flac3d", "ucs", {"poisson": 0.55})


# ---------------------------------------------------------------------------
# Stage A3: Generic 1:1 5-section single-file HTML Audit Gallery & fail-closed gate
# ---------------------------------------------------------------------------

_TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
    "+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _write_tiny_png(p: Path) -> Path:
    import base64
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(base64.b64decode(_TINY_PNG_B64))
    return p


def _sample_gallery_spec(tmp_path: Path) -> dict:
    orig_p = _write_tiny_png(tmp_path / "orig_fig07.png")
    repro_a = _write_tiny_png(tmp_path / "repro_fig07_crack.png")
    repro_b = _write_tiny_png(tmp_path / "repro_fig07_m0.png")
    return {
        "title": "Sample Paper 1:1 Audit Gallery",
        "case_id": "CMP_SAMPLE_TEST",
        "engine_label": "FLAC3D + PFC3D 9.00.184",
        "progress_summary": "1 / 1 PASS",
        "upgrade_ledger": {
            "summary_title": "Option A Upgrade Ledger",
            "badges": ["A1 per-crack M0(age)", "A2 O-grid 3D vgrad"],
            "boxes": [
                {"title": "Physical Closures", "items": ["imb77 max|sigma1|=0.0094 MPa <= 0.02 MPa"]},
            ],
        },
        "ae_metric_disclosure": {
            "honest_disclosure": (
                "Per-crack pure_slip M0(age) (t_peak_m0_crack_s) is explicitly distinguished from "
                "Union-Find macro-cluster t_peak_m0, and raw crack counts do NOT represent laboratory 45 dB AE ring-down counts."
            ),
            "distinguishes_per_crack_vs_cluster": True,
            "no_crack_count_as_45db_ringdown": True,
        },
        "figures": [
            {
                "fig_id": "fig07",
                "label": "Fig. 7",
                "title": "Uniform Saturation Stress-Time & AE Evolution",
                "subtitle": "Per-crack pure_slip M0(age) vs Crack Rate (150-bin)",
                "status": "done",
                "has_ae": True,
                "original_images": [
                    {"path": str(orig_p), "caption": "Original Fig. 7 (45 dB lab AE)", "alt": "Original Fig. 7"},
                ],
                "repro_views": [
                    {"view_id": "m0", "button_label": "Single-Crack M0(age)", "panel_title": "Per-crack pure_slip M0(age)", "path": str(repro_b), "caption": "Monotonic -75.5% decay", "alt": "Repro M0"},
                    {"view_id": "crack", "button_label": "Crack Rate", "panel_title": "150-bin Crack Rate", "path": str(repro_a), "caption": "Post-peak lag +3.51%~+10.14%", "alt": "Repro Crack"},
                ],
                "verdict_strip": [
                    {"label": "Monotonic Decay", "value": "-75.5%", "note": "Per-crack M0 peak rate"},
                    {"label": "Post-Peak Lag", "value": "10 / 10", "note": "All cases positive lag"},
                ],
                "sections": {
                    "deconstruction": {"left_title": "Original Layout", "left_items": ["3x2 panels, 0-100% Sr"], "right_title": "Data Audit", "right_items": ["6 uniform PFC3D timeseries"]},
                    "quantitative_table": {"headers": ["Case", "UCS (MPa)", "M0 Peak (N*m/bin)"], "rows": [["Dry 0%", "58.91", "2364.6"], ["Sat 100%", "29.90", "578.6"]]},
                    "trend_verdict": [{"criterion": "Post-peak lag", "status": "ok", "status_label": "PASS", "detail": "All cases exhibit post-peak burst"}],
                    "gap_root_cause": [{"severity": "mid", "title": "45 dB piezoelectric ring-down vs crack count", "detail": "Lab 45 dB counts are sensor thresholded; simulation reports per-crack M0(age) and cluster t_peak_m0 separately."}],
                    "mcp_boundary": [{"scope": "MCP Solvable", "status": "ok", "detail": "compute_per_crack_m0_timeseries exports per-crack M0(age) with local E(r)."}],
                },
                "falsification_bar": {
                    "falsifier": "If per-crack M0(age) peak shifts pre-peak under finer bins.",
                    "failure_condition": "Non-monotonic dry->sat M0 peak rate or missing 45 dB disclaimer.",
                    "unknowns": "[P2 Objective Boundary] Absolute acoustic sensor coupling attenuation.",
                },
            }
        ],
    }


def test_a3_build_audit_gallery_and_fail_closed_gate(tmp_path: Path) -> None:
    import hashlib
    import json
    from itasca_geolab.closeout.audit_gallery_builder import build_audit_gallery_html
    from itasca_geolab.closeout.audit_gallery_gate import evaluate_audit_gallery_closeout

    spec = _sample_gallery_spec(tmp_path)
    out_html = tmp_path / "outputs" / "audit_gallery.html"
    manifest_p = tmp_path / "outputs" / "audit_gallery_manifest.json"
    shot_d = _write_tiny_png(tmp_path / "evidence" / "pw_1440.png")
    shot_m = _write_tiny_png(tmp_path / "evidence" / "pw_390.png")

    res = build_audit_gallery_html(
        spec,
        output_html=out_html,
        emit_manifest=manifest_p,
        playwright_receipt={
            "1440x900": {"horizontal_overflow_px": 0, "table_wrap_max_overflow_px": 0, "console_errors": 0, "page_errors": 0, "screenshot": str(shot_d)},
            "390x844": {"horizontal_overflow_px": 0, "table_wrap_max_overflow_px": 0, "console_errors": 0, "page_errors": 0, "screenshot": str(shot_m)},
        },
        verification_receipt={"status": "PASS", "fail_count": 0},
    )
    assert out_html.is_file() and res["size_bytes"] > 1000
    assert manifest_p.is_file()
    html_txt = out_html.read_text(encoding="utf-8")
    assert "data:image/png;base64," in html_txt
    assert 'data-seg-group="fig07"' in html_txt

    gate_ok = evaluate_audit_gallery_closeout(tmp_path, require_present=True)
    assert gate_ok["checked"] is True
    assert gate_ok["ok"] is True, f"Expected PASS, got: {gate_ok}"
    assert gate_ok["vetoed"] is False

    # Fail-closed 1: horizontal overflow > 0 on mobile viewport must veto
    man = json.loads(manifest_p.read_text(encoding="utf-8"))
    man["playwright_receipt"]["390x844"]["horizontal_overflow_px"] = 12
    manifest_p.write_text(json.dumps(man, ensure_ascii=False), encoding="utf-8")
    gate_ovf = evaluate_audit_gallery_closeout(tmp_path, require_present=True)
    assert gate_ovf["ok"] is False and gate_ovf["vetoed"] is True
    assert any("overflow" in v for v in gate_ovf["violations"])

    # Fail-closed 2: missing one of the 5 sections in HTML must veto
    man["playwright_receipt"]["390x844"]["horizontal_overflow_px"] = 0
    manifest_p.write_text(json.dumps(man, ensure_ascii=False), encoding="utf-8")
    broken_html = html_txt.replace('data-section-key="mcp_boundary"', 'data-section-key="removed"')
    out_html.write_text(broken_html, encoding="utf-8")
    man["html_sha256"] = hashlib.sha256(broken_html.encode("utf-8")).hexdigest()
    manifest_p.write_text(json.dumps(man, ensure_ascii=False), encoding="utf-8")
    gate_sec = evaluate_audit_gallery_closeout(tmp_path, require_present=True)
    assert gate_sec["ok"] is False and any("mcp_boundary" in v for v in gate_sec["violations"])

    # Fail-closed 3: dishonest AE disclosure must veto
    out_html.write_text(html_txt, encoding="utf-8")
    man["html_sha256"] = res["html_sha256"]
    man["ae_metric_disclosure"]["no_crack_count_as_45db_ringdown"] = False
    manifest_p.write_text(json.dumps(man, ensure_ascii=False), encoding="utf-8")
    gate_ae = evaluate_audit_gallery_closeout(tmp_path, require_present=True)
    assert gate_ae["ok"] is False and any("45db" in v.lower() for v in gate_ae["violations"])


def test_a3_run_v2_case_closeout_wires_audit_gallery_gate(tmp_path: Path) -> None:
    import json
    from geolab_v2.case_bridge import run_v2_case_closeout
    from itasca_geolab.closeout.audit_gallery_builder import build_audit_gallery_html

    case_id = "SMOKE_AUDIT_GALLERY_GATE"
    cases_root = tmp_path / "cases"
    cdir = cases_root / case_id
    (cdir / "outputs").mkdir(parents=True, exist_ok=True)
    (cdir / "evidence").mkdir(parents=True, exist_ok=True)
    (cdir / "outputs" / "results_summary.json").write_text(
        json.dumps({"case_id": case_id, "product": "flac3d", "status": "ok", "peak_stress_mpa": 42.1}),
        encoding="utf-8",
    )
    (cdir / "evidence" / "verifier-audit.md").write_text("# Audit\nPASS\n", encoding="utf-8")
    (cdir / "evidence" / "autoloop-closeout.json").write_text(
        json.dumps({"case_id": case_id, "accepted": True}), encoding="utf-8"
    )
    spec = _sample_gallery_spec(cdir); spec["case_id"] = case_id
    shot_d = _write_tiny_png(cdir / "evidence" / "pw_1440.png")
    shot_m = _write_tiny_png(cdir / "evidence" / "pw_390.png")
    build_audit_gallery_html(
        spec,
        output_html=cdir / "outputs" / "audit_gallery.html",
        emit_manifest=cdir / "outputs" / "audit_gallery_manifest.json",
        playwright_receipt={
            "1440x900": {"horizontal_overflow_px": 0, "table_wrap_max_overflow_px": 0, "console_errors": 0, "page_errors": 0, "screenshot": str(shot_d)},
            "390x844": {"horizontal_overflow_px": 0, "table_wrap_max_overflow_px": 0, "console_errors": 0, "page_errors": 0, "screenshot": str(shot_m)},
        },
        verification_receipt={"status": "FAIL", "fail_count": 1},
    )

    out_fail = run_v2_case_closeout(
        case_id,
        mode="headless_numeric",
        write_back=False,
        cases_root=cases_root,
        db_path=tmp_path / "wf.sqlite3",
    )
    assert out_fail["audit_gallery_check"]["checked"] is True
    assert out_fail["audit_gallery_check"]["vetoed"] is True
    assert out_fail["accepted"] is False

    # Fix verification receipt to strict PASS -> real run_v2_case_closeout accepts!
    build_audit_gallery_html(
        spec,
        output_html=cdir / "outputs" / "audit_gallery.html",
        emit_manifest=cdir / "outputs" / "audit_gallery_manifest.json",
        playwright_receipt={
            "1440x900": {"horizontal_overflow_px": 0, "table_wrap_max_overflow_px": 0, "console_errors": 0, "page_errors": 0, "screenshot": str(shot_d)},
            "390x844": {"horizontal_overflow_px": 0, "table_wrap_max_overflow_px": 0, "console_errors": 0, "page_errors": 0, "screenshot": str(shot_m)},
        },
        verification_receipt={"status": "PASS", "fail_count": 0},
    )
    out_ok = run_v2_case_closeout(
        case_id,
        mode="headless_numeric",
        write_back=False,
        cases_root=cases_root,
        db_path=tmp_path / "wf.sqlite3",
    )
    assert out_ok["audit_gallery_check"]["checked"] is True
    assert out_ok["audit_gallery_check"]["ok"] is True
    assert out_ok["accepted"] is True


def test_a3_codex_redteam_hardening_blocks_all_5_bypasses(tmp_path: Path) -> None:
    """Red->Green proof closing all 5 heterogeneous Codex red-team HIGH findings."""
    import json
    from itasca_geolab.closeout.audit_gallery_builder import build_audit_gallery_html
    from itasca_geolab.closeout.audit_gallery_gate import evaluate_audit_gallery_closeout

    # 1. XSS attribute breakout via data_uri is rejected at build time AND gate time
    spec_xss = _sample_gallery_spec(tmp_path)
    spec_xss["figures"][0]["original_images"][0] = {
        "data_uri": 'data:image/png;base64,broken" onerror="alert(1)'
    }
    with pytest.raises(ValueError):
        build_audit_gallery_html(spec_xss)

    # 2. Invalid image magic bytes (e.g. AA==) rejected at build time
    spec_bad_img = _sample_gallery_spec(tmp_path)
    spec_bad_img["figures"][0]["original_images"][0] = {"data_uri": "data:image/png;base64,AA=="}
    with pytest.raises(ValueError):
        build_audit_gallery_html(spec_bad_img)

    # 3. Empty substantive section bodies rejected at build time
    spec_empty = _sample_gallery_spec(tmp_path)
    spec_empty["figures"][0]["sections"]["quantitative_table"] = {"headers": ["A"], "rows": []}
    with pytest.raises(ValueError):
        build_audit_gallery_html(spec_empty)

    # Build a valid case, then test gate-side defenses against tampering
    cdir = tmp_path / "case_tamper"
    spec = _sample_gallery_spec(cdir)
    out_html = cdir / "outputs" / "audit_gallery.html"
    man_p = cdir / "outputs" / "audit_gallery_manifest.json"
    shot_d = _write_tiny_png(cdir / "evidence" / "pw_1440.png")
    shot_m = _write_tiny_png(cdir / "evidence" / "pw_390.png")
    build_audit_gallery_html(
        spec,
        output_html=out_html,
        emit_manifest=man_p,
        playwright_receipt={
            "1440x900": {"horizontal_overflow_px": 0, "table_wrap_max_overflow_px": 0, "console_errors": 0, "page_errors": 0, "screenshot": str(shot_d)},
            "390x844": {"horizontal_overflow_px": 0, "table_wrap_max_overflow_px": 0, "console_errors": 0, "page_errors": 0, "screenshot": str(shot_m)},
        },
        verification_receipt={"status": "PASS", "fail_count": 0},
    )

    # 4a. Removing html_sha256 from manifest must FAIL CLOSED
    man = json.loads(man_p.read_text(encoding="utf-8"))
    man.pop("html_sha256")
    man_p.write_text(json.dumps(man, ensure_ascii=False), encoding="utf-8")
    g_nohash = evaluate_audit_gallery_closeout(cdir)
    assert g_nohash["ok"] is False and any("sha256" in v for v in g_nohash["violations"])

    # 4b. Fake text-file screenshot must FAIL CLOSED
    fake_shot = cdir / "evidence" / "receipt.txt"
    fake_shot.write_text("not a png", encoding="utf-8")
    man["html_sha256"] = "0" * 64
    man["playwright_receipt"]["1440x900"]["screenshot"] = str(fake_shot)
    man_p.write_text(json.dumps(man, ensure_ascii=False), encoding="utf-8")
    g_shot = evaluate_audit_gallery_closeout(cdir)
    assert g_shot["ok"] is False and any("invalid_image" in v for v in g_shot["violations"])

    # 5. Deleting manifest while orphan audit_gallery.html remains must FAIL CLOSED even with require_present=False
    man_p.unlink()
    g_orphan = evaluate_audit_gallery_closeout(cdir, require_present=False)
    assert g_orphan["checked"] is True and g_orphan["ok"] is False and g_orphan["vetoed"] is True
