"""Wave M1-B 3D spherical contact-normal rose & Kanatani fabric anisotropy tests (Red -> Green)."""
from __future__ import annotations

import math
from pathlib import Path

from itasca_personal.monitor.contact_rose_3d import (
    analyze_contact_rose_3d,
    compute_oda_fabric_3d,
    compute_spherical_contact_density_3d,
)
from itasca_personal.plot.contact_rose_3d_plot import (
    build_contact_rose_3d_spec,
    build_rose_3d_polygons,
)


def test_spherical_density_integral_unity_and_3d_antipodal_symmetry() -> None:
    # Deterministic quasi-uniform Fibonacci sphere directions
    n_pts = 600
    golden = (1.0 + math.sqrt(5.0)) / 2.0
    contacts = []
    for k in range(n_pts):
        z = 1.0 - 2.0 * (k + 0.5) / n_pts
        r = math.sqrt(max(0.0, 1.0 - z * z))
        phi = 2.0 * math.pi * k / golden
        contacts.append({"nx": r * math.cos(phi), "ny": r * math.sin(phi), "nz": z, "fn": 100.0 + k})

    res = compute_spherical_contact_density_3d(contacts, n_u=24, n_v=12)
    assert res["n_contacts"] == n_pts
    # Solid-angle integral over full sphere must equal 1.0
    assert abs(res["solid_angle_integral"] - 1.0) < 1e-9
    # Strict 3D antipodal central symmetry: E[m, n] == E[(m + nu//2) % nu, nv - 1 - n]
    assert res["is_3d_symmetric"] is True
    # Uniform sphere mean density ~= 1/(4*pi) ~= 0.07958
    iso_ref = 1.0 / (4.0 * math.pi)
    assert abs(res["mean_density"] - iso_ref) < 0.015


def test_oda_3d_fabric_and_kanatani_ac_analytical_vertical_limit() -> None:
    # Purely vertical contacts along z -> F = diag(0, 0, 1), D = 15/2 * diag(-1/3, -1/3, 2/3)
    # D_ij D_ij = (15/2)^2 * (1/9 + 1/9 + 4/9) = 56.25 * 2/3 = 37.5 -> a_c = sqrt(1.5 * 37.5) = 7.5
    vert = [{"nx": 0.0, "ny": 0.0, "nz": 1.0, "fn": 500.0} for _ in range(30)]
    fab = compute_oda_fabric_3d(vert)
    assert abs(fab["eigenvalues"][2] - 1.0) < 1e-9
    assert abs(fab["eigenvalues"][0]) < 1e-9
    assert abs(fab["anisotropy_ac"] - 7.5) < 1e-6

    # Exact isotropic triad (x, y, z) -> F = (1/3) I, a_c = 0.0
    iso = [
        {"nx": 1.0, "ny": 0.0, "nz": 0.0, "fn": 100.0},
        {"nx": 0.0, "ny": 1.0, "nz": 0.0, "fn": 100.0},
        {"nx": 0.0, "ny": 0.0, "nz": 1.0, "fn": 100.0},
    ]
    fab_iso = compute_oda_fabric_3d(iso)
    assert abs(fab_iso["anisotropy_ac"]) < 1e-9


def test_rose_3d_all_vs_strong_and_polygon_builder() -> None:
    contacts = []
    for k in range(80):
        if k < 20:
            contacts.append({"nx": 0.05, "ny": 0.0, "nz": 0.9987, "fn": 2000.0})
        else:
            ang = 2.0 * math.pi * k / 60.0
            contacts.append({"nx": math.cos(ang), "ny": math.sin(ang), "nz": 0.0, "fn": 100.0})
    net = analyze_contact_rose_3d(contacts, n_u=18, n_v=10)
    assert net["n_strong"] == 20
    assert net["strong_fabric"]["anisotropy_ac"] > net["all_fabric"]["anisotropy_ac"]
    assert net["self_checks"]["integral_unity_all"] is True
    assert net["self_checks"]["integral_unity_strong"] is True

    spec = build_contact_rose_3d_spec(contacts, case_label="Test 3D", n_u=12, n_v=6)
    polys, vals = build_rose_3d_polygons(spec["strong_rose"])
    assert len(polys) > 0 and len(polys) == len(vals)

    # Zero-random check on 3D modules
    src = Path(__file__).resolve().parents[1] / "src" / "itasca_personal"
    for rel in ("monitor/contact_rose_3d.py", "plot/contact_rose_3d_plot.py"):
        txt = (src / rel).read_text(encoding="utf-8")
        assert "np.random" not in txt and "import random" not in txt
