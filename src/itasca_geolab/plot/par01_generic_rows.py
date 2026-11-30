"""Generic multi-paper 1:1 PAR-01 parity board renderer (zero Han2022 coal cleat leakage)."""
from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import numpy as np

from .extract_compat import load_load_energy_channels


def _crop_strip(
    ax: Any,
    paths: Sequence[Path | None],
    fallback_title: str,
    fallback_lines: Sequence[str],
    title: str,
) -> None:
    valid = [p for p in paths if p is not None and p.is_file()]
    if not valid:
        ax.set_facecolor("#f8fafc"); ax.set_xticks([]); ax.set_yticks([])
        ax.text(0.5, 0.62, fallback_title, transform=ax.transAxes, ha="center", va="center", fontsize=10.5, fontweight="bold", color="#1e3a8a")
        ax.text(0.5, 0.34, "\n".join(fallback_lines), transform=ax.transAxes, ha="center", va="center", fontsize=8.8, color="#334155")
        ax.set_title(title, fontsize=10.8, fontweight="bold", color="#0f172a", pad=6)
        return
    from PIL import Image

    imgs = [Image.open(p).convert("RGB") for p in valid]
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
    """Render dynamic multi-row 1:1 parity board aligned strictly to case-native crops and extract channels."""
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
    pdir = case_dir / "outputs" / "plots"
    frac_imgs = [p for p in sorted((pdir / "gui_cells").glob("*cracks_frameless.png")) if p.is_file()] if (pdir / "gui_cells").is_dir() else []
    wave_img = next((p for p in (pdir / "OPT-WAVE-M1.png", pdir / "V3-WAVEM1.png") if p.is_file()), None)
    has_rose = any(v is not None for v in rose_map.values())

    row_keys: list[str] = ["strength_curve", "decay_err"]
    if any(d["p90_x"] > 0 for d in items) or "fig12" in crops:
        row_keys.append("fracture_band")
    if has_le:
        row_keys.append("load_crack")
    if has_eb:
        row_keys.append("bond_energy")
    if has_rose:
        row_keys.append("contact_rose")

    nrows = len(row_keys)
    fig = plt.figure(figsize=(21.5, 5.0 * nrows + 2.5), dpi=165, facecolor="#FFFFFF")
    fig.suptitle(title or f"图 3 · PAR-01（通用多论文动态 {nrows} 行 1:1 版）：{case_dir.name}", fontsize=18.0, fontweight="bold", color="#0f172a", y=0.985)
    gs = fig.add_gridspec(nrows, 3, left=0.07, right=0.97, top=0.935, bottom=0.055, hspace=0.33, wspace=0.23, width_ratios=[1.0, 1.06, 1.0])

    pal = ["#111827", "#dc2626", "#2563eb", "#0d9488", "#d97706", "#7c3aed"]
    x_i = np.arange(len(items)); bw = 0.36
    ws = [d["w"] for d in items]; sim_v = [d["sig_pk"] for d in items]; exp_v = [d["exp_pk"] for d in items]

    for r_idx, rk in enumerate(row_keys):
        if rk == "strength_curve":
            c1 = crops.get("fig3a") or crops.get("fig3") or crops.get("fig8") or crops.get("fig9")
            _crop_strip(fig.add_subplot(gs[r_idx, 0]), [c1], "论文宏观基准", [f"试验峰值: {exp_v[0]:.2f} → {exp_v[-1]:.2f} MPa"], f"Row {r_idx+1} · 论文基准模型/宏观参考")
            ax2 = fig.add_subplot(gs[r_idx, 1])
            for j, d in enumerate(items):
                ax2.plot(d["eps"], d["sig"], color=pal[j % len(pal)], lw=2.1, label=f"{d['cid']} (w={d['w']:.2f}%, {d['sig_pk']:.3f} MPa)")
            ax2.set_title("本机复现：宏观应力-应变曲线", fontsize=10.8, fontweight="bold"); ax2.grid(True, ls="--", alpha=0.35); ax2.legend(loc="upper left", fontsize=8.0)
            ax3 = fig.add_subplot(gs[r_idx, 2])
            ax3.bar(x_i - bw / 2, exp_v, width=bw, color="#94a3b8", label="论文基准")
            ax3.bar(x_i + bw / 2, sim_v, width=bw, color="#2563eb", label="本机实测")
            ax3.set_xticks(x_i); ax3.set_xticklabels([d["cid"] for d in items]); ax3.set_title("定量对撞：峰值强度对比", fontsize=10.8, fontweight="bold"); ax3.legend(fontsize=8.0)

        elif rk == "decay_err":
            col1_fn(fig.add_subplot(gs[r_idx, 0]), crops.get("fig11") or crops.get("fig9"), "强度衰减规律", [f"w: {ws[0]:.2f}% → {ws[-1]:.2f}%", f"σ_t: {sim_v[0]:.2f} → {sim_v[-1]:.2f} MPa"], f"Row {r_idx+1} · 强度劣化参考")
            ax2 = fig.add_subplot(gs[r_idx, 1])
            ax2.plot(ws, sim_v, "o-", color="#dc2626", lw=2.1, label="PFC3D 复现")
            ax2.scatter(ws, exp_v, marker="s", s=55, facecolor="none", edgecolor="#0f172a", label="论文均值")
            ax2.set_title("本机实测：宏观强弱化率 (单 k，缺 Fig.11 多 k 族)", fontsize=10.2, fontweight="bold"); ax2.grid(True, ls="--", alpha=0.35); ax2.legend(fontsize=8.0)
            ax3 = fig.add_subplot(gs[r_idx, 2])
            errs = [abs(d["err_pct"]) for d in items]
            ax3.axhspan(0, 10, color="#dcfce7", alpha=0.55, label="误差带 (≤10%)")
            ax3.bar(x_i, errs, width=0.45, color="#0f766e")
            ax3.set_xticks(x_i); ax3.set_xticklabels([d["cid"] for d in items]); ax3.set_ylim(0, max(12.0, max(errs) * 1.3))
            ax3.set_title("定量误差：|Sim-Exp|/Exp (%)", fontsize=10.8, fontweight="bold"); ax3.legend(fontsize=8.0)

        elif rk == "fracture_band":
            col1_fn(fig.add_subplot(gs[r_idx, 0]), crops.get("fig12"), "论文破裂形态基准", ["中心张拉主裂纹与断裂带宽度"], f"Row {r_idx+1} · 论文 Fig.12 破坏形态")
            ax2 = fig.add_subplot(gs[r_idx, 1])
            if frac_imgs:
                _crop_strip(ax2, frac_imgs[:3], "裂纹形态", [], "本机 1:1 复现：三态微裂纹破坏形态 (红张/蓝剪)")
            else:
                ax2.plot(ws, [d["p90_x"] for d in items], "o-", color="#b45309", lw=2.1, label="断裂带半宽 P90|x| (mm)")
                ax2.set_title("本机代理指标：断裂带半宽 P90|x| (缺 3D 裂纹图)", fontsize=10.0, fontweight="bold"); ax2.grid(True, ls="--", alpha=0.35); ax2.legend(fontsize=8.0)
            ax3 = fig.add_subplot(gs[r_idx, 2])
            ax3.bar(x_i, [d["lat_pct"] for d in items], width=0.5, color="#d97706", alpha=0.85)
            ax3.set_xticks(x_i); ax3.set_xticklabels([d["cid"] for d in items]); ax3.set_title("定量对比：大偏转裂纹占比 |x|>8mm", fontsize=10.8, fontweight="bold")

        elif rk == "load_crack":
            _crop_strip(fig.add_subplot(gs[r_idx, 0]), [crops.get("fig13a"), crops.get("fig13b"), crops.get("fig13c")], "荷载-裂纹演化", ["三态荷载与双胶结裂纹演进"], f"Row {r_idx+1} · 论文 Fig.13 荷载-裂纹")
            ax2 = fig.add_subplot(gs[r_idx, 1])
            ax2_r = ax2.twinx()
            for j, d in enumerate(items):
                le = le_map.get(d["cid"])
                if le is not None:
                    c_col = pal[j % len(pal)]
                    ax2.plot(le["disp_mm"], le["load_kn"], color=c_col, lw=1.9, label=f"{d['cid']} 荷载(kN)")
                    ax2_r.plot(le["disp_mm"], le["cracks"], "--", color=c_col, lw=1.4, alpha=0.85)
            ax2.set_ylabel("荷载 (kN)", fontsize=9.0); ax2_r.set_ylabel("累计裂纹数 (虚线)", fontsize=9.0)
            ax2.set_title("本机 1:1 复现：荷载(实线) × 累计微裂纹(虚线)", fontsize=10.2, fontweight="bold"); ax2.grid(True, ls="--", alpha=0.35); ax2.legend(loc="upper left", fontsize=7.6)
            ax3 = fig.add_subplot(gs[r_idx, 2])
            p_end = [float(le_map[d["cid"]]["precip_cracks"][-1]) if le_map.get(d["cid"]) is not None else 0.0 for d in items]
            g_end = [float(le_map[d["cid"]]["growth_cracks"][-1]) if le_map.get(d["cid"]) is not None else 0.0 for d in items]
            ax3.bar(x_i, p_end, width=0.5, color="#ef4444", label="沉淀型/主裂纹")
            ax3.bar(x_i, g_end, width=0.5, bottom=p_end, color="#3b82f6", label="增生型/次裂纹")
            ax3.set_xticks(x_i); ax3.set_xticklabels([d["cid"] for d in items]); ax3.set_title("定量对比：终态裂纹构成", fontsize=10.8, fontweight="bold"); ax3.legend(fontsize=8.0)

        elif rk == "bond_energy":
            col1_fn(fig.add_subplot(gs[r_idx, 0]), crops.get("fig15") or crops.get("fig14"), "论文粘结应变能", ["粘结应变能随位移演进"], f"Row {r_idx+1} · 论文粘结能基准")
            ax2 = fig.add_subplot(gs[r_idx, 1])
            pk_eb = []
            for j, d in enumerate(items):
                le = le_map.get(d["cid"])
                if le is not None:
                    ax2.plot(le["disp_mm"], le["ebond_j"], color=pal[j % len(pal)], lw=2.0, label=f"{d['cid']} 峰={le['ebond_j'].max():.2f}J")
                    pk_eb.append(float(le["ebond_j"].max()))
                else:
                    pk_eb.append(0.0)
            ax2.set_title("本机复现：平行粘结应变能演化", fontsize=10.8, fontweight="bold"); ax2.grid(True, ls="--", alpha=0.35); ax2.legend(fontsize=8.0)
            ax3 = fig.add_subplot(gs[r_idx, 2])
            ax3.bar(x_i, pk_eb, width=0.5, color="#0d9488")
            ax3.set_xticks(x_i); ax3.set_xticklabels([d["cid"] for d in items]); ax3.set_title("定量对比：峰值粘结能 (J)", fontsize=10.8, fontweight="bold")

        elif rk == "contact_rose":
            col1_fn(fig.add_subplot(gs[r_idx, 0]), crops.get("fig16"), "论文接触力玫瑰图", ["接触法向力各向异性分布"], f"Row {r_idx+1} · 论文 Fig.16 3D 玫瑰图")
            max_f = [float(rose_map[d["cid"]][1].max()) if rose_map.get(d["cid"]) is not None else 0.0 for d in items]
            if wave_img is not None:
                _crop_strip(fig.add_subplot(gs[r_idx, 1]), [wave_img], "3D 玫瑰图", [], "本机 1:1 复现：3D 接触玫瑰矩阵 (All vs Strong)")
            else:
                ax2 = fig.add_subplot(gs[r_idx, 1], projection="polar")
                for j, d in enumerate(items):
                    rm = rose_map.get(d["cid"])
                    if rm is not None:
                        ax2.plot(rm[0], rm[1], color=pal[j % len(pal)], lw=1.9, label=d["cid"])
                ax2.set_title("本机代理 2D 极坐标 (缺 3D 玫瑰图)", fontsize=10.0, fontweight="bold", pad=12); ax2.legend(loc="upper right", fontsize=7.8)
            ax3 = fig.add_subplot(gs[r_idx, 2])
            ax3.bar(x_i, max_f, width=0.5, color="#6366f1")
            ax3.set_xticks(x_i); ax3.set_xticklabels([d["cid"] for d in items]); ax3.set_title("定量对比：主方向平均接触力峰值 (N)", fontsize=10.8, fontweight="bold")

    fig.text(0.5, 0.016, "注脚：仅渲染与本算例数据/论文图号匹配的真实行（无煤样割理/SJ 数据时严禁泄漏硬编码割理行）。", ha="center", va="center", fontsize=9.2, color="#475569")
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=165, facecolor="#FFFFFF")
    plt.close(fig)
    return out_png
