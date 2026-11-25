"""Journal-grade Matplotlib renderer for cycle-aware Declarative Graph IR roadmaps."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from .pub_font_style import configure_pub_tnr_cjk_fonts
from .roadmap_ir import MODULE_LABELS, ir_hash, validate_ir
from .roadmap_layout import detect_overlaps, layout_roadmap

_MODULE_COLORS: dict[str, tuple[str, str]] = {
    "prompt": ("#EFF6FF", "#2563EB"),
    "theory": ("#F5F3FF", "#7C3AED"),
    "code": ("#ECFDF5", "#059669"),
    "monitor": ("#FFFBEB", "#D97706"),
    "history": ("#F0FDFA", "#0D9488"),
    "post_processing": ("#FEF2F2", "#DC2626"),
    "plot": ("#EEF2FF", "#4F46E5"),
}

_EDGE_COLORS: dict[str, tuple[str, str]] = {
    "flow": ("#334155", "-"),
    "coupling": ("#B45309", "--"),
    "calibration": ("#1D4ED8", "--"),
    "feedback": ("#DC2626", "-."),
}


def _safe_mpl_text(txt: str) -> str:
    if "$" not in txt:
        return txt
    s = txt.replace("\\le ", "\\leq ").replace("\\ge ", "\\geq ").replace("\\%", "%")
    try:
        from matplotlib.mathtext import MathTextParser
        MathTextParser("agg").parse(s)
        return s
    except Exception:
        return s.replace("$", "")


def _measure_node_sizes(nodes: list[dict[str, Any]]) -> dict[str, tuple[float, float]]:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    configure_pub_tnr_cjk_fonts()
    plt.rcParams["text.usetex"] = False
    fig, ax = plt.subplots(figsize=(10, 6), dpi=150)
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 6)
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    inv = ax.transData.inverted()

    sizes: dict[str, tuple[float, float]] = {}
    for n in nodes:
        nid = str(n["id"])
        lbl = _safe_mpl_text(str(n.get("label") or ""))
        sub = _safe_mpl_text(str(n.get("sublabel") or ""))
        kind = str(n.get("kind") or "process")
        t1 = ax.text(5.0, 3.2, lbl, fontsize=10.5, fontweight="bold", ha="center", va="center")
        b1 = inv.transform_bbox(t1.get_window_extent(renderer=renderer))
        t1.remove()
        w = max(2.4, b1.width + 0.55)
        h = max(0.55, b1.height + 0.36)
        if sub:
            t2 = ax.text(5.0, 2.8, sub, fontsize=8.4, ha="center", va="center")
            b2 = inv.transform_bbox(t2.get_window_extent(renderer=renderer))
            t2.remove()
            w = max(w, b2.width + 0.58)
            h = max(0.96, b1.height + b2.height + 0.48)
        if kind == "decision":
            w = max(w * 1.16, 3.1)
            h = max(h * 1.24, 1.15)
        sizes[nid] = (round(w, 3), round(h, 3))
    plt.close(fig)
    return sizes


def _draw_once(
    ir: dict[str, Any],
    sizes: dict[str, tuple[float, float]],
    *,
    h_gap: float,
    v_gap: float,
    lane_gap: float,
    dpi: int,
) -> tuple[Any, dict[str, Any], list[tuple[str, str]]]:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.patches as mpatches
    import matplotlib.pyplot as plt
    from matplotlib.path import Path as MplPath

    configure_pub_tnr_cjk_fonts()
    plt.rcParams["text.usetex"] = False
    plt.rcParams["svg.fonttype"] = "path"

    nodes = ir["nodes"]
    node_by_id = {str(n["id"]): n for n in nodes}
    lay = layout_roadmap(ir, sizes, h_gap=h_gap, v_gap=v_gap, lane_gap=lane_gap)
    pos = lay["positions"]

    max_lane_x = max((b["lane_x"] for b in lay["back_edges"]), default=lay["max_right"])
    right_bound = max(lay["max_right"] + 1.1, max_lane_x + 1.8)
    left_bound = lay["min_left"] - 1.9
    y_vals = [yc for yc in lay["y_centers"].values()]
    top_y = (max(y_vals) + max(lay["layer_heights"].values(), default=1.0) / 2.0 + 1.45) if y_vals else 2.0
    bot_y = (min(y_vals) - max(lay["layer_heights"].values(), default=1.0) / 2.0 - 0.75) if y_vals else -2.0

    span_w = max(8.5, right_bound - left_bound)
    span_h = max(6.5, top_y - bot_y)
    fig_w = min(15.5, max(9.6, span_w * 0.92))
    fig_h = min(18.0, max(6.8, span_h * 0.88))

    fig, ax = plt.subplots(figsize=(fig_w, fig_h), dpi=dpi)
    fig.patch.set_facecolor("#FFFFFF")
    ax.set_facecolor("#FFFFFF")
    ax.set_xlim(left_bound, right_bound)
    ax.set_ylim(bot_y, top_y)
    ax.axis("off")

    title = str(ir.get("title") or f"{ir.get('case_id', '')} 自适应技术路线图")
    subtitle = str(ir.get("subtitle") or "")
    t_artist = ax.text(
        (left_bound + right_bound) / 2.0,
        top_y - 0.24,
        title,
        ha="center",
        va="top",
        fontsize=13.6,
        fontweight="bold",
        color="#0F172A",
        zorder=6,
    )
    sub_artist = None
    if subtitle:
        sub_artist = ax.text(
            (left_bound + right_bound) / 2.0,
            top_y - 0.72,
            subtitle,
            ha="center",
            va="top",
            fontsize=9.4,
            color="#475569",
            zorder=6,
        )

    audit_items: list[tuple[str, str, Any]] = [("title", "hdr", t_artist)]
    if sub_artist is not None:
        audit_items.append(("subtitle", "hdr", sub_artist))

    # Draw per-layer module pill badges on the left rail
    layers = lay["layers"]
    for lv, yc in lay["y_centers"].items():
        lv_nodes = [nid for nid in lay["order"][lv] if nid in node_by_id]
        if not lv_nodes:
            continue
        mod = str(node_by_id[lv_nodes[0]].get("module") or "theory")
        bg, fg = _MODULE_COLORS.get(mod, ("#F8FAFC", "#334155"))
        lh = lay["layer_heights"].get(lv, 1.0)
        band = mpatches.FancyBboxPatch(
            (lay["min_left"] - 1.65, yc - lh / 2.0 - 0.12),
            (lay["max_right"] - lay["min_left"]) + 2.05,
            lh + 0.24,
            boxstyle="round,pad=0.06,rounding_size=0.14",
            facecolor=bg,
            edgecolor=fg,
            linewidth=0.7,
            alpha=0.38,
            zorder=1,
        )
        ax.add_patch(band)
        m_lbl = ax.text(
            lay["min_left"] - 1.52,
            yc,
            MODULE_LABELS.get(mod, mod),
            ha="left",
            va="center",
            fontsize=8.6,
            fontweight="bold",
            color=fg,
            zorder=3,
        )
        audit_items.append((f"mod_{lv}", f"mod_{lv}", m_lbl))

    # Draw node cards and text
    for n in nodes:
        nid = str(n["id"])
        xc, yc = pos[nid]
        w, h = sizes[nid]
        mod = str(n.get("module") or "theory")
        kind = str(n.get("kind") or "process")
        bg, fg = _MODULE_COLORS.get(mod, ("#F8FAFC", "#334155"))

        if kind == "decision":
            pts = [(xc, yc + h / 2.0), (xc + w / 2.0, yc), (xc, yc - h / 2.0), (xc - w / 2.0, yc)]
            patch = mpatches.Polygon(pts, closed=True, facecolor="#FFFDF5", edgecolor=fg, linewidth=1.6, zorder=4)
        else:
            r = 0.28 if kind == "io" else 0.12
            patch = mpatches.FancyBboxPatch(
                (xc - w / 2.0, yc - h / 2.0),
                w,
                h,
                boxstyle=f"round,pad=0.02,rounding_size={r}",
                facecolor="#FFFFFF",
                edgecolor=fg,
                linewidth=1.5,
                zorder=4,
            )
        ax.add_patch(patch)
        audit_items.append((f"patch_{nid}", f"node_{nid}", patch))

        lbl = _safe_mpl_text(str(n.get("label") or ""))
        sub = _safe_mpl_text(str(n.get("sublabel") or ""))
        y_main = yc + (0.17 if sub else 0.0)
        tl = ax.text(xc, y_main, lbl, ha="center", va="center", fontsize=10.2, fontweight="bold", color="#0F172A", zorder=5)
        audit_items.append((f"lbl_{nid}", f"node_{nid}", tl))
        if sub:
            ts = ax.text(xc, yc - 0.21, sub, ha="center", va="center", fontsize=8.3, color="#334155", zorder=5)
            audit_items.append((f"sub_{nid}", f"node_{nid}", ts))

    # Draw forward edges
    for e_idx, e in enumerate(lay["forward_edges"]):
        u, v = str(e["src"]), str(e["dst"])
        ux, uy = pos[u]
        vx, vy = pos[v]
        _, uh = sizes[u]
        _, vh = sizes[v]
        y_start = uy - uh / 2.0
        y_end = vy + vh / 2.0
        col, ls = _EDGE_COLORS.get(str(e.get("kind") or "flow"), ("#334155", "-"))
        ax.annotate(
            "",
            xy=(vx, y_end),
            xytext=(ux, y_start),
            arrowprops=dict(arrowstyle="-|>,head_width=0.22,head_length=0.35", color=col, lw=1.4, ls=ls, shrinkA=1, shrinkB=1),
            zorder=3,
        )
        elbl = str(e.get("label") or "").strip()
        if elbl:
            mx = (ux + vx) / 2.0
            my = (y_start + y_end) / 2.0
            te = ax.text(
                mx,
                my,
                elbl,
                ha="center",
                va="center",
                fontsize=7.8,
                color=col,
                bbox=dict(boxstyle="round,pad=0.14", facecolor="#FFFFFF", edgecolor="none", alpha=0.92),
                zorder=5,
            )
            audit_items.append((f"elbl_f_{e_idx}", f"ef_{e_idx}", te))

    # Draw outer-arc back-edges on staggered right channels
    for be in lay["back_edges"]:
        u, v = str(be["src"]), str(be["dst"])
        ux, uy = pos[u]
        vx, vy = pos[v]
        uw, _ = sizes[u]
        vw, _ = sizes[v]
        lx = float(be["lane_x"])
        col, ls = _EDGE_COLORS.get(str(be.get("kind") or "feedback"), ("#B45309", "--"))
        sx = ux + uw / 2.0
        tx = vx + vw / 2.0
        verts = [(sx, uy), (lx, uy), (lx, vy), (tx, vy)]
        codes = [MplPath.MOVETO, MplPath.CURVE4, MplPath.CURVE4, MplPath.CURVE4]
        arr = mpatches.FancyArrowPatch(
            path=MplPath(verts, codes),
            arrowstyle="-|>,head_width=4.5,head_length=6.5",
            color=col,
            linewidth=1.55,
            linestyle=ls,
            zorder=4,
        )
        ax.add_patch(arr)
        blbl = str(be.get("label") or "").strip()
        if blbl:
            # Place back-edge label cleanly to the right of the outer lane apex
            bx = 0.125 * sx + 0.75 * lx + 0.125 * tx
            by = (uy + vy) / 2.0 + (0.28 * (be["lane_idx"] % 2 * 2 - 1) if len(lay["back_edges"]) > 1 else 0.0)
            tb = ax.text(
                bx,
                by,
                blbl,
                ha="center",
                va="center",
                fontsize=8.0,
                fontweight="bold",
                color=col,
                bbox=dict(boxstyle="round,pad=0.18", facecolor="#FFFBEB", edgecolor=col, linewidth=0.7),
                zorder=6,
            )
            audit_items.append((f"elbl_b_{be['idx']}", f"eb_{be['idx']}", tb))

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

    # Check overlaps across distinct logical groups (allow text inside its own node patch)
    raw_overlaps: list[tuple[str, str]] = []
    for i in range(len(pixel_boxes)):
        id1, g1, ax0, ay0, ax1, ay1 = pixel_boxes[i]
        for j in range(i + 1, len(pixel_boxes)):
            id2, g2, bx0, by0, bx1, by1 = pixel_boxes[j]
            if g1 == g2:
                # Inside same node: only check label vs sublabel (never text vs own patch)
                if id1.startswith("patch_") or id2.startswith("patch_"):
                    continue
            if ax0 < bx1 - 1.0 and ax1 > bx0 + 1.0 and ay0 < by1 - 1.0 and ay1 > by0 + 1.0:
                raw_overlaps.append((id1, id2))
    return fig, lay, raw_overlaps


def render_roadmap(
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

    sizes = _measure_node_sizes(eff_ir["nodes"])
    h_gap, v_gap, lane_gap = 1.05, 1.05, 1.0
    fig = None
    lay: dict[str, Any] = {}
    overlaps: list[tuple[str, str]] = []

    for attempt in range(max(1, max_retries + 1)):
        if fig is not None:
            plt.close(fig)
        fig, lay, overlaps = _draw_once(eff_ir, sizes, h_gap=h_gap, v_gap=v_gap, lane_gap=lane_gap, dpi=dpi)
        if not overlaps:
            break
        h_gap *= 1.35
        v_gap *= 1.35
        lane_gap *= 1.35

    png_name = f"roadmap_{short_h}.png"
    svg_name = f"roadmap_{short_h}.svg"
    for old_f in out_p.glob("roadmap_*"):
        if old_f.suffix.lower() in (".png", ".svg") and old_f.name not in (png_name, svg_name):
            try:
                old_f.unlink()
            except OSError:
                pass

    png_path = out_p / png_name
    svg_path = out_p / svg_name
    assert fig is not None
    fig.savefig(png_path, dpi=dpi, facecolor="#FFFFFF", bbox_inches="tight", pad_inches=0.22)
    fig.savefig(svg_path, format="svg", facecolor="#FFFFFF", bbox_inches="tight", pad_inches=0.22)
    plt.close(fig)

    (out_p / "roadmap_ir.json").write_text(json.dumps(eff_ir, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    manifest = {
        "ok": len(overlaps) == 0,
        "case_id": str(eff_ir.get("case_id") or ""),
        "template": str(eff_ir.get("template") or ""),
        "ir_hash": digest,
        "png": png_name,
        "svg": svg_name,
        "nodes": len(eff_ir["nodes"]),
        "edges": len(eff_ir["edges"]),
        "back_edges": len(lay.get("back_edges") or []),
        "crossings": int(lay.get("crossings") or 0),
        "overlaps": len(overlaps),
        "overlap_pairs": [list(p) for p in overlaps[:8]],
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    (out_p / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return manifest
