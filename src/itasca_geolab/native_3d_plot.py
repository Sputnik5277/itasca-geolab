"""Native 3D panels: region layout is independent of selected quantities."""

from .native_plot_layout import LEGACY_LAYOUT, fixed_x_range, panel_regions
from .plot_composition import (
    PlotCompositionError,
    _curve,
    _panel_specs,
    _text,
    _fmt,
    composition_requirements,
)
from .plot_style_contract import MULTI_HISTORY_COLORS, display_quantity_label

DEFAULT_LAYOUT = LEGACY_LAYOUT
DEFAULT_STYLE = {
    "background": "source",
    "font_family": "Microsoft YaHei",
    "font_size": 12,
    "line_width": 2,
    "legend": "source_system_only",
}


def _reject(message):
    raise PlotCompositionError("unsupported_softbonded_plot", message)


def quantity_label(key, binding):
    direction = binding["component"][0].upper()
    quantity = "正应力" if ".stress." in key else "应变"
    unit = "Pa，" if binding["unit"] == "Pa" else ""
    return direction + "向" + quantity + "（" + unit + "压正拉负）"


def compile_composition(request, context, *, profile="softbonded"):
    rock = profile == "rocktesting_3d_pb_ucs"
    pb_probe = profile == "pb_event_probe_3d"
    if profile not in {"softbonded", "rocktesting_3d_pb_ucs", "pb_event_probe_3d"}:
        _reject("Unknown reviewed native 3D source profile")
    assembly, source = context.get("assembly", {}), context.get("source_plot", {})
    if (
        context.get("product") != "pfc3d"
        or context.get("dimension") != "3d"
        or not str(context.get("version", "")).startswith("9.")
        or assembly.get("dimension") != "3d"
        or source.get("name") != "system"
        or source.get("available") is not True
        or not assembly.get("camera")
        or not assembly.get("source_item_count")
    ):
        _reject("Need the reviewed native 3D system and its original camera")
    if (
        set(request) - {"schema_version", "plot_name", "model", "layout", "style", "panels", "canvas_size"}
        or request.get("schema_version") != 2
        or not isinstance(request.get("model"), dict)
        or request["model"].get("items") != ["native_system"]
        or set(request["model"]) - {"items", "presentation"}
    ):
        _reject("Keep the native source system and supported composition fields")
    from .native_plot_verification import presentation_request
    presentation = presentation_request(request, context)
    canvas = request.get("canvas_size", [2400, 1600])
    if (not isinstance(canvas, list) or len(canvas) != 2
            or any(type(v) is not int or not 320 <= v <= 16384 for v in canvas)):
        _reject("canvas_size needs integer width and height in 320..16384")
    style = request.get("style")
    if (not isinstance(style, dict) or set(style) != set(DEFAULT_STYLE)
            or style.get("background") != "source" or style.get("legend") != "source_system_only"
            or type(style.get("font_size")) is not int or not 1 <= style["font_size"] <= 72
            or type(style.get("line_width")) is not int or not 1 <= style["line_width"] <= 10):
        _reject("Use source style with font_size 1..72 and line_width 1..10")
    family = _text(style.get("font_family"), "style.font_family")
    panels = _panel_specs(request)
    regions = panel_regions(request.get("layout"), [p["id"] for p in panels])
    legacy = request["layout"] == LEGACY_LAYOUT
    name = _text(request.get("plot_name"), "plot_name")
    commands = [f"plot 'system' copy '{name}'", f"plot '{name}' current"]
    allowed = ({"axial_stress", "axial_strain", "bond_break_count"} if rock else
               {"softbonded." + kind + "." + axis for kind in ("stress", "strain") for axis in ("xx", "yy", "zz")})
    if pb_probe:
        from .pb_event_provider import KEYS
        allowed = set(KEYS) | {"step"}
        if context.get("native_source_profile") != profile or assembly["source_item_count"] != 2 or legacy:
            _reject("Need the authenticated two-item PB fixture source and native bands")
    if rock:
        if context.get("native_source_profile") != profile or assembly["source_item_count"] != 3:
            _reject("Need the authenticated Rock Testing three-item profile")
        if legacy:
            _reject("Rock Testing requires its reviewed two-panel band composition")
        commands.append(f"plot '{name}' item delete 1")
    if rock:
        from .pb_event_provider import KEYS
        allowed.update(KEYS)
    allowed.add("step")
    quantities, rendered = context["bindings"], []
    differences = []
    if not legacy:
        from .native_plot_verification import validated_source_model

        signature = validated_source_model(context)
        kinds = assembly.get("native_item_kinds", [])
        if pb_probe and [item[0] for item in signature["items"]] != ["ball", "axes"]:
            _reject("PB fixture must preserve exactly ball and Axes native source items")
        if rock:
            if [item[0] for item in signature["items"]] != ["ball", "fracture"]:
                _reject("Need the original ball/fracture source without Axes")
        else:
            axes = [i + 1 for i, k in enumerate(kinds) if "Axes" in k.get("payload_keys", [])]
            if len(axes) != 1:
                _reject("Need the source Axes HUD item to keep it outside the bottom chart band")
            item = signature["items"][axes[0] - 1]
            if (
                item[0] != "axes"
                or item.count("screen") != 1
                or item[item.index("screen") + 1 : item.index("screen") + 3] != ["10", "10"]
            ):
                _reject("Source Axes screen must be the reviewed 10 10 before moving its HUD")
            commands.append(f"plot '{name}' item modify {axes[0]} screen 10 40")
            differences = [{"item_index": axes[0], "attribute": "axes.screen", "from": [10, 10], "to": [10, 40]}]
    if presentation:
        if "center_model_x" in presentation:
            from .native_plot_verification import apply_presentation_signature
            view = apply_presentation_signature(signature, presentation)["view"]
            commands.append(f"plot '{name}' view center " + view[view.index("center")+1] + " eye " + view[view.index("eye")+1])
        if "ball_transparency" in presentation:
            commands.append(f"plot '{name}' item modify 1 transparency {presentation['ball_transparency']}")
        if "fracture_color" in presentation:
            color = presentation["fracture_color"].lower()
            named = " ".join(f"label '{label}' active on color '{color}'" for label in ("crack_tension", "crack_shear", "crack"))
            commands.append(f"plot '{name}' item modify 2 color-options named colors global off clear " + named)
        if presentation.get("align_fractures"):
            ball = next(item for item in signature["items"] if item[0] == "ball")
            start = ball.index("map")
            commands.append(f"plot '{name}' item modify 2 " + " ".join(ball[start:start+9]))
        if "wall_transparency" in presentation:
            commands.append(f"plot '{name}' item create wall transparency {presentation['wall_transparency']}")
        differences.append({"declaration": "model.presentation", "requested": presentation})
    all_curves, tables = [], []
    shared_range = request["layout"].get("shared_x_range")
    shared_axis = None
    for index, (panel, region) in enumerate(zip(panels, regions), int(assembly["source_item_count"]) + (0 if rock else 1) + (1 if "wall_transparency" in presentation else 0)):
        if panel.get("snapshot_text") or (legacy and "title" in panel):
            _reject("Snapshot annotations and legacy inset titles are not supported")
        curves = []
        for spec in panel["curves"]:
            if (
                set(spec) - {"id", "x", "y", "mode", "label", "x_unit", "y_unit", "x_sign", "y_sign"}
                or spec.get("x") not in allowed
                or spec.get("y") not in allowed
                or spec.get("mode", "history") not in {"history", "table"}
            ):
                _reject("Use actual registered histories from the selected native source profile")
            for key in (spec["x"], spec["y"]):
                if key == "step":
                    continue
                binding = quantities.get(key, {})
                if (binding.get("registered") is False
                        or binding.get("source_details", {}).get("registration_name", binding.get("history_name")) != binding.get("history_name")):
                    _reject("Requested quantity is not its source-registered history")
            curves.append(_curve(spec, quantities, context["stage"]))
        all_curves.extend(curves)
        first = curves[0]
        if shared_range is not None:
            signature = (first["x"], first["axes"][0]["unit"], first["axes"][0]["sign"])
            if shared_axis is not None and signature != shared_axis:
                _reject("A shared X range requires the same X quantity, unit and sign across panels")
            shared_axis = signature
        if len(curves) > 1 and any(c["mode"] != "history" for c in curves):
            _reject("Converted Table snapshots require one curve per panel")
        for other in curves[1:]:
            if (
                other["x"],
                other["axes"][0]["unit"],
                other["axes"][0]["sign"],
                other["axes"][1]["unit"],
                other["axes"][1]["sign"],
            ) != (
                first["x"],
                first["axes"][0]["unit"],
                first["axes"][0]["sign"],
                first["axes"][1]["unit"],
                first["axes"][1]["sign"],
            ):
                _reject("Panel series require one shared X and compatible Y physical units/signs")
        names = [c["axes"][1]["history_name"] for c in curves]
        if len(set(names)) != len(names):
            _reject("One history cannot masquerade as multiple series")
        segments = []
        for i, curve in enumerate(curves):
            label = _text(
                panel["curves"][i].get("label", display_quantity_label(curve["y"], quantities[curve["y"]], curve["axes"][1]["unit"])), "curve.label"
            )
            color = MULTI_HISTORY_COLORS[i] if len(curves) > 1 else "blue"
            segments.append(
                f"history '{curve['axes'][1]['history_name']}' reversed-x {'on' if curve['axes'][0]['scale'] < 0 else 'off'} "
                f"reversed-y {'on' if curve['axes'][1]['scale'] < 0 else 'off'} alias '{label}' style-line width {style['line_width']} color '{color}'"
            )
        if first["mode"] == "table":
            table = _text(name + "_" + first["id"], "table_name")
            if table in context.get("existing_table_names", []):
                _reject("Refusing to overwrite an existing Table snapshot")
            tables.append(table)
            # Use the converted paired X/Y points. Copying only Y history
            # would silently replace a strain axis with step and hardcode units.
            for start in range(0, len(first["points"]), 200):
                points = " ".join(f"({_fmt(x)},{_fmt(y)})" for x, y in first["points"][start:start+200])
                commands.append(f"table '{table}' add {points}")
            commands.append(f"plot '{name}' item create chart-table table '{table}'")
        else:
            command = f"plot '{name}' item create chart-history " + " ".join(segments)
            if first["x"] != "step":
                command += f" vs '{first['axes'][0]['history_name']}'"
            commands.append(command)
        prefix = f"plot '{name}' item modify {index}"
        axes = panel.get("axes", {})
        if not isinstance(axes, dict) or set(axes) - {"x_label", "y_label", "x_range"}:
            _reject("Panel axes accepts x_label, y_label and x_range")
        x_range = fixed_x_range(axes["x_range"]) if "x_range" in axes else shared_range
        if shared_range is not None and x_range != shared_range:
            _reject("Panel x_range differs from the shared display-coordinate range")
        xlabel = _text(axes.get("x_label", display_quantity_label(first["x"], quantities.get(first["x"], {"quantity": "step"}), first["axes"][0]["unit"])), "axis.x")
        ylabel = _text(
            axes.get(
                "y_label",
                display_quantity_label(first["y"], quantities[first["y"]], first["axes"][1]["unit"])
                if len(curves) == 1
                else ("本窗口断键次数" if pb_probe or all(c["y"].startswith("pb_bond_break_") for c in curves) else "正应力（" + first["axes"][1]["unit"] + "）" if first["axes"][1]["unit"] in {"Pa", "MPa"} else "应变"),
            ),
            "axis.y",
        )
        x, y, w, h = region["native_percent"]
        typo = {"axis_label_size": style["font_size"], "tick_label_size": max(1, int(style["font_size"] * 11 / 12 + .5)),
                "title_size": max(1, style["font_size"] - 2)}
        commands.extend(
            [
                f"{prefix} chart position {x} {y} size {w} {h}",
                f"{prefix} axis-x label '{xlabel}'",
                f"{prefix} axis-y label '{ylabel}'",
                f"{prefix} labels active true size {typo['axis_label_size']} family '{family}'",
                f"{prefix} marks active true size {typo['tick_label_size']} family '{family}'",
                f"{prefix} legend active {'on' if len(curves) > 1 else 'off'}",
            ]
        )
        if x_range is not None:
            commands.append(f"{prefix} axis-x minimum {_fmt(x_range[0])} maximum {_fmt(x_range[1])}")
        if len(curves) > 1:
            commands.append(
                f"{prefix} legend series active true size {typo['axis_label_size']} family '{family}' vs active false"
            )
        if not legacy:
            title = _text(panel.get("title", " / ".join(c["label"] for c in curves)), "panel.title")
            commands.append(
                f"{prefix} title active true text '{title}' size {typo['title_size']} family '{family}' style normal"
            )
        rendered.append(
            {
                **region,
                "item_index": index,
                "curve_ids": [c["id"] for c in curves],
                "x_label": xlabel,
                "y_label": ylabel,
                "x_range": x_range,
                "typography": typo,
            }
        )
    return {
        "commands": commands,
        "quantity_map": {c["id"]: {"mode": c["mode"], "axes": c["axes"], "point_count": c["point_count"],
                "native_sign_only": c["mode"] == "history", "source_sampling_unchanged": True} for c in all_curves},
        "resources": {"creates_tables": tables, "creates_plots": [name]},
        "snapshot_values": [],
        "requirements": composition_requirements(request),
        "adapter": "pfc3d9_source_system_free_panels_v2",
        "source_camera": assembly["camera"],
        "canvas_size": list(canvas),
        "layout_support": {
            "chart_slots": "native_integer_percent_overlay",
            "model_viewport": "source_projection_preserved_not_isolated_or_relocated",
            "model_protection_rect": request["layout"].get("model_protection_rect", [0, .25, 1, .5]),
            "inset_explicitly_allowed": request["layout"].get("allow_inset", False),
            "preset": request["layout"].get("preset"),
        },
        "model_transform": "declared_display_presentation_preserves_source_geometry" if presentation else "unchanged_native_xyz_camera_and_geometry_maps",
        "chart_item_index": rendered[0]["item_index"],
        "panels": rendered,
        "allowed_source_differences": differences,
        "requested_chart_rect_percent": rendered[0]["allocated_percent"],
        "native_chart_rect_percent": rendered[0]["native_percent"],
        "axis_exponent_top_clearance_percent": rendered[0]["allocated_percent"][3] - rendered[0]["native_percent"][3],
    }
