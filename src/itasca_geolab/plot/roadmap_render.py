"""Journal-grade adaptive roadmap renderer built on FLOW-01/02 publication visual primitives."""
from __future__ import annotations

import json
import os
import textwrap
import threading
import time
from pathlib import Path
from typing import Any

from .flow_archetypes import (
    _draw_ortho_arrow,
    _draw_v2_card,
    _measure_card_height,
    _safe_mpl_text,
    render_flow01_coupling_loop,
    render_flow02_calibration_loop,
)
from .pub_font_style import configure_pub_tnr_cjk_fonts
from .roadmap_ir import ir_hash, validate_ir
from .roadmap_layout import count_segment_crossings, layout_roadmap

_RENDER_LOCK = threading.Lock()

_EDGE_COLORS: dict[str, tuple[str, str]] = {
    "flow": ("#1E293B", "-"),
    "coupling": ("#B45309", "--"),
    "calibration": ("#1D4ED8", "--"),
    "feedback": ("#DC2626", "-."),
}

_CARD_PALETTE: list[tuple[str, str]] = [
    ("#FFF7ED", "#EA580C"),
    ("#F0FDF4", "#16A34A"),
    ("#EFF6FF", "#2563EB"),
    ("#F3E8FF", "#9333EA"),
    ("#FEFCE8", "#CA8A04"),
    ("#ECFDF5", "#059669"),
]


def _count_truncations(ir: dict[str, Any]) -> int:
    bad = 0
    def _walk(v: Any) -> None:
        nonlocal bad
        if isinstance(v, str):
            if "…" in v or "..." in v:
                bad += 1
        elif isinstance(v, dict):
            for val in v.values():
                _walk(val)
        elif isinstance(v, list):
            for val in v:
                _walk(val)
    _walk(ir)
    return bad


def _measure_node_sizes(nodes: list[dict[str, Any]]) -> dict[str, tuple[float, float]]:
    sizes: dict[str, tuple[float, float]] = {}
    for n in nodes:
        nid = str(n["id"])
        lbl = _safe_mpl_text(str(n.get("label") or ""))
        sub = _safe_mpl_text(str(n.get("sublabel") or ""))
        kind = str(n.get("kind") or "process")
        w = 4.9 if sub else 3.8
        if len(lbl) > 22 or len(sub) > 36:
            w = 5.6
        h, _ = _measure_card_height(lbl, sub, w, head_size=10.6, body_size=8.9, wrap_width=46, min_h=0.68)
        if kind == "decision":
            w = max(w * 0.92, 3.8)
            h = max(h * 1.18, 1.12)
        sizes[nid] = (round(w, 3), round(h, 3))
    return sizes


def _draw_graph_flow_style(
    ir: dict[str, Any],
    sizes: dict[str, tuple[float, float]],
    *,
    h_gap: float,
    v_gap: float,
    lane_gap: float,
    dpi: int,
) -> tuple[Any, dict[str, Any], list[tuple[str, str]], int]:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.patches as mpatches
    import matplotlib.pyplot as plt

    configure_pub_tnr_cjk_fonts()
    plt.rcParams["text.usetex"] = False
    plt.rcParams["svg.fonttype"] = "path"

    nodes = ir["nodes"]
    lay = layout_roadmap(ir, sizes, h_gap=h_gap, v_gap=v_gap, lane_gap=lane_gap)
    pos = lay["positions"]

    max_lane_x = max((b["lane_x"] for b in lay["back_edges"]), default=lay["max_right"])
    right_bound = max(lay["max_right"] + 1.4, max_lane_x + 1.8)
    left_bound = lay["min_left"] - 1.2
    y_vals = [yc for yc in lay["y_centers"].values()]
    top_y = (max(y_vals) + max(lay["layer_heights"].values(), default=1.0) / 2.0 + 1.45) if y_vals else 2.0
    bot_y = (min(y_vals) - max(lay["layer_heights"].values(), default=1.0) / 2.0 - 0.75) if y_vals else -2.0

    span_w = max(9.6, right_bound - left_bound)
    span_h = max(7.2, top_y - bot_y)
    fig_w = min(15.5, max(10.2, span_w * 0.96))
    fig_h = min(22.0, max(7.6, span_h * 0.90))

    fig, ax = plt.subplots(figsize=(fig_w, fig_h), dpi=dpi, facecolor="#FFFFFF")
    ax.set_xlim(left_bound, right_bound)
    ax.set_ylim(bot_y, top_y)
    ax.axis("off")

    title = str(ir.get("title") or f"{ir.get('case_id', '')} 技术路线图")
    subtitle = str(ir.get("subtitle") or "")
    mid_x = (left_bound + right_bound) / 2.0
    t_artist = ax.text(mid_x, top_y - 0.24, _safe_mpl_text(title), ha="center", va="top", fontsize=14.0, fontweight="bold", color="#0F172A", zorder=6)
    sub_artist = None
    if subtitle:
        sub_artist = ax.text(mid_x, top_y - 0.72, _safe_mpl_text(subtitle), ha="center", va="top", fontsize=9.6, color="#475569", zorder=6)

    audit_items: list[tuple[str, str, Any]] = [("title", "hdr", t_artist)]
    if sub_artist is not None:
        audit_items.append(("subtitle", "hdr", sub_artist))

    for idx, n in enumerate(nodes):
        nid = str(n["id"])
        xc, yc = pos[nid]
        w, h = sizes[nid]
        kind = str(n.get("kind") or "process")
        lbl = str(n.get("label") or "")
        sub = str(n.get("sublabel") or "")

        if kind == "decision":
            pts = [(xc, yc + h / 2.0), (xc + w / 2.0, yc), (xc, yc - h / 2.0), (xc - w / 2.0, yc)]
            patch = mpatches.Polygon(pts, closed=True, facecolor="#FEF9C3", edgecolor="#CA8A04", linewidth=2.0, zorder=4)
            ax.add_patch(patch)
            audit_items.append((f"patch_{nid}", f"node_{nid}", patch))
            txt_full = f"{_safe_mpl_text(lbl)}\n{_safe_mpl_text(sub)}" if sub else _safe_mpl_text(lbl)
            tl = ax.text(xc, yc, txt_full, ha="center", va="center", fontsize=9.8, fontweight="bold", color="#713F12", zorder=5)
            audit_items.append((f"lbl_{nid}", f"node_{nid}", tl))
        else:
            fc, ec = ("#E2E8F0", "#334155") if kind == "io" and idx == 0 else _CARD_PALETTE[idx % len(_CARD_PALETTE)]
            _draw_v2_card(ax, xc, yc, w, h, lbl, sub, fc, ec, head_size=10.5, body_size=8.8, wrap_width=44, audit_list=audit_items, group_id=f"node_{nid}")

    polylines: list[list[tuple[float, float]]] = []
    for e_idx, e in enumerate(lay["forward_edges"]):
        u, v = str(e["src"]), str(e["dst"])
        ux, uy = pos[u]
        vx, vy = pos[v]
        _, uh = sizes[u]
        _, vh = sizes[v]
        y_start = uy - uh / 2.0 - 0.03
        y_end = vy + vh / 2.0 + 0.03
        col, ls = _EDGE_COLORS.get(str(e.get("kind") or "flow"), ("#1E293B", "-"))
        if abs(ux - vx) < 0.05:
            pts = [(ux, y_start), (vx, y_end)]
        else:
            mid_y = (y_start + y_end) / 2.0
            pts = [(ux, y_start), (ux, mid_y), (vx, mid_y), (vx, y_end)]
        _draw_ortho_arrow(ax, pts, color=col, lw=1.8, ls=ls, zorder=3)
        polylines.append(pts)
        elbl = str(e.get("label") or "").strip()
        if elbl:
            mx = vx + 0.35 if abs(ux - vx) < 0.05 else (ux + vx) / 2.0
            my = (y_start + y_end) / 2.0
            te = ax.text(mx, my, _safe_mpl_text(elbl), ha="left" if abs(ux - vx) < 0.05 else "center", va="center", fontsize=8.4, fontweight="bold", color=col,
                         bbox=dict(boxstyle="round,pad=0.14", facecolor="#FFFFFF", edgecolor="none", alpha=0.92), zorder=6)
            audit_items.append((f"elbl_f_{e_idx}", f"ef_{e_idx}", te))

    for be in lay["back_edges"]:
        u, v = str(be["src"]), str(be["dst"])
        ux, uy = pos[u]
        vx, vy = pos[v]
        uw, _ = sizes[u]
        vw, _ = sizes[v]
        lx = float(be["lane_x"])
        col, ls = _EDGE_COLORS.get(str(be.get("kind") or "feedback"), ("#2563EB", "--"))
        sx = ux + uw / 2.0 + 0.04
        tx = vx + vw / 2.0 + 0.04
        y_out = uy - float(be["lane_idx"]) * 0.12
        pts = [(sx, y_out), (lx, y_out), (lx, vy), (tx, vy)]
        _draw_ortho_arrow(ax, pts, color=col, lw=1.85, ls=ls, zorder=4)
        polylines.append(pts)
        blbl = str(be.get("label") or "").strip()
        if blbl:
            by = (y_out + vy) / 2.0
            wrapped_blbl = "\n".join(textwrap.fill(blbl, width=10)) if "$" not in blbl and len(blbl) > 10 else _safe_mpl_text(blbl)
            _draw_v2_card(ax, lx, by, 1.50, 0.95, wrapped_blbl, "", "#FEF3C7", "#D97706", head_size=8.6, head_color="#78350F", audit_list=audit_items, group_id=f"eb_{be['idx']}")

    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    pixel_boxes: list[tuple[str, str, float, float, float, float]] = []
    for item_id, group_id, artist in audit_items:
        try:
            bb = artist.get_window_extent(renderer=renderer)
            if bb.width > 0 and bb.height > 0:
                pixel_boxes.append((item_id, group_id, float(bb.x0), float(bb.y0), float(bb.x1), float(bb.y1)))
        except Exception:
            continue

    raw_overlaps: list[tuple[str, str]] = []
    for i in range(len(pixel_boxes)):
        id1, g1, ax0, ay0, ax1, ay1 = pixel_boxes[i]
        for j in range(i + 1, len(pixel_boxes)):
            id2, g2, bx0, by0, bx1, by1 = pixel_boxes[j]
            if g1 == g2 and (id1.startswith("patch_") or id2.startswith("patch_")):
                continue
            if ax0 < bx1 - 1.0 and ax1 > bx0 + 1.0 and ay0 < by1 - 1.0 and ay1 > by0 + 1.0:
                raw_overlaps.append((id1, id2))

    seg_crossings = count_segment_crossings(polylines) + int(lay.get("crossings") or 0)
    return fig, lay, raw_overlaps, seg_crossings


def render_roadmap(
    ir: dict[str, Any],
    out_dir: str | Path,
    *,
    title: str | None = None,
    dpi: int = 200,
    max_retries: int = 3,
) -> dict[str, Any]:
    with _RENDER_LOCK:
        return _render_roadmap_unlocked(ir, out_dir, title=title, dpi=dpi, max_retries=max_retries)


def _render_roadmap_unlocked(
    ir: dict[str, Any],
    out_dir: str | Path,
    *,
    title: str | None = None,
    dpi: int = 200,
    max_retries: int = 3,
) -> dict[str, Any]:
    import matplotlib.pyplot as plt

    eff_ir = dict(ir)
    if title:
        eff_ir["title"] = title
    errs = validate_ir(eff_ir)
    if errs:
        raise ValueError(f"Invalid roadmap IR: {'; '.join(errs)}")

    digest = ir_hash(eff_ir)
    short_h = digest[:8]
    out_p = Path(out_dir)
    out_p.mkdir(parents=True, exist_ok=True)
    png_name = f"roadmap_{short_h}.png"
    svg_name = f"roadmap_{short_h}.svg"

    os.environ.setdefault("MPLBACKEND", "Agg")
    try:
        import matplotlib
        if matplotlib.get_backend().lower() != "agg":
            matplotlib.use("Agg", force=False)
    except Exception:
        pass

    png_path = out_p / png_name
    svg_path = out_p / svg_name
    trunc_cnt = _count_truncations(eff_ir)

    archetype = str(eff_ir.get("archetype") or "")
    flow_spec = eff_ir.get("flow_spec") if isinstance(eff_ir.get("flow_spec"), dict) else None
    crossings = 0
    overlaps: list[tuple[str, str]] = []
    back_edges_cnt = sum(1 for e in eff_ir["edges"] if e.get("kind") in ("coupling", "calibration", "feedback"))

    if flow_spec and archetype in ("flow01_floor", "flow02_floor", "adaptive_composite"):
        eff_title = title or str(flow_spec.get("title") or eff_ir.get("title") or "")
        eff_sub = str(flow_spec.get("subtitle") or eff_ir.get("subtitle") or "")
        if archetype == "flow01_floor":
            res = render_flow01_coupling_loop(
                title=eff_title,
                subtitle=eff_sub,
                start_label=flow_spec.get("start_label"),
                loop_frame_label=flow_spec.get("loop_frame_label"),
                init_blocks=flow_spec.get("init_blocks") or [],
                loop_condition=str(flow_spec.get("loop_condition") or "迭代收敛?"),
                loop_steps=flow_spec.get("loop_steps") or [],
                loop_update_label=str(flow_spec.get("loop_update_label") or "$k \\leftarrow k+1$"),
                exit_blocks=flow_spec.get("exit_blocks") or [],
                parallel_branches=flow_spec.get("parallel_branches"),
                secondary_loops=flow_spec.get("secondary_loops"),
                out_png=png_path,
                out_svg=svg_path,
            )
        else:
            res = render_flow02_calibration_loop(
                title=eff_title,
                subtitle=eff_sub,
                stages=flow_spec.get("stages") or [],
                convergence_question=str(flow_spec.get("convergence_question") or "误差收敛?"),
                feedback_label=str(flow_spec.get("feedback_label") or "迭代修正"),
                validation_stage=flow_spec.get("validation_stage") or {"title": "独立盲验证", "body": ""},
                parallel_tracks=flow_spec.get("parallel_tracks"),
                feedback_loops=flow_spec.get("feedback_loops"),
                out_png=png_path,
                out_svg=svg_path,
            )
            back_edges_cnt = int(res.get("n_feedback_loops", back_edges_cnt))
        crossings = int(res.get("crossings", 0))
        overlaps = [tuple(x) for x in (res.get("overlap_pairs") or [])]
    else:
        sizes = _measure_node_sizes(eff_ir["nodes"])
        h_gap, v_gap, lane_gap = 1.15, 0.95, 1.35
        fig = None
        lay: dict[str, Any] = {}
        for _ in range(max(1, max_retries + 1)):
            if fig is not None:
                plt.close(fig)
            fig, lay, overlaps, crossings = _draw_graph_flow_style(eff_ir, sizes, h_gap=h_gap, v_gap=v_gap, lane_gap=lane_gap, dpi=dpi)
            if not overlaps and crossings == 0:
                break
            h_gap *= 1.3
            v_gap *= 1.3
            lane_gap *= 1.3
        assert fig is not None
        fig.savefig(png_path, dpi=dpi, facecolor="#FFFFFF", bbox_inches="tight", pad_inches=0.22)
        fig.savefig(svg_path, format="svg", facecolor="#FFFFFF", bbox_inches="tight", pad_inches=0.22)
        plt.close(fig)
        back_edges_cnt = len(lay.get("back_edges") or [])
        archetype = archetype or ("flow01_floor" if "coupling" in str(eff_ir.get("template") or "") else "flow02_floor")

    (out_p / "roadmap_ir.json").write_text(json.dumps(eff_ir, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    manifest = {
        "ok": len(overlaps) == 0 and crossings == 0 and trunc_cnt == 0,
        "case_id": str(eff_ir.get("case_id") or ""),
        "archetype": archetype,
        "template": str(eff_ir.get("template") or archetype),
        "ir_hash": digest,
        "png": png_name,
        "svg": svg_name,
        "nodes": len(eff_ir["nodes"]),
        "edges": len(eff_ir["edges"]),
        "back_edges": back_edges_cnt,
        "crossings": crossings,
        "overlaps": len(overlaps),
        "truncated_count": trunc_cnt,
        "overlap_pairs": [list(p) for p in overlaps[:8]],
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    (out_p / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    if png_path.is_file() and png_path.stat().st_size > 0:
        for old_f in out_p.glob("roadmap_*"):
            if old_f.suffix.lower() in (".png", ".svg") and old_f.name not in (png_name, svg_name):
                try:
                    old_f.unlink()
                except OSError:
                    pass
    return manifest
