"""3D specimen shell & loading-direction arrow helpers for uniaxial cylinder and upright Brazilian disc."""
from __future__ import annotations

import math
from typing import Any

import numpy as np


def configure_3d_panes(ax: Any) -> None:
    """Apply clean publication-grade translucent pane & grid styling to a 3D Matplotlib Axes."""
    for axis in (ax.xaxis, ax.yaxis, ax.zaxis):
        axis.pane.fill = True
        axis.pane.set_facecolor((0.99, 0.99, 1.0, 1.0))
        axis.pane.set_edgecolor((0.82, 0.84, 0.88, 1.0))
        axis._axinfo["grid"]["color"] = (0.88, 0.90, 0.93, 0.55)
        axis._axinfo["grid"]["linewidth"] = 0.45


def draw_uniaxial_shell_and_arrows(
    ax: Any,
    *,
    radius_mm: float,
    height_mm: float,
    show_load_arrows: bool = True,
    compact: bool = False,
) -> tuple[float, float, float]:
    """Draw upright uniaxial compression cylinder (Z-axis) with optional axial P arrows."""
    d_mm = 2.0 * radius_mm
    z_pad = 0.16 * height_mm if show_load_arrows else 0.0
    ax.set_xlim(0.0, d_mm)
    ax.set_ylim(0.0, d_mm)
    ax.set_zlim(-z_pad, height_mm + z_pad)
    ax.set_box_aspect((1.0, 1.0, (height_mm + 2.0 * z_pad) / max(d_mm, 1e-6)))

    th = np.linspace(0.0, 2.0 * math.pi, 72)
    th_g, zz_g = np.meshgrid(th, [0.0, height_mm])
    ax.plot_surface(
        radius_mm + radius_mm * np.cos(th_g),
        radius_mm + radius_mm * np.sin(th_g),
        zz_g,
        color=(0.62, 0.55, 0.95),
        alpha=0.13,
        edgecolor="none",
        shade=False,
    )
    ax.plot(radius_mm + radius_mm * np.cos(th), radius_mm + radius_mm * np.sin(th), np.zeros_like(th),
            color=(0.48, 0.43, 0.78), lw=0.75, alpha=0.55)
    ax.plot(radius_mm + radius_mm * np.cos(th), radius_mm + radius_mm * np.sin(th), np.full_like(th, height_mm),
            color=(0.48, 0.43, 0.78), lw=0.75, alpha=0.55)

    if show_load_arrows:
        alen = 0.13 * height_mm
        ax.quiver(radius_mm, radius_mm, height_mm + alen, 0.0, 0.0, -alen * 0.92,
                  color="#DC2626", linewidth=2.2 if not compact else 1.8, arrow_length_ratio=0.38)
        ax.quiver(radius_mm, radius_mm, -alen, 0.0, 0.0, alen * 0.92,
                  color="#DC2626", linewidth=2.2 if not compact else 1.8, arrow_length_ratio=0.38)
        lbl = "P" if compact else "轴压 P"
        ax.text(radius_mm + 0.16 * d_mm, radius_mm, height_mm + 0.65 * alen, lbl,
                color="#B91C1C", fontsize=7.8 if compact else 9.0, fontweight="bold", ha="left", va="center")
        ax.text(radius_mm + 0.16 * d_mm, radius_mm, -0.65 * alen, lbl,
                color="#B91C1C", fontsize=7.8 if compact else 9.0, fontweight="bold", ha="left", va="center")

    ax.set_xticks([0.0, radius_mm, d_mm])
    ax.set_yticks([0.0, radius_mm, d_mm])
    ax.set_zticks([0.0, 0.5 * height_mm, height_mm])
    return d_mm, d_mm, height_mm


def draw_brazilian_disc_shell_and_arrows(
    ax: Any,
    *,
    radius_mm: float,
    thickness_mm: float,
    show_load_arrows: bool = True,
    compact: bool = False,
) -> tuple[float, float, float]:
    """Draw UPRIGHT Brazilian disc (X-Z circular face D=2R, Y thickness t) with top/bottom radial line-load arrows."""
    d_mm = 2.0 * radius_mm
    z_pad = 0.24 * d_mm if show_load_arrows else 0.04 * d_mm
    ax.set_xlim(0.0, d_mm)
    ax.set_ylim(0.0, thickness_mm)
    ax.set_zlim(-z_pad, d_mm + z_pad)
    ax.set_box_aspect((d_mm, thickness_mm, d_mm + 2.0 * z_pad))

    th = np.linspace(0.0, 2.0 * math.pi, 80)
    th_g, yy_g = np.meshgrid(th, [0.0, thickness_mm])
    # Upright cylinder axis along Y: circle in X-Z plane centered at (R, R)
    ax.plot_surface(
        radius_mm + radius_mm * np.cos(th_g),
        yy_g,
        radius_mm + radius_mm * np.sin(th_g),
        color=(0.62, 0.55, 0.95),
        alpha=0.14,
        edgecolor="none",
        shade=False,
    )
    # Front (y=0) and back (y=thickness) circular rims
    cx = radius_mm + radius_mm * np.cos(th)
    cz = radius_mm + radius_mm * np.sin(th)
    ax.plot(cx, np.zeros_like(th), cz, color=(0.44, 0.39, 0.76), lw=1.05, alpha=0.72)
    ax.plot(cx, np.full_like(th, thickness_mm), cz, color=(0.44, 0.39, 0.76), lw=0.85, alpha=0.55)

    # Rigid top & bottom line-loading platens (along Y thickness at X=R, Z=d_mm and Z=0)
    ax.plot([radius_mm, radius_mm], [0.0, thickness_mm], [d_mm, d_mm], color="#1E293B", lw=3.0 if not compact else 2.4, zorder=8)
    ax.plot([radius_mm, radius_mm], [0.0, thickness_mm], [0.0, 0.0], color="#1E293B", lw=3.0 if not compact else 2.4, zorder=8)

    if show_load_arrows:
        alen = 0.20 * d_mm
        ym = 0.5 * thickness_mm
        lw_a = 2.4 if not compact else 1.9
        ax.quiver(radius_mm, ym, d_mm + alen, 0.0, 0.0, -alen * 0.92,
                  color="#DC2626", linewidth=lw_a, arrow_length_ratio=0.40)
        ax.quiver(radius_mm, ym, -alen, 0.0, 0.0, alen * 0.92,
                  color="#DC2626", linewidth=lw_a, arrow_length_ratio=0.40)
        lbl = "P" if compact else "径向线压 P"
        fs = 8.0 if compact else 9.5
        ax.text(radius_mm + 0.12 * d_mm, ym, d_mm + 0.60 * alen, lbl,
                color="#B91C1C", fontsize=fs, fontweight="bold", ha="left", va="center")
        ax.text(radius_mm + 0.12 * d_mm, ym, -0.60 * alen, lbl,
                color="#B91C1C", fontsize=fs, fontweight="bold", ha="left", va="center")

    ax.set_xticks([0.0, radius_mm, d_mm])
    ax.set_yticks([0.0, thickness_mm])
    ax.set_zticks([0.0, radius_mm, d_mm])
    return d_mm, thickness_mm, d_mm
