"""Composition registration, snapshot pinning & render-variant repair sliced from module_manifest.py."""
from __future__ import annotations

import copy
import hashlib
import json
import re
import shutil
import uuid
from pathlib import Path

from . import module_manifest as _mm


def _composition_path(plan_id, request_id):
    if not re.fullmatch(r"[a-f0-9]{24}", plan_id) or not re.fullmatch(r"[a-f0-9]{24}", request_id):
        raise _mm.ModuleError("unknown_composition", "Invalid registered composition identity")
    return _mm.REGISTRY / (plan_id + ".composition-" + request_id + ".json")


def _composition_entry(plan, config):
    text = _mm.generated_variant_entry(plan, dict(config, preset_id="composition"))
    text = text.replace("importlib.reload(module_engine)",
                        "from itasca_geolab import module_capabilities\nimportlib.reload(module_capabilities)\nimportlib.reload(module_engine)")
    if plan.get("adapter") == "rocktesting3d":
        text = text.replace("importlib.reload(module_engine)", _mm._native_reload() + "importlib.reload(module_engine)")
    if plan.get("adapter") == "granular":
        text = text.replace("importlib.reload(module_engine)", "from itasca_geolab import granular_adapter\nimportlib.reload(granular_adapter)\nimportlib.reload(module_engine)")
    if plan.get("adapter") == "pb_event_probe":
        text = text.replace("importlib.reload(module_engine)", _mm._pb_reload() + "importlib.reload(module_engine)")
    return text.replace("# itasca-module-render:composition", "# itasca-module-composition:" + config["request_id"])


def _composition_pins(capabilities):
    from .. import module_capabilities

    files = {Path(__file__), Path(_mm.module_engine.__file__), Path(__file__).resolve().parents[1].joinpath("module_runtime.py"),
             Path(__file__).resolve().parents[1].joinpath("gui_plot.py"), Path(__file__).resolve().parents[1].joinpath("plot_composition.py"),
              Path(module_capabilities.__file__), module_capabilities.SOURCE_ADAPTERS,
              Path(__file__).resolve().parents[1].joinpath("native_plot_verification.py"), Path(__file__).resolve().parents[1].joinpath("plot_style_contract.py"), Path(__file__).resolve().parents[1].joinpath("semantic_selection.py"), Path(__file__).resolve().parents[1].joinpath("workflow_recovery.py")}
    if any(cap["case_id"] in {"softbonded", "rocktesting"} and cap["dimension"] == "3d" for cap in capabilities.values()):
        files.update(Path(__file__).resolve().parents[1].joinpath(name + ".py") for name in ("softbonded_adapter", "softbonded_runtime", "softbonded_plot", "native_plot_layout", "native_3d_plot", "rocktesting_adapter"))
    files.update(Path(cap["source"]["descriptor"]) for cap in capabilities.values())
    if any(cap["id"].startswith("pb_bond_break_") for cap in capabilities.values()):
        files.update(Path(__file__).resolve().parents[1].joinpath(name + ".py") for name in ("pb_event_provider", "pb_event_stage"))
    if any(cap["case_id"] == "granular" for cap in capabilities.values()):
        files.add(Path(__file__).resolve().parents[1].joinpath("granular_adapter.py"))
    return {str(p.resolve()): _mm.digest(p) for p in files}


def register_composition(plan_id, spec):
    """Register a free source-bound declaration, never arbitrary engine code."""
    from ..module_capabilities import select
    from ..plot_composition import composition_requirements

    plan = _mm.load_plan(plan_id, for_checkpoint=True)
    solved_path, solved = _mm.completed_checkpoint(plan)
    generation = _mm.digest(Path(plan["checkpoint_path"]))
    if generation != solved.get("checkpoint_sha256"):
        raise _mm.ModuleError("checkpoint_incomplete", "Composition requires this unchanged completed checkpoint")
    if not isinstance(spec, dict) or set(spec) - {"schema_version", "plot_name", "curves", "panels", "model", "canvas_size", "layout", "style"}:
        raise _mm.ModuleError("invalid_composition", "Composition accepts only declarative chart/model/layout/style fields")
    request = copy.deepcopy(spec)
    request.pop("plot_name", None)
    if "panels" in request:
        if not isinstance(request["panels"], list) or not request["panels"]:
            raise _mm.ModuleError("invalid_composition", "panels must be a non-empty list")
        for i, panel in enumerate(request["panels"]):
            if not isinstance(panel, dict) or not isinstance(panel.get("curves"), list):
                raise _mm.ModuleError("invalid_composition", f"panels[{i}] must be an object with a curves list")
    elif not isinstance(request.get("curves"), list):
        raise _mm.ModuleError("invalid_composition", "curves must be a list")
    # Internal IDs and output names are not budget identities. Normalize them
    # before validating resources so renaming cannot mint another request.
    panels = request.get("panels")
    groups = [panel.get("curves", []) for panel in panels] if isinstance(panels, list) else [request.get("curves", [])]
    count = 0
    explicit_modes = set()
    if isinstance(panels, list):
        panel_aliases = {panel.get("id"): "panel_" + str(i + 1) for i, panel in enumerate(panels)}
        slots = request.get("layout", {}).get("slots")
        if isinstance(slots, list):
            for slot in slots:
                if isinstance(slot, dict) and slot.get("panel_id") in panel_aliases:
                    slot["panel_id"] = panel_aliases[slot["panel_id"]]
        for i, panel in enumerate(panels):
            panel["id"] = "panel_" + str(i + 1)
    for group in groups:
        for index, curve in enumerate(group):
            if not isinstance(curve, dict):
                raise _mm.ModuleError("invalid_composition", f"curves[{index}] must be a declarative object")
            count += 1
            curve["id"] = "curve_" + str(count)
            if "mode" in curve:
                explicit_modes.add(curve["id"])
            curve.setdefault("mode", "history")
    defaults = _mm.default_plot("unused")
    if plan.get("adapter") in {"softbonded", "rocktesting3d", "pb_event_probe"}:
        from ..softbonded_plot import DEFAULT_LAYOUT, DEFAULT_STYLE
        defaults.update(model={"items": ["native_system"]}, layout=copy.deepcopy(DEFAULT_LAYOUT), style=copy.deepcopy(DEFAULT_STYLE))
    for key in ("model", "canvas_size", "layout", "style"):
        if key not in request:
            request[key] = copy.deepcopy(defaults[key])
        elif isinstance(request[key], dict) and not (key == "layout" and request[key].get("kind") != defaults[key].get("kind")):
            request[key] = {**defaults[key], **request[key]}
    requirements = composition_requirements(request)
    capabilities = select(plan, requirements["quantity_ids"])
    for key in requirements["history_quantity_ids"]:
        if capabilities[key]["sampling_kind"] != "history":
            raise _mm.ModuleError("snapshot_not_history", "Snapshot cannot be used as a retrospective curve: " + key)
    for key in requirements["snapshot_quantity_ids"]:
        if capabilities[key]["sampling_kind"] != "snapshot":
            raise _mm.ModuleError("history_not_snapshot", "Snapshot text needs an actual snapshot provider: " + key)
    for group in groups:
        for curve in group:
            for axis in ("x", "y"):
                cap = capabilities.get(curve.get(axis))
                if cap:
                    from ..plot_style_contract import default_display_sign, default_display_unit
                    curve.setdefault(axis + "_unit", cap["unit"] if curve["id"] in explicit_modes and curve["mode"] == "history" else default_display_unit(curve[axis], cap))
                    curve.setdefault(axis + "_sign", default_display_sign(curve[axis], cap))
            if curve["id"] not in explicit_modes and any(curve.get(a) in capabilities and curve[a + "_unit"] != capabilities[curve[a]]["unit"] for a in ("x", "y")):
                curve["mode"] = "table"
            if plan.get("adapter") in {"softbonded", "rocktesting3d", "pb_event_probe"} and curve.get("y") in capabilities:
                from ..plot_style_contract import display_quantity_label
                curve.setdefault("label", display_quantity_label(curve["y"], capabilities[curve["y"]], curve["y_unit"]))
            else:
                curve.setdefault("label", curve["y"])
    requirements = composition_requirements(request)
    semantic = {"selection": plan["selection"], "request": copy.deepcopy(request),
                "bindings": {key: {k: cap[k] for k in ("case_id", "dimension", "unit", "sign", "object", "component", "sampling_kind", "provider", "source")}
                             for key, cap in capabilities.items()}}
    request_id = hashlib.sha256(json.dumps(semantic, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()[:24]
    config_path = _composition_path(plan_id, request_id)
    if config_path.exists():
        return load_composition(plan_id, request_id)
    output = Path(plan["run_dir"]) / "compositions" / request_id
    output.mkdir(parents=True, exist_ok=False)
    request["plot_name"] = "composition_" + request_id
    config = {"schema_version": 1, "request_id": request_id, "plan_id": plan_id, "preset_id": None,
              "directory": str(output), "config_path": str(config_path), "entry_script": str(output / "module-render.py"),
              "receipt_path": str(output / "render-receipt.json"), "request": request,
              "semantic": semantic, "capabilities": capabilities, "requirements": requirements,
              "plan_sha256": _mm.digest(Path(plan["plan_path"])), "checkpoint_sha256": generation,
              "source_receipt_sha256": _mm.digest(solved_path), "allow_table_write": requirements["requires_table_write"],
              "scope": "restore_only_composition", "ttl_figure": "composition:" + request_id,
              "authorization_ref": str(_mm.SIDECAR.parent / (
                  "work/itasca-softbonded-modules-20261114/composition-authorization.json" if plan.get("adapter") in {"softbonded", "rocktesting3d"}
                  else "work/itasca-granular-modules-20261114/composition-authorization.json" if plan.get("adapter") == "granular"
                  else "work/itasca-module-runtime-20261113/reusable-modules/composition-authorization.json")),
              "pins": _composition_pins(capabilities)}
    if plan.get("adapter") == "rocktesting3d":
        config["authorization_ref"] = (plan["adoption_authorization_ref"] if plan.get("code_stage") == "adopt_current" else
            str(_mm.SIDECAR.parent / ("work/itasca-pfc-it29-20261114/stage-contract.md" if plan.get("code_stage") == "loading_stop" or plan.get("loading_trial_restore") else "work/itasca-pfc-it28-20261114/stage-contract.md")))
        baseline = solved.get("source_plot_baseline")
        if not baseline or _mm.digest(Path(baseline["path"])) != baseline["sha256"]:
            raise _mm.ModuleError("source_plot_baseline_missing", "Need this restore's authenticated native source")
        config["source_plot_baseline"] = baseline
    if plan.get("adapter") == "pb_event_probe":
        config["authorization_ref"] = str(_mm.SIDECAR.parent / "work/itasca-pfc-it30-20261114/stage-contract.md")
        baseline = solved.get("source_plot_baseline")
        if not baseline or _mm.digest(Path(baseline["path"])) != baseline["sha256"]:
            raise _mm.ModuleError("source_plot_baseline_missing", "Need the PB probe's authenticated source Plot")
        config["source_plot_baseline"] = baseline
    if plan.get("adapter") == "softbonded" and plan.get("active_binding_authorization_ref"):
        config["authorization_ref"] = plan["active_binding_authorization_ref"]
        scope = _mm.read_json(Path(config["authorization_ref"]))
        if request.get("layout", {}).get("kind") in {"native_3d_bands", "native_3d_slots"}:
            baseline = scope.get("source_plot_baseline")
            if not baseline or _mm.digest(Path(baseline["path"])) != baseline["sha256"]:
                raise _mm.ModuleError("source_plot_baseline_missing", "New native bands require the unchanged authenticated source Plot baseline")
            config["source_plot_baseline"] = baseline
            config["authorization_sha256"] = _mm.digest(Path(config["authorization_ref"]))
    Path(config["entry_script"]).write_text(_composition_entry(plan, config), encoding="utf-8")
    config["entry_sha256"] = _mm.digest(Path(config["entry_script"]))
    _mm.module_engine._write(config_path, config)
    return plan, config


def composition_snapshot(plan, request_id):
    """Read an exact historical declaration, without selecting today's catalog.

    This establishes frozen identity only, not current executable pins. Source
    drift still blocks load_composition/run/render through their original gates.
    """
    from ..plot_composition import composition_requirements

    path = _composition_path(plan["plan_id"], request_id)
    config = _mm.read_json(path)
    semantic = config["semantic"]
    request = copy.deepcopy(config["request"])
    request.pop("plot_name", None)
    identity = hashlib.sha256(json.dumps(semantic, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()[:24]
    keys = ("case_id", "dimension", "unit", "sign", "object", "component", "sampling_kind", "provider", "source")
    bindings = {key: {name: cap[name] for name in keys} for key, cap in config["capabilities"].items()}
    output = Path(plan["run_dir"]) / "compositions" / request_id
    checkpoint = _mm.read_json(_mm.completed_receipt_path(plan))
    if (config["plan_id"] != plan["plan_id"] or config["request_id"] != request_id or identity != request_id
            or config.get("preset_id") is not None or semantic["selection"] != plan["selection"]
            or request != semantic["request"] or bindings != semantic["bindings"]
            or config["requirements"] != composition_requirements(config["request"])
            or set(config["capabilities"]) != set(config["requirements"]["quantity_ids"])
            or Path(config["directory"]).resolve() != output.resolve()
            or Path(config["config_path"]).resolve() != path.resolve()
            or config["plan_sha256"] != _mm.digest(Path(plan["plan_path"]))
            or checkpoint.get("state") != "completed" or checkpoint.get("run_id") != plan["run_id"]
            or config["checkpoint_sha256"] != checkpoint.get("checkpoint_sha256")
            or config["source_receipt_sha256"] != _mm.digest(_mm.completed_receipt_path(plan))):
        raise _mm.ModuleError("composition_identity_conflict", "Historical request no longer matches its frozen plan/declaration/checkpoint")
    return config


def load_composition(plan_id, request_id):
    from ..plot_composition import composition_requirements
    from ..module_capabilities import select

    plan = _mm.load_plan(plan_id, for_checkpoint=True)
    path = _composition_path(plan_id, request_id)
    config = _mm.read_json(path)
    output = Path(plan["run_dir"]) / "compositions" / request_id
    if (config["plan_id"] != plan_id or config["request_id"] != request_id
            or Path(config["directory"]).resolve() != output.resolve()
            or Path(config["config_path"]).resolve() != path.resolve()
            or Path(config["entry_script"]).resolve() != (output / "module-render.py").resolve()
            or Path(config["receipt_path"]).resolve() != (output / "render-receipt.json").resolve()
            or config["plan_sha256"] != _mm.digest(Path(plan["plan_path"]))
            or config["checkpoint_sha256"] != _mm.digest(Path(plan["checkpoint_path"]))
            or config["source_receipt_sha256"] != _mm.digest(_mm.completed_receipt_path(plan))):
        raise _mm.ModuleError("composition_changed", "Composition no longer binds its original plan/checkpoint/output")
    if not Path(config["authorization_ref"]).is_file():
        raise _mm.ModuleError("composition_scope_missing", "Registered composition scope reference is missing")
    if config.get("authorization_sha256") and _mm.digest(Path(config["authorization_ref"])) != config["authorization_sha256"]:
        raise _mm.ModuleError("composition_scope_changed", "Frozen composition authorization changed")
    semantic = copy.deepcopy(config["semantic"])
    request = copy.deepcopy(config["request"])
    request.pop("plot_name", None)
    if request != semantic["request"] or hashlib.sha256(json.dumps(semantic, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()[:24] != request_id:
        raise _mm.ModuleError("composition_changed", "Immutable semantic request differs from its identity")
    required = composition_requirements(config["request"])
    selected = select(plan, required["quantity_ids"])
    effective_pins = config["pins"]
    repair_path = path.with_suffix(".repair.json")
    if repair_path.is_file():
        repair = _mm.read_json(repair_path)
        remaining_normal = repair.get("budget_mode") == "remaining_normal_attempt" and repair.get("extra_attempts") == 0
        if (repair.get("budget_mode") not in {None, "remaining_normal_attempt"}
                or (repair.get("budget_mode") == "remaining_normal_attempt" and not remaining_normal)):
            raise _mm.ModuleError("repair_changed", "Repair budget mode and attempt count disagree")
        selection = plan["selection"]
        expected_case = "module:" + ":".join(selection[k] for k in ("case_id", "dimension", "material", "test"))
        reviewed = (repair.get("rejected_task_id") and Path(repair.get("review_ref", "")).is_file()
                    and repair.get("rejected_outcome") == "completed_render_rejected_by_review")
        known_failed = False
        if repair.get("failed_task_id") and Path(repair.get("failed_job_receipt", "")).is_file():
            failed_job = _mm.read_json(Path(repair["failed_job_receipt"]))
            known_failed = (failed_job.get("state") == "failed" and not failed_job.get("result_completed")
                and failed_job.get("task_id") == repair["failed_task_id"]
                and failed_job.get("steps", {}).get("status", {}).get("status") == "failed"
                and failed_job.get("case_workflow", {}).get("plan_id") == plan_id
                and failed_job.get("case_workflow", {}).get("request_id") == request_id)
        if remaining_normal and (repair.get("case") != expected_case or not (reviewed or known_failed)):
            raise _mm.ModuleError("repair_changed", "Remaining normal attempt needs the same case and archived terminal failure or explicit review")
        if (repair.get("variant_sha256") != _mm.digest(path) or repair.get("generation") != config["checkpoint_sha256"]
                or repair.get("figure") != config["ttl_figure"] or (repair.get("extra_attempts") != 1 and not remaining_normal)
                or not Path(repair.get("authorization_ref", "").split("#", 1)[0]).is_file()
                or set(repair.get("pins", {})) != set(config["pins"])):
            raise _mm.ModuleError("repair_changed", "Composition repair must preserve its original request, SAV and single allowance")
        retry_path = path.with_suffix(".entry-retry.json")
        if retry_path.is_file():
            retry = _mm.read_json(retry_path)
            if (retry.get("variant_sha256") != _mm.digest(path) or retry.get("repair_sha256") != _mm.digest(repair_path)
                    or retry.get("plan_id") != plan_id or retry.get("request_id") != request_id
                    or retry.get("generation") != config["checkpoint_sha256"]
                    or not Path(retry.get("authorization_ref", "")).is_file()
                    or _mm.digest(Path(retry["archived_job"])) != retry["archived_job_sha256"]
                    or set(retry.get("pins", {})) != set(config["pins"])):
                raise _mm.ModuleError("entry_retry_changed", "Entry-failure retry identity or archived evidence changed")
            repair = {**repair, "entry_retry": retry}
            effective_pins = retry["pins"]
        else:
            effective_pins = repair["pins"]
        config["single_repair"] = repair
    if required != config["requirements"] or selected != config["capabilities"] or _composition_pins(selected) != effective_pins:
        raise _mm.ModuleError("composition_source_changed", "Composition source descriptors/providers/compiler changed")
    if config["allow_table_write"] is not required["requires_table_write"]:
        raise _mm.ModuleError("composition_changed", "Table capability differs from the declared request")
    entry = Path(config["entry_script"])
    if entry.read_text(encoding="utf-8") != _composition_entry(plan, config) or _mm.digest(entry) != config["entry_sha256"]:
        raise _mm.ModuleError("entry_changed", "Registered composition entry changed")
    return plan, config


def composition_retry_key(dispatch, base_key):
    """One explicit second attempt only after a durable known task failure."""
    prior = dispatch["phases"].get(base_key)
    if not prior:
        return base_key
    data = prior.get("response", {}).get("data", {})
    directory = data.get("directory")
    if not directory:
        raise _mm.ModuleError("already_attempted", "Prior composition dispatch has no durable task receipt; observe, never resubmit")
    receipt = _mm.read_json(Path(directory) / "run.json")
    if (receipt.get("state") != "failed" or not receipt.get("task_id") or receipt.get("result_completed")
            or receipt.get("execution_result") == "unknown"
            or receipt.get("steps", {}).get("status", {}).get("status") not in {"failed", "interrupted"}):
        raise _mm.ModuleError("already_attempted", "Only a known terminal failed composition task can use its second attempt")
    retry = base_key + ":attempt:2"
    if retry in dispatch["phases"]:
        raise _mm.ModuleError("already_attempted", "Composition already has its two dispatch intents")
    return retry


def register_render_variant(plan_id: str, preset_id: str) -> tuple[dict, dict]:
    """Bind one named render request to an unchanged completed checkpoint."""
    from ..plot_composition import build_plot_preset

    config_path = _mm._variant_path(plan_id, preset_id)
    if config_path.is_file():
        return load_render_variant(plan_id, preset_id)
    plan = _mm.load_plan(plan_id, for_checkpoint=True)
    source_receipt = Path(plan["run_dir"]) / "solve-receipt.json"
    solved = _mm.read_json(source_receipt)
    generation = _mm.digest(Path(plan["checkpoint_path"]))
    if solved.get("state") != "completed" or generation != solved.get("checkpoint_sha256"):
        raise _mm.ModuleError("checkpoint_incomplete", "A render preset needs the completed unchanged checkpoint")
    plot_name = "module_" + plan_id + "_" + preset_id
    request = build_plot_preset(preset_id, plot_name)
    if "render" not in request["preset"]["applicable_phases"]:
        raise _mm.ModuleError("preset_phase_unsupported", "Preset cannot be used for restore-only rendering")
    output = Path(plan["run_dir"]) / "plots" / preset_id
    output.mkdir(parents=True, exist_ok=False)
    variant = {"schema_version": 1, "plan_id": plan_id, "preset_id": preset_id,
               "config_path": str(config_path), "directory": str(output), "request": request,
               "entry_script": str(output / "module-render.py"), "receipt_path": str(output / "render-receipt.json"),
               "plan_sha256": _mm.digest(Path(plan["plan_path"])), "checkpoint_sha256": generation,
               "source_receipt": str(source_receipt), "source_receipt_sha256": _mm.digest(source_receipt),
               "parent_implementation_drift": plan.get("checkpoint_import_implementation_drift", []),
               "allow_table_write": request["preset"]["requires_table_write"] is True,
               "scope": "restore_only_preset", "ttl_figure": "monitor-composition"}
    variant["pins"] = {str(p.resolve()): _mm.digest(p) for p in (
        Path(__file__), Path(_mm.module_engine.__file__), Path(__file__).resolve().parents[1].joinpath("module_runtime.py"),
        Path(__file__).resolve().parents[1].joinpath("gui_plot.py"),
        Path(__file__).resolve().parents[1].joinpath("plot_composition.py"), Path(__file__).resolve().parents[1].joinpath("native_plot_verification.py"),
        Path(__file__).resolve().parents[1].joinpath("plot_style_contract.py"), Path(__file__).resolve().parents[1].joinpath("semantic_selection.py"), Path(__file__).resolve().parents[1].joinpath("workflow_recovery.py"))}
    Path(variant["entry_script"]).write_text(_mm.generated_variant_entry(plan, variant), encoding="utf-8")
    variant["entry_sha256"] = _mm.digest(Path(variant["entry_script"]))
    _mm.module_engine._write(config_path, variant)
    return plan, variant


def authorize_render_variant_repair(plan_id: str, preset_id: str | None, *, authorization_ref: str,
                                    failed_job_receipt: str, reason: str, failed_task_id: str | None = None,
                                    request_id: str | None = None, review_ref: str | None = None,
                                    rejected_task_id: str | None = None, use_remaining_attempt: bool = False) -> dict:
    """Explicit operator action: one extra attempt, same snapshot/preset/output.

    Approval is declared by the operator, never inferred from the failure. The
    original variant/pins and failed receipts remain immutable and archived.
    """
    if not Path(authorization_ref.split("#", 1)[0]).is_file() or not reason.strip():
        raise _mm.ModuleError("repair_authorization_required", "A resolvable explicit approval and reason are required")
    plan = _mm.load_plan(plan_id, for_checkpoint=True)
    config_path = _composition_path(plan_id, request_id) if request_id else _mm._variant_path(plan_id, preset_id)
    variant = _mm.read_json(config_path)
    binding_path = config_path.with_suffix(".repair.json")
    if binding_path.exists():
        raise _mm.ModuleError("repair_already_authorized", "This variant already has its single repair authorization")
    job_path = Path(failed_job_receipt)
    job = _mm.read_json(job_path)
    stage_path = Path(variant["receipt_path"])
    stage = _mm.read_json(stage_path)
    admission = job.get("case_workflow", {})
    task_id = failed_task_id or rejected_task_id
    known_failure = (job.get("state") == "failed" and not job.get("result_completed") and stage.get("state") == "failed"
                     and job.get("steps", {}).get("status", {}).get("status") == "failed")
    reviewed_rejection = (request_id and review_ref and Path(review_ref).is_file() and job.get("state") == "completed"
                         and job.get("result_completed") and stage.get("state") == "completed"
                         and job.get("steps", {}).get("status", {}).get("status") == "completed")
    if (not (known_failure or reviewed_rejection) or job.get("task_id") != task_id or not task_id
            or admission.get("plan_id") != plan_id or admission.get("preset_id") != preset_id
            or (request_id and admission.get("request_id") != request_id)
            or Path(admission.get("receipt_path", "")).resolve() != stage_path.resolve()
            or variant["checkpoint_sha256"] != _mm.digest(Path(plan["checkpoint_path"]))):
        raise _mm.ModuleError("repair_failure_mismatch", "Repair needs a known terminal failed task or explicitly reviewed rejected render and unchanged SAV")
    selection = plan["selection"]
    case = "module:" + ":".join(selection[k] for k in ("case_id", "dimension", "material", "test"))
    figure = variant["ttl_figure"] if request_id else "monitor-composition"
    if use_remaining_attempt:
        if not (reviewed_rejection or known_failure) or not request_id:
            raise _mm.ModuleError("repair_review_required", "Remaining normal attempt requires a terminal failed composition or explicit completed-composition review")
        from ..case_workflow import reserve
        try:
            available = reserve(case, [(figure, variant["checkpoint_sha256"])], consume=False)
        except ValueError as exc:
            raise _mm.ModuleError("repair_budget_unavailable", "No remaining normal render attempt") from exc
        if len(available) != 1 or available[0].get("hop") != 2:
            raise _mm.ModuleError("repair_budget_unavailable", "Repair can consume only the original second normal attempt")
    repair_id = uuid.uuid4().hex[:12]
    archive = Path(variant["directory"]) / (("review-rejected-" if reviewed_rejection else "failed-") + task_id)
    archive.mkdir(exist_ok=False)
    shutil.copyfile(config_path, archive / "variant.json")
    shutil.copyfile(job_path, archive / "job-run.json")
    for source in Path(variant["directory"]).iterdir():
        if source.is_file():
            shutil.copyfile(source, archive / source.name)
    binding = {"repair_id": repair_id, "authorization_ref": authorization_ref,
               "authorization_ref_status": "declared_by_operator", "reason": reason,
               "archive": str(archive),
               "case": case,
               "figure": figure, "generation": variant["checkpoint_sha256"],
               "variant_sha256": _mm.digest(config_path), "pins": {name: _mm.digest(Path(name)) for name in variant["pins"]},
               "original_hops_preserved": True, "extra_attempts": 0 if use_remaining_attempt else 1}
    if use_remaining_attempt:
        binding["budget_mode"] = "remaining_normal_attempt"
    binding.update({"rejected_task_id": task_id, "review_ref": review_ref, "rejected_outcome": "completed_render_rejected_by_review"}
                   if reviewed_rejection else {"failed_task_id": task_id, "failed_job_receipt": str(archive / "job-run.json")})
    _mm.module_engine._write(binding_path, binding)
    return binding


def load_render_variant(plan_id: str, preset_id: str) -> tuple[dict, dict]:
    from ..plot_composition import build_plot_preset

    plan = _mm.load_plan(plan_id, for_checkpoint=True)
    path = _mm._variant_path(plan_id, preset_id)
    variant = _mm.read_json(path)
    expected_directory = Path(plan["run_dir"]) / "plots" / preset_id
    if (variant["plan_id"] != plan_id or variant["preset_id"] != preset_id
            or Path(variant["config_path"]).resolve() != path.resolve()
            or Path(variant["directory"]).resolve() != expected_directory.resolve()
            or Path(variant["entry_script"]).resolve() != (expected_directory / "module-render.py").resolve()
            or Path(variant["receipt_path"]).resolve() != (expected_directory / "render-receipt.json").resolve()
            or Path(variant["source_receipt"]).resolve() != (Path(plan["run_dir"]) / "solve-receipt.json").resolve()
            or variant["plan_sha256"] != _mm.digest(Path(plan["plan_path"]))):
        raise _mm.ModuleError("variant_changed", "Render variant does not match its registered plan/output paths")
    solved = _mm.read_json(Path(plan["run_dir"]) / "solve-receipt.json")
    if (solved.get("state") != "completed" or variant["checkpoint_sha256"] != solved.get("checkpoint_sha256")
            or _mm.digest(Path(plan["checkpoint_path"])) != variant["checkpoint_sha256"]
            or _mm.digest(Path(variant["source_receipt"])) != variant["source_receipt_sha256"]):
        raise _mm.ModuleError("checkpoint_changed", "Render preset cannot change the source checkpoint/receipt generation")
    request = build_plot_preset(preset_id, "module_" + plan_id + "_" + preset_id)
    if variant["request"] != request or "render" not in request["preset"]["applicable_phases"]:
        raise _mm.ModuleError("variant_changed", "Registered preset differs from the reviewed preset provider")
    if variant["allow_table_write"] is not (request["preset"]["requires_table_write"] is True):
        raise _mm.ModuleError("variant_changed", "Table write capability differs from the named preset")
    required_pins = {str(p.resolve()) for p in (Path(__file__), Path(_mm.module_engine.__file__),
        Path(__file__).resolve().parents[1].joinpath("module_runtime.py"), Path(__file__).resolve().parents[1].joinpath("gui_plot.py"),
        Path(__file__).resolve().parents[1].joinpath("plot_composition.py"), Path(__file__).resolve().parents[1].joinpath("native_plot_verification.py"),
        Path(__file__).resolve().parents[1].joinpath("plot_style_contract.py"), Path(__file__).resolve().parents[1].joinpath("semantic_selection.py"),
        Path(__file__).resolve().parents[1].joinpath("workflow_recovery.py"))}
    if set(variant["pins"]) != required_pins:
        raise _mm.ModuleError("variant_changed", "Render variant implementation pin set changed")
    repair_path = path.with_suffix(".repair.json")
    if repair_path.is_file():
        repair = _mm.read_json(repair_path)
        if (repair.get("variant_sha256") != _mm.digest(path) or repair.get("generation") != variant["checkpoint_sha256"]
                or repair.get("extra_attempts") != 1 or set(repair.get("pins", {})) != required_pins
                or not Path(repair.get("authorization_ref", "").split("#", 1)[0]).is_file()):
            raise _mm.ModuleError("repair_changed", "Single repair binding differs from the unchanged variant/snapshot")
        variant["single_repair"] = repair
    for name, expected in variant.get("single_repair", {}).get("pins", variant["pins"]).items():
        if _mm.digest(Path(name)) != expected:
            raise _mm.ModuleError("source_changed", "Render variant implementation changed: " + name)
    script = Path(variant["entry_script"])
    if _mm.digest(script) != variant["entry_sha256"] or script.read_text(encoding="utf-8") != _mm.generated_variant_entry(plan, variant):
        raise _mm.ModuleError("entry_changed", "Render preset entry changed")
    return plan, variant
