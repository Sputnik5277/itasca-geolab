"""Deterministic AE statistics: Aki MLE + Shi-Bolt analytical b-value, rolling precursor & zero-random RA-AF."""
from __future__ import annotations

import math
from typing import Any, Sequence


def _percentile_sorted(sorted_vals: Sequence[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = max(0.0, min(100.0, pct)) / 100.0 * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = pos - lo
    return float(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac)


def compute_aki_mle_b(
    magnitudes: Sequence[float],
    *,
    dm: float = 0.05,
    completeness_pct: float = 25.0,
) -> dict[str, Any]:
    """Aki (1965) MLE b-value with Shi & Bolt (1982) analytical uncertainty (100% deterministic)."""
    mags = sorted(float(m) for m in magnitudes if math.isfinite(float(m)))
    if len(mags) < 12:
        return {
            "n_total": len(mags),
            "n_above_mc": 0,
            "mc": 0.0,
            "b_value": 0.0,
            "sigma_b": 0.0,
            "ci95_lo": 0.0,
            "ci95_hi": 0.0,
        }
    mc = _percentile_sorted(mags, completeness_pct)
    above = [m for m in mags if m >= mc - 1e-12]
    if len(above) < 8:
        above = mags
        mc = mags[0]
    n = len(above)
    mean_m = sum(above) / n
    denom = max(mean_m - (mc - 0.5 * dm), 1e-4)
    b_val = math.log10(math.e) / denom
    # Shi & Bolt (1982): sigma_b = 2.30 * b^2 * sqrt(sum((Mi - Mbar)^2) / (n * (n - 1)))
    if n > 1:
        ss = sum((m - mean_m) ** 2 for m in above)
        sigma_b = 2.302585092994046 * (b_val ** 2) * math.sqrt(ss / (n * (n - 1)))
    else:
        sigma_b = 0.0
    return {
        "n_total": len(mags),
        "n_above_mc": n,
        "mc": mc,
        "b_value": b_val,
        "sigma_b": sigma_b,
        "ci95_lo": max(0.0, b_val - 1.96 * sigma_b),
        "ci95_hi": b_val + 1.96 * sigma_b,
    }


def compute_lsq_b(
    magnitudes: Sequence[float],
    *,
    min_points: int = 35,
    n_bins: int = 18,
) -> tuple[float, float]:
    """Least-squares Gutenberg-Richter b-value and R^2 on cumulative log10(N >= M)."""
    mags = sorted(float(m) for m in magnitudes if math.isfinite(float(m)))
    if len(mags) < min_points:
        return 0.0, 0.0
    m_lo = _percentile_sorted(mags, 15.0)
    m_hi = _percentile_sorted(mags, 92.0)
    if m_hi - m_lo < 1e-6:
        return 0.0, 0.0
    xs: list[float] = []
    ys: list[float] = []
    for k in range(n_bins):
        th = m_lo + (m_hi - m_lo) * (k / max(n_bins - 1, 1))
        cnt = sum(1 for m in mags if m >= th - 1e-12)
        if cnt >= 2:
            xs.append(th)
            ys.append(math.log10(cnt))
    if len(xs) < 4:
        return 0.0, 0.0
    xm = sum(xs) / len(xs)
    ym = sum(ys) / len(ys)
    sxx = sum((x - xm) ** 2 for x in xs)
    if sxx <= 1e-15:
        return 0.0, 0.0
    sxy = sum((x - xm) * (y - ym) for x, y in zip(xs, ys))
    slope = sxy / sxx
    intercept = ym - slope * xm
    ss_tot = sum((y - ym) ** 2 for y in ys)
    ss_res = sum((y - (slope * x + intercept)) ** 2 for x, y in zip(xs, ys))
    r2 = max(0.0, 1.0 - ss_res / ss_tot) if ss_tot > 1e-15 else 0.0
    return max(0.0, -slope), r2


def compute_rolling_b_precursor(
    events: Sequence[dict[str, Any]],
    *,
    window: int = 60,
    step: int = 15,
    x_key: str = "tau_mean",
) -> dict[str, Any]:
    """Compute sliding-window b-value trajectory & 25th-percentile failure warning threshold."""
    ordered = sorted(events, key=lambda e: float(e.get(x_key, 0.0)))
    n = len(ordered)
    if n < max(window, 12):
        win = max(12, n // 3) if n >= 15 else n
        st = max(1, win // 4)
    else:
        win = window
        st = max(1, step)

    pts: list[dict[str, float]] = []
    for start in range(0, max(1, n - win + 1), st):
        chunk = ordered[start:start + win]
        if len(chunk) < 12:
            continue
        mags = [float(e["mw"]) for e in chunk]
        b_mle = compute_aki_mle_b(mags)
        x_mid = sum(float(e.get(x_key, 0.0)) for e in chunk) / len(chunk)
        pts.append({
            "x": x_mid,
            "b_value": b_mle["b_value"],
            "sigma_b": b_mle["sigma_b"],
            "mc": b_mle["mc"],
            "n_window": float(len(chunk)),
        })

    valid_b = sorted(p["b_value"] for p in pts if p["b_value"] > 0.0)
    warn_q25 = _percentile_sorted(valid_b, 25.0) if valid_b else None
    min_b = valid_b[0] if valid_b else None
    return {
        "x_key": x_key,
        "window": win,
        "step": st,
        "points": pts,
        "warning_threshold_q25": warn_q25,
        "min_b_value": min_b,
    }


def compute_deterministic_ra_af(
    events: Sequence[dict[str, Any]],
    *,
    boundary_intercept: float = 78.0,
    boundary_slope: float = 0.13,
) -> dict[str, Any]:
    """Compute deterministic RA-AF scatter from real AE waveforms or moment-tensor event stream.

    - If events carry measured instrument columns ('ra', 'af') or ('rise_time_ms', 'amplitude_v',
      'ring_counts', 'duration_ms'), compute exact RA = rise_time / amplitude and AF = counts / duration.
    - Otherwise (PFC3D moment-tensor AE events without raw transducer waveforms), compute a 100%
      deterministic physical proxy from (r_val, n_cracks, m0, duration_s) with ZERO random noise.
    """
    pts: list[dict[str, Any]] = []
    tensile_n = shear_n = 0
    r_tensile_n = r_mixed_n = r_shear_impl_n = 0
    waveform_hits = 0
    mode_used = "measured_waveform"
    m0_vals = sorted(max(float(e.get("m0", 1e-12)), 1e-30) for e in events)
    m0_med = _percentile_sorted(m0_vals, 50.0) if m0_vals else 1.0

    for idx, ev in enumerate(events):
        r_raw = float(ev.get("r_val", 0.0))
        if r_raw > 30.0:
            r_tensile_n += 1
        elif r_raw < -30.0:
            r_shear_impl_n += 1
        else:
            r_mixed_n += 1
        if "ra" in ev and "af" in ev and ev["ra"] is not None and ev["af"] is not None:
            waveform_hits += 1
            ra = max(0.0, float(ev["ra"]))
            af = max(0.0, float(ev["af"]))
        elif all(k in ev and ev[k] is not None for k in ("rise_time_ms", "amplitude_v", "ring_counts", "duration_ms")):
            waveform_hits += 1
            ra = max(0.0, float(ev["rise_time_ms"]) / max(float(ev["amplitude_v"]), 1e-9))
            af = max(0.0, float(ev["ring_counts"]) / max(float(ev["duration_ms"]), 1e-9))
        else:
            mode_used = "moment_tensor_r_regime_only"
            # Deterministic mapping from real Feignier-Young R-value (-100..+100), n_cracks & M0:
            # High tensile R (+100) -> sharp impulsive opening (low RA, high AF);
            # Shear / implosive R (<=0) -> slower frictional slip (high RA, low AF).
            r_clamped = max(-100.0, min(100.0, float(ev.get("r_val", 0.0))))
            shear_idx = 0.5 * (1.0 - r_clamped / 100.0)  # 0=pure tensile, 1=pure implosive/shear
            n_cr = max(1, int(ev.get("n_cracks", 1)))
            m0 = max(float(ev.get("m0", m0_med)), 1e-30)
            size_factor = 1.0 + 0.18 * math.log10(max(m0 / max(m0_med, 1e-30), 1e-3))
            ra = max(2.0, (22.0 + 210.0 * shear_idx) * (1.0 + 0.12 * math.log1p(n_cr - 1)) * max(0.4, size_factor))
            af = max(5.0, (108.0 - 72.0 * shear_idx) / (1.0 + 0.08 * math.log1p(n_cr - 1)))

        boundary_af = boundary_intercept - boundary_slope * ra
        cls = "tensile" if af >= boundary_af else "shear"
        if cls == "tensile":
            tensile_n += 1
        else:
            shear_n += 1
        pts.append({
            "event_id": int(ev.get("event_id", idx)),
            "ra": ra,
            "af": af,
            "tau_mean": float(ev.get("tau_mean", 0.0)),
            "m0": float(ev.get("m0", 0.0)),
            "mw": float(ev.get("mw", -6.0)),
            "r_val": float(ev.get("r_val", 0.0)),
            "ra_af_class": cls,
            "stage": str(ev.get("stage", "")),
        })

    tot = len(pts)
    has_waveform = bool(tot > 0 and waveform_hits == tot)
    return {
        "provenance": "deterministic_from_real_events",
        "mode": mode_used,
        "has_waveform": has_waveform,
        "is_proxy": bool(tot > 0 and not has_waveform),
        "boundary": {"intercept": boundary_intercept, "slope": boundary_slope},
        "n_events": tot,
        "tensile_count": tensile_n if has_waveform else r_tensile_n,
        "shear_count": shear_n if has_waveform else (r_mixed_n + r_shear_impl_n),
        "tensile_pct": (100.0 * (tensile_n if has_waveform else r_tensile_n) / tot) if tot else 0.0,
        "r_regime": {
            "tensile_count": r_tensile_n,
            "mixed_count": r_mixed_n,
            "shear_implosive_count": r_shear_impl_n,
            "tensile_pct": (100.0 * r_tensile_n / tot) if tot else 0.0,
            "mixed_pct": (100.0 * r_mixed_n / tot) if tot else 0.0,
            "shear_implosive_pct": (100.0 * r_shear_impl_n / tot) if tot else 0.0,
        },
        "points": pts,
    }


def calibrate_dry_m0_threshold(
    dry_events: Sequence[dict[str, Any]],
    *,
    target_quantile: float = 25.0,
    min_m0: float = 0.0,
) -> dict[str, Any]:
    """Calibrate a fixed physical sensor amplitude threshold M0_th from a dry reference specimen.

    Anchor #5: Wet/weakened specimens generate lower-energy microcracks; applying a single
    dry-calibrated M0_th prevents sub-threshold crack inflation and preserves real AE attenuation
    with increasing water saturation (zero randomness).
    """
    q = max(0.0, min(100.0, float(target_quantile)))
    m0_vals = sorted(float(e.get("m0", 0.0)) for e in dry_events if float(e.get("m0", 0.0)) > 0.0)
    if not m0_vals:
        return {
            "m0_threshold": max(0.0, float(min_m0)),
            "target_quantile": q,
            "n_dry_events": 0,
            "dry_m0_median": 0.0,
        }
    q_val = _percentile_sorted(m0_vals, q)
    med_val = _percentile_sorted(m0_vals, 50.0)
    return {
        "m0_threshold": max(float(min_m0), q_val),
        "target_quantile": q,
        "n_dry_events": len(m0_vals),
        "dry_m0_median": med_val,
    }


def filter_events_by_m0(
    events: Sequence[dict[str, Any]],
    m0_threshold: float,
) -> dict[str, Any]:
    """Deterministically retain AE events with scalar moment m0 >= m0_threshold."""
    th = max(0.0, float(m0_threshold))
    retained = [ev for ev in events if float(ev.get("m0", 0.0)) >= th]
    n_raw = len(events)
    n_ret = len(retained)
    return {
        "m0_threshold": th,
        "n_raw": n_raw,
        "n_retained": n_ret,
        "retention_pct": (100.0 * n_ret / n_raw) if n_raw else 0.0,
        "events": retained,
    }


def compute_cluster_quasi_ra_af(
    events: Sequence[dict[str, Any]],
    *,
    min_cracks: int = 2,
    jcms_slope: float | None = None,
    jcms_intercept: float = 0.0,
) -> dict[str, Any]:
    """Compute zero-artificial cluster-kinematic quasi-RA/AF with positive-slope JCMS boundary.

    Anchor #7: Replaces linear ``shear_idx`` proxy formulas with true multi-crack cluster
    kinematics:
        qRA = rise_time_s / sqrt(m0_peak)
        qAF = n_cracks / duration_s
    classified against a positive-slope JCMS-III B5706 reference line ``AF = k * RA + b`` (k > 0).
    """
    mc = max(2, int(min_cracks))
    if jcms_slope is not None and float(jcms_slope) <= 0.0:
        raise ValueError(f"jcms_slope must be positive (> 0), got {jcms_slope}")
    raw_items: list[tuple[int, dict[str, Any], float, float]] = []
    for idx, ev in enumerate(events):
        n_cr = int(ev.get("n_cracks", 1))
        if n_cr < mc:
            continue
        q_ra = ev.get("q_ra")
        q_af = ev.get("q_af")
        if q_ra is None or q_af is None:
            dur = float(ev.get("duration_s", 0.0))
            rt = float(ev.get("rise_time_s", 0.0))
            m0p = float(ev.get("m0_peak", ev.get("m0", 0.0)))
            if dur <= 0.0 or m0p <= 0.0:
                continue
            q_ra = max(0.0, rt) / math.sqrt(m0p)
            q_af = float(n_cr) / dur
        else:
            q_ra = max(0.0, float(q_ra))
            q_af = max(0.0, float(q_af))
        raw_items.append((idx, ev, q_ra, q_af))

    if not raw_items:
        return {
            "provenance": "cluster_kinematic_quasi_ra_af",
            "boundary_mode": "jcms_positive_slope",
            "boundary": {"slope": float(jcms_slope) if jcms_slope is not None else 1.0, "intercept": float(jcms_intercept)},
            "n_input_events": len(events),
            "n_multi_crack_events": 0,
            "tensile_count": 0,
            "shear_count": 0,
            "tensile_pct": 0.0,
            "medians": {"tensile_q_ra": None, "shear_q_ra": None, "tensile_q_af": None, "shear_q_af": None},
            "natural_l_shape": False,
            "points": [],
        }

    ra_sorted = sorted(it[2] for it in raw_items)
    af_sorted = sorted(it[3] for it in raw_items)
    if jcms_slope is None:
        med_ra = _percentile_sorted(ra_sorted, 50.0)
        med_af = _percentile_sorted(af_sorted, 50.0)
        slope = (med_af / med_ra) if med_ra > 1e-18 else 1.0
    else:
        slope = float(jcms_slope)
        if slope <= 0.0:
            raise ValueError(f"jcms_slope must be positive (> 0), got {slope}")
    intercept = float(jcms_intercept)

    pts: list[dict[str, Any]] = []
    ten_ra: list[float] = []
    shr_ra: list[float] = []
    ten_af: list[float] = []
    shr_af: list[float] = []
    for idx, ev, q_ra, q_af in raw_items:
        cls = "tensile" if q_af >= (slope * q_ra + intercept) else "shear"
        if cls == "tensile":
            ten_ra.append(q_ra)
            ten_af.append(q_af)
        else:
            shr_ra.append(q_ra)
            shr_af.append(q_af)
        pts.append({
            "event_id": int(ev.get("event_id", idx)),
            "n_cracks": int(ev.get("n_cracks", mc)),
            "q_ra": q_ra,
            "q_af": q_af,
            "m0": float(ev.get("m0", 0.0)),
            "m0_peak": float(ev.get("m0_peak", ev.get("m0", 0.0))),
            "r_val": float(ev.get("r_val", 0.0)),
            "dominant_type": str(ev.get("dominant_type", "tension")),
            "ra_af_class": cls,
            "tau_mean": float(ev.get("tau_mean", 0.0)),
        })

    ten_ra_med = _percentile_sorted(sorted(ten_ra), 50.0) if ten_ra else None
    shr_ra_med = _percentile_sorted(sorted(shr_ra), 50.0) if shr_ra else None
    ten_af_med = _percentile_sorted(sorted(ten_af), 50.0) if ten_af else None
    shr_af_med = _percentile_sorted(sorted(shr_af), 50.0) if shr_af else None
    l_shape = bool(
        ten_ra_med is not None
        and shr_ra_med is not None
        and ten_af_med is not None
        and shr_af_med is not None
        and shr_ra_med > ten_ra_med
        and ten_af_med >= shr_af_med
    )
    tot = len(pts)
    return {
        "provenance": "cluster_kinematic_quasi_ra_af",
        "boundary_mode": "jcms_positive_slope",
        "boundary": {"slope": slope, "intercept": intercept},
        "n_input_events": len(events),
        "n_multi_crack_events": tot,
        "tensile_count": len(ten_ra),
        "shear_count": len(shr_ra),
        "tensile_pct": (100.0 * len(ten_ra) / tot) if tot else 0.0,
        "medians": {
            "tensile_q_ra": ten_ra_med,
            "shear_q_ra": shr_ra_med,
            "tensile_q_af": ten_af_med,
            "shear_q_af": shr_af_med,
        },
        "natural_l_shape": l_shape,
        "points": pts,
    }
