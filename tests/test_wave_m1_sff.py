"""Wave M1-C Rothenburg SFF (a_c/a_n/a_t) + Thornton mechanical coordination C_M + slip S tests (Red -> Green)."""
from __future__ import annotations

import math
from pathlib import Path

from itasca_personal.monitor.sff_anisotropy import (
    analyze_sff_and_coordination,
    compute_coordination_and_slip,
    compute_rot_sff_anisotropy,
)
from itasca_personal.plot.sff_anisotropy_plot import build_sff_suite_spec


def test_mechanical_coordination_excludes_rattlers_and_computes_slip() -> None:
    # 5 balls: ball 0 has 0 contacts (rattler), ball 1 has 1 contact (rattler),
    # balls 2,3,4 form a triangle (3 contacts) + 1 edge to ball 1 => total 4 contacts
    # N_b = 5, N_c = 4, N_b0 = 1, N_b1 = 1
    # C_n = 2*4 / 5 = 1.6; C_M = (2*4 - 1) / (5 - 1 - 1) = 7 / 3 = 2.333333...
    contacts = [
        {"b1_id": 1, "b2_id": 2, "fn": 100.0, "slip": True, "bonded": False},
        {"b1_id": 2, "b2_id": 3, "fn": 120.0, "slip": False, "bonded": False},
        {"b1_id": 3, "b2_id": 4, "fn": 140.0, "slip": True, "bonded": False},
        {"b1_id": 4, "b2_id": 2, "fn": 110.0, "slip": False, "bonded": True},
    ]
    res = compute_coordination_and_slip(contacts, n_balls=5)
    assert abs(res["c_n"] - 1.6) < 1e-9
    assert abs(res["c_m"] - (7.0 / 3.0)) < 1e-9
    assert res["n_b0"] == 1 and res["n_b1"] == 1
    assert abs(res["slip_ratio_pct"] - 50.0) < 1e-9
    assert abs(sum(res["coord_prob"].values()) - 1.0) < 1e-9


def test_rothenburg_sff_isotropic_zero_and_anisotropic_positive() -> None:
    # Quasi-uniform Fibonacci sphere with equal fn and zero shear => a_c ~ 0, a_n ~ 0, a_t == 0
    n_pts = 480
    golden = (1.0 + math.sqrt(5.0)) / 2.0
    iso_c = []
    for k in range(n_pts):
        z = 1.0 - 2.0 * (k + 0.5) / n_pts
        r = math.sqrt(max(0.0, 1.0 - z * z))
        phi = 2.0 * math.pi * k / golden
        iso_c.append({
            "nx": r * math.cos(phi), "ny": r * math.sin(phi), "nz": z,
            "fn": 100.0, "fs": 0.0, "fsx": 0.0, "fsy": 0.0, "fsz": 0.0,
            "bonded": False, "slip": False,
        })
    sff_iso = compute_rot_sff_anisotropy(iso_c, n_u=24, n_v=12)
    assert sff_iso["a_n"] < 0.05
    assert sff_iso["a_t"] < 1e-9
    assert abs(sff_iso["f0_mean_newton"] - 100.0) < 1.0

    # Anisotropic normal force: fn(n) = 100 * (1 + 0.6 * (nz^2 - 1/3)) + tangential shear pushing toward z
    aniso_c = []
    for c in iso_c:
        nx, ny, nz = c["nx"], c["ny"], c["nz"]
        fn = 100.0 * (1.0 + 0.9 * (nz * nz - 1.0 / 3.0))
        # Rothenburg odd uniaxial tangential field: f_t(n) = f0 * a_t * nz * (e_z - nz * n) with a_t = 0.45
        fsx = -45.0 * nz * nz * nx
        fsy = -45.0 * nz * nz * ny
        fsz = 45.0 * nz * (1.0 - nz * nz)
        aniso_c.append({
            **c, "fn": fn, "fs": math.sqrt(fsx**2 + fsy**2 + fsz**2),
            "fsx": fsx, "fsy": fsy, "fsz": fsz,
        })
    sff_an = compute_rot_sff_anisotropy(aniso_c, n_u=24, n_v=12)
    assert sff_an["a_n"] > 0.7
    assert sff_an["a_t"] > 0.2
    assert sff_an["eta_sff"] > 0.4
    assert abs(sff_an["eta_sff"] - 0.4 * (sff_an["a_c"] + sff_an["a_n"] + 1.5 * sff_an["a_t"])) < 1e-9

    # Suite spec & zero-random check
    full = analyze_sff_and_coordination(aniso_c, n_balls=200)
    spec = build_sff_suite_spec([{"case_label": "Demo", "analysis": full}])
    assert spec["n_cases"] == 1
    src = Path(__file__).resolve().parents[1] / "src" / "itasca_personal"
    for rel in ("monitor/sff_anisotropy.py", "plot/sff_anisotropy_plot.py"):
        txt = (src / rel).read_text(encoding="utf-8")
        assert "np.random" not in txt and "import random" not in txt
