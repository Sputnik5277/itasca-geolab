"""Bounded, offline replay of the IT19/IT20 module evidence layouts.

Handoffs select files, never certify success. Engine state, current visibility and
scientific validity cannot be established by this reader. No IO occurs on import.
"""

from __future__ import annotations

import ast
import json
import math
import re
import shlex
import stat
from datetime import datetime
import os
from pathlib import Path

EVIDENCE_BASE = Path(os.environ.get("ITASCA_SIDECAR_ROOT", r"D:\CodexSidecars\itasca-mcp")).parent / "work"
MAX_FILE = 32 * 1024 * 1024
MAX_TOTAL = 192 * 1024 * 1024
MAX_JOBS = 8


class InspectionError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class Reader:
    def __init__(self):
        self.total = 0
        self.cache = {}

    def path(self, value, *, base=None):
        p = Path(value)
        if not p.is_absolute():
            if base is None:
                raise InspectionError("invalid_evidence_root", "An absolute work evidence root is required")
            p = base / p
        # Check lexically before resolving, and reject every reparse component.
        if ".." in p.parts:
            raise InspectionError("unsafe_reference", "Parent traversal is not supported")
        p = p.absolute()
        if not p.is_relative_to(EVIDENCE_BASE.absolute()):
            raise InspectionError("unsafe_reference", "Evidence must stay below the configured work directory")
        for part in (*reversed(p.parents), p):
            if part.exists() or part.is_symlink():
                info = part.lstat()
                if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                    raise InspectionError("unsafe_reference", "Linked/reparse evidence paths are not supported")
        return p

    def json(self, value, *, base=None):
        p = self.path(value, base=base)
        if p in self.cache:
            return self.cache[p]
        if not p.is_file():
            raise InspectionError("missing_evidence", "Missing evidence: " + str(p))
        size = p.stat().st_size
        if size > MAX_FILE or self.total + size > MAX_TOTAL:
            raise InspectionError("evidence_limit", "Evidence exceeds the bounded JSON read budget")
        self.total += size
        try:
            with p.open("rb") as stream:
                raw = stream.read(MAX_FILE + 1)
            if len(raw) > MAX_FILE:
                raise InspectionError("evidence_limit", "Evidence grew beyond the file limit")
            value = json.loads(raw.decode("utf-8-sig"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise InspectionError("invalid_evidence", "Invalid JSON: " + str(p)) from exc
        if not isinstance(value, dict):
            raise InspectionError("unsupported_evidence", "Expected a JSON object: " + str(p))
        self.cache[p] = value
        return value

    def present(self, value, *, base=None):
        p = self.path(value, base=base)
        return p.is_file() and p.stat().st_size > 0


def _identifier(value, pattern, label):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise InspectionError("unsupported_evidence", "Invalid or absent " + label)
    return value


def _same_path(a, b):
    return isinstance(a, str) and isinstance(b, str) and Path(a) == Path(b)


def _epoch(value):
    if not isinstance(value, str):
        return None
    try:
        time = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return time.timestamp() if time.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def _save_target(code):
    """Recognize literal itasca.command('model/project save ...'), never execute."""
    try:
        calls = [n for n in ast.walk(ast.parse(code)) if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
                 and n.func.value.id == "itasca" and n.func.attr == "command"]
        if len(calls) != 1 or len(calls[0].args) != 1 or calls[0].keywords:
            return None
        command = ast.literal_eval(calls[0].args[0])
        words = shlex.split(command) if isinstance(command, str) else []
        if len(words) == 3 and words[0] in {"model", "project"} and words[1] == "save":
            return words[0], words[2]
    except (SyntaxError, ValueError, TypeError):
        pass
    return None


def _check(check_id, passed, basis, source=None):
    row = {"check_id": check_id, "scope": "historical_evidence", "status": "pass" if passed else "unknown", "basis": basis}
    if source:
        row["source"] = str(source)
    return row


def _generation(workflow):
    values = {r.get("generation") for r in workflow.get("reservations", []) if isinstance(r, dict)}
    return next(iter(values)) if len(values) == 1 else None


def _inspect_attempt(reader, job, source, *, archived_stage=None):
    """Use this job's own submit/status and stage, never cached module_result."""
    workflow = job.get("case_workflow") or {}
    plan_id, request_id = workflow.get("plan_id"), workflow.get("request_id")
    task_id = job.get("task_id")
    result = {"task_id": task_id, "plan_id": plan_id, "request_id": request_id,
              "generation": _generation(workflow), "source": str(source),
              "execution": "unknown", "presentation": "unknown", "review": "unknown", "checks": []}
    checks = result["checks"]
    steps = job.get("steps") or {}
    submit = (steps.get("submit") or {}).get("data") or {}
    status = steps.get("status") or {}
    data = status.get("data") or {}
    identity = (bool(task_id) and data.get("task_id") == task_id == submit.get("task_id")
                and _same_path(job.get("script"), submit.get("entry_script"))
                and _same_path(job.get("script"), data.get("entry_script")))
    checks.append(_check("task_binding", identity, "own submit/status task_id and entry_script; cached module_result ignored"))
    raw = status.get("status", "unknown")
    result["observed_task_state"] = raw
    if not identity:
        result["binding_status"] = "conflict"
        return result
    if raw in {"failed", "interrupted"}:
        result["execution"] = raw
        result["failure_reason"] = str(data.get("error") or status.get("message") or job.get("error") or "")[:240]
        return result
    if raw != "completed":
        return result
    try:
        stage_path = reader.path(archived_stage or workflow.get("receipt_path", ""))
        stage = reader.json(stage_path)
        start, end = data.get("start_time"), data.get("end_time")
        progress = stage.get("progress") or []
        times = [p.get("utc_epoch") for p in progress if isinstance(p, dict)]
        def valid_number(x):
            return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
        window = (valid_number(start) and valid_number(end) and start <= end and bool(times)
                  and all(valid_number(t) and start <= t <= end for t in times)
                  and progress[-1].get("stage") == "completed")
        _identifier(plan_id, r"[a-f0-9]{24}", "plan_id")
        _identifier(request_id, r"[a-f0-9]{24}", "request_id")
        # Native render receipts have no task_id; progress must lie inside the
        # authoritative status window, so a later repair cannot certify this task.
        request_dir = stage_path.parent.parent if archived_stage else stage_path.parent
        stage_identity = (stage.get("run_id") == plan_id and stage.get("phase") == "render"
                          and request_dir.name == request_id and request_dir.parent.name == "compositions"
                          and stage_path.name == "render-receipt.json")
        if archived_stage:
            run_dir = stage_path.parents[3]
        else:
            run_dir = stage_path.parents[2]
        plan = reader.json(run_dir / "plan.json")
        if plan.get("schema_version") != 1:
            raise InspectionError("unsupported_evidence", "Only module plan schema_version=1 is supported")
        plan_matches = plan.get("plan_id") == plan_id == plan.get("run_id")
        base = reader.json(run_dir / ("import-receipt.json" if plan.get("origin") == "imported_checkpoint" else "solve-receipt.json"))
        generation = result["generation"]
        generation_matches = (bool(generation) and base.get("checkpoint_sha256") == generation
                              and base.get("run_id") == plan_id and base.get("state") == "completed")
        checks.extend([
            _check("stage_binding", stage_identity and plan_matches, "exact plan/request render stage", stage_path),
            _check("task_window", window, "render progress within own task start/end, not filesystem time"),
            _check("generation_binding", generation_matches, "own reservation matches completed solve/import checkpoint generation"),
        ])
        complete = stage_identity and plan_matches and window and generation_matches and stage.get("state") == "completed"
        if not complete:
            result["binding_status"] = "conflict"
            return result
        result["execution"] = "completed"
        result["task_ended_at"] = end
        result["binding_status"] = "matched"
        result["stage_receipt"] = str(stage_path)
        result["state_unchanged_reported"] = stage.get("state_unchanged")
        result["cycle"] = (stage.get("after") or {}).get("cycle")
        # This is recorded historical presentation evidence, not a current poll.
        pres = job.get("presentation") or {}
        observed = pres.get("independent_observation") or {}
        target = "composition_" + request_id
        presentation_matches = (pres.get("state") == "visible" and pres.get("target") == target
                                and observed.get("name") == target and observed.get("visible") is True
                                and observed.get("main_content_visible") is True
                                and observed.get("cycle") == result["cycle"])
        result["presentation"] = "historical_visible" if presentation_matches else "failed" if pres.get("state") == "failed" else "unknown"
        result["plot"] = target
        result["exports"] = [str(reader.path(p)) for p in stage.get("exports", [])[:4]]
        result["export_files_present"] = bool(result["exports"]) and all(reader.present(p) for p in result["exports"])
        # A parser result belongs to this matched stage only. Legacy external
        # verification records stay a separate historical evidence layer.
        from .module_engine import artifact_verification_summary
        result["artifact_verification"] = artifact_verification_summary(stage, run_id=plan_id, request_id=request_id,
            expected_generation=generation, receipt_ref=str(stage_path))
    except (InspectionError, OSError, TypeError, KeyError, IndexError) as exc:
        checks.append(_check("stage_read", False, getattr(exc, "code", "invalid_evidence") + ": " + str(exc)[:180]))
    return result


def inspect_attempt(reader, job, source, *, archived_stage=None):
    """Keep existing association gates; diagnostics cannot promote old evidence."""
    from .workflow_recovery import recovery_context, safe_recovery, stage_recovery

    result = _inspect_attempt(reader, job, source, archived_stage=archived_stage)
    identity = {key: result.get(key) for key in ("task_id", "plan_id", "request_id", "generation")}
    bound = any(c.get("check_id") == "task_binding" and c.get("status") == "pass" for c in result.get("checks", []))
    detail = None
    try:
        workflow = job.get("case_workflow") or {}
        path = reader.path(archived_stage or workflow.get("receipt_path", ""))
        stage = reader.json(path)
        status = ((job.get("steps") or {}).get("status") or {})
        data = status.get("data") or {}
        progress = stage.get("progress") or []
        start, end = data.get("start_time"), data.get("end_time")
        window = (isinstance(start, (float, int)) and isinstance(end, (float, int)) and progress
                  and all(isinstance(p.get("utc_epoch"), (float, int)) and start <= p["utc_epoch"] <= end for p in progress))
        request_dir = path.parent.parent if archived_stage else path.parent
        if (bound and window and stage.get("run_id") == identity["plan_id"]
                and stage.get("phase") == "render" and request_dir.name == identity["request_id"]
                and request_dir.parent.name == "compositions"):
            detail = stage_recovery(stage, identity=identity, receipt_ref=str(path))
    except Exception as exc:
        result["recovery_evidence_error"] = {"type": type(exc).__name__, "message": str(exc)[:160]}
    result["recovery"] = safe_recovery(recovery_context, operation="historical_attempt",
        phase=detail.get("phase") if detail else None, identity=identity,
        dispatch={"state": "dispatched" if bound else "unknown", "basis": "own_task_binding" if bound else "task_binding_not_established"},
        execution=result.get("execution"), presentation=result.get("presentation"),
        artifact_verification=(result.get("artifact_verification") or {}).get("status"),
        effects=detail.get("effects") if detail else None, scope="historical_attempt")
    return result


def _handler(reader, path, root):
    doc = reader.json(path, base=root)
    response = doc.get("response") or {}
    envelope = response.get("structuredContent")
    if not isinstance(envelope, dict):
        texts = [x.get("text", "") for x in response.get("content", []) if x.get("type") == "text"]
        try:
            envelope = json.loads("".join(texts))
        except (TypeError, json.JSONDecodeError) as exc:
            raise InspectionError("unsupported_evidence", "No structured MCP handler envelope") from exc
    if not isinstance(envelope, dict):
        raise InspectionError("unsupported_evidence", "Handler envelope must be an object")
    return doc.get("request") or {}, envelope, {"started": doc.get("utc_started"), "completed": doc.get("utc_completed")}


def _saved_evidence(reader, root, handoff, attempt):
    checks = []
    save_times = {}
    job_end = attempt.get("task_ended_at")
    for rel in handoff.get("save_receipts", [])[:2]:
        try:
            request, envelope, timing = _handler(reader, rel, root)
            args, data = request.get("arguments") or {}, envelope.get("data") or {}
            # execute_code replies embed the previous job receipt. Neither its
            # state nor module_result may certify this save operation.
            matched = (request.get("name") == "itasca_gui_job" and args.get("action") == "execute_code"
                       and args.get("job_id") == handoff.get("job_id") == data.get("job_id")
                       and data.get("task_id") == attempt["task_id"] and envelope.get("ok") is True
                       and isinstance(data.get("execution"), dict))
            save = _save_target(args.get("code", ""))
            started, completed = _epoch(timing["started"]), _epoch(timing["completed"])
            key = {"model": "sav", "project": "prj"}.get(save[0]) if save else None
            saved = (matched and key in handoff and _same_path(save[1], handoff[key])
                     and started is not None and completed is not None and job_end is not None
                     and job_end <= started <= completed)
            if saved:
                save_times[key] = completed
            checks.append(_check("save_operation", saved, "literal itasca save call, own handler operation and time after task; cached completion ignored", rel))
        except (InspectionError, OSError, TypeError) as exc:
            checks.append(_check("save_operation", False, str(exc)[:180], rel))
    files = {key: "present" if reader.present(handoff[key]) else "missing" for key in ("sav", "prj") if key in handoff}
    post_save = "unknown"
    if handoff.get("late_observation"):
        try:
            request, envelope, timing = _handler(reader, handoff["late_observation"], root)
            args, data = request.get("arguments") or {}, envelope.get("data") or {}
            output = (data.get("execution") or {}).get("output", "")
            # Only this operation's actual printed observation is consumed.
            lines = [line.split(" ", 1)[1] for line in output.splitlines()
                     if line.startswith(("FINAL_SAVED_COMPOSITION ", "FINAL_GRANULAR_OBSERVED "))]
            observed = json.loads(lines[0]) if len(lines) == 1 else {}
            at = _epoch(timing["started"])
            matched = (request.get("name") == "itasca_gui_job" and args.get("action") == "execute_code"
                       and envelope.get("ok") is True and args.get("job_id") == handoff.get("job_id") == data.get("job_id")
                       and data.get("task_id") == attempt["task_id"]
                       and set(save_times) == {"sav", "prj"} and at is not None and at >= max(save_times.values())
                       and observed.get("name") == attempt.get("plot") and observed.get("visible") is True
                       and observed.get("main_content_visible") is True and observed.get("cycle") == attempt.get("cycle"))
            post_save = "historical_visible" if matched else "unknown"
        except (InspectionError, OSError, TypeError, json.JSONDecodeError):
            pass
    return {"files": files, "checks": checks, "post_save_presentation": post_save,
            "limits": "file presence and recorded operations; bytes/physical validity not revalidated"}


def inspect_evidence(evidence_root):
    reader = Reader()
    root = reader.path(evidence_root)
    if root == EVIDENCE_BASE.absolute() or not root.is_dir():
        raise InspectionError("invalid_evidence_root", "Select one evidence directory below work, not work itself")
    handoff_path = root / "final-state/handoff.json"
    handoff = reader.json(handoff_path)
    job_id = _identifier(handoff.get("job_id"), r"[a-f0-9]{12}", "job_id")
    task_id = _identifier(handoff.get("task_id"), r"[a-f0-9]{6}", "task_id")
    source = root / ("itasca-job-" + job_id) / "run.json"
    job = reader.json(source)
    current = inspect_attempt(reader, job, source)
    matched = (current["task_id"] == task_id and current["request_id"] == handoff.get("request_id")
               and current["generation"] == handoff.get("generation")
               and (not handoff.get("plan_id") or current["plan_id"] == handoff["plan_id"]))
    if not matched:
        raise InspectionError("evidence_identity_conflict", "Handoff selector differs from the selected job identity")
    attempts = [current]
    report = handoff.get("report")
    review_reference = str(reader.path(report)) if report and reader.present(report) else None
    current["review"] = "referenced_not_machine_verified" if review_reference else "unknown"
    current["review_reference"] = review_reference
    current["native_validation"] = {"status": "unknown", "basis": "no new native parser or render is run"}
    native_path = root / "native-series-verification.json"
    if native_path.is_file() and current["execution"] == "completed":
        native = reader.json(native_path)
        reservations = native.get("reservation") or []
        generations = {r.get("generation") for r in reservations if isinstance(r, dict)}
        matched_native = (native.get("task_id") == task_id and generations == {current["generation"]}
                          and native.get("presentation_target") == current.get("plot")
                          and native.get("source") in current.get("exports", []))
        current["native_validation"] = {"status": "historical_verification_record" if matched_native and native.get("verified") is True else "unknown",
            "source": str(native_path), "identity_matched": matched_native,
            "basis": "existing external verification artifact; p2dat is not reparsed by this tool"}
    if current["execution"] == "completed":
        current["saved"] = _saved_evidence(reader, root, handoff, current)
    # Only explicitly named history tasks are sought in a bounded single-level
    # layout. Other jobs/plans in the root cannot promote the selected result.
    history = handoff.get("attempt_history", [])
    if len(history) > MAX_JOBS:
        raise InspectionError("evidence_limit", "Too many indexed attempts")
    jobs = None
    for entry in history:
        task = _identifier(entry.get("task"), r"[a-f0-9]{6}", "history task_id")
        if task == task_id:
            continue
        archive = None
        if current.get("stage_receipt"):
            archive = Path(current["stage_receipt"]).parent / ("review-rejected-" + task)
        if archive and (archive / "job-run.json").is_file():
            historical = inspect_attempt(reader, reader.json(archive / "job-run.json"), archive / "job-run.json", archived_stage=archive / "render-receipt.json")
            archive_matches = (historical["task_id"] == task and historical["plan_id"] == current["plan_id"]
                               and historical["request_id"] == current["request_id"]
                               and historical["generation"] == current["generation"])
            if not archive_matches:
                historical.update(execution="unknown", presentation="unknown", binding_status="conflict")
                historical["checks"].append(_check("archive_binding", False, "archive task/plan/request/generation differs from the indexed attempt"))
            defect_path = root / "completed-with-series-defect.json"
            if defect_path.is_file():
                defect = reader.json(defect_path)
                if (archive_matches and historical["execution"] == "completed" and defect.get("task_id") == task
                        and _generation(defect) == historical["generation"]
                        and all(r.get("figure") == "composition:" + historical["request_id"] for r in defect.get("reservations", []))
                        and defect.get("result_completed") is True and defect.get("native_duplicate_series_issue")):
                    historical["review"] = "review_rejected"
                    historical["review_basis"] = "structured defect report, not re-execution or a new native parse"
                    historical["review_reference"] = str(defect_path)
            attempts.append(historical)
            continue
        if jobs is None:
            paths = sorted(root.glob("itasca-job-*/run.json"))
            if len(paths) > MAX_JOBS:
                raise InspectionError("evidence_limit", "Too many jobs in this evidence layout")
            jobs = [(p, reader.json(p)) for p in paths]
        matches = [(p, j) for p, j in jobs if j.get("task_id") == task]
        if len(matches) == 1:
            historical = inspect_attempt(reader, matches[0][1], matches[0][0])
            # A named failure may precede the corrected plan; keep that original
            # plan/request explicitly rather than applying its state to this plan.
            historical["relationship"] = "handoff_indexed_prior_attempt"
            attempts.append(historical)
        else:
            attempts.append({"task_id": task, "execution": "unknown", "review": "unknown", "basis": "indexed task missing or ambiguous"})
    return {"schema_version": 1, "scope": "historical_evidence_replay", "layout": "it19_it20_module_handoff_v1",
            "evidence_root": str(root), "handoff_source": str(handoff_path), "selected_task_id": task_id,
            "attempts": attempts, "live_current": "unknown", "scientific_validity": "not_evaluated",
            "read_bytes": reader.total, "next_actions": [
                {"action": "inspect_references", "automatic": False, "precondition": "resolve unknown or conflicting evidence before claiming acceptance"},
                {"action": "observe_existing_task", "automatic": False, "precondition": "use the owning live session only when current state is required; never resend an uncertain execution"}],
            "limits": ["handoff is an index, not an acceptance vote", "manual review references are not machine-verified acceptance", "no Bridge/GUI/engine call, no artifact/registry/budget write"]}
