"""Imported Granular checkpoints: source-bound histories and four-wall reads.

No initialization, FISH evaluation, history purge, cycle or solve is performed.
"""

from __future__ import annotations

import json
import ast
import os
import math
import re
from pathlib import Path

SOURCES = Path(__file__).with_name("granular_sources.json")


def sources():
    return json.loads(SOURCES.read_text(encoding="utf-8"))


def monitor_bindings(branch):
    document = sources()
    if branch not in document["profiles"]:
        raise ValueError("Unknown Granular source branch")
    profile = document["profiles"][branch]
    root = Path(document["official_root"])
    registrations = {}
    for name in profile["registration_files"]:
        text = (root / name).read_text(encoding="utf-8-sig")
        for number, symbol in re.findall(r"(?m)^\s*fish history name ['\"]([^'\"]+)['\"]\s+(\w+)\s*$", text):
            registrations[symbol] = (number, name)
    result = {}
    for key, definition in profile["history"].items():
        symbol = definition["symbol"]
        if symbol not in registrations:
            raise ValueError("Official branch no longer registers " + symbol)
        number, registration = registrations[symbol]
        result[key] = {"history_name": number, "quantity": key, "object": "four_wall_vessel",
            "component": definition["component"], "unit": definition["unit"], "sign": definition["sign"],
            "stage": profile["stage"], "sampling_kind": "history",
            "source": str(root / definition["source_file"]) + ":" + symbol,
            "source_details": {"descriptor": str(SOURCES), "pointer": "/profiles/" + branch + "/history/" + key,
                "file": str(root / definition["source_file"]), "fish": symbol,
                "registration_file": str(root / registration), "registration_name": number,
                "branch": branch, "strain_formula": profile["strain_formula"]}}
    return result


def identity(engine):
    walls = []
    vertices = []
    for wall in engine.wall.list():
        walls.append({"id": int(wall.id()), "name": wall.name(),
                      "position": [float(wall.pos_x()), float(wall.pos_y())],
                      "contact_force": [float(wall.force_contact_x()), float(wall.force_contact_y())]})
        vertices.extend([[float(v.pos_x()), float(v.pos_y())] for v in wall.vertices()])
    walls.sort(key=lambda row: row["id"])
    if len(walls) != 4 or {w["name"] for w in walls} != set(sources()["wall_names"]):
        raise ValueError("Granular requires the four actual named vessel walls")
    named = {w["name"]: w for w in walls}
    width = named["vesselRight"]["position"][0] - named["vesselLeft"]["position"][0]
    height = named["vesselTop"]["position"][1] - named["vesselBottom"]["position"][1]
    if width <= 0 or height <= 0:
        raise ValueError("Invalid four-wall vessel dimensions")
    balls = list(engine.ball.list())
    if not balls:
        raise ValueError("Granular checkpoint has no balls")
    xs, ys, rs = [float(b.pos_x()) for b in balls], [float(b.pos_y()) for b in balls], [float(b.radius()) for b in balls]
    bbox = [min(x-r for x, r in zip(xs, rs)), max(x+r for x, r in zip(xs, rs)),
            min(y-r for y, r in zip(ys, rs)), max(y+r for y, r in zip(ys, rs))]
    if vertices:
        bbox = [min(bbox[0], min(v[0] for v in vertices)), max(bbox[1], max(v[0] for v in vertices)),
                min(bbox[2], min(v[1] for v in vertices)), max(bbox[3], max(v[1] for v in vertices))]
    return {"cycle": int(engine.cycle()), "ball_count": len(balls), "walls": walls,
            "wall_ids": [w["id"] for w in walls], "width": width, "height": height, "bbox": bbox,
            "current_wall_stress": {
                "xx": .5*(named["vesselLeft"]["contact_force"][0]-named["vesselRight"]["contact_force"][0])/height,
                "yy": .5*(named["vesselBottom"]["contact_force"][1]-named["vesselTop"]["contact_force"][1])/width}}


def state(engine, plan, require_nonempty=True, progress=None):
    from .module_engine import _samples

    result = identity(engine)
    result["histories"] = _samples(engine, plan, require_nonempty=require_nonempty, progress=progress)
    result["globals"] = {key: engine.fish.get(key) for key in
                         ("filename", "ballFriction", "wallFriction", "lx0", "ly0", "rate", "target")}
    validate_state(result, plan["source_branch"])
    return result


def validate_state(state, branch):
    expected = monitor_bindings(branch)
    histories = state["histories"]
    if set(histories) != set(expected):
        raise ValueError("Imported checkpoint histories do not match the official branch")
    total = sum(len(v["samples"]) for v in histories.values())
    if total > 50000:
        raise ValueError("Imported source histories exceed the bounded total point budget")
    for key, binding in expected.items():
        if any(histories[key].get(field) != binding[field] for field in ("history_name", "stage", "source", "unit", "sign")):
            raise ValueError("History branch/source binding mismatch: " + key)
    keys = ("granular.strain.xx", "granular.strain.yy", "granular.strain.volume")
    rows = [histories[k]["samples"] for k in keys]
    steps = [pair[0] for pair in rows[0]]
    if not steps or any([pair[0] for pair in v["samples"]] != steps for v in histories.values()):
        raise ValueError("Granular histories must have matching actual sample steps")
    if steps[-1] > state["cycle"]:
        raise ValueError("History samples exceed the current model cycle")
    if any(abs(x[1]+y[1]-v[1]) > 1e-10 for x, y, v in zip(*rows)):
        raise ValueError("Official volume strain does not equal xx+yy at all observed steps")
    reference = state["globals"]
    lx0, ly0 = float(reference["lx0"]), float(reference["ly0"])
    if not all(math.isfinite(v) and v > 0 for v in (lx0, ly0)):
        raise ValueError("Missing valid branch strain reference lengths")
    width, height = state["width"], state["height"]
    current = ((width-lx0)/lx0, (height-ly0)/ly0) if branch == "biaxial" else (
        2*(width-lx0)/(width+lx0), 2*(height-ly0)/(height+ly0))
    # A source sample need not coincide with the final cycle. This check only
    # distinguishes the source branch, not fictitious exact endpoint equality.
    if state["cycle"]-steps[-1] > 10 or any(abs(v[-1][1]-wanted) > 2e-5 for v, wanted in zip(rows[:2], current)):
        raise ValueError("Saved endpoint does not support the declared strain branch")


def catalog(plan=None):
    matching = bool(plan and plan.get("adapter") == "granular")
    branch = plan["source_branch"] if matching else "biaxial"
    declared = monitor_bindings(branch)
    result = []
    for key, binding in declared.items():
        bound = plan["monitor_bindings"].get(key) if matching else None
        valid = bound == binding
        result.append({"id": key, "case_id": "granular", "dimension": "2d", "product": "pfc2d",
            "unit": binding["unit"], "sign": binding["sign"], "object": binding["object"],
            "component": binding["component"], "stage": binding["stage"] if matching else None,
            "sampling_kind": "history", "provider": {"kind": "history", "name": binding["history_name"]},
            "source": binding["source_details"], "definition": binding["source"],
            "availability": {"status": "probe_required" if matching and valid else "binding_source_mismatch" if matching else "not_applicable",
                             "reason": "Official profile registration and strain formula require the matching imported checkpoint"}})
    return result


def certify_import(engine, plan):
    """Observe an already restored SAV and retain the actual restoration proof."""
    from .module_engine import _digest, _write

    root = Path(plan["run_dir"])
    receipt = {"phase": "import", "state": "running", "run_id": plan["run_id"],
               "origin": "existing_checkpoint", "solve_or_cycle_submitted": False,
               "initialization_performed": False, "engine_pid": os.getpid()}
    target = root / "import-receipt.json"
    _write(target, receipt)
    try:
        proof = json.loads(Path(plan["restore_receipt"]).read_text(encoding="utf-8-sig"))
        envelope = proof["response"]["structuredContent"]
        restored = envelope["data"]
        commands = [node.args[0].value for node in ast.walk(ast.parse(proof["request"]["arguments"]["code"]))
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "command"
                    and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)]
        expected = "model restore '" + str(Path(plan["checkpoint_path"])).replace("\\", "/") + "'"
        if (not envelope.get("ok") or commands != [expected]
                or restored["bridge_instance"]["pid"] != os.getpid()):
            raise ValueError("Import requires the actual successful restore of this exact SAV in this PID")
        if _digest(Path(plan["checkpoint_path"])) != plan["import_checkpoint_sha256"]:
            raise ValueError("Source SAV changed after import registration")
        current = state(engine, plan)
        inspection = json.loads(Path(plan["inspection_ref"]).read_text(encoding="utf-8-sig"))
        if current["cycle"] != inspection["cycle"] or current["ball_count"] != inspection["ball_count"] or current["walls"] != inspection["walls"]:
            raise ValueError("Current identity differs from the inspected restored checkpoint")
        for item in current["histories"].values():
            if inspection.get("history_labels", {}).get(item["history_name"]) != item["source_details"]["fish"]:
                raise ValueError("Observed native history label differs from the official branch registration")
            if item["samples"] != inspection["histories"][item["history_name"]]["samples"]:
                raise ValueError("Current history differs from the restored inspection")
        receipt.update(state="completed", after=current, checkpoint=plan["checkpoint_path"],
                       checkpoint_sha256=plan["import_checkpoint_sha256"], validated_import=True,
                       source_branch=plan["source_branch"], restore_receipt=plan["restore_receipt"],
                       historical_provenance_ref=plan["historical_provenance_ref"],
                       inspection_ref=plan["inspection_ref"], stage_id=plan["stage_id"])
        _write(target, receipt)
        return {"state": "completed", "receipt": str(target), "cycle": current["cycle"],
                "ball_count": current["ball_count"], "history_counts": {key: len(value["samples"]) for key,value in current["histories"].items()},
                "current_wall_stress": current["current_wall_stress"], "origin": "existing_checkpoint",
                "solve_or_cycle_submitted": False}
    except Exception as exc:
        receipt.update(state="failed", error=str(exc))
        _write(target, receipt)
        raise
