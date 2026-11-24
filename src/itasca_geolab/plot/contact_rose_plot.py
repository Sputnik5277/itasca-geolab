"""360-degree contact rose + strong force chain + Oda fabric ellipse multi-case composite plotter."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Sequence

from ..monitor.contact_fabric_rose import analyze_contact_network


def build_contact_rose_spec(
    all_contacts: Sequence[dict[str, Any]],
    *,
    case_label: str,
    plane: str = "xz",
    n_bins: int = 36,
    n_balls: int | None = None,
) -> dict[str, Any]:
    """Prepare pure-Python spec for 360-degree rose (all vs strong 25%) + Oda fabric summary."""
    net = analyze_contact_network(all_contacts, plane=plane, n_bins=n_bins, n_balls=n_balls, panels="both")
    return {
        "case_label": case_label,
        "title": f"{case_label} · 360° 接触法向玫瑰图 & Oda 组构（plane={plane}）",
        "plane": plane,
        "n_all": net["n_all"],
        "n_strong": net["n_strong"],
        "q75_fn_newton": net["q75_fn_newton"],
        "all_rose": net["all_rose"],
        "strong_rose": net["strong_rose"],
        "all_fabric": net["all_fabric"],
        "strong_fabric": net["strong_fabric"],
        "self_checks": net["self_checks"],
    }


def render_contact_rose_suite(
    specs: Sequence[dict[str, Any]],
    out_png: str | Path,
    *,
    suptitle: str = "360° 接触法向玫瑰图（All vs Strong 前 25% 强力链）与 Oda 组构主轴对比",
) -> dict[str, Any]:
    """Render 2400x1600 2-row polar composite aligned on contact-normal basis with clear legend."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.ticker as mticker
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    n_cols = max(1, len(specs))
    fig = plt.figure(figsize=(12.0, 8.0), dpi=200)
    fig.suptitle(suptitle, fontsize=14.5, fontweight="bold", y=0.975)

    for col, sp in enumerate(specs):
        for row, (key_rose, key_fab, color, tag) in enumerate([
            ("all_rose", "all_fabric", "#5C7C99", "All 全部接触"),
            ("strong_rose", "strong_fabric", "#C62828", "Strong 前25%强力链"),
        ]):
            ax = fig.add_subplot(2, n_cols, row * n_cols + col + 1, projection="polar")
            rose = sp[key_rose]
            fab = sp[key_fab]
            thetas = [math.radians(d) for d in rose["bin_centers_deg"]]
            width = math.radians(360.0 / rose["n_bins"])
            counts = rose["counts"]
            ax.bar(thetas, counts, width=width * 0.92, color=color, alpha=0.78, edgecolor="#1F2933", linewidth=0.45)

            # Align principal axis strictly with the plotted contact-normal rose basis
            nrm_deg = float(fab.get("principal_normal_deg", (fab["strike_deg"] + 90.0) % 180.0))
            nrm_rad = math.radians(nrm_deg)
            rmax = max(counts) * 1.26 if counts and max(counts) > 0 else 1.0
            ax.plot([nrm_rad, nrm_rad + math.pi], [rmax * 0.94, rmax * 0.94],
                    color="#111111", linestyle="--", linewidth=1.8)
            ax.set_ylim(0, rmax)
            ax.yaxis.set_major_locator(mticker.MaxNLocator(3, integer=True))
            ax.set_theta_zero_location("E")
            ax.set_theta_direction(1)
            ax.tick_params(axis="x", labelsize=8.5, pad=2)
            ax.tick_params(axis="y", labelsize=8.0)
            ax.set_rlabel_position(32.0)
            ax.grid(True, linestyle=":", alpha=0.55)
            line2 = f"N={fab['n_contacts']:,} | A={fab['anisotropy_A']:.3f}"
            line3 = (
                f"$\\theta_n$={nrm_deg:.1f}° | q75={sp['q75_fn_newton']:.0f} N"
                if row == 1
                else f"$\\theta_n$={nrm_deg:.1f}° (strike={fab['strike_deg']:.1f}°)"
            )
            ax.set_title(f"{sp['case_label']} · {tag}\n{line2}\n{line3}", fontsize=9.2, pad=10, fontweight="bold")

    handles = [
        Patch(facecolor="#5C7C99", edgecolor="#1F2933", alpha=0.8, label="All 全部接触法向分布"),
        Patch(facecolor="#C62828", edgecolor="#1F2933", alpha=0.8, label="Strong 强力链（fn > 0 且前 25%）"),
        Line2D([0], [0], color="#111111", linestyle="--", linewidth=1.8, label=r"Oda 主法向承力轴 $\theta_n$（与玫瑰图同基准）"),
    ]
    fig.legend(handles=handles, loc="lower center", bbox_to_anchor=(0.5, 0.01), ncol=3, frameon=True, fontsize=9.5)
    fig.subplots_adjust(left=0.04, right=0.97, top=0.86, bottom=0.10, hspace=0.52, wspace=0.36)
    out_p = Path(out_png)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=200)
    plt.close(fig)
    return {"path": str(out_p), "size_bytes": out_p.stat().st_size, "n_cases": len(specs)}
