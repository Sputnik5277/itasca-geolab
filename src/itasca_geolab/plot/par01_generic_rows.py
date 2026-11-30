"""Generic multi-paper 1:1 PAR-01 parity board renderer (supports Zhu2025 Fig.3/12/13/15/16 etc.)."""
from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import numpy as np

from .extract_compat import load_load_energy_channels


def _crop_strip(ax: Any, paths: Sequence[Path | None], labels: Sequence[str], fallback_title: str, fallback_lines: Sequence[str], title: str) -> None:
    valid = [(p, lbl) for p, lbl in zip(paths, labels) if p is not None and p.is_file()]
    if not valid:
        ax.set_facecolor("#f8fafc"); ax.set_xticks([]); ax.set_yticks([])
        ax.text(0.5, 0.62, fallback_title, transform=ax.transAxes, ha="center", va="center", fontsize=10.5, fontweight="bold", color="#1e3a8a")
        ax.text(0.5, 0.34, "\n".join(fallback_lines), transform=ax.transAxes, ha="center", va="center", fontsize=8.8, color="#334155")
        ax.set_title(title, fontsize=10.8, fontweight="bold", color="#0f172a", pad=6)
        return
    from PIL import Image

    imgs = [Image.open(p).convert("RGB") for p, _ in valid]
    if len(imgs) == 1:
        ax.imshow(np.asarray(imgs[0]))
    else:
        th = max(im.height for im in imgs)
        gap = 12
        resized = [im.resize((max(1, int(im.width * th / max(im.height, 1))), th)) for im in imgs]
        canvas = Image.new("RGB", (sum(im.width for im in resized) + gap * (len(resized) - 1), th), (255, 255, 255))
        x = 0
        for im in resized:
            canvas.paste(im, (x, 0))
            x += im.width + gap
        ax.imshow(np.asarray(canvas))
    ax.set_xticks([]); ax.set_yticks([])
    ax.set_title(title, fontsize=10.8, fontweight="bold", color="#0f172a", pad=6)


def _polar_contact_bins(sub: Path, n_bins: int = 36) -> tuple[np.ndarray, np.ndarray] | None:
    cp = sub / "contacts.csv"
    if not cp.is_file():
        return None
    sums = np.zeros(n_bins, dtype=float)
    cnts = np.zeros(n_bins, dtype=float)
    with cp.open("r", encoding="utf-8", errors="ignore") as fh:
        for r in csv.DictReader(fh):
            try:
                fn = abs(float(r.get("fn", 0.0)))
                if fn <= 0.0:
                    continue
                ang = math.atan2(float(r["nz"]), float(r["nx"])) % math.pi
                b = min(n_bins // 2 - 1, int(ang / math.pi * (n_bins // 2)))
                for idx in (b, b + n_bins // 2):
                    sums[idx] += fn
                    cnts[idx] += 1.0
            except (KeyError, TypeError, ValueError):
                continue
    if float(cnts.sum()) <= 0.0:
        return None
    means = np.divide(sums, np.maximum(cnts, 1.0))
    thetas = np.linspace(0.0, 2.0 * math.pi, n_bins, endpoint=False) + math.pi / n_bins
    return np.append(thetas, thetas[0]), np.append(means, means[0])


def render_generic_par01_board(
    case_dir: Path,
    out_png: Path,
    *,
    items: Sequence[dict[str, Any]],
    conds: Sequence[tuple[str, Path, Mapping[str, Any]]],
    crops: Mapping[str, Path],
    title: str,
    col1_fn: Callable[[Any, Path | None, str, Sequence[str], str], None],
) -> Path:
    """Render dynamic multi-row 1:1 parity board aligned to actual available crops and channels."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    cond_map = {cid: sub for cid, sub, _ in conds}
    le_map = {d["cid"]: load_load_energy_channels(cond_map[d["cid"]]) for d in items if d["cid"] in cond_map}
    has_le = any(v is not None for v in le_map.values())
    has_eb = any(v is not None and float(v["ebond_j"].max()) > 0.0 for v in le_map.values())
    rose_map = {d["cid"]: _polar_contact_bins(cond_map[d["cid"]]) for d in items if d["cid"] in cond_map}
    has_rose = any(v is not None for v in rose_map.values())

    row_keys: list[str] = ["fig3_strength", "decay_err"]
    if any(d["p90_x"] > 0 for d in items) or "fig12" in crops:
        row_keys.append("fig12")
    if has_le:
        row_keys.append("fig13")
    if has_eb:
        row_keys.append("fig15")
    if has_rose:
        row_keys.append("fig16")

    nrows = len(row_keys)
    fig = plt.figure(figsize=(21.5, 5.0 * nrows + 2.5), dpi=165, facecolor="#FFFFFF")
    fig.suptitle(title or f"图 3 · PAR-01（动态 {nrows} 行 1:1 版）：{case_dir.name} 全量可复现对标看板", fontsize=18.5, fontweight="bold", color="#0f172a", y=0.985)
    gs = fig.add_gridspec(nrows, 3, left=0.07, right=0.97, top=0.935, bottom=0.055, hspace=0.36, wspace=0.25, width_ratios=[1.02, 1.06, 0.98])

    pal = ["#111827", "#dc2626", "#2563eb", "#c026d3", "#15803d", "#d97706"]
    x_i = np.arange(len(items)); bw = 0.36
    ws = [d["w"] for d in items]; sim_v = [d["sig_pk"] for d in items]; exp_v = [d["exp_pk"] for d in items]

    for r_idx, rk in enumerate(row_keys):
        if rk == "fig3_strength":
            _crop_strip(
                fig.add_subplot(gs[r_idx, 0]),
                [crops.get("fig3a") or crops.get("fig3"), crops.get("fig3b"), crops.get("fig3c")],
                ["Dry", "Nat", "Sat"],
                "参考基准 · 峰值与断口",
                [f"实验均值: {exp_v[0]:.2f} → {exp_v[-1]:.2f} MPa"],
                "Row 1 · Fig. 3 实验断口照" if any(k in crops for k in ("fig3a", "fig3b", "fig3c", "fig3")) else "Row 1 · 宏观峰值基准",
            )
            ax2 = fig.add_subplot(gs[r_idx, 1])
            for j, d in enumerate(items):
                ax2.plot(d["eps"], d["sig"], color=pal[j % len(pal)], lw=2.1, label=f"{d['cid']} (w={d['w']:.2f}%, {d['sig_pk']:.3f} MPa)")
            ax2.set_title("本机复现：抗拉应力-应变曲线", fontsize=10.8, fontweight="bold"); ax2.set_xlabel("轴向闭合应变 (%)"); ax2.set_ylabel("抗拉应力 σ_t (MPa)")
            ax2.grid(True, ls="--", alpha=0.35); ax2.legend(loc="upper left", fontsize=8.0)
            ax3 = fig.add_subplot(gs[r_idx, 2])
            ax3.bar(x_i - bw / 2, exp_v, width=bw, color="#94a3b8", label="实验均值"); ax3.bar(x_i + bw / 2, sim_v, width=bw, color="#2563eb", label="PFC3D 实测")
            ax3.set_xticks(x_i); ax3.set_xticklabels([d["cid"] for d in items]); ax3.set_ylabel("σ_t (MPa)"); ax3.set_title("定量对比：峰强幅值对撞", fontsize=10.8, fontweight="bold"); ax3.legend(fontsize=8.0)

        elif rk == "decay_err":
            col1_fn(fig.add_subplot(gs[r_idx, 0]), None, "参考基准 · 含水弱化靶标", [f"含水率: {ws[0]:.2f}% → {ws[-1]:.2f}%", f"实验 σ_t: {exp_v[0]:.2f} → {exp_v[-1]:.2f} MPa", f"复现 σ_t: {sim_v[0]:.3f} → {sim_v[-1]:.3f} MPa"], "Row 2 · 含水弱化定量基准（纯数据）")
            ax2 = fig.add_subplot(gs[r_idx, 1])
            ax2.plot(ws, sim_v, "o-", color="#dc2626", lw=2.1, label="PFC3D 复现")
            ax2.scatter(ws, exp_v, marker="s", s=55, facecolor="none", edgecolor="#0f172a", label="实验均值")
            ax2.set_title("本机复现：σ_t 随含水率演化", fontsize=10.8, fontweight="bold"); ax2.set_xlabel("含水率 w (%)"); ax2.set_ylabel("σ_t (MPa)"); ax2.grid(True, ls="--", alpha=0.35); ax2.legend(fontsize=8.0)
            ax3 = fig.add_subplot(gs[r_idx, 2])
            errs = [abs(d["err_pct"]) for d in items]
            ax3.axhspan(0, 20, color="#fef9c3", alpha=0.55, label="帕累托容差 (≤20%)")
            ax3.plot(x_i, errs, "o-", color="#7c2d12", lw=2.1)
            ax3.set_xticks(x_i); ax3.set_xticklabels([d["cid"] for d in items]); ax3.set_ylim(0, max(25.0, max(errs) * 1.25))
            ax3.set_title(f"误差判定：全组 ≤ {max(errs):.1f}% (均值 {np.mean(errs):.1f}%)", fontsize=10.8, fontweight="bold"); ax3.set_ylabel("相对偏差 (%)"); ax3.grid(True, ls="--", alpha=0.3)

        elif rk == "fig12":
            col1_fn(fig.add_subplot(gs[r_idx, 0]), crops.get("fig12"), "参考基准 · 三态裂纹带", ["中心主裂纹带扩展分布"], "Row 3 · Fig. 12 原文裂纹带")
            ax2 = fig.add_subplot(gs[r_idx, 1])
            ax2.plot(ws, [d["p90_x"] for d in items], "o-", color="#b45309", lw=2.1, label="断裂带半宽 P90|x| (mm)")
            ax2.set_title("本机复现：断裂带半宽演化", fontsize=10.8, fontweight="bold"); ax2.set_xlabel("含水率 w (%)"); ax2.set_ylabel("P90|x| (mm)"); ax2.grid(True, ls="--", alpha=0.35); ax2.legend(fontsize=8.0)
            ax3 = fig.add_subplot(gs[r_idx, 2])
            ax3.bar(x_i, [d["lat_pct"] for d in items], width=0.5, color="#d97706", alpha=0.85)
            ax3.set_xticks(x_i); ax3.set_xticklabels([d["cid"] for d in items]); ax3.set_ylabel("占比 (%)"); ax3.set_title("定量对比：大偏转裂纹占比 |x|>8mm", fontsize=10.8, fontweight="bold")

        elif rk == "fig13":
            _crop_strip(fig.add_subplot(gs[r_idx, 0]), [crops.get("fig13a") or crops.get("fig13"), crops.get("fig13b"), crops.get("fig13c")], ["Dry", "Nat", "Sat"], "参考基准 · 荷载-裂纹演化", ["峰前起裂 → 峰后急剧增殖"], "Row 4 · Fig. 13 原文荷载-裂纹曲线")
            gs_sub = gs[r_idx, 1].subgridspec(len(items), 1, hspace=0.45)
            for si, d in enumerate(items):
                axs = fig.add_subplot(gs_sub[si, 0])
                le = le_map.get(d["cid"])
                if le is not None:
                    axs.plot(le["disp_mm"], le["load_kn"], color="#111827", lw=1.7, label="荷载(kN)")
                    axr = axs.twinx()
                    axr.plot(le["disp_mm"], le["cracks"], color="#2563eb", lw=1.3, label="总裂纹")
                    axr.plot(le["disp_mm"], le["precip_cracks"], color="#dc2626", lw=1.1, ls="--", label="沉淀")
                    axr.plot(le["disp_mm"], le["growth_cracks"], color="#d97706", lw=1.1, ls=":", label="增生")
                axs.set_title(f"{d['cid']} (总裂纹={int(le['cracks'][-1]) if le is not None else 0:,})", fontsize=9.0, fontweight="bold")
                if si == 0:
                    axs.legend(loc="upper left", fontsize=7.0)
            ax3 = fig.add_subplot(gs[r_idx, 2])
            pr_v = [float(le_map[d["cid"]]["precip_cracks"][-1]) if le_map.get(d["cid"]) is not None else 0.0 for d in items]
            gr_v = [float(le_map[d["cid"]]["growth_cracks"][-1]) if le_map.get(d["cid"]) is not None else 0.0 for d in items]
            ax3.bar(x_i, pr_v, width=0.5, color="#dc2626", alpha=0.85, label="沉淀型裂纹"); ax3.bar(x_i, gr_v, bottom=pr_v, width=0.5, color="#d97706", alpha=0.85, label="增生型裂纹")
            ax3.set_xticks(x_i); ax3.set_xticklabels([d["cid"] for d in items]); ax3.set_ylabel("裂纹数量"); ax3.set_title("定量对比：沉淀/增生裂纹构成", fontsize=10.8, fontweight="bold"); ax3.legend(fontsize=8.0)

        elif rk == "fig15":
            col1_fn(fig.add_subplot(gs[r_idx, 0]), crops.get("fig15"), "参考基准 · 胶结能演化", ["随含水率升高峰值胶结能衰减"], "Row 5 · Fig. 15 原文胶结能演化")
            ax2 = fig.add_subplot(gs[r_idx, 1])
            pk_eb = []
            for j, d in enumerate(items):
                le = le_map.get(d["cid"])
                if le is not None:
                    ax2.plot(le["disp_mm"], le["ebond_j"], color=pal[j % len(pal)], lw=2.0, label=f"{d['cid']} (峰值 {float(le['ebond_j'].max()):.2f} J)")
                    pk_eb.append(float(le["ebond_j"].max()))
                else:
                    pk_eb.append(0.0)
            ax2.set_title("本机复现：平行胶结能 E_bond 演化", fontsize=10.8, fontweight="bold"); ax2.set_xlabel("闭合位移 (mm)"); ax2.set_ylabel("胶结能 E_bond (J)"); ax2.grid(True, ls="--", alpha=0.35); ax2.legend(fontsize=8.0)
            ax3 = fig.add_subplot(gs[r_idx, 2])
            ax3.bar(x_i, pk_eb, width=0.5, color="#0d9488", alpha=0.85); ax3.set_xticks(x_i); ax3.set_xticklabels([d["cid"] for d in items])
            ax3.set_ylabel("峰值 E_bond (J)"); ax3.set_title("定量对比：峰值胶结能衰减", fontsize=10.8, fontweight="bold")

        elif rk == "fig16":
            col1_fn(fig.add_subplot(gs[r_idx, 0]), crops.get("fig16"), "参考基准 · 接触力玫瑰图", ["x-z 平面法向接触力各向异性"], "Row 6 · Fig. 16 原文接触力分布")
            ax2 = fig.add_subplot(gs[r_idx, 1], projection="polar")
            pk_fn = []
            for j, d in enumerate(items):
                rb = rose_map.get(d["cid"])
                if rb is not None:
                    ax2.plot(rb[0], rb[1], color=pal[j % len(pal)], lw=1.9, label=f"{d['cid']} (max={float(rb[1].max()):.2f} N)")
                    pk_fn.append(float(rb[1].max()))
                else:
                    pk_fn.append(0.0)
            ax2.set_title("本机复现：法向接触力玫瑰图 (N)", fontsize=10.8, fontweight="bold", pad=12); ax2.legend(loc="upper right", bbox_to_anchor=(1.28, 1.12), fontsize=7.5)
            ax3 = fig.add_subplot(gs[r_idx, 2])
            ax3.bar(x_i, pk_fn, width=0.5, color="#6366f1", alpha=0.85); ax3.set_xticks(x_i); ax3.set_xticklabels([d["cid"] for d in items])
            ax3.set_ylabel("最大分箱均值 F_n (N)"); ax3.set_title("定量对比：各态最大分箱接触力", fontsize=10.8, fontweight="bold")

    fig.text(0.5, 0.015, "注脚：严禁错位借图与哑铃打分；每行左列原文原图/纯数据卡、中列复现、右列定量对比 1:1 严格对齐。", ha="center", va="center", fontsize=9.2, color="#475569")
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=165, facecolor="#FFFFFF")
    plt.close(fig)
    return out_png
