"""Bounded E1 envelopes with lossless local capture before summarization."""

from __future__ import annotations

import json
import math
from copy import deepcopy
from typing import Any

from .evidence import SOURCES, blank_provenance, store_evidence
from .terminology import canonical_error_code

_NON_EXECUTION = {"itasca_session_open", "session_open"}
_STATES = {"NOT_APPLICABLE", "RUNNING", "SUCCEEDED", "FAILED", "INTERRUPTED", "UNKNOWN"}


def _summary(value: Any, *, limit: int = 256) -> Any:
    if isinstance(value, str):
        return value if len(value) <= limit else value[: limit - 1] + "…"
    if isinstance(value, list):
        return [_summary(item, limit=limit) for item in value[:8]]
    if isinstance(value, dict):
        return {key: _summary(item, limit=limit) for key, item in value.items()}
    return value


def _upstream_complete(value: Any) -> str | bool:
    """No positive completeness inference from an absent truncation marker."""
    if isinstance(value, dict):
        if value.get("upstream_complete") is False or any(
            value.get(key) is True for key in ("truncated", "output_truncated", "message_truncated")
        ):
            return False
        if any(_upstream_complete(item) is False for item in value.values()):
            return False
    elif isinstance(value, list) and any(_upstream_complete(item) is False for item in value):
        return False
    return "unknown"


def _size(payload: dict[str, Any]) -> int:
    return len(json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")))


def _detail(value: Any, depth: int = 0) -> Any:
    """Bound adapter detail after the received object has been preserved."""
    if isinstance(value, float) and not math.isfinite(value):
        return {"invalid_number": repr(value)}
    if isinstance(value, dict):
        if depth >= 2:
            return {"summary": "Preserved in source_ref"}
        return {str(key)[:64]: _detail(item, depth + 1) for key, item in list(value.items())[:8]}
    if isinstance(value, list):
        return [_detail(item, depth + 1) for item in value[:2]]
    return _summary(value, limit=96)


def _compact_data(data: dict[str, Any]) -> dict[str, Any]:
    """Keep status, identity and all fixed source gaps if a generic summary is too big."""
    keep = (
        "failure_observed",
        "reason_codes",
        "correlation",
        "observed_task_state",
        "evidence_complete",
        "loss_status",
        "evidence_index",
        "capture_complete",
        "upstream_complete",
        "inline_complete",
        "task_mapping",
        "historical_failure_observed",
    )
    compact = {key: _detail(data[key]) for key in keep if key in data}
    # The generated index is already bounded and its absolute path must survive.
    if "evidence_index" in data:
        compact["evidence_index"] = data["evidence_index"]
    original = data.get("provenance", {})
    placeholders = blank_provenance()
    compact["provenance"] = {
        name: {key: _detail(value) for key, value in {**placeholders[name], **original.get(name, {})}.items()}
        for name in SOURCES
    }
    # Raw payloads belong to the preserved file; retain their presence and gap
    # fields rather than permitting arbitrary adapter keys to overwhelm v2.
    allowed = set(placeholders["bridge"]) | {
        "supports",
        "binding_status",
        "start_time",
        "start_time_trusted",
        "end_time",
        "end_time_trusted",
        "conflict",
    }
    for source in compact["provenance"].values():
        for key in list(source):
            if key not in allowed:
                del source[key]
        source["attempts"] = (
            _summary(source["attempts"][:2], limit=64) if isinstance(source["attempts"], list) else source["attempts"]
        )
    return compact


def build_v2(
    tool: str,
    *,
    ok: bool,
    state: str,
    session_id: str | None = None,
    execution_id: str | None = None,
    data: dict[str, Any] | None = None,
    evidence: list[Any] | None = None,
    warnings: list[Any] | None = None,
    error: dict[str, Any] | None = None,
    logs: dict[str, Any] | None = None,
    next_actions: list[Any] | None = None,
    timing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build v2 without invoking the legacy envelope's destructive size limit."""
    non_execution = tool in _NON_EXECUTION
    if state not in _STATES:
        raise ValueError(f"Invalid E1 state: {state}")
    payload: dict[str, Any] = {
        "schema_version": "2.0",
        "ok": bool(ok),
        "tool": tool,
        "session_id": session_id,
        "execution_id": None if non_execution else execution_id,
        "state": "NOT_APPLICABLE" if non_execution else state,
        "data": ({**(deepcopy(data) if data is not None else {}), "timing": deepcopy(timing)} if timing is not None else (deepcopy(data) if data is not None else {})),
        "evidence": deepcopy(evidence) if evidence is not None else [],
        "warnings": deepcopy(warnings) if warnings is not None else [],
        "logs": deepcopy(logs) if logs is not None else {"tail": "", "complete": False},
        "next_actions": deepcopy(next_actions[:3]) if next_actions is not None else [],
        "validity": {"model": "unknown", "scientific": "not_evaluated"},
    }
    if not ok:
        payload["error"] = deepcopy(error) if error else {"code": "operation_failed", "message": "Request failed"}
        # Publish the canonical, domain-prefixed spelling alongside the legacy
        # code the caller branches on. The legacy string stays primary so no
        # existing branch breaks; the canonical name is what a caller migrates
        # to. A code already carrying a domain prefix is left alone.
        error_code = payload["error"].get("code")
        if isinstance(error_code, str):
            canonical = canonical_error_code(error_code)
            if canonical != error_code:
                payload["error"]["canonical_code"] = canonical
                details = payload["error"].get("details")
                if details is None:
                    payload["error"]["details"] = {"canonical_code": canonical}
                elif isinstance(details, dict):
                    details.setdefault("canonical_code", canonical)
    index: dict[str, Any] = {
        "total_count": len(payload["evidence"]),
        "inline_complete": True,
        "source_ref": None,
        "capture_complete": True,
        "upstream_complete": _upstream_complete(payload),
        "continuation": None,
    }
    payload["data"]["evidence_index"] = index
    # Overlong evidence also needs preservation even if the whole object is small.
    try:
        needs_capture = len(payload["evidence"]) > 8 or _size(payload) > 8000
        if not needs_capture:
            return payload
        reference = store_evidence(payload)
    except Exception as exc:
        # This is an observation failure; keep known failure facts and source
        # gaps without manufacturing a terminal execution state.
        payload["ok"] = False
        payload["state"] = "NOT_APPLICABLE" if non_execution else "UNKNOWN"
        payload["error"] = {
            "code": "evidence_capture_failed",
            "message": "Could not preserve received evidence",
            "details": {"type": type(exc).__name__},
        }
        payload["data"]["failure_observed"] = bool(payload["data"].get("failure_observed") or state == "FAILED")
        payload["data"] = _compact_data(payload["data"])
        payload["data"]["evidence_index"].update({"capture_complete": False, "inline_complete": False})
        payload["evidence"] = []
        payload["logs"] = {"tail": "", "complete": False, "reason": "evidence_capture_failed"}
        payload["warnings"] = [
            {"code": "evidence_capture_failed", "message": "Full received payload was not preserved"}
        ]
        payload["next_actions"] = []
        return payload
    reference["upstream_complete"] = index["upstream_complete"]
    index.update({"source_ref": reference, "inline_complete": False})
    payload = _summary(payload)
    # Paths are usable local references and must never be string-truncated.
    payload["data"]["evidence_index"]["source_ref"] = reference
    payload["logs"]["source_ref"] = reference
    payload["logs"]["complete"] = False
    if _size(payload) > 8000:
        payload["data"] = _compact_data(payload["data"])
        payload["evidence"] = []
        payload["warnings"] = [
            {
                "code": _summary(item.get("code", "evidence_summary"), limit=64),
                "message": _summary(item.get("message", "Details preserved in source_ref"), limit=96),
            }
            if isinstance(item, dict)
            else _summary(item, limit=96)
            for item in payload["warnings"][:8]
        ]
        continuation = payload["logs"].get("continuation")
        payload["logs"] = {"tail": "", "complete": False, "source_ref": reference}
        if continuation is not None:
            payload["logs"]["continuation"] = _detail(continuation)
        payload["next_actions"] = _detail(payload["next_actions"])
        if "error" in payload:
            payload["error"] = _detail(payload["error"])
    return payload
