"""FLOW-01 & FLOW-02 Publication Method & Calibration Flowchart Renderers (v2 Shadow-Card + STIX + Default Chinese)."""
from __future__ import annotations

import textwrap
from pathlib import Path
from typing import Any, Sequence

from .pub_font_style import configure_pub_tnr_cjk_fonts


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
) -> None:
    import matplotlib.patches as mpatches

    sh = mpatches.FancyBboxPatch(
        (cx - w / 2 + 0.04, cy - h / 2 - 0.05), w, h,
        boxstyle="round,pad=0.05,rounding_size=0.14",
        facecolor="#CBD5E1", edgecolor="none", alpha=0.42, zorder=2,
    )
    ax.add_patch(sh)
    box = mpatches.FancyBboxPatch(
        (cx - w / 2, cy - h / 2), w, h,
        boxstyle="round,pad=0.05,rounding_size=0.14",
        facecolor=fc, edgecolor=ec, linewidth=1.9, linestyle=ls, zorder=3,
    )
    ax.add_patch(box)
    if body:
        hy = cy + h * 0.5 - 0.21
        ax.text(cx, hy, heading, ha="center", va="center", fontsize=head_size, fontweight="bold", color=head_color, zorder=5)
        div_y = hy - 0.16
        ax.plot([cx - w * 0.44, cx + w * 0.44], [div_y, div_y], color=ec, lw=0.8, alpha=0.35, zorder=4)
        wrapped = "\n".join(textwrap.fill(ln, width=wrap_width) if "$" not in ln else ln for ln in body.splitlines())
        body_mid = 0.5 * (div_y + (cy - h * 0.5))
        ax.text(cx, body_mid, wrapped, ha="center", va="center", fontsize=body_size, color="#1E293B", linespacing=1.36, zorder=5)
    else:
        ax.text(cx, cy, heading, ha="center", va="center", fontsize=head_size + 0.3, fontweight="bold", color=head_color, zorder=5)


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
) -> dict[str, Any]:
    """FLOW-01: Multi-field sequential weak-coupling & parameter-update loop (v2 shadow cards, STIX math, default Chinese)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.patches as mpatches
    import matplotlib.pyplot as plt

    configure_pub_tnr_cjk_fonts()
    is_zh = str(lang).strip().lower().startswith("zh")
    eff_start = start_label or ("启动耦合算法" if is_zh else "Start Coupled Algorithm")
    eff_frame = loop_frame_label or ("顺序弱耦合主循环" if is_zh else "Sequential Weak-Coupling Loop")
    lbl_yes = "是" if is_zh else "Yes"
    lbl_no = "否" if is_zh else "No"

    fig, ax = plt.subplots(figsize=(11.8, 13.0), dpi=200, facecolor="#FFFFFF")
    ax.set_xlim(0.0, 10.6)
    ax.set_ylim(0.0, 12.6)
    ax.axis("off")

    if title:
        ax.text(5.3, 12.35, title, ha="center", va="top", fontsize=14.8, fontweight="bold", color="#0F172A")
    if subtitle:
        ax.text(5.3, 11.96, subtitle, ha="center", va="top", fontsize=10.2, color="#475569")

    def arrow(x1: float, y1: float, x2: float, y2: float, lbl: str = "", lx: float = 0.0, ly: float = 0.0) -> None:
        ax.annotate("", xy=(x2, y2), xytext=(x1, y1), arrowprops=dict(arrowstyle="-|>,head_width=0.3,head_length=0.5", color="#1E293B", lw=1.9), zorder=6)
        if lbl:
            ax.text(lx, ly, lbl, ha="center", va="center", fontsize=10.2, fontweight="bold", color="#0F172A",
                    bbox=dict(boxstyle="round,pad=0.12", fc="white", ec="none", alpha=0.88), zorder=7)

    start_y = 11.42 if subtitle else 11.55
    _draw_v2_card(ax, 5.3, start_y, 3.9, 0.54, eff_start, "", "#E2E8F0", "#334155")
    y_cur = start_y - 1.05
    arrow(5.3, start_y - 0.30, 5.3, y_cur + 0.56)
    init_pal = [("#FFF7ED", "#EA580C"), ("#F0FDF4", "#16A34A"), ("#EFF6FF", "#2563EB")]
    for idx, blk in enumerate(init_blocks[:2]):
        fc, ec = init_pal[idx % len(init_pal)]
        _draw_v2_card(ax, 5.3, y_cur, 5.9, 1.04, blk["title"], blk.get("body", ""), fc, ec)
        if idx < len(init_blocks[:2]) - 1:
            arrow(5.3, y_cur - 0.56, 5.3, y_cur - 1.32 + 0.56)
            y_cur -= 1.32

    dy = y_cur - 1.24
    arrow(5.3, y_cur - 0.56, 5.3, dy + 0.56)
    diamond = mpatches.Polygon([[5.3, dy + 0.54], [6.95, dy], [5.3, dy - 0.54], [3.65, dy]],
                               facecolor="#FEF9C3", edgecolor="#CA8A04", linewidth=2.0, zorder=4)
    ax.add_patch(diamond)
    ax.text(5.3, dy, loop_condition, ha="center", va="center", fontsize=10.8, fontweight="bold", color="#713F12", zorder=5)

    arrow(3.65, dy, 2.72, dy, lbl_no, 3.18, dy + 0.24)
    ey = dy
    exit_pal = [("#EFF6FF", "#2563EB"), ("#FFF7ED", "#EA580C"), ("#E2E8F0", "#334155")]
    for idx, eb in enumerate(exit_blocks[:3]):
        fc, ec = exit_pal[idx % len(exit_pal)]
        eh = 0.92 if eb.get("body") else 0.54
        _draw_v2_card(ax, 1.44, ey, 2.42, eh, eb["title"], eb.get("body", ""), fc, ec, head_size=10.5, body_size=8.8, wrap_width=24)
        if idx < len(exit_blocks[:3]) - 1:
            nxt_h = 0.92 if exit_blocks[idx + 1].get("body") else 0.54
            nxt_y = ey - (eh / 2 + nxt_h / 2 + 0.44)
            arrow(1.44, ey - eh / 2 - 0.04, 1.44, nxt_y + nxt_h / 2 + 0.04)
            ey = nxt_y

    n_steps = min(4, len(loop_steps))
    top_loop = dy - 0.88
    bot_loop = 0.36
    frame = mpatches.FancyBboxPatch((2.92, bot_loop), 7.45, top_loop - bot_loop, boxstyle="round,pad=0.06,rounding_size=0.30",
                                    facecolor="#F8FAFC", edgecolor="#334155", linewidth=1.7, linestyle="--", zorder=1)
    ax.add_patch(frame)
    ax.text(7.55, top_loop - 0.22, eff_frame, ha="center", va="center", fontsize=10.4, fontweight="bold", color="#334155", zorder=2)

    step_pal = [("#ECFDF5", "#10B981", "-"), ("#EFF6FF", "#2563EB", "-"), ("#FFF7ED", "#EA580C", "--"), ("#FEFCE8", "#D97706", "-")]
    step_span = max((top_loop - bot_loop - 0.72) / max(n_steps, 1), 1.25)
    ys = [top_loop - 0.98 - i * step_span for i in range(n_steps)]
    arrow(5.3, dy - 0.54, 5.3, ys[0] + 0.58, lbl_yes, 5.62, (dy - 0.54 + ys[0] + 0.58) / 2)
    for i, st in enumerate(loop_steps[:n_steps]):
        fc, ec, ls = step_pal[i % len(step_pal)]
        _draw_v2_card(ax, 5.3, ys[i], 4.55, 1.12, st["title"], st.get("body", ""), fc, ec, ls=ls, head_size=10.8, body_size=9.1, wrap_width=46)
        if i < n_steps - 1:
            arrow(5.3, ys[i] - 0.60, 5.3, ys[i + 1] + 0.60)

    uy = 0.5 * (ys[1] + ys[2]) if n_steps >= 3 else ys[-1]
    rx = 9.15
    ax.plot([7.62, rx], [ys[-1], ys[-1]], color="#1E293B", lw=1.9, zorder=2)
    ax.plot([rx, rx], [ys[-1], dy], color="#1E293B", lw=1.9, zorder=2)
    arrow(rx, ys[-1] + 0.25, rx, uy - 0.54)
    arrow(rx, dy, 7.00, dy)
    _draw_v2_card(ax, rx, uy, 2.02, 0.96, loop_update_label, "", "#EEF2FF", "#4F46E5", head_size=10.4)

    fig.tight_layout(pad=0.25)
    out_p = Path(out_png)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=200, facecolor="#FFFFFF")
    plt.close(fig)
    return {"ok": True, "template_id": "FLOW-01", "out_png": str(out_p), "n_loop_steps": n_steps, "lang": lang}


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
) -> dict[str, Any]:
    """FLOW-02: Parameter reduction, staged decoupled calibration & convergence feedback loop (v2 shadow cards, default Chinese)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.patches as mpatches
    import matplotlib.pyplot as plt

    configure_pub_tnr_cjk_fonts()
    is_zh = str(lang).strip().lower().startswith("zh")
    lbl_yes = "是（锁定参数）" if is_zh else "Yes"
    lbl_no = "否（迭代修正）" if is_zh else "No (iterate)"

    fig, ax = plt.subplots(figsize=(11.4, 12.2), dpi=200, facecolor="#FFFFFF")
    ax.set_xlim(0.0, 10.8)
    ax.set_ylim(0.0, 12.2)
    ax.axis("off")

    if title:
        ax.text(5.4, 11.96, title, ha="center", va="top", fontsize=14.8, fontweight="bold", color="#0F172A")
    if subtitle:
        ax.text(5.4, 11.56, subtitle, ha="center", va="top", fontsize=10.2, color="#475569")

    pal = [("#F1F5F9", "#475569"), ("#ECFCCB", "#65A30D"), ("#FEF9C3", "#CA8A04"),
           ("#F3E8FF", "#9333EA"), ("#FFF7ED", "#EA580C"), ("#DCFCE7", "#16A34A")]
    n = min(6, len(stages))
    step_dy = 7.4 / max(n, 1)
    top_y = 10.65 if subtitle else 10.85
    cx = 4.60
    bw = 7.55
    bh = min(1.06, step_dy * 0.76)
    ys: list[float] = []
    for i, st in enumerate(stages[:n]):
        cy = top_y - i * step_dy
        ys.append(cy)
        fc, ec = pal[i % len(pal)]
        _draw_v2_card(ax, cx, cy, bw, bh, f"{i + 1}. {st['title']}", st.get("body", ""), fc, ec, head_size=11.0, body_size=9.3, wrap_width=60)
        if i > 0:
            ax.annotate("", xy=(cx, cy + bh / 2 + 0.05), xytext=(cx, ys[i - 1] - bh / 2 - 0.05),
                        arrowprops=dict(arrowstyle="-|>,head_width=0.3,head_length=0.5", color="#1E293B", lw=1.9), zorder=6)

    dy = ys[-1] - 1.32
    ax.annotate("", xy=(cx, dy + 0.56), xytext=(cx, ys[-1] - bh / 2 - 0.05),
                arrowprops=dict(arrowstyle="-|>,head_width=0.3,head_length=0.5", color="#1E293B", lw=1.9), zorder=6)
    diamond = mpatches.Polygon([[cx, dy + 0.56], [cx + 1.95, dy], [cx, dy - 0.56], [cx - 1.95, dy]],
                               facecolor="#DBEAFE", edgecolor="#2563EB", linewidth=2.0, zorder=4)
    ax.add_patch(diamond)
    ax.text(cx, dy, convergence_question, ha="center", va="center", fontsize=10.2, fontweight="bold", color="#1E3A8A", zorder=5)

    target_idx = max(0, n - 2)
    ty = ys[target_idx]
    rx = 9.55
    ax.plot([cx + 1.95, rx], [dy, dy], color="#2563EB", lw=2.0, zorder=2)
    ax.plot([rx, rx], [dy, ty], color="#2563EB", lw=2.0, zorder=2)
    ax.annotate("", xy=(cx + bw / 2 + 0.06, ty), xytext=(rx, ty),
                arrowprops=dict(arrowstyle="-|>,head_width=0.3,head_length=0.5", color="#2563EB", lw=2.0), zorder=6)
    ax.text(7.95, dy + 0.24, lbl_no, ha="center", va="center", fontsize=10.0, fontweight="bold", color="#1D4ED8")
    _draw_v2_card(ax, rx, 0.5 * (dy + ty), 1.65, 2.35, feedback_label, "", "#FEF3C7", "#D97706", head_size=9.8, head_color="#78350F")

    vy = 0.88
    ax.annotate("", xy=(cx, vy + 0.54), xytext=(cx, dy - 0.56),
                arrowprops=dict(arrowstyle="-|>,head_width=0.3,head_length=0.5", color="#15803D", lw=2.0), zorder=6)
    ax.text(cx + 0.25, 0.5 * (dy - 0.56 + vy + 0.54), lbl_yes, ha="left", va="center", fontsize=10.2, fontweight="bold", color="#15803D")
    _draw_v2_card(ax, cx, vy, bw, 1.02, f"{n + 1}. {validation_stage['title']}", validation_stage.get("body", ""),
                  "#DCFCE7", "#15803D", head_size=11.0, body_size=9.3, head_color="#14532D", wrap_width=60)

    fig.tight_layout(pad=0.25)
    out_p = Path(out_png)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=200, facecolor="#FFFFFF")
    plt.close(fig)
    return {"ok": True, "template_id": "FLOW-02", "out_png": str(out_p), "n_stages": n, "lang": lang}


FLOW_ARCHETYPE_CATALOG: dict[str, dict[str, Any]] = {
    "FLOW-01": {
        "id": "FLOW-01",
        "title": "多场弱耦合时间步推进与参数动态更新流程图 (v2 中文详版阴影卡片 · STIX 公式)",
        "layout": "Init blocks -> Time decision diamond -> Dashed sequential coupling loop + right update -> Loading & End",
        "gui_atom": "Structured workflow_dag JSON (drives both preflight contract & publication vector diagram)",
        "renderer": "render_flow01_coupling_loop",
        "tags": ["FLOW-01", "flowchart", "coupling_loop", "parameter_update", "FVM_DEM", "Fig7"],
    },
    "FLOW-02": {
        "id": "FLOW-02",
        "title": "试验约束参数降维与迭代收敛标定闭环流程图 (v2 中文详版阴影卡片 · STIX 公式)",
        "layout": "Staged vertical calibration pipeline -> Convergence diamond -> Right feedback iteration -> Independent blind validation",
        "gui_atom": "Structured calibration_plan JSON (BTS->pb_ten then UCS->pb_coh decoupled calibration)",
        "renderer": "render_flow02_calibration_loop",
        "tags": ["FLOW-02", "flowchart", "calibration_loop", "parameter_reduction", "PSO", "decoupled_BTS_UCS", "Fig14"],
    },
    "FLOW-IR": {
        "id": "FLOW-IR",
        "title": "声明式 Graph IR 自适应技术路线图（纯 Python Sugiyama 带环分层）",
        "layout": "Cycle-aware Sugiyama layering -> barycenter -> staggered outer back-edge routing",
        "gui_atom": "Declarative roadmap_ir.json (rendered from paper_extraction.json or spec)",
        "renderer": "render_roadmap",
        "tags": ["FLOW-IR", "roadmap_ir", "sugiyama", "adaptive", "cycle_aware"],
    },
}
