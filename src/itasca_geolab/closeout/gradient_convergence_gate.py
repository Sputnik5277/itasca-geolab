"""Local-field gradient convergence and midline interface integrity gates (Anchors #8 & #10)."""
from __future__ import annotations

import math
from typing import Any, Sequence


def _is_finite_number(val: Any) -> bool:
    try:
        return math.isfinite(float(val))
    except (TypeError, ValueError):
        return False


def evaluate_local_gradient_convergence(
    coarse_metrics: dict[str, float],
    fine_metrics: dict[str, float],
    *,
    global_keys: Sequence[str] = ("e_eff_gpa", "ucs_mpa"),
    local_keys: Sequence[str] = ("sigma1_max_mpa", "sigma1_center_dip_pct", "r_peak_mm"),
    global_tol_pct: float = 2.0,
    local_tol_pct: float = 10.0,
) -> dict[str, Any]:
    """Audit both global scalar convergence and local stress-gradient/extrema convergence (fail-closed)."""
    global_diffs: dict[str, float] = {}
    local_diffs: dict[str, float] = {}
    violations: list[str] = []

    def _rel_pct(c_val: float, f_val: float) -> float:
        denom = max(abs(f_val), 1e-9)
        return abs(c_val - f_val) / denom * 100.0

    for k in global_keys:
        if k in coarse_metrics and k in fine_metrics:
            if not (_is_finite_number(coarse_metrics[k]) and _is_finite_number(fine_metrics[k])):
                violations.append(f"global:{k} non_finite_metric")
                continue
            d = _rel_pct(float(coarse_metrics[k]), float(fine_metrics[k]))
            global_diffs[k] = round(d, 3)
            if d > global_tol_pct:
                violations.append(f"global:{k} diff={d:.2f}% > {global_tol_pct:.1f}%")

    for k in local_keys:
        if k in coarse_metrics and k in fine_metrics:
            if not (_is_finite_number(coarse_metrics[k]) and _is_finite_number(fine_metrics[k])):
                violations.append(f"local:{k} non_finite_metric")
                continue
            d = _rel_pct(float(coarse_metrics[k]), float(fine_metrics[k]))
            local_diffs[k] = round(d, 3)
            if d > local_tol_pct:
                violations.append(f"local:{k} diff={d:.2f}% > {local_tol_pct:.1f}%")

    if not global_diffs and not local_diffs:
        violations.append("global:no_comparable_metrics")
        violations.append("local:no_comparable_metrics")
    elif not local_diffs:
        violations.append("local:no_local_metrics_supplied")

    return {
        "global_converged": bool(global_diffs) and not any(v.startswith("global:") for v in violations),
        "local_converged": bool(local_diffs) and not any(v.startswith("local:") for v in violations),
        "all_converged": len(violations) == 0,
        "global_diffs_pct": global_diffs,
        "local_diffs_pct": local_diffs,
        "global_tol_pct": float(global_tol_pct),
        "local_tol_pct": float(local_tol_pct),
        "violations": violations,
    }


def evaluate_midline_interface_integrity(
    *,
    r_mm: Sequence[float],
    sigma1_mpa: Sequence[float],
    r_front_mm: float | None = None,
    is_uniform_wet: bool = False,
    uniform_sigma1_max_mpa: float = 0.02,
    peak_front_tol_mm: float = 3.5,
    band_half_width_mm: float = 4.0,
) -> dict[str, Any]:
    """Verify midline sigma1 profile physics for imbibition and uniform-wet control models.

    Anchor #10:
    - Uniform-wet specimens must have near-zero tensile stress (max |sigma1| <= uniform_sigma1_max_mpa).
    - Non-uniform imbibition specimens check:
      1) Peak location distance |r_peak - r_front|;
      2) True wet-to-dry interface jump (outer wet band vs inner dry band across r_front),
         distinct from the misleading legacy ``(peak - center) / peak`` center-dip metric.
    """
    if len(r_mm) != len(sigma1_mpa) or not r_mm:
        raise ValueError("r_mm and sigma1_mpa must be non-empty sequences of equal length")
    if not all(_is_finite_number(r) and _is_finite_number(s) for r, s in zip(r_mm, sigma1_mpa)):
        raise ValueError("r_mm and sigma1_mpa must contain only finite numbers")

    pairs = sorted((float(r), float(s)) for r, s in zip(r_mm, sigma1_mpa))
    r_sorted = [p[0] for p in pairs]
    s_sorted = [p[1] for p in pairs]
    abs_max = max(abs(s) for s in s_sorted)
    peak_idx = max(range(len(s_sorted)), key=lambda i: s_sorted[i])
    r_peak = r_sorted[peak_idx]
    s_peak = s_sorted[peak_idx]
    s_center = s_sorted[0]
    center_dip_pct = ((s_peak - s_center) / s_peak * 100.0) if abs(s_peak) > 1e-9 else 0.0

    violations: list[str] = []
    if is_uniform_wet:
        if abs_max > uniform_sigma1_max_mpa:
            violations.append(
                f"uniform_wet_residual_tension: max|sigma1|={abs_max:.4f} MPa > {uniform_sigma1_max_mpa:.4f} MPa"
            )
        return {
            "mode": "uniform_wet_control",
            "ok": len(violations) == 0,
            "max_abs_sigma1_mpa": round(abs_max, 5),
            "r_peak_mm": round(r_peak, 3),
            "sigma1_peak_mpa": round(s_peak, 5),
            "legacy_center_dip_pct": round(center_dip_pct, 2),
            "violations": violations,
        }

    if r_front_mm is None:
        raise ValueError("r_front_mm is required when is_uniform_wet is False")
    rf = float(r_front_mm)
    front_offset = abs(r_peak - rf)
    if front_offset > peak_front_tol_mm:
        violations.append(
            f"peak_off_front: r_peak={r_peak:.2f} mm vs r_front={rf:.2f} mm (|delta|={front_offset:.2f} mm > {peak_front_tol_mm:.2f} mm)"
        )

    bw = max(0.5, float(band_half_width_mm))
    dry_band = [s for r, s in pairs if (rf - bw) <= r < rf]
    wet_band = [s for r, s in pairs if rf <= r <= (rf + bw)]
    dry_mean = (sum(dry_band) / len(dry_band)) if dry_band else None
    wet_mean = (sum(wet_band) / len(wet_band)) if wet_band else None
    wet_to_dry_jump_pct = None
    if dry_mean is None or wet_mean is None:
        violations.append(
            f"missing_interface_band: dry_band_n={len(dry_band)}, wet_band_n={len(wet_band)} around r_front={rf:.2f} mm"
        )
    elif abs(wet_mean) <= 1e-9:
        violations.append("degenerate_wet_band_zero_stress")
    else:
        wet_to_dry_jump_pct = (dry_mean - wet_mean) / abs(wet_mean) * 100.0

    return {
        "mode": "imbibition_interface",
        "ok": len(violations) == 0,
        "r_front_mm": round(rf, 3),
        "r_peak_mm": round(r_peak, 3),
        "peak_offset_mm": round(front_offset, 3),
        "peak_in_dry_core": bool(r_peak < rf),
        "sigma1_peak_mpa": round(s_peak, 5),
        "dry_band_mean_mpa": round(dry_mean, 5) if dry_mean is not None else None,
        "wet_band_mean_mpa": round(wet_mean, 5) if wet_mean is not None else None,
        "true_wet_to_dry_jump_pct": round(wet_to_dry_jump_pct, 2) if wet_to_dry_jump_pct is not None else None,
        "legacy_center_dip_pct": round(center_dip_pct, 2),
        "violations": violations,
    }
