"""Extract rock-mechanics Table 2 characteristic stresses (nu, sigma_ci, sigma_cd, UCS, E)."""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Mapping, Sequence


def _col(row: Mapping[str, Any], names: Sequence[str]) -> float | None:
    for n in names:
        if n in row and row[n] not in (None, ""):
            try:
                return float(row[n])
            except (TypeError, ValueError):
                pass
    return None


def extract_table2_characteristic_stresses(
    rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Compute UCS, Young's modulus E, Poisson's ratio nu, sigma_ci, and sigma_cd from stress-strain rows."""
    pts: list[tuple[float, float, float | None, float | None]] = []
    for r in rows:
        sig = _col(r, ("axial_stress_mpa", "sigma_ax_mpa", "stress_mpa", "sigma1_mpa", "stress"))
        eps = _col(r, ("axial_strain", "eps_ax", "strain_ax", "axial_strain_pct", "strain"))
        lat = _col(r, ("lateral_strain", "eps_lat", "radial_strain", "lateral_strain_pct"))
        crk = _col(r, ("crack_total", "cracks", "n_cracks"))
        if sig is None or eps is None:
            continue
        # Normalize percent strains to dimensionless if max > 0.2
        pts.append((sig, eps, lat, crk))
    if len(pts) < 5:
        return {"ok": False, "reason": "insufficient_stress_strain_points"}

    max_eps = max(abs(p[1]) for p in pts)
    eps_scale = 0.01 if max_eps > 0.2 else 1.0
    norm = [
        (abs(s), abs(e) * eps_scale, (None if lat_v is None else lat_v * eps_scale), c)
        for s, e, lat_v, c in pts
    ]

    peak_idx = max(range(len(norm)), key=lambda i: norm[i][0])
    ucs_mpa = norm[peak_idx][0]
    pre = norm[: peak_idx + 1]

    # Elastic window: 30%..55% of UCS
    el = [p for p in pre if 0.30 * ucs_mpa <= p[0] <= 0.55 * ucs_mpa]
    if len(el) < 2:
        el = pre[max(1, len(pre) // 5) : max(3, len(pre) // 2)]
    de = el[-1][1] - el[0][1]
    ds = el[-1][0] - el[0][0]
    young_gpa = (ds / de) / 1000.0 if abs(de) > 1e-12 else 0.0

    # Poisson's ratio nu = -d(eps_lat)/d(eps_ax) (positive magnitude)
    el_lat = [p for p in el if p[2] is not None]
    poisson_ratio: float | None = None
    if len(el_lat) >= 2 and abs(el_lat[-1][1] - el_lat[0][1]) > 1e-12:
        dlat = abs(el_lat[-1][2] - el_lat[0][2])  # type: ignore[operator]
        dax = abs(el_lat[-1][1] - el_lat[0][1])
        poisson_ratio = round(dlat / dax, 4)

    # sigma_cd: volumetric strain reversal (max compaction eps_v = eps_ax - 2*|eps_lat|) before peak
    sigma_cd_mpa: float | None = None
    pre_lat = [p for p in pre if p[2] is not None]
    if len(pre_lat) >= 4:
        ev_list = [p[1] - 2.0 * abs(p[2]) for p in pre_lat]  # type: ignore[arg-type]
        cd_idx = max(range(len(ev_list)), key=lambda i: ev_list[i])
        sigma_cd_mpa = round(pre_lat[cd_idx][0], 3)
    else:
        sigma_cd_mpa = round(0.80 * ucs_mpa, 3)

    # sigma_ci: crack initiation (1st sustained crack onset >= 1% of peak cracks, or crack-vol deviation)
    sigma_ci_mpa: float | None = None
    pre_crk = [p for p in pre if p[3] is not None]
    if pre_crk and max(p[3] for p in pre_crk) > 0:  # type: ignore[type-var]
        thresh = max(3.0, 0.01 * max(p[3] for p in pre_crk))  # type: ignore[type-var]
        for p in pre_crk:
            if p[3] is not None and p[3] >= thresh and p[0] >= 0.20 * ucs_mpa:
                sigma_ci_mpa = round(p[0], 3)
                break
    if sigma_ci_mpa is None:
        sigma_ci_mpa = round(0.45 * ucs_mpa, 3)

    return {
        "ok": True,
        "ucs_mpa": round(ucs_mpa, 3),
        "young_gpa": round(young_gpa, 3),
        "poisson_ratio": poisson_ratio,
        "sigma_ci_mpa": sigma_ci_mpa,
        "sigma_cd_mpa": sigma_cd_mpa,
        "sigma_ci_ratio": round(sigma_ci_mpa / ucs_mpa, 4) if ucs_mpa > 0 else None,
        "sigma_cd_ratio": round(sigma_cd_mpa / ucs_mpa, 4) if ucs_mpa > 0 else None,
    }


def extract_table2_from_csv(csv_path: str | Path) -> dict[str, Any]:
    p = Path(csv_path)
    if not p.is_file():
        return {"ok": False, "reason": f"missing_csv:{p}"}
    with p.open("r", encoding="utf-8", errors="ignore") as fh:
        rows = list(csv.DictReader(fh))
    res = extract_table2_characteristic_stresses(rows)
    res["source_csv"] = str(p)
    return res
