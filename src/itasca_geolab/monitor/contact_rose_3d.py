"""3D spherical contact-normal density distribution, Oda 3D fabric tensor & Kanatani anisotropy a_c."""
from __future__ import annotations

import math
from typing import Any, Iterable, Sequence

from .contact_fabric_rose import filter_strong_force_chains
from .moment_tensor_ae import sym3_eigenvalues


def _unit_vec3(contact: dict[str, Any]) -> tuple[float, float, float] | None:
    nx = float(contact.get("nx", 0.0))
    ny = float(contact.get("ny", 0.0))
    nz = float(contact.get("nz", 0.0))
    mag = math.sqrt(nx * nx + ny * ny + nz * nz)
    if mag <= 1e-12:
        return None
    return nx / mag, ny / mag, nz / mag


def compute_spherical_contact_density_3d(
    contacts: Iterable[dict[str, Any]],
    *,
    n_u: int = 36,
    n_v: int = 18,
) -> dict[str, Any]:
    """Compute antipodally symmetric 3D spherical contact-normal probability density E(u, v) in sr^-1.

    Normalization: sum_{m,n} E[m][n] * dOmega[n] == 1.0 (isotropic uniform sphere -> E == 1 / (4*pi)).
    """
    if n_u < 4 or n_u % 2 != 0:
        raise ValueError("n_u must be an even integer >= 4 for exact 3D antipodal symmetry.")
    if n_v < 2 or n_v % 2 != 0:
        raise ValueError("n_v must be an even integer >= 2 for exact 3D antipodal symmetry.")

    counts = [[0.0 for _ in range(n_v)] for _ in range(n_u)]
    half_u = n_u // 2
    two_pi = 2.0 * math.pi
    du = two_pi / n_u
    dv = math.pi / n_v
    n_used = 0

    for c in contacts:
        vec = _unit_vec3(c)
        if vec is None:
            continue
        nx, ny, nz = vec
        n_used += 1
        r_xy = math.hypot(nx, ny)
        if r_xy <= 1e-12:
            # Exact pole (+z or -z): distribute uniformly across azimuth ring at both poles
            w = 1.0 / n_u
            for m in range(n_u):
                counts[m][0] += w
                counts[m][n_v - 1] += w
            continue
        u = math.atan2(ny, nx) % two_pi
        v = math.acos(max(-1.0, min(1.0, nz)))
        m = int(u / du) % n_u
        n = min(n_v - 1, max(0, int(v / dv)))
        m_opp = (m + half_u) % n_u
        n_opp = n_v - 1 - n
        counts[m][n] += 1.0
        counts[m_opp][n_opp] += 1.0

    solid_angles = [du * (math.cos(n * dv) - math.cos((n + 1) * dv)) for n in range(n_v)]
    density = [[0.0 for _ in range(n_v)] for _ in range(n_u)]
    integral = 0.0
    if n_used > 0:
        denom_base = 2.0 * float(n_used)
        for m in range(n_u):
            for n in range(n_v):
                sa = solid_angles[n]
                if sa > 1e-15:
                    val = counts[m][n] / (denom_base * sa)
                    density[m][n] = val
                    integral += val * sa

    flat = [density[m][n] for m in range(n_u) for n in range(n_v)]
    max_den = max(flat) if flat else 0.0
    min_den = min(flat) if flat else 0.0
    mean_den = (sum(flat) / len(flat)) if flat else 0.0

    # Strict 3D antipodal central symmetry check
    is_sym = True
    for m in range(n_u):
        m_opp = (m + half_u) % n_u
        for n in range(n_v):
            if abs(density[m][n] - density[m_opp][n_v - 1 - n]) > 1e-12:
                is_sym = False
                break
        if not is_sym:
            break

    return {
        "n_u": n_u,
        "n_v": n_v,
        "n_contacts": n_used,
        "unit": "sr^-1",
        "isotropic_reference": 1.0 / (4.0 * math.pi),
        "solid_angles": solid_angles,
        "solid_angle_integral": integral,
        "min_density": min_den,
        "max_density": max_den,
        "mean_density": mean_den,
        "is_3d_symmetric": is_sym,
        "density": density,
    }


def compute_oda_fabric_3d(contacts: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Compute 3D Oda (1982) fabric tensor F_ij = (1/N) sum(n_i n_j) & Kanatani (1984) anisotropy a_c."""
    f = [[0.0, 0.0, 0.0] for _ in range(3)]
    n_used = 0
    for c in contacts:
        vec = _unit_vec3(c)
        if vec is None:
            continue
        n_used += 1
        for i in range(3):
            for j in range(3):
                f[i][j] += vec[i] * vec[j]

    if n_used == 0:
        return {
            "n_contacts": 0,
            "tensor": f,
            "eigenvalues": [0.0, 0.0, 0.0],
            "anisotropy_ac": 0.0,
            "deviatoric_norm": 0.0,
        }

    for i in range(3):
        for j in range(3):
            f[i][j] /= n_used

    eigs = sym3_eigenvalues(f)
    # Kanatani (1984): D_ij = (15/2) * (F_ij - (1/3) delta_ij), a_c = sqrt((3/2) * D_ij D_ij)
    d_sq = 0.0
    for i in range(3):
        for j in range(3):
            dij = 7.5 * (f[i][j] - ((1.0 / 3.0) if i == j else 0.0))
            d_sq += dij * dij
    ac = math.sqrt(1.5 * d_sq)
    return {
        "n_contacts": n_used,
        "tensor": f,
        "eigenvalues": eigs,
        "anisotropy_ac": ac,
        "deviatoric_norm": math.sqrt(d_sq),
    }


def analyze_contact_rose_3d(
    contacts: Sequence[dict[str, Any]],
    *,
    n_u: int = 36,
    n_v: int = 18,
    quantile_cut: float = 0.75,
) -> dict[str, Any]:
    """Run full 3D spherical contact-normal rose & Kanatani a_c comparison for All vs Strong top 25%."""
    strong, q75 = filter_strong_force_chains(contacts, quantile_cut=quantile_cut)
    all_rose = compute_spherical_contact_density_3d(contacts, n_u=n_u, n_v=n_v)
    strong_rose = compute_spherical_contact_density_3d(strong, n_u=n_u, n_v=n_v)
    all_fab = compute_oda_fabric_3d(contacts)
    strong_fab = compute_oda_fabric_3d(strong)
    return {
        "n_all": len(contacts),
        "n_strong": len(strong),
        "q75_fn_newton": q75,
        "all_rose": all_rose,
        "strong_rose": strong_rose,
        "all_fabric": all_fab,
        "strong_fabric": strong_fab,
        "self_checks": {
            "integral_unity_all": abs(all_rose["solid_angle_integral"] - 1.0) < 1e-6 if len(contacts) > 0 else True,
            "integral_unity_strong": abs(strong_rose["solid_angle_integral"] - 1.0) < 1e-6 if len(strong) > 0 else True,
            "symmetric_3d_all": all_rose["is_3d_symmetric"],
            "symmetric_3d_strong": strong_rose["is_3d_symmetric"],
            "strong_more_anisotropic": strong_fab["anisotropy_ac"] >= all_fab["anisotropy_ac"] - 1e-6,
        },
    }
