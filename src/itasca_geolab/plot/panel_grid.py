"""Panel-grid PIL compositor & unified colorbar renderer sliced from plot/figure_spec.py."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

from .figure_styles import *  # noqa: F401, F403
from .figure_styles import (  # noqa: F401
    _BAD, _BAD_PATH, _CHART_ARRANGEMENTS, _KNOWN_UNVERIFIED,
    _LEGEND_PLACEMENTS, _LINE_STYLES, _MULTI_CURVE_LAYOUTS,
    _PANEL_VIEW_PRESETS, _SAFE_COLOR, _SAFE_ID, _SENT,
    _check_product, _fail, _inside, _own_product, _protected_dirs,
    _style, _uf_call, _uf_var, _unverified_products,
)

def _crop_nonwhite(im: Any, pad: int = 6) -> Any:
    from PIL import ImageChops
    bg = im.convert("RGB")
    if bg.width > 40 and bg.height > 40:
        bg = bg.crop((10, 10, bg.width - 10, bg.height - 10))
    diff = ImageChops.difference(bg, bg.point(lambda _: 255))
    bbox = diff.getbbox()
    if not bbox:
        return bg
    x0 = max(0, bbox[0] - pad)
    y0 = max(0, bbox[1] - pad)
    x1 = min(bg.width, bbox[2] + pad)
    y1 = min(bg.height, bbox[3] + pad)
    return bg.crop((x0, y0, x1, y1))


async def render_panel_grid(
    style_id: str,
    content: dict[str, Any],
    output_path: str,
    size: list[int] | None = None,
) -> dict[str, Any]:
    """Render multiple .sav snapshots into a unified multi-column comparison PNG."""
    from .figure_spec import _check_output, _check_size, png_info
    from PIL import Image, ImageDraw, ImageFont
    from .figure_render import render as _default_render

    panels = content.get("panels")
    if not isinstance(panels, list) or not (1 <= len(panels) <= 12):
        raise FigureError("invalid_content", "panel_grid requires 'panels' list with 1..12 items.")
    views = content.get("views") or ["front"]
    if not isinstance(views, list) or not views:
        raise FigureError("invalid_content", "panel_grid requires non-empty 'views' list.")
    slots_template = content.get("slots_template") or []
    out_p = Path(output_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = out_p.parent / f".panel_grid_{out_p.stem}"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    rendered_cells: list[list[Path]] = []
    panel_sources: list[dict[str, Any]] = []
    view_overrides = content.get("view_overrides") or {}
    sub_size_override = content.get("cell_size")
    cb_cfg = content.get("colorbar") if isinstance(content.get("colorbar"), dict) else None
    for v_idx, v_name in enumerate(views):
        v_cfg = view_overrides.get(str(v_name)) or _PANEL_VIEW_PRESETS.get(str(v_name))
        if v_cfg is None:
            raise FigureError("invalid_content", f"Unknown panel_grid view {v_name!r}; allowed: {list(_PANEL_VIEW_PRESETS)}.")
        row_paths: list[Path] = []
        sub_sz = list(sub_size_override) if (isinstance(sub_size_override, list) and len(sub_size_override) == 2) else ([800, 800] if str(v_name) == "top" else [800, 1100])
        slots_per_view = content.get("slots_per_view") or {}
        view_slots = slots_per_view.get(str(v_name))
        for p_idx, pan in enumerate(panels):
            sav_path = str(pan["sav"])
            p_slots = pan.get("slots") if pan.get("slots") is not None else (view_slots if view_slots is not None else slots_template)
            if p_slots == "xray_cracks":
                p_slots = [dict(XRAY_CRACK_BALL_DEFAULTS), {"kind": "fracture", "color_by": "group", "legend_active": False}]
            if not isinstance(p_slots, list) or not p_slots:
                raise FigureError("invalid_content", f"panels[{p_idx}] requires non-empty slots or slots_template.")
            if v_idx == 0 and cb_cfg is not None and cb_cfg.get("min") is not None and cb_cfg.get("max") is not None:
                locked_slots: list[dict[str, Any]] = []
                for s_item in p_slots:
                    s_copy = dict(s_item)
                    if s_copy.get("kind") in ("ball", "zone") and s_copy.get("color_by") not in (None, "none", "group"):
                        s_copy.pop("color_max_percentile", None)
                        s_copy.setdefault("color_min", float(cb_cfg["min"]))
                        s_copy.setdefault("color_max", float(cb_cfg["max"]))
                    locked_slots.append(s_copy)
                p_slots = locked_slots
            cell_png = tmp_dir / f"cell_r{v_idx}_c{p_idx}.png"
            if cell_png.exists():
                cell_png.unlink()
            await _uf_call(
                "render", _default_render,
                style_id=style_id,
                model_source={"kind": "sav", "path": sav_path},
                content={"slots": p_slots, "plot_legend": False, "view": v_cfg},
                output_path=str(cell_png),
                size=sub_sz,
            )
            row_paths.append(cell_png)
            if v_idx == 0:
                panel_sources.append({"label": str(pan.get("label", f"P{p_idx}")), "sav": sav_path})
        rendered_cells.append(row_paths)

    W, H = (int(size[0]), int(size[1])) if size and len(size) == 2 else (2400, 1600)
    canvas = Image.new("RGB", (W, H), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)
    try:
        font_title = ImageFont.truetype("msyh.ttc", 34)
        font_lbl = ImageFont.truetype("msyh.ttc", 26)
        font_cb = ImageFont.truetype("msyh.ttc", 22)
    except Exception:
        font_title = ImageFont.load_default()
        font_lbl = ImageFont.load_default()
        font_cb = font_lbl

    title_txt = str(content.get("title") or "")
    if title_txt:
        draw.text((40, 20), title_txt, fill=(20, 20, 20), font=font_title)

    legend_items = content.get("legend_items") or []
    lx = 40
    for item in legend_items:
        color = tuple(item.get("rgb", (200, 0, 0)))
        lbl = str(item.get("label", ""))
        draw.rectangle([lx, 76, lx + 26, 98], fill=color)
        draw.text((lx + 34, 72), lbl, fill=(30, 30, 30), font=font_lbl)
        lx += int(draw.textlength(lbl, font=font_lbl)) + 75

    if cb_cfg is not None and cb_cfg.get("min") is not None and cb_cfg.get("max") is not None:
        cmin, cmax = float(cb_cfg["min"]), float(cb_cfg["max"])
        cb_title = str(cb_cfg.get("title") or "")
        cb_fmt = str(cb_cfg.get("fmt") or "float")
        prec = int(cb_cfg.get("precision", 2))
        def _fmt_cb(val: float) -> str:
            return f"{val:.{prec}E}" if cb_fmt == "sci" else f"{val:.{prec}f}"
        bar_w = 340
        bar_x = max(lx + 40, W - 40 - bar_w)
        bar_y, bar_h = 74, 22
        stops = [(0, 0, 255), (0, 255, 255), (0, 255, 0), (255, 255, 0), (255, 0, 0)]
        for px_i in range(bar_w):
            t = px_i / max(1, bar_w - 1)
            seg = min(3, int(t * 4.0))
            local_t = (t * 4.0) - seg
            c0, c1 = stops[seg], stops[seg + 1]
            rgb = tuple(int(round(c0[k] + (c1[k] - c0[k]) * local_t)) for k in range(3))
            draw.line([(bar_x + px_i, bar_y), (bar_x + px_i, bar_y + bar_h)], fill=rgb)
        draw.rectangle([bar_x, bar_y, bar_x + bar_w, bar_y + bar_h], outline=(40, 40, 40), width=1)
        if cb_title:
            tw_cb = int(draw.textlength(cb_title, font=font_cb))
            draw.text((bar_x - tw_cb - 16, 70), cb_title, fill=(20, 20, 20), font=font_cb)
        min_s, mid_s, max_s = _fmt_cb(cmin), _fmt_cb(0.5 * (cmin + cmax)), _fmt_cb(cmax)
        draw.text((bar_x, bar_y + bar_h + 4), min_s, fill=(30, 30, 30), font=font_cb)
        draw.text((bar_x + bar_w // 2 - int(draw.textlength(mid_s, font=font_cb)) // 2, bar_y + bar_h + 4), mid_s, fill=(30, 30, 30), font=font_cb)
        draw.text((bar_x + bar_w - int(draw.textlength(max_s, font=font_cb)), bar_y + bar_h + 4), max_s, fill=(30, 30, 30), font=font_cb)

    top_margin = 132 if cb_cfg is not None else 120
    bot_margin = 70
    left_margin = 145 if len(views) > 1 else 30
    cols = len(panels)
    rows = len(views)
    cell_w = (W - left_margin - 30) // cols
    cell_h = (H - top_margin - bot_margin) // rows

    for r_idx, row_paths in enumerate(rendered_cells):
        if len(views) > 1:
            v_lbl = str(content.get("view_labels", {}).get(views[r_idx], views[r_idx]))
            draw.text((14, top_margin + r_idx * cell_h + cell_h // 2 - 14), v_lbl, fill=(40, 40, 40), font=font_lbl)
        for c_idx, c_path in enumerate(row_paths):
            with Image.open(c_path) as raw_im:
                cropped = _crop_nonwhite(raw_im)
                cropped.thumbnail((cell_w - 20, cell_h - 16), Image.Resampling.LANCZOS)
                px = left_margin + c_idx * cell_w + (cell_w - cropped.width) // 2
                py = top_margin + r_idx * cell_h + (cell_h - cropped.height) // 2
                canvas.paste(cropped, (px, py))
            if r_idx == rows - 1:
                lbl = str(panels[c_idx].get("label", f"P{c_idx}"))
                tw = int(draw.textlength(lbl, font=font_lbl))
                tx = left_margin + c_idx * cell_w + max(4, (cell_w - tw) // 2)
                draw.text((tx, H - bot_margin + 14), lbl, fill=(20, 20, 20), font=font_lbl)

    canvas.save(out_p, format="PNG")
    return {"output_path": str(out_p), "image": png_info(out_p), "panel_sources": panel_sources, "views": views}
