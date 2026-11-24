"""Explain actual module selections without engine access or historical reselection.

The frozen composition identity check mirrors module_manifest's existing semantic
identity contract. This checks internal binding consistency, not admission/pins,
checkpoint contents, GUI visibility, or measured runtime availability.
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

from .module_capabilities import CapabilityError, select
from .plot_composition import build_plot_preset, composition_requirements, _scale
from .plot_style_contract import default_display_sign, default_display_unit

_IDENTITY_FIELDS = (
    "case_id",
    "dimension",
    "unit",
    "sign",
    "object",
    "component",
    "sampling_kind",
    "provider",
    "source",
)


def _identity(plan, selected, request, variant):
    identity = {
        "plan_id": plan.get("plan_id"),
        "run_id": plan.get("run_id"),
        "request_id": None,
        "preset_id": None,
        "checkpoint_generation": None,
        "verification": "plan_only",
    }
    if variant is None:
        return identity
    if not isinstance(variant, dict) or variant.get("plan_id") != plan.get("plan_id"):
        raise CapabilityError("semantic_identity_mismatch", "Variant belongs to a different plan")
    if request != variant.get("request"):
        raise CapabilityError("semantic_identity_mismatch", "Explain the exact frozen variant request")
    if variant.get("request_id"):
        semantic = variant.get("semantic", {})
        normalized = copy.deepcopy(request)
        normalized.pop("plot_name", None)
        projected = {key: {field: cap[field] for field in _IDENTITY_FIELDS} for key, cap in selected.items()}
        expected = {"selection": plan["selection"], "request": normalized, "bindings": projected}
        request_id = hashlib.sha256(
            json.dumps(expected, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        ).hexdigest()[:24]
        if (
            semantic != expected
            or variant.get("request_id") != request_id
            or variant.get("capabilities") != selected
            or variant.get("preset_id") is not None
            or variant.get("requirements") != composition_requirements(request)
        ):
            raise CapabilityError("semantic_identity_mismatch", "Frozen request, bindings or semantic identity differ")
        identity.update(request_id=request_id, verification="frozen_semantic_identity")
    elif variant.get("preset_id"):
        preset_id = variant["preset_id"]
        if request != build_plot_preset(preset_id, request.get("plot_name")):
            raise CapabilityError("semantic_identity_mismatch", "Preset request differs from its named definition")
        identity.update(preset_id=preset_id, verification="preset_definition_only")
    else:
        raise CapabilityError("semantic_identity_mismatch", "Variant has no supported frozen request identity")
    generation = variant.get("checkpoint_sha256")
    original = plan.get("import_checkpoint_sha256")
    if original is not None and generation != original:
        raise CapabilityError("semantic_identity_mismatch", "Variant generation differs from the imported plan")
    identity["checkpoint_generation"] = generation
    return identity


def _reference(cap):
    source = cap.get("source", {})
    if isinstance(source, dict) and source.get("reference_state"):
        return {**copy.deepcopy(source["reference_state"]), "formula": source.get("formula"), "source": copy.deepcopy(source)}
    formula = source.get("strain_formula") if isinstance(source, dict) else None
    component = cap.get("component")
    if cap["id"].startswith("granular.strain.") and formula in {"initial_length", "mean_length"}:
        expressions = {
            "initial_length": {"xx": "(wlx-lx0)/lx0", "yy": "(wly-ly0)/ly0"},
            "mean_length": {"xx": "2*(wlx-lx0)/(wlx+lx0)", "yy": "2*(wly-ly0)/(wly+ly0)"},
        }
        return {
            "status": "source_defined_not_measured",
            "definition": formula,
            "formula": "wexx+weyy" if component == "volume" else expressions[formula].get(component),
            "symbols": ["lx0", "ly0"],
            "source": copy.deepcopy(source),
        }
    if cap.get("provider", {}).get("getter") == "disp_y":
        return {
            "status": "unknown",
            "definition": "Engine wall displacement origin; reset time is not bound",
            "source": copy.deepcopy(source),
        }
    return {"status": "not_declared", "source": copy.deepcopy(source)}


def _binding_matches(plan, key, cap):
    if (
        cap.get("case_id") != plan["selection"]["case_id"]
        or cap.get("dimension") != plan["selection"]["dimension"]
        or cap.get("stage") != plan["stage_id"]
    ):
        return False
    if cap.get("sampling_kind") != "history":
        return True
    bound = plan.get("monitor_bindings", {}).get(key)
    if not bound or cap.get("provider", {}).get("name") != bound.get("history_name"):
        return False
    if any(cap.get(field) != bound.get(field) for field in ("unit", "sign", "object", "stage")):
        return False
    # Existing RT descriptors use scalar for a count; its runtime binding uses
    # not_applicable. Both mean no directional component, not an axis change.
    components = {cap.get("component"), bound.get("component")}
    if len(components) > 1 and components != {"scalar", "not_applicable"}:
        return False
    source, declared = cap.get("source", {}), bound.get("source_details", {})
    if not isinstance(source, dict) or not declared:
        return False
    if bound.get("object") == "bond_break_window":
        # Event windows use a shared provider schema, not a legacy monitor-card
        # JSON pointer. Preserve the entire declared window/source identity.
        return (plan.get("adapter") in {"pb_event_probe", "rocktesting3d"} and source == declared
                and source.get("event_window") == plan.get("event_window")
                and source.get("callback_schema") == 1
                and source.get("fish") == key
                and cap.get("provider", {}).get("kind") == "history")
    for field in ("descriptor", "file"):
        if Path(source.get(field, "")).name != Path(declared.get(field, "")).name:
            return False
    if source.get("descriptor") != declared.get("descriptor"):
        return False
    pointer = source.get("pointer", "")
    expected = declared.get("pointer", "")
    if not expected or (pointer != expected and not pointer.startswith(expected + "/outputs/")):
        return False
    symbol = source.get("fish", cap.get("official_symbol"))
    if symbol != declared.get("fish"):
        return False
    if plan.get("source_branch") is not None:
        if source.get("branch") != plan["source_branch"] or source != declared:
            return False
    return True


def _roles(request):
    roles = {}
    if request is None:
        return roles
    requirements = composition_requirements(request)
    for curve in requirements["curves"]:
        for axis in ("x", "y"):
            if curve[axis] != "step":
                roles.setdefault(curve[axis], set()).add("curve_" + axis)
    for key in requirements["snapshot_quantity_ids"]:
        roles.setdefault(key, set()).add("snapshot_text")
    return roles


def _unmet(plan, key, code, reason, cap=None, requested_sampling=None):
    actions = []
    if cap and cap.get("sampling_kind") == "snapshot" and plan.get("plan_id"):
        actions.append(
            {
                "tool": "itasca_module_runtime",
                "arguments": {"action": "observe", "plan_id": plan["plan_id"], "quantity_ids": [key]},
                "effect": "read_current_snapshot",
                "satisfies_requested_history": False,
                "preconditions": ["matching idle module GUI instance"],
                "auto_execute": False,
            }
        )
    return {
        "quantity": key,
        "code": code,
        "reason": reason,
        "requested_sampling": requested_sampling,
        "available_sampling": cap.get("sampling_kind") if cap else None,
        "next_actions": actions,
    }


def explain_selection(plan, selected, *, request=None, variant=None, scope="declared_selection"):
    """Explain exact selected capabilities; never discover/reselect old records.

    variant must be the same config returned by manifest register/load (or a
    frozen historical config for historical scope). Internal identity is checked
    here; existing manifest admission still owns files, pins, generation and TTL.
    """
    if variant is not None and request is None:
        request = variant.get("request")
    identity = _identity(plan, selected, request, variant)
    roles = _roles(request)
    display_uses = {}
    if request:
        groups = request.get("panels") or [{"id": c.get("id"), "curves": [c]} for c in request.get("curves", [])]
        for panel in groups:
            for curve in panel.get("curves", []):
                for axis in ("x", "y"):
                    key = curve.get(axis)
                    if key not in selected:
                        continue
                    cap = selected[key]
                    target = curve.get(axis + "_sign", default_display_sign(key, cap))
                    display_uses.setdefault(key, []).append({"panel": panel.get("id"), "curve": curve.get("id"),
                        "axis": axis, "source_sign": cap["sign"], "display_sign": target,
                        "source_unit": cap["unit"],
                        "unit": curve.get(axis + "_unit", cap["unit"]), "mode": curve.get("mode", "history"),
                        "scale": _scale(cap["unit"], curve.get(axis + "_unit", cap["unit"]), cap["sign"], target),
                        "native_sign_reversal": target != cap["sign"] and curve.get("mode", "history") == "history",
                        "raw_history_changed": False})
    unmet, quantities = [], []
    for key in sorted(set(roles) - set(selected)):
        unmet.append(
            _unmet(plan, key, "quantity_not_registered", "No actual selected capability for requested quantity")
        )
    for key, cap in selected.items():
        if key != cap.get("id") or not _binding_matches(plan, key, cap):
            unmet.append(
                _unmet(
                    plan,
                    key,
                    "binding_source_mismatch",
                    "Selection differs from the bound plan family/stage/source/history",
                    cap,
                )
            )
        kind = cap.get("sampling_kind")
        usage = roles.get(key, set())
        if usage & {"curve_x", "curve_y"} and kind != "history":
            unmet.append(
                _unmet(
                    plan,
                    key,
                    "snapshot_not_history",
                    "No registered retrospective history; snapshot cannot satisfy a curve",
                    cap,
                    "history",
                )
            )
        if "snapshot_text" in usage and kind != "snapshot":
            unmet.append(
                _unmet(
                    plan,
                    key,
                    "history_not_snapshot",
                    "Snapshot text requires its actual snapshot provider",
                    cap,
                    "snapshot",
                )
            )
        row = {
            field: copy.deepcopy(cap.get(field))
            for field in (
                "id",
                "unit",
                "sign",
                "object",
                "component",
                "sampling_kind",
                "provider",
                "source",
                "availability",
            )
        }
        row.update(
            display_uses=display_uses.get(key, []),
            roles=sorted(usage),
            history_name=cap.get("provider", {}).get("name") if kind == "history" else None,
            reference_state=_reference(cap),
            selected_because=[
                "actual_selected_binding",
                "requested_quantity" if not usage else "requested_composition_role",
            ],
        )
        if request is None:
            row["default_display_sign"] = default_display_sign(key, cap)
            row["default_display_unit"] = default_display_unit(key, cap)
        if "object_definition" in cap:
            row["object_definition"] = copy.deepcopy(cap["object_definition"])
        elif cap.get("provider", {}).get("wall_id") is not None:
            row["object_definition"] = {"family": cap.get("object"), "id": cap["provider"]["wall_id"]}
        quantities.append(row)
    return {
        "schema_version": 1,
        "scope": scope,
        "identity": identity,
        "selection": {
            "family": plan["selection"]["case_id"],
            "dimension": plan["selection"]["dimension"],
            "branch": plan.get("source_branch", copy.deepcopy(plan["selection"])),
            "stage": plan["stage_id"],
            "adapter": plan.get("adapter", "module_runtime"),
        },
        "quantities": quantities,
        "unmet": unmet,
        "selection_valid": not unmet,
        "compiler_readiness": "requires_actual_context_and_original_compiler",
        "availability_semantics": "Declared binding only; not measured availability or current GUI state",
    }


def explain_plan(plan, *, scope="declared_plan"):
    """Project the plan's own frozen monitor_bindings, without catalog access."""
    selected = {}
    for key, binding in plan.get("monitor_bindings", {}).items():
        selected[key] = {
            "id": key,
            "case_id": plan["selection"]["case_id"],
            "dimension": plan["selection"]["dimension"],
            "stage": binding.get("stage"),
            **{field: copy.deepcopy(binding.get(field)) for field in ("unit", "sign", "object", "component")},
            "sampling_kind": "history",
            "provider": {"kind": "history", "name": binding.get("history_name")},
            "source": copy.deepcopy(binding.get("source_details", {})),
            "availability": {
                "status": "declared_in_frozen_plan",
                "reason": "Historical registration; no fresh engine observation",
            },
        }
    return explain_selection(plan, selected, scope=scope)


def resolve_request(plan, spec):
    """Check requested selection and sampling; preserve the submitted spec.

    Successful selection does not replace compiler/resource/admission validation.
    No registration, dispatch, sampling, file or budget write is performed.
    """
    requirements = composition_requirements(spec)
    selected, unavailable = {}, []
    for key in requirements["quantity_ids"]:
        try:
            selected.update(select(plan, [key]))
        except CapabilityError as exc:
            unavailable.append(_unmet(plan, key, exc.code, str(exc)))
    explanation = explain_selection(plan, selected, request=spec)
    # Selection errors carry the exact catalog reason; replace generic missing
    # rows for those same keys rather than claiming two different causes.
    failed_ids = {item["quantity"] for item in unavailable}
    explanation["unmet"] = [item for item in explanation["unmet"] if item["quantity"] not in failed_ids] + unavailable
    explanation["selection_valid"] = not explanation["unmet"]
    valid = explanation["selection_valid"]
    return {
        "selected": selected,
        "requirements": requirements,
        "spec": copy.deepcopy(spec) if valid else None,
        "explanation": explanation,
        "next_action": {
            "tool": "itasca_module_runtime",
            "arguments": {"action": "render", "plan_id": plan["plan_id"], "composition": copy.deepcopy(spec)},
            "preconditions": [
                "completed unchanged checkpoint",
                "normal render admission",
                "original compiler validation",
            ],
            "effect": "restore_and_render",
            "auto_execute": False,
        }
        if valid
        else None,
    }
