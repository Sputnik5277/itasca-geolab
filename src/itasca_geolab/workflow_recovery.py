"""Read-only recovery descriptions; never submit, observe or repair an engine.

Inputs are explicit caller evidence. Control-flow rejection is not a measurement
of an engine, and a restore-local equality is not equality across the restore.
"""

from __future__ import annotations

from copy import deepcopy


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _action(tool, arguments, *, preconditions=(), effects=(), authorization="read_only"):
    return {"tool": tool, "arguments": arguments, "preconditions": list(preconditions),
            "effects": list(effects), "authorization": authorization, "automatic": False}


def recovery_context(*, operation, phase=None, identity=None, dispatch=None,
                     execution=None, presentation=None, artifact_verification=None,
                     effects=None, observations=None, error_code=None,
                     scope="current_operation", display_repair=None):
    """Describe supplied facts; absent evidence stays unknown in each domain."""
    identity = deepcopy(_mapping(identity))
    keys = ("plan_id", "run_id", "request_id", "preset_id", "task_id", "job_id", "generation")
    identity = {key: identity.get(key) for key in keys}
    effects = _mapping(effects)
    impacts = {}
    for domain in ("model", "gui", "files"):
        fact = deepcopy(_mapping(effects.get(domain)))
        if fact.get("status") not in {"observed_changed", "observed_unchanged", "unknown"}:
            fact = {"status": "unknown", "basis": "no_matching_observation"}
        if fact["status"] != "unknown" and not (fact.get("basis") and fact.get("scope")):
            fact = {"status": "unknown", "basis": "observation_scope_or_basis_missing"}
        impacts[domain] = fact
    dispatch = deepcopy(_mapping(dispatch))
    if dispatch.get("state") not in {"not_dispatched", "intent_recorded", "dispatched", "unknown"}:
        dispatch = {"state": "unknown", "basis": "no_matching_submission_evidence"}
    actions = []
    # Always provide a route that remains readable when physical source pins
    # prevent even module status. This performs no binding or engine operation.
    if error_code and ("source_changed" in error_code or "changed" in error_code):
        actions.append(_action("itasca_workflow_inspect", {"action": "features", "feature_id": "recovery_diagnostics"},
                               effects=["read supported recovery routes; no engine or registry writes"]))
    if identity["job_id"]:
        actions.append(_action("itasca_gui_job", {"action": "status", "job_id": identity["job_id"]},
                               preconditions=["the original MCP session still owns this job"],
                               effects=["read session job and its existing receipt"]))
    elif identity["task_id"]:
        actions.append(_action("itasca_check_task_status", {"task_id": identity["task_id"]},
                               preconditions=["query the original product and bridge instance; task IDs are instance-local"],
                               effects=["read status of the same task; never resubmit"]))
    if identity["plan_id"]:
        args = {"action": "status", "plan_id": identity["plan_id"]}
        if identity["request_id"]:
            args["request_id"] = identity["request_id"]
        actions.append(_action("itasca_module_runtime", args,
                               preconditions=["registered plan and original physical source pins remain readable"],
                               effects=["read bound plan and historical receipts; may report source_changed again"]))
    if not actions:
        actions.append(_action("itasca_workflow_inspect", {"action": "features", "feature_id": "recovery_diagnostics"},
                               effects=["read available observation routes; no engine operation"]))
    if display_repair and execution == "completed" and presentation == "failed" and identity["job_id"]:
        actions.append(_action("itasca_gui_job", {"action": "execute_code", "job_id": identity["job_id"],
                                                  "code": "pass", "front_plot": display_repair},
                               preconditions=["original owning session and same bridge instance", "no pending/running task",
                                              "job is presentation_failed with result_completed=true", "target exactly matches the retained final Plot"],
                               effects=["change GUI selection/visibility and verify the final Plot; no solve, restore or export"],
                               authorization="existing_display_scope_and_owning_session"))
    return {"schema_version": 1, "scope": scope, "operation": operation, "phase": phase,
            "identity": identity, "dispatch": dispatch, "execution": execution or "unknown",
            "presentation": presentation or "unknown", "artifact_verification": artifact_verification or "unknown",
            "effects": impacts, "required_observations": list(observations or [
                "current model identity if restore or submission outcome is uncertain",
                "final target visibility independently of task completion"]),
            "next_actions": actions, "automatic_retry": False}


def stage_recovery(stage, *, identity=None, receipt_ref=None, scope="historical_stage_receipt", artifact_verification=None):
    """Use only the supplied stage's own comparisons and progress boundaries."""
    stage = _mapping(stage)
    identity = dict(_mapping(identity))
    expected_run = identity.get("run_id") or identity.get("plan_id")
    if expected_run and stage.get("run_id") != expected_run:
        result = recovery_context(operation="stage", identity=identity, scope=scope)
        result["reason"] = "stage_run_identity_conflict"
        return result
    identity.setdefault("run_id", stage.get("run_id"))
    effects = {}
    before, after = stage.get("before"), stage.get("after")
    if isinstance(before, dict) and isinstance(after, dict):
        effects["model"] = {"status": "observed_unchanged" if before == after else "observed_changed",
                            "scope": "restored_checkpoint_before_to_after_" + str(stage.get("phase", "stage")),
                            "basis": "recorded before/after state comparison; excludes project/model restore",
                            "evidence": receipt_ref}
    if receipt_ref:
        effects["files"] = {"status": "observed_changed", "scope": "named_stage_receipt_only",
                            "basis": "stage receipt was written; other file effects are unknown", "evidence": receipt_ref}
    result = recovery_context(operation=stage.get("phase", "stage"), phase=stage.get("stage"), identity=identity,
                              execution=stage.get("state"), effects=effects, scope=scope,
                              artifact_verification=_mapping(artifact_verification).get("status"))
    result["dispatch"] = {"state": "unknown", "basis": "stage alone has no task submission identity"}
    return result


def bound_stage_recovery(stage, *, identity, receipt_ref=None, verification=None, checkpoint_state=None):
    """A path/slot is a selector, not proof that a stage belongs to it."""
    stage = _mapping(stage)
    expected_run = identity.get("run_id") or identity.get("plan_id")
    request, preset, generation = (identity.get(k) for k in ("request_id", "preset_id", "generation"))
    composition = _mapping(stage.get("composition"))
    presentation = _mapping(composition.get("presentation"))
    explicit = (stage.get("request_id") == request and stage.get("preset_id") == preset
                and stage.get("checkpoint_generation") == generation and bool(generation))
    # Old completed receipts have no explicit request/generation fields. Their
    # recorded input/target plus full independent checkpoint state can bind them.
    input_ref = str(composition.get("input", "")).replace("\\", "/").casefold()
    expected_input = str(receipt_ref or "").replace("\\", "/").casefold().rsplit("render-receipt.json", 1)[0] + "render-plot-input.json"
    has_explicit_identity = any(key in stage for key in ("request_id", "preset_id", "checkpoint_generation"))
    legacy = (not has_explicit_identity and request and receipt_ref and input_ref == expected_input
              and presentation.get("name") == "composition_" + request
              and generation and isinstance(checkpoint_state, dict) and stage.get("before") == checkpoint_state)
    if (not expected_run or stage.get("run_id") != expected_run
            or stage.get("phase") != "render" or not (explicit or legacy)):
        result = recovery_context(operation="render", identity=identity, scope="historical_request_slot")
        result["reason"] = "stage_identity_or_generation_not_established"
        return result
    result = stage_recovery(stage, identity=identity, receipt_ref=receipt_ref,
                            scope="bound_historical_stage", artifact_verification=verification)
    result["identity_basis"] = "explicit_stage_identity" if explicit else "recorded_input_target_and_independent_checkpoint_state"
    return result


def job_recovery(view, *, local_session=False):
    """Project a Job view or archived job receipt; validate its own task IDs."""
    view = _mapping(view)
    receipt = _mapping(view.get("receipt", view))
    workflow = _mapping(receipt.get("case_workflow"))
    steps = _mapping(receipt.get("steps"))
    submit = _mapping(_mapping(steps.get("submit")).get("data"))
    status = _mapping(steps.get("status"))
    status_data = _mapping(status.get("data"))
    task_id = view.get("task_id") or receipt.get("task_id")
    matched = bool(task_id and task_id == submit.get("task_id") == status_data.get("task_id"))
    generations = {r.get("generation") for r in workflow.get("reservations", []) if isinstance(r, dict)}
    identity = {"plan_id": workflow.get("plan_id"), "run_id": workflow.get("run_id"),
                "request_id": workflow.get("request_id"), "preset_id": workflow.get("preset_id"),
                "job_id": view.get("job_id"), "task_id": task_id,
                "generation": next(iter(generations)) if len(generations) == 1 else None}
    execution = status.get("status") if matched else "unknown"
    # A completed result can outlive its GUI presentation, but a bare job state
    # (or a cached module_result) is not proof that a different task completed.
    if execution not in {"completed", "failed", "interrupted", "running", "pending"}:
        execution = "unknown"
    presentation = _mapping(receipt.get("presentation")) if matched else {}
    target = "composition_" + identity["request_id"] if identity["request_id"] else None
    observed = _mapping(presentation.get("independent_observation"))
    if ((target and presentation.get("target") != target)
            or (presentation.get("state") == "visible" and not (
            observed.get("visible") is True and observed.get("main_content_visible") is True
            and observed.get("name") == presentation.get("target")))):
        presentation = {}
    artifact = _mapping(receipt.get("artifact_verification"))
    if not matched or artifact.get("task_id") != task_id:
        artifact = {}
    module = _mapping(receipt.get("module_result"))
    bound_module = (matched and module.get("run_id") == workflow.get("run_id") and execution == "completed")
    from .module_engine import artifact_verification_summary
    verified = artifact_verification_summary(module if bound_module else None,
        run_id=identity["run_id"], request_id=identity["request_id"], preset_id=identity["preset_id"],
        expected_generation=identity["generation"])
    if (verified.get("status") != artifact.get("status")
            or verified.get("evidence_binding") != artifact.get("evidence_binding")):
        artifact = {}
    effects = bound_stage_recovery(module if bound_module else {}, identity=identity)["effects"]
    failed_stage = _mapping(receipt.get("stage_recovery")) if matched else {}
    if failed_stage:
        effects = failed_stage.get("effects", effects)
    target = (presentation.get("target") if local_session and view.get("state") == "presentation_failed"
              and receipt.get("result_completed") and execution == "completed" and presentation.get("state") == "failed" else None)
    return recovery_context(operation=workflow.get("module_phase") or workflow.get("phase") or "gui_job",
                            phase=module.get("stage") if bound_module else failed_stage.get("phase"), identity=identity,
                            dispatch={"state": "dispatched" if matched else "unknown", "basis": "own_matching_submit_status" if matched else "no_matching_submit_status"},
                            execution=execution, presentation=presentation.get("state"),
                            artifact_verification=artifact.get("status"), effects=effects,
                            scope="session_job_receipt" if local_session else "historical_job_receipt",
                            display_repair=target)


def attach_recovery(envelope, recovery):
    """Add diagnostics without rewriting original success/error semantics."""
    payload = dict(envelope)
    if payload.get("ok"):
        payload["data"] = {**_mapping(payload.get("data")), "recovery": recovery}
    else:
        error = dict(_mapping(payload.get("error")))
        error["details"] = {**_mapping(error.get("details")), "recovery": recovery}
        payload["error"] = error
    return payload


def safe_recovery(factory, *args, **kwargs):
    """Diagnostics must never hide the original business error or result."""
    try:
        return factory(*args, **kwargs)
    except Exception as exc:
        result = recovery_context(operation="diagnostic", observations=["recovery evidence could not be interpreted"])
        result["diagnostic_error"] = {"type": type(exc).__name__, "message": str(exc)[:160]}
        return result


def error_recovery(code, details=None, *, operation="gui_job"):
    details = _mapping(details)
    view = _mapping(details.get("job"))
    previous = job_recovery(view)
    dispatched = details.get("dispatched")
    return recovery_context(operation=details.get("action") or operation,
                            identity=previous["identity"], error_code=code,
                            dispatch={"state": "not_dispatched" if dispatched is False else "unknown",
                                      "basis": "not_dispatched_by_this_call" if dispatched is False else "no_submission_proof_for_this_call"})
