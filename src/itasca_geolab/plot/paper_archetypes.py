"""Reusable publication-grade figure archetypes (TPL-01..06): GUI-native atoms + exact paper layouts."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

ARCHETYPE_CATALOG: dict[str, dict[str, Any]] = {
    "PUB-01": {
        "id": "PUB-01",
        "title": "无框 2xN 双行破坏演进矩阵 (上: 位移云图 / 下: 半透明颗粒+拉剪裂纹 · 对齐 S-03 特别专业版)",
        "layout": "2 x N borderless native GUI matrix: top row displacement clouds + bottom row translucent-ball tensile/shear cracks + top legend swatches + left row labels",
        "gui_atom": "Native PFC3D/FLAC3D full-bleed displacement cloud & translucent-ball fracture cloud exported per condition",
        "renderer": "render_pub01_dualrow_failure_matrix",
        "tags": ["PUB-01", "dual_row", "2x6", "displacement", "translucent_crack", "tensile_shear", "freeze_thaw", "borderless", "S03"],
    },
    "TPL-01": {
        "id": "TPL-01",
        "title": "多时刻场演变网格 (2x3 / 2x4 共享底/竖色标 · 对齐 Yu2026 Fig.15/16)",
        "layout": "nrows x ncols native GUI clip slices + locked colorbar",
        "gui_atom": "Native PFC/FLAC Y=0 clip slice exported per time step",
        "renderer": "render_tpl01_time_series_grid",
        "tags": ["time_series", "moisture", "cohesion", "slice", "Fig15", "Fig16", "2x4", "2x3"],
    },
    "TPL-02": {
        "id": "TPL-02",
        "title": "单参数多工况 1xN 横排云图 (统一锁色标 · 对齐 Yu2026 Fig.18/21)",
        "layout": "1 x N horizontal native GUI clip slices with locked colorbar",
        "gui_atom": "Native PFC/FLAC Y=0 clip slice exported per parameter level",
        "renderer": "render_tpl02_param_row_1xN",
        "tags": ["param_sweep", "1x4", "moisture", "cohesion", "slice", "Fig18", "Fig21"],
    },
    "TPL-03": {
        "id": "TPL-03",
        "title": "左多工况峰值虚线曲线 x 右 2x2 原生碎裂/破坏云图 (对齐 Yu2026 Fig.5/19/22)",
        "layout": "Left multi-case stress-strain curves with peak dashed callouts + Right 2x2 native Ball fragment clouds",
        "gui_atom": "Native PFC Ball fragment / failure cloud exported per case",
        "renderer": "render_tpl03_curve_plus_2x2_cloud",
        "tags": ["curve_plus_cloud", "fragment", "stress_strain", "2x2", "Fig5", "Fig19", "Fig22"],
    },
    "TPL-04": {
        "id": "TPL-04",
        "title": "主曲线内嵌加载路径与原生破坏/裂纹年龄云图 (对齐 Yu2026 Fig.13/17)",
        "layout": "Primary curve panel with inset loading-path diagram and native GUI failure/crack-age cloud",
        "gui_atom": "Native GUI failure or crack-age cloud cropped cleanly",
        "renderer": "planned_phase2",
        "tags": ["inset", "calibration", "crack_age", "Fig13", "Fig17"],
    },
    "TPL-05": {
        "id": "TPL-05",
        "title": "左全过程演化曲线 -> 绿箭放大右特征柱线图 (对齐 Yu2026 Fig.20/23 & AE前兆)",
        "layout": "Left evolution curves with peak dashed callouts + green highlight oval & arrow -> Right green gradient bar+line summary",
        "gui_atom": "History .tab or AE events summary (paired with standalone native GUI curve)",
        "renderer": "render_tpl05_evolution_zoom_bar",
        "tags": ["TPL-05", "PUB-05", "crack_evolution", "ae_precursor", "zoom_bar", "Fig20", "Fig23"],
    },
    "TPL-06": {
        "id": "TPL-06",
        "title": "全机械能转化演化 + 关键失稳区椭圆批注 (对齐 Yu2026 Fig.24)",
        "layout": "Single-panel 6-curve mechanical energy budget with peak dashed lines and red instability ellipse",
        "gui_atom": "Native energy histories (.tab) paired with standalone native GUI energy plot",
        "renderer": "render_tpl06_energy_budget",
        "tags": ["TPL-06", "PUB-06", "energy_evolution", "quasi_static", "instability", "Fig24"],
    },
}


def _setup_fonts() -> None:
    from .pub_font_style import configure_pub_tnr_cjk_fonts
    configure_pub_tnr_cjk_fonts()


def _trim_white_border(img, pad_px: int = 8):
    import numpy as np
    arr = np.asarray(img)
    if arr.ndim < 3:
        return arr
    rgb = arr[..., :3]
    is_float = rgb.dtype.kind == "f"
    thresh = 0.985 if is_float else 250
    mask = np.any(rgb < thresh, axis=-1)
    ys, xs = np.where(mask)
    if len(ys) == 0 or len(xs) == 0:
        return arr
    y0 = max(0, int(ys.min()) - pad_px)
    y1 = min(arr.shape[0], int(ys.max()) + pad_px + 1)
    x0 = max(0, int(xs.min()) - pad_px)
    x1 = min(arr.shape[1], int(xs.max()) + pad_px + 1)
    return arr[y0:y1, x0:x1]


def _attach_paper_cbar(fig, ax, *, vmin: float, vmax: float, label: str = "", fmt: str = "{:.2f}", cmap_name: str = "cividis", width: float = 0.016, pad: float = 0.008) -> None:
    """Attach a tall, paper-matched vertical colorbar tightly beside the grain image (top red max, bottom blue min)."""
    import matplotlib.cm as cm
    import matplotlib.colors as mcolors
    import matplotlib.pyplot as plt
    from mpl_toolkits.axes_grid1 import make_axes_locatable

    divider = make_axes_locatable(ax)
    cax = divider.append_axes("right", size="9%", pad=0.06)
    cmap = plt.get_cmap(cmap_name)
    norm = mcolors.Normalize(vmin=vmin, vmax=vmax)
    cb = fig.colorbar(cm.ScalarMappable(norm=norm, cmap=cmap), cax=cax, orientation="vertical")
    cb.set_ticks([])
    cb.outline.set_linewidth(0.8)
    cb.outline.set_edgecolor("#444444")
    cax.text(0.5, 1.025, fmt.format(vmax), transform=cax.transAxes, ha="center", va="bottom",
             fontsize=11.0, fontweight="bold", color="#C62828")
    cax.text(0.5, -0.025, fmt.format(vmin), transform=cax.transAxes, ha="center", va="top",
             fontsize=11.0, fontweight="bold", color="#1565C0")
    if label:
        cax.text(1.75, 0.5, label, transform=cax.transAxes, ha="left", va="center", rotation=270,
                 fontsize=10.5, fontweight="bold", color="#222222")


def render_tpl01_time_series_grid(
    *,
    cells: Sequence[dict[str, str]],
    out_png: str | Path,
    nrows: int = 2,
    ncols: int = 4,
    title: str = "",
    shared_cbar: dict[str, Any] | None = None,
    cell_cbar: dict[str, Any] | None = None,
    trim_whitespace: bool = True,
) -> dict[str, Any]:
    """TPL-01: Multi-time-step / multi-stage native GUI slice grid (2x4 or 2x3) with optional shared bottom colorbar."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.cm as cm
    import matplotlib.colors as mcolors
    import matplotlib.image as mpimg
    import matplotlib.pyplot as plt

    _setup_fonts()
    fig_w = max(11.0, ncols * 3.1)
    fig_h = max(7.2, nrows * 4.1 + (0.9 if shared_cbar else 0.3))
    fig, axes = plt.subplots(nrows, ncols, figsize=(fig_w, fig_h), dpi=180, facecolor="#FFFFFF", squeeze=False)
    if title:
        fig.suptitle(title, fontsize=14.5, fontweight="bold", y=0.985, color="#1A1A1A")

    for idx in range(nrows * ncols):
        r, c = divmod(idx, ncols)
        ax = axes[r][c]
        ax.set_xticks([])
        ax.set_yticks([])
        for sp in ax.spines.values():
            sp.set_visible(False)
        if idx < len(cells):
            p = Path(cells[idx]["path"])
            img = mpimg.imread(str(p))
            if trim_whitespace:
                img = _trim_white_border(img)
            ax.imshow(img)
            ax.set_xlabel(cells[idx].get("label", p.stem), fontsize=11.5, fontweight="bold", labelpad=14 if cell_cbar else 5, color="#1A1A1A")
            cb_cfg = cells[idx].get("cbar") or cell_cbar
            if cb_cfg:
                _attach_paper_cbar(
                    fig, ax,
                    vmin=float(cb_cfg.get("vmin", 0.0)),
                    vmax=float(cb_cfg.get("vmax", 1.0)),
                    label=str(cb_cfg.get("label", "")),
                    fmt=str(cb_cfg.get("fmt", "{:.2f}")),
                    cmap_name=str(cb_cfg.get("cmap", "cividis")),
                )
        else:
            ax.axis("off")

    bottom = 0.13 if shared_cbar else 0.05
    top = 0.93 if title else 0.98
    fig.subplots_adjust(left=0.02, right=0.95 if cell_cbar else 0.98, top=top, bottom=bottom, wspace=0.34 if cell_cbar else 0.04, hspace=0.18 if cell_cbar else 0.14)

    if shared_cbar:
        cmap = plt.get_cmap(str(shared_cbar.get("cmap", "cividis")))
        norm = mcolors.Normalize(vmin=float(shared_cbar.get("vmin", 0.0)), vmax=float(shared_cbar.get("vmax", 1.0)))
        cax = fig.add_axes([0.14, 0.058, 0.72, 0.028])
        cb = fig.colorbar(cm.ScalarMappable(norm=norm, cmap=cmap), cax=cax, orientation="horizontal")
        if shared_cbar.get("ticks") is not None:
            cb.set_ticks(list(shared_cbar["ticks"]))
        if shared_cbar.get("ticklabels") is not None:
            cb.set_ticklabels(list(shared_cbar["ticklabels"]))
        cb.set_label(str(shared_cbar.get("label", "")), fontsize=10.5, fontweight="bold")
        cb.ax.tick_params(labelsize=9.5)

    out_p = Path(out_png)
    from .pub_font_style import apply_pub_tnr_text
    apply_pub_tnr_text(fig)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=180, facecolor="#FFFFFF")
    plt.close(fig)
    return {"ok": True, "template_id": "TPL-01", "out_png": str(out_p), "n_cells": len(cells)}


def render_tpl02_param_row_1xN(
    *,
    cells: Sequence[dict[str, Any]],
    out_png: str | Path,
    title: str = "",
    trim_whitespace: bool = True,
    cell_cbar: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """TPL-02: Single-parameter 1xN horizontal row of native GUI clip slices (aligned to Yu2026 Fig.18/21)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.image as mpimg
    import matplotlib.pyplot as plt

    _setup_fonts()
    n = max(1, len(cells))
    fig, axes = plt.subplots(1, n, figsize=(max(12.0, n * 3.4), 5.6), dpi=180, facecolor="#FFFFFF", squeeze=False)
    if title:
        fig.suptitle(title, fontsize=14.0, fontweight="bold", y=0.98, color="#1A1A1A")

    for idx, cell in enumerate(cells):
        ax = axes[0][idx]
        p = Path(cell["path"])
        img = mpimg.imread(str(p))
        if trim_whitespace:
            img = _trim_white_border(img)
        ax.imshow(img)
        ax.set_xticks([])
        ax.set_yticks([])
        for sp in ax.spines.values():
            sp.set_visible(False)
        ax.set_xlabel(cell.get("label", p.stem), fontsize=11.5, fontweight="bold", labelpad=14 if cell_cbar else 6, color="#1A1A1A")
        cb_cfg = cell.get("cbar") or cell_cbar
        if cb_cfg:
            _attach_paper_cbar(
                fig, ax,
                vmin=float(cb_cfg.get("vmin", 0.0)),
                vmax=float(cb_cfg.get("vmax", 1.0)),
                label=str(cb_cfg.get("label", "")),
                fmt=str(cb_cfg.get("fmt", "{:.2f}")),
                cmap_name=str(cb_cfg.get("cmap", "cividis")),
            )

    top = 0.87 if title else 0.94
    fig.subplots_adjust(left=0.02, right=0.95, top=top, bottom=0.11, wspace=0.32 if cell_cbar else 0.05)
    out_p = Path(out_png)
    from .pub_font_style import apply_pub_tnr_text
    apply_pub_tnr_text(fig)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=180, facecolor="#FFFFFF")
    plt.close(fig)
    return {"ok": True, "template_id": "TPL-02", "out_png": str(out_p), "n_cells": len(cells)}


def render_tpl03_curve_plus_2x2_cloud(
    *,
    curves: Sequence[dict[str, Any]],
    clouds: Sequence[dict[str, str]],
    out_png: str | Path,
    x_label: str = r"$\varepsilon$ (%)",
    y_label: str = "Stress (MPa)",
    peak_unit: str = "MPa",
    title: str = "",
    trim_whitespace: bool = True,
) -> dict[str, Any]:
    """TPL-03: Left multi-case curve with horizontal peak dashed callouts + Right 2x2 native GUI fragment clouds."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.gridspec as gridspec
    import matplotlib.image as mpimg
    import matplotlib.pyplot as plt

    _setup_fonts()
    fig = plt.figure(figsize=(15.0, 7.6), dpi=180, facecolor="#FFFFFF")
    if title:
        fig.suptitle(title, fontsize=14.0, fontweight="bold", y=0.982, color="#1A1A1A")

    outer = gridspec.GridSpec(1, 2, width_ratios=[1.22, 1.0], wspace=0.12, left=0.065, right=0.955, top=0.90 if title else 0.95, bottom=0.15)
    ax_c = fig.add_subplot(outer[0, 0])

    palette = ["#212121", "#D32F2F", "#1565C0", "#2E7D32", "#EF6C00", "#7B1FA2"]
    markers = ["s", "o", "^", "v", "D", "P"]
    y_max_all = 0.0
    x_max_all = 0.0
    for idx, cv in enumerate(curves):
        xs = [float(v) for v in cv["x"]]
        ys = [float(v) for v in cv["y"]]
        if not xs:
            continue
        col = str(cv.get("color") or palette[idx % len(palette)])
        mk = str(cv.get("marker") or markers[idx % len(markers)])
        stride = max(1, len(xs) // 18)
        ax_c.plot(xs, ys, color=col, linewidth=2.0, marker=mk, markevery=stride, markersize=5.2, label=str(cv["label"]))
        pk_i = max(range(len(ys)), key=lambda k: ys[k])
        pk_x, pk_y = xs[pk_i], ys[pk_i]
        y_max_all = max(y_max_all, pk_y)
        x_max_all = max(x_max_all, max(xs))
        ax_c.hlines(pk_y, 0.0, pk_x, colors=col, linestyles="--", linewidth=1.1, alpha=0.78)
        txt_x = pk_x * (0.86 if idx == 0 else 0.78)
        ax_c.text(pk_x + 0.015, pk_y + 0.012 * max(y_max_all, 1.0), f"{pk_y:.1f} {peak_unit}", color=col, fontsize=9.5, fontweight="bold", ha="left", va="bottom")

    ax_c.set_xlim(0.0, max(x_max_all * 1.260, 0.1))
    ax_c.set_ylim(0.0, max(y_max_all * 1.18, 1.0))
    ax_c.set_xlabel(x_label, fontsize=11.5, fontweight="bold")
    ax_c.set_ylabel(y_label, fontsize=11.5, fontweight="bold")
    ax_c.legend(loc="upper left", fontsize=9.5, frameon=True, framealpha=0.92)
    ax_c.grid(True, linestyle="--", alpha=0.25)
    ax_c.text(0.5, -0.125, "(a)", transform=ax_c.transAxes, ha="center", va="top", fontsize=11.5, fontweight="bold")

    # Right 2x2 native GUI cloud grid
    sub = gridspec.GridSpecFromSubplotSpec(2, 2, subplot_spec=outer[0, 1], wspace=0.34, hspace=0.22)
    for idx in range(4):
        r, c = divmod(idx, 2)
        ax = fig.add_subplot(sub[r, c])
        ax.set_xticks([])
        ax.set_yticks([])
        for sp in ax.spines.values():
            sp.set_visible(False)
        if idx < len(clouds):
            p = Path(clouds[idx]["path"])
            img = mpimg.imread(str(p))
            if trim_whitespace:
                img = _trim_white_border(img)
            ax.imshow(img)
            cb_cfg = clouds[idx].get("cbar")
            ax.set_xlabel(clouds[idx].get("label", p.stem), fontsize=10.2, fontweight="bold", labelpad=12 if cb_cfg else 4)
            if cb_cfg:
                _attach_paper_cbar(
                    fig, ax,
                    vmin=float(cb_cfg.get("vmin", 0.0)),
                    vmax=float(cb_cfg.get("vmax", 70.0)),
                    label=str(cb_cfg.get("label", "")),
                    fmt=str(cb_cfg.get("fmt", "{:.0f}")),
                    cmap_name=str(cb_cfg.get("cmap", "cividis")),
                )
        else:
            ax.axis("off")
    fig.text(0.75, 0.025, "(b)", ha="center", va="bottom", fontsize=11.5, fontweight="bold")

    out_p = Path(out_png)
    from .pub_font_style import apply_pub_tnr_text
    apply_pub_tnr_text(fig)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=180, facecolor="#FFFFFF")
    plt.close(fig)
    return {"ok": True, "template_id": "TPL-03", "out_png": str(out_p), "n_curves": len(curves), "n_clouds": len(clouds)}


def log_saturation_scale(value: float, vmax: float, *, k: float = 220.0) -> float:
    """Map [0, vmax] onto [0, 1] using a fixed global log-saturation scale (highlights late wetting front honestly)."""
    import math
    if vmax <= 0.0:
        return 0.0
    deficit = max(0.0, 1.0 - float(value) / float(vmax))
    return max(0.0, min(1.0, 1.0 - math.log(1.0 + float(k) * deficit) / math.log(1.0 + float(k))))


def render_pub01_dualrow_failure_matrix(
    *,
    top_cells: Sequence[dict[str, str]],
    bottom_cells: Sequence[dict[str, str]],
    out_png: str | Path,
    title: str = "",
    row_labels: tuple[str, str] = ("位移云图", "裂纹发育"),
    col_titles: Sequence[str] | None = None,
    crack_legend: Sequence[tuple[str, str]] = (("#D32F2F", "Tensile crack (张拉)"), ("#1D4ED8", "Shear crack (剪切)")),
    trim_whitespace: bool = True,
) -> dict[str, Any]:
    """PUB-01: Borderless 2xN dual-row evolution matrix (Top: displacement clouds, Bottom: translucent-ball cracks, S-03 gold standard)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.image as mpimg
    import matplotlib.patches as mpatches
    import matplotlib.pyplot as plt

    if len(top_cells) != len(bottom_cells) or not top_cells:
        raise ValueError("top_cells and bottom_cells must be non-empty and equal length")
    _setup_fonts()
    n = len(top_cells)
    fig, axes = plt.subplots(2, n, figsize=(max(12.0, n * 2.55), 9.4), dpi=180, facecolor="#FFFFFF", squeeze=False)
    if title:
        fig.text(0.018, 0.962, title, fontsize=14.5, fontweight="bold", color="#1A1A1A", ha="left", va="top")
    if crack_legend:
        handles = [mpatches.Patch(facecolor=col, edgecolor="none", label=lbl) for col, lbl in crack_legend]
        fig.legend(
            handles=handles, loc="upper left", bbox_to_anchor=(0.014, 0.935),
            ncol=len(handles), frameon=False, fontsize=11.0, handlelength=1.0, handleheight=1.0, columnspacing=1.2,
        )

    for r_idx, row_cells in enumerate((top_cells, bottom_cells)):
        for c_idx, cell in enumerate(row_cells):
            ax = axes[r_idx][c_idx]
            p = Path(cell["path"])
            img = mpimg.imread(str(p))
            if trim_whitespace:
                img = _trim_white_border(img)
            ax.imshow(img)
            ax.set_xticks([])
            ax.set_yticks([])
            for sp in ax.spines.values():
                sp.set_visible(False)
            if c_idx == 0 and row_labels[r_idx]:
                ax.set_ylabel(row_labels[r_idx], fontsize=11.5, fontweight="bold", rotation=0, labelpad=14, ha="right", va="center", color="#1A1A1A")
            if r_idx == 0 and col_titles and c_idx < len(col_titles):
                ax.set_title(str(col_titles[c_idx]), fontsize=11.0, fontweight="bold", pad=6, color="#1A1A1A")
            if r_idx == 1:
                ax.set_xlabel(cell.get("label") or top_cells[c_idx].get("label") or p.stem, fontsize=11.0, fontweight="bold", labelpad=8, color="#1A1A1A")
    fig.subplots_adjust(left=0.125, right=0.985, top=0.875, bottom=0.065, wspace=0.06, hspace=0.08)
    out_p = Path(out_png)
    from .pub_font_style import apply_pub_tnr_text
    apply_pub_tnr_text(fig)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=180, facecolor="#FFFFFF")
    plt.close(fig)
    return {"ok": True, "template_id": "PUB-01", "out_png": str(out_p), "n_cols": n}


def render_tpl05_evolution_zoom_bar(
    *,
    curves: Sequence[dict[str, Any]],
    bar_labels: Sequence[str],
    bar_values: Sequence[float],
    out_png: str | Path,
    x_label: str = "Axial Strain (%)",
    y_label: str = "Total Number of Microcracks",
    bar_x_label: str = "Parameter Level",
    bar_y_label: str = "Early-Stage Microcracks",
    bar_legend: str = "Early-stage microcracks",
    title: str = "",
    zoom_box: tuple[float, float, float, float] | None = None,
) -> dict[str, Any]:
    """TPL-05: Left multi-curve evolution with peak callouts + green zoom oval/arrow -> Right green gradient bar+line summary (Yu2026 Fig.20/23)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.patches as mpatches
    import matplotlib.pyplot as plt
    import numpy as np

    _setup_fonts()
    fig, (ax_l, ax_r) = plt.subplots(1, 2, figsize=(13.6, 5.6), dpi=180, facecolor="#FFFFFF", gridspec_kw={"width_ratios": [1.18, 1.0], "wspace": 0.24})
    if title:
        fig.suptitle(title, fontsize=13.8, fontweight="bold", y=0.985, color="#1A1A1A")

    palette = ("#212121", "#D32F2F", "#1565C0", "#2E7D32", "#7B1FA2")
    markers = ("s", "o", "^", "v", "D")
    max_x, max_y = 1e-6, 1.0
    for idx, cv in enumerate(curves):
        xs = np.asarray(cv["x"], dtype=float)
        ys = np.asarray(cv["y"], dtype=float)
        col = str(cv.get("color") or palette[idx % len(palette)])
        mk = str(cv.get("marker") or markers[idx % len(markers)])
        step = max(1, len(xs) // 24)
        ax_l.plot(xs, ys, color=col, linewidth=2.0, marker=mk, markevery=step, markersize=4.8, label=str(cv["label"]))
        if len(xs) > 0:
            max_x = max(max_x, float(xs.max()))
            max_y = max(max_y, float(ys.max()))
            xe, ye = float(xs[-1]), float(ys[-1])
            ax_l.annotate(
                f"{int(round(ye))}", xy=(xe, ye), xytext=(max(0.05 * max_x, xe * 0.72), ye),
                fontsize=9.5, fontweight="bold", color=col, va="center",
                arrowprops=dict(arrowstyle="-|>", color=col, lw=1.2, ls="--"),
            )
    ax_l.set_xlim(0.0, max_x * 1.12)
    ax_l.set_ylim(0.0, max_y * 1.16)
    ax_l.set_xlabel(x_label, fontsize=11.5, fontweight="bold")
    ax_l.set_ylabel(y_label, fontsize=11.5, fontweight="bold")
    ax_l.legend(loc="upper left", frameon=False, fontsize=9.8)
    ax_l.grid(alpha=0.22, linestyle="--")
    ax_l.text(0.5, -0.18, "(a)", transform=ax_l.transAxes, ha="center", va="top", fontsize=12.0, fontweight="bold")

    # Dashed green highlight oval on left + bold green arrow pointing right
    zx, zy, zw, zh = zoom_box if zoom_box else (0.04 * max_x, 0.14 * max_y, 0.14 * max_x, 0.28 * max_y)
    ax_l.add_patch(mpatches.Ellipse((zx, zy), zw, zh, fill=False, edgecolor="#16A34A", linewidth=2.2, linestyle="--", zorder=5))
    ax_l.annotate(
        "", xy=(1.10, 0.42), xycoords=ax_l.transAxes,
        xytext=(zx + zw * 0.45, zy), textcoords=ax_l.transData,
        arrowprops=dict(arrowstyle="-|>", color="#16A34A", lw=2.6, mutation_scale=16),
        annotation_clip=False,
    )

    # Right panel: green bars + black connected marker line
    b_xs = np.arange(len(bar_labels))
    b_ys = np.asarray(bar_values, dtype=float)
    bars = ax_r.bar(b_xs, b_ys, width=0.28, color="#4ADE80", edgecolor="#166534", linewidth=1.1, label=bar_legend, zorder=2)
    ax_r.plot(b_xs, b_ys, "-o", color="#1F2937", linewidth=1.6, markersize=5.5, zorder=3)
    b_max = max(float(b_ys.max()) if len(b_ys) else 1.0, 1.0)
    for bx, by in zip(b_xs, b_ys):
        ax_r.text(bx, by + 0.03 * b_max, f"{int(round(by))}", ha="center", va="bottom", fontsize=10.2, fontweight="bold", color="#111827")
    ax_r.set_xticks(b_xs)
    ax_r.set_xticklabels(list(bar_labels), fontsize=9.8)
    ax_r.set_ylim(0.0, b_max * 1.24)
    ax_r.set_xlabel(bar_x_label, fontsize=11.5, fontweight="bold")
    ax_r.set_ylabel(bar_y_label, fontsize=11.5, fontweight="bold")
    ax_r.legend(loc="upper left", frameon=False, fontsize=9.8)
    ax_r.grid(axis="y", alpha=0.22, linestyle="--")
    ax_r.text(0.5, -0.18, "(b)", transform=ax_r.transAxes, ha="center", va="top", fontsize=12.0, fontweight="bold")

    fig.subplots_adjust(left=0.075, right=0.98, top=0.90 if title else 0.96, bottom=0.18)
    out_p = Path(out_png)
    from .pub_font_style import apply_pub_tnr_text
    apply_pub_tnr_text(fig)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=180, facecolor="#FFFFFF")
    plt.close(fig)
    return {"ok": True, "template_id": "TPL-05", "out_png": str(out_p), "n_curves": len(curves), "n_bars": len(bar_labels)}

from .paper_archetypes_energy import render_tpl06_energy_budget  # noqa: E402,F401
