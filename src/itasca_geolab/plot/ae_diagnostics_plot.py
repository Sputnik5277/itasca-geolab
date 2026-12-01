"""Deterministic 3D moment-tensor AE, rolling b-value precursor & zero-random RA-AF 4-panel plotter."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Sequence

from .pub_font_style import apply_tnr_ticks, configure_pub_tnr_cjk_fonts
from ..monitor.ae_statistics import (
    compute_aki_mle_b,
    compute_deterministic_ra_af,
    compute_lsq_b,
    compute_rolling_b_precursor,
)


def build_ae_diagnostics_spec(
    events: Sequence[dict[str, Any]],
    *,
    case_label: str,
    window: int = 80,
    step: int = 20,
) -> dict[str, Any]:
    """Build deterministic analytics bundle for 4-panel AE diagnostic figure (zero random)."""
    mags = [float(e["mw"]) for e in events]
    b_mle = compute_aki_mle_b(mags)
    b_lsq, r2 = compute_lsq_b(mags)
    rolling = compute_rolling_b_precursor(events, window=window, step=step, x_key="tau_mean")
    ra_af = compute_deterministic_ra_af(events)
    ordered = sorted(events, key=lambda e: float(e.get("tau_mean", 0.0)))
    cum_m0 = []
    running = 0.0
    for ev in ordered:
        running += max(float(ev.get("m0", 0.0)), 0.0)
        cum_m0.append((float(ev.get("tau_mean", 0.0)), running, ev.get("stress_mpa")))
    return {
        "case_label": case_label,
        "n_events": len(events),
        "b_mle": b_mle,
        "b_lsq": b_lsq,
        "b_lsq_r2": r2,
        "rolling_b": rolling,
        "ra_af": ra_af,
        "cum_m0_series": cum_m0,
        "magnitudes": mags,
    }


def render_ae_diagnostics_figure(
    primary_spec: dict[str, Any],
    *,
    compare_specs: Sequence[dict[str, Any]] = (),
    out_png: str | Path,
    suptitle: str | None = None,
    stress_series: tuple[Sequence[float], Sequence[float]] | None = None,
    stress_ylabel: str = r"轴向压应力 $\sigma$ (MPa · 压正)",
    stress_label: str = r"应力 $\sigma$ (MPa)",
    log_m0: bool = False,
) -> dict[str, Any]:
    """Render 2400x1600 2x2 publication-grade AE diagnostic dashboard."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    configure_pub_tnr_cjk_fonts()

    fig, axes = plt.subplots(2, 2, figsize=(12.0, 8.0), dpi=200)
    has_wf = bool((primary_spec.get("ra_af") or {}).get("has_waveform", False))
    eff_title = suptitle or (
        "3D 矩张量 AE 演化、滑动 b 值前兆与实测波形 RA-AF 机制诊断"
        if has_wf else
        "3D 矩张量 AE 演化、滑动 b 值前兆与 Feignier-Young R-Mw 震源机制诊断"
    )
    fig.suptitle(eff_title, fontsize=15, fontweight="bold", y=0.975)

    # Panel (a): Normalized loading tau vs Stress (MPa) & Cumulative M0 (N*m)
    ax_a = axes[0][0]
    ser = primary_spec["cum_m0_series"]
    taus = [p[0] for p in ser]
    cm0 = [p[1] for p in ser]
    stresses = [p[2] for p in ser if p[2] is not None]
    pos_cm0 = [v for v in cm0 if v > 0.0]
    m0_floor = max(min(pos_cm0) * 0.25, 1e-18) if pos_cm0 else 1e-12
    plot_cm0 = [max(v, m0_floor) for v in cm0] if log_m0 else cm0
    l1 = ax_a.plot(taus, plot_cm0, color="#1565C0", linewidth=2.2, label=r"累计标量矩 $\Sigma M_0$ (N·m)")
    ax_a.set_xlabel("归一化加载进程 τ (0→1)", fontsize=11)
    ax_a.set_ylabel(r"累计地震矩 $\Sigma M_0$ (N·m)" + (" [对数]" if log_m0 else ""), color="#1565C0", fontsize=11)
    ax_a.tick_params(axis="y", labelcolor="#1565C0")
    if plot_cm0:
        if log_m0:
            ax_a.set_yscale("log")
            ax_a.set_ylim(max(min(plot_cm0) * 0.5, 1e-18), max(plot_cm0) * 4.0)
        else:
            ax_a.set_ylim(0, max(plot_cm0) * 1.30)
    ax_a.grid(True, linestyle="--", alpha=0.35)
    lines = list(l1)
    has_stress = False
    if stress_series is not None and len(stress_series[0]) > 1 and len(stress_series[0]) == len(stress_series[1]):
        s_taus, s_vals = list(stress_series[0]), [float(v) for v in stress_series[1]]
        ax_a2 = ax_a.twinx()
        l2 = ax_a2.plot(s_taus, s_vals, color="#111111", linewidth=2.0, linestyle="-", label=stress_label)
        ax_a2.set_ylabel(stress_ylabel, color="#111111", fontsize=11)
        ax_a2.set_ylim(0, max(max(s_vals), 1e-3) * 1.28)
        lines.extend(l2)
        has_stress = True
    elif len(stresses) == len(taus) and stresses:
        ax_a2 = ax_a.twinx()
        l2 = ax_a2.plot(taus, stresses, color="#111111", linewidth=1.8, linestyle="-", label=stress_label)
        ax_a2.set_ylabel(stress_ylabel, color="#111111", fontsize=11)
        ax_a2.set_ylim(0, max(stresses) * 1.30)
        lines.extend(l2)
        has_stress = True
    ax_a.legend(lines, [ln.get_label() for ln in lines], loc="upper left", ncol=1, fontsize=8.8, frameon=True, framealpha=0.95)
    a_title = (
        f"(a) {primary_spec['case_label']} 应力-$\\Sigma M_0$ 耦合（N={primary_spec['n_events']:,} 事件）"
        if has_stress else
        f"(a) {primary_spec['case_label']} 累计标量矩 $\\Sigma M_0$ 演化（N={primary_spec['n_events']:,} 事件）"
    )
    ax_a.set_title(a_title, fontsize=11.5, fontweight="bold")

    # Panel (b): Rolling b-value precursor across regimes with Q25 warning threshold
    ax_b = axes[0][1]
    palette = ["#111111", "#1565C0", "#2E7D32", "#8E24AA", "#EF6C00"]
    all_specs = [primary_spec] + list(compare_specs)
    max_b = 1.0
    for idx, sp in enumerate(all_specs):
        pts = sp["rolling_b"]["points"]
        if not pts:
            continue
        bx = [p["x"] for p in pts]
        by = [p["b_value"] for p in pts]
        max_b = max(max_b, max(by))
        ax_b.plot(
            bx, by, marker="o", markersize=3.5, linewidth=2.0,
            color=palette[idx % len(palette)],
            label=f"{sp['case_label']} (MLE b={sp['b_mle']['b_value']:.2f}±{sp['b_mle']['sigma_b']:.2f})",
        )
    q25 = primary_spec["rolling_b"]["warning_threshold_q25"]
    if q25 is not None:
        ax_b.axhline(q25, color="#C62828", linestyle="--", linewidth=1.6, label=f"前兆警戒线 Q25={q25:.2f}")
    ax_b.set_ylim(0, max_b * 1.36)
    ax_b.set_xlabel("归一化加载进程 τ (0→1)", fontsize=11)
    ax_b.set_ylabel("Aki MLE b 值（无量纲）", fontsize=11)
    ax_b.set_title("(b) 滑动窗 b 值前兆演化（Aki MLE + Shi-Bolt 解析误差）", fontsize=12, fontweight="bold")
    if ax_b.get_legend_handles_labels()[0]:
        ax_b.legend(loc="upper left", ncol=1, fontsize=8.4, frameon=True, framealpha=0.95)
    ax_b.grid(True, linestyle="--", alpha=0.35)

    # Panel (c): True waveform RA-AF if waveform data present; else true-physics Feignier-Young R vs Mw
    ax_c = axes[1][0]
    ra_info = primary_spec["ra_af"]
    pts = ra_info["points"]
    stride = max(1, len(pts) // 2500)
    sub = pts[::stride]
    ctau = [p["tau_mean"] for p in sub]
    sizes = [12.0 + 18.0 * max(0.0, p["mw"] + 6.5) for p in sub]
    if ra_info.get("has_waveform", False):
        ras = [p["ra"] for p in sub]
        afs = [p["af"] for p in sub]
        sc = ax_c.scatter(ras, afs, c=ctau, s=sizes, cmap="viridis", alpha=0.72, edgecolors="none")
        x_max = max(ras) * 1.05 if ras else 300.0
        b_int = ra_info["boundary"]["intercept"]
        b_slp = ra_info["boundary"]["slope"]
        ax_c.plot([0.0, x_max], [b_int, max(0.0, b_int - b_slp * x_max)], color="#111111", linestyle="--", linewidth=1.8, label=f"AF={b_int:.0f}-{b_slp:.2f}·RA")
        ax_c.set_xlim(0, x_max)
        ax_c.set_ylim(0, max(max(afs) * 1.12 if afs else 120.0, b_int * 1.15))
        ax_c.set_xlabel("RA 值（实测波形 · ms/V）", fontsize=11)
        ax_c.set_ylabel("AF 值（实测波形 · kHz）", fontsize=11)
        ax_c.set_title(
            f"(c) 实测波形 RA-AF 机制判别（张拉 {ra_info['tensile_pct']:.1f}%）",
            fontsize=12, fontweight="bold",
        )
    else:
        mws = [p["mw"] for p in sub]
        rvals = [p["r_val"] for p in sub]
        sc = ax_c.scatter(mws, rvals, c=ctau, s=sizes, cmap="viridis", alpha=0.72, edgecolors="none")
        ax_c.axhline(30.0, color="#C62828", linestyle="--", linewidth=1.5, label="张拉/混合界线 R=+30%")
        ax_c.axhline(-30.0, color="#1565C0", linestyle=":", linewidth=1.5, label="混合/压剪界线 R=-30%")
        ax_c.axhspan(30.0, 105.0, color="#FFEBEE", alpha=0.28, zorder=0)
        ax_c.axhspan(-105.0, -30.0, color="#E3F2FD", alpha=0.28, zorder=0)
        ax_c.set_ylim(-105.0, 105.0)
        ax_c.set_xlabel(r"矩震级 $M_w$（Hanks-Kanamori）", fontsize=11)
        ax_c.set_ylabel("Feignier-Young 机制比 R（%）", fontsize=11)
        reg = ra_info.get("r_regime") or {}
        ax_c.set_title(
            f"(c) 矩张量震源机制 R-Mw（张拉 {reg.get('tensile_pct', 0.0):.1f}% | 混合 {reg.get('mixed_pct', 0.0):.1f}% | 压剪 {reg.get('shear_implosive_pct', 0.0):.1f}%）",
            fontsize=11.2, fontweight="bold",
        )
    ax_c.legend(loc="upper right", fontsize=9.0, frameon=True)
    ax_c.grid(True, linestyle="--", alpha=0.35)
    cb = fig.colorbar(sc, ax=ax_c, pad=0.02)
    cb.set_label("加载进程 τ", fontsize=10)

    # Panel (d): Gutenberg-Richter cumulative distribution log10(N >= Mw)
    ax_d = axes[1][1]
    for idx, sp in enumerate(all_specs):
        sm = sorted(sp["magnitudes"])
        if len(sm) < 5:
            continue
        n_tot = len(sm)
        # 40 deterministic quantile thresholds
        xs = [sm[int(k * (n_tot - 1) / 39)] for k in range(40)]
        ys = [math.log10(max(1, sum(1 for m in sm if m >= x - 1e-12))) for x in xs]
        ax_d.plot(
            xs, ys, linewidth=2.1, color=palette[idx % len(palette)],
            label=f"{sp['case_label']} (LSQ b={sp['b_lsq']:.2f}, R²={sp['b_lsq_r2']:.2f})",
        )
    ax_d.set_xlabel(r"矩震级 $M_w$（Hanks-Kanamori）", fontsize=11)
    ax_d.set_ylabel(r"$\log_{10}\, N(\geq M_w)$", fontsize=11)
    ax_d.set_title("(d) Gutenberg-Richter 震级-频度幂律标度", fontsize=12, fontweight="bold")
    if ax_d.get_legend_handles_labels()[0]:
        y0, y1 = ax_d.get_ylim()
        ax_d.set_ylim(y0 - 0.06 * max(y1 - y0, 0.5), y1 + 0.14 * max(y1 - y0, 0.5))
        ax_d.legend(loc="upper right", fontsize=8.4, frameon=True, framealpha=0.88)
    ax_d.grid(True, linestyle="--", alpha=0.35)

    fig.subplots_adjust(left=0.07, right=0.96, top=0.90, bottom=0.08, hspace=0.32, wspace=0.27)
    apply_tnr_ticks(fig)
    out_p = Path(out_png)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=200)
    plt.close(fig)
    return {
        "path": str(out_p),
        "size_bytes": out_p.stat().st_size,
        "n_events": primary_spec["n_events"],
        "panel_c_mode": "waveform_ra_af" if has_wf else "moment_tensor_r_mw",
        "has_stress_curve": has_stress,
    }
