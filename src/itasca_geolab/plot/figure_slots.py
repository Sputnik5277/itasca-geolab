"""Slot validation, sanitizers & group-color label expansion sliced from plot/figure_spec.py."""
from __future__ import annotations

import math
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

def _expand_group_color_labels(group_colors: dict[str, str]) -> list[tuple[str, str]]:
    """Return deduplicated (label, color) pairs covering both bare group names and Default=<group>."""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for raw_label, col in group_colors.items():
        candidates = [raw_label]
        if raw_label.startswith("Default="):
            bare = raw_label[len("Default="):]
            if bare:
                candidates.append(bare)
        elif "=" not in raw_label:
            candidates.append(f"Default={raw_label}")
        for lbl in candidates:
            if lbl not in seen:
                seen.add(lbl)
                out.append((lbl, col))
    return out


def _clean_text(raw: Any, field_name: str, max_len: int = 120) -> str:
    text = str(raw or "")
    if _BAD.search(text) or len(text) > max_len:
        raise FigureError(
            "invalid_content",
            f"{field_name} must be <={max_len} chars without quotes, backslashes, ';' or newlines.",
        )
    return text


def _clean_id(raw: Any, field_name: str) -> str:
    ident = str(raw or "")
    if not _SAFE_ID.match(ident):
        raise FigureError(
            "invalid_content",
            f"{field_name} must match ^[A-Za-z0-9_.-]{{1,64}}$.",
        )
    return ident


def _clean_color(raw: Any, field_name: str, default: str = "blue") -> str:
    color = str(default if raw is None else raw)
    if not _SAFE_COLOR.match(color):
        raise FigureError("invalid_content", f"{field_name} must be a simple color token.")
    return color


def _clean_vec(raw: Any, n: int, field_name: str, lo: float = -1e9, hi: float = 1e9) -> list[float]:
    try:
        vals = list(raw)
        assert len(vals) == n
        assert not any(isinstance(v, bool) for v in vals)
        out = [float(v) for v in vals]
        assert all(math.isfinite(v) and lo <= v <= hi for v in out)
        return out
    except Exception:
        raise FigureError("invalid_content", f"{field_name} needs {n} finite numbers in [{lo}, {hi}].") from None


def _clean_view(raw_view: Any) -> dict[str, Any] | None:
    if raw_view is None:
        return None
    if not isinstance(raw_view, dict):
        raise FigureError("invalid_content", "content.view must be an object.")
    eye = _clean_vec(raw_view.get("eye"), 3, "content.view.eye")
    center = _clean_vec(raw_view.get("center"), 3, "content.view.center")
    proj = str(raw_view.get("projection", "perspective"))
    if proj not in ("perspective", "parallel"):
        raise FigureError("invalid_content", "content.view.projection must be 'perspective' or 'parallel'.")
    mag = raw_view.get("magnification", 1.0)
    if isinstance(mag, bool) or not isinstance(mag, (int, float)) or not math.isfinite(mag) or not (0.05 <= mag <= 20.0):
        raise FigureError("invalid_content", "content.view.magnification must be in [0.05, 20.0].")
    roll = raw_view.get("roll", 0.0)
    if isinstance(roll, bool) or not isinstance(roll, (int, float)) or not math.isfinite(roll) or not (-360.0 <= roll <= 360.0):
        raise FigureError("invalid_content", "content.view.roll must be in [-360, 360].")
    return {
        "eye": eye,
        "center": center,
        "projection": proj,
        "magnification": float(mag),
        "roll": float(roll),
    }


def _check_tab_path(raw: Any) -> Path:
    s = str(raw or "")
    p = Path(s)
    if not p.is_absolute() or p.suffix.lower() != ".tab" or _BAD_PATH.search(s):
        raise FigureError("invalid_content", "chart_table series tab_path must be an absolute .tab path without quotes.")
    if not p.is_file() or not p.stat().st_size:
        raise FigureError("invalid_content", f"chart_table .tab file not found or empty: {s}")
    lines = [ln.strip() for ln in p.read_text(encoding="utf-8-sig", errors="replace").splitlines() if ln.strip()]
    data_pts = []
    for ln in lines[2:]:
        parts = ln.split()
        if len(parts) >= 2:
            try:
                float(parts[0])
                float(parts[1])
                data_pts.append(parts)
            except ValueError:
                continue
    if len(data_pts) < 2:
        raise FigureError("invalid_content", f"chart_table .tab requires >= 2 valid data points (got {len(data_pts)}): {s}")
    return p


def _check_slots(content: dict[str, Any], product: str) -> dict[str, Any]:
    raw_slots = content.get("slots")
    if not isinstance(raw_slots, list) or not raw_slots:
        raise FigureError("invalid_content", "content.slots must be a non-empty list.")
    allowed_3d = set(backend_verified_families(product))
    clean_slots: list[dict[str, Any]] = []
    for idx, slot in enumerate(raw_slots):
        if not isinstance(slot, dict):
            raise FigureError("invalid_content", f"slots[{idx}] must be an object.")
        kind = slot.get("kind")
        if kind in allowed_3d:
            color_by = str(slot.get("color_by", "none"))
            if color_by not in LEGO_3D_COLOR_BY.get(kind, {}):
                raise FigureError(
                    "invalid_content",
                    f"slots[{idx}] color_by {color_by!r} is not supported for {kind}.",
                    {"allowed": sorted(LEGO_3D_COLOR_BY.get(kind, {}))},
                )
            trans = slot.get("transparency", 0)
            if isinstance(trans, bool) or not isinstance(trans, int) or not (0 <= trans <= 100):
                raise FigureError("invalid_content", f"slots[{idx}].transparency must be integer 0..100.")
            translate = _clean_vec(slot["translate"], 3, f"slots[{idx}].translate") if slot.get("translate") is not None else None
            legend_title = _clean_text(slot.get("legend_title", ""), f"slots[{idx}].legend_title")
            group_colors = None
            if kind == "ball" and color_by == "group" and slot.get("group_colors") is not None:
                raw_gc = slot.get("group_colors")
                if not isinstance(raw_gc, dict) or not raw_gc:
                    raise FigureError("invalid_content", f"slots[{idx}].group_colors must be a non-empty mapping.")
                group_colors = {
                    _clean_text(k, f"slots[{idx}].group_colors key", 64): _clean_color(v, f"slots[{idx}].group_colors val")
                    for k, v in raw_gc.items()
                }
            c_pct = slot.get("color_max_percentile")
            if c_pct is not None:
                if isinstance(c_pct, bool) or not isinstance(c_pct, (int, float)) or not (0.0 < float(c_pct) <= 100.0):
                    raise FigureError("invalid_content", f"slots[{idx}].color_max_percentile must be in (0, 100].")
                c_pct = float(c_pct)
                if c_pct.is_integer():
                    c_pct = int(c_pct)
            c_min = slot.get("color_min")
            if c_min is not None:
                if isinstance(c_min, bool) or not isinstance(c_min, (int, float)) or not math.isfinite(float(c_min)):
                    raise FigureError("invalid_content", f"slots[{idx}].color_min must be finite.")
                c_min = float(c_min)
            c_max = slot.get("color_max")
            if c_max is not None:
                if isinstance(c_max, bool) or not isinstance(c_max, (int, float)) or not math.isfinite(float(c_max)):
                    raise FigureError("invalid_content", f"slots[{idx}].color_max must be finite.")
                c_max = float(c_max)
            clean_slots.append({
                "kind": kind,
                "color_by": color_by,
                "group_colors": group_colors,
                "transparency": trans,
                "translate": translate,
                "legend_title": legend_title,
                "legend_active": bool(slot.get("legend_active", True)),
                "color_max_percentile": c_pct,
                "color_min": c_min,
                "color_max": c_max,
            })
        elif kind == "fracture" and product == "pfc3d":
            color_by = str(slot.get("color_by", "group"))
            if color_by not in ("group", "dip", "age", "age_norm", "none"):
                raise FigureError("invalid_content", f"slots[{idx}] fracture color_by must be 'group', 'dip', 'age', 'age_norm', or 'none'.")
            raw_gc = slot.get("group_colors") or {"tension": "red", "shear": "blue"}
            if not isinstance(raw_gc, dict) or not raw_gc:
                raise FigureError("invalid_content", f"slots[{idx}].group_colors must be a non-empty mapping.")
            group_colors = {
                _clean_text(k, f"slots[{idx}].group_colors key", 64): _clean_color(v, f"slots[{idx}].group_colors val")
                for k, v in raw_gc.items()
            }
            trans = slot.get("transparency", 0)
            if isinstance(trans, bool) or not isinstance(trans, int) or not (0 <= trans <= 100):
                raise FigureError("invalid_content", f"slots[{idx}].transparency must be integer 0..100.")
            translate = _clean_vec(slot["translate"], 3, f"slots[{idx}].translate") if slot.get("translate") is not None else None
            clean_slots.append({
                "kind": "fracture",
                "color_by": color_by,
                "group_colors": group_colors,
                "transparency": trans,
                "translate": translate,
                "legend_title": _clean_text(slot.get("legend_title", ""), f"slots[{idx}].legend_title"),
                "legend_active": bool(slot.get("legend_active", True)),
                **({"ramp": str(slot["ramp"])} if slot.get("ramp") in ("rainbow", "grayscale", "blue-white-red", "blue-cyan-white-yellow-red", "green-white-red") else {}),
            })
        elif kind == "chart_table" and product == "pfc3d":
            raw_series = slot.get("series")
            if not isinstance(raw_series, list) or not raw_series:
                raise FigureError("invalid_content", f"slots[{idx}].series must be a non-empty list.")
            series: list[dict[str, Any]] = []
            for sidx, s in enumerate(raw_series):
                if not isinstance(s, dict):
                    raise FigureError("invalid_content", f"slots[{idx}].series[{sidx}] must be an object.")
                tname = _clean_id(s.get("table"), f"slots[{idx}].series[{sidx}].table")
                tpath = _check_tab_path(s.get("tab_path"))
                lstyle = str(s.get("style", "solid"))
                if lstyle not in _LINE_STYLES:
                    raise FigureError("invalid_content", f"line style must be one of {_LINE_STYLES}.")
                width = s.get("width", 3)
                if isinstance(width, bool) or not isinstance(width, int) or not (1 <= width <= 10):
                    raise FigureError("invalid_content", "line width must be integer 1..10.")
                series.append({
                    "table": tname,
                    "tab_path": tpath.as_posix(),
                    "name": _clean_text(s.get("name") or tname, "series.name", 80),
                    "alias": _clean_text(s.get("alias") or s.get("name") or tname, "series.alias", 80),
                    "color": _clean_color(s.get("color"), "series.color", "blue"),
                    "width": width,
                    "style": lstyle,
                    **({"x_scale": float(s["x_scale"])} if s.get("x_scale") is not None else {}),
                    **({"y_scale": float(s["y_scale"])} if s.get("y_scale") is not None else {}),
                    **({"y_sign": float(s["y_sign"])} if s.get("y_sign") is not None else {}),
                })
            pos = _clean_vec(slot.get("position", [52, 4]), 2, f"slots[{idx}].position", 0.0, 100.0)
            sz = _clean_vec(slot.get("size", [46, 92]), 2, f"slots[{idx}].size", 1.0, 100.0)
            x_range = _clean_vec(slot["x_range"], 2, f"slots[{idx}].x_range") if slot.get("x_range") is not None else None
            y_range = _clean_vec(slot["y_range"], 2, f"slots[{idx}].y_range") if slot.get("y_range") is not None else None
            clean_slots.append({
                "kind": "chart_table",
                "series": series,
                "position": pos,
                "size": sz,
                "x_label": _clean_text(slot.get("x_label", "X"), f"slots[{idx}].x_label"),
                "y_label": _clean_text(slot.get("y_label", "Y"), f"slots[{idx}].y_label"),
                "title": _clean_text(slot.get("title", ""), f"slots[{idx}].title"),
                "x_range": x_range,
                "y_range": y_range,
                "grid": bool(slot.get("grid", True)),
                "legend_active": bool(slot.get("legend_active", len(series) > 1)),
            })
        else:
            raise FigureError("invalid_content", f"Unsupported slot kind {kind!r} for {product}.")

    has_3d = any(s["kind"] != "chart_table" for s in clean_slots)
    has_chart = any(s["kind"] == "chart_table" for s in clean_slots)
    if has_chart and not has_3d:
        raise FigureError(
            "invalid_content",
            "chart_table slots must be paired with at least one 3D model slot; bare curve-only figures are forbidden.",
        )

    plot_name = _clean_id(content["plot_name"], "content.plot_name") if content.get("plot_name") else None
    keep_plot = bool(content.get("keep_plot", False))
    plot_legend = bool(content.get("plot_legend", False))
    raw_place = content.get("legend_placement")
    legend_placement = str(raw_place) if raw_place is not None else None
    if legend_placement is not None and legend_placement not in _LEGEND_PLACEMENTS:
        raise FigureError("invalid_content", f"legend_placement must be one of {_LEGEND_PLACEMENTS}.")
    try:
        leg_w = max(25, min(50, int(content.get("legend_width", 25))))
        leg_h = max(20, min(80, int(content.get("legend_height", 45))))
    except (TypeError, ValueError):
        raise FigureError("invalid_content", "legend_width and legend_height must be integers.") from None
    opaque_3d = [s for s in clean_slots if s["kind"] != "chart_table" and s.get("translate") is not None and int(s.get("transparency", 0)) < 50]
    for i in range(len(opaque_3d)):
        for j in range(i + 1, len(opaque_3d)):
            if math.dist(opaque_3d[i]["translate"], opaque_3d[j]["translate"]) < 0.04:
                raise FigureError(
                    "invalid_content",
                    "3D slots with translate overlap (< 0.04 m separation); use [-0.032, 0, 0] and [0.032, 0, 0].",
                )
    active_3d_legends = [s for s in clean_slots if s["kind"] != "chart_table" and s.get("legend_active")]
    if plot_legend and len(active_3d_legends) >= 2 and leg_h < 35:
        raise FigureError(
            "invalid_content",
            "legend_height must be >= 35 when >= 2 3D legends are active to prevent color-bar scientific notation overlapping Default=tension.",
        )
    bg = _clean_color(content.get("background", "white"), "content.background", "white")
    title = _clean_text(content.get("title") or "", "content.title")
    view = _clean_view(content.get("view"))
    frac_translates = {tuple(s.get("translate") or [0.0, 0.0, 0.0]) for s in clean_slots if s["kind"] == "fracture"}
    if frac_translates:
        for s in clean_slots:
            if s["kind"] == "ball" and tuple(s.get("translate") or [0.0, 0.0, 0.0]) in frac_translates:
                if s.get("transparency", 0) == 0:
                    s["transparency"] = 86
    return {
        "slots": clean_slots,
        "title": title,
        "view": view,
        "plot_name": plot_name,
        "keep_plot": keep_plot,
        "plot_legend": plot_legend,
        "legend_placement": legend_placement,
        "legend_width": leg_w,
        "legend_height": leg_h,
        "background": bg,
    }


def write_itasca_tab(tab_path: str | Path, pairs: list[tuple[float, float]], x_name: str = "X", y_name: str = "Y") -> Path:
    """Write standard Itasca .tab ASCII table format without external plotting dependencies."""
    p = Path(tab_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    safe_x = re.sub(r"\s+", "_", str(x_name).strip() or "X")
    safe_y = re.sub(r"\s+", "_", str(y_name).strip() or "Y")
    lines = [f"{safe_x} {safe_y}", f"{len(pairs)} 0.0"]
    lines.extend(f"{float(x):.10g} {float(y):.10g}" for x, y in pairs)
    p.write_text("\n".join(lines) + "\n", encoding="ascii")
    return p
