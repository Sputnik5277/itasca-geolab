"""Source-bound SoftBonded final-state observations; no commands or FISH calls.

The host owns restore admission, checkpoint hashes, import receipts and merging
explicit read groups. This module cannot restore, initialize, solve or render.
"""

from __future__ import annotations

import copy
import json
import math
import os
import re
from pathlib import Path

SOURCES = Path(__file__).with_name("softbonded_sources.json")


class SoftBondedError(ValueError):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code, self.details = code, details


def sources():
    return json.loads(SOURCES.read_text(encoding="utf-8"))


def _profile(branch):
    document = sources()
    if branch not in document["profiles"]:
        raise SoftBondedError("unsupported_branch", "No reviewed SoftBonded source branch", branch=branch)
    return document, document["profiles"][branch]


def monitor_bindings(branch="triax-p10000"):
    document, profile = _profile(branch)
    root = Path(document["official_root"])
    for name, anchors in profile["source_anchors"].items():
        text = (root / name).read_text(encoding="utf-8-sig")
        if any(anchor not in text for anchor in anchors):
            raise SoftBondedError("source_changed", "Official branch definition changed", file=str(root / name))
    result = {}
    for key, quantity in profile["quantities"].items():
        registration = root / quantity["registration_file"]
        text = registration.read_text(encoding="utf-8-sig")
        declarations = dict(re.findall(r"(?m)^\s*fish history name ['\"]([^'\"]+)['\"]\s+(\w+)\s*$", text))
        name = quantity["history_name"]
        if declarations.get(name) != name:
            raise SoftBondedError("source_changed", "Official history registration differs", quantity=key)
        details = {
            "descriptor": str(SOURCES),
            "pointer": "/profiles/" + branch + "/quantities/" + key,
            "file": str(root / quantity["definition_file"]),
            "fish": name,
            "registration_file": str(registration),
            "registration_name": name,
            "physical_lines": quantity["physical_lines"],
            "branch": branch,
            "pc": profile["pc"],
        }
        if ".strain." in key:
            details.update(reference_state=copy.deepcopy(profile["reference_state"]), formula=quantity["formula"])
        else:
            details.update(
                definition=profile["stress_definition"],
                measure_id=1,
                volume_correction="measurement_sphere_volume / periodic_domain_volume",
            )
        result[key] = {
            "history_name": name,
            "quantity": key,
            **{field: quantity[field] for field in ("object", "component", "unit", "sign")},
            "stage": profile["stage"],
            "sampling_kind": "history",
            "source": details["file"] + ":" + name,
            "source_details": details,
        }
    return result


def catalog(plan=None):
    owns_plan = bool(plan and plan.get("adapter") == "softbonded")
    branch = plan.get("source_branch", "triax-p10000") if owns_plan else "triax-p10000"
    declared = monitor_bindings(branch)
    matching = bool(
        plan
        and plan.get("adapter") == "softbonded"
        and plan.get("product") == "pfc3d"
        and plan.get("selection", {}).get("case_id") == "softbonded"
        and plan.get("selection", {}).get("dimension") == "3d"
    )
    result = []
    for key, bound in declared.items():
        valid = bool(
            matching and plan.get("stage_id") == bound["stage"] and plan.get("monitor_bindings", {}).get(key) == bound
        )
        result.append(
            {
                "id": key,
                "case_id": "softbonded",
                "dimension": "3d",
                "product": "pfc3d",
                **{field: bound[field] for field in ("object", "component", "unit", "sign", "sampling_kind")},
                "object_definition": {
                    "family": bound["object"],
                    "boundary": "periodic",
                    **({"source_measure_id": 1} if ".stress." in key else {}),
                },
                "stage": bound["stage"] if matching else None,
                "provider": {"kind": "history", "name": bound["history_name"]},
                "source": copy.deepcopy(bound["source_details"]),
                "definition": bound["source"],
                "reference_state": copy.deepcopy(
                    bound["source_details"].get("reference_state", {"status": "not_applicable"})
                ),
                "availability": {
                    "status": "probe_required"
                    if valid
                    else "binding_source_mismatch"
                    if matching
                    else "not_applicable",
                    "reason": "Source registration is declared; actual history requires an observation",
                },
            }
        )
    return result


def _finite(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise SoftBondedError("invalid_value", "Expected a finite numeric value", field=label)
    return float(value)


def identity(engine):
    before = int(engine.cycle())
    if int(engine.dim()) != 3:
        raise SoftBondedError("unsupported_dimension", "SoftBonded requires a 3D engine")
    low, high = engine.domain_min(), engine.domain_max()
    bounds = [[_finite(low[i], "domain_min"), _finite(high[i], "domain_max")] for i in range(3)]
    lengths = [hi - lo for lo, hi in bounds]
    raw_conditions = {axis: engine.domain_condition(axis) for axis in ("x", "y", "z")}
    # PFC3D 9.00.184 returns "Periodic" (captured IT26 C/0014), while
    # documentation and our canonical payload use lower-case names.
    conditions = {axis: value.casefold() if isinstance(value, str) else None for axis, value in raw_conditions.items()}
    if any(length <= 0 for length in lengths) or set(conditions.values()) != {"periodic"}:
        raise SoftBondedError("model_identity_mismatch", "Need a positive 3D periodic domain")
    balls = list(engine.ball.list())
    walls = list(engine.wall.list())
    measure = engine.measure.find(1)
    if not balls or walls or measure is None:
        raise SoftBondedError("model_identity_mismatch", "Need balls, no walls and measurement sphere 1")
    positions = [
        [_finite(getattr(ball, "pos_" + axis)(), "ball.position") for axis in ("x", "y", "z")] for ball in balls
    ]
    radii = [_finite(ball.radius(), "ball.radius") for ball in balls]
    if any(radius <= 0 for radius in radii):
        raise SoftBondedError("model_identity_mismatch", "Ball radii must be positive")
    bbox = [min(pos[i] - radius for pos, radius in zip(positions, radii)) for i in range(3)]
    bbox += [max(pos[i] + radius for pos, radius in zip(positions, radii)) for i in range(3)]
    required = ("tag", "pc", "strain_rate", "Lx0", "Ly0", "Lz0")
    try:
        globals_ = {name: engine.fish.get(name) for name in required}
    except Exception as exc:
        raise SoftBondedError("symbol_unregistered", "Required branch/reference scalar is absent") from exc
    optional_errors = {}
    for name in (
        "servo_do_z",
        "servo_ts_xx",
        "servo_ts_yy",
        "servo_ts_zz",
        "servo_zrate",
        "emax",
        "peak_frac",
        "s_zz_min",
        "s_xx",
        "s_yy",
        "s_zz",
    ):
        try:
            value = engine.fish.get(name)
            if value is not None and not isinstance(value, (str, bool, int, float)):
                raise ValueError("Not a JSON scalar")
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError("Non-finite stored scalar")
            globals_[name] = value
        except Exception as exc:
            globals_[name] = None
            optional_errors[name] = str(exc)
    if int(engine.cycle()) != before:
        raise SoftBondedError("model_advanced", "Model cycle changed during identity observation")
    return {
        "cycle": before,
        "engine_pid": os.getpid(),
        "dimension": "3d",
        "ball_count": len(balls),
        "wall_ids": [],
        "domain_bounds": bounds,
        "domain_lengths": dict(zip(("x", "y", "z"), lengths)),
        "domain_conditions": conditions,
        "domain_conditions_raw": raw_conditions,
        "extent_evidence": "independent_SDK_domain_min_max",
        "measure_id": int(measure.id()),
        "measure_radius": _finite(measure.radius(), "measure.radius"),
        "bbox": bbox,
        "globals": globals_,
        "optional_scalar_errors": optional_errors,
        "stored_scalar_semantics": "Saved FISH scalars; not freshly evaluated current stress functions",
    }


def validate_state(state, plan):
    _, profile = _profile(plan["source_branch"])
    if (
        plan.get("adapter") != "softbonded"
        or plan.get("product") != "pfc3d"
        or plan.get("selection", {}).get("case_id") != "softbonded"
        or plan.get("selection", {}).get("dimension") != "3d"
        or plan.get("stage_id") != profile["stage"]
    ):
        raise SoftBondedError("binding_source_mismatch", "Plan does not identify the reviewed SoftBonded final stage")
    values = state["globals"]
    if (
        values.get("tag") != profile["tag"]
        or _finite(values.get("pc"), "pc") != profile["pc"]
        or _finite(values.get("strain_rate"), "strain_rate") != profile["strain_rate"]
    ):
        raise SoftBondedError("branch_identity_mismatch", "Actual tag, confinement or strain rate differs")
    for axis in ("x", "y", "z"):
        if _finite(values.get("L" + axis + "0"), "reference_length") <= 0:
            raise SoftBondedError("invalid_reference_state", "Post-confinement reference lengths must be positive")
        if _finite(state.get("domain_lengths", {}).get(axis), "domain_length") <= 0:
            raise SoftBondedError("model_identity_mismatch", "Current domain lengths must be positive")
    if (
        state.get("dimension") != "3d"
        or state.get("ball_count", 0) <= 0
        or state.get("wall_ids") != []
        or state.get("measure_id") != 1
        or set(state.get("domain_conditions", {}).values()) != {"periodic"}
        or set(state.get("domain_conditions", {})) != {"x", "y", "z"}
    ):
        raise SoftBondedError("model_identity_mismatch", "State is not the periodic SoftBonded object")
    expected = monitor_bindings(plan["source_branch"])
    if plan.get("monitor_bindings") != expected:
        raise SoftBondedError("binding_source_mismatch", "Plan history bindings differ from their official source")
    histories = state.get("histories", {})
    if not histories or not set(histories) <= set(expected):
        raise SoftBondedError("quantity_not_registered", "Need a nonempty subset of the reviewed six quantities")
    steps = None
    for key, history in histories.items():
        if history.get("registered") is not True or any(
            history.get(field) != value for field, value in expected[key].items()
        ):
            raise SoftBondedError(
                "binding_source_mismatch", "Observed quantity source/units/reference differ", quantity=key
            )
        rows = history.get("samples")
        if not isinstance(rows, list) or not rows or len(rows) > 50000:
            raise SoftBondedError(
                "history_unregistered_or_empty", "Expected a bounded, nonempty registered history", quantity=key
            )
        for row in rows:
            if not isinstance(row, (list, tuple)) or len(row) != 2:
                raise SoftBondedError("invalid_history", "Expected step/value pairs", quantity=key)
            _finite(row[0], "sample_step")
            _finite(row[1], "sample_value")
        current_steps = [row[0] for row in rows]
        if (
            current_steps[0] < 0
            or any(b <= a for a, b in zip(current_steps, current_steps[1:]))
            or current_steps[-1] > state["cycle"]
        ):
            raise SoftBondedError(
                "invalid_history", "Sample steps must increase within the current cycle", quantity=key
            )
        if steps is not None and steps != current_steps:
            raise SoftBondedError("sample_alignment", "Requested histories do not share actual sample steps")
        steps = current_steps
        if ".strain." in key and current_steps[-1] == state["cycle"]:
            axis = history["component"][0]
            reference = values["L" + axis + "0"]
            expected_strain = (state["domain_lengths"][axis] - reference) / reference
            if not math.isclose(rows[-1][1], expected_strain, abs_tol=1e-9, rel_tol=1e-7):
                raise SoftBondedError(
                    "invalid_reference_state",
                    "Same-cycle strain contradicts actual domain/reference lengths",
                    quantity=key,
                )


def state(engine, plan, quantity_ids, *, max_points_per_history=50000, max_total_points=50000):
    """Read an explicit 1-2 quantity batch; shared host merges identity-matched groups."""
    if (
        not isinstance(quantity_ids, list)
        or not 1 <= len(quantity_ids) <= 2
        or len(set(quantity_ids)) != len(quantity_ids)
    ):
        raise SoftBondedError("invalid_quantities", "Select one or two unique quantities for this bounded read batch")
    if (
        not isinstance(max_points_per_history, int)
        or isinstance(max_points_per_history, bool)
        or not 1 <= max_points_per_history <= 50000
        or not isinstance(max_total_points, int)
        or isinstance(max_total_points, bool)
        or not 1 <= max_total_points <= 50000
    ):
        raise SoftBondedError("history_budget_exceeded", "Read limits may only narrow this adapter's bounds")
    declared = monitor_bindings(plan["source_branch"])
    if not set(quantity_ids) <= set(declared):
        raise SoftBondedError("quantity_not_registered", "Quantity is not in the reviewed SoftBonded profile")
    if plan.get("monitor_bindings") != declared:
        raise SoftBondedError("binding_source_mismatch", "Plan bindings differ; no history query dispatched")
    before = identity(engine)
    result = copy.deepcopy(before)
    histories, total = {}, 0
    for key in quantity_ids:
        binding = declared[key]
        try:
            raw = engine.history.get(binding["history_name"])
        except Exception as exc:
            raise SoftBondedError(
                "history_unregistered_or_empty", "Registered history cannot be read", quantity=key
            ) from exc
        if len(raw) == 0 or len(raw) > max_points_per_history:
            raise SoftBondedError(
                "history_unregistered_or_empty" if len(raw) == 0 else "history_budget_exceeded",
                "History is empty or exceeds its read bound",
                quantity=key,
            )
        total += len(raw)
        if total > max_total_points:
            raise SoftBondedError("history_budget_exceeded", "Explicit read batch exceeds its aggregate bound")
        rows = []
        for row in raw:
            if len(row) != 2:
                raise SoftBondedError("invalid_history", "Expected step/value pairs", quantity=key)
            rows.append([_finite(row[0], "sample_step"), _finite(row[1], "sample_value")])
        histories[key] = {**copy.deepcopy(binding), "samples": rows, "registered": True}
    result.update(
        histories=histories,
        quantity_ids=list(quantity_ids),
        observed_points=total,
        registration_evidence={
            "method": "SDK_history.get_by_name",
            "observed_names": [declared[key]["history_name"] for key in quantity_ids],
            "function_binding": "source_declared_requires_host_registry_inspection",
        },
        requested_subset_only=True,
    )
    validate_state(result, plan)
    after = identity(engine)
    if before != after:
        raise SoftBondedError("model_changed", "Identity changed during the read-only history batch")
    result["cycle_before"], result["cycle_after"] = before["cycle"], after["cycle"]
    return result
