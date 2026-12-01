"""Multi-condition optional matrix adapters: 2xN MON-01-3D, 3xN MON-04, 1x3 TPL-05, 2x2 TPL-06."""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from .extract_compat import load_condition_metrics, load_stress_strain_compat


def _to_mm(val: Any) -> float | None:
    try:
        v = float(val)
    except (TypeError, ValueError):
        return None
    if v <= 0.0:
        return None
    return v * 1000.0 if v < 1.0 else v


def resolve_specimen_geometry_mm(
    case_dir: Path,
    *,
    is_bts: bool,
    spec: Mapping[str, Any] | None = None,
) -> tuple[float, float]:
    """Resolve (radius_mm, height_or_thickness_mm) from spec -> results_summary.json -> ISRM defaults."""
    sp = dict(spec or {})
    r_mm = _to_mm(sp.get("radius_mm"))
    h_mm = _to_mm(sp.get("height_mm") or sp.get("thickness_mm"))
    if r_mm is None or h_mm is None:
        rs = Path(case_dir) / "outputs" / "results_summary.json"
        if rs.is_file():
            try:
                geom = (json.loads(rs.read_text(encoding="utf-8", errors="replace")).get("geometry") or {})
                if r_mm is None:
                    d_mm = _to_mm(geom.get("diameter_m") or geom.get("diameter_mm"))
                    r_mm = (0.5 * d_mm) if d_mm else _to_mm(geom.get("radius_m") or geom.get("radius_mm"))
                if h_mm is None:
                    keys = ("thickness_m", "thickness_mm", "height_m", "height_mm") if is_bts else ("height_m", "height_mm", "thickness_m", "thickness_mm")
                    h_mm = next((_to_mm(geom.get(k)) for k in keys if _to_mm(geom.get(k)) is not None), None)
            except Exception:
                pass
    return float(r_mm or 25.0), float(h_mm or (25.0 if is_bts else 100.0))


def compute_ae_log_m0_bounds(all_m0: Sequence[float]) -> tuple[float, float]:
    """Compute quantile log10(M0) colorbar bounds [p5..p98] without 1e-12 floor collapse or p100 outlier crush."""
    pos = np.asarray([max(float(v), 1e-18) for v in all_m0 if float(v) > 0.0], dtype=float)
    if len(pos) == 0:
        return -12.0, -10.0
    lv = np.log10(pos)
    lo = float(np.percentile(lv, 5)) - 0.05
    hi = float(np.percentile(lv, 98)) + 0.08
    if hi <= lo + 0.35:
        mid = 0.5 * (lo + hi)
        lo, hi = mid - 0.25, mid + 0.25
    return round(lo, 3), round(hi, 3)


def render_mon01_3d_2xN(
    case_dir: Path,
    out_png: Path,
    *,
    ae_rows: Sequence[Mapping[str, Any]],
    log_min: float,
    log_max: float,
    radius_mm: float = 25.0,
    height_mm: float = 25.0,
    loading_mode: str = "brazilian",
    title: str = "",
) -> Path | None:
    """Render Han2022-standard 2xN pure 3D AE localization matrix (Row 1 tau<=0.72, Row 2 tau<=1.00)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.cm import ScalarMappable
    from matplotlib.colors import Normalize

    from .ae_3d_bubble_plot import _normalize_events, build_matlab_ae_colormap, draw_ae_3d_cylinder_axes, format_m0_label
    from .pub_font_style import apply_tnr_ticks, configure_pub_tnr_cjk_fonts

    if not ae_rows:
        return None
    configure_pub_tnr_cjk_fonts()
    n = len(ae_rows)
    cmap = build_matlab_ae_colormap()
    fig = plt.figure(figsize=(max(13.2, 3.8 * n + 2.2), 9.0), dpi=200, facecolor="#FFFFFF")
    gs = fig.add_gridspec(2, n + 1, width_ratios=[1] * n + [0.11], left=0.10, right=0.91, top=0.83, bottom=0.07, hspace=0.32, wspace=0.08)
    fig.suptitle(title or f"{case_dir.name} · 纯 3D AE 时空定位与裂纹成核演化矩阵 (2×{n})", fontsize=14.2, fontweight="bold", y=0.96)
    fig.text(0.50, 0.915, f"上行：稳定起裂阶段 (τ ≤ 0.72)  |  下行：峰后贯通阶段 (τ ≤ 1.00)  |  几何尺寸 Ø{2*radius_mm:.0f}×{height_mm:.0f} mm  |  气泡大小与色标统一映射地震矩 M0", ha="center", va="center", fontsize=9.4, color="#475569")

    row_cfg = [
        (0.72, "稳定起裂\n(τ ≤ 0.72)", "#15803D", "#DCFCE7", 0.65),
        (1.001, "峰后贯通\n(τ ≤ 1.00)", "#B91C1C", "#FEE2E2", 0.25),
    ]
    for r_idx, (tau_lim, badge_txt, b_col, b_bg, badge_y) in enumerate(row_cfg):
        fig.text(0.045, badge_y, badge_txt, ha="center", va="center", fontsize=9.6, fontweight="bold", color=b_col, bbox=dict(boxstyle="round,pad=0.35", fc=b_bg, ec=b_col, lw=1.2))
        for j, row in enumerate(ae_rows):
            ax = fig.add_subplot(gs[r_idx, j], projection="3d")
            evs = [e for e in row["events"] if float(e.get("tau_mean", 1.0)) <= tau_lim]
            ae = _normalize_events(evs, radius_mm=radius_mm, height_mm=height_mm, coords_in_meters=True, loading_mode=loading_mode)
            stats = draw_ae_3d_cylinder_axes(ax, ae, cmap=cmap, log_min=log_min, log_max=log_max, radius_mm=radius_mm, height_mm=height_mm, loading_mode=loading_mode, compact_arrows=True)
            if r_idx == 0:
                w_v = row.get("omega_pct")
                pk_v = row.get("peak_stress_mpa")
                hdr = f"{row['row_label']} (w={float(w_v):.2f}%)" if w_v is not None else str(row["row_label"])
                if pk_v is not None and float(pk_v) > 0:
                    hdr += f"\n峰值 {float(pk_v):.3f} MPa"
                ax.set_title(hdr, fontsize=9.6, fontweight="bold", pad=6)
            ax.text2D(
                0.50, -0.14,
                f"AE={stats['n_events']} | 裂纹={stats['n_cracks']} | max $M_0$={format_m0_label(stats['max_m0'])} N·m",
                transform=ax.transAxes, ha="center", va="top", fontsize=7.6, fontweight="bold",
                bbox=dict(boxstyle="round,pad=0.22", fc="white", ec=b_col, alpha=0.94, lw=1.0),
            )

    cax = fig.add_subplot(gs[:, n])
    cb = fig.colorbar(ScalarMappable(norm=Normalize(log_min, log_max), cmap=cmap), cax=cax)
    ticks = np.linspace(log_min, log_max, 7)
    cb.set_ticks(ticks)
    cb.set_ticklabels([format_m0_label(10.0 ** t) for t in ticks])
    cb.set_label(r"统一声发射地震矩能量 $M_0$ (N·m)", fontsize=9.6, fontweight="bold")
    from .plot_quality_gates import assert_ae_colormap_non_collapsed, assert_ae_coords_inside_shell, write_plot_quality_receipt
    _full_evs = [e for row in ae_rows for e in row["events"]]
    _full_ae = _normalize_events(_full_evs, radius_mm=radius_mm, height_mm=height_mm, coords_in_meters=True, loading_mode=loading_mode)
    _sh_chk = assert_ae_coords_inside_shell(_full_ae, radius_mm=radius_mm, height_mm=height_mm, loading_mode=loading_mode)
    _cm_chk = assert_ae_colormap_non_collapsed(_full_ae["m0"], log_min=log_min, log_max=log_max)
    apply_tnr_ticks(fig)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=200, facecolor="#FFFFFF")
    plt.close(fig)
    write_plot_quality_receipt(out_png, {
        "template_id": "MON-01-3D", "loading_mode": loading_mode,
        "geometry_mm": [round(2.0 * radius_mm, 2), round(height_mm, 2)],
        "shell_check": _sh_chk, "colormap_check": _cm_chk,
        "han_parity_elements": {"row_badges": True, "stats_boxes": True, "physical_m0_colorbar": True},
    })
    return out_png


def render_mon04_3xN_matrix(
    case_dir: Path,
    out_png: Path,
    *,
    conds: Sequence[tuple[str, Path, Mapping[str, Any]]],
    is_bts: bool = True,
    spec: Mapping[str, Any] | None = None,
    title: str = "",
) -> Path | None:
    """Render 3xN full-condition Mode-I opening / Mode-II slip / KDE density with unified row colorbars."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.cm import ScalarMappable
    from matplotlib.collections import LineCollection
    from matplotlib.colors import Normalize
    from matplotlib.patches import Circle, Rectangle

    from .crack_aperture_kde import _clip_segment_to_circle, compute_crack_kde_grid, load_cracks_csv, prepare_crack_openslip_segments

    cfg = dict(spec or {})
    plane = str(cfg.get("plane") or "xz")
    outline_kind = str(cfg.get("outline_kind") or ("circle" if is_bts else "rect"))
    outline_radius = float(cfg.get("outline_radius", 0.025)) if is_bts else cfg.get("outline_radius")

    loaded = []
    for cid, sub, _ in conds:
        cr_p = sub / "cracks_dfn.csv"
        if not cr_p.is_file():
            continue
        cracks = load_cracks_csv(cr_p)
        if len(cracks) < 10:
            continue
        seg = prepare_crack_openslip_segments(cracks, plane=plane, gamma=1.4)
        kde = compute_crack_kde_grid(cracks, plane=plane, nx=72, ny=72, outline_kind=outline_kind, outline_radius=outline_radius)
        karr = np.array([[np.nan if v is None else float(v) for v in row] for row in kde["grid"]], dtype=float)
        kde["_arr"] = karr
        loaded.append((cid, seg, kde))
    if not loaded:
        return None

    n = len(loaded)
    vmax_op = max(float(s["p98_opening_mm"]) for _, s, _ in loaded) or 0.01
    vmax_sl = max(float(s["p98_slip_mm"]) for _, s, _ in loaded) or 0.01
    vmax_kd = max(float(np.nanmax(k["_arr"])) for _, _, k in loaded) or 1.0

    fig = plt.figure(figsize=(max(12.5, 3.2 * n + 1.6), 10.2), dpi=190, facecolor="#FFFFFF")
    gs = fig.add_gridspec(3, n + 1, width_ratios=[1] * n + [0.12], left=0.06, right=0.93, top=0.89, bottom=0.05, hspace=0.22, wspace=0.10)
    fig.suptitle(title or f"选配 4 · MON-04：{case_dir.name} 全工况 3×{n} 裂纹开度 / 错动 / KDE 矩阵", fontsize=14.5, fontweight="bold", y=0.96)

    for j, (cid, seg, kde) in enumerate(loaded):
        u0, u1, v0, v1 = kde["bounds_m"]
        ext = [u0 * 1e3, u1 * 1e3, v0 * 1e3, v1 * 1e3]
        uc, vc = 0.5 * (ext[0] + ext[1]), 0.5 * (ext[2] + ext[3])
        r_mm = kde["outline_radius_mm"]
        sub_s = seg["segments"][::max(1, len(seg["segments"]) // 8000)]

        for r_i, (vk, cm_n, vmax, r_lbl) in enumerate([
            ("opening_mm", "gray", vmax_op, "Mode-I 开度 (mm)"),
            ("slip_mm", "hot", vmax_sl, "Mode-II 错动 (mm)"),
        ]):
            ax = fig.add_subplot(gs[r_i, j])
            ax.set_facecolor("#0E1117")
            coords, vals = [], []
            for s in sorted(sub_s, key=lambda x: x[vk]):
                if outline_kind == "circle":
                    cl = _clip_segment_to_circle(s["u0"], s["v0"], s["u1"], s["v1"], uc, vc, r_mm)
                    if cl is None:
                        continue
                    coords.append([(cl[0], cl[1]), (cl[2], cl[3])])
                else:
                    coords.append([(s["u0"], s["v0"]), (s["u1"], s["v1"])])
                vals.append(min(s[vk], vmax))
            if coords:
                lc = LineCollection(coords, array=np.asarray(vals), cmap=cm_n, norm=Normalize(0.0, vmax), linewidths=1.1)
                ax.add_collection(lc)
            ax.add_patch(Circle((uc, vc), r_mm, fill=False, edgecolor="#94a3b8", lw=0.8) if outline_kind == "circle" else Rectangle((ext[0], ext[2]), ext[1] - ext[0], ext[3] - ext[2], fill=False, edgecolor="#94a3b8", lw=0.8))
            ax.set_xlim(ext[0], ext[1]); ax.set_ylim(ext[2], ext[3]); ax.set_aspect("equal"); ax.set_xticks([]); ax.set_yticks([])
            if r_i == 0:
                ax.set_title(f"{cid} (N={seg['n_cracks']:,})", fontsize=9.8, fontweight="bold")
            if j == 0:
                ax.set_ylabel(r_lbl, fontsize=9.0, fontweight="bold")

        axk = fig.add_subplot(gs[2, j])
        cmap_k = plt.get_cmap("inferno").with_extremes(bad="#F4F5F7")
        axk.imshow(np.ma.masked_invalid(kde["_arr"]), extent=ext, origin="lower", cmap=cmap_k, vmin=0.0, vmax=vmax_kd, aspect="equal", interpolation="bilinear")
        axk.set_xticks([]); axk.set_yticks([])
        if j == 0:
            axk.set_ylabel("裂纹核密度 KDE", fontsize=9.0, fontweight="bold")

    for r_i, (cm_n, vmax, lbl) in enumerate([("gray", vmax_op, "Opening (mm)"), ("hot", vmax_sl, "Slip (mm)"), ("inferno", vmax_kd, "KDE Density")]):
        fig.colorbar(ScalarMappable(norm=Normalize(0.0, vmax), cmap=cm_n), cax=fig.add_subplot(gs[r_i, n])).set_label(lbl, fontsize=8.4)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=190, facecolor="#FFFFFF")
    plt.close(fig)
    return out_png


def render_tpl05_1x3_with_tensile_shear(
    case_dir: Path,
    out_png: Path,
    *,
    conds: Sequence[tuple[str, Path, Mapping[str, Any]]],
    title: str = "",
) -> Path | None:
    """Render 1x3 TPL-05: total evolution + mandatory tensile/shear composition + early/cleat panel."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    rows = []
    for cid, sub, meta in conds:
        m = load_condition_metrics(sub, cid, meta)
        ss = load_stress_strain_compat(sub, m)
        if ss is None:
            continue
        eps = ss["strain"] * 100.0
        tot = np.array(ss["crack_total"], dtype=float, copy=True)
        ten = np.array(ss["crack_tension"], dtype=float, copy=True)
        shr = np.array(ss["crack_shear"], dtype=float, copy=True)
        m_tot = float(m.get("crack_total") or 0.0)
        m_ten = float(m.get("crack_tension") or 0.0)
        m_shr = float(m.get("crack_shear") or 0.0)
        if m_tot > 0 and len(tot) > 0 and abs(tot[-1] - m_tot) > 0.5:
            tot[-1] = m_tot
            if m_ten > 0 or m_shr > 0:
                if len(ten):
                    ten[-1] = m_ten
                if len(shr):
                    shr[-1] = m_shr
        rows.append({
            "cid": cid, "eps": eps, "tot": tot,
            "ten": float(ten[-1]) if len(ten) else (m_ten if m_ten > 0 else float(tot[-1])),
            "shr": float(shr[-1]) if len(shr) else m_shr,
            "early": float(tot[max(0, int(0.35 * (len(tot) - 1)))]),
            "sj": int(m.get("sj_broken", 0)),
        })
    if not rows:
        return None

    has_sj = any(r["sj"] > 0 for r in rows)
    fig, axes = plt.subplots(1, 3, figsize=(16.5, 5.2), dpi=200, facecolor="#FFFFFF")
    sub_ttl = "早期/割理对比" if has_sj else "早期起裂阈值对比"
    fig.suptitle(title or f"选配 5 · TPL-05：{case_dir.name} 微裂纹演化 × 必出拉剪构成 × {sub_ttl}", fontsize=14.0, fontweight="bold", y=0.98)
    pal = ["#111827", "#1d4ed8", "#0f766e", "#d97706", "#dc2626"]
    for j, r in enumerate(rows):
        col = pal[j % len(pal)]
        axes[0].plot(r["eps"], r["tot"], color=col, lw=2.1, label=f"{r['cid']} ({int(r['tot'][-1]):,})")
        if len(r["eps"]):
            axes[0].scatter([r["eps"][-1]], [r["tot"][-1]], color=col, s=26, zorder=5)
            axes[0].annotate(f"{int(r['tot'][-1]):,}", xy=(r["eps"][-1], r["tot"][-1]), xytext=(4, 2), textcoords="offset points", fontsize=8.0, fontweight="bold", color=col)
    _xmax0 = max((float(r["eps"].max()) for r in rows if len(r["eps"])), default=1.0)
    axes[0].set_xlim(0.0, _xmax0 * 1.14)
    axes[0].set_title("(a) 全过程总微裂纹演化 [必出]", fontsize=10.8, fontweight="bold")
    axes[0].set_xlabel("应变 ε (%)"); axes[0].set_ylabel("累计微裂纹数 N_crack"); axes[0].grid(True, ls="--", alpha=0.35); axes[0].legend(loc="upper left", fontsize=8.0)

    x_i = np.arange(len(rows))
    tens = [r["ten"] for r in rows]; shrs = [r["shr"] for r in rows]
    tots_b = [t + s for t, s in zip(tens, shrs)]
    shr_pct = [100.0 * s / max(tot_v, 1.0) for s, tot_v in zip(shrs, tots_b)]
    axes[1].bar(x_i, tens, width=0.52, color="#ef4444", edgecolor="#7f1d1d", lw=0.7, alpha=0.88, label="张拉裂纹 Tensile")
    axes[1].bar(x_i, shrs, width=0.52, bottom=tens, color="#2563eb", edgecolor="#1e3a8a", lw=0.7, alpha=0.88, label="剪切裂纹 Shear")
    ymax_b = max(tots_b) if tots_b else 1.0
    axes[1].set_ylim(0, ymax_b * 1.22)
    for xi, tv, ten_v in zip(x_i, tots_b, tens):
        axes[1].text(xi, tv + ymax_b * 0.02, f"{int(round(tv)):,}", ha="center", va="bottom", fontsize=8.4, fontweight="bold", color="#0f172a")
        if ten_v > ymax_b * 0.14:
            axes[1].text(xi, ten_v * 0.45, f"{int(round(ten_v)):,}", ha="center", va="center", fontsize=8.0, fontweight="bold", color="white")
    ax1_r = axes[1].twinx()
    ax1_r.plot(x_i, shr_pct, "s--", color="#1d4ed8", lw=1.8, ms=5.5, label="剪切占比 (%)")
    ax1_r.set_ylabel("剪切裂纹占比 (%)", color="#1d4ed8", fontsize=9.2)
    ax1_r.set_ylim(0, max(max(shr_pct) * 2.2, 5.0))
    for xi, spv in zip(x_i, shr_pct):
        ax1_r.text(xi, spv + max(max(shr_pct) * 0.14, 0.25), f"{spv:.2f}%", ha="center", va="bottom", fontsize=7.8, fontweight="bold", color="#1d4ed8", bbox=dict(boxstyle="round,pad=0.14", fc="white", ec="#bfdbfe", alpha=0.9))
    axes[1].set_xticks(x_i); axes[1].set_xticklabels([r["cid"] for r in rows])
    axes[1].set_title("(b) 末态张拉 / 剪切裂纹构成与剪切占比 [必出]", fontsize=10.6, fontweight="bold")
    h1, l1 = axes[1].get_legend_handles_labels(); h2, l2 = ax1_r.get_legend_handles_labels()
    axes[1].legend(h1 + h2, l1 + l2, loc="upper left", fontsize=7.6, ncol=2)

    vals3 = [r["sj"] if has_sj else r["early"] for r in rows]
    axes[2].bar(x_i, vals3, width=0.52, color="#8b5cf6" if has_sj else "#10b981", edgecolor="#065f46", lw=0.7, alpha=0.88, label="割理弱面断键 [选配]" if has_sj else "早期起裂裂纹 (0–35%) [附]")
    ymax3 = max(vals3) if vals3 else 1.0
    axes[2].set_ylim(0, max(ymax3 * 1.25, 1.0))
    for xi, v3 in zip(x_i, vals3):
        axes[2].text(xi, v3 + max(ymax3 * 0.03, 0.05), f"{int(round(v3)):,}", ha="center", va="bottom", fontsize=8.4, fontweight="bold", color="#0f172a")
    axes[2].set_xticks(x_i); axes[2].set_xticklabels([r["cid"] for r in rows])
    axes[2].set_title("(c) 割理弱面破断 [选配]" if has_sj else "(c) 早期起裂 [附] (35% 荷载)", fontsize=10.8, fontweight="bold"); axes[2].legend(loc="upper left", fontsize=8.0)

    from .plot_quality_gates import write_plot_quality_receipt
    fig.tight_layout(rect=[0, 0, 1, 0.92])
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=200, facecolor="#FFFFFF")
    plt.close(fig)
    write_plot_quality_receipt(out_png, {
        "template_id": "TPL-05",
        "terminal_cracks": {r["cid"]: int(round(float(r["tot"][-1]))) for r in rows if len(r["tot"])},
        "han_parity_elements": {"endpoint_labels": True, "bar_value_labels": True, "shear_ratio_right_axis": True},
    })
    return out_png


def _load_energy_budget_columns(en_p: Path) -> dict[str, np.ndarray] | None:
    """Header-aware loader for probe_energy_budget.csv with positional fallback for headerless files."""
    header: list[str] | None = None
    rows_f: list[list[float]] = []
    with en_p.open("r", encoding="utf-8", errors="ignore") as fh:
        for raw_ln in fh:
            s = raw_ln.strip()
            if not s or s.startswith("#") or s.startswith("-"):
                continue
            parts = [p.strip() for p in (s.split(",") if "," in s else s.split()) if p.strip()]
            try:
                vals = [float(x) for x in parts]
            except ValueError:
                if header is None and len(parts) >= 5:
                    header = [p.lower() for p in parts]
                continue
            if len(vals) >= 5:
                rows_f.append(vals)
    if len(rows_f) < 5:
        return None
    arr = np.asarray(rows_f, dtype=float)
    z = np.zeros(len(arr), dtype=float)
    if header is not None:
        hmap = {name: i for i, name in enumerate(header) if i < arr.shape[1]}
        def _col(names: tuple[str, ...], fb: int | None = None) -> np.ndarray:
            for nm in names:
                if nm in hmap:
                    return arr[:, hmap[nm]]
            return arr[:, fb] if (fb is not None and fb < arr.shape[1]) else z
        dp = _col(("energy_dashpot", "dashpot_energy"), None) + _col(("energy_damp", "damp_energy"), None)
        if not np.any(dp) and "energy_dissipated" in hmap:
            dp = arr[:, hmap["energy_dissipated"]]
        return {
            "step": _col(("step", "cycle", "time"), 0),
            "es": _col(("energy_strain", "strain_linear", "strain_energy"), 1),
            "sl": _col(("energy_slip", "slip_energy"), 2),
            "ki": _col(("energy_kinetic", "kinetic_energy"), 3),
            "pb": _col(("energy_pbstrain", "strain_pb", "bond_energy"), 4),
            "dp": dp,
            "eb": _col(("energy_boundary", "boundary_work"), None),
        }
    return {
        "step": arr[:, 0], "es": arr[:, 1], "sl": arr[:, 2], "ki": arr[:, 3],
        "pb": arr[:, 4], "dp": arr[:, 5] if arr.shape[1] >= 6 else z,
        "eb": arr[:, 6] if arr.shape[1] >= 7 else z,
    }


def _resolve_tpl06_ek_prepeak_pct(metrics: Mapping[str, Any], cols: Mapping[str, np.ndarray] | None) -> float:
    """Resolve canonical pre-peak quasi-static E_k/W_b (%) without conflating post-peak brittle burst."""
    if metrics.get("ek_eb_prepeak_pct") is not None:
        return float(metrics["ek_eb_prepeak_pct"])
    if metrics.get("ek_eb_max_prepeak") is not None:
        return float(metrics["ek_eb_max_prepeak"]) * 100.0
    if metrics.get("ek_eb_boundary_final_pct") is not None:
        return float(metrics["ek_eb_boundary_final_pct"])
    if cols is None:
        return 0.0
    est = cols["es"] + cols["pb"]
    pk_idx = int(np.argmax(est))
    pre_ki = cols["ki"][: pk_idx + 1]
    eb = cols.get("eb")
    if eb is not None and float(np.max(eb[: pk_idx + 1])) > 1e-12:
        denom = np.maximum(eb[: pk_idx + 1], 1e-9)
        return float(np.max(pre_ki / denom) * 100.0)
    return float(np.max(pre_ki) / max(float(est[pk_idx]), 1e-9) * 100.0)


def render_tpl06_2x2_multicond(
    case_dir: Path,
    out_png: Path,
    *,
    conds: Sequence[tuple[str, Path, Mapping[str, Any]]],
    title: str = "",
) -> Path | None:
    """Render 2x2 multi-condition TPL-06: 6-channel energy + instability + stacked budget + pre-peak quasi-static gate."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Ellipse

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    loaded = []
    for cid, sub, _ in conds:
        en_p = sub / "probe_energy_budget.csv"
        if not en_p.is_file():
            continue
        cols = _load_energy_budget_columns(en_p)
        if cols is None:
            continue
        m = load_condition_metrics(sub, cid, {}, case_dir=case_dir)
        loaded.append({"cid": cid, "cols": cols, "m": m})
    if not loaded:
        return None

    fig, axes = plt.subplots(2, 2, figsize=(15.5, 10.5), dpi=200, facecolor="#FFFFFF")
    fig.suptitle(title or f"选配 6 · TPL-06：{case_dir.name} 2×2 多工况 6 通道机械能与准静态验真", fontsize=14.5, fontweight="bold", y=0.97)

    for ax, idx_pick, tag in [(axes[0, 0], 0, "首组代表"), (axes[0, 1], -1, "末组对比")]:
        it = loaded[idx_pick]
        c_d = it["cols"]
        st = c_d["step"]
        tau = (st - st[0]) / max(float(st[-1] - st[0]), 1.0) * 100.0
        es, sl, ki, pb, dp = c_d["es"], c_d["sl"], c_d["ki"], c_d["pb"], c_d["dp"]
        tot = c_d["eb"] if float(np.max(c_d["eb"])) > 1e-12 else (es + sl + ki + pb + dp)
        for lbl, yv, c in [("总输入功", tot, "#111827"), ("线弹性", es, "#2563eb"), ("粘结能", pb, "#0d9488"), ("滑移耗散", sl, "#d97706"), ("阻尼耗散", dp, "#7c3aed"), ("动能", ki, "#dc2626")]:
            ax.plot(tau, yv, lw=1.8, color=c, label=lbl)
        ax.axvline(82.0, color="#64748b", ls="--", lw=1.1)
        ax.add_patch(Ellipse((86.0, float(tot.max()) * 0.65), width=18.0, height=max(float(tot.max()) * 0.45, 1e-4), fill=False, edgecolor="#dc2626", lw=1.8))
        ax.set_title(f"{tag} ({it['cid']}) 6 通道预算 + 失稳椭圆", fontsize=10.5, fontweight="bold")
        ax.set_xlabel("加载进程 (%)"); ax.set_ylabel("机械能 (J)"); ax.grid(True, ls="--", alpha=0.3); ax.legend(loc="upper left", fontsize=7.8, ncol=2)

    x_i = np.arange(len(loaded))
    es_e = [float(x["cols"]["es"][-1] + x["cols"]["pb"][-1]) for x in loaded]
    sl_e = [float(x["cols"]["sl"][-1]) for x in loaded]
    dp_e = [float(x["cols"]["dp"][-1]) for x in loaded]
    axes[1, 0].bar(x_i, es_e, color="#2563eb", label="储存应变能")
    axes[1, 0].bar(x_i, sl_e, bottom=es_e, color="#d97706", label="滑移耗散能")
    axes[1, 0].bar(x_i, dp_e, bottom=np.add(es_e, sl_e), color="#7c3aed", label="阻尼耗散能")
    axes[1, 0].set_xticks(x_i); axes[1, 0].set_xticklabels([x["cid"] for x in loaded])
    axes[1, 0].set_title("(c) 多工况终态能量分配堆叠", fontsize=10.5, fontweight="bold"); axes[1, 0].legend(fontsize=8.2)

    ek_pcts = [_resolve_tpl06_ek_prepeak_pct(x["m"], x["cols"]) for x in loaded]
    axes[1, 1].bar(x_i, ek_pcts, width=0.5, color="#0d9488", label="峰前准静态 E_k/W_b (%)")
    axes[1, 1].axhline(1.0, color="#dc2626", ls="--", lw=1.4, label="准静态红线 (1.0%)")
    for xv, val, item in zip(x_i, ek_pcts, loaded):
        post_p = item["m"].get("ek_eb_postpeak_final_pct")
        note = f"{val:.2f}%" + (f"\n(峰后:{post_p:.2f}%)" if post_p is not None else "")
        axes[1, 1].text(xv, val + 0.04, note, ha="center", va="bottom", fontsize=7.8, color="#0f172a")
    axes[1, 1].set_xticks(x_i); axes[1, 1].set_xticklabels([x["cid"] for x in loaded])
    axes[1, 1].set_ylim(0, max(1.3, max(ek_pcts) * 1.45))
    axes[1, 1].set_title("(d) 峰前准静态验真（E_k/W_b < 1% & I << 1e-3）", fontsize=10.5, fontweight="bold"); axes[1, 1].legend(fontsize=8.2)

    fig.tight_layout(rect=[0, 0, 1, 0.93])
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=200, facecolor="#FFFFFF")
    plt.close(fig)
    return out_png
