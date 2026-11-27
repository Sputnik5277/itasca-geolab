"""Deterministic 3D moment tensor AE inversion (S-11 core: zero random, real .sav/.csv only)."""
from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any, Callable, Sequence


def sym3_eigenvalues(m: Sequence[Sequence[float]]) -> list[float]:
    """Closed-form analytical eigenvalues (sorted ascending) for a 3x3 real symmetric matrix."""
    a, d, f = float(m[0][0]), float(m[0][1]), float(m[0][2])
    b, e = float(m[1][1]), float(m[1][2])
    c = float(m[2][2])
    p1 = d * d + f * f + e * e
    if p1 < 1e-30:
        return sorted([a, b, c])
    q = (a + b + c) / 3.0
    p2 = (a - q) ** 2 + (b - q) ** 2 + (c - q) ** 2 + 2.0 * p1
    p = math.sqrt(p2 / 6.0)
    if p < 1e-30:
        return [q, q, q]
    b00, b11, b22 = (a - q) / p, (b - q) / p, (c - q) / p
    b01, b02, b12 = d / p, f / p, e / p
    det_b = (
        b00 * (b11 * b22 - b12 * b12)
        - b01 * (b01 * b22 - b12 * b02)
        + b02 * (b01 * b12 - b11 * b02)
    )
    r = max(-1.0, min(1.0, 0.5 * det_b))
    phi = math.acos(r) / 3.0
    eig1 = q + 2.0 * p * math.cos(phi)
    eig3 = q + 2.0 * p * math.cos(phi + 2.0 * math.pi / 3.0)
    eig2 = 3.0 * q - eig1 - eig3
    return sorted([eig1, eig2, eig3])


def hanks_kanamori_mw(m0: float) -> float:
    """Convert scalar seismic moment M0 (N*m) to Hanks-Kanamori moment magnitude Mw."""
    return (2.0 / 3.0) * math.log10(max(float(m0), 1e-30)) - 6.0


def feignier_young_r_value(eigvals: Sequence[float]) -> float:
    """Compute Feignier & Young (1992) isotropic-to-deviatoric ratio R in [-100, +100]."""
    tr = sum(eigvals)
    iso = tr / 3.0
    dev = [v - iso for v in eigvals]
    max_dev = max(abs(d) for d in dev)
    denom = abs(tr) + max_dev
    if denom <= 1e-30:
        return 0.0
    return 100.0 * tr / denom


def compute_moment_tensor_from_crack(
    *,
    normal: Sequence[float],
    opening: float,
    slip_vec: Sequence[float],
    area: float,
    young_modulus: float = 30.0e9,
    poisson_ratio: float = 0.25,
) -> dict[str, Any]:
    """Compute 3x3 symmetric moment tensor M_kl from real crack displacement discontinuity."""
    nx, ny, nz = float(normal[0]), float(normal[1]), float(normal[2])
    nmag = math.sqrt(nx * nx + ny * ny + nz * nz)
    if nmag <= 1e-12:
        nx, ny, nz = 0.0, 0.0, 1.0
    else:
        nx, ny, nz = nx / nmag, ny / nmag, nz / nmag

    nu = max(0.0, min(0.49, float(poisson_ratio)))
    mu = float(young_modulus) / (2.0 * (1.0 + nu))
    lam = float(young_modulus) * nu / ((1.0 + nu) * (1.0 - 2.0 * nu))
    n_vec = (nx, ny, nz)
    d_vec = (
        float(opening) * nx + float(slip_vec[0]),
        float(opening) * ny + float(slip_vec[1]),
        float(opening) * nz + float(slip_vec[2]),
    )
    dn = d_vec[0] * nx + d_vec[1] * ny + d_vec[2] * nz
    a_val = max(float(area), 0.0)
    mt = [[0.0, 0.0, 0.0] for _ in range(3)]
    for i in range(3):
        for j in range(3):
            delta_ij = 1.0 if i == j else 0.0
            mt[i][j] = a_val * (
                lam * dn * delta_ij + mu * (d_vec[i] * n_vec[j] + d_vec[j] * n_vec[i])
            )
    eigs = sym3_eigenvalues(mt)
    m0 = math.sqrt(0.5 * sum(v * v for v in eigs))
    mw = hanks_kanamori_mw(m0)
    r_val = feignier_young_r_value(eigs)
    mech = "tension" if r_val > 30.0 else ("implosion" if r_val < -30.0 else "shear")
    return {
        "tensor": mt,
        "eigenvalues": eigs,
        "m0": m0,
        "mw": mw,
        "r_val": r_val,
        "mechanism": mech,
    }


def cluster_cracks_union_find(
    cracks: Sequence[dict[str, Any]],
    *,
    d_thresh: float | None = 0.008,
    dt_thresh: float = 0.02,
) -> list[list[int]]:
    """Deterministic spatiotemporal Union-Find clustering of micro-cracks into AE events."""
    n = len(cracks)
    if n == 0:
        return []
    parent = list(range(n))

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: int, b: int) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    order = sorted(range(n), key=lambda i: float(cracks[i].get("age", 0.0)))
    d2 = d_thresh * d_thresh
    for pos_i, i in enumerate(order):
        ci = cracks[i]
        ti = float(ci.get("age", 0.0))
        xi, yi, zi = float(ci.get("x", 0.0)), float(ci.get("y", 0.0)), float(ci.get("z", 0.0))
        for pos_j in range(pos_i + 1, n):
            j = order[pos_j]
            cj = cracks[j]
            if float(cj.get("age", 0.0)) - ti > dt_thresh:
                break
            dx = float(cj.get("x", 0.0)) - xi
            dy = float(cj.get("y", 0.0)) - yi
            dz = float(cj.get("z", 0.0)) - zi
            if dx * dx + dy * dy + dz * dz <= d2:
                _union(i, j)

    groups: dict[int, list[int]] = {}
    for i in order:
        groups.setdefault(_find(i), []).append(i)
    return list(groups.values())


def _tangent_unit(nx: float, ny: float, nz: float) -> tuple[float, float, float]:
    ref = (1.0, 0.0, 0.0) if abs(nx) < 0.9 else (0.0, 1.0, 0.0)
    tx = ny * ref[2] - nz * ref[1]
    ty = nz * ref[0] - nx * ref[2]
    tz = nx * ref[1] - ny * ref[0]
    mag = math.sqrt(tx * tx + ty * ty + tz * tz)
    return (tx / mag, ty / mag, tz / mag) if mag > 1e-12 else (1.0, 0.0, 0.0)


def resolve_effective_d_thresh(
    cracks: Sequence[dict[str, Any]], d_thresh: float | None
) -> float:
    """Resolve spatial clustering radius; auto-scales to ~2x mean crack radius when None."""
    if d_thresh is not None:
        return float(d_thresh)
    radii = [float(c.get("radius", 0.0)) for c in cracks if float(c.get("radius", 0.0)) > 0.0]
    if radii:
        mean_r = sum(radii) / len(radii)
        return max(min(2.0 * mean_r, 0.004), 0.001)
    return 0.0025


def resolve_effective_dt_thresh(
    cracks: Sequence[dict[str, Any]], dt_thresh: float | None
) -> float:
    """Auto-scale physical-seconds dt_thresh so millisecond explicit runs do not collapse into 1 AE event."""
    ages = [float(c.get("age", 0.0)) for c in cracks]
    span = (max(ages) - min(ages)) if ages else 0.0
    if dt_thresh is None:
        return max(span / 120.0, 1.0e-5) if span > 0.0 else 0.02
    if len(cracks) >= 20 and span > 0.0 and float(dt_thresh) > span / 25.0:
        return max(span / 120.0, 1.0e-5)
    return float(dt_thresh)


def _resolve_crack_young_modulus(
    ck: dict[str, Any],
    young_modulus: float,
    young_modulus_fn: Callable[[float, float, float], float] | None,
) -> float:
    """Resolve scalar or spatially varying local Young's modulus E(x,y,z) (Pa) with fail-closed validation."""
    if young_modulus_fn is not None:
        e_val = float(
            young_modulus_fn(
                float(ck.get("x", 0.0)),
                float(ck.get("y", 0.0)),
                float(ck.get("z", 0.0)),
            )
        )
    else:
        e_val = float(young_modulus)
    if not math.isfinite(e_val) or e_val <= 0.0:
        raise ValueError(f"Invalid positive Young's modulus E={e_val!r}")
    return e_val


def _compute_single_crack_mt(
    ck: dict[str, Any],
    *,
    young_modulus: float,
    poisson_ratio: float,
    shear_opening_mode: str,
    young_modulus_fn: Callable[[float, float, float], float] | None = None,
) -> tuple[dict[str, Any], bool, bool]:
    """Compute single-crack 3x3 moment tensor honoring pure_slip shear opening zeroing and optional E(r)."""
    nx, ny, nz = float(ck.get("nx", 0.0)), float(ck.get("ny", 0.0)), float(ck.get("nz", 1.0))
    tx, ty, tz = _tangent_unit(nx, ny, nz)
    slip_mag = float(ck.get("slip", 0.0))
    area = float(ck.get("area", math.pi * float(ck.get("radius", 0.0015)) ** 2))
    mode_low = str(ck.get("mode", "")).strip().lower()
    is_ten = mode_low.startswith("ten")
    is_shear = mode_low.startswith(("shr", "shear"))
    raw_opening = float(ck.get("opening", 0.0))
    opening_eff = 0.0 if (is_shear and shear_opening_mode == "pure_slip") else raw_opening
    e_loc = _resolve_crack_young_modulus(ck, young_modulus, young_modulus_fn)
    res = compute_moment_tensor_from_crack(
        normal=(nx, ny, nz),
        opening=opening_eff,
        slip_vec=(slip_mag * tx, slip_mag * ty, slip_mag * tz),
        area=area,
        young_modulus=e_loc,
        poisson_ratio=poisson_ratio,
    )
    return res, is_ten, is_shear


def invert_cracks_to_ae_events(
    cracks: Sequence[dict[str, Any]],
    *,
    d_thresh: float = 0.008,
    dt_thresh: float | None = 0.02,
    young_modulus: float = 30.0e9,
    poisson_ratio: float = 0.25,
    shear_opening_mode: str = "pure_slip",
    young_modulus_fn: Callable[[float, float, float], float] | None = None,
) -> list[dict[str, Any]]:
    """Cluster real cracks into AE events and sum 3x3 moment tensors per cluster.

    Parameters
    ----------
    shear_opening_mode:
        - ``"pure_slip"`` (default, Anchor #7 fix): for ``mode == "shear"`` cracks, zero out normal
          contact-gap ``opening`` when assembling the dislocation tensor so pure shear slip is not
          falsely biased into positive Feignier-Young R > +30 by normal separation gaps.
        - ``"raw"``: preserve legacy behavior passing raw ``opening`` for all crack modes.
    """
    if shear_opening_mode not in ("pure_slip", "raw"):
        raise ValueError(f"Unsupported shear_opening_mode={shear_opening_mode!r}; expected 'pure_slip' or 'raw'")
    eff_d = resolve_effective_d_thresh(cracks, d_thresh)
    eff_dt = resolve_effective_dt_thresh(cracks, dt_thresh)
    clusters = cluster_cracks_union_find(cracks, d_thresh=eff_d, dt_thresh=eff_dt)
    if not clusters:
        return []
    ages_all = [float(c.get("age", 0.0)) for c in cracks]
    t_min, t_max = min(ages_all), max(ages_all)
    t_span = max(t_max - t_min, 1e-12)
    events: list[dict[str, Any]] = []
    for eid, idxs in enumerate(clusters):
        mt_sum = [[0.0, 0.0, 0.0] for _ in range(3)]
        ten_n = shr_n = 0
        xs = ys = zs = ages = 0.0
        t_start = min(float(cracks[k].get("age", 0.0)) for k in idxs)
        t_end = max(float(cracks[k].get("age", 0.0)) for k in idxs)
        m0_peak = -1.0
        t_peak_m0 = t_start
        for k in idxs:
            ck = cracks[k]
            res, is_ten, _ = _compute_single_crack_mt(
                ck,
                young_modulus=young_modulus,
                poisson_ratio=poisson_ratio,
                shear_opening_mode=shear_opening_mode,
                young_modulus_fn=young_modulus_fn,
            )
            ck_age = float(ck.get("age", 0.0))
            if res["m0"] > m0_peak or (res["m0"] == m0_peak and ck_age < t_peak_m0):
                m0_peak = res["m0"]
                t_peak_m0 = ck_age
            for r in range(3):
                for c in range(3):
                    mt_sum[r][c] += res["tensor"][r][c]
            if is_ten:
                ten_n += 1
            else:
                shr_n += 1
            xs += float(ck.get("x", 0.0))
            ys += float(ck.get("y", 0.0))
            zs += float(ck.get("z", 0.0))
            ages += ck_age
        cnt = len(idxs)
        eigs = sym3_eigenvalues(mt_sum)
        m0 = math.sqrt(0.5 * sum(v * v for v in eigs))
        mw = hanks_kanamori_mw(m0)
        r_val = feignier_young_r_value(eigs)
        age_mean = ages / cnt
        duration_s = max(t_end - t_start, 0.0)
        rise_time_s = max(t_peak_m0 - t_start, 0.0)
        m0_peak_eff = max(m0_peak, 0.0)
        has_quasi = cnt >= 2 and duration_s > 0.0 and m0_peak_eff > 0.0
        q_ra = (rise_time_s / math.sqrt(m0_peak_eff)) if has_quasi else None
        q_af = (cnt / duration_s) if has_quasi else None
        events.append({
            "event_id": eid,
            "n_cracks": cnt,
            "tension_cracks": ten_n,
            "shear_cracks": shr_n,
            "dominant_type": "tension" if ten_n >= shr_n else "shear",
            "x": xs / cnt,
            "y": ys / cnt,
            "z": zs / cnt,
            "age_s": age_mean,
            "t_start": t_start,
            "t_end": t_end,
            "t_peak_m0": t_peak_m0,
            "duration_s": duration_s,
            "rise_time_s": rise_time_s,
            "m0_peak": m0_peak_eff,
            "q_ra": q_ra,
            "q_af": q_af,
            "tau_mean": (age_mean - t_min) / t_span,
            "m0": m0,
            "mw": mw,
            "r_val": r_val,
            "shear_opening_mode": shear_opening_mode,
        })
    return events




def compute_per_crack_m0_timeseries(
    cracks: Sequence[dict[str, Any]],
    *,
    n_bins: int = 150,
    t_start: float | None = None,
    t_end: float | None = None,
    young_modulus: float = 30.0e9,
    poisson_ratio: float = 0.25,
    shear_opening_mode: str = "pure_slip",
    young_modulus_fn: Callable[[float, float, float], float] | None = None,
    t_peak_stress: float | None = None,
) -> dict[str, Any]:
    """Export per-crack pure_slip M0(age) binned timeseries (distinct from Union-Find cluster t_peak_m0)."""
    nb = int(n_bins)
    if nb < 1:
        raise ValueError(f"n_bins must be >= 1, got {n_bins!r}")
    if shear_opening_mode not in ("pure_slip", "raw"):
        raise ValueError(f"Unsupported shear_opening_mode={shear_opening_mode!r}; expected 'pure_slip' or 'raw'")
    if not math.isfinite(float(young_modulus)) or float(young_modulus) <= 0.0:
        raise ValueError(f"Invalid positive young_modulus={young_modulus!r}")
    ages: list[float] = []
    for ck in cracks:
        ag = float(ck.get("age", 0.0))
        if not math.isfinite(ag):
            raise ValueError(f"Non-finite crack age={ag!r}")
        ages.append(ag)
    t0 = float(t_start) if t_start is not None else (min(ages) if ages else 0.0)
    t1 = float(t_end) if t_end is not None else (max(ages) if ages else 1.0)
    if (not cracks or (t_start is not None and t_end is not None)) and t1 <= t0:
        raise ValueError(f"t_end ({t1}) must exceed t_start ({t0})")
    dt = max(t1 - t0, 1e-12) / nb
    bin_t = [t0 + (i + 0.5) * dt for i in range(nb)]
    crack_rate = [0] * nb
    m0_rate = [0.0] * nb
    in_win = 0
    for ck, ag in zip(cracks, ages):
        if ag < t0 or ag > t1:
            continue
        res, _, _ = _compute_single_crack_mt(
            ck, young_modulus=young_modulus, poisson_ratio=poisson_ratio,
            shear_opening_mode=shear_opening_mode, young_modulus_fn=young_modulus_fn,
        )
        idx = min(max(int((ag - t0) / dt), 0), nb - 1)
        crack_rate[idx] += 1
        m0_rate[idx] += float(res["m0"])
        in_win += 1
    crack_cum: list[int] = []
    m0_cum: list[float] = []
    c_acc, m_acc = 0, 0.0
    for c_v, m_v in zip(crack_rate, m0_rate):
        c_acc += c_v
        m_acc += m_v
        crack_cum.append(c_acc)
        m0_cum.append(m_acc)
    max_cr = max(crack_rate) if in_win else 0
    max_m0 = max(m0_rate) if in_win else 0.0
    t_pk_cr = bin_t[crack_rate.index(max_cr)] if max_cr > 0 else None
    t_pk_m0 = bin_t[m0_rate.index(max_m0)] if max_m0 > 0.0 else None
    lag_cr = lag_m0 = None
    if t_peak_stress is not None and math.isfinite(float(t_peak_stress)) and float(t_peak_stress) > 0.0:
        tp = float(t_peak_stress)
        lag_cr = 100.0 * (t_pk_cr - tp) / tp if t_pk_cr is not None else None
        lag_m0 = 100.0 * (t_pk_m0 - tp) / tp if t_pk_m0 is not None else None
    return {
        "aggregation_scope": "per_crack_pure_slip" if shear_opening_mode == "pure_slip" else "per_crack_raw",
        "distinct_from_cluster_metric": (
            "Per-crack M0(age) binned release rate (t_peak_m0_crack_s); explicitly distinct from "
            "Wave M1 Union-Find cluster t_peak_m0 and NOT laboratory 45 dB piezoelectric ring-down count."
        ),
        "shear_opening_mode": shear_opening_mode,
        "used_local_modulus_fn": bool(young_modulus_fn is not None),
        "n_bins": nb,
        "t_start": t0,
        "t_end": t1,
        "dt_bin_s": dt,
        "n_cracks_total": len(cracks),
        "n_cracks_in_window": in_win,
        "bin_t": bin_t,
        "crack_rate": crack_rate,
        "crack_cum": crack_cum,
        "m0_crack_rate": m0_rate,
        "m0_crack_cum": m0_cum,
        "sum_m0_crack_nm": m_acc,
        "max_crack_rate": max_cr,
        "max_m0_crack_rate_nm": max_m0,
        "t_peak_crack_rate_s": t_pk_cr,
        "t_peak_m0_crack_s": t_pk_m0,
        "lag_crack_pct_of_tpeak": lag_cr,
        "lag_m0_crack_pct_of_tpeak": lag_m0,
    }

def load_ae_events_csv(csv_path: str | Path) -> list[dict[str, Any]]:
    """Load real S-11 / S-12 AE events CSV without synthetic augmentation."""
    rows: list[dict[str, Any]] = []
    with Path(csv_path).open("r", encoding="utf-8", errors="replace", newline="") as fh:
        for rec in csv.DictReader(fh):
            try:
                rows.append({
                    "regime": str(rec.get("regime", "")).strip().lower(),
                    "event_id": int(rec.get("event_id", len(rows))),
                    "n_cracks": int(float(rec.get("n_cracks", 1))),
                    "tension_cracks": int(float(rec.get("tension_cracks", 0))),
                    "shear_cracks": int(float(rec.get("shear_cracks", 0))),
                    "dominant_type": str(rec.get("dominant_type", "tension")).strip(),
                    "tau_mean": float(rec.get("tau_mean", 0.0)),
                    "age_s": float(rec.get("age_s", 0.0)),
                    "m0": float(rec.get("m0", 0.0)),
                    "mw": float(rec.get("mw", -6.0)),
                    "r_val": float(rec.get("r_val", 0.0)),
                    "stress_mpa": float(rec["stress_mpa"]) if rec.get("stress_mpa") not in (None, "") else None,
                    "loading_x": float(rec["loading_x"]) if rec.get("loading_x") not in (None, "") else None,
                    "stage": str(rec.get("stage", "")).strip(),
                })
            except (TypeError, ValueError):
                continue
    return rows
