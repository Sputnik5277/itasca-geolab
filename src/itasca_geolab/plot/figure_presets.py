"""Declarative presets (3cloud, multi_curve, chart rects & auto Y-range) sliced from plot/figure_spec.py."""
from __future__ import annotations

import math
import os
import re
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
from .figure_slots import (  # noqa: F401
    _check_slots, _check_tab_path, _clean_color, _clean_id,
    _clean_text, _clean_vec, _clean_view, _expand_group_color_labels,
)
from .figure_slots import *  # noqa: F401, F403

def _auto_chart_rects(n_charts: int, layout: str, arrangement: str) -> list[tuple[list[float], list[float]]]:
    """Compute non-overlapping [x, y] and [w, h] chart rects for left_right or top_bottom layouts."""
    gap = 3.0
    if layout == "left_right":
        if arrangement == "row":
            w = round((48.0 - 2.0 * (n_charts - 1)) / n_charts, 2)
            return [([round(50.0 + i * (w + 2.0), 2), 6.0], [w, 88.0]) for i in range(n_charts)]
        if n_charts == 1:
            return [([52, 6], [46, 88])]
        if n_charts == 2:
            return [([52, 51], [46, 44]), ([52, 4], [46, 44])]
        h = round((91.0 - gap * (n_charts - 1)) / n_charts, 2)
        return [([52.0, round(95.0 - h - i * (h + gap), 2)], [46.0, h]) for i in range(n_charts)]

    # layout == "top_bottom": upper canvas holds (dx, 0, dz) 3D slots, lower band [4..56] holds charts
    if arrangement == "row":
        w = round((92.0 - gap * (n_charts - 1)) / n_charts, 2)
        return [([round(4.0 + i * (w + gap), 2), 4.0], [w, 46.0]) for i in range(n_charts)]
    if arrangement == "grid":
        import math as _math
        cols = min(3, max(2, _math.ceil(n_charts / 2)))
        rows = _math.ceil(n_charts / cols)
        igap = 3
        cw = (92 - igap * (cols - 1)) // cols
        ch = (52 - igap * (rows - 1)) // rows
        out = []
        for idx in range(n_charts):
            r, c = divmod(idx, cols)
            x = 4 + c * (cw + igap)
            y = 56 - ch - r * (ch + igap)
            out.append(([x, y], [cw, ch]))
        return out
    if n_charts == 1:
        return [([4.0, 4.0], [92.0, 52.0])]
    h = round((52.0 - gap * (n_charts - 1)) / n_charts, 2)
    return [([4.0, round(56.0 - h - i * (h + gap), 2)], [92.0, h]) for i in range(n_charts)]


def _auto_y_range_from_series(series: Any, headroom_pct: float = 0.05) -> list[float] | None:
    if not isinstance(series, list) or not series:
        return None
    ys: list[float] = []
    for s in series:
        if not isinstance(s, dict):
            continue
        tp = s.get("tab_path")
        if not tp:
            continue
        fp = Path(str(tp))
        if not fp.is_file():
            continue
        try:
            for ln in fp.read_text(encoding="utf-8", errors="ignore").splitlines()[2:]:
                parts = ln.strip().split()
                if len(parts) >= 2:
                    ys.append(float(parts[1]))
        except Exception:
            continue
    if not ys:
        return None
    y_min, y_max = min(ys), max(ys)
    span = max(abs(y_max - y_min), abs(y_max) * 0.1, 1e-6)
    lo = 0.0 if 0.0 <= y_min <= span * 0.05 else round(y_min - span * 0.02, 4)
    hi = round(y_max + span * headroom_pct, 4)
    return [lo, hi]


def _expand_multi_curve(content: dict[str, Any]) -> dict[str, Any]:
    """Expand 'multi_curve' preset: 1-6 multi-series charts + mandatory 3D slots (left_right or top_bottom)."""
    raw_charts = content.get("charts")
    if not isinstance(raw_charts, list) or not (1 <= len(raw_charts) <= 6):
        raise FigureError("invalid_content", "multi_curve preset requires 'charts' list with 1..6 chart specs.")
    raw_3d = (
        content.get("left_slots")
        if content.get("left_slots") is not None
        else (content.get("top_slots") if content.get("top_slots") is not None else content.get("model_slots"))
    )
    if not isinstance(raw_3d, list) or not raw_3d:
        raise FigureError(
            "invalid_content",
            "multi_curve preset requires non-empty 3D model slots ('left_slots', 'top_slots', or 'model_slots'); "
            "bare curve-only figures are forbidden.",
        )
    layout = str(
        content.get("layout")
        or ("top_bottom" if content.get("top_slots") is not None and content.get("left_slots") is None else "left_right")
    )
    if layout not in _MULTI_CURVE_LAYOUTS:
        raise FigureError("invalid_content", f"multi_curve layout must be one of {_MULTI_CURVE_LAYOUTS}.")
    arrangement = str(content.get("chart_arrangement") or "stack")
    if arrangement not in _CHART_ARRANGEMENTS:
        raise FigureError("invalid_content", f"multi_curve chart_arrangement must be one of {_CHART_ARRANGEMENTS}.")

    slots: list[dict[str, Any]] = []
    n_3d = len(raw_3d)
    for idx, raw_s in enumerate(raw_3d):
        if not isinstance(raw_s, dict):
            raise FigureError("invalid_content", f"3D model slot[{idx}] must be an object.")
        s_copy = dict(raw_s)
        if layout == "top_bottom" and arrangement != "grid" and s_copy.get("translate") is None:
            dx = 0.0 if n_3d == 1 else round((idx - (n_3d - 1) / 2.0) * 0.064, 4)
            s_copy["translate"] = [dx, 0.0, 0.045]
        slots.append(s_copy)

    rects = _auto_chart_rects(len(raw_charts), layout, arrangement)
    for idx, ch in enumerate(raw_charts):
        if not isinstance(ch, dict):
            raise FigureError("invalid_content", f"charts[{idx}] must be an object.")
        default_pos, default_sz = rects[idx]
        slots.append({
            "kind": "chart_table",
            "series": ch.get("series"),
            "position": ch.get("position") or default_pos,
            "size": ch.get("size") or default_sz,
            "x_label": ch.get("x_label", "轴向压缩应变 (%)"),
            "y_label": ch.get("y_label", "轴向压应力 (MPa)"),
            "title": ch.get("title", ""),
            "x_range": ch.get("x_range"),
            "y_range": ch.get("y_range") if ch.get("y_range") is not None else _auto_y_range_from_series(ch.get("series")),
            "grid": ch.get("grid", True),
            "legend_active": ch.get("legend_active", len(ch.get("series") or []) > 1),
        })
    if isinstance(content.get("extra_slots"), list):
        slots.extend(content["extra_slots"])
    out_content: dict[str, Any] = {
        "slots": slots,
        "keep_plot": content.get("keep_plot", False),
        "plot_legend": content.get("plot_legend", True),
        "legend_width": content.get("legend_width", 25),
        "legend_height": content.get("legend_height", 45),
        "background": content.get("background", "white"),
        "title": content.get("title", ""),
    }
    if content.get("legend_placement") is not None:
        out_content["legend_placement"] = content["legend_placement"]
    if content.get("view") is not None:
        v_copy = dict(content["view"])
        if layout == "left_right" and isinstance(v_copy.get("center"), list) and isinstance(v_copy.get("eye"), list):
            c_xyz = [float(x) for x in v_copy["center"]]
            e_xyz = [float(x) for x in v_copy["eye"]]
            if abs(c_xyz[0]) < 0.05:
                c_xyz[0] = round(c_xyz[0] + 0.068, 4)
                e_xyz[0] = round(e_xyz[0] + 0.068, 4)
            v_copy["center"] = c_xyz
            v_copy["eye"] = e_xyz
        out_content["view"] = v_copy
    elif layout == "top_bottom":
        if arrangement == "grid":
            out_content["view"] = {"projection": "perspective", "magnification": 1.0, "center": [0.0, 0.0, -0.088], "eye": [0.14, -0.52, -0.04], "roll": 0.0}
        else:
            out_content["view"] = {"projection": "perspective", "magnification": 1.0, "center": [0.0, 0.0, 0.0], "eye": [0.0, -0.32, 0.0], "roll": 0.0}
    else:
        out_content["view"] = {"projection": "perspective", "magnification": 1.0, "center": [0.068, 0.0, 0.0], "eye": [0.068, -0.28, 0.0], "roll": 0.0}
    if content.get("legend_placement") is not None:
        out_content["legend_placement"] = content["legend_placement"]
    if content.get("plot_name"):
        out_content["plot_name"] = content["plot_name"]
    return out_content


def _ensure_tab_starts_at_origin(tab_path: str | Path) -> Path:
    """Ensure stress-strain .tab starts at (0.0, 0.0) so preloaded curves never float at non-zero stress."""
    p = Path(tab_path)
    if not p.is_file() or not p.stat().st_size:
        return p
    raw = p.read_text(encoding="utf-8-sig", errors="replace")
    lines = raw.splitlines()
    if len(lines) < 3:
        return p
    header_parts = lines[1].split()
    if not header_parts:
        return p
    try:
        declared_count = int(header_parts[0])
    except ValueError:
        return p
    first_data_idx = None
    for idx in range(2, len(lines)):
        if lines[idx].strip():
            first_data_idx = idx
            break
    if first_data_idx is None:
        return p
    pts = lines[first_data_idx].split()
    if len(pts) < 2:
        return p
    try:
        x0, y0 = float(pts[0]), float(pts[1])
    except ValueError:
        return p
    if x0 > 1e-6 or y0 > 1.0:
        rest_header = " ".join(header_parts[1:]) if len(header_parts) > 1 else "0.0"
        lines[1] = f"{declared_count + 1} {rest_header}"
        lines.insert(first_data_idx, "0.0 0.0")
        eol = "\r\n" if "\r\n" in raw else "\n"
        p.write_bytes((eol.join(lines) + eol).encode("utf-8"))
    return p


def _expand_3cloud(content: dict[str, Any]) -> dict[str, Any]:
    """Expand '3cloud' preset: 3 non-colliding vertical 3D layers (|u|, wheat/extra, stripped cracks) + right charts."""
    spec_h = content.get("specimen_height")
    ref_h = float(spec_h) if (spec_h is not None and float(spec_h) > 0) else 0.10
    min_dz = round(1.25 * ref_h, 6)
    raw_dz = content.get("dz")
    effective_dz = min_dz if raw_dz is None else max(float(raw_dz), min_dz)

    if isinstance(content.get("top_slot"), dict):
        top_slot = dict(content["top_slot"])
        top_slot.setdefault("translate", [0.0, 0.0, effective_dz])
    else:
        top_color = str(content.get("top_color_by") or "displacement")
        top_slot = {
            "kind": "ball",
            "color_by": top_color,
            "transparency": int(content.get("top_transparency", 0)),
            "translate": [0.0, 0.0, effective_dz],
            "legend_title": str(content.get("top_title") or "颗粒位移 |u| (m)"),
            "legend_active": True,
        }
        if top_color == "displacement":
            top_slot["color_max_percentile"] = content.get("color_max_percentile", 98)

    middle_mode = str(content.get("middle_mode") or ("wheat" if content.get("wheat_middle") else "axial_stress"))
    if isinstance(content.get("middle_slot"), dict):
        mid_slot = dict(content["middle_slot"])
        mid_slot.setdefault("translate", [0.0, 0.0, 0.0])
    elif middle_mode == "wheat":
        mid_slot = {
            "kind": "ball",
            "color_by": "group",
            "group_colors": dict(content.get("wheat_group_colors") or {"None": "wheat", "Default=rock": "wheat", "Default=coal": "wheat"}),
            "transparency": int(content.get("middle_transparency", 88)),
            "translate": [0.0, 0.0, 0.0],
            "legend_title": str(content.get("middle_title") or "高透浅麦基体 (T=88%)"),
            "legend_active": True,
        }
    else:
        mid_slot = {
            "kind": "ball",
            "color_by": "axial_stress",
            "transparency": int(content.get("middle_transparency", 0)),
            "translate": [0.0, 0.0, 0.0],
            "legend_title": str(content.get("middle_title") or "局部应力云图 (MPa)"),
            "legend_active": True,
        }
        if content.get("middle_color_min") is not None:
            mid_slot["color_min"] = float(content["middle_color_min"])
        if content.get("middle_color_max") is not None:
            mid_slot["color_max"] = float(content["middle_color_max"])

    if isinstance(content.get("fracture_slot"), dict):
        frac_slot = dict(content["fracture_slot"])
        frac_slot.setdefault("translate", [0.0, 0.0, -effective_dz])
    else:
        frac_slot = {
            "kind": "fracture",
            "color_by": str(content.get("fracture_color_by") or "group"),
            "group_colors": dict(content.get("group_colors") or {"Default=tension": "magenta", "Default=shear": "orangered"}),
            "translate": [0.0, 0.0, -effective_dz],
            "legend_title": str(content.get("crack_title") or "剥离裂纹与割理面"),
            "legend_active": True,
        }

    slots: list[dict[str, Any]] = [top_slot, mid_slot, frac_slot]
    headroom = float(content.get("headroom_pct", 0.10))
    raw_charts = content.get("charts")
    if isinstance(raw_charts, list) and raw_charts:
        rects = _auto_chart_rects(len(raw_charts), "left_right", "stack")
        for idx, ch in enumerate(raw_charts):
            default_pos, default_sz = rects[idx]
            slots.append({
                "kind": "chart_table",
                "series": ch.get("series"),
                "position": ch.get("position") or default_pos,
                "size": ch.get("size") or default_sz,
                "x_label": ch.get("x_label", "X"),
                "y_label": ch.get("y_label", "Y"),
                "title": ch.get("title", ""),
                "x_range": ch.get("x_range"),
                "y_range": ch.get("y_range") if ch.get("y_range") is not None else _auto_y_range_from_series(ch.get("series"), headroom_pct=headroom),
                "grid": ch.get("grid", True),
                "legend_active": ch.get("legend_active", len(ch.get("series") or []) > 1),
            })
    else:
        stress_tab = content.get("stress_tab")
        crack_tabs = content.get("crack_tabs")
        has_stress = bool(stress_tab)
        has_cracks = isinstance(crack_tabs, dict) and any(k in crack_tabs for k in ("total", "tension", "shear", "cleat"))
        rock_label = str(content.get("rock_label") or "试样")
        prefix = str(content.get("table_prefix") or "Cloud3")[:24]
        if has_stress:
            s_series = [{
                "table": f"{prefix}_Stress",
                "tab_path": str(stress_tab),
                "name": str(content.get("stress_series_name") or f"{rock_label}强度曲线"),
                "alias": str(content.get("stress_alias") or f"{rock_label}应力"),
                "color": str(content.get("stress_color") or "black"),
                "width": int(content.get("stress_width", 3)),
                "style": str(content.get("stress_style") or "solid"),
            }]
            slots.append({
                "kind": "chart_table",
                "series": s_series,
                "position": [52, 51] if has_cracks else [52, 6],
                "size": [46, 44] if has_cracks else [46, 88],
                "x_label": str(content.get("x_label") or "加载位移 (mm)"),
                "y_label": str(content.get("y_label") or "应力 (MPa)"),
                "title": str(content.get("stress_title") or f"{rock_label} 应力曲线"),
                "y_range": content.get("stress_y_range") or _auto_y_range_from_series(s_series, headroom_pct=headroom),
                "grid": True,
                "legend_active": False,
            })
        if has_cracks:
            c_series = []
            for k, lbl, col, st in (
                ("total", "总裂纹", "black", "solid"),
                ("tension", "张拉裂纹", "magenta", "solid"),
                ("shear", "剪切裂纹", "orangered", "dash"),
                ("cleat", "割理裂纹", "blue", "dot"),
            ):
                if crack_tabs.get(k):
                    c_series.append({"table": f"{prefix}_{k}", "tab_path": str(crack_tabs[k]), "name": lbl, "alias": lbl, "color": col, "width": 3, "style": st})
            slots.append({
                "kind": "chart_table",
                "series": c_series,
                "position": [52, 4] if has_stress else [52, 6],
                "size": [46, 44] if has_stress else [46, 88],
                "x_label": str(content.get("crack_x_label") or content.get("x_label") or "加载位移 (mm)"),
                "y_label": str(content.get("crack_y_label") or "累积微裂纹数 (条)"),
                "title": str(crack_tabs.get("title") or f"{rock_label} 微裂纹演化"),
                "y_range": content.get("crack_y_range") or _auto_y_range_from_series(c_series, headroom_pct=headroom),
                "grid": True,
                "legend_active": len(c_series) > 1,
            })

    if isinstance(content.get("extra_slots"), list):
        slots.extend(content["extra_slots"])
    default_cx = round(max(0.052, 0.75 * ref_h), 4)
    default_eye_y = round(-max(0.24, 2.6 * (2.0 * effective_dz + ref_h)), 4)
    out_content: dict[str, Any] = {
        "slots": slots,
        "view": content.get("view") or {"projection": "perspective", "magnification": 1.0, "center": [default_cx, 0.0, 0.0], "eye": [default_cx, default_eye_y, 0.02], "roll": 0.0},
        "keep_plot": content.get("keep_plot", False),
        "plot_legend": content.get("plot_legend", True),
        "legend_width": content.get("legend_width", 25),
        "legend_height": content.get("legend_height", 55),
        "background": content.get("background", "white"),
        "title": content.get("title", ""),
    }
    if content.get("legend_placement") is not None:
        out_content["legend_placement"] = content["legend_placement"]
    if content.get("plot_name"):
        out_content["plot_name"] = content["plot_name"]
    return out_content


def _expand_preset(content: dict[str, Any]) -> dict[str, Any]:
    """Expand declarative presets ('rock_mode_b', 'multi_curve', or '3cloud') into standard Lego slots."""
    preset = content.get("preset")
    if preset == "multi_curve":
        return _expand_multi_curve(content)
    if preset == "3cloud":
        return _expand_3cloud(content)
    if preset != "rock_mode_b":
        raise FigureError("invalid_content", f"Unknown preset {preset!r}.", {"allowed": ["rock_mode_b", "multi_curve", "3cloud"]})
    rock_label = str(content.get("rock_label") or "岩石")
    raw_prefix = content.get("table_prefix") or re.sub(r"[^A-Za-z0-9_.-]+", "", rock_label) or "RockModeB"
    table_prefix = raw_prefix[:32]
    displacement_title = str(content.get("displacement_title") or "颗粒位移 |u| (m)")
    crack_title = str(content.get("crack_title") or f"{rock_label} 微裂纹分布")
    ball_slot: dict[str, Any] = {
        "kind": "ball",
        "color_by": "displacement",
        "transparency": int(content.get("ball_transparency", 0)),
        "translate": list(content.get("ball_translate", [-0.032, 0.0, 0.0])),
        "legend_title": displacement_title,
        "legend_active": True,
    }
    if content.get("color_max") is not None:
        ball_slot["color_max"] = content["color_max"]
    else:
        ball_slot["color_max_percentile"] = content.get("color_max_percentile", 98)
    if content.get("color_min") is not None:
        ball_slot["color_min"] = content["color_min"]
    slots: list[dict[str, Any]] = [
        ball_slot,
        {
            "kind": "fracture",
            "color_by": "group",
            "group_colors": dict(content.get("group_colors") or {"Default=tension": "red", "Default=shear": "blue"}),
            "translate": list(content.get("fracture_translate", [0.032, 0.0, 0.0])),
            "legend_title": crack_title,
            "legend_active": True,
        },
    ]
    stress_tab = content.get("stress_tab")
    if stress_tab:
        _ensure_tab_starts_at_origin(str(stress_tab))
    crack_tabs = content.get("crack_tabs")
    has_stress = bool(stress_tab)
    has_cracks = isinstance(crack_tabs, dict) and any(k in crack_tabs for k in ("total", "tension", "shear"))
    if has_stress:
        slots.append({
            "kind": "chart_table",
            "series": [{
                "table": str(content.get("stress_table") or f"{table_prefix}_Stress"),
                "tab_path": str(stress_tab),
                "name": str(content.get("stress_series_name") or f"{rock_label}应力应变"),
                "alias": str(content.get("stress_alias") or f"{rock_label}应力-应变"),
                "color": str(content.get("stress_color") or "blue"),
                "width": int(content.get("stress_width", 3)),
                "style": str(content.get("stress_style") or "solid"),
            }],
            "position": [52, 51] if has_cracks else [52, 6],
            "size": [46, 44] if has_cracks else [46, 88],
            "x_label": str(content.get("x_label") or "轴向压缩应变 (%)"),
            "y_label": str(content.get("y_label") or "轴向压应力 (MPa)"),
            "title": str(content.get("stress_title") or f"{rock_label} 单轴压缩应力-应变曲线（ISRM 压正）"),
            "grid": True,
            "legend_active": False,
        })
    if has_cracks:
        c_series = []
        if crack_tabs.get("total"):
            c_series.append({"table": f"{table_prefix}_Total", "tab_path": str(crack_tabs["total"]), "name": "总裂纹", "alias": "总裂纹", "color": "black", "width": 2, "style": "dash"})
        if crack_tabs.get("tension"):
            c_series.append({"table": f"{table_prefix}_Tension", "tab_path": str(crack_tabs["tension"]), "name": "张拉裂纹", "alias": "张拉裂纹", "color": "red", "width": 3, "style": "solid"})
        if crack_tabs.get("shear"):
            c_series.append({"table": f"{table_prefix}_Shear", "tab_path": str(crack_tabs["shear"]), "name": "剪切裂纹", "alias": "剪切裂纹", "color": "blue", "width": 3, "style": "solid"})
        slots.append({
            "kind": "chart_table",
            "series": c_series,
            "position": [52, 4] if has_stress else [52, 6],
            "size": [46, 44] if has_stress else [46, 88],
            "x_label": str(content.get("crack_x_label") or "轴向压缩应变 (%)"),
            "y_label": str(content.get("crack_y_label") or "累积微裂纹数 (条)"),
            "title": str(crack_tabs.get("title") or f"{rock_label} 张剪微裂纹演化"),
            "grid": True,
            "legend_active": False,
        })
    if isinstance(content.get("extra_slots"), list):
        slots.extend(content["extra_slots"])
    out_content: dict[str, Any] = {
        "slots": slots,
        "view": content.get("view") or {"projection": "perspective", "magnification": 1.0, "center": [0.068, 0.0, 0.0], "eye": [0.068, -0.28, 0.0], "roll": 0.0},
        "keep_plot": content.get("keep_plot", False),
        "plot_legend": content.get("plot_legend", True),
        "legend_width": content.get("legend_width", 25),
        "legend_height": content.get("legend_height", 45),
        "background": content.get("background", "white"),
        "title": content.get("title", ""),
    }
    if content.get("legend_placement") is not None:
        out_content["legend_placement"] = content["legend_placement"]
    if content.get("plot_name"):
        out_content["plot_name"] = content["plot_name"]
    return out_content
