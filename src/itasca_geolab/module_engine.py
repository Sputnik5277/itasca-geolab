"""Fixed module task adapter; all engine work stays in one tracked task.

This adapter targets the PFC 9 Python 3.10+ runtime. It is not bridge code.
"""

import hashlib
import csv
import io
import json
import math
import os
import re
import sys
import time
from decimal import Decimal
from pathlib import Path


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _write(path, data):
    target = Path(path)
    temp = target.with_suffix(target.suffix + ".tmp")
    with temp.open("w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(str(temp), str(target))


def _progress(path, receipt, stage, **details):
    """Durable boundaries: a native crash must leave the last entered step."""
    event = {"stage": stage, "utc_epoch": time.time(), "monotonic": time.monotonic(), **details}
    receipt["stage"] = stage
    receipt.setdefault("progress", []).append(event)
    _write(path, receipt)


def _digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _quote(value):
    text = str(value).replace("\\", "/")
    if any(c in text for c in "'\"\r\n;"):
        raise ValueError("Unsafe engine name/path")
    return "'" + text + "'"


def entry_text(plan_path, source_root, phase):
    return ("# Registered module task; generated from a bound plan.\n"
            "import sys\n"
            f"sys.path.insert(0, {str(source_root)!r})\n"
            "import importlib\n"
            "from itasca_geolab import module_engine, plot_composition, gui_plot, native_plot_verification, plot_style_contract\n"
            "importlib.reload(plot_style_contract)\n"
            "importlib.reload(native_plot_verification)\n"
            "importlib.reload(gui_plot)\n"
            "importlib.reload(plot_composition)\n"
            "importlib.reload(module_engine)\n"
            f"module_engine.execute({str(plan_path)!r}, {phase!r})\n")


def _identity(it, plan=None):
    if plan and plan.get("adapter") == "rocktesting3d":
        from .rocktesting_adapter import identity
        return identity(it, plan)
    if plan and plan.get("adapter") in {"softbonded", "rocktesting3d"}:
        from .softbonded_adapter import identity
        return identity(it)
    if plan and plan.get("adapter") == "granular":
        from .granular_adapter import identity
        return identity(it)
    balls = list(it.ball.list())
    if not balls:
        raise ValueError("UCS requires non-empty balls")
    walls = list(it.wall.list())
    ids = sorted(w.id() for w in walls)
    if ids != [1, 2]:
        raise ValueError(f"2D UCS requires only top/bottom walls 1/2: {ids!r}")
    top, bottom = it.wall.find(1), it.wall.find(2)
    height = float(top.pos_y() - bottom.pos_y())
    xs = [float(b.pos_x()) for b in balls]
    ys = [float(b.pos_y()) for b in balls]
    rs = [float(b.radius()) for b in balls]
    bbox = [min(x-r for x, r in zip(xs, rs)), max(x+r for x, r in zip(xs, rs)),
            min(y-r for y, r in zip(ys, rs)), max(y+r for y, r in zip(ys, rs))]
    if height <= 0 or bbox[1] <= bbox[0]:
        raise ValueError("Invalid UCS height or width")
    return {"cycle": int(it.cycle()), "ball_count": len(balls), "wall_ids": ids,
            "height": height, "bbox": bbox}


def _samples(it, plan, require_nonempty=True, progress=None):
    result = {}
    for key, binding in plan["monitor_bindings"].items():
        if progress:
            progress("history.get.enter", quantity=key, history_name=binding["history_name"])
        values = it.history.get(binding["history_name"])
        rows = []
        for row in values:
            if len(row) != 2:
                raise ValueError("History row must contain exactly step/value: " + key)
            rows.append([float(row[0]), float(row[1])])
        if require_nonempty and not rows:
            raise ValueError("Missing history samples: " + binding["history_name"])
        if any(not all(math.isfinite(v) for v in row) for row in rows):
            raise ValueError("Invalid history samples: " + key)
        if any(rows[i][0] <= rows[i-1][0] for i in range(1, len(rows))):
            raise ValueError("History sampling steps must increase: " + key)
        result[key] = dict(binding, samples=rows, registered=True)
        if progress:
            progress("history.get.done", quantity=key, points=len(rows))
    return result


def _fish(it, name):
    return it.fish.get(name)


def _state(it, plan, require_nonempty=True, progress=None):
    if plan.get("adapter") == "pb_event_probe":
        from .pb_event_stage import state
        return state(it, plan, require_nonempty=require_nonempty)
    if plan.get("adapter") in {"softbonded", "rocktesting3d"}:
        from .softbonded_runtime import state
        return state(it, plan, require_nonempty=require_nonempty)
    if plan.get("adapter") == "granular":
        from .granular_adapter import state
        return state(it, plan, require_nonempty=require_nonempty, progress=progress)
    if progress:
        progress("identity.enter")
    state = _identity(it)
    if progress:
        progress("identity.done", cycle=state["cycle"], ball_count=state["ball_count"])
    state["histories"] = _samples(it, plan, require_nonempty=require_nonempty, progress=progress)
    state["globals"] = {}
    for name in ("sample_height", "cross_sectional_area", "crack_num"):
        if progress:
            progress("fish.get.enter", symbol=name)
        state["globals"][name] = _fish(it, name)
        if progress:
            progress("fish.get.done", symbol=name, value=state["globals"][name])
    return state


def _live(it, require_model=True):
    from .gui_plot import present_engine_plot

    return present_engine_plot(it, "MCP Live Model", "ball", refresh_model=True, require_model=require_model)


def _table_absent(it, name, directory):
    """Read-only native lookup. table.find never creates a missing table."""
    from itasca_mcp_bridge.utils.command_log import capture_engine_console

    if not re.fullmatch(r"[A-Za-z0-9_]+", name):
        raise ValueError("Unsafe declared table name")
    sink = io.StringIO()
    with capture_engine_console(sink, str(directory / "table-query")):
        it.command("[io.out('MCP_TABLE_ABSENT ' + string((table.find('{}') == null)))]".format(name))
    output = sink.getvalue()
    (directory / (name + "-absence.txt")).write_text(output, encoding="utf-8")
    matches = re.findall(r"(?im)^MCP_TABLE_ABSENT\s+(true|false|1|0)\s*$", output)
    if len(matches) != 1:
        raise ValueError("Native table.find returned no unambiguous absence evidence")
    return matches[0].lower() in {"true", "1"}


def _validate_composition_commands(result, plan, phase):
    from .plot_composition import composition_requirements
    target = plan["plot_request"]["plot_name"]
    source = plan["plot_context"]["source_plot"]["name"]
    tables = result.get("resources", {}).get("creates_tables", [])
    declared = [target + "_" + key for key in composition_requirements(plan["plot_request"])["table_curve_ids"]]
    if tables != declared or result.get("resources", {}).get("creates_plots") != [target]:
        raise ValueError("Compiler resource declarations differ from the registered request")
    allowed_table = phase == "render" and plan.get("allow_table_write") is True
    if tables and not allowed_table:
        raise ValueError("Table resources are only allowed in their named restore-only render variant")
    number = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
    pairs = re.compile(r"(?:\(" + number + "," + number + r"\)(?:\s+|$))+")
    current_selected = False
    points = 0
    for command in result["commands"]:
        text = command.strip()
        if any(c in text for c in "\r\n;"):
            raise ValueError("Composition commands must be single literal operations")
        if text == f"plot '{source}' copy '{target}'":
            continue
        if text.startswith(f"plot '{target}' ") and "[" not in text and "]" not in text:
            if text == f"plot '{target}' current":
                current_selected = True
            continue
        if current_selected and text.startswith("plot view extent ") and "[" not in text and "]" not in text:
            continue
        match = re.fullmatch(r"table '([A-Za-z0-9_]+)' add (.+)", text)
        if not allowed_table or not match or match.group(1) not in tables or not pairs.fullmatch(match.group(2)):
            raise ValueError("Composition command exceeds its declared Plot/Table capability")
        numbers = [float(v) for v in re.findall(number, match.group(2))]
        if not all(math.isfinite(v) for v in numbers):
            raise ValueError("Table data contains a non-finite value")
        points += len(numbers) // 2
        if points > plan["history_point_budget"]:
            raise ValueError("Declared Table exceeds the bounded point budget")
    return tables


def _verify_native_table(it, plan, state, result, tables):
    if not tables:
        return []
    if plan.get("render_preset_id") != "stress_strain_mpa_snapshot" or len(tables) != 1:
        raise ValueError("Only the reviewed MPa snapshot Table has a runtime readback contract")
    x_rows = state["histories"]["axial_strain"]["samples"]
    y_rows = state["histories"]["axial_stress"]["samples"]
    if len(x_rows) != len(y_rows) or any(x[0] != y[0] for x, y in zip(x_rows, y_rows)):
        raise ValueError("MPa snapshot needs paired original strain/stress sample steps")
    expected = [[-x[1], -y[1] * 1e-6] for x, y in zip(x_rows, y_rows)]
    if len(expected) > 1 and expected[1][0] < expected[0][0]:
        expected.reverse()
    table = tables[0]
    return [_verify_native_pairs(it, plan, table, expected,
        ["-original_strain", "-original_stress_Pa * 1e-6"], ["1", "MPa"])]


def _verify_native_pairs(it, plan, table, expected, formulas, units):
    path = Path(plan["run_dir"]) / (table + ".csv")
    if path.exists():
        raise ValueError("Refusing to overwrite a native Table readback")
    it.command(f"table {_quote(table)} export {_quote(path)} csv")
    rows, headers = [], []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.reader(stream):
            if not row:
                continue
            try:
                values = [float(value) for value in row]
            except ValueError:
                if rows:
                    raise ValueError("Unexpected text inside native Table data") from None
                headers.append(row)
                continue
            if len(values) != 2 or not all(math.isfinite(value) for value in values):
                raise ValueError("Native Table CSV must contain finite x/y pairs")
            rows.append((row, values))
    if len(rows) != len(expected):
        raise ValueError("Native Table readback point count differs from original histories")
    max_errors = [0.0, 0.0]
    max_quantum = [0.0, 0.0]
    for (tokens, values), wanted in zip(rows, expected):
        for axis in (0, 1):
            error = abs(values[axis] - wanted[axis])
            quantum = 0.0 if values[axis] == wanted[axis] == 0.0 else float(Decimal(10) ** Decimal(tokens[axis]).as_tuple().exponent)
            if quantum > max(1e-12, abs(wanted[axis]) * 1e-5):
                raise ValueError("Native Table CSV precision is too coarse for numerical acceptance")
            if error > quantum * 0.5 + 4 * math.ulp(wanted[axis]):
                raise ValueError("Native Table value differs from independent [-strain,-stress*1e-6] conversion")
            max_errors[axis] = max(max_errors[axis], error)
            max_quantum[axis] = max(max_quantum[axis], quantum)
    return {"table": table, "csv": str(path), "rows": len(rows), "headers": headers,
             "independent_formula": formulas,
             "display_units": units, "max_abs_errors": max_errors,
             "max_print_quantum": max_quantum, "acceptance": "within half emitted decimal quantum plus four float ulps",
             "precision_ceiling": "emitted quantum <= max(1e-12, abs(expected)*1e-5)", "verified": True}


def _independent_scale(binding, unit, sign):
    factors = {("Pa", "MPa"): 1e-6, ("MPa", "Pa"): 1e6, ("1", "%"): 100., ("%", "1"): .01,
               ("m", "mm"): 1000., ("mm", "m"): .001}
    scale = 1. if binding["unit"] == unit else factors.get((binding["unit"], unit))
    if scale is None:
        raise ValueError("No independent conversion contract for requested units")
    if binding["sign"] != sign:
        pairs = [{"tension_positive", "compression_positive"}, {"global_y_positive", "global_y_negative"}]
        if {binding["sign"], sign} not in pairs:
            raise ValueError("Requested sign differs from the independently supported physical convention")
        scale = -scale
    return scale


def _verify_composition_values(it, plan, bindings, result, tables):
    from .plot_composition import composition_requirements

    curves = {c["id"]: c for c in composition_requirements(plan["plot_request"])["curves"]}
    checks = []
    for table in tables:
        key = table[len(plan["plot_request"]["plot_name"]) + 1:]
        curve = curves[key]
        y = bindings[curve["y"]]
        y_rows = y["samples"]
        x = bindings[curve["x"]] if curve["x"] != "step" else {"unit": "step", "sign": "not_applicable", "samples": [[p[0], p[0]] for p in y_rows]}
        x_rows = x["samples"]
        if len(x_rows) != len(y_rows) or any(a[0] != b[0] for a, b in zip(x_rows, y_rows)):
            raise ValueError("Composition Table requires paired source sample steps")
        units = [curve.get("x_unit", x["unit"]), curve.get("y_unit", y["unit"])]
        scales = [_independent_scale(b, u, curve.get(a + "_sign", b["sign"])) for a, b, u in zip(("x", "y"), (x, y), units)]
        expected = [[a[1]*scales[0], b[1]*scales[1]] for a, b in zip(x_rows, y_rows)]
        if len(expected) > 1 and all(b[0] < a[0] for a, b in zip(expected, expected[1:])):
            expected.reverse()
        checks.append(_verify_native_pairs(it, plan, table, expected,
            [str(scales[0]) + " * " + curve["x"], str(scales[1]) + " * " + curve["y"]], units))
    expected_snapshots = set(composition_requirements(plan["plot_request"])["snapshot_quantity_ids"])
    if {item["quantity"] for item in result.get("snapshot_values", [])} != expected_snapshots:
        raise ValueError("Compiler omitted or added a requested snapshot annotation")
    for item in result.get("snapshot_values", []):
        binding = bindings[item["quantity"]]
        scale = _independent_scale(binding, item["unit"], item["sign"])
        if (binding["sampling_kind"] != "snapshot" or binding["cycle"] != item["cycle"]
                or item["raw_value"] != binding["value"] or item["value"] != scale*binding["value"]):
            raise ValueError("Snapshot annotation differs from its read-only observation/conversion")
    return checks


def _compile(it, plan, state, phase):
    from . import plot_composition


    context = dict(plan["plot_context"])
    requirements = plot_composition.composition_requirements(plan["plot_request"])
    preset = plan["plot_request"].get("preset")
    if preset and phase not in preset["applicable_phases"]:
        raise ValueError("Named preset is not applicable to this execution phase")
    context.update(cycle=state["cycle"], stage=plan["stage_id"], run_id=plan["run_id"],
                   bindings=state["histories"], phase="initialized" if phase == "live" else "completed")
    observations = []
    if plan.get("render_capabilities"):
        from .module_capabilities import observe
        for cap in plan["render_capabilities"].values():
            observed = observe(it, cap)
            observations.append(observed)
            if not observed["ok"]:
                raise ValueError("Requested monitor unavailable: " + json.dumps(observed, ensure_ascii=False))
        context["bindings"] = {ob["quantity"]: ob["binding"] for ob in observations}
    x0, x1, y0, y1 = state["bbox"]
    context["model_bounds"] = [x0, y0, x1, y1]
    context["model_identity"] = {k: v for k, v in state.items() if k not in ("histories", "globals")}
    context["source_plot_loaded"] = True
    context["existing_plot_names"] = [plan["assembly"]["identity"]["official_name"]]
    context["existing_table_names"] = []
    requested_tables = [plan["plot_request"]["plot_name"] + "_" + key for key in requirements["table_curve_ids"]]
    if requested_tables and not (phase == "render" and plan.get("allow_table_write") is True):
        raise ValueError("Named Table snapshot cannot execute in solve/live")
    for name in requested_tables:
        if not _table_absent(it, name, Path(plan["run_dir"])):
            context["existing_table_names"].append(name)
    if phase == "live":
        # Each of these get(name) calls completed successfully in _samples.
        context["registered_histories"] = [b["history_name"] for b in state["histories"].values()]
        context["history_registration_source"] = "itasca.history.get(name) after official UCS initialization in this tracked task"
    context["objects"] = {k: dict(v) for k, v in plan["plot_context"]["objects"].items()}
    context["objects"]["ball"]["count"] = state["ball_count"]
    # DFN zero count is legal; track_init establishes the fracture system.
    if "fracture" in context["objects"]:
        context["objects"]["fracture"]["source"] = "official track_init/add_crack; bound fracture.p2fis in this run"
    if "wall" in context["objects"]:
        context["objects"]["wall"]["count"] = len(state["walls"])
    packet = Path(plan["run_dir"]) / (phase + "-plot-input.json")
    compiled = Path(plan["run_dir"]) / (phase + "-plot-compiled.json")
    _write(packet, {"request": plan["plot_request"], "context": context})
    it.command("plot {} show".format(_quote(context["source_plot"]["name"])))
    result = plot_composition.compile_composition(plan["plot_request"], context)
    _write(compiled, result)
    if not all(key in result for key in ("commands", "quantity_map", "requirements")):
        raise ValueError("Plot compiler returned an incomplete contract")
    tables = _validate_composition_commands(result, plan, phase)
    for command in result["commands"]:
        it.command(command)
    from .gui_plot import present_engine_plot

    presented = present_engine_plot(it, plan["plot_request"]["plot_name"], "ball", require_model=True)
    readback = (_verify_composition_values(it, plan, context["bindings"], result, tables) if plan.get("render_request_id")
                else _verify_native_table(it, plan, state, result, tables))
    return {"input": str(packet), "compiled": str(compiled), "cycle": state["cycle"],
            "quantity_map": result["quantity_map"], "requirements": result["requirements"],
            "presentation": presented, "native_table_readback": readback,
            "evidence_kind": requirements["evidence_kind"], "observations": observations,
            "snapshot_values": result.get("snapshot_values", [])}


def _verify_render_artifact(plan, composition, datafile, checkpoint_receipt):
    """Check the actual export against the pre-compiler request/bindings.

    This diagnostic never changes execution/presentation state or retries work.
    Parser/IO failure is unknown; known structural differences remain failed.
    """
    binding = {"run_id": plan["run_id"], "stage_id": plan["stage_id"],
               "request_id": plan.get("render_request_id"), "preset_id": plan.get("render_preset_id"),
               "generation": checkpoint_receipt.get("checkpoint_sha256"),
               "native_path": str(datafile), "input_path": composition.get("input")}
    unknown = {"schema_version": 1, "status": "unknown", "scope": "native_chart_history_structure",
               "evidence_binding": binding, "checks": []}
    try:
        from .native_plot_verification import verify_native_plot

        root = Path(plan["run_dir"]).resolve()
        packet_path = Path(composition["input"])
        if (packet_path.resolve() != root / "render-plot-input.json"
                or Path(datafile).resolve() != root / ("composition.p3dat" if plan.get("product") == "pfc3d" else "composition.p2dat")):
            return {**unknown, "reason": "artifact_path_mismatch"}
        packet_bytes = packet_path.read_bytes()
        if len(packet_bytes) > 32 * 1024 * 1024:
            return {**unknown, "reason": "verification_input_limit"}
        packet = json.loads(packet_bytes.decode("utf-8"))
        context = packet["context"]
        if (packet["request"] != plan["plot_request"] or context.get("run_id") != plan["run_id"]
                or context.get("stage") != plan["stage_id"] or not binding["generation"]
                or checkpoint_receipt.get("run_id") != plan["run_id"]
                or checkpoint_receipt.get("state") != "completed"):
            return {**unknown, "reason": "verification_input_binding_mismatch"}
        native_bytes = Path(datafile).read_bytes() if Path(datafile).is_file() else None
        if native_bytes is not None and len(native_bytes) > 8 * 1024 * 1024:
            return {**unknown, "reason": "native_export_limit"}
        binding["input_sha256"] = hashlib.sha256(packet_bytes).hexdigest()
        binding["native_sha256"] = hashlib.sha256(native_bytes).hexdigest() if native_bytes is not None else None
        report = verify_native_plot(packet["request"], context,
                                    native_bytes.decode("utf-8-sig") if native_bytes is not None else None)
        if not isinstance(report, dict) or report.get("status") not in {"passed", "failed", "unknown"}:
            return {**unknown, "reason": "invalid_checker_response"}
        return {**report, "evidence_binding": binding,
                "not_claimed_by_caller": ["current GUI visibility", "scientific validity", "independent numerical series correctness"]}
    except Exception as exc:
        return {**unknown, "reason": "checker_unavailable_or_error", "error": str(exc)[:240]}


def artifact_verification_summary(receipt, *, run_id, request_id=None, preset_id=None, expected_generation=None, receipt_ref=None):
    """Project one stage report only; never pick another request's artifact."""
    unknown = {"status": "unknown", "reason": "no_bound_artifact_verification", "receipt_ref": receipt_ref}
    if isinstance(receipt, dict) and receipt.get("read_error"):
        return {**unknown, "reason": "render_receipt_unreadable", "detail": receipt["read_error"]}
    if not isinstance(receipt, dict) or receipt.get("state") != "completed" or receipt.get("run_id") != run_id:
        return unknown
    report = receipt.get("artifact_verification")
    if not isinstance(report, dict):
        return unknown
    binding = report.get("evidence_binding") or {}
    if (binding.get("run_id") != run_id or binding.get("request_id") != request_id
            or binding.get("preset_id") != preset_id or not expected_generation or binding.get("generation") != expected_generation
            or binding.get("native_path") not in receipt.get("exports", [])
            or binding.get("input_path") != (receipt.get("composition") or {}).get("input")
            or report.get("status") not in {"passed", "failed", "unknown"}):
        return {**unknown, "reason": "artifact_verification_binding_mismatch"}
    return {"status": report["status"], "reason": report.get("reason"), "scope": report.get("scope"),
            "evidence_binding": binding, "check_count": len(report.get("checks", [])), "receipt_ref": receipt_ref}


def execute(plan_path, phase, render_variant_path=None):
    """Execute only a generated admitted solve/render stage, never arbitrary code."""
    import itasca as it
    if sys.version_info < (3, 10):  # noqa: UP036 -- embedded interpreter is a separate deployment target
        raise RuntimeError("Module runtime requires PFC9 embedded Python 3.10+; no engine operation sent")
    plan = _read(plan_path)
    if phase == "render" and plan.get("adapter") == "rocktesting3d":
        # Old generated entries reload the executor, but not its manifest.
        # Refresh the render gate before loading a variant or touching the GUI.
        import importlib
        from . import module_manifest
        importlib.reload(module_manifest)
    if plan.get("adapter") == "pb_event_probe":
        from .pb_event_stage import execute as execute_pb_events
        return execute_pb_events(plan, phase, render_variant_path)
    if plan.get("adapter") in {"softbonded", "rocktesting3d"} and not (plan.get("code_stage") == "loading_stop" and phase == "solve"):
        from .softbonded_runtime import execute as execute_softbonded
        return execute_softbonded(plan, phase, render_variant_path)
    if render_variant_path is not None:
        if phase != "render":
            raise ValueError("A render variant cannot authorize a solve")
        variant = _read(render_variant_path)
        plan["source_run_dir"] = plan["run_dir"]
        plan["run_dir"] = variant["directory"]
        plan["plot_request"] = variant["request"]
        plan["render_preset_id"] = variant["preset_id"]
        plan["allow_table_write"] = variant["allow_table_write"]
        if variant.get("request_id"):
            plan["render_request_id"] = variant["request_id"]
            plan["render_capabilities"] = variant["capabilities"]
    root = Path(plan["run_dir"])
    receipt_path = root / (phase + "-receipt.json")
    receipt = {"run_id": plan["run_id"], "stage_id": plan["stage_id"], "phase": phase,
               "request_id": plan.get("render_request_id"), "preset_id": plan.get("render_preset_id"),
               "checkpoint_generation": variant.get("checkpoint_sha256") if render_variant_path is not None else None,
               "state": "running", "completion_policy": plan["completion_policy"],
               "engine_pid": os.getpid(), "python_version": sys.version}
    _write(receipt_path, receipt)

    def mark(stage, **details):
        _progress(receipt_path, receipt, stage, **details)

    def state_progress(stage, **details):
        mark("resume_state." + stage, **details)

    from .workflow_recovery import safe_recovery, stage_recovery

    def record_recovery():
        identity = {"plan_id": plan["plan_id"], "run_id": plan["run_id"],
                    "request_id": plan.get("render_request_id"), "preset_id": plan.get("render_preset_id"),
                    "generation": variant.get("checkpoint_sha256") if render_variant_path is not None else receipt.get("checkpoint_generation") or receipt.get("checkpoint_sha256")}
        verification = artifact_verification_summary(receipt, run_id=plan["run_id"],
            request_id=identity["request_id"], preset_id=identity["preset_id"], expected_generation=identity["generation"])
        receipt["recovery"] = safe_recovery(stage_recovery, receipt, identity=identity,
            receipt_ref=str(receipt_path), scope="recorded_stage_execution", artifact_verification=verification)
        try:
            from .semantic_selection import explain_plan, explain_selection
            if render_variant_path is not None and variant.get("capabilities") is not None:
                receipt["semantic_selection"] = explain_selection(plan, variant["capabilities"],
                    request=variant["request"], variant=variant, scope="frozen_stage_request")
            else:
                receipt["semantic_selection"] = explain_plan(plan, scope="declared_stage_plan")
        except Exception as diagnostic:
            receipt["semantic_selection"] = {"scope": "stage_selection", "status": "unknown",
                "reason": "explanation_unavailable", "error": str(diagnostic)[:160]}

    old_cwd = os.getcwd()
    try:
        os.chdir(str(root))
        import __main__

        receipt["persistent_native_objects"] = [
            {"name": name, "module": type(value).__module__, "type": type(value).__name__}
            for name, value in list(__main__.__dict__.items())
            if type(value).__module__.startswith(("itasca", "PySide", "shiboken", "numpy"))
        ]
        try:
            import itasca_mcp_bridge
            from itasca_mcp_bridge import runtime as bridge_runtime
            from itasca_mcp_bridge.signals import interrupt as bridge_interrupt

            receipt["loaded_bridge"] = {
                "package": str(itasca_mcp_bridge.__file__),
                "version": getattr(itasca_mcp_bridge, "__version__", "unknown"),
                "runtime": {"path": str(bridge_runtime.__file__), "source_sha256": _digest(bridge_runtime.__file__)},
                "interrupt": {"path": str(bridge_interrupt.__file__), "source_sha256": _digest(bridge_interrupt.__file__)},
                "command_callable": {"module": getattr(it.command, "__module__", "unknown"),
                                     "name": getattr(it.command, "__qualname__", type(it.command).__name__)},
            }
        except ImportError as exc:
            receipt["loaded_bridge"] = {"status": "unavailable", "error": str(exc)}
        mark("python_reset_policy.enter")
        it.command("python-reset-state false")
        receipt["python_reset_policy"] = {"requested": False, "command_completed": True,
                                         "basis": "official Python scripting reset-state policy; Bridge startup uses the same command"}
        mark("python_reset_policy.done")
        if phase == "solve" and plan.get("postsolve_only"):
            from .rocktesting_adapter import finalize_current
            finalize_current(it,plan,receipt,mark)
            receipt["state"]="completed"
            mark("completed")
            print("MODULE_RESULT "+json.dumps({"receipt":str(receipt_path),"state":"completed"}))
            return
        if plan.get("code_stage") == "loading_stop" and plan["start_mode"] == "resume":
            proof = plan.get("resume_proof") or {}
            if plan.get("interrupted_boundary"):
                from .rocktesting_adapter import adopt_interrupted_current
                measured=adopt_interrupted_current(it,plan)
                plan={**plan,"resume_state":measured}
                receipt["interrupted_boundary_adoption"]={"source_task_id":plan["interrupted_boundary"]["task_id"],"cycle":measured["cycle"],"model_restore_submitted":False,"initialization_performed":False}
            if os.getpid() != proof.get("engine_pid") or _state(it, plan, require_nonempty=False) != plan["resume_state"]:
                raise ValueError("3D resume requires the same certified current instance/state; no restore fallback")
            receipt.update(model_restore_submitted=False, project_restore_submitted=False)
            mark("resume_current.verified")
        else:
            # PRJ owns source Plot settings; it must precede this run's model restore.
            mark("project_restore.enter", source=plan["official_project"])
            it.command("project restore {}".format(_quote(plan["official_project"])))
            receipt["project_restore_presentation"] = _live(it, require_model=False)
            mark("project_restore.done")
            source = plan["baseline"] if phase == "solve" else plan["checkpoint_path"]
            mark("model_restore.enter", source=source)
            it.command(f"model restore {_quote(source)}")
            mark("model_restore.done")
            mark("live_plot.enter")
            receipt["model_restore_presentation"] = _live(it)
            mark("live_plot.done")
            mark("restored_identity.enter")
            if plan.get("code_stage") == "loading_stop":
                from .rocktesting_adapter import loading_identity
                initial = loading_identity(it, plan, initialized=False)
            else:
                initial = _identity(it, plan)
            receipt["restored_identity"] = initial
            mark("restored_identity.done", cycle=initial["cycle"])
        if phase == "solve":
            if plan.get("code_stage") == "loading_stop":
                _solve_rock_loading(it, plan, receipt, mark)
            else:
                if plan.get("origin") == "imported_checkpoint":
                    raise ValueError("An imported checkpoint plan never authorizes solve or initialization")
                if plan["start_mode"] == "baseline":
                    mark("baseline_initialization.enter")
                    it.command(plan["initialization_commands"])
                    # A new test owns this scalar; bounded cycle does not claim to update it.
                    it.command("[global peak_stress = 0.0]")
                    it.command("history interval 1")
                    mark("baseline_initialization.done")
                else:
                    prior = plan["resume_state"]
                    mark("resume_state.enter")
                    current = _state(it, plan, require_nonempty=plan.get("resume_has_samples", True), progress=state_progress)
                    mark("resume_state.compare.enter")
                    if current != prior:
                        raise ValueError("Restored checkpoint identity/history/global state differs from its receipt")
                    mark("resume_state.compare.done", prior_cycle=prior["cycle"], points={k: len(v["samples"]) for k, v in current["histories"].items()})
                before = _identity(it, plan)
                initial_samples = _samples(it, plan, require_nonempty=False)
                if sum(len(v["samples"]) + plan["cycle_limit"] + 1 for v in initial_samples.values()) > plan["history_point_budget"]:
                    raise ValueError("Projected cumulative history samples exceed the monitor budget; no cycles advanced")
                registered = dict(before, histories=initial_samples)
                initialized = _state(it, plan, require_nonempty=False)
                initialized_path = root / "initialized.sav"
                mark("initialized_save.enter", target=str(initialized_path), cycle=initialized["cycle"])
                it.command(f"model save {_quote(initialized_path)}")
                mark("initialized_save.command_done")
                receipt.update(initialized_before_load=initialized, initialized_checkpoint=str(initialized_path),
                               initialized_checkpoint_sha256=_digest(initialized_path))
                mark("initialized_save.done")
                mark("live_composition.enter")
                receipt["live_plot"] = _compile(it, plan, registered, "live")
                mark("live_composition.done")
                mark("cycles.enter", before_cycle=before["cycle"], budget=plan["cycle_limit"])
                it.command(f"model cycle {plan['cycle_limit']:d}")
                mark("cycles.done", observed_cycle=int(it.cycle()))
                final = _state(it, plan)
                if final["cycle"] - before["cycle"] != plan["cycle_limit"]:
                    raise ValueError("Actual cycle increment differs from the finite budget")
                for key in final["histories"]:
                    if len(final["histories"][key]["samples"]) <= len(initial_samples[key]["samples"]):
                        raise ValueError("History gained no new samples: " + key)
                mark("checkpoint_save.enter", target=plan["checkpoint_path"])
                it.command("model save {}".format(_quote(plan["checkpoint_path"])))
                mark("checkpoint_save.command_done")
                if not Path(plan["checkpoint_path"]).is_file():
                    raise ValueError("Engine did not create the checkpoint SAV")
                receipt.update(before=before, after=final, checkpoint=plan["checkpoint_path"],
                               checkpoint_sha256=_digest(plan["checkpoint_path"]), initialized=True,
                               cycle_delta=final["cycle"]-before["cycle"], warmup_cycles=0,
                               result_kind="finite_cycle_runtime_validation", peak_stress_status="not_tracked_by_pure_cycle")
        elif phase == "render":
            before = _state(it, plan)
            receipt_name = "import-receipt.json" if plan.get("origin") == "imported_checkpoint" else "solve-receipt.json"
            solve_receipt = _read(Path(plan.get("source_run_dir", str(root))) / receipt_name)
            receipt["checkpoint_generation"] = solve_receipt.get("checkpoint_sha256")
            if before != solve_receipt["after"]:
                raise ValueError("Render restored a different checkpoint state")
            receipt["composition"] = _compile(it, plan, before, "render")
            name = plan["plot_request"]["plot_name"]
            image = root / "composition.png"
            datafile = root / "composition.p2dat"
            it.command(f"plot {_quote(name)} export bitmap filename {_quote(image)} size 2400 1600")
            it.command(f"plot {_quote(name)} export datafile filename {_quote(datafile)}")
            for path in (image, datafile):
                if not path.is_file() or path.stat().st_size == 0:
                    raise ValueError("Missing native Plot export: " + str(path))
            after = _state(it, plan)
            if before != after:
                raise ValueError("Physical state or histories changed during restore-only rendering")
            receipt.update(before=before, after=after, exports=[str(image), str(datafile)], state_unchanged=True)
            receipt["artifact_verification"] = _verify_render_artifact(plan, receipt["composition"], datafile, solve_receipt)
        else:
            raise ValueError("Unsupported module phase")
        receipt["state"] = "completed"
        record_recovery()
        mark("completed")
        print("MODULE_RESULT " + json.dumps({"receipt": str(receipt_path), "state": "completed"}))
    except BaseException as exc:
        if plan.get("code_stage") != "loading_stop" and not isinstance(exc, Exception):
            raise
        receipt.update(state="interrupted" if isinstance(exc, KeyboardInterrupt) else "failed", error=str(exc))
        record_recovery()
        _write(receipt_path, receipt)
        raise
    finally:
        os.chdir(old_cwd)




def _loading_callback_registry(it, directory):
    from itasca_mcp_bridge.utils.command_log import capture_engine_console

    sink = io.StringIO()
    with capture_engine_console(sink, str(directory / "callbacks")):
        it.command("fish list callbacks")
    text = sink.getvalue()
    path = directory / "callback-list.txt"
    path.write_text(text, encoding="utf-8")
    lines = [line for line in text.splitlines() if re.search(r"\badd_crack\b", line)]
    if len(lines) != 1 or "bond_break" not in text:
        raise ValueError("Need exactly one official add_crack/bond_break callback")
    return {"source": str(path), "add_crack_registration_count": len(lines)}


def _loading_stop_reason(*, halt_seen, cycle_delta, cycle_limit, elapsed, clock_remaining):
    # A latched official return wins if the final allowed step also exhausts a budget.
    if halt_seen:
        return "official_postpeak_stop"
    if cycle_delta >= cycle_limit:
        return "cycle_budget_exhausted"
    if elapsed >= clock_remaining:
        return "clock_budget_exhausted"
    return "interrupted"


def _solve_rock_loading(it, plan, receipt, mark):
    """The 3D loading branch of the existing tracked module executor."""
    from . import rocktesting_adapter as adapter
    from .softbonded_runtime import _registry

    root = Path(plan["run_dir"])
    started = time.monotonic()
    ledger = dict(plan.get("resume_ledger") or {"warmup_completed": 0, "cumulative_cycles": 0,
                                               "elapsed_seconds": 0.0, "trial_plan_id": plan["plan_id"]})
    if plan["start_mode"] == "baseline":
        receipt["baseline_identity"] = adapter.loading_identity(it, plan, initialized=False)
        if plan.get("event_window"):
            receipt["baseline_material_inspection"] = adapter.inspect_loading_baseline(it, plan)
        mark("baseline_initialization.enter")
        it.command(plan["initialization_commands"])
        it.command("[global peak_stress = 0.0]\n[global peak_fraction = 0.7]\n[global it29_halt_seen = 0]\n"
                   "fish define it29_loadhalt\n"
                   "  local decision = loadhalt_wall\n"
                   "  it29_halt_seen = decision\n"
                   "  it29_loadhalt = decision\nend")
        it.command("history interval " + str(plan["history_interval"]))
        receipt["initialization_performed"] = True
        mark("baseline_initialization.done")
    else:
        if _state(it, plan, require_nonempty=False) != plan["resume_state"]:
            raise ValueError("Resume changed physical/reference/peak/history state")
        receipt.update(initialization_performed=False, resume_state_verified=True)
    collector = None
    display_update_applied = False
    try:
        # PFC 9.00.184 crashed while listing event callbacks after the Python
        # PB collector was installed. Audit the official FISH callback first.
        mark("callback_registry.enter")
        receipt["callback_registry"] = _loading_callback_registry(it, root)
        mark("callback_registry.done")
        if plan.get("event_window"):
            from . import pb_event_provider as pb
            if plan["start_mode"] != "baseline" and plan.get("collector_kind") != pb.NATIVE_KIND:
                raise ValueError("Python PB window resume is unsupported; collector cannot be silently replaced")
            contacts = sum(c.model() == "linearpbond" for c in it.contact.list())
            if contacts > plan["event_budget"]:
                raise ValueError("Initial PB contacts exceed the explicit event budget")
            mark("collector.install.enter")
            window_class = pb.NativeFishWindow if plan.get("collector_kind") == pb.NATIVE_KIND else pb.Window
            collector = window_class(it, plan["event_window"], event_budget=plan["event_budget"])
            if plan["start_mode"] == "resume":
                # Replace only the native function definition; retain geometry,
                # histories, counters, reference state and existing payloads.
                it.command("program call " + _quote(root / "fracture.fis") + " suppress")
                it.command("fish callback remove add_crack event bond_break")
                it.command("fish callback add add_crack event bond_break")
                collector.reopen(plan)
            else:
                collector.install()
            mark("collector.install.done", resumed_existing_window=plan["start_mode"] == "resume")
            if plan["start_mode"] == "baseline":
                for key in pb.KEYS:
                    it.command("fish history name '" + plan["monitor_bindings"][key]["history_name"] + "' " + key)
            receipt["event_window_installation"] = {"cycle": int(it.cycle()), "initial_pb_contacts": contacts,
                "installed_before_first_loading_cycle": plan["start_mode"] == "baseline", "event_budget": plan["event_budget"],
                "resumed_existing_window": plan["start_mode"] == "resume", "original_window_start_cycle": collector.start_cycle}
            mark("history_registration.done", registered_histories=len(pb.KEYS))
        initial = _state(it, plan, require_nonempty=False)
        mark("initial_state.done", cycle=initial["cycle"])
        mark("history_registry.enter")
        receipt["native_history_registry"] = _registry(it, root, plan["monitor_bindings"])
        mark("history_registry.done")
        before_cycle = int(it.cycle())
        remaining = plan["cycle_limit"]
        projected = initial["observed_points"] + len(plan["monitor_bindings"]) * (math.ceil(remaining / plan["history_interval"]) + 2)
        if projected > plan["history_point_budget"]:
            raise ValueError("Projected cumulative loading histories exceed the bounded observer")
        if plan.get("display_update_interval") == 1000 and plan.get("collector_kind") == pb.NATIVE_KIND:
            it.command("model update-interval 1000")
            display_update_applied = True
            receipt["display_update_policy"] = {"during_loading_cycles": 1000, "restore_cycles": 100,
                "history_interval_unchanged": plan["history_interval"], "restored": False}
        initialized_path = root / "initialized.sav"
        it.command("model save " + _quote(initialized_path))
        receipt.update(initialized_before_load=initial, initialized_checkpoint=str(initialized_path),
                       initialized_checkpoint_sha256=_digest(initialized_path))
        from .gui_plot import present_engine_plot

        receipt["live_plot"] = {"presentation": present_engine_plot(it, "system", "ball", require_model=True)}
        mark("loading.enter", budget=remaining, warmup_completed=ledger["warmup_completed"])
        warmup = min(adapter.WARMUP_CYCLES - ledger["warmup_completed"], remaining)
        warmup_start = int(it.cycle())
        caught = None
        try:
            if warmup:
                try:
                    it.command("model cycle " + str(warmup))
                finally:
                    ledger["warmup_completed"] += int(it.cycle()) - warmup_start
            used = int(it.cycle()) - before_cycle
            clock_remaining = max(0.0, plan["stage_clock_seconds"] - ledger["elapsed_seconds"] - (time.monotonic() - started))
            if used < remaining and ledger["warmup_completed"] == adapter.WARMUP_CYCLES and clock_remaining > 0:
                # Reset only the per-segment result latch; preserve the actual trial peak.
                it.command("[it29_halt_seen = 0]")
                command = f"model solve cycles {remaining-used} clock {clock_remaining/60.0:.12g} fish-halt it29_loadhalt"
                receipt["solve_command"] = command
                mark("official_halt.enter", remaining_cycles=remaining-used, clock_minutes=clock_remaining/60.0)
                it.command(command)
                mark("official_halt.returned")
        except BaseException as exc:
            caught = exc
        # Close before the complete boundary observer, including interrupted solves.
        if collector is not None:
            if plan.get("collector_kind") == pb.NATIVE_KIND:
                mark("native_window.freeze.enter")
                collector.freeze()
                mark("native_window.freeze.done")
                boundary = root / "loading-boundary-unverified.sav"
                mark("physical_boundary_save.enter", target=str(boundary))
                it.command("model save " + _quote(boundary))
                receipt["unverified_physical_boundary"] = {"path": str(boundary), "sha256": _digest(boundary),
                    "classification_verified": False, "not_final_checkpoint": True}
                mark("physical_boundary_save.done")
            mark("event_window.close.enter")
            packet = (collector.close("failed" if caught else "loading_boundary", progress=mark)
                      if plan.get("collector_kind") == pb.NATIVE_KIND else collector.close("failed" if caught else "loading_boundary"))
            mark("event_window.close.done", events=len(packet["events"]))
            _write(Path(plan["event_artifact"]), packet)
            receipt["event_artifact"] = {"path": plan["event_artifact"], "sha256": _digest(plan["event_artifact"]),
                                         "events": len(packet["events"]), "counts": packet["counts"]}
        # Once control returns, save the actual boundary even after an interrupted command.
        elapsed = time.monotonic() - started
        final = _state(it, plan, require_nonempty=False)
        delta = final["cycle"] - before_cycle
        if not 0 <= delta <= remaining:
            raise ValueError("Loading exceeded the admitted physical cycle budget")
        if not set(final.get("ball_ids", [])).issubset(initial.get("ball_ids", [])):
            raise ValueError("Loading introduced balls outside this source-bound trial")
        ledger.update(cumulative_cycles=ledger["cumulative_cycles"] + delta,
                      elapsed_seconds=ledger["elapsed_seconds"] + elapsed)
        halt_seen = final["globals"]["it29_halt_seen"] == 1
        reason = _loading_stop_reason(halt_seen=halt_seen, cycle_delta=delta, cycle_limit=remaining,
            elapsed=ledger["elapsed_seconds"], clock_remaining=plan["stage_clock_seconds"])
        if caught is not None:
            reason = "interrupted" if isinstance(caught, KeyboardInterrupt) else "failed"
        top, bottom = it.wall.find(1), it.wall.find(2)
        stress = 0.5 * (-float(top.force_contact()[2]) + float(bottom.force_contact()[2])) / final["globals"]["cross_sectional_area"]
        peak = final["globals"]["peak_stress"]
        if halt_seen and not (peak > 0 and abs(stress) < 0.7 * peak):
            raise ValueError("Latched official halt disagrees with its read-only physical postcondition")
        if plan.get("resume_state"):
            for key, old in plan["resume_state"]["histories"].items():
                if final["histories"][key]["samples"][:len(old["samples"])] != old["samples"]:
                    raise ValueError("Resume did not preserve the original history prefix")
        receipt.update(before=initial, after=final, cycle_delta=delta, loading_ledger=ledger,
            stop_reason=reason, official_halt_latched=halt_seen, current_stress_pa=stress,
            peak_stress_pa=peak, initialized=True, warmup_cycles=ledger["warmup_completed"],
            warmup_remaining=adapter.WARMUP_CYCLES-ledger["warmup_completed"],
            result_kind="official_ucs_postpeak_completion" if reason == "official_postpeak_stop" else "bounded_loading_checkpoint",
            clock_semantics={"solve_clock_unit": "minutes", "stage_elapsed_seconds": ledger["elapsed_seconds"],
                             "scope": "measured_loading_segments_including_warmup_and_observation", "hard_whole_task_deadline": False})
        if display_update_applied:
            it.command("model update-interval 100")
            display_update_applied = False
            receipt["display_update_policy"]["restored"] = True
        mark("checkpoint_save.enter", target=plan["checkpoint_path"])
        it.command("model save " + _quote(plan["checkpoint_path"]))
        receipt.update(checkpoint=plan["checkpoint_path"], checkpoint_sha256=_digest(plan["checkpoint_path"]))
        baseline = root / "authenticated-source-system.p3dat"
        it.command("plot 'system' export datafile filename " + _quote(baseline))
        receipt["source_plot_baseline"] = {"path": str(baseline), "sha256": _digest(baseline)}
        receipt["live_plot"] = {"presentation": present_engine_plot(it, "system", "ball", require_model=True)}
        mark("loading.boundary_saved", stop_reason=reason, cycle_delta=delta)
        if caught is not None:
            raise caught
    finally:
        try:
            if collector is not None and collector.active:
                packet = collector.close("failed_before_loading_boundary")
                _write(Path(plan["event_artifact"]), packet)
            elif collector is not None and getattr(collector, "failure_packet", None):
                _write(Path(plan["event_artifact"]), collector.failure_packet)
        finally:
            if display_update_applied:
                it.command("model update-interval 100")
                receipt["display_update_policy"]["restored"] = True
