"""Yu2026 low-saturation journal palette tokens & multi-decade LogNorm field specification."""
from __future__ import annotations

import math
from typing import Any, Sequence

PAL_JOURNAL: dict[str, str] = {
    "navy": "#1B3B6F",
    "slate_blue": "#3B6C94",
    "teal": "#2A7B7C",
    "ochre": "#C47D2B",
    "terracotta": "#B85C43",
    "crimson": "#9E3346",
    "plum": "#5B1E38",
    "slate": "#5B6B7C",
    "grid": "#E2E8F0",
    "ink": "#1C2933",
    "muted": "#526270",
}

JOURNAL_FIGURE_RC: dict[str, Any] = {
    "figure.facecolor": "#FFFFFF",
    "axes.facecolor": "#FFFFFF",
    "savefig.facecolor": "#FFFFFF",
    "savefig.dpi": 600,
    "axes.edgecolor": PAL_JOURNAL["ink"],
    "axes.labelcolor": PAL_JOURNAL["ink"],
    "xtick.color": PAL_JOURNAL["ink"],
    "ytick.color": PAL_JOURNAL["ink"],
    "text.color": PAL_JOURNAL["ink"],
    "grid.color": PAL_JOURNAL["grid"],
    "grid.linewidth": 0.65,
}


def build_lognorm_field_spec(
    values: Sequence[float],
    *,
    decades_threshold: float = 2.0,
    weak_on_top: bool = True,
    palette_stops: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Select linear vs LogNorm colorbar spec; enforce LogNorm when dynamic span > 2 decades (Redline #6)."""
    pos_vals: list[float] = []
    for v in values:
        if isinstance(v, bool) or v is None:
            continue
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue
        if math.isfinite(fv) and fv > 0.0:
            pos_vals.append(fv)

    if not pos_vals:
        return {"ok": False, "reason": "NO_POSITIVE_FINITE_VALUES", "scale": None, "norm": None}

    vmin = min(pos_vals)
    vmax = max(pos_vals)
    decades = math.log10(vmax / vmin) if vmax > vmin else 0.0
    use_log = decades > float(decades_threshold)
    stops = list(palette_stops) if palette_stops else [
        PAL_JOURNAL["plum"],
        PAL_JOURNAL["crimson"],
        PAL_JOURNAL["terracotta"],
        PAL_JOURNAL["ochre"],
        PAL_JOURNAL["teal"],
        PAL_JOURNAL["slate_blue"],
        PAL_JOURNAL["navy"],
    ]
    return {
        "ok": True,
        "count_positive": len(pos_vals),
        "vmin": vmin,
        "vmax": vmax,
        "decades": round(decades, 4),
        "scale": "log" if use_log else "linear",
        "norm": "LogNorm" if use_log else "Normalize",
        "draw_order": "descending_value_weak_on_top" if weak_on_top else "natural",
        "canvas_bg": "#FFFFFF",
        "palette_stops": stops,
    }
