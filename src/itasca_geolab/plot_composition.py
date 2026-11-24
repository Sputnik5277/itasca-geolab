"""Compile a reviewed official Plot plus real histories into native commands.

Pure stdlib, Python 3.6-compatible for the embedded interpreter. No engine calls,
I/O, model writes, admission decisions, or exports. Initial native layout adapter
is PFC2D 9; its screen-coordinate interpretation needs live image acceptance.
"""

import copy
import math
import re

from .plot_style_contract import MULTI_HISTORY_COLORS, default_display_sign

MAX_CURVES = 10
MAX_POINTS = 50000
_UNSAFE = re.compile(r"[\x00-\x1f\x7f'\";\[\]]")
_UNITS = {
    "dimensionless": "1",
    "-": "1",
    "%": "%",
    "Pa": "Pa",
    "MPa": "MPa",
    "1": "1",
    "count": "count",
    "step": "step",
    "m": "m",
    "mm": "mm",
    "N": "N",
    "kN": "kN",
}
_SIGNS = {
    "tension_positive",
    "compression_positive",
    "expansion_positive",
    "not_applicable",
    "global_y_positive",
    "global_y_negative",
}
_PLOT_PRESETS = {
    "stress_cracks_raw": {
        "description": "轴向应力—应变与累计断键次数，原始单位和符号，旁侧试样及裂隙。",
        "curves": [
            {
                "id": "stress_vs_strain",
                "x": "axial_strain",
                "y": "axial_stress",
                "mode": "history",
                "label": "轴向应力—应变（压正拉负）",
                "x_unit": "1",
                "y_unit": "Pa",
                "x_sign": "tension_positive",
                "y_sign": "tension_positive",
            },
            {
                "id": "cracks_vs_step",
                "x": "step",
                "y": "bond_break_count",
                "mode": "history",
                "label": "累计断键次数",
                "x_unit": "step",
                "y_unit": "count",
                "x_sign": "not_applicable",
                "y_sign": "not_applicable",
            },
        ],
    },
    "stress_strain_mpa_snapshot": {
        "description": "轴向压缩应力—应变快照；Pa实际换算为MPa，横纵轴均压缩为正。",
        "curves": [
            {
                "id": "compression_mpa",
                "x": "axial_strain",
                "y": "axial_stress",
                "mode": "table",
                "label": "轴向压缩应力—应变",
                "x_unit": "1",
                "y_unit": "MPa",
                "x_sign": "compression_positive",
                "y_sign": "compression_positive",
            },
        ],
    },
}


class PlotCompositionError(ValueError):
    """Stable failure code and field-level details, before any commands dispatch."""

    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


def _fail(code, message, **details):
    raise PlotCompositionError(code, message, **details)


def _text(value, field):
    if not isinstance(value, str) or not value.strip() or len(value) > 256 or _UNSAFE.search(value):
        _fail("invalid_text", "Expected nonempty text without command delimiters.", field=field)
    return value


def list_plot_presets():
    """Describe reusable requests; availability still depends on actual bindings/admission."""
    presets = []
    for key in sorted(_PLOT_PRESETS):
        preset = _PLOT_PRESETS[key]
        curves = preset["curves"]
        table = any(curve["mode"] == "table" for curve in curves)
        presets.append(
            {
                "preset_id": key,
                "version": 1,
                "description": preset["description"],
                "required_quantities": sorted(
                    {curve[axis] for curve in curves for axis in ("x", "y") if curve[axis] != "step"}
                ),
                "curve_count": len(curves),
                "kind": "snapshot" if table else "dynamic_raw",
                "evidence_kind": "converted_history_snapshot" if table else "raw_history_dynamic",
                "applicable_phases": ["render"] if table else ["live", "render"],
                "requires_samples": table,
                "requires_table_write": table,
            }
        )
    return presets


def build_plot_preset(preset_id, plot_name):
    """Expand a named configuration into the existing compiler request contract.

    No samples, history IDs, SAV paths, budgets or admission are fabricated here.
    Runtime retains preset identity with the expanded request in its manifest;
    it must separately admit a table snapshot and preserve the generation TTL.
    """
    _text(preset_id, "preset_id")
    _text(plot_name, "plot_name")
    if preset_id not in _PLOT_PRESETS:
        _fail(
            "unknown_preset",
            "Unknown native Plot preset.",
            preset_id=preset_id,
            available=[p["preset_id"] for p in list_plot_presets()],
        )
    return {
        "schema_version": 1,
        "preset": next(p for p in list_plot_presets() if p["preset_id"] == preset_id),
        "plot_name": plot_name,
        "curves": copy.deepcopy(_PLOT_PRESETS[preset_id]["curves"]),
        "model": {"items": ["ball", "fracture"]},
        "layout": {"kind": "curve_stack", "side": "left", "curve_fraction": 0.46, "gap": 0.03, "margin": 0.04},
        "style": {
            "background": "white",
            "font_family": "Microsoft YaHei",
            "font_size": 10,
            "line_width": 2,
            "legend": "per_curve",
        },
        "canvas_size": [2400, 1600],
    }


def _provenance(value, field):
    # These strings are copied to metadata, never interpolated into commands.
    if not isinstance(value, str) or not value.strip() or len(value) > 4096 or "\x00" in value:
        _fail("invalid_text", "Expected a nonempty provenance string.", field=field)
    return value


def _real(value, field):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        _fail("invalid_number", "Expected a finite real number.", field=field)
    return float(value)


def _fmt(value):
    return f"{value:.16e}"


def _unit(value):
    if not isinstance(value, str) or value not in _UNITS:
        _fail("unsupported_unit", "Unit must have an explicit supported definition.", unit=value)
    return _UNITS[value]


def _percent_rect(rect):
    """Round shared rectangle edges to the native integer-percent grid."""
    x, y, w, h = rect
    left, top, right, bottom = [int(math.floor(v * 100 + 0.5)) for v in (x, y, x + w, y + h)]
    if not (0 <= left < right <= 100 and 0 <= top < bottom <= 100):
        _fail("invalid_layout", "Panel collapses or exceeds the native integer-percent grid.")
    return (
        [left / 100, top / 100, (right - left) / 100, (bottom - top) / 100],
        [left, 100 - bottom, right - left, bottom - top],
    )


def curve_stack_layout(curve_ids, side="left", curve_fraction=0.46, gap=0.03, margin=0.04):
    """Return actual grid-quantized normalized and native integer rectangles."""
    ids = list(curve_ids)
    if not 1 <= len(ids) <= MAX_CURVES or len(set(ids)) != len(ids):
        _fail("invalid_layout", "Need 1..10 unique curve IDs.")
    for name in ids:
        _text(name, "curve_id")
    if side not in ("left", "right"):
        _fail("invalid_layout", "side must be left or right.")
    fraction, gap, margin = (
        _real(v, k) for k, v in (("curve_fraction", curve_fraction), ("gap", gap), ("margin", margin))
    )
    if not 0.1 <= fraction <= 0.8 or not 0 <= gap <= 0.1 or not 0 <= margin < 0.2:
        _fail("invalid_layout", "Layout margins, gap or split exceed supported bounds.")
    height = (1 - 2 * margin - (len(ids) - 1) * gap) / len(ids)
    width = 1 - 2 * margin - fraction - gap
    if height <= 0 or width <= 0:
        _fail("invalid_layout", "Panel dimensions must remain positive.")
    curve_x = margin if side == "left" else 1 - margin - fraction
    model_x = margin + fraction + gap if side == "left" else margin
    panels = []
    for i, name in enumerate(ids):
        rect, native = _percent_rect([curve_x, margin + i * (height + gap), fraction, height])
        panels.append({"id": name, "rect": rect, "native_percent": native})
    model_region, model_native = _percent_rect([model_x, margin, width, 1 - 2 * margin])
    return {
        "coordinate_system": "normalized_top_left",
        "panels": panels,
        "model_region": model_region,
        "model_native_percent": model_native,
        "quantization": "nearest_integer_percent_edges",
    }


def _extent(bounds, region, canvas_size):
    """Fit the full model bounds into a screen region with one physical scale."""
    if not isinstance(bounds, (list, tuple)) or len(bounds) != 4:
        _fail("missing_model_bounds", "model_bounds must be [xmin,ymin,xmax,ymax] from the current model.")
    x0, y0, x1, y1 = [_real(v, "model_bounds") for v in bounds]
    if x1 <= x0 or y1 <= y0:
        _fail("invalid_model_bounds", "Model bounds need positive area.")
    if not isinstance(canvas_size, (list, tuple)) or len(canvas_size) != 2:
        _fail("invalid_canvas", "canvas_size must be [width,height].")
    w, h = [_real(v, "canvas_size") for v in canvas_size]
    if w <= 0 or h <= 0:
        _fail("invalid_canvas", "Canvas dimensions must be positive.")
    rx, ry, rw, rh = region
    # Padding is internal to the reserved model region; no physical deformation.
    aspect = w / h
    full_h = max((y1 - y0) / rh, (x1 - x0) / (rw * aspect)) * 1.08
    full_w = full_h * aspect
    left = (x0 + x1) / 2 - (rx + rw / 2) * full_w
    top = (y0 + y1) / 2 + (ry + rh / 2) * full_h
    return [left, top - full_h, left + full_w, top]


def _panel_typography(requested_size, panel):
    """Cap whole-canvas native fonts against each chart's actual grid height.

    Live PFC2D evidence: size 16 on 28/29%-high panels made the full rotated
    Chinese y label plus automatic exponent span adjacent panels and clip at
    the canvas top. At most 0.30 * panel-height-percent halves that footprint
    for the measured triplet, reserving space for labels and the title. This
    is a conservative geometry cap, not a claim of native text measurement.
    """
    height = panel["native_percent"][3]
    cap = max(6, int(math.floor(height * 0.30)))
    effective = min(requested_size, cap)
    return {
        "requested_font_size": requested_size,
        "font_size_cap": cap,
        "title_size": effective,
        "axis_label_size": effective,
        "tick_label_size": max(1, int(math.floor(effective * 0.85 + 0.5))),
        "panel_height_percent": height,
        "basis": "live_triplet_rotated_label_and_exponent_clearance",
    }


def _samples(binding, key, stage, allow_empty=False):
    for field in ("history_name", "quantity", "component", "object"):
        _text(binding.get(field), f"bindings.{key}.{field}")
    _provenance(binding.get("source"), f"bindings.{key}.source")
    if binding.get("stage") != stage:
        _fail("stage_mismatch", "History binding belongs to another stage.", quantity=key)
    _unit(binding.get("unit"))
    if binding.get("sign") not in _SIGNS:
        _fail("missing_sign", "History needs an explicit sign convention.", quantity=key)
    samples = binding.get("samples")
    minimum = 0 if allow_empty else 1
    if not isinstance(samples, (list, tuple)) or not minimum <= len(samples) <= MAX_POINTS:
        _fail("empty_or_oversize_history", "History needs 1..50000 real samples.", quantity=key)
    rows = []
    for i, row in enumerate(samples):
        if not isinstance(row, (list, tuple)) or len(row) != 2:
            _fail("invalid_samples", "Each sample must be [step,value].", quantity=key, row=i)
        step, value = [_real(v, "samples") for v in row]
        if rows and step <= rows[-1][0]:
            _fail("invalid_sample_steps", "Sample steps must strictly increase.", quantity=key, row=i)
        rows.append((step, value))
    return rows


def _scale(source_unit, target_unit, source_sign, target_sign):
    src, dst = _unit(source_unit), _unit(target_unit)
    scales = {
        ("Pa", "MPa"): 1e-6,
        ("MPa", "Pa"): 1e6,
        ("1", "%"): 100.0,
        ("%", "1"): 0.01,
        ("m", "mm"): 1000.0,
        ("mm", "m"): 0.001,
        ("N", "kN"): 0.001,
        ("kN", "N"): 1000.0,
    }
    if src == dst:
        scale = 1.0
    elif (src, dst) in scales:
        scale = scales[(src, dst)]
    else:
        _fail("incompatible_units", "No supported numerical unit conversion.", source=src, target=dst)
    if target_sign not in _SIGNS or source_sign not in _SIGNS:
        _fail("missing_sign", "Source and target sign must be explicit.")
    if source_sign != target_sign:
        if {source_sign, target_sign} not in (
            {"tension_positive", "compression_positive"},
            {"global_y_positive", "global_y_negative"},
        ):
            _fail("incompatible_sign", "Sign conversion must stay within the same physical convention.")
        scale *= -1
    return scale


def _curve(curve, quantities, stage, registered=None):
    if not isinstance(curve, dict):
        _fail("invalid_request", "Each curve must be an object.")
    key = _text(curve.get("id"), "curve.id")
    x_key, y_key = _text(curve.get("x"), "curve.x"), _text(curve.get("y"), "curve.y")
    if y_key not in quantities or (x_key != "step" and x_key not in quantities):
        _fail("missing_quantity", "Requested history has no binding.", curve=key, x=x_key, y=y_key)
    mode = curve.get("mode", "history")
    y_binding = quantities[y_key]
    if not isinstance(y_binding, dict):
        _fail("invalid_binding", "Quantity binding must be an object.", quantity=y_key)
    if y_binding.get("sampling_kind", "history") != "history":
        _fail("snapshot_is_not_history", "A current scalar cannot be plotted as a history.", quantity=y_key)
    if registered is not None and y_binding.get("history_name") not in registered:
        _fail(
            "unverified_history_registration",
            "Requested initialized history was not observed in the engine registry.",
            quantity=y_key,
        )
    allow_y_empty = mode == "history" and registered is not None and y_binding.get("history_name") in registered
    y_rows = _samples(y_binding, y_key, stage, allow_y_empty)
    if x_key == "step":
        x_binding = {
            "history_name": "step",
            "quantity": "step",
            "component": "not_applicable",
            "unit": "step",
            "sign": "not_applicable",
            "source": "engine history step",
            "object": "model",
        }
        x_values = [r[0] for r in y_rows]
    else:
        x_binding = quantities[x_key]
        if not isinstance(x_binding, dict):
            _fail("invalid_binding", "Quantity binding must be an object.", quantity=x_key)
        if x_binding.get("sampling_kind", "history") != "history":
            _fail("snapshot_is_not_history", "A current scalar cannot be used as a history axis.", quantity=x_key)
        if registered is not None and x_binding.get("history_name") not in registered:
            _fail(
                "unverified_history_registration",
                "Requested initialized history was not observed in the engine registry.",
                quantity=x_key,
            )
        allow_x_empty = mode == "history" and registered is not None and x_binding.get("history_name") in registered
        x_rows = _samples(x_binding, x_key, stage, allow_x_empty)
        if len(x_rows) != len(y_rows) or any(a[0] != b[0] for a, b in zip(x_rows, y_rows)):
            _fail("sample_alignment", "This curve's x/y history sample steps differ.", curve=key)
        x_values = [r[1] for r in x_rows]
    y_values = [r[1] for r in y_rows]
    x_unit, y_unit = curve.get("x_unit", x_binding["unit"]), curve.get("y_unit", y_binding["unit"])
    x_sign = curve.get("x_sign", default_display_sign(x_key, x_binding))
    y_sign = curve.get("y_sign", default_display_sign(y_key, y_binding))
    ax = _scale(x_binding["unit"], x_unit, x_binding["sign"], x_sign)
    ay = _scale(y_binding["unit"], y_unit, y_binding["sign"], y_sign)
    if mode not in ("history", "table"):
        _fail("unsupported_curve_mode", "mode must be history or table.", curve=key)
    if mode == "history" and (ax not in (-1, 1) or ay not in (-1, 1)):
        _fail(
            "transform_requires_table_or_declared_history",
            "Native histories support a real sign reversal only; unit rescaling still requires a Table snapshot.",
            curve=key,
        )
    points = [[ax * x, ay * y] for x, y in zip(x_values, y_values)]
    if any(not math.isfinite(v) for pair in points for v in pair):
        _fail("invalid_number", "Numerical conversion overflowed.", curve=key)
    reordered = False
    if mode == "table" and len(points) > 1:
        deltas = [b[0] - a[0] for a, b in zip(points, points[1:])]
        if all(d < 0 for d in deltas):
            points.reverse()
            reordered = True
        elif not all(d > 0 for d in deltas):
            _fail(
                "table_x_order_unsupported",
                "Table requires strict monotone x; duplicates and loops need native histories.",
                curve=key,
            )
    label = _text(curve.get("label", y_binding["quantity"]), "curve.label")
    labels = {
        "axial_stress": "轴向应力",
        "axial_strain": "轴向应变",
        "bond_break_count": "累计断键次数",
        "step": "计算步",
    }
    x_label = labels.get(x_binding["quantity"], x_binding["quantity"])
    y_label = labels.get(y_binding["quantity"], y_binding["quantity"])
    axes = []
    for axis, binding, unit, sign, scale in (
        ("x", x_binding, x_unit, x_sign, ax),
        ("y", y_binding, y_unit, y_sign, ay),
    ):
        axes.append(
            {
                "axis": axis,
                "quantity": binding["quantity"],
                "component": binding["component"],
                "history_name": binding["history_name"],
                "object": binding["object"],
                "source": binding["source"],
                "source_unit": binding["unit"],
                "unit": unit,
                "source_sign": binding["sign"],
                "sign": sign,
                "scale": scale,
                "offset": 0.0,
                "formula": f"output = {_fmt(scale)} * raw",
            }
        )
    return {
        "id": key,
        "x": x_key,
        "y": y_key,
        "mode": mode,
        "label": label,
        "x_label": f"{x_label} ({x_unit})" if _unit(x_unit) not in ("1", "step", "count") else x_label,
        "y_label": f"{y_label} ({y_unit})" if _unit(y_unit) not in ("1", "step", "count") else y_label,
        "axes": axes,
        "points": points,
        "point_count": len(points),
        "reordered": reordered,
    }


def _assembly(context):
    assembly = context.get("assembly")
    if not isinstance(assembly, dict) or assembly.get("dimension") != "2d":
        _fail("invalid_assembly", "Need a selected 2D consumer assembly record.")
    source = context.get("source_plot", {})
    official = assembly.get("identity", {}).get("official_name")
    if not official or source.get("name") != official or source.get("available") is not True:
        _fail("missing_source_plot", "Reviewed official source Plot must be loaded and match the assembly.")
    _text(official, "source_plot.name")
    _provenance(source.get("source"), "source_plot.source")
    _provenance(context.get("assembly_source"), "assembly_source")
    if not assembly.get("camera"):
        _fail("invalid_assembly", "Official assembly camera is missing.")
    items = assembly.get("items", [])
    if not items or [i.get("identity", {}).get("index") for i in items] != list(range(1, len(items) + 1)):
        _fail("invalid_assembly", "Assembly item indices must be contiguous in stored order.")
    for item in items:
        family = item.get("mode")
        if family not in ("ball", "wall", "fracture", "history") or item.get("identity", {}).get("family") != family:
            _fail(
                "unsupported_assembly_family",
                "Only inherited ball/wall, fracture and history can be composed in this adapter.",
                family=family,
            )
        mapping = item.get("map", {})
        for field, identity in (("translate", 0), ("rotate", 0), ("scale", 1)):
            for axis, value in mapping.get(field, {}).items():
                if _real(value, "assembly.map") != identity:
                    _fail(
                        "unsupported_assembly_setting",
                        "Nonidentity maps need a reviewed model-region adapter.",
                        field=field,
                        axis=axis,
                    )
    return assembly, source


def _panel_specs(request):
    if not isinstance(request, dict):
        _fail("invalid_request", "Composition request must be an object.")
    if "panels" in request:
        if "curves" in request:
            _fail("ambiguous_composition", "Use panels or legacy curves, never both.")
        if request.get("schema_version") != 2:
            _fail("invalid_request", "panels require schema_version=2.")
        panels = request["panels"]
    else:
        curves = request.get("curves")
        if not isinstance(curves, list):
            _fail("invalid_request", "Composition needs curves or panels.")
        panels = [{"id": c.get("id"), "curves": [c]} for c in curves if isinstance(c, dict)]
        if len(panels) != len(curves):
            _fail("invalid_request", "Each curve must be an object.")
    if not isinstance(panels, list) or not 1 <= len(panels) <= MAX_CURVES:
        _fail("invalid_layout", "Need 1..10 panels.")
    panel_ids, curve_ids = set(), set()
    for panel in panels:
        if not isinstance(panel, dict) or set(panel) - {"id", "title", "curves", "snapshot_text", "axes"}:
            _fail("invalid_panel", "Unsupported panel fields.")
        key = _text(panel.get("id"), "panel.id")
        if key in panel_ids:
            _fail("invalid_panel", "Panel IDs must be unique.", panel=key)
        panel_ids.add(key)
        curves = panel.get("curves")
        if not isinstance(curves, list) or not 1 <= len(curves) <= 4:
            _fail("invalid_panel", "Each real chart panel needs 1..4 curves; empty frames are not scalar panels.")
        for curve in curves:
            if not isinstance(curve, dict):
                _fail("invalid_request", "Each curve must be an object.")
            cid = _text(curve.get("id"), "curve.id")
            if cid in curve_ids:
                _fail("invalid_panel", "Curve IDs must be unique across panels.", curve=cid)
            curve_ids.add(cid)
        snapshots = panel.get("snapshot_text", [])
        if not isinstance(snapshots, list) or len(snapshots) > 2:
            _fail("invalid_snapshot", "At most two scalar annotations fit a panel title.")
        for scalar in snapshots:
            if not isinstance(scalar, dict) or set(scalar) - {"quantity", "label", "unit", "sign"}:
                _fail("invalid_snapshot", "Unsupported scalar annotation fields.")
            _text(scalar.get("quantity"), "snapshot_text.quantity")
    return panels


def composition_requirements(request):
    """Collect a free spec's actual binding/resource needs without engine data."""
    panels = _panel_specs(request)
    curves = [copy.deepcopy(c) for p in panels for c in p["curves"]]
    history = sorted(
        {_text(c.get(axis), "curve." + axis) for c in curves for axis in ("x", "y") if c.get(axis) != "step"}
    )
    snapshots = sorted({s["quantity"] for p in panels for s in p.get("snapshot_text", [])})
    table_ids = [c["id"] for c in curves if c.get("mode", "history") == "table"]
    if any(c.get("mode", "history") not in ("history", "table") for c in curves):
        _fail("unsupported_curve_mode", "mode must be history or table.")
    return {
        "curves": curves,
        "quantity_ids": sorted(set(history) | set(snapshots)),
        "history_quantity_ids": history,
        "snapshot_quantity_ids": snapshots,
        "table_curve_ids": table_ids,
        "requires_table_write": bool(table_ids),
        "panel_count": len(panels),
        "curve_count": len(curves),
        "evidence_kind": "composition_with_current_snapshot"
        if snapshots
        else ("converted_history_snapshot" if table_ids else "raw_history_dynamic"),
        "applicable_phases": ["render"] if snapshots or table_ids else ["live", "render"],
    }


def _snapshot_text(spec, quantities, stage, cycle, panel_id):
    key = spec["quantity"]
    binding = quantities.get(key)
    if not isinstance(binding, dict):
        _fail("missing_quantity", "Snapshot quantity has no binding.", quantity=key)
    if binding.get("sampling_kind") != "snapshot":
        _fail("invalid_snapshot", "Scalar annotation requires a real current snapshot binding.", quantity=key)
    if binding.get("stage") != stage:
        _fail("stage_mismatch", "Snapshot belongs to another stage.", quantity=key)
    for field in ("quantity", "component", "object"):
        _text(binding.get(field), "snapshot." + field)
    _provenance(binding.get("source"), "snapshot.source")
    observed_cycle = binding.get("cycle")
    value = binding.get("value")
    rows = binding.get("samples")
    if rows is not None:
        if (
            not isinstance(rows, (list, tuple))
            or len(rows) != 1
            or not isinstance(rows[0], (list, tuple))
            or len(rows[0]) != 2
        ):
            _fail("invalid_snapshot", "A legacy snapshot contains exactly one real cycle/value pair.", quantity=key)
        if value is None:
            observed_cycle, value = rows[0]
        elif rows[0] != [observed_cycle, value] and tuple(rows[0]) != (observed_cycle, value):
            _fail("invalid_snapshot", "Snapshot scalar and legacy point disagree.", quantity=key)
    if _real(observed_cycle, "snapshot.cycle") != cycle:
        _fail("snapshot_cycle_mismatch", "Snapshot must belong to this exact model cycle.", quantity=key)
    value = _real(value, "snapshot.value")
    unit, sign = spec.get("unit", binding.get("unit")), spec.get("sign", binding.get("sign"))
    scale = _scale(binding.get("unit"), unit, binding.get("sign"), sign)
    displayed = _real(scale * value, "snapshot.converted_value")
    label = _text(spec.get("label", binding["quantity"]), "snapshot.label")
    text = "{}={:.6g} {} (cycle {:g})".format(label, displayed, "" if _unit(unit) == "1" else unit, cycle)
    return text, {
        "kind": "snapshot_text",
        "panel_id": panel_id,
        "quantity": key,
        "definition": binding["quantity"],
        "component": binding["component"],
        "object": binding["object"],
        "source": binding["source"],
        "stage": stage,
        "cycle": cycle,
        "raw_value": value,
        "value": displayed,
        "source_unit": binding["unit"],
        "unit": unit,
        "source_sign": binding["sign"],
        "sign": sign,
        "scale": scale,
        "offset": 0.0,
        "formula": f"output = {_fmt(scale)} * raw",
        "history_name": None,
        "evidence_kind": "current_cycle_snapshot",
        "text": text,
    }


def compile_composition(request, context):
    """Return commands/quantity_map/requirements; caller owns admission and execution.

    Required context: product=pfc2d, version=9.*, stage/run_id/cycle,
    assembly/source_plot/assembly_source, bindings, objects, model_bounds.
    bindings is quantity-key -> {history_name,quantity,component,unit,sign,
    stage,object,source,samples:[[step,value],...]}. source_plot is
    {name,source,available:true}; it must be restored from that reviewed PRJ.
    """
    if not isinstance(request, dict) or not isinstance(context, dict):
        _fail("invalid_request", "request and context must be objects.")
    if context.get("product") == "pfc3d":
        from .softbonded_plot import compile_composition as compile_softbonded
        return compile_softbonded(request, context)
    if context.get("product") != "pfc2d" or not re.match(r"^9(?:\.|$)", str(context.get("version", ""))):
        _fail("unsupported_product", "This model-region adapter supports only PFC2D 9.x.")
    for field in ("stage", "run_id"):
        _text(context.get(field), field)
    cycle = _real(context.get("cycle"), "cycle")
    stage = context["stage"]
    name = _text(request.get("plot_name"), "plot_name")
    if name in context.get("existing_plot_names", []):
        _fail("resource_conflict", "Target Plot already exists; compilation never deletes it.", name=name)
    assembly, source = _assembly(context)
    if name == source["name"]:
        _fail("resource_conflict", "Cannot overwrite the official source Plot.")
    panel_specs = _panel_specs(request)
    declared = composition_requirements(request)
    curves = declared["curves"]
    quantities = context.get("bindings", {})
    if not isinstance(quantities, dict):
        _fail("invalid_binding", "context.bindings must be a quantity mapping.")
    registered = None
    if context.get("phase") == "initialized":
        registered = context.get("registered_histories")
        if not isinstance(registered, list) or not registered:
            _fail(
                "unverified_history_registration",
                "Initialized raw-only compilation needs the actual engine history names.",
            )
        for history_name in registered:
            _text(history_name, "registered_histories")
        _provenance(context.get("history_registration_source"), "history_registration_source")
    compiled = [_curve(curve, quantities, stage, registered) for curve in curves]
    by_id = {c["id"]: c for c in compiled}
    if registered is not None and declared["snapshot_quantity_ids"]:
        _fail("snapshot_phase_unsupported", "Current snapshot annotations are render-only.")
    if context.get("phase") == "initialized" and any(c["mode"] != "history" for c in compiled):
        _fail("initialization_raw_only", "Initialized mode only builds live history bindings, not data tables.")
    layout_request = request.get("layout", {})
    if not isinstance(layout_request, dict) or set(layout_request) - {
        "kind",
        "side",
        "curve_fraction",
        "gap",
        "margin",
    }:
        _fail("invalid_layout", "Unsupported layout fields.")
    if layout_request.get("kind", "curve_stack") != "curve_stack":
        _fail("invalid_layout", "Only curve_stack is implemented.")
    layout = curve_stack_layout(
        [p["id"] for p in panel_specs],
        **{k: layout_request[k] for k in ("side", "curve_fraction", "gap", "margin") if k in layout_request},
    )
    canvas_size = request.get("canvas_size", [2400, 1600])
    extent = _extent(context.get("model_bounds"), layout["model_region"], canvas_size)
    style = request.get("style", {})
    unknown_style = set(style) - {"background", "font_family", "font_size", "line_width", "legend"}
    if unknown_style:
        _fail("unsupported_style", "Unsupported style fields.", fields=sorted(unknown_style))
    font = _text(style.get("font_family", "Microsoft YaHei"), "font_family")
    size, width = _real(style.get("font_size", 16), "font_size"), _real(style.get("line_width", 2), "line_width")
    if not 6 <= size <= 80 or not 0.1 <= width <= 10 or style.get("background", "white") != "white":
        _fail("unsupported_style", "Font/line size out of range or unsupported background.")
    if style.get("legend", "per_curve") != "per_curve":
        _fail("unsupported_style", "Only per_curve captions are implemented.")
    size = int(math.floor(size + 0.5))
    model_request = request.get("model", {})
    if not isinstance(model_request, dict) or set(model_request) - {"items"}:
        _fail("unsupported_model_layout", "Use curve_stack layout; custom model regions are not implemented.")
    wanted = model_request.get("items", ["ball", "fracture"])
    if not isinstance(wanted, list) or not wanted or len(set(wanted)) != len(wanted):
        _fail("unsupported_model_layout", "model.items must be unique native family names.")
    if any(f not in ("ball", "wall", "fracture") for f in wanted):
        _fail("unsupported_model_layout", "Only inherited ball/wall and fracture model layers are supported.")
    commands = [
        "plot '{}' copy '{}'".format(source["name"], name),
        f"plot '{name}' background 'white'",
        f"plot '{name}' legend active false",
    ]
    inherited = copy.deepcopy(assembly["items"])
    removed = []
    removed_model = []
    # Delete only inherited charts on the NEW clone, in descending source order.
    for item in reversed(inherited):
        if item["mode"] == "history" or item["mode"] not in wanted:
            index = item["identity"]["index"]
            commands.append(f"plot '{name}' item delete {index}")
            (removed if item["mode"] == "history" else removed_model).append(index)
    kept = [item for item in inherited if item["mode"] != "history" and item["mode"] in wanted]
    families = [item["mode"] for item in kept]
    objects = context.get("objects", {})
    for family in wanted:
        obj = objects.get(family, {})
        if obj.get("available") is not True or obj.get("stage") != stage:
            _fail("missing_object", "Object system is unavailable at this stage (zero count is legal).", family=family)
        _provenance(obj.get("source"), f"objects.{family}.source")
        if family not in families:
            if family != "fracture":
                _fail("unsupported_assembly_family", "Ball/wall geometry must be inherited from the selected assembly.")
            commands.append(f"plot '{name}' item create fracture color-by text-attribute 'dfn name'")
            families.append(family)
    count = len(families)
    for i in range(1, count + 1):
        commands.append(f"plot '{name}' item modify {i} legend active off")
    # PFC2D native evidence uses current-plot syntax (native_fig05_cn.p2dat:16).
    # The named variant was rejected in the measured Rock Testing recipe.
    commands.append(f"plot '{name}' current")
    commands.append("plot view extent ({},{}) ({},{})".format(*[_fmt(v) for v in extent]))
    tables = []
    quantity_map = []
    curve_bindings = []
    snapshot_values = []
    for i, (spec, panel) in enumerate(zip(panel_specs, layout["panels"]), count + 1):
        group = [by_id[c["id"]] for c in spec["curves"]]
        curve = group[0]
        if len(group) > 1:
            if any(c["mode"] != "history" for c in group):
                _fail(
                    "unsupported_panel_series",
                    "Multiple series currently require native raw histories.",
                    panel=spec["id"],
                )
            for other in group[1:]:
                if (
                    other["x"],
                    _unit(other["axes"][0]["unit"]),
                    other["axes"][0]["sign"],
                    _unit(other["axes"][1]["unit"]),
                    other["axes"][1]["sign"],
                ) != (
                    curve["x"],
                    _unit(curve["axes"][0]["unit"]),
                    curve["axes"][0]["sign"],
                    _unit(curve["axes"][1]["unit"]),
                    curve["axes"][1]["sign"],
                ):
                    _fail(
                        "incompatible_panel_axes",
                        "A panel needs shared x and compatible y units/signs.",
                        panel=spec["id"],
                    )
            names = [c["axes"][1]["history_name"] for c in group]
            if len(set(names)) != len(names):
                _fail("duplicate_panel_history", "One history cannot masquerade as multiple series.", panel=spec["id"])
        colors = MULTI_HISTORY_COLORS[: len(group)]
        axes = spec.get("axes", {})
        if not isinstance(axes, dict) or set(axes) - {"x_label", "y_label"}:
            _fail("invalid_panel", "Panel axes accepts x_label and y_label only.")
        if len(group) > 1 and "y_label" not in axes:
            _fail("missing_panel_axis_label", "Declare the common physical y-axis label for a multi-series panel.")
        title = _text(spec.get("title", curve["label"]), "panel.title")
        if len(group) > 1:
            title += " | " + " / ".join(c["label"] + "(" + color + ")" for c, color in zip(group, colors))
        for scalar in spec.get("snapshot_text", []):
            text, mapping = _snapshot_text(scalar, quantities, stage, cycle, spec["id"])
            title += " | " + text
            snapshot_values.append(mapping)
        _text(title, "panel.title")
        if curve["mode"] == "history":
            y_history = curve["axes"][1]["history_name"]
            if len(group) == 1:
                cmd = "plot '{}' item create chart-history history '{}' reversed-x {} reversed-y {} alias '{}' style-line width {:g}".format(
                    name, y_history, "on" if curve["axes"][0]["scale"] < 0 else "off", "on" if curve["axes"][1]["scale"] < 0 else "off", curve["label"], width
                )
            else:
                # Repeated history sections then one shared Vs: native_fig02_official.p2dat:17-24.
                cmd = f"plot '{name}' item create chart-history " + " ".join(
                    "history '{}' reversed-x {} reversed-y {} alias '{}' style-line width {:g} color '{}'".format(
                        c["axes"][1]["history_name"], "on" if c["axes"][0]["scale"] < 0 else "off", "on" if c["axes"][1]["scale"] < 0 else "off", c["label"], width, color
                    )
                    for c, color in zip(group, colors)
                )
            if curve["x"] != "step":
                cmd += " vs '{}'".format(curve["axes"][0]["history_name"])
            commands.append(cmd)
        else:
            table = _text("{}_{}".format(name, curve["id"]), "table_name")
            if table in context.get("existing_table_names", []):
                _fail("resource_conflict", "Table already exists; refusing to modify it.", name=table)
            tables.append(table)
            for start in range(0, len(curve["points"]), 200):
                pts = " ".join(f"({_fmt(x)},{_fmt(y)})" for x, y in curve["points"][start : start + 200])
                commands.append(f"table '{table}' add {pts}")
            commands.append(f"plot '{name}' item create chart-table table '{table}'")
        prefix = f"plot '{name}' item modify {i}"
        x, y, w, h = panel["native_percent"]
        typography = _panel_typography(size, panel)
        if spec.get("snapshot_text") or len(group) > 1:
            columns = sum(2 if ord(char) > 127 else 1 for char in title)
            title_cap = int(math.floor(w * 12 / max(1, columns)))
            if title_cap < 6:
                _fail(
                    "snapshot_text_overflow",
                    "Panel title is too long; shorten the title or split annotations across panels.",
                    panel=spec["id"],
                )
            typography["title_size"] = min(typography["title_size"], title_cap)
            typography["title_column_count"] = columns
            typography["title_width_cap"] = title_cap
        panel["typography"] = typography
        panel["title"] = title
        panel["curve_ids"] = [c["id"] for c in group]
        panel_size, mark_size = typography["axis_label_size"], typography["tick_label_size"]
        # Candidate: native percentage positions use lower-left y. Live QA must
        # confirm both the origin and whether percentages exclude legend space.
        commands.append(f"{prefix} chart position {x} {y} size {w} {h}")
        axis_labels = {"x_label": curve["x_label"], "y_label": curve["y_label"]}
        for axis_index, axis in enumerate(("x", "y")):
            field = axis + "_label"
            if field in axes:
                unit = curve["axes"][axis_index]["unit"]
                label = _text(axes[field], field)
                axis_labels[field] = label if _unit(unit) in ("1", "step", "count") else label + " (" + unit + ")"
        commands.append("{} axis-x label '{}'".format(prefix, _text(axis_labels["x_label"], "x_label")))
        commands.append("{} axis-y label '{}'".format(prefix, _text(axis_labels["y_label"], "y_label")))
        commands.append(
            "{} title active true text '{}' size {} family '{}'".format(prefix, title, typography["title_size"], font)
        )
        commands.append(f"{prefix} labels active true size {panel_size} family '{font}'")
        commands.append(f"{prefix} marks active true size {mark_size} family '{font}'")
        commands.append(f"{prefix} legend active off")
        # Measured in IT-20 native exports: modifying an item with "history NAME"
        # appends a new series, rather than selecting an existing one. Set every
        # series' alias/style once in its original item-create declaration.
        for curve, color in zip(group, colors):
            quantity_map.append(
                {
                    "curve_id": curve["id"],
                    "panel_id": spec["id"],
                    "axes": curve["axes"],
                    "cycle": cycle,
                    "point_count": curve["point_count"],
                    "mode": curve["mode"],
                    "data_status": "sampled" if curve["point_count"] else "registered_no_samples",
                    "sample_order": "reversed_for_monotone_table" if curve["reordered"] else "source_order",
                }
            )
            curve_bindings.append(
                {
                    "id": curve["id"],
                    "panel_id": spec["id"],
                    "color": color if len(group) > 1 else None,
                    "item_index": i,
                    "x": curve["x"],
                    "y": curve["y"],
                    "mode": curve["mode"],
                    "points": curve["points"] if curve["mode"] == "table" else None,
                }
            )
    return {
        "schema_version": 1,
        "commands": commands,
        "quantity_map": quantity_map + snapshot_values,
        "snapshot_values": snapshot_values,
        "curve_bindings": curve_bindings,
        "plot_name": name,
        "product": context["product"],
        "stage": stage,
        "run_id": context["run_id"],
        "cycle": cycle,
        "layout": layout,
        "view_extent": extent,
        "canvas_size": list(canvas_size),
        "resources": {"creates_plots": [name], "creates_tables": tables},
        "source_consumption": {
            "assembly_source": context["assembly_source"],
            "source_plot": copy.deepcopy(source),
            "inherited_items": kept,
            "removed_chart_source_indices": removed,
            "removed_model_source_indices": removed_model,
            "original_camera": copy.deepcopy(assembly["camera"]),
            "camera_override": "equal_scale_extent_to_reserved_model_region",
            "added_families": [f for f in families if f not in [x["mode"] for x in kept]],
        },
        "requirements": {
            "admission": "reviewed_module_runtime",
            "source_plot_loaded": source["name"],
            "native_layout_probe": True,
            "current_model_and_samples_required": True,
            "plot_only": not bool(tables),
            "table_write_capability": bool(tables),
            "snapshot_cycle": cycle if tables or snapshot_values else None,
            "snapshot_quantity_ids": declared["snapshot_quantity_ids"],
            "declared_composition": declared,
            "dynamic_raw_histories": any(c["mode"] == "history" for c in compiled),
            "initialization_only": context.get("phase") == "initialized",
            "valid_result_figure": all(c["point_count"] > 0 for c in compiled),
        },
        "evidence": {
            "compiler": "compiled",
            "loaded": "unverified",
            "engine": "unverified",
            "adapter": "pfc2d9_chart_percent_lower_left_candidate",
            "not_claimed": ["3d", "velocity", "ten_panel_visual_acceptance"],
        },
    }


# One contract; this alias does not translate fields or create a second compiler.
compile_plot = compile_composition
