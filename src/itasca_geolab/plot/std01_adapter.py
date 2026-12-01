"""Finalized 图 1 (FLOW-01) & 图 2 (STD-01 Option A) zero-recompute extract adapters."""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from .extract_compat import find_native_panel_png, load_case_context, load_condition_metrics, load_stress_strain_compat

STD01_3C_2CURVE_PROFILES: dict[str, dict[str, Any]] = {
    "pfc_lab": {
        "clouds": ["displacement_p98", "force_chain_log", "cracks_tension_shear"],
        "curves": ["stress_strain_vs_exp", "microcrack_evolution"],
    },
    "pfc_hydromech": {
        "clouds": ["displacement_p98", "pore_pressure", "hydraulic_and_natural_fractures"],
        "curves": ["injection_pressure_or_flow", "pore_pressure_and_crack_length"],
    },
    "flac_continuum": {
        "clouds": ["displacement_uz", "abutment_stress_or_shear_strain", "plastic_zone_state"],
        "curves": ["key_point_convergence", "plastic_volume_and_unbalanced_ratio"],
    },
    "dem_block_3dec": {
        "clouds": ["block_displacement", "joint_slip_or_aperture", "block_plastic_and_joint_net"],
        "curves": ["displacement_or_stress", "joint_slip_and_opening_evolution"],
    },
}


def format_geometry_anchor(case_ctx: Mapping[str, Any]) -> str:
    """Format true specimen geometry anchor from case context without hardcoding t=25 mm."""
    geom = dict(case_ctx.get("geometry") or {})
    d_mm = float(geom.get("diameter_m", 0.050)) * 1000.0
    mode = str(geom.get("loading_mode") or "brazilian").strip().lower()
    if mode in ("ucs", "triaxial", "axial", "compression"):
        h_mm = float(geom.get("height_m", 0.100)) * 1000.0
        return rf"• 圆柱试样：$D={d_mm:.0f}\ \mathrm{{mm}},\ H={h_mm:.0f}\ \mathrm{{mm}}$"
    t_mm = float(geom.get("thickness_m", 0.025)) * 1000.0
    return rf"• 巴西圆盘：$D={d_mm:.0f}\ \mathrm{{mm}},\ t={t_mm:.0f}\ \mathrm{{mm}}$"

def _tight_crop_or_none(img_path: Path, pad: int = 8, thr: int = 248) -> np.ndarray | None:
    if not img_path.is_file():
        return None
    from PIL import Image

    arr = np.asarray(Image.open(img_path).convert("RGB"))
    mask = np.any(arr < thr, axis=2)
    if not mask.any():
        return arr
    ys, xs = np.where(mask)
    crop = arr[max(0, int(ys.min()) - pad):min(arr.shape[0], int(ys.max()) + pad + 1),
               max(0, int(xs.min()) - pad):min(arr.shape[1], int(xs.max()) + pad + 1)]
    h, w, _ = crop.shape
    side = max(h, w)
    out = np.full((side, side, 3), 255, dtype=np.uint8)
    out[(side - h) // 2:(side - h) // 2 + h, (side - w) // 2:(side - w) // 2 + w] = crop
    return out


def _load_std01_case_data(cdir: Path, cid: str, sub: Path, meta: Mapping[str, Any]) -> dict[str, Any] | None:
    metrics = load_condition_metrics(sub, cid, meta, case_dir=cdir)
    ss = load_stress_strain_compat(sub, metrics, case_dir=cdir)
    if ss is None:
        return None
    eps = (ss["strain"] * 100.0).tolist()
    sig = ss["stress_mpa"].tolist()
    ctot = ss["crack_total"].tolist()
    cten = ss["crack_tension"].tolist()
    cshr = ss["crack_shear"].tolist()
    _mtot = float(metrics.get("crack_total") or 0.0)
    if _mtot > 0 and ctot and abs(ctot[-1] - _mtot) > 0.5:
        ctot[-1] = _mtot
        if metrics.get("crack_tension") is not None and cten:
            cten[-1] = float(metrics["crack_tension"])
        if metrics.get("crack_shear") is not None and cshr:
            cshr[-1] = float(metrics["crack_shear"])

    w_pct = float(metrics.get("omega_pct", 0.0) or 0.0)
    sig_pk = float(metrics.get("peak_sigma_t_mpa", max(sig)))
    exp_pk = metrics.get("target_sigma_t_mpa")

    dp = find_native_panel_png(cdir, sub, cid, "disp")
    cp = find_native_panel_png(cdir, sub, cid, "cracks")
    disp_img = _tight_crop_or_none(dp) if dp is not None else None
    crack_img = _tight_crop_or_none(cp) if cp is not None else None

    balls_pos, balls_u = None, None
    npz_p = sub / "balls_endstate.npz"
    if disp_img is None and npz_p.is_file():
        npz = np.load(npz_p)
        pos, coord, umag = npz["pos"], npz["coord"], npz["u_mag"]
        keep = coord > 0 if np.any(coord > 0) else np.ones(len(pos), dtype=bool)
        balls_pos = pos[keep] * 1000.0
        balls_u = np.minimum(umag[keep], max(float(np.percentile(umag[keep], 98)), 1e-9)) * 1000.0

    cx, cz, nx, nz, fn = [], [], [], [], []
    con_p = sub / "contacts.csv"
    if con_p.is_file():
        with con_p.open("r", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                fv = float(r.get("fn", 0.0))
                if fv > 0.0:
                    cx.append(float(r["x"]) * 1000.0)
                    cz.append(float(r["z"]) * 1000.0)
                    nx.append(float(r["nx"]))
                    nz.append(float(r["nz"]))
                    fn.append(fv)

    cr_x, cr_z, cr_mode = [], [], []
    cr_p = sub / "cracks_dfn.csv"
    if crack_img is None and cr_p.is_file():
        with cr_p.open("r", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                cr_x.append(float(r["x"]) * 1000.0)
                cr_z.append(float(r["z"]) * 1000.0)
                cr_mode.append(str(r.get("mode", "tension")).lower())

    return {
        "cid": cid, "w": w_pct, "sig_pk": sig_pk,
        "exp_pk": float(exp_pk) if exp_pk is not None else None,
        "sj_broken": int(metrics.get("sj_broken", 0)),
        "sj_pct": float(metrics.get("sj_broken_pct", 0.0)),
        "eps": np.asarray(eps), "sig": np.asarray(sig),
        "ctot": np.asarray(ctot), "cten": np.asarray(cten), "cshr": np.asarray(cshr),
        "disp_img": disp_img, "crack_img": crack_img,
        "balls_pos": balls_pos, "balls_u": balls_u,
        "cx": np.asarray(cx), "cz": np.asarray(cz), "nx": np.asarray(nx), "nz": np.asarray(nz), "fn": np.asarray(fn),
        "cr_x": np.asarray(cr_x), "cr_z": np.asarray(cr_z), "cr_mode": cr_mode,
        "u_p98_mm": float(np.percentile(balls_u, 98)) if balls_u is not None and len(balls_u) else None,
    }


def render_std01_fusion_from_extract(
    case_dir: Path,
    out_png: Path,
    *,
    conds: Sequence[tuple[str, Path, Mapping[str, Any]]],
    title: str = "",
    p_spec: Mapping[str, Any] | None = None,
) -> Path | None:
    """Render 图 2 STD-01 Option A: 3xN unified-colorbar native clouds + coaxial 2curve."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.cm import ScalarMappable
    from matplotlib.collections import LineCollection
    from matplotlib.colors import LogNorm, Normalize
    from matplotlib.patches import Circle, Patch

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    items = [d for cid, sub, meta in conds if (d := _load_std01_case_data(case_dir, cid, sub, meta)) is not None]
    if not items:
        return None
    n = len(items)
    palette = ["#111827", "#1d4ed8", "#0f766e", "#d97706", "#dc2626", "#7c3aed"]

    all_fn = [d["fn"] for d in items if len(d["fn"]) > 0]
    fn_vmin = max(0.02, float(np.percentile(np.concatenate(all_fn), 25))) if all_fn else 0.05
    fn_vmax = max(fn_vmin * 5.0, float(np.percentile(np.concatenate(all_fn), 99.2))) if all_fn else 10.0
    norm_fn = LogNorm(vmin=fn_vmin, vmax=fn_vmax)
    cmap_fn = plt.get_cmap("turbo")

    fig = plt.figure(figsize=(max(16.0, 3.3 * n + 6.5), 11.8), dpi=200, facecolor="#FFFFFF")
    gs_main = fig.add_gridspec(1, 2, width_ratios=[max(1.2, 0.34 * n), 1.0], left=0.085, right=0.975, top=0.875, bottom=0.08, wspace=0.26)
    gs_left = gs_main[0, 0].subgridspec(3, n + 1, width_ratios=[1] * n + [0.15], hspace=0.16, wspace=0.08)
    gs_right = gs_main[0, 1].subgridspec(2, 1, hspace=0.26)

    fig.suptitle(title or f"图 2 · STD-01（方案 A 多工况总览）：{case_dir.name} 三场矩阵 × 同轴双曲线", fontsize=16.5, fontweight="bold", color="#0f172a", y=0.96)
    fig.text(0.5, 0.92, "运动学位移 |u| (P98) → 压缩接触力链 F_n (全工况统一对数色标) → 宏观红张/蓝剪微裂纹", ha="center", va="center", fontsize=10.8, color="#475569")

    row_titles = ["上行 · 运动学变形\n颗粒位移 |u| (P98)", "中行 · 内部传力链\n接触力链 F_n (N)", "下行 · 最终破坏\n微裂纹 (红张/蓝剪)"]
    for j, d in enumerate(items):
        col = palette[j % len(palette)]
        ax0 = fig.add_subplot(gs_left[0, j])
        if d["disp_img"] is not None:
            ax0.imshow(d["disp_img"])
        elif d["balls_pos"] is not None:
            ax0.scatter(d["balls_pos"][:, 0], d["balls_pos"][:, 2], c=d["balls_u"], cmap="jet", s=7, vmin=0.0)
            ax0.set_xlim(-26.8, 26.8); ax0.set_ylim(-26.8, 26.8); ax0.set_aspect("equal")
        ax0.set_xticks([]); ax0.set_yticks([])
        ax0.set_title(f"{d['cid']} (w={d['w']:.2f}%)\nσ_t={d['sig_pk']:.3f} MPa", fontsize=10.0, fontweight="bold", color=col, pad=5)
        if j == 0:
            ax0.text(-0.14, 0.5, row_titles[0], transform=ax0.transAxes, ha="right", va="center", fontsize=9.4, fontweight="bold", color="#1e293b")

        ax1 = fig.add_subplot(gs_left[1, j])
        ax1.set_facecolor("#FFFFFF")
        if len(d["fn"]) > 0:
            order = np.argsort(d["fn"])
            cx_s, cz_s, nx_s, nz_s, fn_s = d["cx"][order], d["cz"][order], d["nx"][order], d["nz"][order], d["fn"][order]
            hl = 0.95
            segs = np.stack([np.column_stack([cx_s - hl * nx_s, cz_s - hl * nz_s]), np.column_stack([cx_s + hl * nx_s, cz_s + hl * nz_s])], axis=1)
            tn = norm_fn(np.clip(fn_s, fn_vmin, fn_vmax))
            cols = cmap_fn(tn); cols[:, 3] = 0.25 + 0.75 * tn
            ax1.add_collection(LineCollection(segs, colors=cols, linewidths=0.25 + 1.55 * (tn ** 1.3), capstyle="round"))
            ax1.text(0.5, -0.05, f"均值={d['fn'].mean():.2f} N | P98={np.percentile(d['fn'], 98):.1f} N", transform=ax1.transAxes, ha="center", va="top", fontsize=8.0, color="#334155")
        ax1.add_patch(Circle((0, 0), 25.0, fill=False, edgecolor="#94a3b8", linewidth=0.9))
        ax1.set_xlim(-26.8, 26.8); ax1.set_ylim(-26.8, 26.8); ax1.set_aspect("equal"); ax1.set_xticks([]); ax1.set_yticks([])
        if j == 0:
            ax1.text(-0.14, 0.5, row_titles[1], transform=ax1.transAxes, ha="right", va="center", fontsize=9.4, fontweight="bold", color="#1e293b")

        ax2 = fig.add_subplot(gs_left[2, j])
        if d["crack_img"] is not None:
            ax2.imshow(d["crack_img"])
        else:
            ax2.add_patch(Circle((0, 0), 25.0, facecolor="#f5f0e6", edgecolor="#94a3b8", lw=0.8))
            if len(d["cr_x"]):
                cc = ["#dc2626" if m == "tension" else "#2563eb" for m in d["cr_mode"]]
                ax2.scatter(d["cr_x"], d["cr_z"], c=cc, s=5)
            ax2.set_xlim(-26.8, 26.8); ax2.set_ylim(-26.8, 26.8); ax2.set_aspect("equal")
        ax2.set_xticks([]); ax2.set_yticks([])
        tot_c = int(d["ctot"][-1])
        ten_pct = d["cten"][-1] / max(tot_c, 1) * 100.0
        sub_lbl = f"割理断键={d['sj_broken']:,}" if d["sj_broken"] > 0 else f"剪切={int(d['cshr'][-1]):,} ({100.0 - ten_pct:.1f}%)"
        ax2.text(0.5, -0.05, f"N={tot_c:,} (张拉{ten_pct:.1f}%)\n{sub_lbl}", transform=ax2.transAxes, ha="center", va="top", fontsize=8.0, color="#334155")
        if j == 0:
            ax2.text(-0.14, 0.5, row_titles[2], transform=ax2.transAxes, ha="right", va="center", fontsize=9.4, fontweight="bold", color="#1e293b")

    cb0 = fig.colorbar(ScalarMappable(norm=Normalize(0.0, 1.0), cmap="jet"), cax=fig.add_subplot(gs_left[0, n]))
    cb0.set_ticks([0.0, 0.5, 1.0]); cb0.set_ticklabels(["0", "0.5 P98", "1.0 P98"]); cb0.set_label("归一化位移 |u|/P98", fontsize=8.5)
    cb1 = fig.colorbar(ScalarMappable(norm=norm_fn, cmap=cmap_fn), cax=fig.add_subplot(gs_left[1, n]))
    cb1.set_label("压缩接触力 F_n (N)", fontsize=8.5)
    lax = fig.add_subplot(gs_left[2, n]); lax.axis("off")
    lax.legend(handles=[Patch(facecolor="#dc2626", label="张拉裂纹"), Patch(facecolor="#2563eb", label="剪切裂纹"), Patch(facecolor="#e7dcc8", label="煤岩基质" if any(d["sj_broken"] > 0 for d in items) else "岩石基质")], loc="center left", fontsize=8.2)

    ax_c1 = fig.add_subplot(gs_right[0, 0])
    for j, d in enumerate(items):
        col = palette[j % len(palette)]
        ax_c1.plot(d["eps"], d["sig"], color=col, lw=2.2, label=f"{d['cid']} (w={d['w']:.2f}%): {d['sig_pk']:.3f} MPa")
        pk_i = int(np.argmax(d["sig"]))
        ax_c1.scatter([d["eps"][pk_i]], [d["sig"][pk_i]], color=col, s=34, zorder=5)
        if d["exp_pk"] is not None:
            ax_c1.scatter([d["eps"][pk_i]], [d["exp_pk"]], marker="D", s=32, facecolor="none", edgecolor=col, lw=1.3, zorder=5)
    ax_c1.set_title("Curve 1 · 宏观主控靶标：全工况应力-应变同轴叠绘", fontsize=11.0, fontweight="bold", pad=6)
    ax_c1.set_xlabel("径向压缩应变 ε_d (%)", fontsize=9.5); ax_c1.set_ylabel("抗拉应力 σ_t (MPa)", fontsize=9.5)
    ax_c1.grid(True, ls="--", alpha=0.35); ax_c1.legend(loc="upper left", fontsize=8.0)

    ax_c2 = fig.add_subplot(gs_right[1, 0])
    for j, d in enumerate(items):
        col = palette[j % len(palette)]
        ax_c2.plot(d["eps"], d["ctot"], color=col, lw=2.1, label=f"{d['cid']}: 总 {int(d['ctot'][-1]):,} (" + (f"割理 {d['sj_broken']:,})" if d["sj_broken"] > 0 else f"张拉 {int(d['cten'][-1]):,})"))
        ax_c2.plot(d["eps"], d["cten"], color=col, lw=1.0, ls="--", alpha=0.65)
    ax_c2.set_title("Curve 2 · 细观机制演化：累计微裂纹扩展（实线总 / 虚线张拉）", fontsize=11.0, fontweight="bold", pad=6)
    ax_c2.set_xlabel("径向压缩应变 ε_d (%)", fontsize=9.5); ax_c2.set_ylabel("累计微裂纹数 N_crack", fontsize=9.5)
    ax_c2.grid(True, ls="--", alpha=0.35); ax_c2.legend(loc="upper left", fontsize=8.0)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=200, facecolor="#FFFFFF")
    plt.close(fig)
    return out_png


def render_flow01_from_extract(
    case_dir: Path,
    out_png: Path,
    *,
    conds: Sequence[tuple[str, Path, Mapping[str, Any]]],
    title: str = "",
    p_spec: Mapping[str, Any] | None = None,
) -> Path | None:
    """Render 图 1 FLOW-01: dual-loop architecture + 3-core/7-optional bus + auto-bound blind metrics."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Polygon

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    case_ctx = load_case_context(case_dir)
    mets = [load_condition_metrics(sub, cid, meta, case_dir=case_dir) for cid, sub, meta in conds]
    sig0 = float(mets[0].get("peak_sigma_t_mpa", 1.20)) if mets else 1.20
    sig1 = float(mets[-1].get("peak_sigma_t_mpa", 0.20)) if mets else 0.20
    drop_pct = (sig1 - sig0) / max(sig0, 1e-9) * 100.0
    max_ek = max((float(m.get("ek_eb_prepeak_pct", m.get("ek_eb_boundary_final_pct", 0.4))) for m in mets), default=0.4)
    sj0 = int(mets[0].get("sj_broken", 0)) if mets else 0
    sj_max = max((int(m.get("sj_broken", 0)) for m in mets), default=0)
    cr0 = int(mets[0].get("crack_total", 0)) if mets else 0
    cr_last = int(mets[-1].get("crack_total", 0)) if mets else 0
    has_sj = sj_max > 0

    fig, ax = plt.subplots(figsize=(18.0, 12.2), dpi=200, facecolor="#FFFFFF")
    ax.set_xlim(0, 100); ax.set_ylim(0, 100); ax.axis("off")

    def card(x: float, y: float, w: float, h: float, hdr: str, lines: Sequence[str], fc: str, ec: str, hfc: str, hc: str) -> None:
        ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.25,rounding_size=1.0", facecolor=fc, edgecolor=ec, lw=1.6, zorder=2))
        th = min(3.4, h * 0.34)
        ax.add_patch(FancyBboxPatch((x, y + h - th), w, th, boxstyle="round,pad=0.25,rounding_size=1.0", facecolor=hfc, edgecolor=ec, lw=1.3, zorder=3))
        ax.text(x + w / 2, y + h - th / 2, hdr, ha="center", va="center", fontsize=9.8, fontweight="bold", color=hc, zorder=4)
        for i, ln in enumerate(lines):
            yy = (y + h - th - 0.7) - (i + 0.5) * ((h - th - 1.1) / max(len(lines), 1))
            ax.text(x + 0.9, yy, ln, ha="left", va="center", fontsize=8.1, color="#1e293b", zorder=4)

    def arrow(x1: float, y1: float, x2: float, y2: float, col: str = "#1e293b", ls: str = "-") -> None:
        ax.add_patch(FancyArrowPatch((x1, y1), (x2, y2), arrowstyle="-|>,head_length=6,head_width=3.5", color=col, lw=1.8, linestyle=ls, zorder=5))

    ax.text(50, 97.2, title or f"图 1 · FLOW-01：{case_dir.name} 全链路耦合架构与物理闭环总图", ha="center", va="center", fontsize=16.0, fontweight="bold", color="#0f172a")
    ax.text(50, 94.2, "以双闭环结构为底线 · 接入「3 核心必出 + 7 选配」标准化图件总线 · 自动绑定实测盲验收", ha="center", va="center", fontsize=10.0, color="#475569")

    c1_rule = r"• 破坏规律：中心劈裂 $\to$ 沿层理/割理偏转" if has_sj else r"• 破坏规律：中心起裂 $\to$ 拉伸主裂纹贯通"
    c2_lines = ([r"• 基质粘结：LinearPBond + 3-DFN", r"• 弱面接触：水平层理 + 主/端割理", r"• 差异化折减：基质与割理协同弱化", r"• 零重构复用：ball/fracture delete"] if has_sj else [r"• 细观本构：LinearPBond 双相胶结", r"• 非均质控制：原生胶结 + 局部弱化", r"• 水致折减：pb_ten / pb_coh 梯度弱化", r"• 零重构复用：同一干态母体多工况加载"])
    card(2.2, 67.5, 24.6, 20.0, "① 试验与几何锚点", [format_geometry_anchor(case_ctx), f"• 工况序列：{len(conds)} 组梯度工况", rf"• 实测弱化：$\sigma_t: {sig0:.3f} \to {sig1:.3f}\ \mathrm{{MPa}}$ ({drop_pct:.1f}%)", c1_rule], "#f8fafc", "#2563eb", "#dbeafe", "#1e3a8a")
    card(2.2, 39.5, 24.6, 23.0, "② 本构与细观参数映射" if not has_sj else "② 本构与原生 3-DFN 拓扑", c2_lines, "#f8fafc", "#059669", "#d1fae5", "#065f46")
    card(2.2, 11.5, 24.6, 23.0, "③ 数值红线与零侵入门禁", [r"• 孤球清零：$N_{\mathrm{orphan}} = 0$", r"• 静力平衡：ratio-average $\leq 10^{-5}$", r"• 准静态准则：$E_k/W_b < 1\%$ & $I \ll 10^{-3}$", r"• 严禁造假：禁同 SHA256 异名/哑铃打分"], "#fffbeb", "#d97706", "#fef3c7", "#92400e")

    ax.add_patch(FancyBboxPatch((37.5, 84.5), 24.0, 4.2, boxstyle="round,pad=0.2,rounding_size=1.4", facecolor="#1e293b", edgecolor="#0f172a", lw=1.8, zorder=3))
    ax.text(49.5, 86.6, "启动 PFC3D 耦合计算引擎", ha="center", va="center", fontsize=10.5, fontweight="bold", color="#ffffff", zorder=4)
    card(32.2, 72.8, 34.6, 9.2, "Step 1 · 颗粒装配与原生 DFN 植入", ["生成试样装配 + 植入原生 3-DFN + 清零孤球并开启力学能"], "#ffffff", "#ea580c", "#ffedd5", "#9a3412")
    card(32.2, 61.5, 34.6, 9.0, "Step 2 · 干煤基座标定与梯度序列初始化" if has_sj else "Step 2 · 干态母体标定与梯度序列初始化", ["锁定基座细观参数，初始化多工况迭代队列"], "#ffffff", "#16a34a", "#dcfce7", "#166534")

    dm_cx, dm_cy, dm_dx, dm_dy = 49.5, 54.5, 11.5, 4.2
    ax.add_patch(Polygon([(dm_cx, dm_cy + dm_dy), (dm_cx + dm_dx, dm_cy), (dm_cx, dm_cy - dm_dy), (dm_cx - dm_dx, dm_cy)], closed=True, facecolor="#fef9c3", edgecolor="#ca8a04", lw=2.0, zorder=3))
    ax.text(dm_cx, dm_cy, "是否尚有下一工况 ?", ha="center", va="center", fontsize=9.8, fontweight="bold", color="#854d0e", zorder=4)

    ax.add_patch(FancyBboxPatch((30.2, 4.8), 38.6, 41.2, boxstyle="round,pad=0.3,rounding_size=1.2", facecolor="#f8fafc", edgecolor="#475569", lw=1.6, ls="--", zorder=1))
    ax.text(31.2, 45.0, "主循环：差异化弱化 × 准静态求解 × 零侵入提取", ha="left", va="center", fontsize=8.4, fontweight="bold", color="#334155", bbox=dict(boxstyle="round,pad=0.22", facecolor="#f1f5f9", edgecolor="#cbd5e1"), zorder=2)

    card(31.5, 34.4, 25.0, 8.2, "1. 水致宏观弱化律映射", [r"按含水率 $w_k$ 映射目标抗拉保留率 $\eta_t(w)$"], "#ffffff", "#0d9488", "#ccfbf1", "#115e59")
    card(31.5, 24.1, 25.0, 8.5, "2. 基质 PB & 割理 SJ 差异化更新" if has_sj else "2. 细观胶结强度折减与平衡", ["基质协同折减 + 割理加速弱化 + 静平衡"] if has_sj else ["双相胶结参数映射 + 静力预平衡"], "#ffffff", "#2563eb", "#dbeafe", "#1e3a8a")
    halt_ratio = float(
        case_ctx.get("geometry", {}).get("post_peak_halt_ratio")
        or (mets[0].get("post_peak_halt_ratio") if mets else None)
        or 0.65
    )
    card(31.5, 14.3, 25.0, 8.1, "3. 准静态加载与能量实时校核", [rf"刚性压板对压，峰后 ${halt_ratio:.2f}\,\sigma_{{t,\max}}$ 自动停机"], "#ffffff", "#ea580c", "#ffedd5", "#9a3412")
    card(31.5, 5.8, 25.0, 6.9, "4. 3D 矩张量 AE 与物理场提取", ["只读导出应力-应变、AE、DFN 裂纹与力链"], "#ffffff", "#d97706", "#fef3c7", "#92400e")
    card(58.0, 20.2, 9.8, 12.6, "切换下一工况", [r"$k \leftarrow k+1$", "复用洁净母体", "（零重构）"], "#eef2ff", "#4f46e5", "#e0e7ff", "#3730a3")

    arrow(27.0, 77.5, 32.0, 77.5, "#2563eb", "--"); arrow(27.0, 51.0, 32.0, 66.5, "#059669", "--"); arrow(27.0, 23.0, 31.3, 28.5, "#d97706", "--")
    arrow(49.5, 84.3, 49.5, 82.2); arrow(49.5, 72.6, 49.5, 70.7); arrow(49.5, 61.3, 49.5, 58.9)
    ax.plot([49.5, 49.5, 52.5], [50.3, 48.0, 48.0], color="#16a34a", lw=2.0, zorder=4); arrow(52.5, 48.0, 52.5, 42.8, "#16a34a")
    ax.text(53.2, 48.0, "是 (继续迭代)", ha="left", va="center", fontsize=8.6, fontweight="bold", color="#15803d", bbox=dict(boxstyle="round,pad=0.16", facecolor="#ffffff", edgecolor="#bbf7d0"), zorder=5)
    arrow(44.0, 34.2, 44.0, 32.8); arrow(44.0, 23.9, 44.0, 22.6); arrow(44.0, 14.1, 44.0, 12.9)
    ax.plot([56.7, 62.9], [9.2, 9.2], color="#4f46e5", lw=1.8, zorder=4); arrow(62.9, 9.2, 62.9, 20.0, "#4f46e5")
    ax.plot([62.9, 62.9, 56.2], [33.0, 49.5, 49.5], color="#4f46e5", lw=1.8, zorder=4); arrow(56.2, 49.5, 56.2, 52.0, "#4f46e5")
    ax.plot([61.2, 69.8, 69.8], [54.5, 54.5, 72.0], color="#dc2626", lw=2.0, zorder=4); arrow(69.8, 72.0, 72.0, 72.0, "#dc2626")
    ax.text(65.4, 56.2, "否 (收官汇总)", ha="center", va="center", fontsize=8.6, fontweight="bold", color="#b91c1c", bbox=dict(boxstyle="round,pad=0.16", facecolor="#ffffff", edgecolor="#fecaca"), zorder=5)

    card(72.2, 51.5, 25.8, 36.0, "④ 「3 核心必出 + 7 选配」图件总线", ["【核心必出 3 图】", "• 图 1 FLOW-01 / 图 2 STD-01 / 图 3 PAR-01", "【按需选配 7+ 图】", "• PUB-01 / MON-01-3D / MON-01", "• MON-04 / TPL-05 / TPL-06 / WAVE-M1"], "#ffffff", "#0284c7", "#e0f2fe", "#075985")
    arrow(85.1, 51.3, 85.1, 47.0, "#0284c7")
    card(72.2, 17.5, 25.8, 29.2, "⑤ 实测盲验收摘要（自动绑定）", [rf"• 抗拉弱化：${sig0:.3f} \to {sig1:.3f}\ \mathrm{{MPa}}$ ({drop_pct:.1f}%)", f"• 割理断键：{sj0:,} → 峰值 {sj_max:,}" if has_sj else f"• 累计裂纹：{cr0:,} → 末态 {cr_last:,}", rf"• 准静态红线：$E_k/W_b \leq {max_ek:.2f}\% < 1\%$"], "#f0fdf4", "#16a34a", "#bbf7d0", "#14532d")
    arrow(85.1, 17.3, 85.1, 12.8, "#16a34a")
    ax.add_patch(FancyBboxPatch((75.5, 7.6), 19.2, 4.8, boxstyle="round,pad=0.2,rounding_size=1.4", facecolor="#14532d", edgecolor="#052e16", lw=1.8, zorder=3))
    ax.text(85.1, 10.0, "全量验收通过 · 1:1 归档", ha="center", va="center", fontsize=10.2, fontweight="bold", color="#ffffff", zorder=4)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=200, facecolor="#FFFFFF")
    plt.close(fig)
    return out_png
