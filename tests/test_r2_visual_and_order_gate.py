"""Regression tests for Batch R2 (soft-wheat 3D rose, KDE adaptive aspect D-13, native 3c order gate D-04)."""
from __future__ import annotations

import json
from pathlib import Path
from PIL import Image

from itasca_personal.code.coupled_sav_extractor import assert_native_3c_verified
from itasca_personal.plot.contact_rose_3d_plot import build_contact_rose_3d_spec, render_contact_rose_3d_suite
from itasca_personal.plot.crack_aperture_kde import render_crack_openslip_kde_figure


def test_r2_1_native_3c_order_gate_blocks_post_only_closeout(tmp_path: Path) -> None:
    rr = tmp_path / "render-review.json"
    rr.write_text(json.dumps({
        "user_figures": {
            "rose": {"path": "outputs/plots/s05_m1_contact_rose.png", "status": "VERIFIED_PASS"}
        }
    }), encoding="utf-8")
    res_block = assert_native_3c_verified(rr)
    assert res_block["ok"] is False
    assert res_block["reason"] == "missing_verified_native_3c_2curve"

    rr.write_text(json.dumps({
        "user_figures": {
            "main": {"path": "outputs/plots/s05_3c_2curve_main.png", "status": "VERIFIED_PASS"},
            "rose": {"path": "outputs/plots/s05_m1_contact_rose.png", "status": "VERIFIED_PASS"},
        }
    }), encoding="utf-8")
    res_pass = assert_native_3c_verified(rr)
    assert res_pass["ok"] is True
    assert res_pass["native_3c_verified"] == 1


def test_r2_2_soft_wheat_3d_rose_and_flat_kde_aspect(tmp_path: Path) -> None:
    # 3D rose with soft wheat palette
    contacts = [
        {"nx": 0.0, "ny": 0.0, "nz": 1.0, "fn": 100.0},
        {"nx": 0.1, "ny": 0.2, "nz": 0.97, "fn": 85.0},
        {"nx": 0.8, "ny": 0.5, "nz": 0.3, "fn": 12.0},
        {"nx": -0.7, "ny": 0.6, "nz": 0.2, "fn": 8.0},
    ] * 10
    sp = build_contact_rose_3d_spec(contacts, case_label="Soft Wheat 3D")
    out_rose = tmp_path / "rose3d.png"
    render_contact_rose_3d_suite([sp], out_rose, suptitle="Soft Wheat 3D Rose Test")
    assert out_rose.is_file() and out_rose.stat().st_size > 20000

    # Flat rectangular specimen (3000x1000mm) must tighten canvas height (< 1300px vs old 1600px)
    cracks = [
        {"x": -1.4 + 0.05 * i, "y": 0.0, "z": -1.9 + 0.015 * (i % 50), "dx": 0.01, "dy": 0.0, "dz": 0.02, "nx": 0.0, "ny": 0.0, "nz": 1.0, "radius": 0.04}
        for i in range(60)
    ]
    out_kde = tmp_path / "flat_kde.png"
    render_crack_openslip_kde_figure(cracks, out_kde, case_label="Flat S-06", plane="xz", outline_kind="rect")
    with Image.open(out_kde) as im:
        w, h = im.size
    assert w >= 2200 and h < 1000, f"Expected tightened height for flat specimen, got {w}x{h}"
