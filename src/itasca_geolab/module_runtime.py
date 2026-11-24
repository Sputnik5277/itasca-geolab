"""MCP orchestration for descriptor-selected module runs on the existing GUI job."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import re
import uuid
from pathlib import Path
from typing import Literal

from fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from . import module_engine, module_manifest
from .module_manifest import ModuleError
from .terminology import standardize_error
from .workflow_recovery import attach_recovery, bound_stage_recovery, recovery_context, safe_recovery, stage_recovery


async def _call(mcp: FastMCP, name: str, arguments: dict) -> dict:
    tool = await mcp.get_tool(name)
    if tool is None:
        raise ModuleError("handler_missing", "Existing handler is not registered: " + name)
    result = (await tool.run(arguments)).structured_content
    if not isinstance(result, dict) or not isinstance(result.get("ok"), bool):
        raise ModuleError("invalid_handler_response", name + " returned no valid envelope")
    return result


def _semantic_plan(plan):
    try:
        from .semantic_selection import explain_plan
        return explain_plan(plan, scope="declared_plan")
    except Exception as exc:
        return {"scope": "declared_plan", "status": "unknown", "reason": "explanation_unavailable", "error": str(exc)[:160]}


def _semantic_variant(plan, variant, *, scope="frozen_request"):
    try:
        from .semantic_selection import explain_selection, resolve_request
        selected = variant.get("capabilities")
        if selected is None:
            # Named presets declare current resources; they have no composition
            # semantic hash and cannot establish a historical composition ID.
            selected = resolve_request(plan, variant["request"])["selected"]
        return explain_selection(plan, selected, request=variant["request"], variant=variant, scope=scope)
    except Exception as exc:
        return {"scope": scope, "status": "unknown", "reason": "explanation_unavailable", "error": str(exc)[:160]}


def _historical_selection(plan, request_id):
    try:
        config = module_manifest.composition_snapshot(plan, request_id)
        result = _semantic_variant(plan, config, scope="historical_frozen_request")
        result["current_executability"] = "not_checked; original source pins still gate render"
        return result
    except Exception as exc:
        return {"scope": "historical_frozen_request", "status": "unknown", "selected_request_id": request_id,
                "reason": getattr(exc, "code", "frozen_request_unreadable"), "error": str(exc)[:160]}


def read_observation_artifact(plan, selected, reference, *, expected_engine_pid=None):
    """Read one exact checkpoint-bound packet, never choose a latest file.

    Old history-only packets can be recovered after stdout truncation by full
    checkpoint comparison. They do not establish a new/live observation time.
    """
    path = Path(reference).resolve()
    if (path.parent != Path(plan["run_dir"]).resolve()
            or not re.fullmatch(r"observations-[a-f0-9]{12}\.json", path.name)):
        raise ModuleError("observation_reference_invalid", "Use an exact observation artifact in this registered run")
    if not path.is_file() or path.stat().st_size > 16 * 1024 * 1024:
        raise ModuleError("observation_artifact_unavailable", "Observation artifact missing or exceeds the bounded read limit")
    packet = module_manifest.read_json(path)
    _, checkpoint = module_manifest.completed_checkpoint(plan)
    if (checkpoint.get("run_id") != plan["run_id"] or checkpoint.get("stage_id") != plan["stage_id"]
            or (plan.get("source_branch") is not None and checkpoint.get("source_branch") != plan["source_branch"])):
        raise ModuleError("observation_identity_mismatch", "Completed checkpoint belongs to another run/stage/branch")
    state = checkpoint["after"]
    legacy = packet.get("schema_version") is None
    if legacy:
        if set(packet) != {"observations"}:
            raise ModuleError("observation_identity_mismatch", "Unknown legacy observation shape")
    elif (packet.get("schema_version") != 1 or packet.get("plan_id") != plan["plan_id"]
            or packet.get("run_id") != plan["run_id"]
            or packet.get("observation_id") != path.stem.removeprefix("observations-")
            or packet.get("checkpoint_generation") != checkpoint["checkpoint_sha256"]
            or set(packet.get("quantity_ids", [])) != set(selected)):
        raise ModuleError("observation_identity_mismatch", "Observation plan/selection/generation differs from this call")
    observations = packet.get("observations")
    if (not isinstance(observations, list) or len(observations) != len(selected)
            or {o.get("quantity") for o in observations if isinstance(o, dict)} != set(selected)):
        raise ModuleError("observation_identity_mismatch", "Observation quantities are missing, duplicated or foreign")
    summaries = []
    for observed in observations:
        cap = selected[observed["quantity"]]
        binding = observed.get("binding") or {}
        if (not observed.get("ok") or observed.get("cycle") != state["cycle"]
                or observed.get("sampling_kind") != binding.get("sampling_kind")
                or any(binding.get(key) != cap.get(key) for key in ("unit", "sign", "object", "component", "sampling_kind"))
                or binding.get("stage") != plan["stage_id"] or binding.get("source_details") != cap.get("source")):
            raise ModuleError("observation_binding_mismatch", "Observed source/object/stage/units differ from the selected capability")
        item = copy.deepcopy(observed)
        if binding.get("sampling_kind") == "history":
            expected = state["histories"].get(observed["quantity"], {})
            rows = binding.get("samples")
            if (binding.get("history_name") != cap.get("provider", {}).get("name")
                    or rows != expected.get("samples") or not rows
                    or binding.get("source_details") != expected.get("source_details")
                    or observed.get("value_cycle") != rows[-1][0] or observed.get("value") != rows[-1][1]):
                raise ModuleError("observation_binding_mismatch", "History identity or complete samples differ from this checkpoint")
            item["sample_count"], item["last_sample"] = len(rows), rows[-1]
            item["binding"].pop("samples")
        elif legacy:
            raise ModuleError("observation_identity_mismatch", "Legacy snapshots have no bound invocation identity")
        item["samples_artifact"] = str(path)
        summaries.append(item)
    engine_identity = {"status": "unknown", "basis": "no_independent_engine_identity_for_historical_artifact"}
    if not legacy:
        reported = packet.get("engine_pid")
        if expected_engine_pid is not None:
            if (not isinstance(reported, int) or isinstance(reported, bool) or reported <= 0
                    or reported != expected_engine_pid):
                raise ModuleError("observation_identity_mismatch", "Observation engine PID differs from this call's bridge instance")
            engine_identity = {"status": "verified", "engine_pid": reported, "basis": "this_execute_code_bridge_instance"}
        else:
            engine_identity = {"status": "unverified", "engine_pid": None, "self_reported_engine_pid": reported,
                               "basis": "historical packet only; no current bridge observation"}
    return {"observations": summaries, "observation_ref": str(path), "engine_identity": engine_identity,
            "observation_scope": "checkpoint_bound_history_artifact" if legacy else "bound_observation_artifact",
            "live_current": "unknown", "observation_identity": None if legacy else {
                key: packet.get(key) for key in ("observation_id", "plan_id", "run_id", "checkpoint_generation")}}


def plan_view(plan: dict) -> dict:
    keys = ("plan_id", "run_id", "run_dir", "product", "stage_id", "selection", "start_mode",
            "completion_policy", "cycle_limit", "monitor_bindings", "solve_script", "render_script",
            "checkpoint_path", "evidence_status", "result_kind")
    return {**{k: plan[k] for k in keys}, "plot_request": plan["plot_request"],
            "case_id": plan.get("case_id") or plan["selection"]["case_id"],
            "adapter": plan.get("adapter", "official_recipe"),
            "recipe_module": plan.get("recipe_module", f"itasca_geolab.recipes.{plan['selection']['case_id']}"),
            "work_dir": plan.get("work_dir", str(Path(plan["run_dir"]).parent)),
            "source_assembly": {"identity": plan["assembly"]["identity"],
                                "source": plan["plot_context"]["assembly_source"]},
            "semantic_selection": _semantic_plan(plan),
            "origin": plan.get("origin", "computed_in_runtime"),
            "code_stage": plan.get("code_stage"),
            "stage_cycle_limit": plan.get("stage_cycle_limit"),
            "resume_with": None if plan.get("origin") == "imported_checkpoint" or plan.get("adapter") == "pb_event_probe" or (plan.get("event_window") and plan.get("collector_kind") != "native_fish_fracture_payload_v1") else {"start_mode": "resume", "checkpoint": plan["plan_id"], "requires_fresh_instance": plan.get("code_stage") != "loading_stop",
                "requires_certified_same_instance": plan.get("code_stage") == "loading_stop"}}


def _dispatch_file(plan: dict) -> Path:
    return Path(plan["run_dir"]) / "dispatch.json"


def _dispatch(plan: dict) -> dict:
    p = _dispatch_file(plan)
    return module_manifest.read_json(p) if p.is_file() else {"phases": {}}


def _local_stage_evidence(plan: dict) -> dict:
    """Historical render reports only; no additional engine/history query."""
    def read_render(path):
        try:
            value = module_manifest.read_json(path)
            if isinstance(value, dict):
                return value
            raise ValueError("Render receipt is not an object")
        except (OSError, ValueError, TypeError) as exc:
            return {"state": "unknown", "read_error": str(exc)[:160]}

    receipts = {}
    for phase in ("solve", "render", "import"):
        p = Path(plan["run_dir"]) / (phase + "-receipt.json")
        if p.is_file():
            # The solve/import checkpoint is required for current observations;
            # its errors stay fatal. Unrelated render history is diagnostic.
            receipts[phase] = read_render(p) if phase == "render" else module_manifest.read_json(p)
    variants = {p.parent.name: read_render(p)
                for p in (Path(plan["run_dir"]) / "plots").glob("*/render-receipt.json")}
    compositions = {p.parent.name: read_render(p)
                    for p in (Path(plan["run_dir"]) / "compositions").glob("*/render-receipt.json")}
    checkpoint = receipts.get("import" if plan.get("origin") == "imported_checkpoint" else "solve", {})
    generation = (checkpoint.get("checkpoint_sha256") if checkpoint.get("state") == "completed"
                  and checkpoint.get("run_id") == plan["run_id"] else None)
    verification = {
        "render": module_engine.artifact_verification_summary(receipts.get("render"), run_id=plan["run_id"], expected_generation=generation,
            receipt_ref=str(Path(plan["run_dir"]) / "render-receipt.json")),
        "presets": {key: module_engine.artifact_verification_summary(value, run_id=plan["run_id"], preset_id=key, expected_generation=generation,
            receipt_ref=str(Path(plan["run_dir"]) / "plots" / key / "render-receipt.json")) for key, value in variants.items()},
        "compositions": {key: module_engine.artifact_verification_summary(value, run_id=plan["run_id"], request_id=key, expected_generation=generation,
            receipt_ref=str(Path(plan["run_dir"]) / "compositions" / key / "render-receipt.json")) for key, value in compositions.items()},
    }
    recoveries = {
        "stages": {key: (safe_recovery(bound_stage_recovery, value,
            identity={"plan_id": plan["plan_id"], "generation": generation}, verification=verification["render"],
            checkpoint_state=checkpoint.get("after"), receipt_ref=str(Path(plan["run_dir"]) / "render-receipt.json"))
            if key == "render" else safe_recovery(stage_recovery, value, identity={"plan_id": plan["plan_id"]},
                receipt_ref=str(Path(plan["run_dir"]) / (key + "-receipt.json")))) for key, value in receipts.items()},
        "presets": {key: safe_recovery(bound_stage_recovery, value,
            identity={"plan_id": plan["plan_id"], "preset_id": key, "generation": generation},
            verification=verification["presets"][key], checkpoint_state=checkpoint.get("after"),
            receipt_ref=str(Path(plan["run_dir"]) / "plots" / key / "render-receipt.json")) for key, value in variants.items()},
        "compositions": {key: safe_recovery(bound_stage_recovery, value,
            identity={"plan_id": plan["plan_id"], "request_id": key, "generation": generation},
            verification=verification["compositions"][key], checkpoint_state=checkpoint.get("after"),
            receipt_ref=str(Path(plan["run_dir"]) / "compositions" / key / "render-receipt.json")) for key, value in compositions.items()},
    }
    return {"stage_receipts": receipts, "render_variants": variants, "stage_recovery": recoveries,
            "composition_requests": compositions, "artifact_verification": verification,
            "artifact_verification_scope": "historical_render_receipts"}


async def _status(mcp: FastMCP, plan: dict) -> dict:
    dispatch = _dispatch(plan)
    job_id = dispatch.get("job_id")
    job = await _call(mcp, "itasca_gui_job", {"action": "status", "job_id": job_id}) if job_id else None
    evidence = _local_stage_evidence(plan)
    return {**plan_view(plan), "dispatch": dispatch, "job": job, **evidence,
            "state": (job or {}).get("data", {}).get("state", "planned" if not dispatch["phases"] else "unknown"),
            "evidence_status": "observed" if evidence["stage_receipts"] else "planned"}


def register(mcp: FastMCP, gui_lock: asyncio.Lock) -> None:
    orchestration_lock = asyncio.Lock()

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True,
                                         idempotentHint=False, openWorldHint=False))
    async def itasca_module_runtime(
        action: Literal["adopt_current", "import_checkpoint", "catalog", "observe", "plan", "run", "restore", "status", "monitor", "render"] = Field(..., description="Orchestration action: plan, run, restore, status, monitor, render, observe, catalog, adopt_current, or import_checkpoint."),
        plan_id: str | None = Field(None, description="From plan; required except for action=plan."),
        code_stage: str | None = Field(None, description="SoftBonded plan only: restore_import; restore executes this tracked phase without solving."),
        case_id: str = Field("rocktesting", description="Module or official recipe case identifier (default 'rocktesting', or a registered official recipe case_id)."),
        dimension: str = Field("2d", description="Model spatial dimension selector: '2d' or '3d'."),
        material: str = Field("parallel_bonded", description="Material constitutive branch key (e.g. 'parallel_bonded', 'soft_bonded', or stored specimen branch)."),
        test: str = Field("ucs", description="Mechanical test mode key (e.g. 'ucs', 'triaxial', or official recipe test branch)."),
        start_mode: Literal["baseline", "resume"] = Field("baseline", description="Plan initialization mode: 'baseline' starts from registered baseline SAV; 'resume' continues from a prior checkpoint plan_id."),
        work_dir: str | None = Field(None, description="plan: absolute isolated output parent; never an official case work dir."),
        baseline: str | None = Field(None, description="plan baseline: registered material SAV; default is the validated PB SAV."),
        checkpoint: str | None = Field(None, description="plan resume: prior plan_id with a completed unchanged checkpoint; not an arbitrary SAV path."),
        cycle_limit: int = Field(200, ge=1, le=100000, description="Total physical finite-cycle budget, including any warmup."),
        completion_policy: str = Field("fixed_cycles", description="Solve termination policy; currently fixed finite-cycle budget ('fixed_cycles')."),
        monitors: list[str] | None = Field(None, description="Registered quantity keys; first UCS adapter requires axial_stress, axial_strain, bond_break_count."),
        plot: dict | None = Field(None, description="Native composition request; default three raw history panels plus specimen/fractures."),
        preset_id: str | None = Field(None, description="plan/live: raw presets only; render: stress_cracks_raw or render-only stress_strain_mpa_snapshot."),
        composition: dict | None = Field(None, description="render: free declarative curves/panels/model/layout from catalog quantities; no Python/FISH/commands."),
        request_id: str | None = Field(None, description="Previously registered immutable semantic composition identity."),
        family: str | None = Field(None, description="catalog: optional family filter; default includes all descriptor/source-adapter families."),
        quantity_ids: list[str] | None = Field(None, description="observe: catalog quantity IDs to read without registering histories or advancing the model."),
        observation_ref: str | None = Field(None, description="observe: read this exact existing artifact in the bound run; no engine call or new measurement. Legacy histories require complete checkpoint equality."),
        source_checkpoint: str | None = Field(None, description="import_checkpoint: existing Granular SAV; never a request to solve."),
        source_branch: str = Field("biaxial", description="import_checkpoint: reviewed official branch, controls history meanings and strain formula."),
        assembly_path: str | None = Field(None, description="import_checkpoint: source-reviewed official Granular ball/wall assembly JSON."),
        restore_receipt: str | None = Field(None, description="import_checkpoint: real successful restore receipt in this same engine PID."),
        inspection_ref: str | None = Field(None, description="import_checkpoint: actual observed four-wall identity/history samples."),
        provenance_ref: str | None = Field(None, description="import_checkpoint: historical computation provenance; not claimed as a new solve."),
        adoption_nonce: str | None = Field(None, description="adopt_current: fresh caller-selected 32 lowercase hex characters; binds the actual current-state observation to this call."),
        job_id: str | None = Field(None, description="Existing GUI job; resume requires an unused newly started owned instance, render may reuse a completed job."),
    ) -> dict:
        """Consume official module descriptors, then execute through GUI job/execute_task.

        plan does not contact the engine. run returns immediately; poll status.
        monitor reads only an idle, matching completed state. render restores the
        completed SAV and exports natively without solving. For resume, create a
        new plan(start_mode='resume',checkpoint=<prior plan_id>), save/close the
        old GUI, open a fresh owned instance, then run. Existing instances are
        rejected before dispatch. Raw/MPa render presets share the same two-hop
        snapshot budget; MPa is a Table snapshot with native numeric readback.
        Currently executable: PFC2D 9, PB -> UCS, finite cycles. This is runtime
        adaptation evidence, not a completed official UCS strength test. A failed
        or uncertain submission is never silently resubmitted by this tool.
        """
        plan = None
        variant = None
        semantic_preview = None
        context = {"phase": "validation", "dispatch": {"state": "not_dispatched", "basis": "not_dispatched_by_this_call"},
                   "job_id": job_id, "task_id": None}

        async def call(name, arguments):
            mutates_engine = arguments.get("action") in {"run", "execute_code"}
            context["phase"] = "handler." + arguments.get("action", "unknown")
            if mutates_engine:
                context["dispatch"] = {"state": "unknown", "basis": "handler_entered_without_confirmed_response"}
            response = await _call(mcp, name, arguments)
            data = response.get("data") or {}
            details = (response.get("error") or {}).get("details") or {}
            context["job_id"] = data.get("job_id") or arguments.get("job_id") or context["job_id"]
            context["task_id"] = data.get("task_id") or details.get("task_id") or context["task_id"]
            if mutates_engine:
                if details.get("dispatched") is False:
                    context["dispatch"] = {"state": "not_dispatched", "basis": "handler_explicit_rejection"}
                elif response.get("ok") or context["task_id"]:
                    context["dispatch"] = {"state": "dispatched", "basis": "handler_response_or_task_identity"}
            return response

        def respond(payload):
            identity = {"plan_id": plan.get("plan_id") if plan else plan_id,
                        "run_id": plan.get("run_id") if plan else None,
                        "request_id": variant.get("request_id") if variant else request_id,
                        "preset_id": variant.get("preset_id") if variant else preset_id,
                        "generation": variant.get("checkpoint_sha256") if variant else None,
                        "job_id": context["job_id"], "task_id": context["task_id"]}
            data = payload.get("data") or {}
            error = payload.get("error") or {}
            recovery = safe_recovery(recovery_context, operation=action, phase=context["phase"], identity=identity,
                                     dispatch=context["dispatch"], error_code=error.get("code"))
            recovery["identity_basis"] = "validated_plan_with_call_selectors" if plan else "caller_selectors_not_verified"
            # Status preserves the owning Job's independently reported task axes;
            # its dispatch evidence describes that job, not this read-only query.
            job_view = ((data.get("job") or {}).get("data") or {}) if isinstance(data.get("job"), dict) else {}
            if action == "status" and request_id:
                recovery = (data.get("stage_recovery") or {}).get("compositions", {}).get(request_id, recovery)
                recovery["scope"] = "historical_request_slot"
                job_recovery = job_view.get("recovery") or {}
                target_identity = recovery.get("identity") or {}
                current_identity = job_recovery.get("identity") or {}
                if (current_identity.get("plan_id") == identity["plan_id"]
                        and current_identity.get("run_id") == identity["run_id"]
                        and current_identity.get("request_id") == request_id
                        and target_identity.get("generation")
                        and current_identity.get("generation") == target_identity["generation"]):
                    recovery = job_recovery
            elif action == "status" and job_view.get("recovery"):
                current_identity = job_view["recovery"].get("identity") or {}
                if (current_identity.get("plan_id") == identity["plan_id"]
                        and current_identity.get("run_id") == identity["run_id"]):
                    recovery = job_view["recovery"]
            if payload.get("ok"):
                if variant:
                    data["semantic_selection"] = _semantic_variant(plan, variant)
                    data["render_request"] = variant["request"]
                elif semantic_preview is not None:
                    data["semantic_selection"] = semantic_preview
                elif plan is not None and "semantic_selection" not in data:
                    data["semantic_selection"] = _semantic_plan(plan)
                payload = {**payload, "data": data}
            elif semantic_preview is not None:
                error = {**error, "details": {**(error.get("details") or {}), "semantic_selection": semantic_preview}}
                payload = {**payload, "error": error}
            return attach_recovery(payload, recovery)

        try:
            async with orchestration_lock:
                if action in {"run", "render", "adopt_current", "import_checkpoint", "restore"}:
                    from .code.dual_host_lock import DualHostLockConflict, assert_host_lock_available
                    try:
                        assert_host_lock_available(scope=f"module_runtime:{action}")
                    except DualHostLockConflict as exc:
                        return _error("dual_host_lock_conflict", str(exc))
                if action == "adopt_current":
                    if not all((checkpoint, work_dir, job_id, adoption_nonce, provenance_ref)):
                        raise ModuleError("adoption_references_required", "adopt_current needs checkpoint=<historical plan_id>, isolated work_dir, existing idle job_id, adoption_nonce and provenance_ref")
                    if source_checkpoint or baseline or composition is not None or preset_id or request_id:
                        raise ModuleError("invalid_adoption_selection", "Adoption measures current memory and writes a new SAV; no alternate source or render selection")
                    from .rocktesting_adapter import build_adoption_plan, certify_current_adoption
                    plan = build_adoption_plan(source_plan_id=checkpoint, work_dir=work_dir,
                        nonce=adoption_nonce, authorization_ref=provenance_ref)
                    dispatch = {"job_id": job_id, "phases": {"adopt_current": {"state": "dispatch_intent",
                        "adoption_nonce": adoption_nonce, "execution_kind": "synchronous_execute_code"}}}
                    module_engine._write(_dispatch_file(plan), dispatch)
                    code = ("import json, importlib\nfrom pathlib import Path\nimport itasca\n"
                            "from itasca_geolab import rocktesting_adapter, module_engine, module_manifest\n"
                            "importlib.reload(module_engine)\nimportlib.reload(module_manifest)\nimportlib.reload(rocktesting_adapter)\n"
                            f"_adoption_plan=module_manifest.load_plan({plan['plan_id']!r})\n"
                            "print('MODULE_ADOPTION '+json.dumps(rocktesting_adapter.observe_current_adoption(itasca,_adoption_plan)))\n")
                    executed = await call("itasca_gui_job", {"action": "execute_code", "job_id": job_id,
                        "code": code, "code_timeout": 20, "front_plot": "system"})
                    dispatch["phases"]["adopt_current"]["response"] = executed
                    dispatch["phases"]["adopt_current"]["state"] = "observed" if executed["ok"] else "rejected_or_failed"
                    module_engine._write(_dispatch_file(plan), dispatch)
                    if not executed["ok"]:
                        return respond(executed)
                    output = executed["data"]["execution"].get("output", "")
                    markers = [line[len("MODULE_ADOPTION "):] for line in output.splitlines() if line.startswith("MODULE_ADOPTION ")]
                    if len(markers) != 1:
                        raise ModuleError("adoption_observation_missing", "No unique current adoption response; inspect the saved intent, never assume completion")
                    plan = module_manifest.load_plan(plan["plan_id"])
                    certify_current_adoption(plan, json.loads(markers[0]), executed["data"].get("bridge_instance") or {})
                    module_manifest.completed_checkpoint(plan)
                    dispatch["phases"]["adopt_current"]["state"] = "completed"
                    module_engine._write(_dispatch_file(plan), dispatch)
                    return respond({"ok": True, "data": {**plan_view(plan), "state": "adopted_ready",
                        "job_id": job_id, "import_receipt": str(module_manifest.completed_receipt_path(plan)),
                        "historical_source_drift": plan["adoption_historical_drift"], "solve_or_cycle_submitted": False,
                        "model_restore_submitted": False, "initialization_performed": False}})
                if action == "render" and plan_id:
                    render_plan = module_manifest.load_plan(plan_id, for_checkpoint=True)
                    if render_plan.get("adapter") == "pb_event_probe":
                        plan = render_plan
                        return respond({"ok": False, "error": standardize_error("pb_event_plot_unavailable",
                            "PB event collection and catalog/observe are available; new PB compositions are disabled after a native GUI exit. Use recorded observations and saved checkpoints.",
                            {"dispatched": False, "provider_status": "available", "observation_status": "available",
                             "plot_status": "disabled_unverified_native_exit", "scope": "pb_event_probe_only",
                             "evidence_ref": "D:/CodexSidecars/work/itasca-pfc-it30-20261114/bugs.md",
                             "other_adapters_unchanged": True})})
                if action == "import_checkpoint":
                    if not all((source_checkpoint, work_dir, assembly_path, restore_receipt, inspection_ref, provenance_ref, job_id)):
                        raise ModuleError("import_references_required", "Import needs the existing SAV, isolated output, source branch/assembly, actual restore/inspection/provenance and job")
                    plan = module_manifest.register_granular_import(checkpoint_path=source_checkpoint, source_branch=source_branch,
                        work_dir=work_dir, assembly_path=assembly_path, restore_receipt=restore_receipt,
                        inspection_ref=inspection_ref, historical_provenance_ref=provenance_ref)
                    code = ("import json, importlib\nfrom pathlib import Path\nimport itasca\n"
                            "from itasca_geolab import granular_adapter, module_engine\n"
                            "importlib.reload(granular_adapter)\nimportlib.reload(module_engine)\n"
                            f"_import_plan=json.loads(Path({plan['plan_path']!r}).read_text(encoding='utf-8'))\n"
                            "print('MODULE_IMPORT '+json.dumps(granular_adapter.certify_import(itasca,_import_plan)))\n")
                    executed = await call("itasca_gui_job", {"action": "execute_code", "job_id": job_id, "code": code, "code_timeout": 20})
                    if not executed["ok"]:
                        return respond({**executed, "data": {"plan_id": plan["plan_id"], "run_dir": plan["run_dir"], "execution": executed.get("data")}})
                    dispatch = {"job_id": job_id, "phases": {}, "import_observation": {"receipt": str(module_manifest.completed_receipt_path(plan)), "restore_receipt": restore_receipt}}
                    module_engine._write(_dispatch_file(plan), dispatch)
                    module_manifest.completed_checkpoint(plan)
                    return respond({"ok": True, "data": {**plan_view(plan), "state": "imported_ready", "job_id": job_id,
                        "import_receipt": str(module_manifest.completed_receipt_path(plan)), "solve_or_cycle_submitted": False}})
                if action == "catalog":
                    from .module_capabilities import discover
                    selected_plan = module_manifest.load_plan(plan_id, for_checkpoint=True) if plan_id else None
                    return respond({"ok": True, "data": discover(plan=selected_plan, case_id=family, dimension=selected_plan["selection"]["dimension"] if selected_plan else dimension)})
                if action == "observe":
                    from .module_capabilities import select
                    plan = module_manifest.load_plan(plan_id or "", for_checkpoint=True)
                    if not quantity_ids or len(quantity_ids) > 16 or len(set(quantity_ids)) != len(quantity_ids):
                        raise ModuleError("invalid_quantities", "Choose 1..16 unique catalog quantities")
                    historical_verification = _local_stage_evidence(plan)["artifact_verification"]
                    selected = {}
                    unavailable = []
                    for key in quantity_ids:
                        try:
                            selected.update(select(plan, [key]))
                        except Exception as exc:
                            unavailable.append({"ok": False, "quantity": key, "availability": {
                                "status": getattr(exc, "code", "quantity_unavailable"), "reason": str(exc)}})
                    try:
                        from .semantic_selection import explain_selection
                        semantic_preview = explain_selection(plan, selected, scope="declared_observation_selection")
                        semantic_preview["unavailable_observations"] = unavailable
                    except Exception as exc:
                        semantic_preview = {"scope": "declared_observation_selection", "status": "unknown",
                                            "reason": "explanation_unavailable", "error": str(exc)[:160]}
                    if not selected:
                        return respond({"ok": True, "data": {"observations": unavailable, "dispatched": False,
                            "artifact_verification": historical_verification, "artifact_verification_scope": "historical_render_receipts"}})
                    if observation_ref is not None:
                        recovered = read_observation_artifact(plan, selected, observation_ref)
                        return respond({"ok": True, "data": {**recovered, "observations": recovered["observations"] + unavailable,
                            "dispatched": False, "read_only": True, "artifact_verification": historical_verification,
                            "artifact_verification_scope": "historical_render_receipts"}})
                    selected_job = job_id or _dispatch(plan).get("job_id")
                    if not selected_job:
                        raise ModuleError("missing_job", "Observation requires the existing idle GUI job")
                    observation_id = uuid.uuid4().hex[:12]
                    observation_path = Path(plan["run_dir"]) / ("observations-" + observation_id + ".json")
                    code = ("import json, importlib, os\nfrom pathlib import Path\nimport itasca\n"
                            "from itasca_geolab import module_capabilities, module_engine\n"
                            "importlib.reload(module_capabilities)\nimportlib.reload(module_engine)\n"
                            f"_observation_plan=json.loads(Path({plan['plan_path']!r}).read_text(encoding='utf-8'))\n"
                            f"_observation_solved=json.loads(Path({str(module_manifest.completed_receipt_path(plan))!r}).read_text(encoding='utf-8'))\n"
                            "if module_engine._state(itasca,_observation_plan) != _observation_solved['after']:\n"
                            "    raise ValueError('Current model does not match the completed checkpoint')\n"
                            f"_observations=[module_capabilities.observe(itasca,c) for c in {list(selected.values())!r}]\n"
                            f"_observation_path=Path({str(observation_path)!r})\n"
                            f"module_engine._write(_observation_path,{{'schema_version':1,'observation_id':{observation_id!r},'plan_id':_observation_plan['plan_id'],'run_id':_observation_plan['run_id'],'checkpoint_generation':_observation_solved['checkpoint_sha256'],'quantity_ids':{list(selected)!r},'engine_pid':os.getpid(),'observations':_observations}})\n"
                            "print('MODULE_OBSERVATIONS_REF '+json.dumps({'path':str(_observation_path)}))\n")
                    executed = await call("itasca_gui_job", {"action": "execute_code", "job_id": selected_job, "code": code})
                    if not executed["ok"]:
                        return respond(executed)
                    output = executed["data"]["execution"].get("output", "")
                    matches = [line[len("MODULE_OBSERVATIONS_REF "):] for line in output.splitlines() if line.startswith("MODULE_OBSERVATIONS_REF ")]
                    if len(matches) != 1:
                        raise ModuleError("observation_missing", "No unambiguous read-only observation receipt")
                    if json.loads(matches[0]).get("path") != str(observation_path):
                        raise ModuleError("observation_identity_mismatch", "Engine returned a different observation reference")
                    expected_pid = (executed["data"].get("bridge_instance") or {}).get("pid")
                    observed = read_observation_artifact(plan, selected, str(observation_path), expected_engine_pid=expected_pid)
                    return respond({"ok": True, "data": {**observed, "observations": observed["observations"] + unavailable,
                                                    "job_id": selected_job, "dispatched": True, "read_only": True,
                                                    "artifact_verification": historical_verification,
                                                    "artifact_verification_scope": "historical_render_receipts"}})
                if action == "plan":
                    if case_id == "rocktesting" and dimension == "3d" and code_stage == "bond_break_window":
                        if material != "parallel_bonded" or source_checkpoint or not work_dir:
                            raise ModuleError("invalid_pb_probe", "PB probes require fixed PB material and isolated outputs")
                        from .pb_event_stage import build_plan as build_pb_plan
                        plan = build_pb_plan(test=test, work_dir=work_dir, cycle_limit=cycle_limit, start_mode=start_mode,
                            baseline=baseline, checkpoint=checkpoint, monitors=monitors, plot=plot, preset_id=preset_id)
                        return respond({"ok": True, "data": {**plan_view(plan), "code_stage": "bond_break_window"}})
                    if case_id == "rocktesting" and dimension == "3d" and code_stage == "finalize_current":
                        if not checkpoint or not work_dir:
                            raise ModuleError("postsolve_source_required","Need failed postsolve plan and isolated output directory")
                        from .rocktesting_adapter import build_finalize_current_plan
                        plan=build_finalize_current_plan(source_plan_id=checkpoint,work_dir=work_dir)
                        return respond({"ok":True,"data":plan_view(plan)})
                    if case_id == "rocktesting" and dimension == "3d" and code_stage == "finish_interrupted":
                        if not checkpoint or not provenance_ref or not work_dir or start_mode != "resume":
                            raise ModuleError("interrupted_boundary_required","Use explicit interrupted plan, saved-boundary provenance and resume mode")
                        from .rocktesting_adapter import build_loading_plan
                        plan=build_loading_plan(start_mode=start_mode,work_dir=work_dir,checkpoint=checkpoint,
                            cycle_limit=cycle_limit,completion_policy=completion_policy,interrupted_boundary_ref=provenance_ref)
                        return respond({"ok":True,"data":{**plan_view(plan),"code_stage":"loading_stop"}})
                    if case_id == "rocktesting" and dimension == "3d" and code_stage == "loading_stop":
                        if material != "parallel_bonded" or test != "ucs" or source_checkpoint or not work_dir:
                            raise ModuleError("loading_contract_required", "3D loading needs PB/UCS, isolated outputs and baseline/resume selection")
                        plan = module_manifest.build_plan(case_id=case_id, dimension=dimension, material=material, test=test,
                            start_mode=start_mode, work_dir=work_dir, baseline=baseline, checkpoint=checkpoint,
                            cycle_limit=cycle_limit, completion_policy=completion_policy, monitors=monitors, plot=plot, preset_id=preset_id)
                        return respond({"ok": True, "data": {**plan_view(plan), "code_stage": "loading_stop"}})
                    if case_id == "rocktesting" and dimension == "3d" and code_stage == "restore_import" and checkpoint:
                        if (material != "parallel_bonded" or test != "ucs" or start_mode != "baseline" or baseline
                                or not source_checkpoint or not work_dir or monitors is not None or plot is not None or preset_id):
                            raise ModuleError("restore_contract_required", "Loading recovery needs its certified original plan, exact SAV and isolated outputs")
                        from .rocktesting_adapter import build_plan as build_rocktesting_plan
                        plan = build_rocktesting_plan(checkpoint_path=source_checkpoint, work_dir=work_dir,
                                                     completed_loading_plan=checkpoint)
                        return respond({"ok": True, "data": {**plan_view(plan), "code_stage": plan["code_stage"], "restore_script": plan["restore_import_script"]}})
                    if case_id == "rocktesting" and dimension == "3d":
                        if (material != "parallel_bonded" or test != "ucs" or code_stage != "restore_import"
                                or start_mode != "baseline" or baseline or checkpoint or not source_checkpoint or not work_dir
                                or monitors is not None or plot is not None or preset_id):
                            raise ModuleError("restore_contract_required", "Only the existing 3D PB UCS restore_import stage is supported")
                        from .rocktesting_adapter import build_plan as build_rocktesting_plan
                        plan = build_rocktesting_plan(checkpoint_path=source_checkpoint, work_dir=work_dir)
                        return respond({"ok": True, "data": {**plan_view(plan), "code_stage": plan["code_stage"], "restore_script": plan["restore_import_script"]}})
                    if case_id == "softbonded" and (code_stage is not None or source_checkpoint is not None):
                        if dimension != "3d" or code_stage != "restore_import" or not source_checkpoint or not work_dir:
                            raise ModuleError("restore_contract_required", "SoftBonded needs 3d, code_stage=restore_import, an existing SAV and isolated work_dir")
                        from .softbonded_runtime import build_plan as build_softbonded_plan
                        plan = build_softbonded_plan(checkpoint_path=source_checkpoint, source_branch=source_branch, work_dir=work_dir)
                        return respond({"ok": True, "data": {**plan_view(plan), "code_stage": plan["code_stage"], "restore_script": plan["restore_import_script"]}})
                    if not work_dir:
                        raise ModuleError("missing_work_dir", "plan requires an isolated absolute work_dir")
                    plan = module_manifest.build_plan(
                        case_id=case_id, dimension=dimension, material=material, test=test, start_mode=start_mode,
                        work_dir=work_dir, baseline=baseline, checkpoint=checkpoint, cycle_limit=cycle_limit,
                        completion_policy=completion_policy, monitors=monitors, plot=plot, preset_id=preset_id)
                    return respond({"ok": True, "data": plan_view(plan)})
                variant = None
                if preset_id and action != "render":
                    raise ModuleError("preset_phase_unsupported", "Select a live preset in plan, or a named render preset in render")
                if composition is not None or request_id:
                    if action not in {"render", "status"} or (composition is not None and action != "render") or preset_id or (composition is not None and request_id):
                        raise ModuleError("invalid_composition", "Use one render composition spec or request_id, without a preset")
                    if action == "status":
                        # Read-only observation must not authorize or rebind an
                        # old execution entry merely because code has evolved.
                        module_manifest._composition_path(plan_id or "", request_id)
                        plan = module_manifest.load_plan(plan_id or "", for_checkpoint=True)
                        data = await _status(mcp, plan)
                        data["selected_request_id"] = request_id
                        data["semantic_selection"] = _historical_selection(plan, request_id)
                        return respond({"ok": True, "data": data})
                    if composition is not None:
                        from .semantic_selection import resolve_request
                        preview_plan = module_manifest.load_plan(plan_id or "", for_checkpoint=True)
                        preview = resolve_request(preview_plan, composition)
                        semantic_preview = preview["explanation"]
                        if preview["spec"] is None:
                            raise ModuleError("semantic_selection_rejected", "Composition selection has unmet quantity or sampling requirements")
                    plan, variant = (module_manifest.register_composition(plan_id or "", composition) if composition is not None
                                     else module_manifest.load_composition(plan_id or "", request_id))
                elif action == "render" and preset_id:
                    plan, variant = module_manifest.register_render_variant(plan_id or "", preset_id)
                else:
                    plan = module_manifest.load_plan(plan_id or "", for_checkpoint=action in {"status", "monitor"})
                if action == "status":
                    return respond({"ok": True, "data": await _status(mcp, plan)})
                if action == "monitor":
                    from itasca_mcp.config import get_bridge_config

                    from .gui_workflow import _health
                    from .monitor_tools import read_histories

                    status = await _status(mcp, plan)
                    job = (status["job"] or {}).get("data", {})
                    solve = status["stage_receipts"].get("import" if plan.get("origin") == "imported_checkpoint" else "solve", {})
                    if job.get("state") != "completed" or solve.get("state") != "completed":
                        raise ModuleError("engine_busy_or_incomplete", "Monitor needs a completed idle module job; use status while running")
                    async with gui_lock:
                        health = await _health(get_bridge_config().url)
                        if not health or health.get("instance") != job.get("bridge_instance"):
                            raise ModuleError("instance_changed", "Module GUI instance changed; no monitor query dispatched")
                        names = [v["history_name"] for v in plan["monitor_bindings"].values()]
                        units = {v["history_name"]: v["unit"] for v in plan["monitor_bindings"].values()}
                        data = await read_histories(names, y_units=units,
                            export_path=str(Path(plan["run_dir"]) / ("history-" + uuid.uuid4().hex[:8] + ".csv")))
                        if data.get("cycle_before") != solve["after"]["cycle"] or data.get("cycle_after") != solve["after"]["cycle"]:
                            raise ModuleError("current_state_mismatch", "Current model cycle differs from this module's completed checkpoint")
                        expected_histories = solve["after"]["histories"]
                        actual = {s["name"]: s for s in data["series"]}
                        for key, binding in plan["monitor_bindings"].items():
                            rows = expected_histories[key]["samples"]
                            expected_digest = hashlib.sha256("\n".join(f"{x!r},{y!r}" for x, y in rows).encode("utf-8")).hexdigest()
                            if actual[binding["history_name"]]["data_sha256"] != expected_digest:
                                raise ModuleError("current_state_mismatch", "Current history differs from the bound checkpoint: " + key)
                    return respond({"ok": True, "data": {"plan_id": plan["plan_id"], "monitor_bindings": plan["monitor_bindings"],
                                                  "histories": data, "source_cycle": solve["after"]["cycle"],
                                                  "artifact_verification": status["artifact_verification"],
                                                  "artifact_verification_scope": "historical_render_receipts"}})
                phase = "restore_import" if action == "restore" else "solve" if action == "run" else "render"
                if phase == "restore_import" and (plan.get("adapter") not in {"softbonded", "rocktesting3d"} or plan.get("code_stage") != "restore_import"):
                    raise ModuleError("unsupported_restore_stage", "This plan has no registered restore stage")
                if plan.get("origin") == "imported_checkpoint" and (phase == "solve" or (variant is None and phase != "restore_import")):
                    raise ModuleError("import_render_only", "Imported checkpoints support catalog/observe and explicit free composition rendering only")
                from .case_workflow import preflight

                script = variant["entry_script"] if variant else plan[phase + "_script"]
                preflight(entry_script=script, reserve_hops=False)
                dispatch = _dispatch(plan)
                if variant:
                    phase_key = "render:composition:" + variant["request_id"] if variant.get("request_id") else "render:preset:" + variant["preset_id"]
                    if variant.get("single_repair"):
                        phase_key += ":repair:" + variant["single_repair"]["repair_id"]
                else:
                    phase_key = phase + ":" + plan["active_binding_id"] if phase == "render" and plan.get("active_binding_id") else phase
                previous = dispatch["phases"].get(phase_key)
                if variant and variant.get("request_id") and previous:
                    phase_key = module_manifest.composition_retry_key(dispatch, phase_key)
                    previous = dispatch["phases"].get(phase_key)
                if previous and not previous.get("correctable_fresh_rejection"):
                    raise ModuleError("already_attempted", "This module phase already has a dispatch intent; inspect status, never resubmit an uncertain task")
                if previous:
                    dispatch.setdefault("pre_dispatch_rejections", []).append(previous)
                selected_job = job_id or dispatch.get("job_id")
                if not selected_job:
                    opened = await call("itasca_gui_job", {"action": "open", "work_dir": plan["run_dir"]})
                    if not opened["ok"]:
                        return respond(opened)
                    selected_job = opened["data"]["job_id"]
                if phase == "render" and plan.get("adapter") in {"softbonded", "rocktesting3d", "pb_event_probe"}:
                    _, checkpoint_receipt = module_manifest.completed_checkpoint(plan)
                    job_status = await call("itasca_gui_job", {"action": "status", "job_id": selected_job})
                    if not job_status.get("ok"):
                        return respond(job_status)
                    instance = job_status.get("data", {}).get("bridge_instance") or {}
                    from .rocktesting_adapter import checkpoint_proof
                    proof = checkpoint_proof(checkpoint_receipt)
                    if (instance.get("instance_id") != proof["instance_id"]
                            or instance.get("pid") != proof["engine_pid"]):
                        raise ModuleError("instance_changed", "Render requires the certified existing instance; no restore fallback or task submitted")
                # Persist intent before invoking the handler. Transport ambiguity cannot create a retry.
                dispatch["job_id"] = selected_job
                context["dispatch"] = {"state": "intent_recorded", "basis": "durable_phase_intent_before_handler"}
                context["phase"] = phase_key
                dispatch["phases"][phase_key] = {"state": "dispatch_intent", "entry_script": script,
                                                "preset_id": variant["preset_id"] if variant else None,
                                                "single_repair": variant.get("single_repair") if variant else None}
                module_engine._write(_dispatch_file(plan), dispatch)
                submitted = await call("itasca_gui_job", {"action": "run", "job_id": selected_job,
                                                               "entry_script": script})
                dispatch["phases"][phase_key]["response"] = submitted
                dispatch["phases"][phase_key]["state"] = "submitted" if submitted["ok"] else "rejected_or_failed"
                error = submitted.get("error", {})
                details = error.get("details", {})
                if (plan["start_mode"] == "resume" and phase == "solve"
                        and error.get("code") == "resume_requires_fresh_instance" and details.get("dispatched") is False
                        and not details.get("task_id") and not submitted.get("data", {}).get("task_id")):
                    dispatch["phases"][phase_key].update(state="not_dispatched", correctable_fresh_rejection=True)
                module_engine._write(_dispatch_file(plan), dispatch)
                if not submitted["ok"]:
                    return respond(submitted)
                return respond({"ok": True, "data": {**plan_view(plan), "phase": phase, "job": submitted["data"],
                                             "job_id": selected_job, "task_id": submitted["data"].get("task_id"),
                                             "state": submitted["data"]["state"], "evidence_status": "submitted",
                                             "render_variant": {k: variant[k] for k in ("preset_id", "directory", "request", "receipt_path")} if variant else None,
                                             "request_id": variant.get("request_id") if variant else None}})
        except Exception as exc:
            return respond({"ok": False, "error": standardize_error(getattr(exc, "code", "module_runtime_failed"),
                str(exc) or type(exc).__name__, {"plan_id": plan_id, "action": action})})
