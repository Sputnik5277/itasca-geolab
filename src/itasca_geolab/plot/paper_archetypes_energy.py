"""TPL-06 Publication Archetype: Full Mechanical Energy Budget + Instability Conversion Highlight (Yu2026 Fig.24)."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence


def render_tpl06_energy_budget(
    *,
    curves: Sequence[dict[str, Any]],
    out_png: str | Path,
    x_label: str = "Axial Strain (%)",
    y_label: str = "Energy (J)",
    title: str = "",
    callout_text: str = "Intense energy conversion:\nstrain release, slip surge\n& crack coalescence",
    instability_x_range: tuple[float, float] | None = None,
    peak_annotate_keys: Sequence[str] | None = None,
) -> dict[str, Any]:
    """TPL-06: Single-panel 6-curve mechanical energy budget with peak dashed lines & red instability ellipse."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.patches as mpatches
    import matplotlib.pyplot as plt
    import numpy as np

    from .pub_font_style import apply_tnr_ticks, configure_pub_tnr_cjk_fonts
    configure_pub_tnr_cjk_fonts()

    fig, ax = plt.subplots(figsize=(9.8, 6.6), dpi=180, facecolor="#FFFFFF")
    if title:
        ax.set_title(title, fontsize=13.5, fontweight="bold", pad=10, color="#1A1A1A")

    palette = ("#212121", "#D32F2F", "#1565C0", "#2E7D32", "#9C27B0", "#D97706", "#0284C7")
    markers = ("s", "o", "^", "v", "D", "<", ">")
    max_x, max_y = 1e-6, 1e-6
    peaks: list[tuple[str, float, float, str]] = []

    for idx, cv in enumerate(curves):
        xs = np.asarray(cv["x"], dtype=float)
        ys = np.asarray(cv["y"], dtype=float)
        lbl = str(cv["label"])
        col = str(cv.get("color") or palette[idx % len(palette)])
        mk = str(cv.get("marker") or markers[idx % len(markers)])
        step = max(1, len(xs) // 22)
        ax.plot(xs, ys, color=col, linewidth=2.1, marker=mk, markevery=step, markersize=5.0, label=lbl)
        if len(xs):
            max_x = max(max_x, float(xs.max()))
            pk_i = int(np.argmax(ys))
            pk_y = float(ys[pk_i])
            max_y = max(max_y, pk_y)
            peaks.append((str(cv.get("key") or lbl), float(xs[pk_i]), pk_y, col))

    # Horizontal peak dashed reference lines for dominant energy terms
    wanted = set(peak_annotate_keys) if peak_annotate_keys else None
    placed_y: list[float] = []
    for key, px, py, col in peaks:
        if wanted is not None and key not in wanted:
            continue
        if py < 0.12 * max_y:
            continue
        ax.hlines(py, 0.0, px, colors=col, linestyles="--", linewidth=1.35, alpha=0.85)
        tx = max_x * (0.66 if py > 0.7 * max_y else 0.24)
        ty = py + 0.018 * max_y
        # Slight vertical nudge if two peak lines are very close (e.g. strain vs pb_strain)
        for prev in placed_y:
            if abs(ty - prev) < 0.055 * max_y:
                ty = prev - 0.055 * max_y
        placed_y.append(ty)
        ax.text(tx, ty, f"{py:.2f} J", fontsize=10.2, fontweight="bold", color=col, va="bottom", ha="center")

    # Red dashed instability conversion ellipse + callout text
    x0, x1 = instability_x_range if instability_x_range else (max_x * 0.84, max_x * 1.03)
    cx = 0.5 * (x0 + x1)
    cw = max(x1 - x0, max_x * 0.10)
    ell = mpatches.Ellipse((cx, max_y * 0.50), cw, max_y * 1.06, fill=False, edgecolor="#DC2626", linewidth=2.0, linestyle="--", zorder=5)
    ax.add_patch(ell)
    ax.annotate(
        callout_text,
        xy=(x0, max_y * 0.56), xytext=(max_x * 0.46, max_y * 0.68),
        fontsize=9.8, fontweight="bold", color="#B91C1C", ha="center", va="center",
        bbox=dict(boxstyle="round,pad=0.35", facecolor="#FEF2F2", edgecolor="#FCA5A5", alpha=0.92),
        arrowprops=dict(arrowstyle="-|>", color="#DC2626", lw=1.8),
    )

    ax.set_xlim(0.0, max_x * 1.10)
    ax.set_ylim(-0.04 * max_y, max_y * 1.15)
    ax.set_xlabel(x_label, fontsize=11.5, fontweight="bold")
    ax.set_ylabel(y_label, fontsize=11.5, fontweight="bold")
    ax.legend(loc="upper left", frameon=False, fontsize=9.6)
    ax.grid(alpha=0.22, linestyle="--")
    fig.tight_layout()
    apply_tnr_ticks(fig)
    out_p = Path(out_png)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=180, facecolor="#FFFFFF")
    plt.close(fig)
    return {"ok": True, "template_id": "TPL-06", "out_png": str(out_p), "n_curves": len(curves), "max_energy_j": round(max_y, 4)}
