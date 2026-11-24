"""Wave M1 monitor unit tests (Red -> Green): rose/Oda, moment-tensor AE, b-value/RA-AF, crosshair, energy."""
from __future__ import annotations

import math
from pathlib import Path

from itasca_personal.monitor.contact_fabric_rose import (
    compute_contact_fabric,
    compute_rose_histogram_360,
    filter_strong_force_chains,
)
from itasca_personal.monitor.moment_tensor_ae import (
    cluster_cracks_union_find,
    compute_moment_tensor_from_crack,
    hanks_kanamori_mw,
    invert_cracks_to_ae_events,
)
from itasca_personal.monitor.ae_statistics import (
    compute_aki_mle_b,
    compute_deterministic_ra_af,
    compute_lsq_b,
    compute_rolling_b_precursor,
)
from itasca_personal.monitor.measure_crosshair import (
    compute_measure_principal_stresses,
    validate_measure_grid,
)
from itasca_personal.monitor.energy_budget import compute_energy_budget


def test_contact_rose_360_symmetry_and_oda_anisotropy() -> None:
    # Vertical contacts (normal along z -> strike along x, 0 deg) with strong vertical force
    contacts = []
    for i in range(40):
        fn = 2000.0 if i < 12 else 100.0
        nx, nz = (0.0, 1.0) if i < 12 else (math.cos(i * 0.3), math.sin(i * 0.3))
        contacts.append({"nx": nx, "ny": 0.0, "nz": nz, "fn": fn, "fs": 10.0, "bonded": True})
    strong, q75 = filter_strong_force_chains(contacts)
    assert len(strong) >= 10
    assert q75 > 0.0

    rose = compute_rose_histogram_360(strong, plane="xz", n_bins=36)
    assert len(rose["counts"]) == 36
    assert abs(rose["bin_edges_deg"][-1] - 360.0) < 1e-9
    # 360-degree central symmetry: bin[k] == bin[k + 18]
    half = 18
    for k in range(half):
        assert rose["counts"][k] == rose["counts"][k + half]

    fab = compute_contact_fabric(strong, plane="xz")
    assert 0.5 < fab["anisotropy_A"] <= 1.0
    assert fab["lambda1"] >= fab["lambda2"] >= 0.0
    assert fab["n_contacts"] == len(strong)


def test_moment_tensor_ae_and_zero_random_statistics() -> None:
    # Pure tensile crack opening along z
    mt = compute_moment_tensor_from_crack(
        normal=(0.0, 0.0, 1.0),
        opening=1.5e-4,
        slip_vec=(0.0, 0.0, 0.0),
        area=2.0e-5,
        young_modulus=30e9,
        poisson_ratio=0.25,
    )
    assert mt["m0"] > 0.0
    assert mt["mw"] == hanks_kanamori_mw(mt["m0"])
    assert mt["r_val"] > 30.0  # predominantly tensile isotropic component

    # Union-find clustering merges nearby simultaneous cracks
    cracks = [
        {"x": 0.0, "y": 0.0, "z": 0.0, "nx": 0.0, "ny": 0.0, "nz": 1.0,
         "opening": 1e-4, "slip": 1e-5, "area": 1e-5, "age": 10.0, "mode": "tension"},
        {"x": 0.001, "y": 0.0, "z": 0.0, "nx": 0.0, "ny": 0.0, "nz": 1.0,
         "opening": 1.2e-4, "slip": 2e-5, "area": 1e-5, "age": 10.01, "mode": "tension"},
        {"x": 0.04, "y": 0.0, "z": 0.0, "nx": 1.0, "ny": 0.0, "nz": 0.0,
         "opening": 1e-5, "slip": 2e-4, "area": 1e-5, "age": 20.0, "mode": "shear"},
    ]
    clusters = cluster_cracks_union_find(cracks, d_thresh=0.005, dt_thresh=0.1)
    assert len(clusters) == 2
    events = invert_cracks_to_ae_events(cracks, d_thresh=0.005, dt_thresh=0.1)
    assert len(events) == 2
    assert events[0]["n_cracks"] == 2

    # Deterministic b-value (Aki MLE + Shi-Bolt analytical SE) & zero-random RA-AF
    mags = [-6.0 + 0.05 * (i % 40) for i in range(120)]
    b_res = compute_aki_mle_b(mags)
    assert b_res["b_value"] > 0.0
    assert b_res["sigma_b"] >= 0.0
    lsq_b, r2 = compute_lsq_b(mags)
    assert lsq_b > 0.0 and 0.0 <= r2 <= 1.0

    rolling = compute_rolling_b_precursor(
        [{"mw": m, "tau_mean": idx / 120.0} for idx, m in enumerate(mags)],
        window=40,
        step=10,
    )
    assert len(rolling["points"]) >= 5
    assert rolling["warning_threshold_q25"] is not None

    ra_af = compute_deterministic_ra_af(events)
    assert len(ra_af["points"]) == 2
    assert ra_af["provenance"] == "deterministic_from_real_events"
    assert all(p["ra"] >= 0.0 and p["af"] >= 0.0 for p in ra_af["points"])

    # Hard guard: zero random / np.random imports in AE modules
    src_root = Path(__file__).resolve().parents[1] / "src" / "itasca_personal" / "monitor"
    for fn in ("moment_tensor_ae.py", "ae_statistics.py"):
        txt = (src_root / fn).read_text(encoding="utf-8")
        assert "np.random" not in txt and "numpy.random" not in txt and "import random" not in txt


def test_measure_crosshair_isrm_compression_positive_flip() -> None:
    # PFC measure.stress reports compression as NEGATIVE: szz = -50e6 Pa, sxx = -10e6 Pa
    measures = [
        {"id": 1, "x": 0.0, "y": 0.0, "z": 0.0, "radius": 0.008,
         "sxx": -10e6, "syy": -10e6, "szz": -50e6, "sxy": 0.0, "sxz": 0.0, "syz": 0.0, "n_balls": 45},
    ]
    res = compute_measure_principal_stresses(measures, plane="xz")
    item = res["items"][0]
    # ISRM compression-positive: sigma1 = +50 MPa along z, sigma2 = +10 MPa along x
    assert abs(item["sigma1_mpa"] - 50.0) < 1e-6
    assert abs(item["sigma2_mpa"] - 10.0) < 1e-6
    assert abs(abs(item["v1"][1]) - 1.0) < 1e-6
    assert res["sign_convention"] == "ISRM_compression_positive"
    audit = validate_measure_grid(measures, bounds=(-0.025, 0.025, -0.05, 0.05), plane="xz")
    assert audit["out_of_bounds_count"] == 0
    assert audit["low_particle_count"] == 0


def test_five_term_energy_budget_closure() -> None:
    # Exact conservation: W_b = E_strain + E_slip + E_break + E_k + E_damp
    budget = compute_energy_budget(
        w_boundary=100.0,
        e_strain=55.0,
        e_slip=20.0,
        e_break=18.0,
        e_kinetic=0.2,
        e_damp=6.8,
    )
    assert abs(budget["closure_error_pct"]) < 1e-9
    assert budget["quasi_static_ok"] is True
    assert budget["ekin_estrain_pct"] < 1.0
    assert abs(sum(budget["fractions_pct"].values()) - 100.0) < 1e-6
