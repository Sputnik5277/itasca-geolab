"""Finalized 选配 7 WAVE-M1: 3xN warm sandstone/terracotta 3D contact roses + polar SFF."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from ..monitor.contact_rose_3d import analyze_contact_rose_3d
from ..monitor.sff_anisotropy import analyze_sff_and_coordination, load_contacts_sff_csv
from .contact_rose_3d_plot import build_rose_3d_polygons


def render_wavem1_3x5_from_extract(
    case_dir: Path,
    out_png: Path,
    *,
    conds: Sequence[tuple[str, Path, Mapping[str, Any]]],
    title: str = "",
    p_spec: Mapping[str, Any] | None = None,
) -> Path | None:
    """Render 3xN warm sandstone (All) + warm terracotta (Strong 25%) 3D roses + polar SFF."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.cm import ScalarMappable
    from matplotlib.colors import LinearSegmentedColormap, Normalize
    from matplotlib.lines import Line2D
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    _soft_wheat = LinearSegmentedColormap.from_list(
        "soft_wheat_all", ["#FAF6EE", "#EFE2C6", "#D9B98B", "#B88E5E", "#8F663F"]
    )
    _soft_terracotta = LinearSegmentedColormap.from_list(
        "soft_wheat_strong", ["#FBF4EA", "#F1D4B5", "#E2A97E", "#C97A57", "#9E4C3B"]
    )

    items: list[dict[str, Any]] = []
    for cid, sub, meta in conds:
        con_p = sub / "contacts.csv"
        if not con_p.is_file():
            continue
        cs = load_contacts_sff_csv(con_p)
        if len(cs) < 10:
            continue
        mp = sub / f"metrics_{cid}.json"
        m = json.loads(mp.read_text(encoding="utf-8")) if mp.is_file() else {}
        n_balls = int(m.get("n_balls", 11223) or 11223)
        w_pct = float(m.get("omega_pct", meta.get("omega_pct", 0.0)) or 0.0)
        rr = analyze_contact_rose_3d(cs, n_u=24, n_v=12)
        ss = analyze_sff_and_coordination(cs, n_balls=n_balls)
        polys_all, vals_all = build_rose_3d_polygons(rr["all_rose"], include_walls=True)
        polys_str, vals_str = build_rose_3d_polygons(rr["strong_rose"], include_walls=True)

        comp = [c for c in cs if c["fn"] > 0.0]
        thetas = np.array([math.atan2(c["nz"], c["nx"]) for c in comp])
        fns = np.array([c["fn"] for c in comp])
        fss = np.array([c["fs"] for c in comp])
        n_bins = 36
        edges = np.linspace(-np.pi, np.pi, n_bins + 1)
        centers = 0.5 * (edges[:-1] + edges[1:])
        fn_th, fs_th = np.zeros(n_bins), np.zeros(n_bins)
        for b in range(n_bins):
            msk = (thetas >= edges[b]) & (thetas < edges[b + 1])
            if msk.any():
                fn_th[b], fs_th[b] = fns[msk].mean(), fss[msk].mean()
        fn_sym = 0.5 * (fn_th + np.roll(fn_th, n_bins // 2))
        fs_sym = 0.5 * (fs_th + np.roll(fs_th, n_bins // 2))
        f0 = float(fns.mean()) if len(fns) else 1.0
        fn_norm = fn_sym / max(f0, 1e-12)
        fs_norm = fs_sym / max(f0, 1e-12)
        c2 = float(2.0 * np.mean((fn_norm - 1.0) * np.cos(2.0 * centers)))
        s2 = float(2.0 * np.mean((fn_norm - 1.0) * np.sin(2.0 * centers)))
        fn_fit = 1.0 + c2 * np.cos(2.0 * centers) + s2 * np.sin(2.0 * centers)

        items.append({
            "cid": cid, "w": w_pct, "rr": rr, "ss": ss,
            "polys_all": polys_all, "vals_all": vals_all,
            "polys_str": polys_str, "vals_str": vals_str,
            "centers": centers, "fn_norm": fn_norm, "fs_norm": fs_norm, "fn_fit": fn_fit,
        })

    if not items:
        return None
    n = len(items)
    all_min = min(it["rr"]["all_rose"]["min_density"] for it in items)
    all_max = max(it["rr"]["all_rose"]["max_density"] for it in items)
    str_max = max(it["rr"]["strong_rose"]["max_density"] for it in items)
    norm_all = Normalize(vmin=all_min, vmax=max(all_max, all_min + 1e-4))
    norm_str = Normalize(vmin=0.0, vmax=max(str_max, 1e-4))

    fig = plt.figure(figsize=(max(16.0, 4.3 * n + 1.5), 16.0), dpi=180, facecolor="#FFFFFF")
    fig.suptitle(title or f"选配 7 · Wave M1：{case_dir.name} 3×{n} 接触 3D 玫瑰图（All vs Strong）× SFF 极坐标", fontsize=17.5, fontweight="bold", color="#0f172a", y=0.968)
    gs = fig.add_gridspec(3, n + 1, width_ratios=[1] * n + [0.15], height_ratios=[1.0, 1.05, 1.02], left=0.055, right=0.955, top=0.905, bottom=0.145, hspace=0.30, wspace=0.28)

    def _rose_panel(ax: Any, rose: Mapping[str, Any], polys: Any, vals: Any, cmap: Any, norm: Any, tit: str) -> None:
        ax.set_facecolor("#FFFFFF")
        coll = Poly3DCollection(polys, facecolors=[cmap(norm(v)) for v in vals], edgecolors=(0.35, 0.29, 0.24, 0.22), linewidths=0.18, alpha=0.92)
        r_lim = max(float(rose["max_density"]) * 1.04, 0.10)
        ax.set_autoscale_on(False); ax.add_collection3d(coll, autolim=False)
        ax_len = r_lim * 1.06
        ax.plot([-ax_len, ax_len], [0, 0], [0, 0], color="#455A64", lw=0.9, ls="--")
        ax.plot([0, 0], [-ax_len, ax_len], [0, 0], color="#455A64", lw=0.9, ls="--")
        ax.plot([0, 0], [0, 0], [-ax_len, ax_len], color="#B71C1C", lw=1.2, ls="-")
        ax.set_xlim(-r_lim, r_lim); ax.set_ylim(-r_lim, r_lim); ax.set_zlim(-r_lim, r_lim)
        ax.set_box_aspect((1.0, 1.0, 1.0), zoom=1.22)
        ax.text(ax_len * 1.08, 0, 0, "X", fontsize=8.2, fontweight="bold", color="#37474F")
        ax.text(0, ax_len * 1.08, 0, "Y", fontsize=8.2, fontweight="bold", color="#37474F")
        ax.text(0, 0, ax_len * 1.06, "Z", fontsize=8.8, fontweight="bold", color="#B71C1C")
        ax.view_init(elev=20.0, azim=-55.0); ax.set_axis_off()
        ax.set_title(tit, fontsize=8.9, fontweight="bold", color="#1e293b", pad=3)

    sr_u = r"$\mathrm{sr}^{-1}$"
    for j, it in enumerate(items):
        rr, ss = it["rr"], it["ss"]
        sff, coo = ss["sff"], ss["coordination"]
        _rose_panel(fig.add_subplot(gs[0, j], projection="3d"), rr["all_rose"], it["polys_all"], it["vals_all"], _soft_wheat, norm_all,
                    f"{it['cid']} (w={it['w']:.2f}%) · All\nN={rr['all_fabric']['n_contacts']:,} | $a_c$={rr['all_fabric']['anisotropy_ac']:.3f} | $E_{{\\max}}$={rr['all_rose']['max_density']:.3f} {sr_u}")
        _rose_panel(fig.add_subplot(gs[1, j], projection="3d"), rr["strong_rose"], it["polys_str"], it["vals_str"], _soft_terracotta, norm_str,
                    f"{it['cid']} (w={it['w']:.2f}%) · Strong 25%\nN={rr['strong_fabric']['n_contacts']:,} | $a_c$={rr['strong_fabric']['anisotropy_ac']:.3f} | Q75={rr['q75_fn_newton']:.2f} N")
        ax2 = fig.add_subplot(gs[2, j], projection="polar")
        th = np.append(it["centers"], it["centers"][0])
        fn_p = np.append(it["fn_norm"], it["fn_norm"][0])
        fs_p = np.append(it["fs_norm"], it["fs_norm"][0])
        fit_p = np.append(it["fn_fit"], it["fn_fit"][0])
        ax2.fill(th, fn_p, color="#E2A97E", alpha=0.40)
        ax2.plot(th, fn_p, color="#9E4C3B", lw=1.9)
        ax2.plot(th, fit_p, "--", color="#1E3A5F", lw=1.4)
        ax2.plot(th, fs_p, color="#2A6F68", lw=1.5)
        ax2.set_theta_zero_location("E"); ax2.set_ylim(0, max(3.3, float(fn_p.max()) * 1.15)); ax2.tick_params(labelsize=7.4)
        ax2.set_title(f"$a_n$={sff['a_n']:.3f} | $a_t$={sff['a_t']:.3f} | $\\eta_{{\\mathrm{{SFF}}}}$={sff['eta_sff']:.3f}\n$C_n$={coo['c_n']:.2f} | S={coo['slip_ratio_pct']:.2f}%", fontsize=8.8, fontweight="bold", pad=9)

    fig.colorbar(ScalarMappable(norm=norm_all, cmap=_soft_wheat), cax=fig.add_subplot(gs[0, n])).set_label(r"All $E(\mathbf{n})\ (\mathrm{sr}^{-1})$", fontsize=8.8)
    fig.colorbar(ScalarMappable(norm=norm_str, cmap=_soft_terracotta), cax=fig.add_subplot(gs[1, n])).set_label(r"Strong $E(\mathbf{n})\ (\mathrm{sr}^{-1})$", fontsize=8.8)
    fig.add_subplot(gs[2, n]).axis("off")

    ac0, ac1 = items[0]["rr"]["strong_fabric"]["anisotropy_ac"], items[-1]["rr"]["strong_fabric"]["anisotropy_ac"]
    s0, s1 = items[0]["ss"]["coordination"]["slip_ratio_pct"], items[-1]["ss"]["coordination"]["slip_ratio_pct"]
    fig.legend(
        handles=[
            Line2D([0], [0], color="#B71C1C", lw=1.6, label="红实线 Z：主加载轴"),
            Line2D([0], [0], color="#455A64", lw=1.1, ls="--", label="灰虚线 X/Y：水平轴"),
            Line2D([0], [0], color="#9E4C3B", lw=2.0, label=r"SFF $F_n(\theta)/F_0$"),
            Line2D([0], [0], color="#1E3A5F", lw=1.4, ls="--", label="2阶谐波拟合"),
            Line2D([0], [0], color="#2A6F68", lw=1.6, label=r"SFF $F_s(\theta)/F_0$"),
        ],
        loc="lower center", bbox_to_anchor=(0.5, 0.102), ncol=5, frameon=True, facecolor="#faf6ee", edgecolor="#d9b98b", fontsize=8.6,
    )
    fig.text(
        0.5, 0.048,
        f"【细观组构机制解读】① 全体接触接近各向同性（几何堆积均匀）；② 前25%强力链沿加载轴 Z 集中成柱，"
        f"随工况由 {items[0]['cid']}→{items[-1]['cid']} 强链各向异性 a_c(strong): {ac0:.3f}→{ac1:.3f}；"
        f"③ 接触滑移率 S: {s0:.2f}%→{s1:.2f}%，定量印证水致弱化对主承力骨架的分散作用。",
        ha="center", va="center", fontsize=9.0, color="#1e293b",
        bbox=dict(boxstyle="round,pad=0.45", facecolor="#f8fafc", edgecolor="#cbd5e1"),
    )
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=180, facecolor="#FFFFFF")
    plt.close(fig)
    return out_png
