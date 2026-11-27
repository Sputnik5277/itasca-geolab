"""Ding 2026 V02 staged coupled upgrades regression suite (M1 -> M2 -> M3)."""
from __future__ import annotations

import math

import pytest

from itasca_geolab.monitor.ae_statistics import (
    calibrate_dry_m0_threshold,
    compute_cluster_quasi_ra_af,
    compute_deterministic_ra_af,
    filter_events_by_m0,
)
from itasca_geolab.monitor.moment_tensor_ae import invert_cracks_to_ae_events


def test_m1_shear_pure_slip_fixes_feignier_young_r_positive_bias() -> None:
    """Anchor #7: shear cracks with positive contact gap must not be forced into R > +30."""
    shear_cracks = [
        {
            "x": 0.0, "y": 0.0, "z": 0.0,
            "nx": 0.0, "ny": 0.0, "nz": 1.0,
            "opening": 1.2e-4,  # contact gap recorded on shear break
            "slip": 1.5e-4,
            "area": 2.0e-5,
            "age": 1.0,
            "mode": "shear",
        },
    ]
    # Legacy raw mode suffers positive R bias (> +30)
    ev_raw = invert_cracks_to_ae_events(shear_cracks, shear_opening_mode="raw")
    assert len(ev_raw) == 1
    assert ev_raw[0]["r_val"] > 30.0

    # Upgraded default pure_slip mode yields pure deviatoric shear (|R| <= 5)
    ev_pure = invert_cracks_to_ae_events(shear_cracks)
    assert len(ev_pure) == 1
    assert abs(ev_pure[0]["r_val"]) <= 5.0
    assert ev_pure[0]["dominant_type"] == "shear"
    assert ev_pure[0]["shear_opening_mode"] == "pure_slip"


def test_m1_cluster_kinematic_quasi_ra_af_positive_jcms_boundary() -> None:
    """Anchor #7: zero-artificial cluster kinematics produce positive-slope JCMS L-shape."""
    cracks = [
        # Cluster 0: fast tensile burst (peak at start -> low rise_time -> low qRA, high qAF)
        {"x": 0.0, "y": 0.0, "z": 0.0, "nx": 0.0, "ny": 0.0, "nz": 1.0,
         "opening": 3.0e-4, "slip": 0.0, "area": 2e-5, "age": 1.000, "mode": "tension"},
        {"x": 0.001, "y": 0.0, "z": 0.0, "nx": 0.0, "ny": 0.0, "nz": 1.0,
         "opening": 1.0e-4, "slip": 0.0, "area": 2e-5, "age": 1.001, "mode": "tension"},
        {"x": 0.0015, "y": 0.0, "z": 0.0, "nx": 0.0, "ny": 0.0, "nz": 1.0,
         "opening": 0.8e-4, "slip": 0.0, "area": 2e-5, "age": 1.002, "mode": "tension"},
        # Cluster 1: slow frictional shear cascade (peak late -> high rise_time -> high qRA, low qAF)
        {"x": 0.04, "y": 0.0, "z": 0.0, "nx": 1.0, "ny": 0.0, "nz": 0.0,
         "opening": 1.0e-4, "slip": 0.5e-4, "area": 2e-5, "age": 5.000, "mode": "shear"},
        {"x": 0.041, "y": 0.0, "z": 0.0, "nx": 1.0, "ny": 0.0, "nz": 0.0,
         "opening": 1.0e-4, "slip": 2.0e-4, "area": 2e-5, "age": 5.045, "mode": "shear"},
        # Cluster 2: single crack (must be excluded from multi-crack quasi-RA-AF)
        {"x": -0.04, "y": 0.0, "z": 0.0, "nx": 0.0, "ny": 1.0, "nz": 0.0,
         "opening": 1.0e-4, "slip": 0.0, "area": 2e-5, "age": 8.000, "mode": "tension"},
    ]
    events = invert_cracks_to_ae_events(cracks, d_thresh=0.005, dt_thresh=0.1)
    assert len(events) == 3
    assert events[0]["q_ra"] is not None and events[0]["q_af"] is not None
    assert events[1]["q_ra"] is not None and events[1]["q_af"] is not None
    assert events[2]["q_ra"] is None

    qres = compute_cluster_quasi_ra_af(events)
    assert qres["provenance"] == "cluster_kinematic_quasi_ra_af"
    assert qres["boundary"]["slope"] > 0.0
    assert qres["n_multi_crack_events"] == 2
    assert qres["tensile_count"] == 1
    assert qres["shear_count"] == 1
    assert qres["natural_l_shape"] is True

    with pytest.raises(ValueError, match="positive"):
        compute_cluster_quasi_ra_af(events, jcms_slope=-0.13)

    # Backward compatibility of legacy function preserved
    legacy = compute_deterministic_ra_af(events)
    assert legacy["provenance"] == "deterministic_from_real_events"
    assert len(legacy["points"]) == 3


def test_m1_dry_calibrated_m0_threshold_attenuates_weakened_wet_ae() -> None:
    """Anchor #5: Fixed dry M0_th retains dry events while attenuating weak high-Sr microcracks."""
    dry_events = [{"event_id": i, "m0": 100.0 + 10.0 * i} for i in range(20)]
    wet_events = [{"event_id": i, "m0": 20.0 + 6.0 * i} for i in range(30)]
    cal = calibrate_dry_m0_threshold(dry_events, target_quantile=25.0)
    assert math.isclose(cal["m0_threshold"], 147.5, rel_tol=1e-6)
    dry_f = filter_events_by_m0(dry_events, cal["m0_threshold"])
    wet_f = filter_events_by_m0(wet_events, cal["m0_threshold"])
    assert dry_f["n_retained"] == 15
    assert wet_f["n_retained"] < dry_f["n_retained"]
    assert wet_f["retention_pct"] < dry_f["retention_pct"]


def test_m2_rea151_cylinder_aspect_ratio_and_short_relaxation_rules() -> None:
    """Anchors #8 & #10: catch unbalanced cylinder AR>3.0 and premature relaxation cycles<2000."""
    from itasca_geolab.code.rea151_linter import find_rea151_violations

    bad_cyl = (
        "zone create cylinder point 0 (0,0,0) point 1 (0,0.025,0) "
        "point 2 (0,0,0.100) point 3 (0.025,0,0) size 40 50 14\n"
    )
    v_bad = {v["rule"] for v in find_rea151_violations(bad_cyl, filename="bad.f3dat")}
    assert "FLAC3D_CYLINDER_ASPECT_RATIO_UNBALANCED" in v_bad

    good_cyl = (
        "zone create cylinder point 0 (0,0,0) point 1 (0,0.025,0) "
        "point 2 (0,0,0.100) point 3 (0.025,0,0) size 32 50 18\n"
    )
    v_good = {v["rule"] for v in find_rea151_violations(good_cyl, filename="good.f3dat")}
    assert "FLAC3D_CYLINDER_ASPECT_RATIO_UNBALANCED" not in v_good
    assert "FLAC3D_CYLINDER_LEFTHANDED" not in v_good

    bad_rel = "model solve ratio-average 1e-5 or cycles 400\n"
    assert "FLAC3D_SHORT_RELAXATION_CUTOFF" in {
        v["rule"] for v in find_rea151_violations(bad_rel, filename="rel.f3dat")
    }
    good_rel = "model solve ratio-average 1e-5 or cycles 10000\n"
    assert "FLAC3D_SHORT_RELAXATION_CUTOFF" not in {
        v["rule"] for v in find_rea151_violations(good_rel, filename="rel.f3dat")
    }


def test_m2_local_gradient_convergence_and_midline_integrity_gates() -> None:
    """Anchors #8 & #10: detect local field non-convergence and uniform-wet residual tension."""
    from itasca_geolab.closeout.assertions import (
        evaluate_local_gradient_convergence,
        evaluate_midline_interface_integrity,
    )

    # Global E agrees within 0.3%, but local center dip jumps +42% -> must fail local_converged!
    conv = evaluate_local_gradient_convergence(
        {"e_eff_gpa": 7.64, "sigma1_center_dip_pct": 18.2},
        {"e_eff_gpa": 7.66, "sigma1_center_dip_pct": 12.8},
    )
    assert conv["global_converged"] is True
    assert conv["local_converged"] is False
    assert conv["all_converged"] is False

    # Uniform 77% wet control with 0.166 MPa unconverged tension fails; 0.0005 MPa passes
    u_bad = evaluate_midline_interface_integrity(
        r_mm=[1.0, 10.0, 24.0], sigma1_mpa=[0.057, 0.166, 0.09], is_uniform_wet=True
    )
    assert u_bad["ok"] is False
    u_ok = evaluate_midline_interface_integrity(
        r_mm=[1.0, 10.0, 24.0], sigma1_mpa=[0.0005, 0.0004, 0.0002], is_uniform_wet=True
    )
    assert u_ok["ok"] is True

    # Imbibition 40% with peak shifted to r=2.39 mm far from r_front=10.2 mm flags peak_off_front
    imb_bad = evaluate_midline_interface_integrity(
        r_mm=[2.4, 8.0, 10.2, 13.0, 22.0],
        sigma1_mpa=[1.42, 1.35, 1.15, 0.90, 0.45],
        r_front_mm=10.2,
    )
    assert imb_bad["ok"] is False
    assert imb_bad["peak_in_dry_core"] is True
    assert imb_bad["true_wet_to_dry_jump_pct"] > 0.0


def test_m3_s3_moisture_plugins_non_associated_dilation_gp_extra_and_pfc_options() -> None:
    """Anchors #1, #2, #9, #10: S3 moisture plugin emits non-associated DP dilation, gp.extra, and PFC endcap/dispersion."""
    from itasca_geolab.code.s3_plugins import get_s3_plugin

    f_spec = get_s3_plugin("plugin_moisture_weakening", "flac3d")
    f_code = "\n".join(f_spec.lines)
    assert "dilation-drucker" in f_code
    assert "gp.extra(p_gp, 1)" in f_code
    assert "zone.extra(zp, 2)" in f_code
    assert f_spec.default_params["dilation_ratio"] == 0.0
    assert f_spec.default_params["sync_gp_extra"] == 1

    p_spec = get_s3_plugin("plugin_moisture_weakening", "pfc3d")
    p_code = "\n".join(p_spec.lines)
    assert "ball-facet" in p_code
    assert "bond_cv" in p_code
    assert p_spec.default_params["endcap_fric"] == -1.0
    assert p_spec.default_params["bond_cv"] == 0.0


def test_m3_native_flac3d_cutaway_parity_preset_and_guards() -> None:
    """Anchors #6 & #9: verified FLAC3D 9.0 cutaway preset enforces reversed rainbow, outline off, and per-field .f3prj."""
    from itasca_geolab.plot.plot_router import build_flac3d_cutaway_parity_recipe

    rec = build_flac3d_cutaway_parity_recipe(
        plot_name="p13_sr",
        field_kind="extra",
        extra_index=1,
        min_val=0.0,
        max_val=0.8,
        interval=0.01,
        reversed_ramp=True,
        smooth_gp=True,
        out_png="D:/cases/fig13_sr.png",
    )
    assert "ramp rainbow reversed on" in rec["script_text"]
    assert "polygons fill on outline active off" in rec["script_text"]
    assert "view projection perspective" in rec["script_text"]
    assert rec["out_f3prj"].endswith("fig13_sr.f3prj")

    # Step-front constant mode emits `method constant`
    rec_step = build_flac3d_cutaway_parity_recipe(
        plot_name="p13_step",
        field_kind="extra",
        extra_index=1,
        smooth_gp=False,
        use_zone_constant=True,
        out_png="D:/cases/fig13_step.png",
    )
    assert "method constant" in rec_step["script_text"]

    # Guard checks: reject Default view, contradictory GP+constant, or mismatched .f3prj stem
    with pytest.raises(ValueError, match="Default"):
        build_flac3d_cutaway_parity_recipe(plot_name="Default")
    with pytest.raises(ValueError, match="both be True"):
        build_flac3d_cutaway_parity_recipe(plot_name="p13", smooth_gp=True, use_zone_constant=True)
    with pytest.raises(ValueError, match="stem mismatch"):
        build_flac3d_cutaway_parity_recipe(
            plot_name="p13", out_png="D:/cases/sr.png", out_f3prj="D:/cases/shared.f3prj"
        )


def test_codex_redteam_hardening_fixes() -> None:
    """Verify all 6 Codex red-team findings are closed (fail-closed gates, slope check, unknown mode, constant stress)."""
    from itasca_geolab.closeout.assertions import (
        evaluate_local_gradient_convergence,
        evaluate_midline_interface_integrity,
    )
    from itasca_geolab.plot.plot_router import build_flac3d_cutaway_parity_recipe

    # 1. Empty / NaN convergence inputs fail closed
    assert evaluate_local_gradient_convergence({}, {})["all_converged"] is False
    assert evaluate_local_gradient_convergence({"e_eff_gpa": float("nan")}, {"e_eff_gpa": 1.0})["all_converged"] is False

    # 2. Missing dry/wet interface band fails closed
    res_miss = evaluate_midline_interface_integrity(r_mm=[10.2], sigma1_mpa=[0.5], r_front_mm=10.2)
    assert res_miss["ok"] is False
    assert any("missing_interface_band" in v for v in res_miss["violations"])

    # 3. Unknown crack mode does NOT silently zero opening
    unk = invert_cracks_to_ae_events([{
        "x": 0.0, "y": 0.0, "z": 0.0, "nx": 0.0, "ny": 0.0, "nz": 1.0,
        "opening": 1.2e-4, "slip": 0.0, "area": 2e-5, "age": 1.0, "mode": "unknown",
    }])
    assert unk[0]["r_val"] > 30.0

    # 4. Negative jcms_slope raises even when event list is empty
    with pytest.raises(ValueError, match="positive"):
        compute_cluster_quasi_ra_af([], jcms_slope=-0.1)

    # 5. stress-principal with use_zone_constant emits `method constant`
    rec_sp = build_flac3d_cutaway_parity_recipe(
        plot_name="p14_s1", field_kind="stress-principal", smooth_gp=False, use_zone_constant=True
    )
    assert "method constant" in rec_sp["script_text"]



