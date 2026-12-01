"""Layer 1 runtime plot quality invariants & anti-mismatch receipt gate (Poteto Inverted Triangle, <=160L)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np


class PlotQualityGateError(ValueError):
    """Raised when a rendered plot violates a Layer 1 physical or visual-distribution invariant."""


def assert_ae_coords_inside_shell(
    ae: Mapping[str, np.ndarray],
    *,
    radius_mm: float,
    height_mm: float,
    loading_mode: str = "brazilian",
    min_inside_frac: float = 0.95,
    tol_mm: float = 0.6,
) -> dict[str, Any]:
    """Fail loudly if AE event coordinates protrude outside the drawn specimen shell."""
    x = np.asarray(ae.get("x", ()), dtype=float)
    y = np.asarray(ae.get("y", ()), dtype=float)
    z = np.asarray(ae.get("z", ()), dtype=float)
    n = len(x)
    if n < 5:
        return {"gate_passed": True, "n_events": n, "inside_frac": 1.0, "axial_span_mm": 0.0}

    is_bts = str(loading_mode).strip().lower() == "brazilian"
    r_lim = float(radius_mm) + tol_mm
    h_lim = float(height_mm)
    if is_bts:
        axial_ok = (y >= -tol_mm) & (y <= h_lim + tol_mm)
        radial_ok = ((x - radius_mm) ** 2 + (z - radius_mm) ** 2) <= (r_lim ** 2)
        axial_span = float(y.max() - y.min())
    else:
        axial_ok = (z >= -tol_mm) & (z <= h_lim + tol_mm)
        radial_ok = ((x - radius_mm) ** 2 + (y - radius_mm) ** 2) <= (r_lim ** 2)
        axial_span = float(z.max() - z.min())

    inside_frac = float(np.mean(axial_ok & radial_ok))
    span_overflow = axial_span > (h_lim + 1.0)
    if inside_frac < min_inside_frac or span_overflow:
        raise PlotQualityGateError(
            f"AE_COORDS_OUT_OF_SHELL: inside_frac={inside_frac:.3f} (<{min_inside_frac}) "
            f"or axial_span={axial_span:.2f}mm > shell={h_lim:.2f}mm (mode={loading_mode})"
        )
    return {
        "gate_passed": True,
        "n_events": n,
        "inside_frac": round(inside_frac, 4),
        "axial_span_mm": round(axial_span, 2),
        "shell_mm": [round(2.0 * float(radius_mm), 2), round(h_lim, 2)],
    }


def assert_ae_colormap_non_collapsed(
    m0: Any,
    *,
    log_min: float,
    log_max: float,
    n_min: int = 20,
) -> dict[str, Any]:
    """Fail loudly if >=70% of AE events collapse to bottom/top of colormap or IQR<0.15."""
    arr = np.asarray(m0, dtype=float)
    n = len(arr)
    if n < n_min:
        return {"gate_passed": True, "n_events": n, "lv_p50": 0.5, "lv_iqr": 1.0}
    uniq = len({round(float(v), 18) for v in arr})
    span = max(float(log_max) - float(log_min), 1e-6)
    lv = np.clip((np.log10(np.maximum(arr, 1e-18)) - float(log_min)) / span, 0.0, 1.0)
    bot_frac = float(np.mean(lv <= 0.02))
    top_frac = float(np.mean(lv >= 0.98))
    p10, p50, p90 = [float(np.percentile(lv, q)) for q in (10, 50, 90)]
    spread = p90 - p10
    if uniq >= 5 and (bot_frac >= 0.70 or top_frac >= 0.70 or spread < 0.15):
        raise PlotQualityGateError(
            f"AE_COLORMAP_COLLAPSED: bot_frac={bot_frac:.2f}, top_frac={top_frac:.2f}, "
            f"p90-p10={spread:.2f}, log_bounds=[{log_min:.2f},{log_max:.2f}]"
        )
    if uniq < 5 and (bot_frac >= 0.90 or spread < 0.05):
        raise PlotQualityGateError(
            f"AE_COLORMAP_COLLAPSED: degenerate unique_m0={uniq}, bot_frac={bot_frac:.2f}"
        )
    return {
        "gate_passed": True,
        "n_events": n,
        "bot_frac": round(bot_frac, 4),
        "top_frac": round(top_frac, 4),
        "lv_p10": round(p10, 4),
        "lv_p50": round(p50, 4),
        "lv_p90": round(p90, 4),
    }


def quality_receipt_path(png_path: Path) -> Path:
    return Path(png_path).with_suffix(Path(png_path).suffix + ".quality.json")


def write_plot_quality_receipt(png_path: Path, metrics: Mapping[str, Any], *, gate_passed: bool = True) -> Path:
    """Persist machine-verifiable plot quality receipt alongside rendered PNG (prevents prose/image mismatch)."""
    p = Path(png_path)
    sha = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else ""
    doc = {
        "schema_version": "plot_quality_receipt.v1",
        "png_name": p.name,
        "png_sha256": sha,
        "gate_passed": bool(gate_passed),
        "metrics": dict(metrics),
    }
    qp = quality_receipt_path(p)
    qp.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return qp


def verify_plot_quality_receipt(png_path: Path) -> dict[str, Any] | None:
    """Verify sibling .quality.json if present: requires gate_passed=True and exact png_sha256 match."""
    p = Path(png_path)
    qp = quality_receipt_path(p)
    if not qp.is_file():
        return None
    try:
        doc = json.loads(qp.read_text(encoding="utf-8", errors="replace"))
    except Exception as exc:
        raise ValueError(f"PLOT_QUALITY_RECEIPT_CORRUPT: {qp.name}: {exc}") from exc
    if not isinstance(doc, dict) or doc.get("gate_passed") is not True:
        raise ValueError(f"PLOT_QUALITY_RECEIPT_FAILED: {p.name} gate_passed={doc.get('gate_passed') if isinstance(doc, dict) else None}")
    actual_sha = hashlib.sha256(p.read_bytes()).hexdigest()
    if str(doc.get("png_sha256") or "") != actual_sha:
        raise ValueError(f"PLOT_QUALITY_RECEIPT_SHA_MISMATCH: {p.name} receipt={doc.get('png_sha256')} actual={actual_sha}")
    return doc


def assert_repro_curve_provenance(
    y_values: Sequence[float],
    x_values: Sequence[float] | None = None,
    *,
    repro_claim: str = "dem_simulation",
    source_kind: str = "dem_simulation",
    mesh_tier_claimed: str = "",
    n_balls: int | None = None,
) -> dict[str, Any]:
    """Reject analytic/noisy-linear/flat curves masquerading as DEM sweeps and coarse/unverified fine mesh claims."""
    claim = (repro_claim or "").strip().lower()
    src = (source_kind or "").strip().lower()
    if claim == "dem_simulation" and src in ("analytic_linear", "linear_formula", "analytic", "placeholder"):
        raise PlotQualityGateError(
            f"REPRO_ANALYTIC_MASQUERADE_AS_DEM: repro_claim={claim!r} cannot use source_kind={src!r}"
        )
    r2: float | None = None
    ys = [float(v) for v in y_values]
    if claim == "dem_simulation" and len(ys) >= 3:
        xs = [float(v) for v in x_values] if x_values is not None and len(x_values) == len(ys) else [float(i) for i in range(len(ys))]
        xm = sum(xs) / len(xs)
        ym = sum(ys) / len(ys)
        sxx = sum((x - xm) ** 2 for x in xs)
        syy = sum((y - ym) ** 2 for y in ys)
        sxy = sum((x - xm) * (y - ym) for x, y in zip(xs, ys))
        if syy == 0.0:
            raise PlotQualityGateError(
                f"REPRO_FLAT_CONSTANT_CURVE: constant flat array (len={len(ys)}, val={ym}) cannot masquerade as DEM sweep"
            )
        if sxx > 0.0:
            r2 = (sxy * sxy) / (sxx * syy)
            thresh = 0.9995 if len(ys) >= 5 else 0.99999
            if r2 >= thresh:
                raise PlotQualityGateError(
                    f"REPRO_ANALYTIC_MASQUERADE_AS_DEM: linear sweep R2={r2:.7f} >= {thresh} (len={len(ys)})"
                )
    if "fine" in (mesh_tier_claimed or "").strip().lower():
        if n_balls is None or int(n_balls) < 15000:
            raise PlotQualityGateError(
                f"REPRO_MESH_TIER_MISMATCH: claimed mesh_tier={mesh_tier_claimed!r} requires n_balls>=15000 (got {n_balls!r})"
            )
    return {
        "gate_passed": True,
        "repro_claim": claim,
        "source_kind": src,
        "linear_r2": round(r2, 7) if r2 is not None else None,
        "n_balls": n_balls,
    }
