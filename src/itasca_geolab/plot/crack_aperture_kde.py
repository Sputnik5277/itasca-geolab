"""Crack Mode-I aperture / Mode-II slip 2D maps & specimen-outline-masked Gaussian KDE heatmap."""
from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any, Sequence

PLANE_COLS: dict[str, tuple[str, str, str, str]] = {
    "xz": ("x", "z", "nx", "nz"),
    "xy": ("x", "y", "nx", "ny"),
    "yz": ("y", "z", "ny", "nz"),
}


def load_cracks_csv(csv_path: str | Path) -> list[dict[str, Any]]:
    """Load real crack / fracture CSV exported from .sav."""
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
                    "nz": float(rec.get("nz", 1.0)),
                    "dip": float(rec.get("dip", 0.0)),
                    "ddir": float(rec.get("ddir", 0.0)),
                    "radius": float(rec.get("radius", 0.0012)),
                    "opening": max(0.0, float(rec.get("opening", 0.0))),
                    "slip": max(0.0, float(rec.get("slip", 0.0))),
                    "mode": str(rec.get("mode", "tension")).strip(),
                    "age": float(rec.get("age", 0.0)),
                })
            except (TypeError, ValueError):
                continue
    return rows


def _p98(vals: Sequence[float]) -> float:
    if not vals:
        return 1.0
    s = sorted(vals)
    v = s[min(len(s) - 1, int(0.98 * (len(s) - 1)))]
    return v if v > 1e-12 else max(s[-1], 1e-12)


def prepare_crack_openslip_segments(
    cracks: Sequence[dict[str, Any]],
    *,
    plane: str = "xz",
    gamma: float = 1.5,
) -> dict[str, Any]:
    """Reconstruct 2D crack segments from midpoint + normal (tangent=rot90(n)) with gamma-scaled opening/slip."""
    if plane not in PLANE_COLS:
        raise ValueError(f"Unsupported plane '{plane}'")
    uk, vk, nuk, nvk = PLANE_COLS[plane]
    openings_mm = [max(0.0, float(c.get("opening", 0.0))) * 1e3 for c in cracks]
    slips_mm = [max(0.0, float(c.get("slip", 0.0))) * 1e3 for c in cracks]
    op_p98 = _p98(openings_mm)
    sl_p98 = _p98(slips_mm)

    segs: list[dict[str, float]] = []
    for c, op_mm, sl_mm in zip(cracks, openings_mm, slips_mm):
        u, v = float(c.get(uk, 0.0)) * 1e3, float(c.get(vk, 0.0)) * 1e3
        nu, nv = float(c.get(nuk, 0.0)), float(c.get(nvk, 1.0))
        mag = math.hypot(nu, nv)
        tu, tv = (-nv / mag, nu / mag) if mag > 1e-12 else (1.0, 0.0)
        half_len = max(float(c.get("radius", 0.0012)) * 1e3, 0.40)
        segs.append({
            "u0": u - half_len * tu,
            "v0": v - half_len * tv,
            "u1": u + half_len * tu,
            "v1": v + half_len * tv,
            "u": u,
            "v": v,
            "opening_mm": op_mm,
            "slip_mm": sl_mm,
            "opening_norm": min(1.0, op_mm / op_p98) ** gamma,
            "slip_norm": min(1.0, sl_mm / sl_p98) ** gamma,
            "is_tension": 1.0 if str(c.get("mode", "")).lower().startswith("ten") else 0.0,
        })
    return {
        "plane": plane,
        "gamma": gamma,
        "n_cracks": len(segs),
        "max_opening_mm": max(openings_mm, default=0.0),
        "p98_opening_mm": op_p98,
        "max_slip_mm": max(slips_mm, default=0.0),
        "p98_slip_mm": sl_p98,
        "segments": segs,
    }


def compute_crack_kde_grid(
    cracks: Sequence[dict[str, Any]],
    *,
    plane: str = "xz",
    bounds: tuple[float, float, float, float] | None = None,
    nx: int = 64,
    ny: int = 64,
    sigma_frac: float = 0.045,
    outline_kind: str = "rect",
    outline_radius: float | None = None,
) -> dict[str, Any]:
    """Pure-Python Gaussian KDE density grid with strict specimen-outline masking (no outside bleed)."""
    uk, vk = PLANE_COLS[plane][0], PLANE_COLS[plane][1]
    pts = [(float(c.get(uk, 0.0)), float(c.get(vk, 0.0))) for c in cracks]
    if bounds is None:
        if outline_kind == "circle" and outline_radius is not None:
            r0 = float(outline_radius)
            bounds = (-r0, r0, -r0, r0)
        elif not pts:
            bounds = (-0.025, 0.025, -0.025, 0.025)
        else:
            us = [p[0] for p in pts]
            vs = [p[1] for p in pts]
            bounds = (min(us), max(us), min(vs), max(vs))
    u0, u1, v0, v1 = bounds
    du = max(u1 - u0, 1e-6)
    dv = max(v1 - v0, 1e-6)
    short_side = min(du, dv)
    sigma = max(sigma_frac * short_side, 1e-5)
    inv_2s2 = 1.0 / (2.0 * sigma * sigma)
    uc, vc = 0.5 * (u0 + u1), 0.5 * (v0 + v1)
    rad = outline_radius if outline_radius is not None else 0.5 * short_side

    stride = max(1, len(pts) // 4000)
    sub = pts[::stride]
    weight = float(stride)

    xs = [u0 + du * (i + 0.5) / nx for i in range(nx)]
    ys = [v0 + dv * (j + 0.5) / ny for j in range(ny)]
    grid: list[list[float | None]] = []
    masked_cnt = 0
    peak = 0.0
    cutoff2 = (3.5 * sigma) ** 2

    for y in ys:
        row: list[float | None] = []
        for x in xs:
            if outline_kind == "circle" and math.hypot(x - uc, y - vc) > rad + 1e-9:
                row.append(None)
                masked_cnt += 1
                continue
            val = 0.0
            for pu, pv in sub:
                d2 = (x - pu) ** 2 + (y - pv) ** 2
                if d2 <= cutoff2:
                    val += weight * math.exp(-d2 * inv_2s2)
            dens = val / (2.0 * math.pi * sigma * sigma * 1e4)
            if dens > peak:
                peak = dens
            row.append(dens)
        grid.append(row)

    return {
        "plane": plane,
        "bounds_m": bounds,
        "xs_mm": [x * 1e3 for x in xs],
        "ys_mm": [y * 1e3 for y in ys],
        "sigma_mm": sigma * 1e3,
        "outline_kind": outline_kind,
        "outline_radius_mm": rad * 1e3,
        "masked_outside_count": masked_cnt,
        "peak_density": peak,
        "unit": "cracks/cm²",
        "grid": grid,
    }


def _clip_segment_to_circle(
    u0: float, v0: float, u1: float, v1: float, uc: float, vc: float, r: float
) -> tuple[float, float, float, float] | None:
    """Exact analytical line-segment vs circle intersection clip (0 overhang guaranteed)."""
    dx, dy = u1 - u0, v1 - v0
    fx, fy = u0 - uc, v0 - vc
    a = dx * dx + dy * dy
    if a <= 1e-18:
        return (u0, v0, u1, v1) if (fx * fx + fy * fy) <= r * r else None
    b = 2.0 * (fx * dx + fy * dy)
    c = fx * fx + fy * fy - r * r
    disc = b * b - 4.0 * a * c
    if disc < 0.0:
        return None
    sq = math.sqrt(disc)
    t1 = (-b - sq) / (2.0 * a)
    t2 = (-b + sq) / (2.0 * a)
    lo = max(0.0, t1)
    hi = min(1.0, t2)
    if hi <= lo:
        return None
    return (u0 + lo * dx, v0 + lo * dy, u0 + hi * dx, v0 + hi * dy)


def render_crack_openslip_kde_figure(
    cracks: Sequence[dict[str, Any]],
    out_png: str | Path,
    *,
    case_label: str,
    plane: str = "xz",
    outline_kind: str = "rect",
    outline_radius: float | None = None,
    gamma: float = 1.4,
) -> dict[str, Any]:
    """Render 2400x1600 3-panel composite with bottom horizontal colorbars (0 overlap)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.collections import LineCollection
    from matplotlib.patches import Circle, Rectangle
    import numpy as np

    from .pub_font_style import apply_tnr_ticks, configure_pub_tnr_cjk_fonts
    configure_pub_tnr_cjk_fonts()

    seg_data = prepare_crack_openslip_segments(cracks, plane=plane, gamma=gamma)
    kde = compute_crack_kde_grid(
        cracks, plane=plane, nx=88, ny=88, outline_kind=outline_kind, outline_radius=outline_radius,
    )
    u0, u1, v0, v1 = kde["bounds_m"]
    ext_mm = [u0 * 1e3, u1 * 1e3, v0 * 1e3, v1 * 1e3]
    hw_ratio = (v1 - v0) / max(u1 - u0, 1e-9)
    # Adaptive canvas height: eliminate >50% top whitespace for flat rectangular specimens (D-13)
    fig_h = 8.0 if hw_ratio >= 0.72 else max(3.8, min(6.6, 2.65 + 3.5 * hw_ratio))

    fig, axes = plt.subplots(1, 3, figsize=(12.0, fig_h), dpi=200)
    fig.suptitle(
        f"{case_label} · 裂纹 Mode-I 开度 / Mode-II 错动云图与轮廓掩膜 KDE 密度（N={seg_data['n_cracks']:,}）",
        fontsize=14.0, fontweight="bold", y=0.98 if hw_ratio < 0.72 else 0.94,
    )

    segs = seg_data["segments"]
    # Sort ascending by magnitude so high-aperture / high-slip main fractures draw on top
    stride = max(1, len(segs) // 12000)
    sub_segs = segs[::stride]

    for idx, (val_k, cmap_name, title_txt, cb_lbl, vmax) in enumerate([
        ("opening_mm", "gray", f"(a) Mode-I 开度\nP98={seg_data['p98_opening_mm']:.3f} mm | max={seg_data['max_opening_mm']:.3f} mm", "Mode-I 开度 opening (mm · P98)", seg_data["p98_opening_mm"]),
        ("slip_mm", "hot", f"(b) Mode-II 错动\nP98={seg_data['p98_slip_mm']:.3f} mm | max={seg_data['max_slip_mm']:.3f} mm", "Mode-II 错动 slip (mm · P98)", seg_data["p98_slip_mm"]),
    ]):
        ax = axes[idx]
        ax.set_facecolor("#0E1117")
        ordered_s = sorted(sub_segs, key=lambda s: s[val_k])
        uc_mm, vc_mm = 0.5 * (ext_mm[0] + ext_mm[1]), 0.5 * (ext_mm[2] + ext_mm[3])
        r_mm = kde["outline_radius_mm"]
        line_coords, val_list, lw_list = [], [], []
        for s in ordered_s:
            if outline_kind == "circle":
                cl = _clip_segment_to_circle(s["u0"], s["v0"], s["u1"], s["v1"], uc_mm, vc_mm, r_mm)
                if cl is None:
                    continue
                line_coords.append([(cl[0], cl[1]), (cl[2], cl[3])])
            else:
                line_coords.append([(s["u0"], s["v0"]), (s["u1"], s["v1"])])
            val_list.append(min(s[val_k], vmax))
            lw_list.append(0.60 + 2.0 * s["opening_norm" if idx == 0 else "slip_norm"])
        vals = np.array(val_list, dtype=float)
        lws = np.array(lw_list, dtype=float)
        lc = LineCollection(line_coords, array=vals, cmap=cmap_name, linewidths=lws, norm=plt.Normalize(0.0, max(vmax, 1e-6)))
        ax.add_collection(lc)
        if outline_kind == "circle":
            uc, vc = 0.5 * (ext_mm[0] + ext_mm[1]), 0.5 * (ext_mm[2] + ext_mm[3])
            border = ax.add_patch(Circle((uc, vc), kde["outline_radius_mm"], fill=False, edgecolor="#E0E0E0", linewidth=1.4, linestyle="--"))
            lc.set_clip_path(border)
        else:
            ax.add_patch(Rectangle((ext_mm[0], ext_mm[2]), ext_mm[1] - ext_mm[0], ext_mm[3] - ext_mm[2],
                                   fill=False, edgecolor="#E0E0E0", linewidth=1.3, linestyle="--"))
        pad_u = 0.06 * (ext_mm[1] - ext_mm[0])
        pad_v = 0.06 * (ext_mm[3] - ext_mm[2])
        ax.set_xlim(ext_mm[0] - pad_u, ext_mm[1] + pad_u)
        ax.set_ylim(ext_mm[2] - pad_v, ext_mm[3] + pad_v)
        ax.set_aspect("equal", adjustable="box")
        ax.set_xlabel(f"{plane[0].upper()} (mm)", fontsize=11)
        ax.set_ylabel(f"{plane[1].upper()} (mm)", fontsize=11)
        ax.set_title(title_txt, fontsize=11, fontweight="bold", pad=8)
        cb = fig.colorbar(lc, ax=ax, orientation="horizontal", fraction=0.075 if hw_ratio < 0.72 else 0.055, pad=0.32 if hw_ratio < 0.72 else 0.13)
        cb.set_label(cb_lbl, fontsize=9.5)

    ax_k = axes[2]
    arr = np.array([[np.nan if v is None else float(v) for v in row] for row in kde["grid"]], dtype=float)
    masked = np.ma.masked_invalid(arr)
    cmap_k = plt.get_cmap("inferno").with_extremes(bad="#F4F5F7")
    im = ax_k.imshow(masked, origin="lower", extent=ext_mm, cmap=cmap_k, aspect="equal", interpolation="bilinear")
    if outline_kind == "circle":
        uc, vc = 0.5 * (ext_mm[0] + ext_mm[1]), 0.5 * (ext_mm[2] + ext_mm[3])
        ax_k.add_patch(Circle((uc, vc), kde["outline_radius_mm"], fill=False, edgecolor="#111111", linewidth=1.5))
    pad_u = 0.06 * (ext_mm[1] - ext_mm[0])
    pad_v = 0.06 * (ext_mm[3] - ext_mm[2])
    ax_k.set_xlim(ext_mm[0] - pad_u, ext_mm[1] + pad_u)
    ax_k.set_ylim(ext_mm[2] - pad_v, ext_mm[3] + pad_v)
    ax_k.set_xlabel(f"{plane[0].upper()} (mm)", fontsize=11)
    ax_k.set_ylabel(f"{plane[1].upper()} (mm)", fontsize=11)
    ax_k.set_title(f"(c) 轮廓掩膜 KDE 密度\n$\\sigma$={kde['sigma_mm']:.1f} mm | 峰值={kde['peak_density']:.1f}", fontsize=11, fontweight="bold", pad=8)
    cb3 = fig.colorbar(im, ax=ax_k, orientation="horizontal", fraction=0.075 if hw_ratio < 0.72 else 0.055, pad=0.32 if hw_ratio < 0.72 else 0.13)
    cb3.set_label(r"裂纹面密度 (cracks/cm$^2$)", fontsize=9.5)

    fig.subplots_adjust(left=0.06, right=0.97, top=0.75 if hw_ratio < 0.72 else 0.84, bottom=0.12, wspace=0.28)
    apply_tnr_ticks(fig)
    out_p = Path(out_png)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=200, bbox_inches='tight', pad_inches=0.15) if hw_ratio < 0.72 else fig.savefig(out_p, dpi=200)
    plt.close(fig)
    return {"path": str(out_p), "size_bytes": out_p.stat().st_size, "n_cracks": seg_data["n_cracks"], "peak_kde": kde["peak_density"]}
