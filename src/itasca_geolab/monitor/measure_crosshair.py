"""Measure-circle/sphere ISRM compression-positive principal stress crosshairs & audit."""
from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any, Sequence

PLANE_COMP: dict[str, tuple[str, str, str, str, str]] = {
    "xz": ("x", "z", "sxx", "szz", "sxz"),
    "xy": ("x", "y", "sxx", "syy", "sxy"),
    "yz": ("y", "z", "syy", "szz", "syz"),
}


def load_measures_csv(csv_path: str | Path) -> list[dict[str, Any]]:
    """Load real measure sphere/circle stress table exported from .sav."""
    rows: list[dict[str, Any]] = []
    with Path(csv_path).open("r", encoding="utf-8", errors="replace", newline="") as fh:
        for rec in csv.DictReader(fh):
            try:
                rows.append({
                    "id": int(float(rec.get("id", len(rows) + 1))),
                    "x": float(rec.get("x", 0.0)),
                    "y": float(rec.get("y", 0.0)),
                    "z": float(rec.get("z", 0.0)),
                    "radius": float(rec.get("radius", 0.005)),
                    "sxx": float(rec.get("sxx", 0.0)),
                    "syy": float(rec.get("syy", 0.0)),
                    "szz": float(rec.get("szz", 0.0)),
                    "sxy": float(rec.get("sxy", 0.0)),
                    "sxz": float(rec.get("sxz", 0.0)),
                    "syz": float(rec.get("syz", 0.0)),
                    "porosity": float(rec.get("porosity", 0.0)),
                    "n_balls": int(float(rec.get("n_balls", 0))),
                })
            except (TypeError, ValueError):
                continue
    return rows


def compute_measure_principal_stresses(
    measures: Sequence[dict[str, Any]],
    *,
    plane: str = "xz",
    pfc_compression_negative: bool = True,
) -> dict[str, Any]:
    """Eigen-decompose 2D slice of PFC measure.stress with mandatory ISRM compression-positive sign flip."""
    if plane not in PLANE_COMP:
        raise ValueError(f"Unsupported plane '{plane}'; expected one of {tuple(PLANE_COMP)}")
    u_key, v_key, suu_k, svv_k, suv_k = PLANE_COMP[plane]
    sign = -1.0 if pfc_compression_negative else 1.0
    items: list[dict[str, Any]] = []
    for m in measures:
        # Convert Pa -> MPa and apply ISRM compression-positive convention
        suu = sign * float(m.get(suu_k, 0.0)) * 1e-6
        svv = sign * float(m.get(svv_k, 0.0)) * 1e-6
        suv = sign * float(m.get(suv_k, 0.0)) * 1e-6
        mean_s = 0.5 * (suu + svv)
        half_diff = 0.5 * (suu - svv)
        rad = math.hypot(half_diff, suv)
        s1 = mean_s + rad
        s2 = mean_s - rad
        theta = 0.5 * math.atan2(2.0 * suv, suu - svv)
        v1 = (math.cos(theta), math.sin(theta))
        v2 = (-math.sin(theta), math.cos(theta))
        items.append({
            "id": int(m.get("id", len(items) + 1)),
            "u": float(m.get(u_key, 0.0)),
            "v": float(m.get(v_key, 0.0)),
            "radius": float(m.get("radius", 0.005)),
            "sigma1_mpa": s1,
            "sigma2_mpa": s2,
            "mean_stress_mpa": mean_s,
            "max_shear_mpa": rad,
            "angle_deg": math.degrees(theta) % 180.0,
            "v1": v1,
            "v2": v2,
            "n_balls": int(m.get("n_balls", 0)),
        })

    s1_vals = [it["sigma1_mpa"] for it in items]
    return {
        "plane": plane,
        "sign_convention": "ISRM_compression_positive",
        "unit": "MPa",
        "n_measures": len(items),
        "mean_sigma1_mpa": (sum(s1_vals) / len(s1_vals)) if s1_vals else 0.0,
        "max_sigma1_mpa": max(s1_vals) if s1_vals else 0.0,
        "min_sigma2_mpa": min((it["sigma2_mpa"] for it in items), default=0.0),
        "items": items,
    }


def validate_measure_grid(
    measures: Sequence[dict[str, Any]],
    *,
    bounds: tuple[float, float, float, float],
    plane: str = "xz",
    min_balls: int = 10,
) -> dict[str, Any]:
    """Audit measure circle/sphere placement: zero out-of-bounds & sufficient ball coverage."""
    u_key, v_key = PLANE_COMP[plane][0], PLANE_COMP[plane][1]
    u_min, u_max, v_min, v_max = bounds
    oob = 0
    low_p = 0
    for m in measures:
        u = float(m.get(u_key, 0.0))
        v = float(m.get(v_key, 0.0))
        r = float(m.get("radius", 0.0))
        if (u - r) < u_min - 1e-6 or (u + r) > u_max + 1e-6 or (v - r) < v_min - 1e-6 or (v + r) > v_max + 1e-6:
            oob += 1
        if int(m.get("n_balls", min_balls)) < min_balls:
            low_p += 1
    return {
        "n_measures": len(measures),
        "out_of_bounds_count": oob,
        "low_particle_count": low_p,
        "all_valid": (oob == 0 and low_p == 0 and len(measures) > 0),
    }


def render_measure_crosshair_figure(
    panels_data: Sequence[dict[str, Any]],
    out_png: str | Path,
    *,
    title: str = "测量圆/球主应力十字架（ISRM 压正拉负 · MPa）",
    colorby: str = "mean",
) -> dict[str, Any]:
    """Render 2400x1600 principal stress crosshair multi-panel figure using matplotlib."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Circle

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    n_p = max(1, len(panels_data))
    fig, axes = plt.subplots(1, n_p, figsize=(12.0, 8.0), dpi=200, squeeze=False)
    fig.suptitle(title, fontsize=15, fontweight="bold", y=0.97)
    cmap = plt.get_cmap("turbo")

    all_cvals = []
    for pd in panels_data:
        for it in pd["result"]["items"]:
            all_cvals.append(it["max_shear_mpa"] if colorby == "shear" else it["mean_stress_mpa"])
    sorted_c = sorted(all_cvals) if all_cvals else [0.0, 1.0]
    vmax = sorted_c[min(len(sorted_c) - 1, int(0.98 * len(sorted_c)))] if sorted_c else 1.0
    vmin = min(0.0, sorted_c[0]) if sorted_c else 0.0
    if vmax <= vmin + 1e-9:
        vmax = vmin + 1.0

    last_sm = None
    for idx, pd in enumerate(panels_data):
        ax = axes[0][idx]
        res = pd["result"]
        items = res["items"]
        label = pd.get("label", f"Case {idx + 1}")
        max_s1 = max((abs(it["sigma1_mpa"]) for it in items), default=1.0)
        max_s1 = max(max_s1, 1e-6)
        for it in items:
            cval = it["max_shear_mpa"] if colorby == "shear" else it["mean_stress_mpa"]
            norm_c = max(0.0, min(1.0, (cval - vmin) / (vmax - vmin)))
            r = it["radius"]
            ax.add_patch(Circle((it["u"] * 1e3, it["v"] * 1e3), r * 1e3,
                                facecolor=cmap(norm_c), edgecolor="#333333", alpha=0.45, linewidth=0.7))
            arm1 = r * 1e3 * 0.90 * (abs(it["sigma1_mpa"]) / max_s1)
            arm2 = r * 1e3 * 0.90 * (abs(it["sigma2_mpa"]) / max_s1)
            v1, v2 = it["v1"], it["v2"]
            c1 = "#B71C1C" if it["sigma1_mpa"] >= 0 else "#1565C0"
            c2 = "#1B5E20" if it["sigma2_mpa"] >= 0 else "#1565C0"
            ax.plot([it["u"] * 1e3 - arm1 * v1[0], it["u"] * 1e3 + arm1 * v1[0]],
                    [it["v"] * 1e3 - arm1 * v1[1], it["v"] * 1e3 + arm1 * v1[1]],
                    color=c1, linewidth=2.2, solid_capstyle="round")
            ax.plot([it["u"] * 1e3 - arm2 * v2[0], it["u"] * 1e3 + arm2 * v2[0]],
                    [it["v"] * 1e3 - arm2 * v2[1], it["v"] * 1e3 + arm2 * v2[1]],
                    color=c2, linewidth=1.3, solid_capstyle="round")
        ax.set_aspect("equal", adjustable="box")
        ax.set_xlabel(f"{res['plane'][0].upper()} 坐标 (mm)", fontsize=12)
        ax.set_ylabel(f"{res['plane'][1].upper()} 坐标 (mm)", fontsize=12)
        _fmt = ".3f" if abs(res["max_sigma1_mpa"]) < 1.0 else ".1f"
        ax.set_title(
            f"{label}\nN={res['n_measures']} | max $\\sigma_1$={res['max_sigma1_mpa']:{_fmt}} | mean={res['mean_sigma1_mpa']:{_fmt}} MPa",
            fontsize=10.5, pad=8, fontweight="bold",
        )
        ax.grid(True, linestyle="--", alpha=0.35)
        ax.autoscale_view()
        sm = plt.cm.ScalarMappable(cmap=cmap, norm=plt.Normalize(vmin=vmin, vmax=vmax))
        sm.set_array([])
        last_sm = sm

    # Unify axis limits across panels so titles and specimen boxes align cleanly
    u_lo = min(a.get_xlim()[0] for a in axes[0])
    u_hi = max(a.get_xlim()[1] for a in axes[0])
    v_lo = min(a.get_ylim()[0] for a in axes[0])
    v_hi = max(a.get_ylim()[1] for a in axes[0])
    for a in axes[0]:
        a.set_xlim(u_lo, u_hi)
        a.set_ylim(v_lo, v_hi)

    from matplotlib.lines import Line2D
    leg_handles = [
        Line2D([0], [0], color="#B71C1C", linewidth=2.6, label=r"红粗线：最大主压应力 $\sigma_1 \geq 0$（ISRM 压正）"),
        Line2D([0], [0], color="#1B5E20", linewidth=1.6, label=r"绿细线：次主压应力 $\sigma_2 \geq 0$（ISRM 压正）"),
        Line2D([0], [0], color="#1565C0", linewidth=2.0, label=r"蓝线：主拉应力 $\sigma < 0$（ISRM 拉负）"),
    ]
    fig.legend(handles=leg_handles, loc="lower center", bbox_to_anchor=(0.48, 0.015), ncol=3, frameon=True, fontsize=9.3)
    fig.subplots_adjust(left=0.07, right=0.87, top=0.84, bottom=0.13, wspace=0.32)
    if last_sm is not None:
        cax = fig.add_axes([0.90, 0.14, 0.02, 0.68])
        cb = fig.colorbar(last_sm, cax=cax)
        cb.set_label(r"最大剪应力 $\tau_{\max}$ (MPa)" if colorby == "shear" else r"平均压应力 $\sigma_m$ (MPa · P98)", fontsize=11.5)
    out_p = Path(out_png)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=200)
    plt.close(fig)
    return {"path": str(out_p), "size_bytes": out_p.stat().st_size, "panels": n_p}
