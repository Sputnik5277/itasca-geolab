"""Shared shadow-card, STIX mathtext, dynamic sizing, and orthogonal arrow primitives for FLOW-01/02/Adaptive."""
from __future__ import annotations

import textwrap
from pathlib import Path
from typing import Any, Sequence


def _safe_mpl_text(txt: str) -> str:
    lines = str(txt or "").replace("\r", " ").splitlines()
    out: list[str] = []
    for raw_line in lines:
        s = raw_line.strip()
        if "$" not in s:
            out.append(s)
            continue
        if s.count("$") % 2 == 1:
            out.append(s.replace("$", ""))
            continue
        s_norm = s.replace("\\le ", "\\leq ").replace("\\ge ", "\\geq ").replace("\\%", "%")
        try:
            from matplotlib.mathtext import MathTextParser
            MathTextParser("agg").parse(s_norm)
            out.append(s_norm)
        except Exception:
            out.append(s_norm.replace("$", ""))
    return "\n".join(out)


def _wrap_body_lines(body: str, wrap_width: int) -> str:
    if not body:
        return ""
    out_lines: list[str] = []
    for raw_ln in str(body).splitlines():
        ln = _safe_mpl_text(raw_ln)
        if not ln:
            continue
        if "$" in ln or len(ln) <= wrap_width:
            out_lines.append(ln)
        else:
            out_lines.append(textwrap.fill(ln, width=wrap_width))
    return "\n".join(out_lines)


def _estimate_text_display_units(s: str) -> float:
    total = 0.0
    for ch in s:
        if ord(ch) > 127:
            total += 1.75
        else:
            total += 1.0
    return total


def _measure_card_height(
    heading: str,
    body: str,
    w: float,
    *,
    head_size: float = 11.2,
    body_size: float = 9.3,
    wrap_width: int = 58,
    min_h: float = 0.56,
) -> tuple[float, str]:
    wrapped = _wrap_body_lines(body, wrap_width)
    if not wrapped:
        est_lines = max(1, int(_estimate_text_display_units(heading) / max(10.0, w * 7.5)) + 1)
        h = max(min_h, 0.34 + 0.24 * est_lines)
        return round(h, 3), ""
    lines = wrapped.splitlines()
    # Account for wide CJK/math lines relative to card width
    line_count = len(lines)
    # Approximate line height in data units (~0.24 per line at fontsize 9.3 on ~12-unit canvas)
    body_h = line_count * (0.235 * (body_size / 9.3)) + 0.16
    head_h = 0.42 * (head_size / 11.2)
    h = max(min_h, head_h + body_h + 0.14)
    return round(h, 3), wrapped


def _draw_v2_card(
    ax: Any,
    cx: float,
    cy: float,
    w: float,
    h: float,
    heading: str,
    body: str,
    fc: str,
    ec: str,
    *,
    ls: str = "-",
    head_size: float = 11.4,
    body_size: float = 9.4,
    head_color: str = "#0F172A",
    wrap_width: int = 58,
    zorder_base: int = 7,
    audit_list: list[tuple[str, str, Any]] | None = None,
    group_id: str = "",
) -> None:
    import matplotlib.patches as mpatches

    sh = mpatches.FancyBboxPatch(
        (cx - w / 2 + 0.04, cy - h / 2 - 0.05), w, h,
        boxstyle="round,pad=0.05,rounding_size=0.14",
        facecolor="#CBD5E1", edgecolor="none", alpha=0.42, zorder=zorder_base - 1,
    )
    ax.add_patch(sh)
    box = mpatches.FancyBboxPatch(
        (cx - w / 2, cy - h / 2), w, h,
        boxstyle="round,pad=0.05,rounding_size=0.14",
        facecolor=fc, edgecolor=ec, linewidth=1.9, linestyle=ls, zorder=zorder_base,
    )
    ax.add_patch(box)
    gid = group_id or f"card_{round(cx, 2)}_{round(cy, 2)}"
    if audit_list is not None:
        audit_list.append((f"patch_{gid}", gid, box))

    safe_head = _safe_mpl_text(heading)
    wrapped = _wrap_body_lines(body, wrap_width)
    if wrapped:
        hy = cy + h * 0.5 - 0.22
        th = ax.text(cx, hy, safe_head, ha="center", va="center", fontsize=head_size, fontweight="bold", color=head_color, zorder=zorder_base + 2)
        div_y = hy - 0.17
        ax.plot([cx - w * 0.44, cx + w * 0.44], [div_y, div_y], color=ec, lw=0.8, alpha=0.35, zorder=zorder_base + 1)
        body_mid = 0.5 * (div_y + (cy - h * 0.5))
        tb = ax.text(cx, body_mid, wrapped, ha="center", va="center", fontsize=body_size, color="#1E293B", linespacing=1.34, zorder=zorder_base + 2)
        if audit_list is not None:
            audit_list.append((f"head_{gid}", gid, th))
            audit_list.append((f"body_{gid}", gid, tb))
    else:
        th = ax.text(cx, cy, safe_head, ha="center", va="center", fontsize=head_size + 0.2, fontweight="bold", color=head_color, zorder=zorder_base + 2)
        if audit_list is not None:
            audit_list.append((f"head_{gid}", gid, th))


def _draw_ortho_arrow(
    ax: Any,
    pts: Sequence[tuple[float, float]],
    *,
    color: str = "#1E293B",
    lw: float = 1.9,
    ls: str = "-",
    zorder: int = 4,
) -> None:
    if len(pts) < 2:
        return
    if len(pts) > 2:
        xs = [p[0] for p in pts[:-1]]
        ys = [p[1] for p in pts[:-1]]
        ax.plot(xs, ys, color=color, lw=lw, linestyle=ls, zorder=zorder)
    x_prev, y_prev = pts[-2]
    x_end, y_end = pts[-1]
    ax.annotate(
        "",
        xy=(x_end, y_end),
        xytext=(x_prev, y_prev),
        arrowprops=dict(arrowstyle="-|>,head_width=0.28,head_length=0.46", color=color, lw=lw, ls=ls),
        zorder=zorder,
    )


def _save_fig_outputs(fig: Any, out_png: str | Path, out_svg: str | Path | None, *, dpi: int = 200) -> tuple[Path, Path | None]:
    import matplotlib.pyplot as plt

    out_p = Path(out_png)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=dpi, facecolor="#FFFFFF", bbox_inches="tight", pad_inches=0.22)
    svg_p: Path | None = None
    if out_svg is not None:
        svg_p = Path(out_svg)
        svg_p.parent.mkdir(parents=True, exist_ok=True)
        plt.rcParams["svg.fonttype"] = "path"
        fig.savefig(svg_p, format="svg", facecolor="#FFFFFF", bbox_inches="tight", pad_inches=0.22)
    plt.close(fig)
    return out_p, svg_p
def _seg_intersects_aabb(
    x1: float, y1: float, x2: float, y2: float,
    xmin: float, ymin: float, xmax: float, ymax: float,
) -> bool:
    """Liang-Barsky exact segment vs axis-aligned bounding box intersection."""
    dx = x2 - x1
    dy = y2 - y1
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x1 - xmin), (dx, xmax - x1), (-dy, y1 - ymin), (dy, ymax - y1)):
        if abs(p) < 1e-12:
            if q < 0.0:
                return False
        else:
            r = q / p
            if p < 0.0:
                if r > t1:
                    return False
                if r > t0:
                    t0 = r
            else:
                if r < t0:
                    return False
                if r < t1:
                    t1 = r
    return t0 <= t1


def detect_text_polyline_collisions(
    fig: Any,
    text_items: Sequence[tuple[str, Any]],
    polylines: Sequence[Sequence[tuple[float, float]]],
    *,
    pad_px: float = 2.0,
) -> list[tuple[str, str]]:
    """Detect display-space intersections between text artist bboxes and arrow/loop polylines."""
    if not text_items or not polylines:
        return []
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    hits: list[tuple[str, str]] = []
    for label_id, artist in text_items:
        if artist is None:
            continue
        try:
            ax = artist.axes
            bb = artist.get_window_extent(renderer=renderer)
        except Exception:
            continue
        if bb is None or bb.width <= 0 or bb.height <= 0:
            continue
        xmin = float(bb.x0) - pad_px
        xmax = float(bb.x1) + pad_px
        ymin = float(bb.y0) - pad_px
        ymax = float(bb.y1) + pad_px
        for p_idx, pts in enumerate(polylines):
            if len(pts) < 2:
                continue
            try:
                px_pts = ax.transData.transform(list(pts))
            except Exception:
                continue
            for s_idx in range(len(px_pts) - 1):
                x1, y1 = float(px_pts[s_idx][0]), float(px_pts[s_idx][1])
                x2, y2 = float(px_pts[s_idx + 1][0]), float(px_pts[s_idx + 1][1])
                if _seg_intersects_aabb(x1, y1, x2, y2, xmin, ymin, xmax, ymax):
                    hits.append((str(label_id), f"poly_{p_idx}_seg_{s_idx}"))
                    break
    return hits


FLOW_ARCHETYPE_CATALOG: dict[str, dict[str, Any]] = {
    "FLOW-01": {
        "id": "FLOW-01",
        "title": "多场弱耦合时间步推进与参数动态更新流程图 (v3 自适应阴影卡片 · STIX 公式)",
        "layout": "Init blocks -> Time decision diamond -> Dashed sequential coupling loop + parallel branches + right update -> Loading & End",
        "gui_atom": "Structured workflow_dag JSON (drives both preflight contract & publication vector diagram)",
        "renderer": "render_flow01_coupling_loop",
        "tags": ["FLOW-01", "flowchart", "coupling_loop", "parameter_update", "FVM_DEM", "Fig7"],
    },
    "FLOW-02": {
        "id": "FLOW-02",
        "title": "试验约束参数降维与迭代收敛标定闭环流程图 (v3 自适应阴影卡片 · STIX 公式)",
        "layout": "Staged vertical calibration pipeline + parallel tracks -> Convergence diamond -> Nested orthogonal feedback channels -> Independent blind validation",
        "gui_atom": "Structured calibration_plan JSON (BTS->pb_ten then UCS->pb_coh decoupled calibration)",
        "renderer": "render_flow02_calibration_loop",
        "tags": ["FLOW-02", "flowchart", "calibration_loop", "parameter_reduction", "PSO", "decoupled_BTS_UCS", "Fig14"],
    },
    "FLOW-ADAPTIVE": {
        "id": "FLOW-ADAPTIVE",
        "title": "基于 FLOW-01/02 下限的自适应技术路线图（阴影卡片 + 虚线容器 + 正交嵌套零交叉回环）",
        "layout": "FLOW-01/FLOW-02 visual floor with adaptive step counts, parallel tracks, nested orthogonal loops, and SVG/PNG output",
        "gui_atom": "Adaptive roadmap_ir.json (flow01_floor / flow02_floor / adaptive_composite)",
        "renderer": "render_roadmap",
        "tags": ["FLOW-ADAPTIVE", "FLOW-IR", "roadmap_ir", "adaptive", "flow01_floor", "flow02_floor"],
    },
    "FLOW-IR": {
        "id": "FLOW-IR",
        "title": "基于 FLOW-01/02 下限的自适应技术路线图（兼容别名 -> FLOW-ADAPTIVE）",
        "layout": "Alias of FLOW-ADAPTIVE",
        "gui_atom": "Adaptive roadmap_ir.json",
        "renderer": "render_roadmap",
        "tags": ["FLOW-IR", "FLOW-ADAPTIVE", "roadmap_ir", "adaptive"],
    },
}
def _draw_labeled_arrow(
    ax: Any,
    x1: float, y1: float, x2: float, y2: float,
    lbl: str = "", lx: float = 0.0, ly: float = 0.0, col: str = "#1E293B",
) -> None:
    ax.annotate("", xy=(x2, y2), xytext=(x1, y1), arrowprops=dict(arrowstyle="-|>,head_width=0.28,head_length=0.46", color=col, lw=1.9), zorder=6)
    if lbl:
        ax.text(lx, ly, _safe_mpl_text(lbl), ha="center", va="center", fontsize=9.8, fontweight="bold", color="#0F172A",
                bbox=dict(boxstyle="round,pad=0.14", fc="white", ec="none", alpha=0.92), zorder=7)


def _draw_decision_diamond(
    ax: Any,
    cx: float, cy: float, half_w: float, half_h: float,
    text: str, *, fc: str, ec: str, text_color: str, fontsize: float = 10.2, zorder: int = 4,
) -> None:
    import matplotlib.patches as mpatches
    poly = mpatches.Polygon(
        [[cx, cy + half_h], [cx + half_w, cy], [cx, cy - half_h], [cx - half_w, cy]],
        facecolor=fc, edgecolor=ec, linewidth=2.0, zorder=zorder,
    )
    ax.add_patch(poly)
    ax.text(cx, cy, _safe_mpl_text(text), ha="center", va="center", fontsize=fontsize, fontweight="bold", color=text_color, zorder=zorder + 1)


def _draw_parallel_split_arrows(ax: Any, cx: float, top_y: float, nxt_cy: float, nxt_h: float, b_xs: Sequence[float]) -> None:
    split_y = top_y - 0.14
    ax.plot([cx, cx], [top_y - 0.03, split_y], color="#1E293B", lw=1.85, zorder=4)
    ax.plot([b_xs[0], b_xs[-1]], [split_y, split_y], color="#1E293B", lw=1.85, zorder=4)
    for bx in b_xs:
        _draw_ortho_arrow(ax, [(bx, split_y), (bx, nxt_cy + nxt_h / 2.0 + 0.04)])


def _draw_parallel_merge_arrows(ax: Any, cx: float, bot_y: float, nxt_cy: float, nxt_h: float, b_xs: Sequence[float]) -> None:
    merge_y = bot_y - 0.16
    for bx in b_xs:
        ax.plot([bx, bx], [bot_y - 0.03, merge_y], color="#1E293B", lw=1.85, zorder=4)
    ax.plot([b_xs[0], b_xs[-1]], [merge_y, merge_y], color="#1E293B", lw=1.85, zorder=4)
    _draw_ortho_arrow(ax, [(cx, merge_y), (cx, nxt_cy + nxt_h / 2.0 + 0.04)])
