"""Study-focused post-processing presets, GUI-first boundary & 3-row visual paper parity board."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

PAPER_REPRO_PROTOCOL: dict[str, Any] = {
    "gui_native_first_rule": (
        "All single-case 3c+2curve, native Y=0 clip slices, fragment compute, and table-imported curve overlays "
        "MUST be rendered in native PFC/FLAC GUI; external Python is strictly for multi-case/multi-stage panel_grid "
        "stitching, 3-row paper parity boards, and statistical/inversion monitors."
    ),
    "background_all_monitors_foreground_selected_cap": 2,
    "pareto_rel_err_tol_pct": 30.0,
    "pareto_rel_err_target_band_pct": (20.0, 30.0),
    "thesis_core_rel_err_tol_pct": 10.0,
    "three_row_board_rows": (
        "Row 1: Paper original figures (aligned views/cuts)",
        "Row 2: Local 3D/2D reproduced figures (matched views/slices/locked colorbars)",
        "Row 3: Graphical accuracy delta & advantage charts (bar/Pareto band/dumbbell, zero prose paragraphs)",
    ),
}

POST_PROCESS_RECIPES: dict[str, dict[str, Any]] = {
    "moisture_diffusion_ucs": {
        "name": "moisture_diffusion_ucs",
        "title_zh": "水-岩扩散 / 浸水单轴与转区研究",
        "gui_native_first": ["3c_2curve", "slice_y0_water_content", "slice_y0_pb_coh", "slice_y0_fragments"],
        "python_stitch_when_needed": ["panel_grid_1xN_locked_colorbar", "paper_parity_3row_board"],
        "always_compute_monitors": ["ae", "rose_3d", "sff", "energy"],
        "default_render_modules": ["ae", "rose_3d"],
    },
    "triaxial_pillar_coupling": {
        "name": "triaxial_pillar_coupling",
        "title_zh": "围压三轴 / FLAC3D-PFC3D 嵌入式煤柱耦合",
        "gui_native_first": ["3c_2curve", "slice_y0_szz_elastic_core", "peeled_crack_band"],
        "python_stitch_when_needed": ["panel_grid_confining_or_immersion_series"],
        "always_compute_monitors": ["ae", "rose_3d", "sff", "energy"],
        "default_render_modules": ["rose_3d", "ae"],
    },
    "brazilian_fracture_indentation": {
        "name": "brazilian_fracture_indentation",
        "title_zh": "巴西劈裂 / 割理倾角 / 局部压痕破坏",
        "gui_native_first": ["3c_2curve", "peeled_crack_initiation", "principal_stress_contour"],
        "python_stitch_when_needed": ["panel_grid_angle_or_moisture_series"],
        "always_compute_monitors": ["ae", "kde", "crosshair", "energy"],
        "default_render_modules": ["kde", "ae"],
    },
    "slope_seepage_coupling": {
        "name": "slope_seepage_coupling",
        "title_zh": "边坡耦合 / 流固渗流与滑带演化",
        "gui_native_first": ["3c_2curve", "pore_pressure_slice", "slip_surface_cracks"],
        "python_stitch_when_needed": ["panel_grid_stage_evolution"],
        "always_compute_monitors": ["ae", "stereonet", "energy", "rose_3d"],
        "default_render_modules": ["stereonet", "energy"],
    },
}


def resolve_study_preset(preset_name: str) -> dict[str, Any]:
    if preset_name not in POST_PROCESS_RECIPES:
        raise ValueError(f"Unknown study_preset '{preset_name}'; valid={sorted(POST_PROCESS_RECIPES.keys())}")
    return dict(POST_PROCESS_RECIPES[preset_name])


def compute_pareto_error_bands(pareto_tol_pct: float) -> list[dict[str, Any]]:
    """Compute strictly monotonic non-inverted error tolerance bands for PAR-01 Row 3b."""
    tol = max(float(pareto_tol_pct), 1.0)
    if tol <= 10.0:
        return [
            {"ymin": 0.0, "ymax": tol, "color": "#E8F5E9", "alpha": 0.85, "label": f"精标带 (<={tol:g}%)"},
            {"ymin": tol, "ymax": 10.0, "color": "#FFF8E1", "alpha": 0.75, "label": "工程可接受带 (<=10%)"},
        ]
    return [
        {"ymin": 0.0, "ymax": 10.0, "color": "#E8F5E9", "alpha": 0.85, "label": "精标带 (<=10%)"},
        {"ymin": 10.0, "ymax": tol, "color": "#FFF8E1", "alpha": 0.75, "label": f"帕累托可接受带 (<={tol:g}%)"},
    ]


def render_paper_parity_3row_board(
    *,
    title: str,
    row1_paper: Sequence[dict[str, str]],
    row2_sim: Sequence[dict[str, str]],
    metrics_compare: Sequence[dict[str, Any]],
    capability_deltas: Sequence[dict[str, Any]],
    out_png: str | Path,
    metric_unit: str = "MPa",
    pareto_tol_pct: float = 30.0,
    strict_pair: bool = True,
) -> dict[str, Any]:
    """Render a 2400x1800 3-row visual paper-parity board with 1:1 column alignment guard."""
    if strict_pair:
        if len(row1_paper) != len(row2_sim):
            raise ValueError(f"1:1 pairing violation: len(row1_paper)={len(row1_paper)} != len(row2_sim)={len(row2_sim)}")
        for idx, (p_it, s_it) in enumerate(zip(row1_paper, row2_sim)):
            pf, sf = p_it.get("fig_id"), s_it.get("fig_id")
            if pf and sf and str(pf) != str(sf):
                raise ValueError(f"1:1 pairing mismatch at col {idx}: paper fig_id={pf!r} != sim fig_id={sf!r}")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.gridspec as gridspec
    import matplotlib.image as mpimg
    import matplotlib.pyplot as plt
    import numpy as np

    from ..plot.pub_font_style import apply_tnr_ticks, configure_pub_tnr_cjk_fonts
    configure_pub_tnr_cjk_fonts()

    n_cols = max(len(row1_paper), len(row2_sim), 1)
    fig = plt.figure(figsize=(16.0, 12.0), dpi=150, facecolor="#FBF8F3")
    fig.suptitle(title, fontsize=15.5, fontweight="bold", y=0.982, color="#2C241B")
    outer = gridspec.GridSpec(3, 1, height_ratios=[1.05, 1.05, 1.0], hspace=0.24, left=0.05, right=0.975, top=0.935, bottom=0.055)

    def _draw_image_row(gs_slot, items: Sequence[dict[str, str]], row_tag: str, accent: str) -> None:
        sub = gridspec.GridSpecFromSubplotSpec(1, n_cols, subplot_spec=gs_slot, wspace=0.22)
        for idx in range(n_cols):
            ax = fig.add_subplot(sub[0, idx])
            ax.set_facecolor("#FFFFFF")
            for sp in ax.spines.values():
                sp.set_edgecolor(accent)
                sp.set_linewidth(1.3)
            ax.set_xticks([])
            ax.set_yticks([])
            if idx < len(items):
                it = items[idx]
                p = Path(it["path"])
                if p.is_file():
                    from ..plot.paper_archetypes import _attach_paper_cbar, _trim_white_border
                    ax.imshow(_trim_white_border(mpimg.imread(str(p)), pad_px=4))
                    if it.get("cbar"):
                        cb = it["cbar"]
                        _attach_paper_cbar(
                            fig, ax,
                            vmin=float(cb.get("vmin", 0.0)), vmax=float(cb.get("vmax", 1.0)),
                            label=str(cb.get("label", "")), fmt=str(cb.get("fmt", "{:.2f}")),
                            cmap_name=str(cb.get("cmap", "jet")),
                        )
                else:
                    ax.text(0.5, 0.5, f"Missing: {p.name}", ha="center", va="center", fontsize=10, color="#B71C1C")
                prefix = f"{row_tag} | " if idx == 0 else ""
                ax.set_title(f"{prefix}{it.get('label', p.stem)}", fontsize=10.2, fontweight="bold", color="#2C241B", pad=20 if it.get("cbar") else 6)
            else:
                ax.axis("off")

    _draw_image_row(outer[0], row1_paper, "Row 1 论文原图", "#5D6D7E")
    _draw_image_row(outer[1], row2_sim, "Row 2 本机复现", "#B87333")

    # Row 3: 3 graphical quantitative & capability delta panels (zero prose blocks)
    sub3 = gridspec.GridSpecFromSubplotSpec(1, 3, subplot_spec=outer[2], width_ratios=[1.0, 1.0, 1.05], wspace=0.52)
    ax_bar = fig.add_subplot(sub3[0, 0])
    ax_err = fig.add_subplot(sub3[0, 1])
    ax_cap = fig.add_subplot(sub3[0, 2])
    for ax in (ax_bar, ax_err, ax_cap):
        ax.set_facecolor("#FFFFFF")

    labels = [str(m["label"]) for m in metrics_compare]
    p_vals = [float(m["paper"]) for m in metrics_compare]
    s_vals = [float(m["sim"]) for m in metrics_compare]
    errs = [round(abs(s - p) / max(abs(p), 1e-9) * 100.0, 2) for p, s in zip(p_vals, s_vals)]
    xs = np.arange(len(labels))
    w = 0.36
    ax_bar.bar(xs - w / 2, p_vals, width=w, color="#5C768D", label="论文原值")
    ax_bar.bar(xs + w / 2, s_vals, width=w, color="#C87A3B", label="本机实测")
    ymax = max(p_vals + s_vals, default=1.0)
    for i, (pv, sv, er) in enumerate(zip(p_vals, s_vals, errs)):
        ax_bar.text(i + w / 2, sv + 0.02 * ymax, f"{er:.1f}%", ha="center", va="bottom", fontsize=8.5, fontweight="bold", color="#7E3F12")
    ax_bar.set_xticks(xs)
    ax_bar.set_xticklabels(labels, fontsize=8.8, rotation=12)
    ax_bar.set_ylim(0, ymax * 1.34)
    ax_bar.set_ylabel(f"核心指标 ({metric_unit})", fontsize=9.5)
    ax_bar.set_title("Row 3a | 论文 vs 本机定量对照", fontsize=10.5, fontweight="bold", pad=6)
    ax_bar.legend(loc="upper right", fontsize=8.5, frameon=True)
    ax_bar.grid(axis="y", linestyle="--", alpha=0.35)

    # Panel 3b: Pareto tolerance band + relative error curve
    bands = compute_pareto_error_bands(pareto_tol_pct)
    for b in bands:
        ax_err.axhspan(b["ymin"], b["ymax"], color=b["color"], alpha=b["alpha"], label=b["label"])
    ax_err.axhline(pareto_tol_pct, color="#C62828", linestyle="--", linewidth=1.2)
    ax_err.plot(xs, errs, "-o", color="#8D4E2A", linewidth=2.0, markersize=6.5)
    for i, er in enumerate(errs):
        ax_err.text(i, er + 0.55, f"{er:.1f}%", ha="center", va="bottom", fontsize=8.5, fontweight="bold", color="#4E2A14")
    ax_err.set_xticks(xs)
    ax_err.set_xticklabels(labels, fontsize=8.8, rotation=12)
    top_band = max(b["ymax"] for b in bands)
    ax_err.set_ylim(0, max(max(errs, default=10.0) * 1.35, top_band + 2.5))
    ax_err.set_ylabel("相对误差 (%)", fontsize=9.5)
    ax_err.set_title("Row 3b | 相对误差与帕累托红线", fontsize=10.5, fontweight="bold", pad=6)
    ax_err.legend(loc="upper right", fontsize=8.0, frameon=True)
    ax_err.grid(axis="y", linestyle="--", alpha=0.35)

    # Panel 3c: Capability dumbbell chart (advantage vs gap)
    axes_lbl = [str(c["axis"]) for c in capability_deltas]
    ps = [float(c["paper_score"]) * 100.0 for c in capability_deltas]
    ss = [float(c["sim_score"]) * 100.0 for c in capability_deltas]
    ys = np.arange(len(axes_lbl))
    for y, psc, ssc in zip(ys, ps, ss):
        col = "#2E7D32" if ssc >= psc - 2.0 else "#C62828"
        ax_cap.plot([psc, ssc], [y, y], color=col, linewidth=2.6, alpha=0.85, zorder=2)
    ax_cap.scatter(ps, ys, s=55, color="#5C768D", label="论文基线", zorder=3)
    ax_cap.scatter(ss, ys, s=65, color="#C87A3B", marker="D", label="本机 3D 平台", zorder=4)
    ax_cap.set_yticks(ys)
    ax_cap.set_yticklabels(axes_lbl, fontsize=8.8)
    ax_cap.set_xlim(0, 108)
    ax_cap.set_xlabel("能力/完备度评分 (%)", fontsize=9.5)
    ax_cap.set_title("Row 3c | 优势(绿) vs 短板(红)哑铃图", fontsize=10.5, fontweight="bold", pad=6)
    ax_cap.legend(loc="lower right", fontsize=8.0, frameon=True)
    ax_cap.grid(axis="x", linestyle="--", alpha=0.35)
    ax_cap.invert_yaxis()
    apply_tnr_ticks(fig)
    out_p = Path(out_png)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=150)
    plt.close(fig)
    raw_errs = [abs(s - p) / max(abs(p), 1e-12) * 100.0 for p, s in zip(p_vals, s_vals)]
    return {
        "ok": True,
        "out_png": str(out_p),
        "n_paper_figs": len(row1_paper),
        "n_sim_figs": len(row2_sim),
        "max_rel_err_pct": max(errs, default=0.0),
        "within_pareto_tol": bool(raw_errs) and all(e <= pareto_tol_pct for e in raw_errs),
    }


_UNIT_FAMILIES: dict[str, tuple[str, float]] = {
    "pa": ("stress", 1.0e-6),
    "kpa": ("stress", 1.0e-3),
    "mpa": ("stress", 1.0),
    "gpa": ("stress", 1.0e3),
    "fraction": ("dimensionless", 1.0),
    "-": ("dimensionless", 1.0),
    "1": ("dimensionless", 1.0),
    "%": ("dimensionless", 0.01),
    "pct": ("dimensionless", 0.01),
    "rad": ("angle", 1.0),
    "deg": ("angle", 3.141592653589793 / 180.0),
    "mm": ("length", 1.0e-3),
    "cm": ("length", 1.0e-2),
    "m": ("length", 1.0),
}


def _unit_scale(src_unit: str, dst_unit: str) -> float:
    su = (src_unit or "-").strip().lower()
    du = (dst_unit or "-").strip().lower()
    if su == du:
        return 1.0
    if su not in _UNIT_FAMILIES or du not in _UNIT_FAMILIES:
        raise ValueError(f"Unsupported unit conversion: {src_unit!r} -> {dst_unit!r}")
    sfam, sscale = _UNIT_FAMILIES[su]
    dfam, dscale = _UNIT_FAMILIES[du]
    if sfam != dfam:
        raise ValueError(f"Incompatible unit families: {src_unit!r} ({sfam}) vs {dst_unit!r} ({dfam})")
    return sscale / dscale


def parse_pfc9_tab(tab_path: str | Path) -> list[tuple[float, float]]:
    """Parse an Itasca PFC9/FLAC9 .tab file into sorted (x, y) float pairs."""
    pts: list[tuple[float, float]] = []
    for ln in Path(tab_path).read_text(encoding="utf-8", errors="replace").splitlines():
        parts = ln.strip().split()
        if len(parts) != 2:
            continue
        try:
            pts.append((float(parts[0]), float(parts[1])))
        except ValueError:
            continue
    return sorted(pts, key=lambda p: p[0])


def _interp_linear(xs: Sequence[float], ys: Sequence[float], grid: Sequence[float]) -> list[float]:
    pairs = sorted(zip(xs, ys), key=lambda p: p[0])
    px = [p[0] for p in pairs]
    py = [p[1] for p in pairs]
    out: list[float] = []
    for gx in grid:
        if gx <= px[0]:
            out.append(float(py[0]))
            continue
        if gx >= px[-1]:
            out.append(float(py[-1]))
            continue
        for i in range(len(px) - 1):
            if px[i] <= gx <= px[i + 1]:
                dx = px[i + 1] - px[i]
                t = ((gx - px[i]) / dx) if dx > 1e-15 else 0.0
                out.append(float(py[i] + t * (py[i + 1] - py[i])))
                break
    return out


def align_and_compare_three_way(
    *,
    theory_points: Sequence[tuple[float, float]],
    sim_points: Sequence[tuple[float, float]],
    exp_points: Sequence[tuple[float, float]] | None = None,
    x_units: tuple[str, str, str] = ("fraction", "fraction", "fraction"),
    y_units: tuple[str, str, str] = ("MPa", "MPa", "MPa"),
    target_x_unit: str = "fraction",
    target_y_unit: str = "MPa",
    n_grid: int = 50,
) -> dict[str, Any]:
    """Normalize units, linearly interpolate onto shared x-grid, and compute 3-way quantitative parity."""
    import math

    if len(theory_points) < 2 or len(sim_points) < 2:
        raise ValueError("theory_points and sim_points require >=2 points for aligned comparison")

    def _norm(pts: Sequence[tuple[float, float]], xu: str, yu: str) -> list[tuple[float, float]]:
        sx = _unit_scale(xu, target_x_unit)
        sy = _unit_scale(yu, target_y_unit)
        return sorted([(float(x) * sx, float(y) * sy) for x, y in pts], key=lambda p: p[0])

    t_norm = _norm(theory_points, x_units[0], y_units[0])
    s_norm = _norm(sim_points, x_units[1], y_units[1])
    e_norm = _norm(exp_points, x_units[2], y_units[2]) if exp_points and len(exp_points) >= 2 else None

    mins = [t_norm[0][0], s_norm[0][0]] + ([e_norm[0][0]] if e_norm else [])
    maxs = [t_norm[-1][0], s_norm[-1][0]] + ([e_norm[-1][0]] if e_norm else [])
    x_lo, x_hi = max(mins), min(maxs)
    if x_hi <= x_lo:
        raise ValueError(f"No overlapping normalized x-domain across series: [{x_lo}, {x_hi}]")

    n = max(int(n_grid), 5)
    grid = [x_lo + (x_hi - x_lo) * i / (n - 1) for i in range(n)]
    ty = _interp_linear([p[0] for p in t_norm], [p[1] for p in t_norm], grid)
    sy = _interp_linear([p[0] for p in s_norm], [p[1] for p in s_norm], grid)
    ey = _interp_linear([p[0] for p in e_norm], [p[1] for p in e_norm], grid) if e_norm else None

    def _raw_domain_vals(pts: list[tuple[float, float]]) -> list[float]:
        return [y for x, y in pts if x_lo - 1e-12 <= x <= x_hi + 1e-12]

    def _errs(a: list[float], b: list[float], raw_a: list[float] | None = None, raw_b: list[float] | None = None) -> tuple[float, float, float]:
        diffs = [ai - bi for ai, bi in zip(a, b)]
        rmse = math.sqrt(sum(d * d for d in diffs) / len(diffs))
        mae = sum(abs(d) for d in diffs) / len(diffs)
        pa = max(raw_a, key=abs) if raw_a else max(a, key=abs)
        pb = max(raw_b, key=abs) if raw_b else max(b, key=abs)
        peak_rel = (abs(pa - pb) / max(abs(pb), 1e-12)) * 100.0
        return round(rmse, 5), round(mae, 5), round(peak_rel, 3)

    t_raw_dom = _raw_domain_vals(t_norm)
    s_raw_dom = _raw_domain_vals(s_norm)
    e_raw_dom = _raw_domain_vals(e_norm) if e_norm is not None else None
    st_rmse, st_mae, st_peak = _errs(sy, ty, s_raw_dom, t_raw_dom)
    res: dict[str, Any] = {
        "ok": True,
        "target_x_unit": target_x_unit,
        "target_y_unit": target_y_unit,
        "x_domain": [round(x_lo, 6), round(x_hi, 6)],
        "grid_x": grid,
        "theory_y": ty,
        "sim_y": sy,
        "exp_y": ey,
        "exp_scatter": e_norm,
        "sim_vs_theory_rmse": st_rmse,
        "sim_vs_theory_mae": st_mae,
        "sim_vs_theory_peak_rel_err_pct": st_peak,
    }
    if ey is not None:
        se_rmse, se_mae, se_peak = _errs(sy, ey, s_raw_dom, e_raw_dom)
        te_rmse, te_mae, te_peak = _errs(ty, ey, t_raw_dom, e_raw_dom)
        res.update({
            "sim_vs_exp_rmse": se_rmse,
            "sim_vs_exp_mae": se_mae,
            "sim_vs_exp_peak_rel_err_pct": se_peak,
            "theory_vs_exp_rmse": te_rmse,
            "theory_vs_exp_mae": te_mae,
            "theory_vs_exp_peak_rel_err_pct": te_peak,
        })
    return res


def render_three_way_parity_overlay(
    aligned: dict[str, Any],
    *,
    title: str,
    xlabel: str,
    ylabel: str,
    out_png: str | Path,
) -> dict[str, Any]:
    """Render publication-grade Theory (.tab) x Simulation x Experiment 3-way overlay figure."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from ..plot.pub_font_style import apply_tnr_ticks, configure_pub_tnr_cjk_fonts

    configure_pub_tnr_cjk_fonts()
    fig, ax = plt.subplots(figsize=(7.4, 4.8), dpi=220, facecolor="#FFFFFF")
    ax.set_facecolor("#FCFBF8")
    gx = aligned["grid_x"]
    ax.plot(gx, aligned["theory_y"], "--", color="#0072B2", linewidth=2.2, label="Analytical Theory (.tab)")
    ax.plot(gx, aligned["sim_y"], "-", color="#D55E00", linewidth=2.2, label="Simulation")
    if aligned.get("exp_scatter"):
        ex, ey = zip(*aligned["exp_scatter"])
        ax.scatter(ex, ey, s=48, color="#2C241B", marker="o", zorder=5, label="Experimental Truth")

    lines = [
        f"Sim vs Theory RMSE = {aligned['sim_vs_theory_rmse']:.3g} {aligned['target_y_unit']}",
        f"Sim vs Theory Peak Err = {aligned['sim_vs_theory_peak_rel_err_pct']:.2f}%",
    ]
    if "sim_vs_exp_peak_rel_err_pct" in aligned:
        lines.append(f"Sim vs Exp Peak Err = {aligned['sim_vs_exp_peak_rel_err_pct']:.2f}%")
    ax.text(
        0.03, 0.05, "\n".join(lines),
        transform=ax.transAxes, fontsize=8.8, va="bottom", ha="left",
        bbox={"boxstyle": "round,pad=0.35", "facecolor": "#FFFFFF", "edgecolor": "#CBD5E1", "alpha": 0.92},
    )
    ax.set_title(title, fontsize=11.8, fontweight="bold", pad=10, color="#1F2937")
    ax.set_xlabel(xlabel, fontsize=10.5, color="#1F2937")
    ax.set_ylabel(ylabel, fontsize=10.5, color="#1F2937")
    ax.grid(True, linestyle="--", alpha=0.28, color="#94A3B8")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.legend(loc="best", frameon=True, framealpha=0.92, fontsize=9.0)
    fig.tight_layout(pad=1.2)
    apply_tnr_ticks(fig)

    out_p = Path(out_png)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=220)
    plt.close(fig)
    return {"ok": True, "out_png": str(out_p), "size_bytes": out_p.stat().st_size}
