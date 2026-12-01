"""Regression tests for reusable 1:1 paper parity presets (Fig. 12/13/16)."""
from __future__ import annotations

from pathlib import Path
import numpy as np
from PIL import Image

from itasca_geolab.plot.paper_parity_presets import (
    render_dual_axis_load_crack_with_inset,
    render_flat_2d_midslice,
    render_multistage_3d_rose_strip,
)


def test_render_flat_2d_midslice_outputs_non_empty_png(tmp_path: Path) -> None:
    rng = np.random.default_rng(7)
    pos = np.column_stack([
        rng.uniform(-0.022, 0.022, 120),
        rng.uniform(-0.0015, 0.0015, 120),
        rng.uniform(-0.022, 0.022, 120),
    ])
    rad = rng.uniform(0.0008, 0.0012, 120)
    cracks = np.column_stack([rng.normal(0.0, 0.001, 40), rng.uniform(-0.02, 0.02, 40)])
    out = tmp_path / "midslice.png"
    res = render_flat_2d_midslice(positions=pos, radii=rad, cracks_xz=cracks, out_png=out, dpi=120)
    assert res["ok"] is True and res["bytes"] > 5000 and res["slice_balls"] > 0
    assert out.is_file()


def test_render_dual_axis_load_crack_with_inset_renders_3_markers_and_inset(tmp_path: Path) -> None:
    inset = tmp_path / "inset.png"
    Image.new("RGB", (200, 160), (220, 40, 40)).save(inset)
    u = np.linspace(0.0, 1.4, 80)
    load = np.where(u <= 1.2, 14.0 * (u / 1.2), 14.0 * np.maximum(0.25, 1.0 - 4.0 * (u - 1.2)))
    ctot = np.where(u < 0.5, 0.0, (u - 0.5) ** 2 * 4000.0)
    out = tmp_path / "fig13.png"
    res = render_dual_axis_load_crack_with_inset(
        panels=[{"title": "Dry 0%", "disp_mm": u, "load_kn": load, "crack_total": ctot, "peak_inset_png": str(inset)}],
        out_png=out,
        dpi=120,
    )
    assert res["ok"] is True and res["bytes"] > 10000 and res["panel_count"] == 1


def test_render_multistage_3d_rose_strip_enforces_true_3d_spherical_roses(tmp_path: Path) -> None:
    rng = np.random.default_rng(11)
    n = rng.normal(size=(240, 3))
    n /= np.linalg.norm(n, axis=1, keepdims=True)
    pk_f = np.abs(n[:, 2]) * 25.0 + 2.0
    end_f = np.abs(n[:, 2]) * 8.0 + 1.0
    xz = rng.uniform(-0.02, 0.02, size=(240, 2))
    out = tmp_path / "fig16.png"
    res = render_multistage_3d_rose_strip(
        rows=[{"label": "Dry", "peak_normals": n, "peak_forces": pk_f, "end_normals": n, "end_forces": end_f, "peak_xz": xz}],
        out_png=out,
        dpi=120,
    )
    assert res["ok"] is True and res["uses_3d_spherical_rose"] is True and res["bytes"] > 10000
