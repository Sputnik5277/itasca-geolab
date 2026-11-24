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
