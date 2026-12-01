"""MATLAB-parity 3D cylindrical AE energy bubble renderer & unified-scale 4-stage evolution board.

Replicates Lulu's reference `plot_AE_energy_full_display.m` aesthetic (translucent [0.62, 0.55, 0.95]
cylinder, 3-plane projections, 8-anchor pchip blue->green->yellow->orange->purple->brown->crimson
colormap, ortho view (-145, 22), lit solid 3D spheres) with ZERO random noise.

Supports both radial concentric wetting fronts (e.g., Ding 2026 lateral imbibition) and horizontal
immersion-height wetting fronts z = H_wet (e.g., Ch. 5 H0-H100 coal-rock specimens).
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Mapping, Sequence

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import LinearSegmentedColormap
from PIL import Image
from scipy.interpolate import PchipInterpolator

from .ae_3d_geometry import (
    configure_3d_panes,
    draw_brazilian_disc_shell_and_arrows,
    draw_uniaxial_shell_and_arrows,
)
from .pub_font_style import apply_tnr_ticks, configure_pub_tnr_cjk_fonts

MATLAB_AE_ANCHORS = np.array(
    [
        [0.17, 0.25, 0.78],
        [0.28, 0.75, 0.22],
        [0.92, 1.00, 0.10],
        [1.00, 0.95, 0.05],
        [1.00, 0.55, 0.05],
        [0.35, 0.22, 0.70],
        [0.25, 0.06, 0.05],
        [1.00, 0.04, 0.07],
    ],
    dtype=float,
)

DEFAULT_STAGES: tuple[dict[str, Any], ...] = (
    {"id": "I", "name": "I 弹性阶段", "tau": 0.40, "color": "#2563EB", "bg": "#DBEAFE"},
    {"id": "II", "name": "II 稳定起裂", "tau": 0.72, "color": "#16A34A", "bg": "#DCFCE7"},
    {"id": "III", "name": "III 峰值加速", "tau": 0.92, "color": "#EA580C", "bg": "#FFEDD5"},
    {"id": "IV", "name": "IV 峰后贯穿", "tau": 1.001, "color": "#DC2626", "bg": "#FEE2E2"},
)


def build_matlab_ae_colormap(n_levels: int = 256) -> LinearSegmentedColormap:
    """Return continuous 256-level pchip-interpolated MATLAB 8-anchor AE colormap."""
    x_anc = np.linspace(0.0, 1.0, len(MATLAB_AE_ANCHORS))
    xs = np.linspace(0.0, 1.0, max(16, int(n_levels)))
    rgb = np.column_stack(
        [np.clip(PchipInterpolator(x_anc, MATLAB_AE_ANCHORS[:, c])(xs), 0.0, 1.0) for c in range(3)]
    )
    return LinearSegmentedColormap.from_list("matlab_ae_8anchor", rgb, N=len(xs))


def format_m0_label(val: float) -> str:
    """Format seismic moment M0 without collapsing micro-scale values (<0.05 N·m) to '0.0'."""
    v = float(val or 0.0)
    if v <= 0.0:
        return "0"
    if v >= 1.0:
        return f"{v:.2f}"
    if v >= 0.01:
        return f"{v:.3f}"
    return f"{v:.2e}"


def _configure_fonts() -> None:
    configure_pub_tnr_cjk_fonts()


def _unit_sphere(nu: int, nv: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    u = np.linspace(0.0, 2.0 * math.pi, nu)
    v = np.linspace(0.0, math.pi, nv)
    return (
        np.outer(np.cos(u), np.sin(v)),
        np.outer(np.sin(u), np.sin(v)),
        np.outer(np.ones_like(u), np.cos(v)),
    )


def _normalize_events(
    events: Sequence[Mapping[str, Any]],
    *,
    radius_mm: float = 25.0,
    height_mm: float = 100.0,
    coords_in_meters: bool = True,
    loading_mode: str = "uniaxial",
) -> dict[str, np.ndarray]:
    """Convert event dicts into specimen coordinates (uniaxial: Z-axis H; brazilian: upright X-Z disc, Y thickness)."""
    scale = 1000.0 if coords_in_meters else 1.0
    is_bts = str(loading_mode).strip().lower() == "brazilian"
    xs, ys, zs, m0s, taus, ncs = [], [], [], [], [], []
    for ev in events:
        xv = float(ev.get("x", 0.0)) * scale
        yv = float(ev.get("y", 0.0)) * scale
        zv = float(ev.get("z", 0.0)) * scale
        if coords_in_meters:
            if is_bts:
                xv += radius_mm
                yv += 0.5 * height_mm
                zv += radius_mm
            else:
                xv += radius_mm
                yv += radius_mm
                zv += 0.5 * height_mm
        xs.append(xv)
        ys.append(yv)
        zs.append(zv)
        m0s.append(max(float(ev.get("m0", ev.get("energy", 0.0))), 1e-18))
        taus.append(float(ev.get("tau_mean", ev.get("tau", 1.0))))
        ncs.append(int(ev.get("n_cracks", 1)))
    return {
        "x": np.asarray(xs, dtype=float),
        "y": np.asarray(ys, dtype=float),
        "z": np.asarray(zs, dtype=float),
        "m0": np.asarray(m0s, dtype=float),
        "tau": np.asarray(taus, dtype=float),
        "nc": np.asarray(ncs, dtype=int),
    }


def _draw_wetting_front(
    ax: Any,
    wetting_front: Mapping[str, Any] | None,
    *,
    radius_mm: float,
    height_mm: float,
) -> str:
    """Draw optional radial concentric cylinder front or horizontal z=H_wet front."""
    if not wetting_front:
        return ""
    mode = str(wetting_front.get("mode", "")).strip().lower()
    xc0, yc0 = radius_mm, radius_mm
    th = np.linspace(0.0, 2.0 * math.pi, 72)
    if mode == "radial":
        rf = float(wetting_front.get("r_mm", 0.0))
        if 1.0 < rf < radius_mm - 0.5:
            th_g, zz_g = np.meshgrid(th, [0.0, height_mm])
            ax.plot_surface(
                xc0 + rf * np.cos(th_g),
                yc0 + rf * np.sin(th_g),
                zz_g,
                color=(0.06, 0.62, 0.58),
                alpha=0.05,
                edgecolor="none",
                shade=False,
            )
            for zlvl in (0.4, 0.5 * height_mm, height_mm - 0.2):
                ax.plot(
                    xc0 + rf * np.cos(th),
                    yc0 + rf * np.sin(th),
                    np.full_like(th, zlvl),
                    color="#0D9488",
                    ls="--",
                    lw=1.05 if zlvl != 0.5 * height_mm else 0.75,
                    alpha=0.88 if zlvl != 0.5 * height_mm else 0.55,
                )
            return f"$r_f$={rf:.1f}mm"
    elif mode == "horizontal":
        zw = float(wetting_front.get("z_mm", 0.0))
        if 0.5 < zw < height_mm - 0.5:
            rr_g, tt_g = np.meshgrid(np.linspace(0.0, radius_mm, 12), th)
            ax.plot_surface(
                xc0 + rr_g * np.cos(tt_g),
                yc0 + rr_g * np.sin(tt_g),
                np.full_like(rr_g, zw),
                color=(0.06, 0.62, 0.58),
                alpha=0.14,
                edgecolor="none",
                shade=False,
            )
            ax.plot(
                xc0 + radius_mm * np.cos(th),
                yc0 + radius_mm * np.sin(th),
                np.full_like(th, zw),
                color="#0D9488",
                ls="--",
                lw=1.35,
                alpha=0.92,
            )
            return f"$H_w$={zw:.0f}mm"
    return ""


def draw_ae_3d_cylinder_axes(
    ax: Any,
    ae: Mapping[str, np.ndarray],
    *,
    cmap: LinearSegmentedColormap,
    log_min: float = -1.0,
    log_max: float = 2.5,
    radius_mm: float = 25.0,
    height_mm: float = 100.0,
    wetting_front: Mapping[str, Any] | None = None,
    show_projections: bool = True,
    view_azim: float | None = None,
    view_elev: float | None = None,
    sphere_threshold: float = 0.38,
    loading_mode: str = "uniaxial",
    show_load_arrows: bool = True,
    compact_arrows: bool = False,
) -> dict[str, Any]:
    """Render one 3D cylindrical or upright Brazilian-disc AE subplot onto an existing 3D Axes."""
    x, y, z, m0, nc = ae["x"], ae["y"], ae["z"], ae["m0"], ae["nc"]
    n_ev = int(len(m0))
    n_crk = int(nc.sum()) if n_ev else 0
    max_m0 = float(m0.max()) if n_ev else 0.0
    is_bts = str(loading_mode).strip().lower() == "brazilian"

    ax.set_proj_type("ortho")
    eff_azim = (-72.0 if is_bts else -145.0) if view_azim is None else float(view_azim)
    eff_elev = (15.0 if is_bts else 22.0) if view_elev is None else float(view_elev)
    ax.view_init(elev=eff_elev, azim=eff_azim)
    configure_3d_panes(ax)

    if is_bts:
        x_max, y_max, z_max = draw_brazilian_disc_shell_and_arrows(
            ax, radius_mm=radius_mm, thickness_mm=height_mm,
            show_load_arrows=show_load_arrows, compact=compact_arrows,
        )
        front_tag = ""
    else:
        x_max, y_max, z_max = draw_uniaxial_shell_and_arrows(
            ax, radius_mm=radius_mm, height_mm=height_mm,
            show_load_arrows=show_load_arrows, compact=compact_arrows,
        )
        front_tag = _draw_wetting_front(ax, wetting_front, radius_mm=radius_mm, height_mm=height_mm)

    if n_ev > 0:
        if show_projections:
            if is_bts:
                ax.scatter(x, np.full_like(y, y_max - 0.25), z, s=2.2, c=[[0.50, 0.50, 0.55]], alpha=0.22, edgecolors="none", depthshade=False)
                ax.scatter(x, y, np.full_like(z, 0.25), s=2.0, c=[[0.15, 0.65, 0.62]], alpha=0.18, edgecolors="none", depthshade=False)
            else:
                ax.scatter(x, y, np.full_like(z, 0.3), s=2.2, c=[[0.15, 0.65, 0.62]], alpha=0.22, edgecolors="none", depthshade=False)
                ax.scatter(np.full_like(x, 0.3), y, z, s=2.2, c=[[1.00, 0.62, 0.20]], alpha=0.20, edgecolors="none", depthshade=False)
                ax.scatter(x, np.full_like(y, y_max - 0.3), z, s=2.2, c=[[0.55, 0.55, 0.55]], alpha=0.18, edgecolors="none", depthshade=False)

        span = max(log_max - log_min, 1e-6)
        lv = np.clip((np.log10(np.maximum(m0, 1e-18)) - log_min) / span, 0.0, 1.0)
        colors = cmap(lv)
        radii = 0.42 + (lv ** 1.12) * 2.75

        ux_sm, uy_sm, uz_sm = _unit_sphere(10, 7)
        ux_lg, uy_lg, uz_lg = _unit_sphere(18, 12)
        small_mask = lv < sphere_threshold
        if small_mask.any():
            ax.scatter(
                x[small_mask], y[small_mask], z[small_mask],
                s=(radii[small_mask] * 3.6) ** 2,
                c=colors[small_mask],
                alpha=0.82,
                edgecolors="none",
                depthshade=True,
            )
        big_idx = np.where(~small_mask)[0]
        for k in big_idx[np.argsort(lv[big_idx])]:
            rk = float(radii[k])
            ux, uy, uz = (ux_lg, uy_lg, uz_lg) if rk >= 1.55 else (ux_sm, uy_sm, uz_sm)
            ax.plot_surface(
                x[k] + rk * ux,
                y[k] + rk * uy,
                z[k] + rk * uz,
                color=colors[k, :3],
                alpha=0.96,
                edgecolor="none",
                shade=True,
                antialiased=False,
            )

    ax.tick_params(axis="both", which="major", labelsize=6.8, pad=1.0)
    ax.set_xlabel("X (mm)", fontsize=7.5, labelpad=2)
    ax.set_ylabel("Y (mm)" if not is_bts else "Y 厚 (mm)", fontsize=7.5, labelpad=2)
    ax.set_zlabel("Z (mm)", fontsize=7.5, labelpad=1)
    return {"n_events": n_ev, "n_cracks": n_crk, "max_m0": max_m0, "front_tag": front_tag}


def compute_evolution_stress_ylim(sig_values: Sequence[float]) -> float:
    """Compute adaptive stress Y-axis upper bound (supports both 0.2 MPa BTS and 80 MPa UCS)."""
    mx = max((float(v) for v in sig_values), default=0.0)
    if mx <= 0.0:
        return 50.0
    return max(mx * 1.24, 0.05)


def render_ae_3d_bubble_cylinder(
    events: Sequence[Mapping[str, Any]],
    out_png: str | Path,
    *,
    title: str = "3D Cylindrical AE Energy Distribution",
    radius_mm: float = 25.0,
    height_mm: float = 100.0,
    coords_in_meters: bool = True,
    wetting_front: Mapping[str, Any] | None = None,
    log_min: float = -1.0,
    log_max: float = 2.5,
    energy_unit: str = "N·m",
    dpi: int = 200,
    loading_mode: str = "uniaxial",
    show_load_arrows: bool = True,
) -> dict[str, Any]:
    """Render standalone MATLAB-parity 3D cylindrical or upright Brazilian-disc AE bubble figure."""
    _configure_fonts()
    cmap = build_matlab_ae_colormap()
    ae = _normalize_events(
        events, radius_mm=radius_mm, height_mm=height_mm,
        coords_in_meters=coords_in_meters, loading_mode=loading_mode,
    )

    fig = plt.figure(figsize=(8.6, 6.8), dpi=dpi, facecolor="white")
    ax = fig.add_axes([0.08, 0.08, 0.72, 0.82], projection="3d")
    stats = draw_ae_3d_cylinder_axes(
        ax, ae, cmap=cmap, log_min=log_min, log_max=log_max,
        radius_mm=radius_mm, height_mm=height_mm, wetting_front=wetting_front,
        loading_mode=loading_mode, show_load_arrows=show_load_arrows, compact_arrows=False,
    )
    ax.set_title(title, fontsize=11.5, fontweight="bold", pad=10)

    cax = fig.add_axes([0.84, 0.16, 0.03, 0.68])
    sm = plt.cm.ScalarMappable(cmap=cmap, norm=plt.Normalize(vmin=log_min, vmax=log_max))
    sm.set_array([])
    cb = fig.colorbar(sm, cax=cax)
    ticks = np.linspace(log_min, log_max, 8)
    cb.set_ticks(ticks)
    cb.set_ticklabels([format_m0_label(10**t) + ("+" if i == len(ticks) - 1 else "") for i, t in enumerate(ticks)])
    cb.set_label(f"声发射地震矩能量 $M_0$ ({energy_unit})", fontsize=9.5, fontweight="bold")

    apply_tnr_ticks(fig)
    out_p = Path(out_png)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=dpi, facecolor="white")
    plt.close(fig)
    return {"path": str(out_p), "size_bytes": out_p.stat().st_size, **stats}


def render_ae_3d_evolution_board(
    rows: Sequence[Mapping[str, Any]],
    out_png: str | Path,
    *,
    suptitle: str,
    subtitle: str = "",
    stages: Sequence[Mapping[str, Any]] = DEFAULT_STAGES,
    log_min: float = -1.0,
    log_max: float = 2.5,
    radius_mm: float = 25.0,
    height_mm: float = 100.0,
    coords_in_meters: bool = True,
    dpi: int = 180,
    loading_mode: str = "uniaxial",
    show_load_arrows: bool = True,
) -> dict[str, Any]:
    """Render unified-scale multi-row 4-stage 3D AE evolution board (optional orig image + stage curve)."""
    if not rows:
        raise ValueError("render_ae_3d_evolution_board requires at least one row")
    _configure_fonts()
    cmap = build_matlab_ae_colormap()
    has_orig = any(r.get("orig_img") and Path(str(r["orig_img"])).is_file() for r in rows)
    has_curve = any(r.get("stress_tau") is not None and r.get("stress_mpa") is not None for r in rows)
    lead_cols = (1 if has_orig else 0) + (1 if has_curve else 0)
    n_stages = len(stages)
    n_rows = len(rows)

    width_ratios = ([1.18] if has_orig else []) + ([1.32] if has_curve else []) + [1.0] * n_stages + [0.12]
    fig_w = max(14.5, 4.0 * (lead_cols + n_stages))
    fig_h = 4.75 * n_rows + 1.55
    fig = plt.figure(figsize=(fig_w, fig_h), dpi=dpi, facecolor="white")
    gs = fig.add_gridspec(
        n_rows, lead_cols + n_stages + 1,
        width_ratios=width_ratios, wspace=0.18, hspace=0.42,
        left=0.04, right=0.955, top=0.88 if n_rows > 2 else 0.83, bottom=0.14 if n_rows == 1 else 0.10,
    )
    fig.suptitle(suptitle, fontsize=14.0, fontweight="bold", color="#0F172A", y=0.965)
    if subtitle:
        fig.text(0.5, 0.925 if n_rows > 2 else 0.90, subtitle, ha="center", va="center", fontsize=9.5, color="#475569")

    total_events = 0
    for r_idx, row in enumerate(rows):
        ae = _normalize_events(
            row["events"], radius_mm=radius_mm, height_mm=height_mm,
            coords_in_meters=coords_in_meters, loading_mode=loading_mode,
        )
        total_events += int(len(ae["m0"]))
        col_cur = 0

        if has_orig:
            ax0 = fig.add_subplot(gs[r_idx, col_cur])
            img_p = row.get("orig_img")
            if img_p and Path(str(img_p)).is_file():
                ax0.imshow(Image.open(str(img_p)).convert("RGB"))
            ax0.set_xticks([])
            ax0.set_yticks([])
            ax0.set_ylabel(str(row.get("row_label", f"Row {r_idx + 1}")), fontsize=9.8, fontweight="bold")
            if row.get("orig_caption"):
                ax0.set_xlabel(str(row["orig_caption"]), fontsize=8.0)
            if r_idx == 0:
                ax0.set_title("论文实验原曲线", fontsize=9.5, fontweight="bold", pad=6)
            col_cur += 1

        if has_curve:
            ax1 = fig.add_subplot(gs[r_idx, col_cur])
            tau_s = np.asarray(row["stress_tau"], dtype=float)
            sig_s = np.asarray(row["stress_mpa"], dtype=float)
            bounds = [0.0] + [min(float(st["tau"]), 1.0) for st in stages]
            y_hi = compute_evolution_stress_ylim(sig_s) if len(sig_s) else 50.0
            for idx, st in enumerate(stages):
                ax1.axvspan(bounds[idx], bounds[idx + 1], color=st["bg"], alpha=0.55, zorder=0)
                if idx < n_stages - 1:
                    ax1.axvline(bounds[idx + 1], color=st["color"], ls="--", lw=0.9, alpha=0.78)
                ax1.text(0.5 * (bounds[idx] + bounds[idx + 1]), y_hi * 0.96, st["id"],
                         ha="center", va="top", fontsize=8.5, fontweight="bold", color=st["color"])
            if row.get("ref_tau") is not None and row.get("ref_mpa") is not None:
                ax1.plot(row["ref_tau"], row["ref_mpa"], color="#64748B", ls="--", lw=1.35,
                         label=str(row.get("ref_label", "Ref")))
            ax1.plot(tau_s, sig_s, color="#1D4ED8", lw=2.0, label=str(row.get("main_label", "Sim")))
            for st in stages:
                tc = min(float(st["tau"]), 1.0)
                if len(tau_s):
                    ax1.scatter([tc], [float(np.interp(tc, tau_s, sig_s))], s=42, color=st["color"],
                                edgecolors="white", linewidths=1.0, zorder=6)
            ax1.set_xlim(0.0, 1.02)
            ax1.set_ylim(0.0, y_hi)
            ax1.set_xlabel(r"归一化加载进程 $\tau$", fontsize=8.0)
            ax1.set_ylabel(r"轴向应力 $\sigma$ (MPa)", fontsize=8.0, color="#1D4ED8")
            ax1.legend(loc="upper left", bbox_to_anchor=(0.0, 0.89), fontsize=7.0, framealpha=0.9)
            ax1.grid(True, ls=":", alpha=0.4)
            if not has_orig:
                ax1.set_ylabel(str(row.get("row_label", "")) + "\n" + r"$\sigma$ (MPa)", fontsize=8.5, fontweight="bold")
            if r_idx == 0:
                ax1.set_title("本机 PFC3D 应力四阶段彩标", fontsize=9.5, fontweight="bold", pad=6)
            col_cur += 1

        for c_idx, st in enumerate(stages):
            ax3d = fig.add_subplot(gs[r_idx, col_cur + c_idx], projection="3d")
            mask = ae["tau"] <= float(st["tau"])
            sub_ae = {k: v[mask] for k, v in ae.items()}
            stats = draw_ae_3d_cylinder_axes(
                ax3d, sub_ae, cmap=cmap, log_min=log_min, log_max=log_max,
                radius_mm=radius_mm, height_mm=height_mm, wetting_front=row.get("wetting_front"),
                loading_mode=loading_mode, show_load_arrows=show_load_arrows, compact_arrows=True,
            )
            if r_idx == 0:
                ax3d.set_title(
                    f"{st['name']} ($\\tau \\leq {min(float(st['tau']), 1.0):.2f}$)",
                    fontsize=9.2, fontweight="bold", color=st["color"], pad=4,
                    bbox=dict(boxstyle="round,pad=0.22", fc=st["bg"], ec=st["color"], lw=1.0),
                )
            ft = f" | {stats['front_tag']}" if (stats["front_tag"] and c_idx == 0) else ""
            ax3d.text2D(
                0.50, -0.22,
                f"AE={stats['n_events']} | 裂纹={stats['n_cracks']}{ft}\nmax $M_0$={format_m0_label(stats['max_m0'])} N·m",
                transform=ax3d.transAxes, ha="center", va="top", fontsize=7.0, fontweight="bold",
                bbox=dict(boxstyle="round,pad=0.2", fc="white", ec=st["color"], alpha=0.92, lw=0.9),
            )

    cax = fig.add_subplot(gs[:, lead_cols + n_stages])
    sm = plt.cm.ScalarMappable(cmap=cmap, norm=plt.Normalize(vmin=log_min, vmax=log_max))
    sm.set_array([])
    cb = fig.colorbar(sm, cax=cax)
    ticks = np.linspace(log_min, log_max, 8)
    cb.set_ticks(ticks)
    cb.set_ticklabels([f"{10**t:.2g}" if i < len(ticks) - 1 else f"{10**t:.0f}+" for i, t in enumerate(ticks)])
    cb.set_label(r"统一声发射地震矩能量 $M_0$ (N·m)", fontsize=9.5, fontweight="bold")

    apply_tnr_ticks(fig)
    out_p = Path(out_png)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=dpi, facecolor="white")
    plt.close(fig)
    return {"path": str(out_p), "size_bytes": out_p.stat().st_size, "n_rows": n_rows, "total_events": total_events}
