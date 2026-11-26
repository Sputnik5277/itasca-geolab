"""3-panel 2400x1600 Rothenburg SFF decomposition + Thornton C_M / C_n / slip S + P_i plotter."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence


def build_sff_suite_spec(cases: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Prepare serializable summary spec for multi-case SFF & mechanical coordination dashboard."""
    items = []
    for item in cases:
        an = item["analysis"]
        items.append({
            "case_label": str(item["case_label"]),
            "sff": an["sff"],
            "coordination": an["coordination"],
        })
    return {"n_cases": len(items), "items": items}


def render_sff_coordination_figure(
    spec: dict[str, Any],
    out_png: str | Path,
    *,
    suptitle: str = "Rothenburg SFF 细观各向异性分解与 Thornton 机械配位数 / 滑移率诊断",
) -> dict[str, Any]:
    """Render 2400x1600 3-panel publication-grade figure (zero missing glyphs, zero legend occlusion)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    items = spec["items"]
    labels = [it["case_label"] for it in items]
    xs = list(range(len(items)))

    fig, (ax1, ax2, ax3) = plt.subplots(1, 3, figsize=(12.0, 8.0), dpi=200)
    fig.suptitle(suptitle, fontsize=14.5, fontweight="bold", y=0.96)

    # Panel (a): SFF Stress-Ratio Decomposition eta_SFF = 0.4*a_c + 0.4*a_n + 0.6*a_t
    v_ac = [it["sff"]["contrib_ac"] for it in items]
    v_an = [it["sff"]["contrib_an"] for it in items]
    v_at = [it["sff"]["contrib_at"] for it in items]
    etas = [it["sff"]["eta_sff"] for it in items]
    ax1.bar(xs, v_ac, width=0.52, color="#1565C0", edgecolor="white", label=r"$\frac{2}{5}a_c$（接触法向组构）")
    ax1.bar(xs, v_an, bottom=v_ac, width=0.52, color="#EF6C00", edgecolor="white", label=r"$\frac{2}{5}a_n$（法向接触力）")
    bot2 = [a + b for a, b in zip(v_ac, v_an)]
    ax1.bar(xs, v_at, bottom=bot2, width=0.52, color="#8E24AA", edgecolor="white", label=r"$\frac{3}{5}a_t$（切向接触力）")
    y1_max = max(etas) if etas else 1.0
    for i, et in enumerate(etas):
        ax1.text(i, et + 0.025 * y1_max, f"$\\eta$={et:.2f}", ha="center", va="bottom", fontsize=9.2, fontweight="bold")
    ax1.set_xticks(xs)
    ax1.set_xticklabels(labels, rotation=18, ha="right", fontsize=9.5)
    ax1.set_ylim(0, y1_max * 1.32)
    ax1.set_ylabel(r"SFF 等效偏应力比 $\eta_{\mathrm{SFF}} = q/p$（无量纲）", fontsize=10.5)
    ax1.set_title(r"(a) Rothenburg SFF 分解" + "\n" + r"$\eta_{\mathrm{SFF}}=\frac{2}{5}(a_c+a_n+\frac{3}{2}a_t)$", fontsize=11.0, fontweight="bold", pad=8)
    ax1.legend(loc="upper left", fontsize=8.5, frameon=True, framealpha=0.95)
    ax1.grid(axis="y", linestyle="--", alpha=0.35)

    # Panel (b): C_n vs Thornton C_M (bars) + Sliding Contact Ratio S (%) on twin axis
    cns = [it["coordination"]["c_n"] for it in items]
    cms = [it["coordination"]["c_m"] for it in items]
    slips = [it["coordination"]["slip_ratio_pct"] for it in items]
    w = 0.36
    b1 = ax2.bar([x - w / 2 - 0.02 for x in xs], cns, width=w, color="#5C7C99", edgecolor="#222222", linewidth=0.5, label=r"几何配位数 $C_n$")
    b2 = ax2.bar([x + w / 2 + 0.02 for x in xs], cms, width=w, color="#2E7D32", edgecolor="#222222", linewidth=0.5, label=r"机械配位数 $C_M$（去悬空球）")
    c_max = max(max(cns, default=1.0), max(cms, default=1.0))
    for i, (cn, cm) in enumerate(zip(cns, cms)):
        ax2.text(i - w / 2 - 0.02, cn + 0.022 * c_max, f"{cn:.1f}", ha="center", va="bottom", fontsize=7.6)
        ax2.text(i + w / 2 + 0.02, cm + 0.022 * c_max, f"{cm:.1f}", ha="center", va="bottom", fontsize=7.6, fontweight="bold", color="#1B5E20")
    ax2.set_xticks(xs)
    ax2.set_xticklabels(labels, rotation=18, ha="right", fontsize=9.5)
    ax2.set_ylim(0, c_max * 1.42)
    ax2.set_ylabel("平均配位数（无量纲）", fontsize=10.5)
    ax2.grid(axis="y", linestyle="--", alpha=0.35)

    ax2_r = ax2.twinx()
    l_s = ax2_r.plot(xs, slips, color="#C62828", marker="D", markersize=6.5, linewidth=0.0, linestyle="None", label="接触滑移率 $S$ (%)（lin_slip）")
    s_top = max(max(slips, default=1.0) * 1.85, 22.0)
    ax2_r.set_ylim(-6.0, s_top)
    ax2_r.set_ylabel("接触滑移比例 $S$ (%)", color="#C62828", fontsize=10.5)
    ax2_r.tick_params(axis="y", labelcolor="#C62828")
    for i, sl in enumerate(slips):
        # Keep badge clear of upper-center legend box for all slip ranges (low & high)
        y_off = -0.10 * s_top if sl >= 0.45 * s_top else 0.055 * s_top
        va_m = "top" if y_off < 0 else "bottom"
        ax2_r.text(
            i, sl + y_off, f"S={sl:.1f}%", ha="center", va=va_m, fontsize=7.8,
            color="#B71C1C", fontweight="bold",
            bbox={"boxstyle": "round,pad=0.18", "facecolor": "white", "edgecolor": "#E57373", "alpha": 0.92},
        )
    handles2 = [b1, b2, l_s[0]]
    ax2.legend(handles2, [h.get_label() for h in handles2], loc="upper center", ncol=1, fontsize=8.3, frameon=True, framealpha=0.95)
    ax2.set_title("(b) 几何/机械配位数与滑移率\n（Thornton 2000 剔除 rattlers）", fontsize=11.0, fontweight="bold", pad=8)

    # Panel (c): Particle Coordination Number Probability Distribution P_i
    palette = ["#111111", "#1565C0", "#2E7D32", "#C62828", "#8E24AA"]
    p_max = 0.1
    for idx, it in enumerate(items):
        cp = it["coordination"]["coord_prob"]
        ks = sorted(k for k in cp if k <= 16)
        ps = [100.0 * cp[k] for k in ks]
        if ps:
            p_max = max(p_max, max(ps))
            ax3.plot(
                ks, ps, marker="o", markersize=4.0, linewidth=2.0,
                color=palette[idx % len(palette)],
                label=f"{it['case_label']} (rattler={it['coordination']['rattler_pct']:.1f}%)",
            )
    ax3.set_xlim(0, 16)
    ax3.set_ylim(0, p_max * 1.32)
    ax3.set_xlabel("单颗粒接触配位数 $i$（个）", fontsize=10.5)
    ax3.set_ylabel("颗粒占比 $P_i$ (%)", fontsize=10.5)
    ax3.set_title("(c) 颗粒配位数概率分布 $P_i$\n（含悬空/单接触球 rattlers 比例）", fontsize=11.0, fontweight="bold", pad=8)
    ax3.legend(loc="upper right", fontsize=8.2, frameon=True, framealpha=0.95)
    ax3.grid(True, linestyle="--", alpha=0.35)

    # Wrap overly long case labels (>18 chars) to prevent left-border tick clipping
    for _ax in (ax1, ax2):
        _wrapped = []
        for _lb in labels:
            _s = str(_lb)
            if len(_s) > 18 and " (" in _s:
                _wrapped.append(_s.replace(" (", "\n(", 1))
            else:
                _wrapped.append(_s)
        _ax.set_xticklabels(_wrapped, rotation=16, ha="right", fontsize=9.0)
    fig.subplots_adjust(left=0.085, right=0.975, top=0.84, bottom=0.20, wspace=0.52)
    out_p = Path(out_png)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=200, bbox_inches="tight", pad_inches=0.14)
    plt.close(fig)
    return {"path": str(out_p), "size_bytes": out_p.stat().st_size, "n_cases": len(items)}
