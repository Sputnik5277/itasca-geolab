"""Conservative E1 observation tools. These tools never execute engine code."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from typing import Any
from uuid import uuid4

import httpx
from fastmcp import FastMCP
from pydantic import Field

from itasca_mcp.config import get_bridge_config

from . import audit
from .envelope_v2 import build_v2
from .evidence import blank_provenance, check_reference, fuse, sources_complete
from .ledger import get_ledger
from .messages import TOOL_ERROR_MESSAGES
from .terminology import canonical_error_code
from .workflow_recovery import attach_recovery, recovery_context, safe_recovery

from mcp.types import ToolAnnotations

READ_DEADLINE = 5.0
_sessions: dict[str, dict[str, Any]] = {}


class ReadFailureError(Exception):
    def __init__(self, code: str, metadata: dict[str, Any]) -> None:
        super().__init__(code)
        self.code = code
        self.metadata = metadata


def _validate_task_list(response: dict[str, Any]) -> None:
    """Validate only the registry protocol used here; preserve raw failures."""
    tasks = response.get("data")
    if response["status"] != "success" or not isinstance(tasks, list):
        raise ValueError("invalid task-list response")
    for task in tasks:
        if not isinstance(task, dict) or not all(
            isinstance(task.get(key), str) and task[key].strip() for key in ("task_id", "status")
        ):
            raise ValueError("invalid task-list row")
    pagination = response.get("pagination")
    if pagination is None:
        return  # Legacy/missing metadata is incomplete, never proof of idle.
    if not isinstance(pagination, dict):
        raise ValueError("invalid task-list pagination")
    for key in ("offset", "total_count", "displayed_count", "limit"):
        if key not in pagination or key == "limit" and pagination[key] is None:
            continue
        value = pagination[key]
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("invalid task-list page number")
    if "has_more" in pagination and not isinstance(pagination["has_more"], bool):
        raise ValueError("invalid task-list has_more")
    displayed = pagination.get("displayed_count")
    total = pagination.get("total_count")
    offset = pagination.get("offset", 0)
    if displayed is not None and displayed != len(tasks):
        raise ValueError("task-list displayed count mismatch")
    if total is not None and offset + len(tasks) > total:
        raise ValueError("task-list total count mismatch")
    if total is not None and "has_more" in pagination and pagination["has_more"] != (offset + len(tasks) < total):
        raise ValueError("task-list continuation mismatch")


class RegistryReader:
    """Per-exchange overall cooperative deadline, separate from old client."""

    def __init__(self, endpoint: str) -> None:
        self.endpoint = endpoint

    async def _exchange(self, command: str, payload: dict[str, Any]) -> Any:
        async with httpx.AsyncClient(base_url=self.endpoint, trust_env=False) as client:
            if command == "health":
                response = await client.get("/health", timeout=READ_DEADLINE)
            else:
                message = {"type": command, "request_id": str(uuid4()), **payload}
                response = await client.post(f"/{command}", json=message, timeout=READ_DEADLINE)
            response.raise_for_status()
            return response.json()

    async def read(
        self,
        command: str,
        payload: dict[str, Any],
        *,
        retry: bool = True,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        attempts: list[dict[str, Any]] = []
        for number in range(1, 3 if retry else 2):
            attempt = {"number": number, "observation_id": str(uuid4()), "started_at": audit.now()}
            retryable = False
            protocol_message: str | None = None
            response: Any = None
            try:
                # Unlike httpx per-phase timeouts this surrounds the whole exchange,
                # including its connection/context lifecycle. Cancellation propagates.
                response = await asyncio.wait_for(self._exchange(command, payload), READ_DEADLINE)
                if not isinstance(response, dict) or not isinstance(response.get("status"), str):
                    raise ValueError("invalid bridge envelope")
                if command == "health" and (
                    response["status"] != "success"
                    or not all(
                        isinstance(response.get(key), str) and response[key] for key in ("version", "runtime_mode")
                    )
                ):
                    raise ValueError("invalid or unhealthy health response")
                if command == "list_tasks":
                    _validate_task_list(response)
                if (
                    command == "check_task_status"
                    and response.get("data") is not None
                    and not isinstance(response["data"], dict)
                ):
                    raise ValueError("invalid task-status response")
            except asyncio.CancelledError:
                raise
            except (TimeoutError, httpx.TimeoutException):
                code, retryable = "registry_timeout", True
            except (httpx.ConnectError, httpx.ReadError):
                code, retryable = "bridge_unreachable", True
            except (
                ValueError,
                TypeError,
                httpx.HTTPStatusError,
                httpx.ProtocolError,
                httpx.InvalidURL,
                httpx.UnsupportedProtocol,
            ) as exc:
                code = "protocol_error"
                protocol_message = str(exc)
            else:
                attempt.update({"ended_at": audit.now(), "status": "ok"})
                attempts.append(attempt)
                return response, {
                    "started_at": attempts[0]["started_at"],
                    "ended_at": attempt["ended_at"],
                    "observed_at": attempt["ended_at"],
                    "observation_id": attempt["observation_id"],
                    "attempts": attempts,
                }
            attempt.update({"ended_at": audit.now(), "status": code})
            attempts.append(attempt)
            if not retryable or number == (2 if retry else 1):
                raise ReadFailureError(
                    code,
                    {
                        "started_at": attempts[0]["started_at"],
                        "ended_at": attempt["ended_at"],
                        "observed_at": None,
                        "attempts": attempts,
                        "observation_id": attempt["observation_id"],
                        "invalid_response": response,
                        "source_error": {"code": code, "message": protocol_message},
                    },
                )
        raise AssertionError("unreachable retry loop")


def _warnings() -> list[dict[str, str]]:
    return (
        [{"code": "audit_degraded", "message": "Execution audit has a known durability gap"}]
        if audit.audit_status()["degraded"]
        else []
    )


def _endpoint() -> str:
    return get_bridge_config().url.rstrip("/")


def _session(session_id: str) -> dict[str, Any] | None:
    session = _sessions.get(session_id)
    return session if session and session["endpoint_key"] == _endpoint() else None


def _legacy_error(code: str, message: str) -> dict[str, Any]:
    """An error dict that keeps the legacy code and adds the canonical one.

    ``code`` is the string callers already branch on. The canonical spelling
    is added only when it differs, so a code that is already prefixed (or
    unknown to the table) is returned unchanged.
    """
    error: dict[str, Any] = {"code": code, "message": message}
    canonical = canonical_error_code(code)
    if canonical != code:
        error["canonical_code"] = canonical
    return error


def _error(tool: str, code: str, *, session_id: str | None = None) -> dict[str, Any]:
    # The code used to be echoed as the message, so `unknown_session` came back
    # as {"code": "unknown_session", "message": "unknown_session"} - accurate and
    # useless to a caller deciding its next move. The table supplies a sentence;
    # a code absent from it keeps its own text so nothing is hidden.
    #
    # The canonical, domain-prefixed spelling is published alongside the legacy
    # code. ``code`` stays primary: every existing caller branches on it.
    canonical = canonical_error_code(code)
    error: dict[str, Any] = {"code": code, "message": TOOL_ERROR_MESSAGES.get(code, code)}
    if canonical != code:
        error["canonical_code"] = canonical
    return build_v2(
        tool,
        ok=False,
        state="UNKNOWN" if tool == "itasca_run_status" else "NOT_APPLICABLE",
        session_id=session_id,
        error=error,
        warnings=_warnings(),
        data={"provenance": blank_provenance()} if tool == "itasca_run_status" else {},
    )


async def session_open() -> dict[str, Any]:
    endpoint = _endpoint()
    reader = RegistryReader(endpoint)
    try:
        health, observation = await reader.read("health", {}, retry=False)
    except ReadFailureError as exc:
        error = _legacy_error(exc.code, exc.code)
        return build_v2(
            "itasca_session_open",
            ok=False,
            state="NOT_APPLICABLE",
            error=error,
            warnings=_warnings(),
            data={"health_observation": exc.metadata, "transport_alive": False},
            next_actions=["Manually check the configured GUI/bridge; no engine code was sent"],
        )
    existing = next((value for value in _sessions.values() if value["endpoint_key"] == endpoint), None)
    session = existing or {
        "session_id": str(uuid4()),
        "process_instance_id": audit.PROCESS_INSTANCE_ID,
        "endpoint_key": endpoint,
        "created_at": observation["observed_at"],
    }
    session["last_observed_at"] = observation["observed_at"]
    _sessions[session["session_id"]] = session
    audit.bind_session(endpoint, session["session_id"])
    warnings = _warnings() + [
        {
            "code": "identity_unverified",
            "message": "HTTP liveness does not establish engine identity or main-thread readiness",
        }
    ]
    active: dict[str, Any] = {"complete": False, "tasks": [], "observed_at": None}
    registry_ok = False
    registry_response: dict[str, Any] | None = None
    try:
        tasks, registry_observation = await reader.read("list_tasks", {"offset": 0, "limit": 100})
        registry_response = tasks
        registry_ok = True
        pagination = tasks.get("pagination") or {}
        complete = (
            pagination.get("has_more") is False
            and pagination.get("offset", 0) == 0
            and pagination.get("displayed_count") == len(tasks["data"])
            and pagination.get("total_count") == len(tasks["data"])
            and all(
                task["status"] in {"pending", "running", "completed", "failed", "interrupted"} for task in tasks["data"]
            )
        )
        active = {
            "complete": complete,
            "tasks": [
                task
                for task in tasks["data"]
                if isinstance(task, dict) and task.get("status") in {"pending", "running"}
            ],
            "observed_at": registry_observation["observed_at"],
            "observation": registry_observation,
            "atomic_execution_gate": False,
        }
        if not complete:
            warnings.append({"code": "task_list_incomplete", "message": "Unseen pages may contain active tasks"})
    except ReadFailureError as exc:
        invalid = exc.metadata.get("invalid_response")
        registry_response = invalid if isinstance(invalid, dict) else None
        active["observation"] = exc.metadata
        warnings.append({"code": exc.code, "message": "Health is valid but registry observation is unavailable"})
    return build_v2(
        "itasca_session_open",
        ok=True,
        state="NOT_APPLICABLE",
        session_id=session["session_id"],
        warnings=warnings,
        data={
            **session,
            "raw_health_response": health,
            "raw_registry_response": registry_response,
            "health_observation": observation,
            "transport_alive": True,
            "registry_query_ok": registry_ok,
            "bridge_version": health["version"],
            "runtime_mode": health["runtime_mode"],
            "engine_ready": None,
            "software": None,
            "product_version": None,
            "engine_identity_status": "unverified",
            "bridge_epoch": "unverified",
            "main_thread_executable": "unverified",
            "active_task_observation": active,
        },
    )


def _history(events: list[dict[str, Any]], provenance: dict[str, Any]) -> dict[str, Any] | None:
    found = next(
        (
            event
            for event in reversed(events)
            if event["event_type"] in {"observation", "call_returned", "transport_returned"}
        ),
        None,
    )
    if found is None:
        found = next((event for event in events if event["event_type"] == "call_intent"), None)
    if found is None:
        return None
    payload = found["payload"]
    old_provenance = payload.get("provenance") or {}
    old_bridge = old_provenance.get("bridge") or {}
    references = old_bridge.get("evidence_refs") or ([payload["response_ref"]] if payload.get("response_ref") else [])
    bridge = provenance["bridge"]
    bridge.update(
        {
            "status": "stale",
            "reason": "ledger_history_only",
            "queried": bridge["queried"],
            "raw_state": old_bridge.get("raw_state", payload.get("raw_status")),
            "observed_at": old_bridge.get("observed_at", found["occurred_at"]),
            "target_ref": {"binding_status": "stale"},
            "evidence_refs": [check_reference(reference) for reference in references if isinstance(reference, dict)],
        }
    )
    return found


def _bridge_epoch_status(submitted: Any, observed: Any) -> str:
    """Compare the bridge instance that accepted the task with the one answering."""
    submitted_id = submitted.get("instance_id") if isinstance(submitted, dict) else None
    observed_id = observed.get("instance_id") if isinstance(observed, dict) else None
    if not submitted_id or not observed_id:
        return "unverified"
    return "verified" if submitted_id == observed_id else "restarted"


def _submitted_bridge_instance(events: list[dict[str, Any]], task_id: str | None) -> dict[str, Any] | None:
    found = None
    for event in events:
        if event.get("event_type") != "task_binding":
            continue
        payload = event.get("payload") or {}
        if task_id is not None and payload.get("task_id") != task_id:
            continue
        instance = payload.get("bridge_instance")
        if isinstance(instance, dict):
            found = instance
    return found


def _note_bridge_epoch(result: dict[str, Any], provenance: dict[str, Any]) -> None:
    target = (provenance.get("bridge") or {}).get("target_ref") or {}
    if target.get("bridge_epoch_status") == "restarted":
        result["reason_codes"].append("bridge_restarted_between_submit_and_status")


def _artifact_provenance(
    declared: list[dict[str, Any]],
    observed: list[dict[str, Any]],
    *,
    terminal: bool,
    trusted_binding: bool,
    execution_id: str,
    task_id: str | None,
    endpoint: str,
    start_time: Any = None,
    end_time: Any = None,
    observed_at: str | None = None,
    stale: bool = False,
    manifest_ref: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Describe declared outputs without treating their presence as task success."""
    artifact: dict[str, Any] = blank_provenance()["artifact"]
    target = {
        "endpoint_key": endpoint,
        "execution_id": execution_id,
        "task_id": task_id,
        "window_id": str(start_time) if start_time is not None else "unknown",
        "binding_status": "unbound",
        "declared_count": len(declared),
    }
    references = [check_reference(manifest_ref)] if isinstance(manifest_ref, dict) else []
    # A file-class source must be bound to *this* submission, or a stale file
    # from an earlier run can be presented as this run's output. The timestamp
    # comes from the execution window, never from the filesystem (mtime is
    # exactly the value a stale artifact would carry).
    #
    # ``since`` goes on the source itself, not only on a reference: the fuse
    # gate reads ``source.get("since")`` to decide whether this source may
    # vote, so a reference that carries it while the source does not leaves
    # the source ineligible.
    source_since = str(start_time) if start_time is not None else None
    if source_since is not None:
        try:
            references.append(check_reference(
                {"kind": "file", "path": f"execution_window:{start_time}",
                 "since": source_since}))
        except Exception:
            pass
    if not declared:
        artifact.update({"status": "disabled", "reason": "no_declared_outputs", "target_ref": {}})
        return artifact
    artifact.update({"target_ref": target, "evidence_refs": references})
    if source_since is not None:
        artifact["since"] = source_since
    if not trusted_binding:
        artifact.update(
            {
                "status": "unbound",
                "target_ref": {**target, "binding_status": "unbound"},
                "reason": "task_binding_unverified",
            }
        )
        return artifact
    statuses = [str((item.get("observation") or {}).get("status", "not_checked")) for item in observed]
    all_present = len(statuses) == len(declared) and all(status == "present" for status in statuses)
    if stale:
        artifact.update(
            {
                "queried": True,
                "status": "stale",
                "reason": "ledger_history_only",
                "observed_at": observed_at,
                "target_ref": {**target, "binding_status": "stale"},
                "complete": all_present,
                "supports": "success" if all_present else "unknown",
                "start_time": start_time,
                "end_time": end_time,
            }
        )
        return artifact
    if not terminal:
        artifact.update({"status": "pending", "reason": "task_not_terminal"})
        return artifact
    if all_present:
        status, reason, binding = "ok", "declared_outputs_observed", "bound"
    elif "preexisting_unchanged" in statuses:
        status, reason, binding = "incomplete", "declared_outputs_preexisting_unchanged", "bound"
    else:
        status, reason, binding = "incomplete", "declared_outputs_incomplete", "bound"
    artifact.update(
        {
            "queried": True,
            "status": status,
            "reason": reason,
            "observed_at": observed_at,
            "target_ref": {**target, "binding_status": binding},
            "complete": all_present,
            "supports": "success" if all_present else "unknown",
            "start_time": start_time,
            "end_time": end_time,
        }
    )
    return artifact


def _association(events: list[dict[str, Any]], response: dict[str, Any]) -> bool:
    """Detect conflicting locators; matching locators still do not prove epoch."""
    data = response.get("data") or {}
    intent = next((event for event in events if event["event_type"] == "call_intent"), None)
    if not intent:
        return False
    expected_path = intent["payload"].get("script_path")
    actual_path = data.get("entry_script") or data.get("script_path")
    if expected_path and actual_path and str(expected_path) != str(actual_path):
        return True
    # Bridge times belong to the bridge clock. Local audit timestamps cannot
    # establish a contradiction or bind a session without a clock relationship.
    return False


async def run_status(
    session_id: str,
    execution_id: str | None = None,
    task_id: str | None = None,
    skip_newest: int = 0,
    limit: int = 64,
) -> dict[str, Any]:
    tool = "itasca_run_status"
    session = _session(session_id)
    if session is None:
        return _error(tool, "unknown_session")
    if bool(execution_id) == bool(task_id) or skip_newest < 0 or not 1 <= limit <= 128:
        return _error(tool, "invalid_selector_or_pagination", session_id=session_id)
    endpoint = session["endpoint_key"]
    provenance = blank_provenance()
    warnings = _warnings()
    events: list[dict[str, Any]] = []
    ledger_error = False
    try:
        events = get_ledger().find(execution_id) if execution_id else get_ledger().find_task(endpoint, str(task_id))
    except Exception as exc:
        ledger_error = True
        audit.note_failure("history_read", exc, {"execution_id": execution_id})
        warnings.append({"code": "audit_history_unavailable", "message": type(exc).__name__})
    if execution_id and any(event["endpoint_key"] != endpoint for event in events):
        return _error(tool, "execution_endpoint_mismatch", session_id=session_id)
    if execution_id:
        audit.recover_execution(events)
    if execution_id and not events:
        result = fuse(provenance, historical=True)
        return build_v2(
            tool,
            ok=not ledger_error,
            session_id=session_id,
            execution_id=execution_id,
            state="UNKNOWN",
            data={
                **result,
                "provenance": provenance,
                "reason_codes": ["execution_not_found"],
                "freshness": "unverified",
            },
            warnings=warnings,
            error=_legacy_error("audit_history_unavailable", "History could not be read")
            if ledger_error
            else None,
        )
    multiple_task_ids = False
    if execution_id:
        ids = {event["payload"].get("task_id") for event in events if event["payload"].get("task_id")}
        if len(ids) == 1:
            task_id = ids.pop()
        multiple_task_ids = len(ids) > 1
    # The execution selector needs the same complete reverse mapping as the
    # bare-task selector, but foreign execution observations stay out of events.
    mapping_events = events
    mapping_error = ledger_error
    if execution_id and task_id:
        try:
            mapping_events = get_ledger().find_task(endpoint, task_id)
        except Exception as exc:
            mapping_error = True
            mapping_events = []
            audit.note_failure("task_mapping_read", exc, {"execution_id": execution_id})
            warnings.append({"code": "task_mapping_unavailable", "message": type(exc).__name__})
    mappings = {
        event["execution_id"]
        for event in mapping_events
        if event["endpoint_key"] == endpoint and event["payload"].get("task_id") == task_id
    }
    collision = multiple_task_ids or len(mappings) > 1
    mapping_status = (
        "unavailable"
        if mapping_error
        else "ambiguous"
        if collision
        else "inconsistent"
        if execution_id and task_id and execution_id not in mappings
        else "unique"
        if mappings
        else "unregistered"
        if task_id
        else "not_applicable"
    )
    task_mapping: dict[str, Any] = {
        "status": mapping_status,
        "execution_ids": sorted(mappings),
        "atomic_with_registry": False,
        "observations": [{"phase": "before_registry", "observed_at": audit.now(), "execution_ids": sorted(mappings)}],
    }
    live = False
    history_event = None
    logs: dict[str, Any] = {"tail": "", "complete": False}
    raw_registry_response: dict[str, Any] | None = None
    if task_id:
        try:
            response, observation = await RegistryReader(endpoint).read(
                "check_task_status",
                {
                    "task_id": task_id,
                    "skip_newest": skip_newest,
                    "limit": limit,
                },
            )
            live = True
            raw_registry_response = response
            if not mapping_error:
                try:
                    latest_events = get_ledger().find_task(endpoint, task_id)
                except Exception as exc:
                    mapping_error = True
                    mapping_status = "ambiguous" if collision else "unavailable"
                    audit.note_failure("post_registry_task_mapping", exc, {"execution_id": execution_id})
                    warnings.append({"code": "task_mapping_unavailable", "message": type(exc).__name__})
                else:
                    latest_ids = {
                        event["execution_id"]
                        for event in latest_events
                        if event["endpoint_key"] == endpoint and event["payload"].get("task_id") == task_id
                    }
                    task_mapping["observations"].append(
                        {
                            "phase": "after_registry",
                            "observed_at": audit.now(),
                            "execution_ids": sorted(latest_ids),
                        }
                    )
                    mappings |= latest_ids
                    collision = collision or len(mappings) > 1
                    mapping_status = (
                        "ambiguous"
                        if collision
                        else "inconsistent"
                        if mapping_status == "inconsistent" or execution_id and execution_id not in latest_ids
                        else "unique"
                        if mappings
                        else "unregistered"
                    )
                task_mapping.update({"status": mapping_status, "execution_ids": sorted(mappings)})
            data = response.get("data") or {}
            observed_instance = response.get("bridge_instance")
            epoch_status = _bridge_epoch_status(
                _submitted_bridge_instance(mapping_events, task_id),
                observed_instance,
            )
            conflict = (
                collision or data.get("task_id") not in (None, task_id) or _association(events, response)
            )
            if conflict:
                binding_status = "conflict"
            elif epoch_status == "restarted" or mapping_status in {"unavailable", "inconsistent"}:
                binding_status = "unbound"
            elif epoch_status == "verified":
                binding_status = "bound"
            else:
                binding_status = "registry_only"
            task_mapping["atomic_with_registry"] = binding_status == "bound"
            target = {
                "endpoint_key": endpoint,
                "local_session_id": session_id,
                "bridge_epoch_status": epoch_status,
                "bridge_instance_id": observed_instance.get("instance_id")
                if isinstance(observed_instance, dict)
                else None,
                "execution_id": execution_id,
                "task_id": task_id,
                "window_id": str(data.get("start_time", "unknown")),
                "binding_status": binding_status,
                "task_mapping_status": mapping_status,
                "observed_task_id": data.get("task_id"),
            }
            provenance["bridge"].update(
                {
                    **observation,
                    "queried": True,
                    "status": "ok",
                    "complete": True,
                    "reason": "live_registry_observation",
                    "raw_state": response["status"],
                    "start_time": data.get("start_time"),
                    "end_time": data.get("end_time"),
                    "target_ref": target,
                }
            )
            logs = {
                "tail": data.get("output") or "",
                "complete": False,
                "pagination": data.get("pagination"),
                "upstream_complete": "unknown",
            }
        except ReadFailureError as exc:
            provenance["bridge"].update(
                {
                    **exc.metadata,
                    "queried": True,
                    "status": "timeout" if exc.code == "registry_timeout" else "unavailable",
                    "reason": exc.code,
                    "source_error": {"code": exc.code},
                }
            )
    ambiguous_history = not live and not execution_id and collision
    if not live and not ambiguous_history:
        history_event = _history(events, provenance)
    elif ambiguous_history:
        provenance["bridge"].update(
            {
                "status": "conflict",
                "reason": "ambiguous_task_history_no_selection",
                "target_ref": {"binding_status": "conflict"},
            }
        )
    result = fuse(provenance, historical=not live)
    historical_failure = ambiguous_history and any(event["payload"].get("raw_status") == "failed" for event in events)
    if ambiguous_history:
        result["reason_codes"].append("ambiguous_task_history")
        result["failure_observed"] = historical_failure
    _note_bridge_epoch(result, provenance)
    ok = live or history_event is not None or ambiguous_history and bool(events)
    data_out = {
        **result,
        "provenance": provenance,
        "correlation": "ledger_locators_only" if execution_id else "registry_only",
        "freshness": (
            "registry_observed_same_instance"
            if live and provenance["bridge"].get("target_ref", {}).get("bridge_epoch_status") == "verified"
            else "registry_observed_epoch_unverified"
            if live
            else "unverified"
        ),
        "history_observed_at": provenance["bridge"]["observed_at"] if history_event else None,
        "historical_failure_observed": historical_failure,
        "evidence_complete": sources_complete(provenance),
        "raw_registry_response": raw_registry_response,
        "task_mapping": task_mapping,
    }
    # Explicit execution IDs can recover their own snapshot without binding a task.
    associated_id = execution_id or (next(iter(mappings)) if mapping_status == "unique" else None)
    target = provenance["bridge"].get("target_ref") or {}
    artifact_context: dict[str, Any] | None = None
    if associated_id:
        try:
            associated_events = events if execution_id == associated_id else get_ledger().find(associated_id)
            binding = next(
                (
                    e
                    for e in reversed(associated_events)
                    if e["event_type"] == "task_binding" and e["payload"].get("task_id") == task_id
                ),
                None,
            )
            manifest = next((e for e in associated_events if e["event_type"] == "snapshot_manifest"), None)
            matching_binding = bool(
                binding and manifest and binding["payload"].get("manifest_id") == manifest["payload"].get("manifest_id")
            )
            trusted_binding = bool(
                matching_binding
                and (binding or {}).get("payload", {}).get("outcome") == "pending"
                and mapping_status == "unique"
                and target.get("binding_status") != "conflict"
            )
            if manifest and (execution_id or trusted_binding):
                from . import snapshot

                payload = manifest["payload"]
                data_out["code_snapshot"] = {
                    "execution_id": associated_id,
                    "task_id": task_id if trusted_binding else None,
                    "manifest_id": payload["manifest_id"],
                    "manifest_ref": payload["manifest_ref"],
                    "inputs": payload.get("inputs", []),
                }
                declared = payload.get("output_files")
                if declared is not None:
                    data_out["result_observed_at"] = None
                    terminal = (
                        trusted_binding
                        and live
                        and raw_registry_response is not None
                        and raw_registry_response["status"] in {"completed", "failed", "interrupted"}
                        and target.get("binding_status") in {"registry_only", "bound"}
                    )
                    prior = next((e for e in associated_events if e["event_type"] == "result_observation"), None)
                    if prior and trusted_binding:
                        data_out["result_files"] = prior["payload"]["result_files"]
                        data_out["result_observed_at"] = prior["occurred_at"]
                    else:
                        observed = []
                        for item in declared:
                            entry = {**item, "observation": {"status": "not_checked"}}
                            if terminal:
                                try:
                                    current = snapshot.output_metadata(snapshot._lexical_path(item["path"]))
                                    if current["status"] == "present" and current == item["baseline"]:
                                        current["status"] = "preexisting_unchanged"
                                    entry["observation"] = current
                                except (OSError, ValueError) as exc:
                                    entry["observation"] = {"status": "unavailable", "reason": str(exc)}
                            observed.append(entry)
                        data_out["result_files"] = observed
                        if terminal:
                            event = {
                                "event_id": payload["result_event_id"],
                                "execution_id": associated_id,
                                "process_instance_id": audit.PROCESS_INSTANCE_ID,
                                "session_id": session_id,
                                "endpoint_key": endpoint,
                                "event_type": "result_observation",
                                "occurred_at": audit.now(),
                                "payload": {"task_id": task_id, "result_files": observed},
                            }
                            data_out["result_observed_at"] = event["occurred_at"]
                            try:
                                get_ledger().append(event)
                            except Exception as exc:
                                # A concurrent observer may have committed the reserved ID first.
                                saved = next(
                                    (e for e in get_ledger().find(associated_id) if e["event_id"] == event["event_id"]),
                                    None,
                                )
                                if saved:
                                    data_out["result_files"] = saved["payload"]["result_files"]
                                    data_out["result_observed_at"] = saved["occurred_at"]
                                else:
                                    warnings.append(
                                        {
                                            "code": "result_observation_degraded",
                                            "message": f"Not persisted ({type(exc).__name__}); task was not resent",
                                        }
                                    )
                    artifact_context = {
                        "declared": declared,
                        "observed": data_out.get("result_files") or [],
                        "terminal": terminal,
                        "trusted_binding": trusted_binding,
                        "execution_id": associated_id,
                        "task_id": task_id,
                        "endpoint": endpoint,
                        "start_time": provenance["bridge"].get("start_time"),
                        "end_time": provenance["bridge"].get("end_time"),
                        "observed_at": data_out.get("result_observed_at"),
                        "stale": not live and prior is not None,
                        "manifest_ref": payload.get("manifest_ref"),
                    }
        except Exception as exc:
            warnings.append({"code": "result_association_degraded", "message": str(exc)})
    if artifact_context is not None:
        provenance["artifact"] = _artifact_provenance(**artifact_context)
        result = fuse(provenance, historical=not live)
        _note_bridge_epoch(result, provenance)
        if ambiguous_history:
            result["reason_codes"].append("ambiguous_task_history")
            result["failure_observed"] = historical_failure
        if "loss_status" in result:
            data_out["loss_status"] = result["loss_status"]
        else:
            data_out.pop("loss_status", None)
        data_out.update(result)
        data_out["evidence_complete"] = sources_complete(provenance)
        data_out["provenance"] = provenance
    if execution_id:
        audit.record_observation(execution_id, endpoint, session_id, {"task_id": task_id, **data_out})
    if audit.audit_status()["degraded"] and not any(warning["code"] == "audit_degraded" for warning in warnings):
        warnings.extend(_warnings())
    return build_v2(
        tool,
        ok=ok,
        state=result["state"],
        session_id=session_id,
        execution_id=execution_id,
        data=data_out,
        logs=logs,
        warnings=warnings,
        error=None
        if ok
        else _legacy_error(
            "registry_unavailable", "No current or historical observation available"
        ),
        next_actions=["Query registry status later; do not resend an uncertain execution"],
    )


def register(mcp: FastMCP) -> None:
    async def invoke(tool: str, operation: Awaitable[dict[str, Any]], task_id=None) -> dict[str, Any]:
        try:
            payload = await operation
        except Exception:
            payload = _error(tool, "internal_error")
        try:
            data = payload.get("data") or {}
            task = task_id or data.get("task_id") or (data.get("correlation") or {}).get("task_id")
            recovery = safe_recovery(recovery_context, operation=tool,
                identity={"task_id": task}, scope="registry_audit_observation",
                execution=data.get("observed_task_state"),
                dispatch={"state": "unknown", "basis": "observation_does_not_authorize_or_repeat_submission"})
            recovery["observer_identity"] = {"session_id": payload.get("session_id"), "execution_id": payload.get("execution_id")}
            if task and payload.get("session_id"):
                recovery["next_actions"].insert(0, {"tool": "itasca_run_status", "arguments": {
                    "session_id": payload["session_id"], "task_id": task}, "automatic": False,
                    "preconditions": ["same observer session and original endpoint"],
                    "effects": ["read registry and audit; may append an observation record; no engine submission"],
                    "authorization": "read_only_engine_observation"})
            return attach_recovery(payload, recovery)
        except Exception:
            # Preserve the original result/error if only diagnostics degraded.
            return attach_recovery(payload, safe_recovery(recovery_context, operation=tool))

    @mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=False, destructiveHint=False,
    idempotentHint=True, openWorldHint=False))
    async def itasca_session_open() -> dict[str, Any]:
        """Open the observer session that itasca_run_status requires.

        Call this first, then submit with itasca_execute_task(snapshot_enabled=True),
        then pass the returned session_id and execution_id to itasca_run_status.
        Health and registry are observed only; engine identity and main-thread
        readiness stay unverified and are reported as such.
        """
        return await invoke("itasca_session_open", session_open())

    @mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=False))
    async def itasca_run_status(
        session_id: str = Field(
            ...,
            description=(
                "Observer session id from itasca_session_open. Sessions do not survive "
                "a server restart, and an id from another bridge endpoint is rejected."
            ),
        ),
        execution_id: str | None = Field(None, description="Full audit execution ID; exclusive with task_id."),
        task_id: str | None = Field(None, description="Bridge task ID; exclusive with execution_id."),
        skip_newest: int = Field(0, ge=0, description="Newest output lines to skip (tail-biased: count back from the newest)."),
        limit: int = Field(64, ge=1, le=128, description="Output line window size."),
    ) -> dict[str, Any]:
        """Query registry and audit evidence without executing engine code; unknown remains explicit.

        This is the evidence-binding path: it answers "which bridge instance ran
        this execution, and did the declared output files appear?".
        itasca_check_task_status answers the different question "what did the task
        print". Nothing here starts a GUI or dispatches engine code.
        """
        return await invoke("itasca_run_status", run_status(session_id, execution_id, task_id, skip_newest, limit), task_id)
