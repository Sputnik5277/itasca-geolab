"""Red->Green Layer 1 runtime plot quality gate tests (Poteto Inverted Triangle S1)."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image


def test_geometry_mode_priority_when_both_thickness_and_height_present(tmp_path: Path):
    from itasca_geolab.plot.matrix_adapters import resolve_specimen_geometry_mm

    cdir = tmp_path / "case_both"
    (cdir / "outputs").mkdir(parents=True)
    (cdir / "outputs" / "results_summary.json").write_text(
        json.dumps({"geometry": {"diameter_m": 0.05, "thickness_m": 0.03, "height_m": 0.10}}),
        encoding="utf-8",
    )
    assert resolve_specimen_geometry_mm(cdir, is_bts=True, spec={}) == pytest.approx((25.0, 30.0))
    assert resolve_specimen_geometry_mm(cdir, is_bts=False, spec={}) == pytest.approx((25.0, 100.0))


def test_layer1_shell_containment_gate_fails_on_old_25mm_and_passes_on_30mm():
    from itasca_geolab.plot.ae_3d_bubble_plot import _normalize_events
    from itasca_geolab.plot.plot_quality_gates import PlotQualityGateError, assert_ae_coords_inside_shell

    # Empirical Zhu2025_v4 coordinate span: y in [-14.27, +14.26] mm (28.53 mm thick!)
    evs = [
        {"x": 0.0, "y": -0.01427 + 0.02853 * i / 39.0, "z": -0.022 + 0.044 * (i % 10) / 9.0, "m0": 2e-13}
        for i in range(40)
    ]
    ae_bad = _normalize_events(evs, radius_mm=25.0, height_mm=25.0, loading_mode="brazilian")
    with pytest.raises(PlotQualityGateError, match="AE_COORDS_OUT_OF_SHELL"):
        assert_ae_coords_inside_shell(ae_bad, radius_mm=25.0, height_mm=25.0, loading_mode="brazilian")

    ae_ok = _normalize_events(evs, radius_mm=25.0, height_mm=30.0, loading_mode="brazilian")
    chk = assert_ae_coords_inside_shell(ae_ok, radius_mm=25.0, height_mm=30.0, loading_mode="brazilian")
    assert chk["gate_passed"] is True and chk["inside_frac"] >= 0.99


def test_layer1_colormap_gate_fails_on_old_1e12_and_1e4_clamp_and_passes_on_quantile_bounds():
    from itasca_geolab.plot.matrix_adapters import compute_ae_log_m0_bounds
    from itasca_geolab.plot.plot_quality_gates import PlotQualityGateError, assert_ae_colormap_non_collapsed

    m0s = np.asarray([1.3e-13 + i * 2e-15 for i in range(300)] + [1.5e-12] * 10 + [4.6e-10], dtype=float)
    # Old 1e-12 clamp put log_min=-12.0 -> >95% crushed to lv=0.0 -> MUST FAIL LOUDLY
    with pytest.raises(PlotQualityGateError, match="AE_COLORMAP_COLLAPSED"):
        assert_ae_colormap_non_collapsed(m0s, log_min=-12.0, log_max=-10.0)

    # Old 1e-4 clamp put all events at 1e-4 -> MUST FAIL LOUDLY
    with pytest.raises(PlotQualityGateError, match="AE_COLORMAP_COLLAPSED"):
        assert_ae_colormap_non_collapsed(np.maximum(m0s, 1e-4), log_min=-4.0, log_max=-2.0)

    lo, hi = compute_ae_log_m0_bounds(m0s.tolist())
    chk = assert_ae_colormap_non_collapsed(m0s, log_min=lo, log_max=hi)
    assert chk["gate_passed"] is True
    assert 0.15 <= chk["lv_p50"] <= 0.85


def test_png_sanity_enforces_quality_receipt_sha_and_gate_passed(tmp_path: Path):
    from itasca_geolab.closeout.png_sanity import validate_png_visual_sanity
    from itasca_geolab.plot.plot_quality_gates import write_plot_quality_receipt

    png_p = tmp_path / "sample.png"
    arr = np.zeros((700, 900, 3), dtype=np.uint8)
    arr[:, :450, 0] = 220
    arr[:, 450:, 2] = 180
    Image.fromarray(arr).save(png_p)

    qp = write_plot_quality_receipt(png_p, {"geometry_mm": [50.0, 30.0], "coords_inside_pct": 100.0})
    assert qp.is_file()
    validate_png_visual_sanity(png_p)  # Must pass when receipt matches

    # Tamper gate_passed=False -> closeout png_sanity MUST veto!
    doc = json.loads(qp.read_text(encoding="utf-8"))
    doc["gate_passed"] = False
    qp.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError, match="PLOT_QUALITY_RECEIPT"):
        validate_png_visual_sanity(png_p)

    # Tamper SHA -> closeout png_sanity MUST veto!
    doc["gate_passed"] = True
    doc["png_sha256"] = "0" * 64
    qp.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError, match="PLOT_QUALITY_RECEIPT"):
        validate_png_visual_sanity(png_p)
