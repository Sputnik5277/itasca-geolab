"""Wave M1 plotting computation & schema tests (Red -> Green)."""
from __future__ import annotations

import math

from itasca_personal.plot.crack_aperture_kde import (
    compute_crack_kde_grid,
    prepare_crack_openslip_segments,
)
from itasca_personal.plot.stereonet_dfn import (
    compute_fisher_cluster_stats,
    schmidt_project_pole,
    schmidt_pole_density_grid,
)
from itasca_personal.plot.contact_rose_plot import build_contact_rose_spec
from itasca_personal.plot.ae_diagnostics_plot import build_ae_diagnostics_spec


def test_crack_openslip_and_masked_kde_grid() -> None:
    cracks = [
        {"x": 0.0, "y": 0.0, "z": 0.0, "nx": 1.0, "ny": 0.0, "nz": 0.0,
         "opening": 2.0e-4, "slip": 5.0e-5, "radius": 0.002, "mode": "tension", "age": 1.0},
        {"x": 0.005, "y": 0.0, "z": 0.01, "nx": 0.707, "ny": 0.0, "nz": 0.707,
         "opening": 0.5e-4, "slip": 3.0e-4, "radius": 0.002, "mode": "shear", "age": 2.0},
    ]
    segs = prepare_crack_openslip_segments(cracks, plane="xz", gamma=1.5)
    assert len(segs["segments"]) == 2
    assert segs["max_opening_mm"] > 0.0
    assert segs["max_slip_mm"] > 0.0

    # Circular mask (Brazilian disc R=0.025) clips outside grid points to None
    kde = compute_crack_kde_grid(
        cracks,
        plane="xz",
        bounds=(-0.025, 0.025, -0.025, 0.025),
        nx=20,
        ny=20,
        outline_kind="circle",
        outline_radius=0.025,
    )
    assert kde["masked_outside_count"] > 0
    assert kde["peak_density"] > 0.0


def test_schmidt_equal_area_projection_and_fisher_stats() -> None:
    # Horizontal joint (dip=0) -> vertical pole at origin (0, 0)
    x0, y0 = schmidt_project_pole(dip_deg=0.0, dip_dir_deg=90.0)
    assert abs(x0) < 1e-9 and abs(y0) < 1e-9

    # Vertical joint (dip=90) -> pole on unit circle r = 1.0
    x90, y90 = schmidt_project_pole(dip_deg=90.0, dip_dir_deg=90.0)
    assert abs(math.hypot(x90, y90) - 1.0) < 1e-9

    # 45-deg joint -> r = sqrt(2) * sin(22.5 deg)
    x45, y45 = schmidt_project_pole(dip_deg=45.0, dip_dir_deg=0.0)
    assert abs(math.hypot(x45, y45) - math.sqrt(2.0) * math.sin(math.radians(22.5))) < 1e-9

    poles = [(45.0, 90.0), (46.0, 92.0), (44.0, 88.0), (45.5, 91.0)]
    stats = compute_fisher_cluster_stats(poles)
    assert 43.0 <= stats["mean_dip_deg"] <= 47.0
    assert stats["kappa"] > 50.0

    grid = schmidt_pole_density_grid(poles, n_grid=21)
    assert grid["max_density"] > 0.0


def test_plot_specs_carry_units_and_titles() -> None:
    rose_spec = build_contact_rose_spec(
        all_contacts=[{"nx": 0.0, "ny": 0.0, "nz": 1.0, "fn": 1000.0, "fs": 50.0, "bonded": True}] * 10,
        case_label="S-09 Sandstone",
    )
    assert "360" in rose_spec["title"] or "S-09" in rose_spec["title"]
    assert rose_spec["strong_fabric"]["n_contacts"] >= 1

    ae_spec = build_ae_diagnostics_spec(
        events=[{"mw": -5.5 + 0.02 * i, "m0": 10.0 ** (1.5 * (-5.5 + 0.02 * i + 6.0)),
                 "tau_mean": i / 60.0, "r_val": 40.0 if i % 2 == 0 else -30.0,
                 "n_cracks": 1 + (i % 3), "dominant_type": "tension" if i % 2 == 0 else "shear"}
                for i in range(60)],
        case_label="S-11 UCS",
    )
    assert ae_spec["n_events"] == 60
    assert ae_spec["b_mle"]["b_value"] > 0.0


def test_bingham_axial_mean_handles_antipodal_vertical_poles() -> None:
    # Vertical splitting cracks dipping ~88 deg toward East (90) and West (270) must NOT cancel to dip=0
    poles = [(88.0, 90.0), (89.0, 270.0), (87.5, 92.0), (88.5, 268.0)]
    stats = compute_fisher_cluster_stats(poles)
    assert stats["mean_dip_deg"] > 85.0
    assert stats["resultant_R"] > 0.95


def test_circle_segment_clip_eliminates_overhang() -> None:
    from itasca_personal.plot.crack_aperture_kde import _clip_segment_to_circle

    cl = _clip_segment_to_circle(-40.0, 0.0, 40.0, 0.0, 0.0, 0.0, 25.0)
    assert cl is not None
    assert abs(cl[0] + 25.0) < 1e-9 and abs(cl[2] - 25.0) < 1e-9
    assert _clip_segment_to_circle(30.0, 30.0, 40.0, 40.0, 0.0, 0.0, 25.0) is None
