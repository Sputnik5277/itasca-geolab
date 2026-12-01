"""Reusable 1:1 publication-grade parity renderers (<=320L):
1) Flat shadow-free 2D midslice (Fig. 12 col 3)
2) Dual-axis load + dual-phase crack evolution with 3D peak inset (Fig. 13)
3) True 3x4 force-chain + 3-stage 3D spherical contact-force rose strip (Fig. 16, zero 2D polar proxy)
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection, PatchCollection
from matplotlib.colors import Normalize
from matplotlib.patches import Circle, Rectangle
from mpl_toolkits.mplot3d.art3d import Poly3DCollection
import numpy as np
from PIL import Image, ImageChops

_ZH_FONTS = ["Microsoft YaHei", "PingFang SC", "Hiragino Sans GB", "SimHei", "DejaVu Sans"]


def _configure_mpl() -> None:
    plt.rcParams["font.sans-serif"] = _ZH_FONTS
    plt.rcParams["axes.unicode_minus"] = False


def _trim_gui_frame(png_path: Path, strip_px: int = 16) -> Image.Image:
    im = Image.open(png_path).convert("RGB")
    w, h = im.size
    if w > 2 * strip_px and h > 2 * strip_px:
        im = im.crop((strip_px, strip_px, w - strip_px, h - strip_px))
    diff = ImageChops.difference(im, Image.new("RGB", im.size, "white"))
    box = diff.point(lambda n: 255 if n > 8 else 0).getbbox()
    return im.crop(box) if box else im


def render_flat_2d_midslice(
    *,
    positions: np.ndarray,
    radii: np.ndarray,
    cracks_xz: np.ndarray | None = None,
    y_half_thickness: float = 0.0022,
    radius_limit: float = 0.0265,
    out_png: Path,
    dpi: int = 200,
) -> dict[str, Any]:
    """Render a shadow-free bright-yellow 2D midslice highlighting open white fracture gaps."""
    _configure_mpl()
    mask = (np.abs(positions[:, 1]) <= float(y_half_thickness)) & (
        np.hypot(positions[:, 0], positions[:, 2]) <= float(radius_limit)
    )
    px = positions[mask, 0] * 1000.0
    pz = positions[mask, 2] * 1000.0
    pr = radii[mask] * 1000.0
    if len(pr) == 0:
        raise ValueError("No particles within midslice thickness band")

    fig, ax = plt.subplots(figsize=(5.0, 5.0), dpi=dpi, facecolor="#FFFFFF")
    patches = [Circle((float(x), float(z)), float(r)) for x, z, r in zip(px, pz, pr)]
    pc = PatchCollection(patches, facecolor="#f3d250", edgecolor="#e5be3b", linewidth=0.18)
    ax.add_collection(pc)
    if cracks_xz is not None and len(cracks_xz) > 0:
        ax.scatter(cracks_xz[:, 0] * 1000.0, cracks_xz[:, 1] * 1000.0, s=4.5, c="#dc2626", alpha=0.88, zorder=4)
    lim = float(radius_limit) * 1000.0 + 1.0
    ax.set_xlim(-lim, lim)
    ax.set_ylim(-lim, lim)
    ax.set_aspect("equal")
    ax.axis("off")
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=dpi, facecolor="#FFFFFF", bbox_inches="tight", pad_inches=0.04)
    plt.close(fig)
    return {"ok": True, "out_png": str(out_png), "bytes": out_png.stat().st_size, "slice_balls": int(len(pr))}


def render_dual_axis_load_crack_with_inset(
    *,
    panels: list[dict[str, Any]],
    out_png: Path,
    dpi: int = 200,
) -> dict[str, Any]:
    """Render 1xN dual-axis (left: cracks, right: axial load) with top legend, 3 feature markers & optional 3D peak inset."""
    if not panels:
        raise ValueError("panels must be non-empty")
    _configure_mpl()
    n = len(panels)
    fig, axes = plt.subplots(1, n, figsize=(5.3 * n, 5.4), dpi=dpi, facecolor="#FFFFFF")
    if n == 1:
        axes = [axes]

    legend_handles: list[Any] = []
    for ax, spec in zip(axes, panels):
        u = np.asarray(spec["disp_mm"], dtype=float)
        load = np.asarray(spec["load_kn"], dtype=float)
        ctot = np.asarray(spec["crack_total"], dtype=float)
        cpre = np.asarray(spec.get("crack_precipitated", ctot), dtype=float)
        cpro = np.asarray(spec.get("crack_proliferative", np.zeros_like(ctot)), dtype=float)

        h_tot, = ax.plot(u, ctot, color="#1d4ed8", lw=1.7, label="总裂纹")
        h_pre, = ax.plot(u, cpre, color="#dc2626", lw=1.5, label="沉淀型裂纹")
        h_pro, = ax.plot(u, cpro, color="#ea580c", lw=1.4, label="增生型裂纹")
        ax.set_xlabel("位移 / mm", fontsize=10.5)
        ax.set_ylabel("裂纹数量 / 个", fontsize=10.5)
        ax.set_ylim(0, max(float(ctot.max()) * 1.15, 10.0))

        ax_r = ax.twinx()
        h_ld, = ax_r.plot(u, load, color="#111827", lw=2.2, label="荷载")
        ax_r.set_ylabel("轴向荷载 / kN", fontsize=10.5)
        pk_i = int(np.argmax(load))
        pk_u, pk_l = float(u[pk_i]), float(load[pk_i])
        ax_r.set_ylim(0, max(pk_l * 1.18, 1.0))

        # 3 physical feature callouts
        init_idx = np.where(ctot >= 10)[0]
        if len(init_idx) > 0:
            ii = int(init_idx[0])
            ax_r.scatter([u[ii]], [load[ii]], color="#7e22ce", s=26, zorder=6)
            ax_r.axvline(u[ii], color="#7e22ce", ls="--", lw=0.8, alpha=0.6)
            ax_r.annotate("裂纹起裂点", xy=(u[ii], load[ii]), xytext=(u[ii] + 0.08 * u.max(), load[ii] * 0.82),
                          fontsize=8.5, bbox=dict(boxstyle="round,pad=0.2", fc="#f3e8ff", ec="none"),
                          arrowprops=dict(arrowstyle="-", color="#7e22ce", lw=0.8))

        ax_r.scatter([pk_u], [pk_l], color="#be185d", s=28, zorder=6)
        ax_r.axvline(pk_u, color="#be185d", ls="--", lw=0.8, alpha=0.6)
        ax_r.annotate("峰值处", xy=(pk_u, pk_l), xytext=(pk_u * 0.68, pk_l * 0.88),
                      fontsize=8.5, bbox=dict(boxstyle="round,pad=0.2", fc="#fce7f3", ec="none"),
                      arrowprops=dict(arrowstyle="-", color="#be185d", lw=0.8))

        post_idx = np.where((np.arange(len(load)) > pk_i) & (load <= 0.70 * pk_l))[0]
        if len(post_idx) > 0:
            pi = int(post_idx[0])
            ax_r.scatter([u[pi]], [load[pi]], color="#c2410c", s=26, zorder=6)
            ax_r.annotate("峰后 70%", xy=(u[pi], load[pi]), xytext=(pk_u * 0.65, load[pi] * 0.85),
                          fontsize=8.5, bbox=dict(boxstyle="round,pad=0.2", fc="#ffedd5", ec="none"),
                          arrowprops=dict(arrowstyle="-", color="#c2410c", lw=0.8))

        inset_p = spec.get("peak_inset_png")
        if inset_p and Path(inset_p).is_file():
            ins = ax.inset_axes([0.04, 0.56, 0.36, 0.38])
            ins.imshow(np.asarray(_trim_gui_frame(Path(inset_p))))
            ins.set_xticks([]); ins.set_yticks([])
            ins.set_xlabel("峰值处裂纹分布", fontsize=8.0, labelpad=2)

        ax.set_title(str(spec.get("title", "")), fontsize=11.0, fontweight="bold")
        if not legend_handles:
            legend_handles = [h_ld, h_tot, h_pre, h_pro]

    fig.legend(handles=legend_handles, loc="upper center", ncol=4, frameon=False, fontsize=10.0, bbox_to_anchor=(0.5, 0.99))
    fig.tight_layout(rect=[0, 0, 1, 0.92])
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=dpi, facecolor="#FFFFFF")
    plt.close(fig)
    return {"ok": True, "out_png": str(out_png), "bytes": out_png.stat().st_size, "panel_count": n}


def _draw_3d_rose_axis(ax: Any, normals: np.ndarray, forces: np.ndarray, norm: Normalize, cmap: Any) -> None:
    n_az, n_el = 18, 9
    az_e = np.linspace(-np.pi, np.pi, n_az + 1)
    el_e = np.linspace(-0.5 * np.pi, 0.5 * np.pi, n_el + 1)
    nn = np.vstack([normals, -normals])
    ff = np.concatenate([forces, forces])
    nrm = np.linalg.norm(nn, axis=1, keepdims=True)
    valid = (nrm[:, 0] > 1e-12) & (ff > 0)
    nn, ff = nn[valid] / nrm[valid], ff[valid]
    az = np.arctan2(nn[:, 1], nn[:, 0])
    el = np.arcsin(np.clip(nn[:, 2], -1.0, 1.0))

    polys, cols = [], []
    r_grid = np.zeros((n_el, n_az))
    for i in range(n_el):
        for j in range(n_az):
            m = (el >= el_e[i]) & (el < el_e[i + 1]) & (az >= az_e[j]) & (az < az_e[j + 1])
            if np.any(m):
                r_grid[i, j] = float(np.mean(ff[m]))
    r_max = max(float(r_grid.max()), 1e-9)
    for i in range(n_el):
        for j in range(n_az):
            val = r_grid[i, j]
            if val <= 0:
                continue
            r = 0.25 + 0.75 * (val / r_max)
            t0, t1, p0, p1 = az_e[j], az_e[j + 1], el_e[i], el_e[i + 1]
            pts = [
                (r * np.cos(p0) * np.cos(t0), r * np.cos(p0) * np.sin(t0), r * np.sin(p0)),
                (r * np.cos(p0) * np.cos(t1), r * np.cos(p0) * np.sin(t1), r * np.sin(p0)),
                (r * np.cos(p1) * np.cos(t1), r * np.cos(p1) * np.sin(t1), r * np.sin(p1)),
                (r * np.cos(p1) * np.cos(t0), r * np.cos(p1) * np.sin(t0), r * np.sin(p1)),
            ]
            polys.append(pts)
            cols.append(cmap(norm(val)))
    if polys:
        ax.add_collection3d(Poly3DCollection(polys, facecolors=cols, edgecolors="#1e293b", linewidths=0.18, alpha=0.95))
    ax.set_xlim(-1.05, 1.05); ax.set_ylim(-1.05, 1.05); ax.set_zlim(-1.05, 1.05)
    ax.set_box_aspect((1, 1, 1.25))
    ax.view_init(elev=14, azim=-72)
    ax.axis("off")


def render_multistage_3d_rose_strip(
    *,
    rows: list[dict[str, Any]],
    out_png: Path,
    dpi: int = 200,
) -> dict[str, Any]:
    """Render true Nx4 strip: col 1 = 3D force-chain network + thick platens, cols 2-4 = 3-stage 3D spherical roses (NO 2D polar)."""
    if not rows:
        raise ValueError("rows must be non-empty")
    _configure_mpl()
    n_rows = len(rows)
    fig = plt.figure(figsize=(15.2, 3.2 * n_rows), dpi=dpi, facecolor="#FFFFFF")
    cmap = plt.cm.cool
    col_titles = ["峰值接触力链网络", "峰值全接触", "峰值强接触", "峰后残余接触"]

    for r_i, row in enumerate(rows):
        pk_n = np.asarray(row["peak_normals"], dtype=float)
        pk_f = np.asarray(row["peak_forces"], dtype=float)
        end_n = np.asarray(row["end_normals"], dtype=float)
        end_f = np.asarray(row["end_forces"], dtype=float)
        xz = np.asarray(row["peak_xz"], dtype=float)

        vmax = max(float(np.percentile(pk_f, 99.0)) if len(pk_f) else 1.0, 1e-6)
        norm = Normalize(vmin=0.0, vmax=vmax)

        # Col 1: Force-chain network + platens
        ax0 = fig.add_subplot(n_rows, 4, r_i * 4 + 1)
        segs = np.stack([xz - 0.0007 * pk_n[:, [0, 2]], xz + 0.0007 * pk_n[:, [0, 2]]], axis=1)
        lc = LineCollection(segs, colors=plt.cm.Reds(norm(pk_f)), linewidths=0.35 + 1.4 * norm(pk_f), alpha=0.75)
        ax0.add_collection(lc)
        ax0.add_patch(Rectangle((-0.028, 0.0255), 0.056, 0.004, facecolor="#b91c1c", edgecolor="#1e293b", lw=0.6))
        ax0.add_patch(Rectangle((-0.028, -0.0295), 0.056, 0.004, facecolor="#1e3a3a", edgecolor="#1e293b", lw=0.6))
        ax0.set_xlim(-0.032, 0.032); ax0.set_ylim(-0.032, 0.032); ax0.set_aspect("equal"); ax0.axis("off")
        ax0.text(-0.036, 0.0, str(row.get("label", "")), ha="right", va="center", fontsize=11.0, fontweight="bold")
        if r_i == 0:
            ax0.set_title(col_titles[0], fontsize=11.0, fontweight="bold")

        # Cols 2-4: Three 3D spherical roses (all peak, strong peak, post-peak residual)
        med = float(np.median(pk_f)) if len(pk_f) else 0.0
        strong_m = pk_f >= med
        stages = [(pk_n, pk_f), (pk_n[strong_m], pk_f[strong_m]), (end_n, end_f)]
        for s_i, (sn, sf) in enumerate(stages):
            ax3 = fig.add_subplot(n_rows, 4, r_i * 4 + 2 + s_i, projection="3d")
            _draw_3d_rose_axis(ax3, sn, sf, norm, cmap)
            if r_i == 0:
                ax3.set_title(col_titles[s_i + 1], fontsize=11.0, fontweight="bold")

    fig.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=dpi, facecolor="#FFFFFF")
    plt.close(fig)
    return {"ok": True, "out_png": str(out_png), "bytes": out_png.stat().st_size, "rows": n_rows, "uses_3d_spherical_rose": True}
