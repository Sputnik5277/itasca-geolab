"""Rothenburg 3D Stress-Force-Fabric (a_c, a_n, a_t) & Thornton mechanical coordination C_M / slip S."""
from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .contact_rose_3d import compute_oda_fabric_3d


def load_contacts_sff_csv(csv_path: str | Path) -> list[dict[str, Any]]:
    """Load real SFF-enriched contacts.csv exported by sav_extractor (wave_m1 profile)."""
    rows: list[dict[str, Any]] = []
    with Path(csv_path).open("r", encoding="utf-8", errors="replace", newline="") as fh:
        for rec in csv.DictReader(fh):
            try:
                rows.append({
                    "x": float(rec.get("x", 0.0)),
                    "y": float(rec.get("y", 0.0)),
                    "z": float(rec.get("z", 0.0)),
                    "nx": float(rec.get("nx", 0.0)),
                    "ny": float(rec.get("ny", 0.0)),
                    "nz": float(rec.get("nz", 0.0)),
                    "fn": float(rec.get("fn", 0.0)),
                    "fs": float(rec.get("fs", 0.0)),
                    "fsx": float(rec.get("fsx", 0.0)),
                    "fsy": float(rec.get("fsy", 0.0)),
                    "fsz": float(rec.get("fsz", 0.0)),
                    "bonded": str(rec.get("bonded", "0")).strip().lower() in {"1", "true", "yes"},
                    "slip": str(rec.get("slip", "0")).strip().lower() in {"1", "true", "yes"},
                    "b1_id": int(float(rec["b1_id"])) if rec.get("b1_id") not in (None, "") else None,
                    "b2_id": int(float(rec["b2_id"])) if rec.get("b2_id") not in (None, "") else None,
                })
            except (TypeError, ValueError):
                continue
    return rows


def compute_coordination_and_slip(
    contacts: Sequence[dict[str, Any]],
    *,
    n_balls: int,
    coord_hist: Mapping[str | int, int] | None = None,
) -> dict[str, Any]:
    """Compute geometric C_n, Thornton (2000) mechanical C_M (excluding rattlers), P_i & sliding ratio S."""
    nb = max(int(n_balls), 0)
    # Count active load-bearing or bonded contacts & sliding contacts
    n_c_all = len(contacts)
    active = [c for c in contacts if float(c.get("fn", 0.0)) > 0.0 or bool(c.get("bonded", False))]
    n_c_active = len(active)
    n_slip = sum(1 for c in contacts if bool(c.get("slip", False)))
    unbonded = [c for c in contacts if not bool(c.get("bonded", False))]
    n_slip_unbonded = sum(1 for c in unbonded if bool(c.get("slip", False)))

    hist: dict[int, int] = {}
    if coord_hist:
        for k, v in coord_hist.items():
            hist[int(k)] = int(v)
    else:
        deg: dict[int, int] = {}
        for c in active:
            b1, b2 = c.get("b1_id"), c.get("b2_id")
            if b1 is not None and b2 is not None:
                deg[int(b1)] = deg.get(int(b1), 0) + 1
                deg[int(b2)] = deg.get(int(b2), 0) + 1
        n_b0_calc = max(0, nb - len(deg))
        if n_b0_calc > 0:
            hist[0] = n_b0_calc
        for d in deg.values():
            hist[d] = hist.get(d, 0) + 1

    n_b0 = hist.get(0, 0)
    n_b1 = hist.get(1, 0)
    # Use histogram total edges if coord_hist was provided from full model; otherwise active contacts
    sum_deg = sum(k * v for k, v in hist.items())
    two_nc = sum_deg if sum_deg > 0 else 2 * n_c_active
    nb_eff = sum(hist.values()) if sum(hist.values()) > 0 else nb

    c_n = (two_nc / float(nb_eff)) if nb_eff > 0 else 0.0
    denom_m = nb_eff - n_b0 - n_b1
    c_m = ((two_nc - n_b1) / float(denom_m)) if denom_m > 0 else 0.0
    rattler_pct = (100.0 * (n_b0 + n_b1) / float(nb_eff)) if nb_eff > 0 else 0.0
    slip_pct = (100.0 * n_slip / float(n_c_all)) if n_c_all > 0 else 0.0
    slip_unb_pct = (100.0 * n_slip_unbonded / float(len(unbonded))) if unbonded else 0.0
    coord_prob = {k: (v / float(nb_eff)) for k, v in sorted(hist.items())} if nb_eff > 0 else {}

    return {
        "n_balls": nb_eff,
        "n_contacts_all": n_c_all,
        "n_contacts_active": int(two_nc // 2),
        "n_b0": n_b0,
        "n_b1": n_b1,
        "rattler_pct": rattler_pct,
        "c_n": c_n,
        "c_m": c_m,
        "n_slip": n_slip,
        "slip_ratio_pct": slip_pct,
        "slip_unbonded_pct": slip_unb_pct,
        "coord_hist": hist,
        "coord_prob": coord_prob,
    }


def _dev_norm_3x3(t: Sequence[Sequence[float]]) -> float:
    """Exact 3x3 deviatoric tensor norm sqrt((3/2) * T_ij T_ij) including all off-diagonal pairs."""
    sq = sum(float(t[i][j]) ** 2 for i in range(3) for j in range(3))
    return math.sqrt(1.5 * sq)


def compute_rot_sff_anisotropy(
    contacts: Iterable[dict[str, Any]],
    *,
    n_u: int = 24,
    n_v: int = 12,
) -> dict[str, Any]:
    """Compute Rothenburg (1980/1989) 3D Stress-Force-Fabric anisotropy (a_c, a_n, a_t) & eta_SFF."""
    comp = [c for c in contacts if float(c.get("fn", 0.0)) > 0.0]
    fab = compute_oda_fabric_3d(comp)
    a_c = fab["anisotropy_ac"]
    if not comp:
        zero3 = [[0.0, 0.0, 0.0] for _ in range(3)]
        return {
            "n_comp_contacts": 0, "f0_mean_newton": 0.0,
            "a_c": 0.0, "a_n": 0.0, "a_t": 0.0, "eta_sff": 0.0,
            "contrib_ac": 0.0, "contrib_an": 0.0, "contrib_at": 0.0,
            "tensor_an": zero3, "tensor_at": zero3,
        }

    half_u = n_u // 2
    two_pi = 2.0 * math.pi
    du = two_pi / n_u
    dv = math.pi / n_v
    cnt = [[0 for _ in range(n_v)] for _ in range(n_u)]
    fn_sum = [[0.0 for _ in range(n_v)] for _ in range(n_u)]
    ft_sum = [[[0.0, 0.0, 0.0] for _ in range(n_v)] for _ in range(n_u)]

    for c in comp:
        nx, ny, nz = float(c.get("nx", 0.0)), float(c.get("ny", 0.0)), float(c.get("nz", 0.0))
        mag = math.sqrt(nx * nx + ny * ny + nz * nz)
        if mag <= 1e-12:
            continue
        nx, ny, nz = nx / mag, ny / mag, nz / mag
        fn = float(c["fn"])
        # Ensure shear force vector is strictly orthogonal to unit normal
        fx, fy, fz = float(c.get("fsx", 0.0)), float(c.get("fsy", 0.0)), float(c.get("fsz", 0.0))
        dot_t = fx * nx + fy * ny + fz * nz
        fx -= dot_t * nx
        fy -= dot_t * ny
        fz -= dot_t * nz

        u = math.atan2(ny, nx) % two_pi
        v = math.acos(max(-1.0, min(1.0, nz)))
        m = int(u / du) % n_u
        n = min(n_v - 1, max(0, int(v / dv)))
        m_opp = (m + half_u) % n_u
        n_opp = n_v - 1 - n

        # Antipodal symmetry: n -> -n preserves fn and flips ft -> -ft (so ft_i * n_j is even)
        cnt[m][n] += 1
        fn_sum[m][n] += fn
        ft_sum[m][n][0] += fx
        ft_sum[m][n][1] += fy
        ft_sum[m][n][2] += fz

        cnt[m_opp][n_opp] += 1
        fn_sum[m_opp][n_opp] += fn
        ft_sum[m_opp][n_opp][0] -= fx
        ft_sum[m_opp][n_opp][1] -= fy
        ft_sum[m_opp][n_opp][2] -= fz

    omega_cov = 0.0
    f0_acc = 0.0
    g_ten = [[0.0, 0.0, 0.0] for _ in range(3)]
    fn_ten = [[0.0, 0.0, 0.0] for _ in range(3)]
    ft_ten = [[0.0, 0.0, 0.0] for _ in range(3)]

    for m in range(n_u):
        u_mid = (m + 0.5) * du
        cu, su = math.cos(u_mid), math.sin(u_mid)
        for n in range(n_v):
            k = cnt[m][n]
            if k == 0:
                continue
            v0, v1 = n * dv, (n + 1) * dv
            v_mid = 0.5 * (v0 + v1)
            sa = du * (math.cos(v0) - math.cos(v1))
            sv, cv = math.sin(v_mid), math.cos(v_mid)
            ng = (sv * cu, sv * su, cv)
            fn_bar = fn_sum[m][n] / k
            ft_bar = (ft_sum[m][n][0] / k, ft_sum[m][n][1] / k, ft_sum[m][n][2] / k)
            omega_cov += sa
            f0_acc += fn_bar * sa
            for i in range(3):
                for j in range(3):
                    g_ten[i][j] += ng[i] * ng[j] * sa
                    fn_ten[i][j] += fn_bar * ng[i] * ng[j] * sa
                    ft_ten[i][j] += ft_bar[i] * ng[j] * sa

    if omega_cov <= 1e-12 or f0_acc <= 1e-12:
        zero3 = [[0.0, 0.0, 0.0] for _ in range(3)]
        return {
            "n_comp_contacts": len(comp), "f0_mean_newton": 0.0,
            "a_c": a_c, "a_n": 0.0, "a_t": 0.0, "eta_sff": 0.4 * a_c,
            "contrib_ac": 0.4 * a_c, "contrib_an": 0.0, "contrib_at": 0.0,
            "tensor_an": zero3, "tensor_at": zero3,
        }

    f0 = f0_acc / omega_cov
    for i in range(3):
        for j in range(3):
            g_ten[i][j] /= omega_cov
            fn_ten[i][j] /= omega_cov
            ft_ten[i][j] /= omega_cov

    # Subtract exact discrete geometric baseline f0 * G_ij to eliminate quadrature bias on constant fn
    raw_an = [[7.5 * (fn_ten[i][j] - f0 * g_ten[i][j]) / f0 for j in range(3)] for i in range(3)]
    tr_an = (raw_an[0][0] + raw_an[1][1] + raw_an[2][2]) / 3.0
    an_ten = [[raw_an[i][j] - (tr_an if i == j else 0.0) for j in range(3)] for i in range(3)]
    ft_sym = [[0.5 * (ft_ten[i][j] + ft_ten[j][i]) for j in range(3)] for i in range(3)]
    tr_ft = (ft_sym[0][0] + ft_sym[1][1] + ft_sym[2][2]) / 3.0
    at_ten = [
        [5.0 * (ft_sym[i][j] - (tr_ft if i == j else 0.0)) / f0 for j in range(3)]
        for i in range(3)
    ]

    a_n = _dev_norm_3x3(an_ten)
    a_t = _dev_norm_3x3(at_ten)
    c_ac, c_an, c_at = 0.4 * a_c, 0.4 * a_n, 0.6 * a_t
    eta_sff = c_ac + c_an + c_at
    return {
        "n_comp_contacts": len(comp),
        "f0_mean_newton": f0,
        "a_c": a_c,
        "a_n": a_n,
        "a_t": a_t,
        "eta_sff": eta_sff,
        "contrib_ac": c_ac,
        "contrib_an": c_an,
        "contrib_at": c_at,
        "tensor_an": an_ten,
        "tensor_at": at_ten,
    }


def analyze_sff_and_coordination(
    contacts: Sequence[dict[str, Any]],
    *,
    n_balls: int,
    coord_hist: Mapping[str | int, int] | None = None,
    n_u: int = 24,
    n_v: int = 12,
) -> dict[str, Any]:
    """Combined Wave M1-C micromechanics audit: Rothenburg SFF + Thornton C_M + sliding ratio S."""
    return {
        "sff": compute_rot_sff_anisotropy(contacts, n_u=n_u, n_v=n_v),
        "coordination": compute_coordination_and_slip(contacts, n_balls=n_balls, coord_hist=coord_hist),
    }
