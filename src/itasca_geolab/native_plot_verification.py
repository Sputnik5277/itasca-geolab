"""Independently inspect PFC2D 9 native chart-history exports.

Pure functions: no I/O, engine, compiler, compiled commands or quantity_map.
Passing means the supported chart structure matches the request and bindings;
it says nothing about artifact/task identity, numerical data or GUI visibility.
"""

import math
import re
import shlex

from .plot_style_contract import MULTI_HISTORY_COLORS, default_display_sign, display_quantity_label


class _UnsupportedError(ValueError):
    pass


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Required nonempty text is missing")
    return value


def _supported(context):
    return context.get("product") in {"pfc2d", "pfc3d"} and bool(re.match(r"^9(?:\.|$)", str(context.get("version", ""))))


def build_expected_native_plot(request, context):
    """Derive chart expectations only from immutable request/source bindings.

    Invalid or unsupported evidence returns unknown, never an invented expectation.
    History sample values are deliberately not consumed or copied.
    """
    try:
        if not isinstance(request, dict) or not isinstance(context, dict):
            raise ValueError("request/context must be objects")
        if not _supported(context):
            raise _UnsupportedError("Only PFC 9.x supported raw chart exports are covered")
        if context.get("product") == "pfc3d" and context.get("dimension") != "3d":
            raise _UnsupportedError("PFC3D requires an explicit 3D source context")
        stage = _text(context.get("stage"))
        bindings = context.get("bindings")
        if not isinstance(bindings, dict):
            raise ValueError("Source-bound context.bindings is required")
        if "panels" in request:
            if request.get("schema_version") != 2 or "curves" in request:
                raise ValueError("Ambiguous or unsupported panel schema")
            panels = request["panels"]
        else:
            curves = request.get("curves")
            if not isinstance(curves, list):
                raise ValueError("Request needs panels or legacy curves")
            panels = [{"id": c.get("id"), "curves": [c]} for c in curves]
        if not isinstance(panels, list) or not 1 <= len(panels) <= 10:
            raise ValueError("Request needs 1..10 panels")

        def binding(key):
            b = bindings.get(key)
            if not isinstance(b, dict) or b.get("stage") != stage:
                raise ValueError("Missing or wrong-stage binding: " + str(key))
            if b.get("sampling_kind", "history") != "history" or b.get("registered") is False:
                raise ValueError("Binding is not a registered history: " + str(key))
            for field in ("history_name", "quantity", "component", "object", "source", "unit", "sign"):
                _text(b.get(field))
            source = b.get("source_details", {})
            if source.get("registration_name", b["history_name"]) != b["history_name"]:
                raise ValueError("Source registration differs from binding history: " + str(key))
            return b

        charts, ids, pids, unsupported = [], set(), set(), []
        layout = request.get("layout", {})
        shared_range = layout.get("shared_x_range")
        shared_axis = None
        if shared_range is not None:
            from .native_plot_layout import fixed_x_range
            shared_range = fixed_x_range(shared_range)
        for panel in panels:
            pid = _text(panel.get("id"))
            if pid in pids:
                raise ValueError("Duplicate panel ID")
            pids.add(pid)
            group = panel.get("curves")
            if not isinstance(group, list) or not 1 <= len(group) <= 4:
                raise ValueError("Each panel needs 1..4 curves")
            chart = {"panel_id": pid, "kind": "chart-history", "series": [], "vs": None}
            axes = panel.get("axes", {})
            if not isinstance(axes, dict):
                raise ValueError("Panel axes must be an object")
            if "x_range" in axes or shared_range is not None:
                from .native_plot_layout import fixed_x_range
                chart["x_range"] = fixed_x_range(axes.get("x_range", shared_range))
                if shared_range is not None and chart["x_range"] != shared_range:
                    raise ValueError("Panel and shared X ranges differ")
            panel_axis = None
            panel_y = None
            for index, curve in enumerate(group):
                cid = _text(curve.get("id"))
                if cid in ids:
                    raise ValueError("Duplicate curve ID")
                ids.add(cid)
                mode = curve.get("mode", "history")
                if mode == "table":
                    binding(curve.get("y"))
                    if curve.get("x") != "step":
                        binding(curve.get("x"))
                    if len(group) != 1:
                        unsupported.append("Converted Tables require a single curve per panel")
                        chart["kind"] = "unsupported"
                        continue
                    chart["kind"] = "chart-table"
                    table_name = _text(request.get("plot_name")) + "_" + cid
                    chart["series"].append({"table": table_name, "reversed_x": "off", "reversed_y": "off", "swap": "off"})
                    continue
                if mode != "history":
                    unsupported.append("curve mode: " + str(mode))
                    chart["kind"] = "unsupported"
                    continue
                y = binding(curve.get("y"))
                xkey = _text(curve.get("x"))
                x = None if xkey == "step" else binding(xkey)
                vs = "step" if x is None else x["history_name"]
                x_semantics = (xkey, x["unit"] if x else "step",
                               curve.get("x_sign", default_display_sign(xkey, x)) if x else "not_applicable")
                y_semantics = (curve.get("y_unit", y["unit"]), curve.get("y_sign", default_display_sign(curve["y"], y)))
                if panel_axis is not None and (panel_axis != x_semantics or panel_y != y_semantics):
                    raise ValueError("Panel histories require matching X quantity and Y units/signs")
                panel_axis, panel_y = x_semantics, y_semantics
                if shared_range is not None:
                    if shared_axis is not None and x_semantics != shared_axis:
                        raise ValueError("Shared X range requires identical X quantity, units and signs")
                    shared_axis = x_semantics
                if chart["vs"] is not None and chart["vs"] != vs:
                    raise ValueError("Panel has inconsistent shared Vs")
                chart["vs"] = vs
                reversals = {"x": "off", "y": "off"}
                for axis, b in (("x", x), ("y", y)):
                    if b:
                        if curve.get(axis + "_unit", b["unit"]) != b["unit"]:
                            raise _UnsupportedError("Native history unit rescaling is not covered")
                        target_sign = curve.get(axis + "_sign", default_display_sign(curve[axis], b))
                        if target_sign != b["sign"]:
                            if {target_sign, b["sign"]} not in ({"tension_positive", "compression_positive"}, {"global_y_positive", "global_y_negative"}):
                                raise _UnsupportedError("Unsupported native history sign convention")
                            reversals[axis] = "on"
                if "color" in curve:
                    raise _UnsupportedError("Curve color is not a supported request field")
                chart["series"].append(
                    {
                        "curve_id": cid,
                        "history": y["history_name"],
                        "alias": _text(curve.get("label", display_quantity_label(curve["y"], y, y["unit"])
                                                 if context.get("product") == "pfc3d" else y["quantity"])),
                        "color": MULTI_HISTORY_COLORS[index] if len(group) > 1 else None,
                        "reversed_x": reversals["x"],
                        "reversed_y": reversals["y"],
                        "source": y["source"],
                        "quantity": curve["y"],
                    }
                )
            names = [s.get("history", s.get("table")) for s in chart["series"]]
            if len(names) != len(set(names)):
                raise ValueError("Duplicate panel history in request")
            charts.append(chart)
        result = {"status": "ready", "charts": charts, "unsupported": unsupported}
        if request.get("layout", {}).get("kind") in {"native_3d_bands", "native_3d_slots"}:
            from .native_plot_layout import panel_regions
            regions = panel_regions(request["layout"], [p["id"] for p in panels])
            for chart, region in zip(charts, regions):
                chart["native_percent"] = region["native_percent"]
                chart["legend_active"] = "on" if len(chart["series"]) > 1 else "off"
            signature = validated_source_model(context)
            if context.get("native_source_profile") == "pb_event_probe_3d" and (
                context["assembly"]["source_item_count"] != 2 or [item[0] for item in signature["items"]] != ["ball", "axes"]
            ):
                raise ValueError("Need authenticated PB fixture ball/Axes source")
            if context.get("native_source_profile") == "rocktesting_3d_pb_ucs":
                if (context["assembly"]["source_item_count"] != 3
                        or [item[0] for item in signature["items"]] != ["ball", "fracture"]):
                    raise ValueError("Need authenticated Rock Testing ball/fracture source without Axes")
            else:
                if len(signature["items"]) != context["assembly"]["source_item_count"]:
                    raise ValueError("Source native model item count differs")
                axes = [item for item in signature["items"] if item[0] == "axes"]
                if len(axes) != 1 or axes[0].count("screen") != 1:
                    raise ValueError("Need the unique native source Axes screen")
                pos = axes[0].index("screen")
                if axes[0][pos+1:pos+3] != ["10", "10"]:
                    raise ValueError("Source Axes screen is not reviewed 10 10")
                axes[0][pos+1:pos+3] = ["10", "40"]
            presentation = presentation_request(request, context)
            if presentation:
                signature = apply_presentation_signature(signature, presentation)
                result["model_presentation"] = presentation
            result["model_signature"] = signature
        return result
    except _UnsupportedError as exc:
        return {"status": "unknown", "reason": "unsupported", "detail": str(exc)}
    except (ValueError, TypeError, AttributeError, KeyError) as exc:
        return {"status": "unknown", "reason": "expected_invalid", "detail": str(exc)}


def _tokens(text):
    # Export continuations are syntax, whereas quoted ellipses are data.
    lexer = shlex.shlex(text, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    return [token for token in lexer if token != "..."]


def _one(tokens, key):
    positions = [i for i, t in enumerate(tokens) if t == key]
    if len(positions) != 1 or positions[0] + 1 >= len(tokens):
        raise ValueError("Missing or ambiguous native field: " + key)
    return tokens[positions[0] + 1]


def native_model_signature(text):
    """Native camera and every non-chart item token, without hiding HUD fields."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Source native export is required")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    blocks = list(re.finditer(r"(?m)^[ \t]*plot item create ([\w-]+)\b", text))
    views = list(re.finditer(r"(?m)^[ \t]*plot view\b", text))
    if len(views) != 1 or not blocks or views[0].start() >= blocks[0].start():
        raise ValueError("Need one native view before source items")
    items = []
    for n, block in enumerate(blocks):
        if not block.group(1).startswith("chart-"):
            body = text[block.end():blocks[n+1].start() if n+1<len(blocks) else len(text)]
            items.append([block.group(1)] + _tokens(body))
    return {"view": _tokens(text[views[0].start():blocks[0].start()]), "items": items}


def canonical_model_signature(text):
    """Retain inputs; mark only contact radius-factor's explicitly automatic cache.

    Native copy/export can change this derived value while retaining target and
    automatic mode. It is not a ball/contact map or a physical radius change.
    """
    signature = native_model_signature(text)
    for item in signature["items"]:
        if item[0] != "contact" or "radius-factor" not in item:
            continue
        p = item.index("radius-factor")
        if item[p+1:p+2] == ["target"] and item[p+3:p+4] == ["value"] and item[p+5:p+6] == ["automatic"]:
            float(item[p+2])
            float(item[p+4])
            item[p+4] = "<automatic-derived>"
    return signature


def validated_source_model(context):
    source = canonical_model_signature(context.get("source_native"))
    baseline = canonical_model_signature(context.get("reviewed_source_native"))
    if source != baseline:
        raise ValueError("Live source camera/model properties differ from the authenticated native baseline")
    return source


def _automatic_radii(text):
    values = []
    for index, item in enumerate(native_model_signature(text)["items"], 1):
        if item[0] == "contact" and "radius-factor" in item:
            p = item.index("radius-factor")
            values.append({"item_index": index, "native_radius_factor": item[p+1:p+6]})
    return values


def _native_x_range(tokens):
    axis = tokens[tokens.index("axis-x") + 1:tokens.index("axis-y")]
    values = [_one(axis, key) for key in ("minimum", "maximum")]
    return [value if value == "automatic" else float(value) for value in values]


def parse_native_plot(text, product="pfc2d", version="9.0"):
    """Read native export syntax, preserving every series and its order.

    Only export-style create blocks are accepted; arbitrary command programs are
    not interpreted. Unknown/truncated syntax cannot establish a passing result.
    """
    if text is None:
        return {"status": "unknown", "reason": "missing", "charts": []}
    if not _supported({"product": product, "version": version}):
        return {"status": "unknown", "reason": "unsupported", "charts": []}
    charts = []
    try:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Empty native export")
        if len(text) > 4 * 1024 * 1024:
            raise ValueError("Native text exceeds bounded structural parser size")
        # Callers that hash bytes then decode preserve native Windows CRLF;
        # normalize here rather than relying on text-mode file I/O.
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        if len(re.findall(r"(?m)^[ \t]*plot create[ \t]*$", text)) != 1:
            raise ValueError("Need exactly one export Plot create")
        if not re.search(r"(?m)^[ \t]*plot clear[ \t]*$", text):
            raise ValueError("Native export clear is missing")
        if re.search(r"(?m)^[ \t]*plot .*\bitem (?:modify|delete)\b", text):
            raise ValueError("Command program is not a native export")
        blocks = list(re.finditer(r"(?m)^[ \t]*plot item create ([\w-]+)\b", text))
        unsupported = []
        for n, block in enumerate(blocks):
            kind = block.group(1)
            body = text[block.end() : blocks[n + 1].start() if n + 1 < len(blocks) else len(text)]
            if kind not in ("chart-history", "chart-table"):
                if kind.startswith("chart-"):
                    unsupported.append(kind)
                    charts.append({"kind": kind, "item_index": n + 1, "series": []})
                continue
            chart = {"kind": kind, "item_index": n + 1, "series": []}
            charts.append(chart)
            if kind == "chart-table":
                tokens = _tokens(body)
                if tokens[2:3] != ["table"]:
                    unsupported.append(kind)
                    chart["kind"] = "unsupported"
                    continue
                if tokens[:2] != ["active", "on"] or tokens.count("table") != 1 or "axis-x" not in tokens or "legend" not in tokens:
                    raise ValueError("Incomplete or ambiguous chart-table block")
                row = tokens[2:tokens.index("axis-x")]
                if row[:1] != ["table"] or row[2:3] != ["name"] or row[1] != row[3]:
                    raise ValueError("Table name/ID differs")
                chart["series"].append({"table": row[1], "reversed_x": _one(row,"reversed-x"),
                    "reversed_y": _one(row,"reversed-y"), "swap": _one(row,"swap")})
                region = tokens[tokens.index("chart"):tokens.index("legend")]
                pos = region.index("position")
                if region[pos+3] != "size":
                    raise ValueError("Unsupported Table chart rectangle")
                chart["native_percent"] = [float(region[k]) for k in (pos+1,pos+2,pos+4,pos+5)]
                legend = tokens[tokens.index("legend"):]
                chart["legend_active"] = legend[2]
                chart["x_range"] = _native_x_range(tokens)
                continue
            tokens = _tokens(body)
            if tokens[:2] != ["active", "on"] or tokens[-2:] != ["vs-range", "off"]:
                raise ValueError("Incomplete or inactive chart-history block")
            # Shared Vs precedes begin; legend's later 'vs active' is unrelated.
            chart["x_range"] = _native_x_range(tokens)
            begin = tokens.index("begin")
            region = tokens[tokens.index("chart"):tokens.index("legend")]
            if "position" in region:
                pos = region.index("position")
                if region[pos+3] != "size":
                    raise ValueError("Unsupported chart rectangle syntax")
                chart["native_percent"] = [float(region[k]) for k in (pos+1,pos+2,pos+4,pos+5)]
            legend = tokens[tokens.index("legend"):]
            chart["legend_active"] = legend[2]
            if "series" in legend:
                chart["legend_series_active"] = legend[legend.index("series")+2]
            data = tokens[2:begin]
            vs_positions = [i for i, t in enumerate(data) if t == "vs"]
            if len(vs_positions) != 1:
                raise ValueError("Missing or ambiguous shared Vs")
            v = vs_positions[0]
            vs_tokens = data[v:]
            if len(vs_tokens) != 4 or vs_tokens[2] != "reversed":
                raise ValueError("Unsupported shared Vs syntax")
            chart.update(
                vs=vs_tokens[1], reversed=vs_tokens[3], swap=_one(tokens[begin : tokens.index("axis-x")], "swap")
            )
            histories = data[:v]
            starts = [i for i, t in enumerate(histories) if t == "history"]
            if not starts or starts[0] != 0:
                raise ValueError("History declarations are missing")
            for j, start in enumerate(starts):
                row = histories[start : starts[j + 1] if j + 1 < len(starts) else len(histories)]
                # This is the measured PFC2D9 export grammar, not compiler syntax.
                keys = (
                    "history",
                    "name",
                    "style",
                    "reversed-x",
                    "reversed-y",
                    "style-line",
                    "width",
                    "style",
                    "color",
                    "alias",
                )
                if len(row) != 19 or [row[k] for k in (0, 2, 4, 6, 8, 10, 11, 13, 15, 17)] != list(keys):
                    raise ValueError("Unsupported history series syntax")
                if row[1] != row[3] or row[5] != "line":
                    raise ValueError("History name/ID or style syntax is ambiguous")
                chart["series"].append(
                    {"history": row[1], "alias": row[18], "color": row[16], "reversed_x": row[7], "reversed_y": row[9]}
                )
        return {"status": "parsed", "charts": charts, "unsupported": unsupported}
    except (ValueError, TypeError, IndexError) as exc:
        return {"status": "unknown", "reason": "parse_unknown", "detail": str(exc), "charts": charts}


def verify_native_plot(request, context, native_text):
    """Compare independent expectations with actual export; never dispatch work."""
    expected = build_expected_native_plot(request, context)
    report = {
        "schema_version": 1,
        "status": "unknown",
        "reason": None,
        "scope": "native_chart_history_structure",
        "checks": [],
        "expected": expected,
        "not_claimed": [
            "artifact_task_identity",
            "current_gui_visibility",
            "numerical_history_values",
            "table_values",
            "snapshot_values",
            "scientific_validity",
            "layout_typography",
        ],
    }
    if expected["status"] != "ready":
        report["reason"] = expected["reason"]
        return report
    actual = parse_native_plot(native_text, context["product"], context["version"])
    report["actual"] = actual
    if actual["status"] != "parsed":
        report["reason"] = actual["reason"]
        return report

    def check(key, want, got, **where):
        report["checks"].append(
            dict(check_id=key, status="passed" if want == got else "failed", expected=want, actual=got, **where)
        )

    check("chart_count", len(expected["charts"]), len(actual["charts"]))
    for index, (want, got) in enumerate(zip(expected["charts"], actual["charts"])):
        where = {"panel_id": want["panel_id"], "chart_index": index + 1, "item_index": got["item_index"]}
        check("chart_kind", want["kind"], got["kind"], **where)
        if "x_range" in want:
            actual_range = got.get("x_range")
            # Native exports round double values; compare at export precision.
            matches = (isinstance(actual_range, list) and len(actual_range) == 2
                       and all(type(v) in (float, int) and math.isfinite(v)
                               and math.isclose(w, v, rel_tol=1e-11, abs_tol=1e-14)
                               for w, v in zip(want["x_range"], actual_range)))
            report["checks"].append(dict(check_id="x_range", status="passed" if matches else "failed",
                                         expected=want["x_range"], actual=actual_range, **where))
        if want["kind"] == "chart-table" and got["kind"] == "chart-table":
            check("series_count", len(want["series"]), len(got["series"]), **where)
            for expected_table, actual_table in zip(want["series"], got["series"]):
                for field in ("table", "reversed_x", "reversed_y", "swap"):
                    check(field, expected_table[field], actual_table[field], **where)
            if "native_percent" in want:
                check("chart_rectangle", want["native_percent"], got.get("native_percent"), **where)
                check("legend_active", want["legend_active"], got.get("legend_active"), **where)
            continue
        if want["kind"] == "unsupported" or got["kind"] != "chart-history":
            continue
        check("series_count", len(want["series"]), len(got["series"]), **where)
        check("shared_vs", want["vs"], got["vs"], **where)
        check("shared_vs_reversed", "off", got["reversed"], **where)
        check("swap", "off", got["swap"], **where)
        if "native_percent" in want:
            check("chart_rectangle", want["native_percent"], got.get("native_percent"), **where)
            check("legend_active", want["legend_active"], got.get("legend_active"), **where)
            if len(want["series"]) > 1:
                check("legend_series_active", "true", got.get("legend_series_active"), **where)
        for w, g in zip(want["series"], got["series"]):
            loc = dict(where, curve_id=w["curve_id"])
            for field in ("history", "alias", "reversed_x", "reversed_y"):
                check(field, w[field], g[field], **loc)
            if w["color"] is not None:
                check("explicit_color", w["color"], g["color"], **loc)
    if "model_signature" in expected:
        try:
            observed_model = canonical_model_signature(native_text)
            presentation = expected.get("model_presentation", {})
            if "wall_transparency" in presentation:
                walls = [item for item in observed_model["items"] if item[0] == "wall"]
                check("declared_wall_count", 1, len(walls))
                if len(walls) == 1:
                    check("declared_wall_transparency", str(presentation["wall_transparency"]), _one(walls[0], "transparency"))
                    start = walls[0].index("map")
                    check("declared_wall_identity_map", ["map", "axis", "xyz", "rotate", "(0,0,0)", "translate", "(0,0,0)", "scale", "(1,1,1)"], walls[0][start:start+9])
                observed_model["items"] = [item for item in observed_model["items"] if item[0] != "wall"]
            check("native_model_and_camera", expected["model_signature"], observed_model)
            report["derived_display_values"] = {
                "scope": "contact.radius-factor.value only when target/value/automatic syntax is present",
                "source": _automatic_radii(context["source_native"]),
                "actual": _automatic_radii(native_text),
                "baseline": _automatic_radii(context["reviewed_source_native"]),
            }
        except ValueError as exc:
            report.update(reason="model_parse_unknown", detail=str(exc))
            return report
        report["scope"] = "native_chart_history_layout_and_source_model"
    if any(c["status"] == "failed" for c in report["checks"]):
        report.update(status="failed", reason="structure_mismatch")
    elif expected["unsupported"] or actual["unsupported"]:
        report["reason"] = "unsupported"
    else:
        report.update(status="passed", reason="matched_supported_structure")
    return report


def presentation_request(request, context):
    """Narrow display-only model options; physical model and source Plot stay intact."""
    model = request.get("model", {})
    presentation = model.get("presentation", {})
    if not isinstance(presentation, dict) or set(presentation) - {"ball_transparency", "fracture_color", "wall_transparency", "align_fractures", "center_model_x"}:
        raise ValueError("Unsupported model.presentation fields")
    if presentation and context.get("native_source_profile") != "rocktesting_3d_pb_ucs":
        raise ValueError("Model presentation requires the authenticated RockTesting profile")
    if "center_model_x" in presentation and (type(presentation["center_model_x"]) not in (int, float) or presentation["center_model_x"] != 0):
        raise ValueError("Reviewed camera centering supports center_model_x=0 only")
    if "align_fractures" in presentation and type(presentation["align_fractures"]) is not bool:
        raise ValueError("align_fractures must be boolean")
    for key in ("ball_transparency", "wall_transparency"):
        if key in presentation and (type(presentation[key]) is not int or not 0 <= presentation[key] <= 100):
            raise ValueError("Transparency must be an integer in 0..100")
    if "fracture_color" in presentation and presentation["fracture_color"] != "Magenta":
        raise ValueError("Reviewed fracture presentation color is Magenta")
    return dict(presentation)


def apply_presentation_signature(signature, presentation):
    import copy
    result = copy.deepcopy(signature)
    if "center_model_x" in presentation:
        view = result["view"]
        center, eye = view.index("center")+1, view.index("eye")+1
        c, e = view[center].strip("()").split(","), view[eye].strip("()").split(",")
        if len(c) != 3 or len(e) != 3 or float(c[0]) != float(e[0]):
            raise ValueError("Camera X centering requires the reviewed aligned eye/center X")
        view[center] = "(0," + ",".join(c[1:]) + ")"
        view[eye] = "(0," + ",".join(e[1:]) + ")"
    ball = next((item for item in result["items"] if item[0] == "ball"), None)
    for item in result["items"]:
        if item[0] == "fracture" and presentation.get("align_fractures"):
            start, source = item.index("map"), ball.index("map")
            item[start:start+9] = ball[source:source+9]
        if item[0] == "ball" and "ball_transparency" in presentation:
            item[item.index("transparency")+1] = str(presentation["ball_transparency"])
        if item[0] == "fracture" and "fracture_color" in presentation:
            for label in ("crack_tension", "crack_shear", "crack"):
                positions = [i for i in range(len(item)-1) if item[i:i+2] == ["label", label]]
                if len(positions) != 1:
                    raise ValueError("Need the three authenticated crack category color labels")
                start = positions[0]
                if item[start+2:start+5] != ["active", "on", "color"]:
                    raise ValueError("Unexpected fracture category color contract")
                item[start+5] = presentation["fracture_color"].lower()
    return result
