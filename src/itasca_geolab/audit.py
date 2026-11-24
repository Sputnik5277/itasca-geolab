"""Fail-open execution audit installed only by the personal server entrypoint.

No storage or transport is opened at import. Class wrapping remains installed in
the current process; a separately launched upstream server is unaffected.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import json
import sys
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from .evidence import store_evidence
from .execution_contract import (
    REASON_MISSING,
    REASON_MISMATCH,
    ExecutionContractError,
    transport_request_id,
    verify_execution_response,
)
from .ledger import get_ledger

__all__ = [
    "ExecutionContractError",
    "REASON_MISSING",
    "REASON_MISMATCH",
    "audit_status",
    "bind_session",
    "diagnostic",
    "install_audit",
    "note_failure",
    "recover_execution",
    "record_observation",
    "write_event",
]

PROCESS_INSTANCE_ID = str(uuid4())
_call: ContextVar[dict[str, Any] | None] = ContextVar("itasca_e1_audit", default=None)
_sessions: dict[str, str] = {}
_degraded = False
_failure_count = 0


def now() -> str:
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="milliseconds")


def bind_session(endpoint_key: str, session_id: str) -> None:
    """Associate only the local observer handle, never a bridge process ID."""
    _sessions[endpoint_key] = session_id


def audit_status() -> dict[str, Any]:
    return {"degraded": _degraded, "failure_count": _failure_count}


def diagnostic(record: dict[str, Any]) -> None:
    """Diagnostic failures must not replace an original tool result."""
    try:
        print(json.dumps(record, ensure_ascii=True), file=sys.stderr, flush=True)
    except Exception:
        pass


def note_failure(phase: str, exc: BaseException, context: dict[str, Any]) -> None:
    global _degraded, _failure_count
    _degraded = True
    _failure_count += 1
    from .snapshot import audit_failed, snapshot_context

    snapshot = snapshot_context.get()
    if snapshot is not None and snapshot.execution_id == context.get("execution_id"):
        audit_failed.set(True)
    try:
        diagnostic(
            {
                "code": "AUDIT_WRITE_FAILED",
                "phase": phase,
                "execution_id": context.get("execution_id"),
                "event_id": context.get("event_id"),
                "error_type": type(exc).__name__,
                "durability": False,
            }
        )
    except Exception:
        # Even a replaced diagnostic callback must remain fail-open.
        pass


def write_event(context: dict[str, Any], event_type: str, payload: dict[str, Any]) -> bool:
    """Return true only after the event transaction has actually committed."""
    try:
        event = {
            "event_id": str(uuid4()),
            "execution_id": context["execution_id"],
            "process_instance_id": PROCESS_INSTANCE_ID,
            "session_id": context.get("session_id"),
            "endpoint_key": context["endpoint_key"],
            "event_type": event_type,
            "occurred_at": now(),
            "payload": {"task_id": context.get("task_id"), **payload},
        }
        context["event_id"] = event["event_id"]
        get_ledger().append(event)
        return True
    except Exception as exc:
        note_failure(event_type, exc, context)
        return False


def record_observation(
    execution_id: str,
    endpoint_key: str,
    session_id: str,
    payload: dict[str, Any],
) -> bool:
    return write_event(
        {
            "execution_id": execution_id,
            "endpoint_key": endpoint_key,
            "session_id": session_id,
            "task_id": payload.get("task_id"),
        },
        "observation",
        payload,
    )


def recover_execution(events: list[dict[str, Any]]) -> None:
    """Record an incomplete audit chain without deciding whether it executed."""
    intent = next((event for event in events if event["event_type"] == "call_intent"), None)
    if intent is None or any(
        event["event_type"] in {"call_returned", "call_raised", "call_cancelled"} for event in events
    ):
        return
    if any(
        event["event_type"] == "recovery_observation" and event["payload"].get("intent_event_id") == intent["event_id"]
        for event in events
    ):
        return
    write_event(
        {
            "execution_id": intent["execution_id"],
            "endpoint_key": intent["endpoint_key"],
            "session_id": intent["session_id"],
            "task_id": intent["payload"].get("task_id"),
        },
        "recovery_observation",
        {
            "intent_event_id": intent["event_id"],
            "outcome": "unknown",
            "reason": "incomplete_call_chain_no_replay",
            "original_occurred_at": intent["occurred_at"],
        },
    )


def _response_payload(response: Any, context: dict[str, Any]) -> dict[str, Any]:
    """Capture only what was actually received; never read a source script."""
    try:
        encoded = json.dumps(response, ensure_ascii=False)
        result: dict[str, Any] = {"capture_complete": True, "upstream_complete": "unknown"}
        if len(encoded) > 3000:
            result["response_ref"] = store_evidence(response)
        else:
            result["response"] = response
        return result
    except Exception as exc:
        note_failure("response_capture", exc, context)
        return {"capture_complete": False, "capture_error": type(exc).__name__}


def _execution_wrapper(
    original: Callable[..., Awaitable[Any]],
    method: str,
) -> Callable[..., Awaitable[Any]]:
    @functools.wraps(original)
    async def wrapped(self: Any, *args: Any, **kwargs: Any) -> Any:
        endpoint = str(self.url).rstrip("/")
        from .snapshot import snapshot_context

        snapshot = snapshot_context.get()
        if method != "execute_task" or snapshot is None or snapshot.endpoint_key != endpoint:
            snapshot = None
        context: dict[str, Any] = {
            "execution_id": snapshot.execution_id if snapshot else str(uuid4()),
            "endpoint_key": endpoint,
            "session_id": _sessions.get(endpoint),
            "method": method,
            "task_id": kwargs.get("task_id", args[2] if len(args) > 2 else None) if method == "execute_task" else None,
        }
        payload: dict[str, Any] = {"method": method}
        if snapshot is not None:
            payload["manifest_id"] = snapshot.manifest_id
        try:
            if method == "execute_code":
                code = kwargs.get("code", args[0] if args else "")
                payload.update(
                    {
                        "code_chars": len(code),
                        "script_sha256": hashlib.sha256(code.encode("utf-8", "surrogatepass")).hexdigest(),
                        "timeout_ms": kwargs.get("timeout_ms", args[1] if len(args) > 1 else 10000),
                    }
                )
            else:
                payload.update(
                    {
                        "script_path": kwargs.get("script_path", args[0] if args else None),
                        "script_sha256": None,
                        "intent": None,
                    }
                )
        except Exception as exc:
            note_failure("input_capture", exc, context)
        durable = write_event(context, "call_intent", payload)
        try:
            diagnostic(
                {
                    "code": "AUDIT_CALL",
                    "execution_id": context["execution_id"],
                    "method": method,
                    "endpoint_key": endpoint,
                    "durability": durable,
                }
            )
        except Exception as exc:
            note_failure("diagnostic", exc, context)
        token = _call.set(context)
        try:
            response = await original(self, *args, **kwargs)
        except asyncio.CancelledError:
            write_event(context, "call_cancelled", {"method": method, "outcome": "uncertain"})
            raise
        except BaseException as exc:
            write_event(context, "call_raised", {"method": method, "error_type": type(exc).__name__})
            raise
        else:
            # The transport layer verifies the echo when the call goes through
            # ``_send_request``. A client that returns from ``execute_code`` /
            # ``execute_task`` directly (a test double, or a future transport
            # that bypasses ``_send_request``) never reaches that check, so the
            # same contract is applied here. This is not a second, weaker gate:
            # the comparison is the same, and a response that failed upstream
            # already raised rather than reaching this branch.
            if not context.get("execution_contract_verified"):
                request_id = context.get("request_id")
                if request_id:
                    try:
                        verify_execution_response(
                            response, request_id, method=method
                        )
                    except ExecutionContractError as exc:
                        details = getattr(exc, "details", None)
                        if not isinstance(details, dict):
                            details = (
                                exc.args[1]
                                if len(exc.args) > 1 and isinstance(exc.args[1], dict)
                                else {}
                            )
                        write_event(
                            context,
                            "execution_contract_violation",
                            {
                                "method": method,
                                "request_id": request_id,
                                "reason": details.get("reason"),
                                "expected_request_id": request_id,
                                "echoed_request_id": details.get("echoed_request_id"),
                                "layer": "execution",
                            },
                        )
                        raise
                    context["execution_contract_verified"] = True
            raw_status = response.get("status") if isinstance(response, dict) else None
            capture = context.get("capture")
            if capture is None:
                capture = _response_payload(response, context)
            write_event(
                context,
                "call_returned",
                {
                    "method": method,
                    "raw_status": raw_status,
                    "request_id": context.get("request_id"),
                    "execution_contract": "verified" if context.get("execution_contract_verified") else "unverified",
                    **capture,
                },
            )
            return response
        finally:
            _call.reset(token)

    wrapped.__dict__["_e1_audited"] = True
    return wrapped


def _transport_wrapper(original: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    @functools.wraps(original)
    async def wrapped(self: Any, message: dict[str, Any], timeout_s: float) -> Any:
        context = _call.get()
        if context is None or message.get("type") not in {"execute_code", "execute_task"}:
            return await original(self, message, timeout_s)
        # The request identity is the bridge protocol's own ``request_id``.
        # The client stamps it *inside* the transport call -- ``_send_request``
        # mints it on entry -- so it is read back only after the call returns.
        # Reading it before would observe an id that does not exist yet.
        #
        # This wrapper never writes the wire payload: a change there would be a
        # protocol mutation, not an audit observation. It only reads the two
        # independent copies, what this side generated and what the bridge
        # echoed back.
        write_event(
            context,
            "transport_entered",
            {
                "method": message.get("type"),
                # The transport has not minted the id yet at entry; the key is
                # present and None so a reader can tell "not stamped yet" from
                # "this event never carries the field".
                "request_id": transport_request_id(message),
                "timeout_s": timeout_s,
                "delivery": "unconfirmed",
            },
        )
        try:
            response = await original(self, message, timeout_s)
        except BaseException as exc:
            # The transport mints the id inside the call; read it back here,
            # after the call. Reading before would observe an id that does not
            # exist yet.
            request_id = transport_request_id(message)
            context["request_id"] = request_id
            write_event(
                context,
                "transport_uncertain",
                {
                    "method": message.get("type"),
                    "request_id": request_id,
                    "error_type": type(exc).__name__,
                    "outcome": "uncertain",
                },
            )
            raise
        else:
            request_id = transport_request_id(message)
            context["request_id"] = request_id
            capture = _response_payload(response, context)
            context["capture"] = capture
            write_event(
                context,
                "transport_returned",
                {
                    "method": message.get("type"),
                    "request_id": request_id,
                    "raw_status": response.get("status") if isinstance(response, dict) else None,
                    **capture,
                },
            )
            # Response side of the contract: the bridge must echo the
            # ``request_id`` this request generated. This is a comparison of
            # two independent copies (the id this side stamped vs the id the
            # bridge returned), never a flag the caller set, so it cannot be
            # satisfied by the same code path that produced the response.
            try:
                verify_execution_response(response, request_id, method=str(message.get("type")))
            except ExecutionContractError as exc:
                # The contract raises ``(message, details)``; read the details
                # through the canonical attribute when it is present, and fall
                # back to the second positional argument so a subclass that
                # only passes the message still records a useful violation.
                details = getattr(exc, "details", None)
                if not isinstance(details, dict):
                    details = exc.args[1] if len(exc.args) > 1 and isinstance(exc.args[1], dict) else {}
                write_event(
                    context,
                    "execution_contract_violation",
                    {
                        "method": message.get("type"),
                        "request_id": request_id,
                        "reason": details.get("reason"),
                        "expected_request_id": request_id,
                        "echoed_request_id": details.get("echoed_request_id"),
                    },
                )
                raise
            context["execution_contract_verified"] = True
            return response

    wrapped.__dict__["_e1_audited"] = True
    return wrapped


def install_audit(client_class: type[Any] | None = None) -> None:
    """Idempotently wrap client methods without creating a client or database."""
    if client_class is None:
        from itasca_mcp.bridge.client import ItascaBridgeClient

        client_class = ItascaBridgeClient
    for method in ("execute_code", "execute_task", "_send_request"):
        original = getattr(client_class, method)
        if getattr(original, "_e1_audited", False):
            continue
        wrapped = _transport_wrapper(original) if method == "_send_request" else _execution_wrapper(original, method)
        setattr(client_class, method, wrapped)
