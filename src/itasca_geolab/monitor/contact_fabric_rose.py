"""360-degree contact rose histogram, strong force chain filter & Oda (1982) fabric tensor."""
from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any, Iterable, Sequence

PLANE_AXES: dict[str, tuple[str, str]] = {
    "xz": ("nx", "nz"),
    "xy": ("nx", "ny"),
    "yz": ("ny", "nz"),
}


def _quantile_sorted(sorted_vals: Sequence[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = max(0.0, min(1.0, q)) * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = pos - lo
    return float(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac)


def load_contacts_csv(csv_path: str | Path) -> list[dict[str, Any]]:
    """Load real contact snapshot CSV exported by sav_extractor (wave_m1 profile)."""
    rows: list[dict[str, Any]] = []
    with Path(csv_path).open("r", encoding="utf-8", errors="replace", newline="") as fh:
        reader = csv.DictReader(fh)
        for rec in reader:
            try:
                rows.append({
                    "nx": float(rec.get("nx", 0.0)),
                    "ny": float(rec.get("ny", 0.0)),
                    "nz": float(rec.get("nz", 0.0)),
                    "fn": float(rec.get("fn", 0.0)),
                    "fs": float(rec.get("fs", 0.0)),
                    "x": float(rec.get("x", 0.0)),
                    "y": float(rec.get("y", 0.0)),
                    "z": float(rec.get("z", 0.0)),
                    "bonded": str(rec.get("bonded", "0")).strip().lower() in {"1", "true", "yes"},
                })
            except (TypeError, ValueError):
                continue
    return rows


def filter_strong_force_chains(
    contacts: Iterable[dict[str, Any]],
    *,
    quantile_cut: float = 0.75,
) -> tuple[list[dict[str, Any]], float]:
    """Select strong compressive force chains: fn > 0 AND fn >= quantile(fn_comp, 0.75)."""
    comp = [c for c in contacts if float(c.get("fn", 0.0)) > 0.0]
    if not comp:
        return [], 0.0
    fns = sorted(float(c["fn"]) for c in comp)
    q_thresh = _quantile_sorted(fns, quantile_cut)
    strong = [c for c in comp if float(c["fn"]) >= q_thresh - 1e-15]
    return strong, q_thresh


def _project_unit_2d(contact: dict[str, Any], plane: str = "xz") -> tuple[float, float] | None:
    if plane not in PLANE_AXES:
        raise ValueError(f"Unsupported plane '{plane}'; expected one of {tuple(PLANE_AXES)}")
    k1, k2 = PLANE_AXES[plane]
    u = float(contact.get(k1, 0.0))
    v = float(contact.get(k2, 0.0))
    mag = math.hypot(u, v)
    if mag <= 1e-12:
        return None
    return u / mag, v / mag


def compute_rose_histogram_360(
    contacts: Iterable[dict[str, Any]],
    *,
    plane: str = "xz",
    n_bins: int = 36,
    use_strike: bool = False,
    weight_by_fn: bool = False,
) -> dict[str, Any]:
    """Build strictly 360-degree centrally symmetric rose histogram (never truncated mod-180)."""
    if n_bins < 4 or n_bins % 2 != 0:
        raise ValueError("n_bins must be an even integer >= 4 to guarantee 360-deg symmetry.")
    counts = [0.0] * n_bins
    half = n_bins // 2
    bin_width = 360.0 / n_bins
    n_used = 0
    for c in contacts:
        uv = _project_unit_2d(c, plane=plane)
        if uv is None:
            continue
        u, v = uv
        if use_strike:
            # Contact plane strike = rot90(normal)
            u, v = -v, u
        deg = math.degrees(math.atan2(v, u)) % 180.0
        idx = int(deg // bin_width) % half
        w = max(float(c.get("fn", 0.0)), 0.0) if weight_by_fn else 1.0
        counts[idx] += w
        counts[idx + half] += w
        n_used += 1

    edges = [i * bin_width for i in range(n_bins + 1)]
    centers = [(i + 0.5) * bin_width for i in range(n_bins)]
    max_val = max(counts) if counts else 0.0
    peak_idx = counts.index(max_val) if max_val > 0.0 else 0
    return {
        "plane": plane,
        "orientation_basis": "strike" if use_strike else "normal",
        "n_bins": n_bins,
        "n_contacts": n_used,
        "bin_edges_deg": edges,
        "bin_centers_deg": centers,
        "counts": counts,
        "peak_angle_deg": centers[peak_idx] if n_used > 0 else 0.0,
        "max_bin_value": max_val,
        "is_360_symmetric": all(abs(counts[i] - counts[i + half]) < 1e-12 for i in range(half)),
    }


def compute_contact_fabric(
    contacts: Iterable[dict[str, Any]],
    *,
    plane: str = "xz",
    use_strike: bool = True,
    n_balls: int | None = None,
) -> dict[str, Any]:
    """Compute Oda (1982) 2nd-order fabric tensor F_ij = (1/N) sum(s_i s_j), anisotropy A & strike."""
    f11 = f12 = f22 = 0.0
    n_used = 0
    n_bonded = 0
    for c in contacts:
        uv = _project_unit_2d(c, plane=plane)
        if uv is None:
            continue
        u, v = uv
        if use_strike:
            u, v = -v, u
        f11 += u * u
        f12 += u * v
        f22 += v * v
        n_used += 1
        if c.get("bonded"):
            n_bonded += 1

    if n_used == 0:
        return {
            "plane": plane,
            "basis": "strike" if use_strike else "normal",
            "n_contacts": 0,
            "n_bonded": 0,
            "F11": 0.0,
            "F12": 0.0,
            "F22": 0.0,
            "lambda1": 0.0,
            "lambda2": 0.0,
            "anisotropy_A": 0.0,
            "strike_deg": 0.0,
            "coordination_number": None,
        }

    f11 /= n_used
    f12 /= n_used
    f22 /= n_used
    tr = f11 + f22
    disc = math.hypot(f11 - f22, 2.0 * f12)
    lam1 = 0.5 * (tr + disc)
    lam2 = max(0.0, 0.5 * (tr - disc))
    aniso = (lam1 - lam2) / (lam1 + lam2) if (lam1 + lam2) > 1e-15 else 0.0
    # Principal eigenvector angle in [0, 180)
    theta = 0.5 * math.atan2(2.0 * f12, f11 - f22)
    axis_deg = math.degrees(theta) % 180.0
    strike_deg = axis_deg if use_strike else ((axis_deg + 90.0) % 180.0)
    normal_deg = ((axis_deg + 90.0) % 180.0) if use_strike else axis_deg
    coord_num = (2.0 * n_used / float(n_balls)) if (n_balls and n_balls > 0) else None
    return {
        "plane": plane,
        "basis": "strike" if use_strike else "normal",
        "n_contacts": n_used,
        "n_bonded": n_bonded,
        "F11": f11,
        "F12": f12,
        "F22": f22,
        "lambda1": lam1,
        "lambda2": lam2,
        "anisotropy_A": aniso,
        "principal_normal_deg": normal_deg,
        "strike_deg": strike_deg,
        "coordination_number": coord_num,
    }


def analyze_contact_network(
    contacts: Sequence[dict[str, Any]],
    *,
    plane: str = "xz",
    n_bins: int = 36,
    n_balls: int | None = None,
    panels: str = "auto",
) -> dict[str, Any]:
    """Full contact-rose + strong force chain + Oda fabric audit for one snapshot."""
    strong, q75 = filter_strong_force_chains(contacts)
    bonded_ratio = (
        sum(1 for c in contacts if c.get("bonded")) / len(contacts) if contacts else 0.0
    )
    resolved_panels = (
        ["all", "strong"] if (panels == "auto" and bonded_ratio > 0.05) or panels == "both"
        else ([panels] if panels in {"all", "strong"} else ["all"])
    )
    all_rose = compute_rose_histogram_360(contacts, plane=plane, n_bins=n_bins, use_strike=False)
    strong_rose = compute_rose_histogram_360(strong, plane=plane, n_bins=n_bins, use_strike=False)
    all_fab = compute_contact_fabric(contacts, plane=plane, use_strike=True, n_balls=n_balls)
    strong_fab = compute_contact_fabric(strong, plane=plane, use_strike=True, n_balls=n_balls)
    checks = {
        "symmetric_360_all": all_rose["is_360_symmetric"],
        "symmetric_360_strong": strong_rose["is_360_symmetric"],
        "anisotropy_in_range": 0.0 <= all_fab["anisotropy_A"] <= 1.0 and 0.0 <= strong_fab["anisotropy_A"] <= 1.0,
        "strong_sharper_than_all": strong_fab["anisotropy_A"] >= all_fab["anisotropy_A"] - 1e-6,
    }
    return {
        "plane": plane,
        "panels": resolved_panels,
        "n_all": len(contacts),
        "n_strong": len(strong),
        "strong_fraction_pct": (100.0 * len(strong) / len(contacts)) if contacts else 0.0,
        "bonded_fraction_pct": 100.0 * bonded_ratio,
        "q75_fn_newton": q75,
        "all_rose": all_rose,
        "strong_rose": strong_rose,
        "all_fabric": all_fab,
        "strong_fabric": strong_fab,
        "self_checks": checks,
    }
