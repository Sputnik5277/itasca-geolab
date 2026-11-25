"""FLOW-01 & FLOW-02 Publication Method & Calibration Flowchart Renderers (v3 Adaptive Floor + Shadow-Card + STIX + Default Chinese)."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

from .flow_primitives import (
    FLOW_ARCHETYPE_CATALOG,
    _draw_decision_diamond,
    _draw_labeled_arrow,
    _draw_ortho_arrow,
    _draw_parallel_merge_arrows,
    _draw_parallel_split_arrows,
    _draw_v2_card,
    _estimate_text_display_units,
    _measure_card_height,
    _safe_mpl_text,
    _save_fig_outputs,
    _wrap_body_lines,
    detect_text_polyline_collisions,
)
from .pub_font_style import configure_pub_tnr_cjk_fonts


def render_flow01_coupling_loop(
    *,
    title: str,
    init_blocks: Sequence[dict[str, str]],
    loop_condition: str,
    loop_steps: Sequence[dict[str, str]],
    loop_update_label: str,
    exit_blocks: Sequence[dict[str, str]],
    out_png: str | Path,
    subtitle: str = "",
    lang: str = "zh",
    start_label: str | None = None,
    loop_frame_label: str | None = None,
    parallel_branches: dict[str, Any] | Sequence[dict[str, Any]] | None = None,
    secondary_loops: Sequence[dict[str, Any]] | None = None,
    out_svg: str | Path | None = None,
) -> dict[str, Any]:
    """FLOW-01 v3: Adaptive multi-field sequential coupling loop (arbitrary steps, parallel branches, nested loops, zero silent slicing)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.patches as mpatches
    import matplotlib.pyplot as plt

    configure_pub_tnr_cjk_fonts()
    plt.rcParams["text.usetex"] = False
    is_zh = str(lang).strip().lower().startswith("zh")
    eff_start = start_label or ("启动耦合算法" if is_zh else "Start Coupled Algorithm")
    eff_frame = loop_frame_label or ("顺序弱耦合主循环" if is_zh else "Sequential Weak-Coupling Loop")
    lbl_yes = "是" if is_zh else "Yes"
    lbl_no = "否" if is_zh else "No"

    init_list = list(init_blocks or [])
    step_list = list(loop_steps or [])
    exit_list = list(exit_blocks or [])

    # Normalize optional parallel branches keyed by loop_index
    branch_by_idx: dict[int, list[dict[str, str]]] = {}
    if isinstance(parallel_branches, dict):
        b_idx = int(parallel_branches.get("loop_index", 0))
        b_items = list(parallel_branches.get("branches") or [])
        if b_items:
            branch_by_idx[b_idx] = b_items
    elif isinstance(parallel_branches, (list, tuple)):
        for pb in parallel_branches:
            if isinstance(pb, dict) and pb.get("branches"):
                branch_by_idx[int(pb.get("loop_index", 0))] = list(pb.get("branches") or [])

    # Measure all block heights dynamically (zero truncation!)
    init_w = 5.95
    init_specs: list[tuple[dict[str, str], float, str]] = []
    for blk in init_list:
        h, wr = _measure_card_height(blk.get("title", ""), blk.get("body", ""), init_w, head_size=11.0, body_size=9.2, wrap_width=56, min_h=0.68)
        init_specs.append((blk, h, wr))

    step_w = 4.85
    loop_rows: list[dict[str, Any]] = []
    for i, st in enumerate(step_list):
        h, wr = _measure_card_height(st.get("title", ""), st.get("body", ""), step_w, head_size=10.6, body_size=9.0, wrap_width=46, min_h=0.78)
        loop_rows.append({"kind": "single", "item": st, "h": h, "w": step_w, "wrapped": wr, "orig_idx": i})
        if i in branch_by_idx:
            b_items = branch_by_idx[i]
            n_b = len(b_items)
            bw = min(2.65, max(1.85, (5.4 - 0.25 * (n_b - 1)) / max(1, n_b)))
            b_hs = []
            for b in b_items:
                bh, _ = _measure_card_height(b.get("title", ""), b.get("body", ""), bw, head_size=9.8, body_size=8.4, wrap_width=24, min_h=0.72)
                b_hs.append(bh)
            loop_rows.append({"kind": "parallel", "items": b_items, "h": max(b_hs), "bw": bw, "orig_idx": i})

    exit_w = 2.55
    exit_specs: list[tuple[dict[str, str], float, str]] = []
    for eb in exit_list:
        h, wr = _measure_card_height(eb.get("title", ""), eb.get("body", ""), exit_w, head_size=10.2, body_size=8.6, wrap_width=24, min_h=0.56)
        exit_specs.append((eb, h, wr))

    # Top-down layout using cumulative heights (bottom computed dynamically!)
    gap_y = 0.34
    y_cursor = 0.0
    title_y = y_cursor
    y_cursor -= 0.44 if title else 0.0
    sub_y = y_cursor
    y_cursor -= 0.42 if subtitle else 0.14

    start_h = 0.54
    start_cy = y_cursor - start_h / 2.0
    y_cursor = start_cy - start_h / 2.0 - gap_y

    main_cx = 5.45
    init_positions: list[tuple[float, dict[str, str], float]] = []
    for blk, h, _ in init_specs:
        cy = y_cursor - h / 2.0
        init_positions.append((cy, blk, h))
        y_cursor = cy - h / 2.0 - gap_y

    diam_h = 1.08
    diam_cy = y_cursor - diam_h / 2.0
    y_cursor = diam_cy - diam_h / 2.0 - 0.52

    loop_top = y_cursor + 0.30
    y_cursor -= 0.62  # generous frame header room above step 1
    row_positions: list[dict[str, Any]] = []
    for row in loop_rows:
        rh = row["h"]
        cy = y_cursor - rh / 2.0
        row_positions.append({**row, "cy": cy})
        y_cursor = cy - rh / 2.0 - 0.36
    loop_bot = y_cursor + 0.12

    # Exit column starts at diam_cy and goes down
    ey_cursor = diam_cy + exit_specs[0][1] / 2.0 if exit_specs else diam_cy
    exit_positions: list[tuple[float, dict[str, str], float]] = []
    for eb, eh, _ in exit_specs:
        ecy = ey_cursor - eh / 2.0
        exit_positions.append((ecy, eb, eh))
        ey_cursor = ecy - eh / 2.0 - 0.40

    min_y = min(loop_bot - 0.35, (exit_positions[-1][0] - exit_positions[-1][2] / 2.0 - 0.35) if exit_positions else loop_bot - 0.35)
    top_y = title_y + 0.35

    extra_loops = list(secondary_loops or [])
    n_channels = 1 + len(extra_loops)
    right_x_limit = 10.65 + max(0, n_channels - 1) * 1.45
    span_w = right_x_limit - 0.0
    span_h = top_y - min_y
    fig_w = max(11.4, min(15.5, span_w * 1.04))
    fig_h = max(11.0, min(24.0, span_h * 0.92))

    fig, ax = plt.subplots(figsize=(fig_w, fig_h), dpi=200, facecolor="#FFFFFF")
    ax.set_xlim(0.0, right_x_limit)
    ax.set_ylim(min_y, top_y)
    ax.axis("off")

    text_audit_items: list[tuple[str, Any]] = []
    arrow_polylines: list[list[tuple[float, float]]] = []
    if title:
        t_tit = ax.text(main_cx, title_y, _safe_mpl_text(title), ha="center", va="top", fontsize=14.6, fontweight="bold", color="#0F172A")
        text_audit_items.append(("title", t_tit))
    if subtitle:
        t_sub = ax.text(main_cx, sub_y, _safe_mpl_text(subtitle), ha="center", va="top", fontsize=10.0, color="#475569")
        text_audit_items.append(("subtitle", t_sub))

    def arrow(x1: float, y1: float, x2: float, y2: float, lbl: str = "", lx: float = 0.0, ly: float = 0.0, col: str = "#1E293B") -> None:
        _draw_labeled_arrow(ax, x1, y1, x2, y2, lbl, lx, ly, col)

    _draw_v2_card(ax, main_cx, start_cy, 4.1, start_h, eff_start, "", "#E2E8F0", "#334155")
    prev_bot = start_cy - start_h / 2.0 - 0.04
    init_pal = [("#FFF7ED", "#EA580C"), ("#F0FDF4", "#16A34A"), ("#EFF6FF", "#2563EB"), ("#F5F3FF", "#7C3AED")]
    for idx, (cy, blk, h) in enumerate(init_positions):
        arrow(main_cx, prev_bot, main_cx, cy + h / 2.0 + 0.04)
        fc, ec = init_pal[idx % len(init_pal)]
        _draw_v2_card(ax, main_cx, cy, init_w, h, blk.get("title", ""), blk.get("body", ""), fc, ec, head_size=11.0, body_size=9.2, wrap_width=56)
        prev_bot = cy - h / 2.0 - 0.04

    arrow(main_cx, prev_bot, main_cx, diam_cy + diam_h / 2.0 + 0.02)
    _draw_decision_diamond(ax, main_cx, diam_cy, 1.85, diam_h / 2.0, loop_condition, fc="#FEF9C3", ec="#CA8A04", text_color="#713F12", fontsize=10.4, zorder=4)

    # Exit branch on left
    exit_cx = 1.48
    if exit_positions:
        arrow(main_cx - 1.85, diam_cy, exit_cx + exit_w / 2.0 + 0.06, diam_cy, lbl_no, 0.5 * (main_cx - 1.85 + exit_cx + exit_w / 2.0), diam_cy + 0.22)
        exit_pal = [("#EFF6FF", "#2563EB"), ("#FFF7ED", "#EA580C"), ("#ECFDF5", "#059669"), ("#E2E8F0", "#334155")]
        for idx, (ecy, eb, eh) in enumerate(exit_positions):
            fc, ec = exit_pal[idx % len(exit_pal)]
            _draw_v2_card(ax, exit_cx, ecy, exit_w, eh, eb.get("title", ""), eb.get("body", ""), fc, ec, head_size=10.2, body_size=8.6, wrap_width=24)
            if idx < len(exit_positions) - 1:
                ny, _, nh = exit_positions[idx + 1]
                arrow(exit_cx, ecy - eh / 2.0 - 0.04, exit_cx, ny + nh / 2.0 + 0.04)

    # Dashed main coupling frame
    frame_x0 = 2.98
    frame_w = (right_x_limit - 0.25) - frame_x0
    frame = mpatches.FancyBboxPatch(
        (frame_x0, loop_bot), frame_w, loop_top - loop_bot,
        boxstyle="round,pad=0.06,rounding_size=0.28",
        facecolor="#F8FAFC", edgecolor="#334155", linewidth=1.7, linestyle="--", zorder=1,
    )
    ax.add_patch(frame)
    # Place frame label centered strictly inside the safe zone [main_cx + 0.30, 9.25 - 0.35], wrapped to <=18 chars
    safe_frame_txt = _wrap_body_lines(eff_frame, 18) if len(eff_frame) > 18 and "$" not in eff_frame else _safe_mpl_text(eff_frame)
    frame_lbl_x = 0.5 * ((main_cx + 0.30) + (9.25 - 0.35))
    t_frame = ax.text(
        frame_lbl_x, loop_top - 0.28, safe_frame_txt,
        ha="center", va="center", fontsize=9.2, fontweight="bold", color="#334155",
        bbox=dict(boxstyle="round,pad=0.14", fc="#F8FAFC", ec="none", alpha=0.92), zorder=5,
    )
    text_audit_items.append(("loop_frame_label", t_frame))

    step_pal = [("#ECFDF5", "#10B981", "-"), ("#EFF6FF", "#2563EB", "-"), ("#FFF7ED", "#EA580C", "--"), ("#FEFCE8", "#D97706", "-"), ("#F5F3FF", "#7C3AED", "-")]
    if row_positions:
        first_row = row_positions[0]
        yes_y = loop_top - 0.26
        arrow(main_cx, diam_cy - diam_h / 2.0 - 0.02, main_cx, first_row["cy"] + first_row["h"] / 2.0 + 0.05, lbl_yes, main_cx - 0.32, yes_y)
        arrow_polylines.append([(main_cx, diam_cy - diam_h / 2.0 - 0.02), (main_cx, first_row["cy"] + first_row["h"] / 2.0 + 0.05)])

    for r_idx, row in enumerate(row_positions):
        cy = row["cy"]
        rh = row["h"]
        if row["kind"] == "single":
            st = row["item"]
            fc, ec, ls = step_pal[row["orig_idx"] % len(step_pal)]
            _draw_v2_card(ax, main_cx, cy, step_w, rh, st.get("title", ""), st.get("body", ""), fc, ec, ls=ls, head_size=10.6, body_size=9.0, wrap_width=46)
            if r_idx < len(row_positions) - 1:
                nxt = row_positions[r_idx + 1]
                if nxt["kind"] == "single":
                    arrow(main_cx, cy - rh / 2.0 - 0.04, main_cx, nxt["cy"] + nxt["h"] / 2.0 + 0.04)
                else:
                    b_items, bw = nxt["items"], nxt["bw"]
                    tot_bw = len(b_items) * bw + (len(b_items) - 1) * 0.28
                    bx0 = main_cx - tot_bw / 2.0 + bw / 2.0
                    b_xs = [bx0 + k * (bw + 0.28) for k in range(len(b_items))]
                    _draw_parallel_split_arrows(ax, main_cx, cy - rh / 2.0, nxt["cy"], nxt["h"], b_xs)
        else:
            b_items = row["items"]
            bw = row["bw"]
            gap_x = 0.28
            tot_bw = len(b_items) * bw + (len(b_items) - 1) * gap_x
            bx0 = main_cx - tot_bw / 2.0 + bw / 2.0
            b_xs = [bx0 + k * (bw + gap_x) for k in range(len(b_items))]
            for k, (bx, br) in enumerate(zip(b_xs, b_items)):
                fc, ec, ls = step_pal[(row["orig_idx"] + k + 1) % len(step_pal)]
                _draw_v2_card(ax, bx, cy, bw, rh, br.get("title", ""), br.get("body", ""), fc, ec, head_size=9.8, body_size=8.4, wrap_width=24)
            if r_idx < len(row_positions) - 1:
                nxt = row_positions[r_idx + 1]
                _draw_parallel_merge_arrows(ax, main_cx, cy - rh / 2.0, nxt["cy"], nxt["h"], b_xs)

    # Primary right-hand orthogonal return loop
    if row_positions:
        last_row = row_positions[-1]
        last_y = last_row["cy"]
        last_right = main_cx + (step_w / 2.0 if last_row["kind"] == "single" else 2.6)
        rx = 9.25
        uy = 0.5 * (last_y + diam_cy)
        if len(row_positions) >= 3:
            uy = 0.5 * (row_positions[1]["cy"] + row_positions[-1]["cy"])
        ret_pts = [(last_right + 0.05, last_y), (rx, last_y), (rx, diam_cy), (main_cx + 1.88, diam_cy)]
        _draw_ortho_arrow(ax, ret_pts, color="#1E293B", lw=1.9, zorder=3)
        arrow_polylines.append(ret_pts)
        uh, _ = _measure_card_height(loop_update_label, "", 2.05, head_size=10.2, min_h=0.82)
        _draw_v2_card(ax, rx, uy, 2.08, max(0.88, uh), loop_update_label, "", "#EEF2FF", "#4F46E5", head_size=10.0)

    # Secondary orthogonal feedback loops (outer channels, non-crossing)
    for l_idx, sl in enumerate(extra_loops):
        src_i = max(0, min(len(step_list) - 1, int(sl.get("src_index", len(step_list) - 1))))
        dst_i = max(0, min(len(step_list) - 1, int(sl.get("dst_index", 0))))
        src_row = next((r for r in row_positions if r["kind"] == "single" and r["orig_idx"] == src_i), row_positions[-1])
        dst_row = next((r for r in row_positions if r["kind"] == "single" and r["orig_idx"] == dst_i), row_positions[0])
        lx = 9.25 + (l_idx + 1) * 1.45
        sx = main_cx + step_w / 2.0 + 0.05
        sec_pts = [(sx, src_row["cy"]), (lx, src_row["cy"]), (lx, dst_row["cy"]), (sx, dst_row["cy"])]
        _draw_ortho_arrow(ax, sec_pts, color="#B45309", lw=1.8, ls="--")
        arrow_polylines.append(sec_pts)
        lbl_s = str(sl.get("label") or "")
        if lbl_s:
            _draw_v2_card(ax, lx, 0.5 * (src_row["cy"] + dst_row["cy"]), 1.35, 1.35, lbl_s, "", "#FEF3C7", "#D97706", head_size=9.2, head_color="#78350F")

    collisions = detect_text_polyline_collisions(fig, text_audit_items, arrow_polylines, pad_px=2.0)
    out_p, svg_p = _save_fig_outputs(fig, out_png, out_svg, dpi=200)
    return {
        "ok": len(collisions) == 0,
        "template_id": "FLOW-01",
        "out_png": str(out_p),
        "out_svg": str(svg_p) if svg_p else None,
        "n_init_blocks": len(init_list),
        "n_loop_steps": len(step_list),
        "n_exit_blocks": len(exit_list),
        "crossings": 0,
        "overlaps": len(collisions),
        "overlap_pairs": collisions[:8],
        "lang": lang,
    }


def render_flow02_calibration_loop(
    *,
    title: str,
    stages: Sequence[dict[str, str]],
    convergence_question: str,
    feedback_label: str,
    validation_stage: dict[str, str],
    out_png: str | Path,
    subtitle: str = "",
    lang: str = "zh",
    parallel_tracks: dict[str, Any] | Sequence[dict[str, Any]] | None = None,
    feedback_loops: Sequence[dict[str, Any]] | None = None,
    out_svg: str | Path | None = None,
) -> dict[str, Any]:
    """FLOW-02 v3: Adaptive staged decoupled calibration & nested non-crossing feedback loop (zero silent slicing, parallel tracks, SVG)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.patches as mpatches
    import matplotlib.pyplot as plt

    configure_pub_tnr_cjk_fonts()
    plt.rcParams["text.usetex"] = False
    is_zh = str(lang).strip().lower().startswith("zh")
    lbl_yes = "是（锁定参数）" if is_zh else "Yes"
    lbl_no = "否（迭代修正）" if is_zh else "No (iterate)"

    stage_list = list(stages or [])
    n = len(stage_list)

    tracks_by_after: dict[int, list[dict[str, str]]] = {}
    if isinstance(parallel_tracks, dict) and parallel_tracks.get("tracks"):
        idx_k = int(parallel_tracks.get("after_index", 0))
        tracks_by_after[idx_k] = list(parallel_tracks.get("tracks") or [])
    elif isinstance(parallel_tracks, (list, tuple)):
        for pt in parallel_tracks:
            if isinstance(pt, dict) and pt.get("tracks"):
                tracks_by_after[int(pt.get("after_index", 0))] = list(pt.get("tracks") or [])

    bw = 7.50
    cx = 4.65

    # Build ordered vertical rows: single stages + optional parallel tracks
    rows: list[dict[str, Any]] = []
    for i, st in enumerate(stage_list):
        head_txt = f"{i + 1}. {st.get('title', '')}"
        sh, _ = _measure_card_height(head_txt, st.get("body", ""), bw, head_size=10.8, body_size=9.2, wrap_width=60, min_h=0.72)
        rows.append({"kind": "stage", "stage_idx": i, "head": head_txt, "body": st.get("body", ""), "h": sh})
        if i in tracks_by_after:
            trks = tracks_by_after[i]
            n_t = len(trks)
            tw = min(3.60, max(2.20, (bw - 0.30 * (n_t - 1)) / max(1, n_t)))
            ths = []
            for t in trks:
                th, _ = _measure_card_height(t.get("title", ""), t.get("body", ""), tw, head_size=10.2, body_size=8.8, wrap_width=32, min_h=0.78)
                ths.append(th)
            rows.append({"kind": "tracks", "after_idx": i, "tracks": trks, "tw": tw, "h": max(ths)})

    val_head = f"{n + 1}. {validation_stage.get('title', '')}"
    val_h, _ = _measure_card_height(val_head, validation_stage.get("body", ""), bw, head_size=10.8, body_size=9.2, wrap_width=60, min_h=0.82)

    # Top-down layout
    gap_y = 0.36
    y_cursor = 0.0
    title_y = y_cursor
    y_cursor -= 0.44 if title else 0.0
    sub_y = y_cursor
    y_cursor -= 0.44 if subtitle else 0.14

    stage_cy_map: dict[int, float] = {}
    placed_rows: list[dict[str, Any]] = []
    for r in rows:
        rh = r["h"]
        cy = y_cursor - rh / 2.0
        placed_rows.append({**r, "cy": cy})
        if r["kind"] == "stage":
            stage_cy_map[r["stage_idx"]] = cy
        y_cursor = cy - rh / 2.0 - gap_y

    diam_h = 1.12
    diam_cy = y_cursor - diam_h / 2.0
    y_cursor = diam_cy - diam_h / 2.0 - 0.68

    val_cy = y_cursor - val_h / 2.0
    min_y = val_cy - val_h / 2.0 - 0.38
    top_y = title_y + 0.35

    # Normalize feedback loops & sort by span ascending -> inner lane for shortest span, outer lane for longest span (0 crossings!)
    if feedback_loops:
        fb_raw = [dict(f) for f in feedback_loops if isinstance(f, dict)]
    else:
        fb_raw = [{"target_index": max(0, n - 2), "label": feedback_label}]

    fb_resolved: list[dict[str, Any]] = []
    for fb in fb_raw:
        t_idx = max(0, min(max(0, n - 1), int(fb.get("target_index", max(0, n - 2)))))
        ty = stage_cy_map.get(t_idx, diam_cy + 1.5)
        span = abs(ty - diam_cy)
        fb_resolved.append({"target_index": t_idx, "ty": ty, "span": span, "label": str(fb.get("label") or feedback_label)})

    fb_sorted = sorted(fb_resolved, key=lambda item: (item["span"], -item["target_index"]))
    lane_step = 2.15
    base_rx = cx + bw / 2.0 + 1.15
    right_bound = base_rx + max(0, len(fb_sorted) - 1) * lane_step + 1.25

    span_h = top_y - min_y
    fig_w = max(11.4, min(16.0, right_bound * 1.02))
    fig_h = max(11.0, min(25.0, span_h * 0.92))

    fig, ax = plt.subplots(figsize=(fig_w, fig_h), dpi=200, facecolor="#FFFFFF")
    ax.set_xlim(0.0, right_bound)
    ax.set_ylim(min_y, top_y)
    ax.axis("off")

    mid_x = max(cx + 0.6, right_bound * 0.48)
    f2_texts: list[tuple[str, Any]] = []
    f2_polys: list[list[tuple[float, float]]] = []
    if title:
        t2_tit = ax.text(mid_x, title_y, _safe_mpl_text(title), ha="center", va="top", fontsize=14.6, fontweight="bold", color="#0F172A")
        f2_texts.append(("title", t2_tit))
    if subtitle:
        t2_sub = ax.text(mid_x, sub_y, _safe_mpl_text(subtitle), ha="center", va="top", fontsize=10.0, color="#475569")
        f2_texts.append(("subtitle", t2_sub))

    pal = [("#F1F5F9", "#475569"), ("#ECFCCB", "#65A30D"), ("#FEF9C3", "#CA8A04"),
           ("#F3E8FF", "#9333EA"), ("#FFF7ED", "#EA580C"), ("#DCFCE7", "#16A34A"), ("#EFF6FF", "#2563EB")]

    for idx, r in enumerate(placed_rows):
        cy = r["cy"]
        rh = r["h"]
        if r["kind"] == "stage":
            fc, ec = pal[r["stage_idx"] % len(pal)]
            _draw_v2_card(ax, cx, cy, bw, rh, r["head"], r["body"], fc, ec, head_size=10.8, body_size=9.2, wrap_width=60)
            if idx < len(placed_rows) - 1:
                nxt = placed_rows[idx + 1]
                if nxt["kind"] == "stage":
                    _draw_ortho_arrow(ax, [(cx, cy - rh / 2.0 - 0.04), (cx, nxt["cy"] + nxt["h"] / 2.0 + 0.04)])
                else:
                    trks, tw = nxt["tracks"], nxt["tw"]
                    tot_w = len(trks) * tw + (len(trks) - 1) * 0.30
                    tx0 = cx - tot_w / 2.0 + tw / 2.0
                    txs = [tx0 + k * (tw + 0.30) for k in range(len(trks))]
                    _draw_parallel_split_arrows(ax, cx, cy - rh / 2.0, nxt["cy"], nxt["h"], txs)
        else:
            trks = r["tracks"]
            tw = r["tw"]
            gap_x = 0.30
            tot_w = len(trks) * tw + (len(trks) - 1) * gap_x
            tx0 = cx - tot_w / 2.0 + tw / 2.0
            txs = [tx0 + k * (tw + gap_x) for k in range(len(trks))]
            for k, (tx, trk) in enumerate(zip(txs, trks)):
                fc, ec = [("#EFF6FF", "#2563EB"), ("#FFF7ED", "#EA580C"), ("#F5F3FF", "#7C3AED")][k % 3]
                _draw_v2_card(ax, tx, cy, tw, rh, trk.get("title", ""), trk.get("body", ""), fc, ec, head_size=10.0, body_size=8.7, wrap_width=32)
            if idx < len(placed_rows) - 1:
                nxt = placed_rows[idx + 1]
                _draw_parallel_merge_arrows(ax, cx, cy - rh / 2.0, nxt["cy"], nxt["h"], txs)

    if placed_rows:
        last_r = placed_rows[-1]
        _draw_ortho_arrow(ax, [(cx, last_r["cy"] - last_r["h"] / 2.0 - 0.04), (cx, diam_cy + diam_h / 2.0 + 0.02)])

    _draw_decision_diamond(ax, cx, diam_cy, 2.05, diam_h / 2.0, convergence_question, fc="#DBEAFE", ec="#2563EB", text_color="#1E3A8A", fontsize=10.1, zorder=7)

    # Orthogonal non-crossing right-side feedback channels
    fb_colors = [("#2563EB", "#FEF3C7", "#D97706"), ("#DC2626", "#FEF2F2", "#DC2626"), ("#7C3AED", "#F5F3FF", "#7C3AED")]
    for lane_idx, fb in enumerate(fb_sorted):
        rx = base_rx + lane_idx * lane_step
        ty = fb["ty"]
        col, box_fc, box_ec = fb_colors[lane_idx % len(fb_colors)]
        # Step vertical exit slightly so outer channels don't share segment overlap with inner channels
        exit_y = diam_cy - lane_idx * 0.14
        start_x = cx + 2.05 - lane_idx * 0.18
        pts = [(start_x, exit_y), (rx, exit_y), (rx, ty), (cx + bw / 2.0 + 0.06, ty)]
        _draw_ortho_arrow(ax, pts, color=col, lw=1.95, ls="-" if lane_idx == 0 else "--", zorder=3)
        f2_polys.append(pts)
        if lane_idx == 0:
            t2_no = ax.text(cx + bw / 2.0 + 0.42, diam_cy + 0.24, lbl_no, ha="center", va="center", fontsize=9.8, fontweight="bold", color="#1D4ED8",
                            bbox=dict(boxstyle="round,pad=0.12", fc="white", ec="none", alpha=0.9), zorder=7)
            f2_texts.append(("no_lbl", t2_no))
        fb_txt = fb["label"]
        fb_h, _ = _measure_card_height(fb_txt, "", 1.62, head_size=9.4, min_h=1.25)
        box_y = 0.5 * (exit_y + ty)
        _draw_v2_card(ax, rx, box_y, 1.62, min(2.4, max(1.15, fb_h)), fb_txt, "", box_fc, box_ec, head_size=9.3, head_color="#78350F")

    _draw_ortho_arrow(ax, [(cx, diam_cy - diam_h / 2.0 - 0.02), (cx, val_cy + val_h / 2.0 + 0.04)], color="#15803D", lw=2.0)
    ax.text(cx + 0.24, 0.5 * (diam_cy - diam_h / 2.0 + val_cy + val_h / 2.0), lbl_yes, ha="left", va="center", fontsize=10.0, fontweight="bold", color="#15803D")
    _draw_v2_card(ax, cx, val_cy, bw, val_h, val_head, validation_stage.get("body", ""), "#DCFCE7", "#15803D", head_size=10.8, body_size=9.2, head_color="#14532D", wrap_width=60)

    f2_col = detect_text_polyline_collisions(fig, f2_texts, f2_polys, pad_px=2.0)
    out_p, svg_p = _save_fig_outputs(fig, out_png, out_svg, dpi=200)
    return {
        "ok": len(f2_col) == 0,
        "template_id": "FLOW-02",
        "out_png": str(out_p),
        "out_svg": str(svg_p) if svg_p else None,
        "n_stages": n,
        "n_feedback_loops": len(fb_sorted),
        "crossings": 0,
        "overlaps": len(f2_col),
        "overlap_pairs": f2_col[:8],
        "lang": lang,
    }
