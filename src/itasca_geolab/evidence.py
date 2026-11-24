"""Conservative, offline evidence fusion and controlled payload capture.

Binding lives in ``source.target_ref.binding_status`` (source-level values are
accepted for adapters). ``window_id`` is an explicit execution window token;
filesystem timestamps never establish identity. This module performs no IO on
import and exposes no arbitrary-path reading API.
"""

from __future__ import annotations

import json
import math
import os
import stat
from datetime import datetime
from pathlib import Path, PureWindowsPath
from typing import Any
from uuid import UUID, uuid4

SOURCES = ("bridge", "artifact")


def blank_provenance() -> dict[str, Any]:
    """Return fresh fixed two-source placeholders, with no invented times."""
    result: dict[str, Any] = {}
    for name in SOURCES:
        result[name] = {
            "queried": False,
            "status": "missing",
            "reason": "not_queried",
            "observed_at": None,
            "started_at": None,
            "ended_at": None,
            "attempts": [],
            "observation_id": None,
            "target_ref": {},
            "independence_group": "bridge_task_manager" if name == "bridge" else name,
            "complete": False,
            "raw_state": None,
            "evidence_refs": [],
            "source_error": None,
        }
    return result


def sources_complete(provenance: dict[str, Any]) -> bool:
    """True only when every fixed source was queried and returned complete evidence."""
    return all(
        (provenance.get(name) or {}).get("queried") is True
        and (provenance.get(name) or {}).get("complete") is True
        for name in SOURCES
    )


def _binding(source: dict[str, Any]) -> str:
    return str(source.get("target_ref", {}).get("binding_status", source.get("binding_status", "unbound")))


def _identity(source: dict[str, Any]) -> tuple[Any, ...]:
    target = source.get("target_ref") or {}
    return (
        target.get("execution_id"),
        target.get("endpoint_key"),
        target.get("task_id"),
        target.get("window_id", target.get("time_window")),
    )


def _bound(source: dict[str, Any]) -> bool:
    execution_id, endpoint, task_id, window = _identity(source)
    return _binding(source) == "bound" and bool((execution_id or task_id) and endpoint and window)


def _support(name: str, source: dict[str, Any]) -> str:
    if name == "bridge":
        # A caller's success label must not override the bridge's raw failure.
        return {
            "completed": "success",
            "failed": "failure",
            "interrupted": "interrupted",
            "pending": "running",
            "running": "running",
        }.get(str(source.get("raw_state", "")).lower(), "unknown")
    return str(source.get("supports", "unknown"))


def _time_missing(value: Any) -> bool:
    return value is None or isinstance(value, str) and not value.strip()


def _task_time(value: Any) -> float | None:
    """Parse positive finite epoch seconds or ISO with an explicit UTC offset.

    Numeric strings retain the previous adapter compatibility. Naive ISO times,
    dates without a timezone, booleans and nonfinite/out-of-range values are
    invalid. Aware ISO and epoch both denote absolute instants, so mixed pairs
    can be compared without consulting the local observation clock.
    """
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        try:
            seconds = float(value)
        except ValueError:
            if not isinstance(value, str):
                return None
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            if parsed.utcoffset() is None:
                return None
            seconds = parsed.timestamp()
    except (ValueError, OverflowError, OSError):
        return None
    return seconds if math.isfinite(seconds) and seconds > 0 else None


def _task_time_issues(source: dict[str, Any]) -> list[str]:
    """Check only this source's task times, never capture or filesystem times."""
    issues = []
    parsed: dict[str, float] = {}
    for field in ("start_time", "end_time"):
        value = source.get(field)
        if _time_missing(value):
            issues.append(f"task_{field}_missing")
            continue
        seconds = _task_time(value)
        if seconds is None or source.get(f"{field}_trusted") is False:
            issues.append(f"task_{field}_invalid")
        else:
            parsed[field] = seconds
    if not issues and parsed["start_time"] > parsed["end_time"]:
        issues.append("task_time_order_conflict")
    return issues


# Fields that make a source a statement about files on disk. A file's presence
# says nothing about which submission produced it: an output path written by an
# earlier run is still present, and its mtime can predate the execution being
# reported. Only a submission-time bound can tell "written by this run" from
# "left over from a previous one", so a source carrying any of these must also
# carry a usable ``since``.
_FILE_EVIDENCE_FIELDS = ("evidence_refs", "result_files", "declared_outputs", "observed_files")


def _since_issues(source: dict[str, Any]) -> list[str]:
    """Require a submission-time bound on every file-class source.

    ``since`` is the Unix time of the submission whose output this source is
    offered as evidence for. It is a caller-supplied instant, never a
    filesystem mtime: a file's own timestamp is exactly the value a stale
    artifact would use to impersonate a fresh result, so reading it would make
    the check self-confirming. A missing, non-finite, non-positive or
    explicitly untrusted ``since`` leaves the source unable to vote.
    """
    if not any(source.get(field) for field in _FILE_EVIDENCE_FIELDS):
        return []
    since = source.get("since")
    if _time_missing(since):
        return ["file_since_missing"]
    parsed = _task_time(since)
    if parsed is None or source.get("since_trusted") is False:
        return ["file_since_invalid"]
    return []


def fuse(provenance: dict[str, Any], *, historical: bool = False) -> dict[str, Any]:
    """Fuse observations, never treating ledger history as a fresh registry poll.

    ``start_time``/``end_time`` are original task times, distinct from capture
    ``started_at``/``ended_at``. Both must be valid and start <= end for a
    terminal conclusion. Missing end on failed remains suspected loss; an
    explicitly invalid time is a protocol gap, not evidence of a restart.
    Adapters can set ``end_time_trusted=False`` when its provenance is uncertain.
    An explicit source/identity conflict is strong contradictory evidence; an
    ordinary positive artifact by itself never overrules a bridge failure.

    A file-class source (one carrying ``evidence_refs``, ``result_files``,
    ``declared_outputs`` or ``observed_files``) must also carry ``since``: the
    Unix time of the submission whose output it is offered as evidence for.
    Without that bound a file left by an earlier run satisfies every other
    check and impersonates this run's result, because presence and mtime say
    nothing about which submission wrote the bytes. ``since`` is read from the
    caller, never from the filesystem, so a stale artifact cannot confirm
    itself. A missing, invalid or explicitly untrusted ``since`` makes the
    source ineligible to vote.
    """
    sources = {name: provenance.get(name) or {} for name in SOURCES}
    bridge = sources["bridge"]
    raw_state = bridge.get("raw_state")
    raw = str(raw_state or "").lower()
    failure = any(_support(name, source) == "failure" for name, source in sources.items())
    result: dict[str, Any] = {
        "state": "UNKNOWN",
        "reason_codes": [],
        "failure_observed": failure,
        "independent_sources": 0,
        "observed_task_state": raw_state,
    }

    def finish(state: str, *reasons: str) -> dict[str, Any]:
        result["state"] = state
        result["reason_codes"] = list(dict.fromkeys(reasons))
        return result

    if historical:
        return finish("UNKNOWN", "historical_observation", "freshness_unverified")
    available = {
        name: source for name, source in sources.items() if source.get("queried") and source.get("status") == "ok"
    }
    if any(
        source.get("status") == "conflict" or _binding(source) == "conflict" or source.get("conflict") is True
        for source in sources.values()
    ):
        return finish("UNKNOWN", "evidence_conflict")
    # Compare each explicit identity component; a missing component is not a
    # contradiction, but also does not qualify a source as an independent vote.
    identities = [_identity(source) for source in available.values() if _binding(source) == "bound"]
    for position in range(4):
        values = [identity[position] for identity in identities if identity[position] is not None]
        if values and any(value != values[0] for value in values[1:]):
            return finish("UNKNOWN", "target_identity_or_window_conflict")
    if "bridge" not in available:
        return finish("UNKNOWN", "registry_observation_unavailable")
    if _binding(bridge) not in {"bound", "registry_only"}:
        return finish("UNKNOWN", "target_binding_unverified")
    if raw in {"failed", "interrupted", "completed"}:
        time_issues = _task_time_issues(bridge)
        if time_issues:
            if raw == "failed" and _time_missing(bridge.get("end_time")):
                result["loss_status"] = "suspected"
                return finish("UNKNOWN", "suspected_restart_or_incomplete_terminal_record", *time_issues)
            return finish("UNKNOWN", *time_issues)
    if raw == "failed":
        return finish("FAILED", "bridge_failure_observed")
    if raw in {"pending", "running"}:
        return finish("RUNNING", "registry_running_observed", "runtime_continuity_unverified")
    if raw == "interrupted":
        return finish("INTERRUPTED", "bridge_interruption_observed", "engine_stop_unverified")
    if raw in {"not_found", "notfound", "task_not_found"}:
        return finish("UNKNOWN", "target_not_found")
    if raw != "completed":
        return finish("UNKNOWN", "unknown_task_state")
    if failure:
        return finish("UNKNOWN", "failure_evidence_observed")
    positives = {
        name: source
        for name, source in available.items()
        if _support(name, source) == "success"
        and source.get("complete") is True
        and _bound(source)
        and not _task_time_issues(source)
        and not _since_issues(source)
    }
    groups = {source.get("independence_group") for source in positives.values() if source.get("independence_group")}
    result["independent_sources"] = len(groups)
    if "bridge" in positives and len(positives) >= 2 and len(groups) >= 2:
        return finish("SUCCEEDED", "independent_terminal_evidence")
    reasons = ["single_independent_source" if len(groups) < 2 else "incomplete_terminal_evidence"]
    if any(source.get("status") in {"unbound", "stale", "incomplete"} for source in sources.values()):
        reasons.append("evidence_binding_or_completeness_gap")
    # Surface why a file-class source lost its vote. The gate itself is the
    # ``not _since_issues(source)`` term above; without this the caller sees
    # only "single_independent_source", which reads as a missing source rather
    # than a source that was present and bound but had no submission-time
    # bound. The reason is not evidence: it never promotes a source, it only
    # explains the refusal.
    reasons.extend(
        issue
        for name, source in available.items()
        if _support(name, source) == "success"
        and source.get("complete") is True
        and _bound(source)
        and not _task_time_issues(source)
        and name not in positives
        for issue in _since_issues(source)
    )
    return finish("UNKNOWN", *reasons)


def store_evidence(payload: object, *, root: Path | None = None) -> dict[str, Any]:
    """Atomically publish received JSON under the validated E1 ledger root.

    Serialization/storage failures propagate. A failure may leave an unregistered
    temporary/orphan file for diagnosis, never a successful reference.
    """
    from . import ledger

    base = ledger.validate_storage_root(root if root is not None else ledger.data_root(), create=True)
    directory = ledger.validate_storage_root(Path(base) / "e1-evidence", create=True)
    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    evidence_id = str(uuid4())
    temporary = Path(directory) / f".{evidence_id}.tmp"
    destination = Path(directory) / f"{evidence_id}.json"
    with temporary.open("xb") as stream:
        stream.write(encoded)
        stream.flush()
        os.fsync(stream.fileno())
    # Hard-link publication is atomic and refuses an existing destination;
    # unlike replace(), it cannot silently overwrite another capture.
    os.link(temporary, destination)
    temporary.unlink()
    return {
        "evidence_id": evidence_id,
        "path": str(destination),
        "access": "local_operator_only",
        "capture_complete": True,
        "upstream_complete": "unknown",
    }


def check_reference(reference: dict[str, Any]) -> dict[str, Any]:
    """Check metadata of one ledger-registered UUID file, never an input path.

    A mismatching path is rejected before any filesystem lookup. This does not
    expose file contents and does not turn the capture into an independent vote.
    """
    from . import ledger

    result = dict(reference)
    try:
        identity = UUID(str(reference.get("evidence_id", "")))
        if identity.version != 4 or str(identity) != reference.get("evidence_id"):
            raise ValueError("invalid evidence identity")
        expected = ledger.data_root() / "e1-evidence" / f"{identity}.json"
        if PureWindowsPath(str(reference.get("path", ""))) != PureWindowsPath(str(expected)):
            raise ValueError("reference is outside its registered location")
    except (ValueError, TypeError):
        return {**result, "status": "unbound", "capture_complete": False}
    try:
        ledger.validate_storage_root(expected.parent)
        info = expected.lstat()
        if (
            stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & 0x400
            or not stat.S_ISREG(info.st_mode)
        ):
            raise ValueError("reference is not an ordinary capture file")
    except FileNotFoundError:
        return {**result, "status": "missing", "capture_complete": False}
    except (OSError, ValueError):
        return {**result, "status": "unavailable", "capture_complete": False}
    return {**result, "status": "ok"}
