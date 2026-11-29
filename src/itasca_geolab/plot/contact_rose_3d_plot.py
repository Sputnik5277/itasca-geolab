"""Fast Poly3DCollection 3D spherical contact-normal rose composite plotter (All vs Strong 25%)."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Sequence

from ..monitor.contact_rose_3d import analyze_contact_rose_3d


def build_contact_rose_3d_spec(
    contacts: Sequence[dict[str, Any]],
    *,
    case_label: str,
    n_u: int = 24,
    n_v: int = 12,
) -> dict[str, Any]:
    """Build pure-Python 3D spherical rose specification for one specimen snapshot."""
    net = analyze_contact_rose_3d(contacts, n_u=n_u, n_v=n_v)
    return {
        "case_label": case_label,
        "n_all": net["n_all"],
        "n_strong": net["n_strong"],
        "q75_fn_newton": net["q75_fn_newton"],
        "all_rose": net["all_rose"],
        "strong_rose": net["strong_rose"],
        "all_fabric": net["all_fabric"],
        "strong_fabric": net["strong_fabric"],
        "self_checks": net["self_checks"],
    }


def build_rose_3d_polygons(
    rose_3d: dict[str, Any],
    *,
    include_walls: bool = True,
) -> tuple[list[list[tuple[float, float, float]]], list[float]]:
    """Construct closed 3D spherical-petal polygons (outer cap + radial walls) for Poly3DCollection."""
    n_u = int(rose_3d["n_u"])
    n_v = int(rose_3d["n_v"])
    den = rose_3d["density"]
    du = 2.0 * math.pi / n_u
    dv = math.pi / n_v

    polys: list[list[tuple[float, float, float]]] = []
    vals: list[float] = []
    origin = (0.0, 0.0, 0.0)

    def _pt(r: float, u: float, v: float) -> tuple[float, float, float]:
        sv = math.sin(v)
        return (r * math.cos(u) * sv, r * math.sin(u) * sv, r * math.cos(v))

    for m in range(n_u):
        u0, u1 = m * du, (m + 1) * du
        for n in range(n_v):
            r = float(den[m][n])
            if r <= 1e-12:
                continue
            v0, v1 = n * dv, (n + 1) * dv
            p00 = _pt(r, u0, v0)
            p10 = _pt(r, u1, v0)
            p11 = _pt(r, u1, v1)
            p01 = _pt(r, u0, v1)
            if n == 0:
                polys.append([p00, p11, p01, p01])
            elif n == n_v - 1:
                polys.append([p00, p10, p11, p11])
            else:
                polys.append([p00, p10, p11, p01])
            vals.append(r)

            if include_walls:
                r_prev_u = float(den[(m - 1) % n_u][n])
                r_next_u = float(den[(m + 1) % n_u][n])
                r_prev_v = float(den[m][n - 1]) if n > 0 else 0.0
                r_next_v = float(den[m][n + 1]) if n < n_v - 1 else 0.0
                if r > r_prev_u + 1e-12:
                    polys.append([origin, p00, p01, p01])
                    vals.append(r)
                if r > r_next_u + 1e-12:
                    polys.append([origin, p10, p11, p11])
                    vals.append(r)
                if n > 0 and r > r_prev_v + 1e-12:
                    polys.append([origin, p00, p10, p10])
                    vals.append(r)
                if n < n_v - 1 and r > r_next_v + 1e-12:
                    polys.append([origin, p01, p11, p11])
                    vals.append(r)

    return polys, vals


def render_contact_rose_3d_suite(
    specs: Sequence[dict[str, Any]],
    out_png: str | Path,
    *,
    suptitle: str = "3D 球面接触法向分布玫瑰图（All vs Strong 前 25% 强力链）与 Kanatani 各向异性对比",
    elev: float = 20.0,
    azim: float = -55.0,
) -> dict[str, Any]:
    """Render 2400x1600 2-row 3D rose composite with per-row locked colorbars & zero axis clipping."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    n_cols = max(1, len(specs))
    fig = plt.figure(figsize=(12.0, 8.0), dpi=200)
    fig.suptitle(suptitle, fontsize=14.5, fontweight="bold", y=0.97)

    from matplotlib.colors import LinearSegmentedColormap
    _soft_wheat = LinearSegmentedColormap.from_list(
        "soft_wheat_all", ["#FAF6EE", "#EFE2C6", "#D9B98B", "#B88E5E", "#8F663F"]
    )
    _soft_terracotta = LinearSegmentedColormap.from_list(
        "soft_wheat_strong", ["#FBF4EA", "#F1D4B5", "#E2A97E", "#C97A57", "#9E4C3B"]
    )
    row_cfgs = [
        ("all_rose", "all_fabric", "All 全部接触", _soft_wheat, [0.895, 0.55, 0.018, 0.29]),
        ("strong_rose", "strong_fabric", "Strong 前25%强力链", _soft_terracotta, [0.895, 0.14, 0.018, 0.29]),
    ]

    for row_idx, (rk, fk, tag, cmap_obj, cax_rect) in enumerate(row_cfgs):
        cmap = plt.get_cmap(cmap_obj) if isinstance(cmap_obj, str) else cmap_obj
        row_max = max((sp[rk]["max_density"] for sp in specs), default=0.1)
        row_min = min((sp[rk]["min_density"] for sp in specs), default=0.0)
        if row_idx == 1:
            row_min = 0.0
        vmax = max(row_max, row_min + 1e-4)
        norm = plt.Normalize(vmin=row_min, vmax=vmax)

        for col_idx, sp in enumerate(specs):
            ax = fig.add_subplot(2, n_cols, row_idx * n_cols + col_idx + 1, projection="3d")
            rose = sp[rk]
            fab = sp[fk]
            polys, vals = build_rose_3d_polygons(rose, include_walls=True)
            fcols = [cmap(norm(v)) for v in vals]
            coll = Poly3DCollection(
                polys,
                facecolors=fcols,
                edgecolors=(0.35, 0.29, 0.24, 0.22),
                linewidths=0.18,
                alpha=0.92,
            )
            r_lim = max(rose["max_density"] * 1.04, 0.10)
            ax.set_autoscale_on(False)
            ax.add_collection3d(coll, autolim=False)
            ax_len = r_lim * 1.06
            ax.plot([-ax_len, ax_len], [0, 0], [0, 0], color="#455A64", linewidth=0.9, linestyle="--")
            ax.plot([0, 0], [-ax_len, ax_len], [0, 0], color="#455A64", linewidth=0.9, linestyle="--")
            ax.plot([0, 0], [0, 0], [-ax_len, ax_len], color="#B71C1C", linewidth=1.2, linestyle="-")
            ax.set_xlim(-r_lim, r_lim)
            ax.set_ylim(-r_lim, r_lim)
            ax.set_zlim(-r_lim, r_lim)
            ax.set_box_aspect((1.0, 1.0, 1.0), zoom=1.26)
            ax.text(ax_len * 1.08, 0, 0, "X", fontsize=8.5, fontweight="bold", color="#37474F")
            ax.text(0, ax_len * 1.08, 0, "Y", fontsize=8.5, fontweight="bold", color="#37474F")
            ax.text(0, 0, ax_len * 1.06, "Z", fontsize=9.0, fontweight="bold", color="#B71C1C")

            ax.view_init(elev=elev, azim=azim)
            ax.set_axis_off()
            line2 = f"N={fab['n_contacts']:,} | $a_c$={fab['anisotropy_ac']:.2f}"
            line3 = (
                f"$E_{{\\max}}$={rose['max_density']:.3f} $\\mathrm{{sr}}^{{-1}}$ | q75={sp['q75_fn_newton']:.0f} N"
                if row_idx == 1
                else f"$E_{{\\max}}$={rose['max_density']:.3f} $\\mathrm{{sr}}^{{-1}}$"
            )
            ax.set_title(f"{sp['case_label']} · {tag}\n{line2}\n{line3}", fontsize=9.0, fontweight="bold", pad=2)

        sm = plt.cm.ScalarMappable(cmap=cmap, norm=norm)
        sm.set_array([])
        cax = fig.add_axes(cax_rect)
        cb = fig.colorbar(sm, cax=cax)
        cb.set_label(
            r"Strong $E(\mathbf{n})\ (\mathrm{sr}^{-1})$" if row_idx == 1 else r"All $E(\mathbf{n})\ (\mathrm{sr}^{-1})$",
            fontsize=9.5,
        )
        cb.ax.tick_params(labelsize=8.5)

    leg_h = [
        Line2D([0], [0], color="#B71C1C", linewidth=1.6, label="红实线 Z：竖向主加载轴"),
        Line2D([0], [0], color="#455A64", linewidth=1.1, linestyle="--", label="灰虚线 X / Y：水平正交参考轴"),
        Line2D([0], [0], color="none", label=r"归一化：$\iint_{S^2} E(\mathbf{n})\,d\Omega = 1$（各向同性 $1/4\pi \approx 0.080\,\mathrm{sr}^{-1}$）"),
    ]
    fig.legend(handles=leg_h, loc="lower center", bbox_to_anchor=(0.45, 0.012), ncol=3, frameon=True, fontsize=8.8)
    fig.subplots_adjust(left=0.01, right=0.87, top=0.87, bottom=0.09, hspace=0.26, wspace=0.04)
    out_p = Path(out_png)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=200)
    plt.close(fig)
    return {"path": str(out_p), "size_bytes": out_p.stat().st_size, "n_cases": len(specs)}
