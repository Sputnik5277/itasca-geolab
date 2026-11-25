"""Incident lifecycle with an explicit human-review gate.

The Ansys-Control-MCP rule this implements:

    incident -> record -> classify -> candidate rule -> evaluation case
             -> HUMAN REVIEW -> update Skill -> regression

Before this module the ledger stopped at 'CANDIDATE': a machine could write a
lesson and nothing distinguished "the machine noticed something" from "a human
decided this lesson is worth teaching". That gap is exactly where a wrong rule
gets promoted silently.

Design constraints:

- The ledger stays append-only. A status change is a NEW record that names the
  incident it advances, never an edit of the original.
- Only a human may move an incident past ``CANDIDATE``. ``promote`` requires an
  explicit ``reviewer`` and ``decision``; there is no machine path to
  ``ADOPTED``.
- ``REJECTED`` is a first-class outcome. A rule that was considered and declined
  is knowledge too, and without it the same bad idea gets re-proposed.
- Every promotion must name the evaluation case it was checked against, so
  "adopted" never means "looked reasonable".

States:

    CANDIDATE   machine wrote it, nobody has judged it yet
    REVIEWED    a human read it and asked for changes; not yet a rule
    ADOPTED     a human approved it; the Skill may now be updated
    REJECTED    a human declined it; recorded so it is not re-proposed
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

LEDGER_PATH = Path(__file__).resolve().parent / "evolution_ledger.jsonl"
_LIVE_LEDGER_PATH = LEDGER_PATH.resolve()

# Machine may only create these. Anything beyond needs a human.
MACHINE_STATES = frozenset({"CANDIDATE"})
HUMAN_STATES = frozenset({"REVIEWED", "ADOPTED", "REJECTED"})
ALL_STATES = MACHINE_STATES | HUMAN_STATES

# Allowed transitions. CANDIDATE is the only entry point.
TRANSITIONS = {
    "CANDIDATE": {"REVIEWED", "ADOPTED", "REJECTED"},
    "REVIEWED": {"ADOPTED", "REJECTED"},
    "ADOPTED": set(),
    "REJECTED": set(),
}


class IncidentError(ValueError):
    """A lifecycle rule was violated."""


def _now() -> str:
    return datetime.now().astimezone().isoformat()


def _read_all(path: Path | None = None) -> list[dict[str, Any]]:
    path = path or LEDGER_PATH
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            # A truncated tail must not make the whole ledger unreadable.
            continue
    return rows


def _append(entry: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    path = path or LEDGER_PATH
    if os.environ.get("PYTEST_CURRENT_TEST") and os.environ.get("ITASCA_ALLOW_PYTEST_LIVE_WRITEBACK") != "1":
        try:
            if Path(path).resolve() == _LIVE_LEDGER_PATH:
                return entry
        except OSError:
            pass
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def current_state(incident_id: str, path: Path | None = None) -> str | None:
    """Latest state for an incident, or None if it does not exist."""
    state = None
    for row in _read_all(path):
        if row.get("incident_id") == incident_id:
            state = row.get("status", state)
    return state


def record_incident(
    *,
    case_id: str,
    trigger_type: str,
    problem: str,
    machine_action: str,
    attempts: int = 1,
    trace_id: str | None = None,
    path: Path | None = None,
) -> dict[str, Any]:
    """Machine-side entry point. Always lands in CANDIDATE."""
    if not problem.strip():
        raise IncidentError("an incident needs a problem statement")
    entry = {
        "incident_id": f"inc-{uuid4().hex[:12]}",
        "timestamp": _now(),
        "case_id": case_id,
        "trigger_type": trigger_type,
        "attempts": attempts,
        "problem": problem,
        "machine_action": machine_action,
        "status": "CANDIDATE",
        "review": None,
        **({"trace_id": trace_id} if trace_id else {}),
    }
    return _append(entry, path)


def promote(
    *,
    incident_id: str,
    state: str,
    reviewer: str,
    decision: str,
    evaluation_case: str = "",
    path: Path | None = None,
) -> dict[str, Any]:
    """Human-side entry point. The only way past CANDIDATE.

    ``reviewer`` and ``decision`` are required and must be non-empty: this is the
    gate, and an empty reviewer would make it decorative.

    ``evaluation_case`` must name the concrete check the rule was tried against
    (a pytest node id, a case id, a command sequence). Adopting without one is
    refused, because "it looked reasonable" is how a wrong rule ships.
    """
    if state not in HUMAN_STATES:
        raise IncidentError(
            f"{state!r} is not a human-review state; allowed: {sorted(HUMAN_STATES)}"
        )
    if not reviewer.strip():
        raise IncidentError("promotion requires a named reviewer")
    if not decision.strip():
        raise IncidentError("promotion requires a written decision")
    if state == "ADOPTED" and not evaluation_case.strip():
        raise IncidentError(
            "ADOPTED requires evaluation_case: name the check the rule was tried against"
        )

    previous = current_state(incident_id, path)
    if previous is None:
        raise IncidentError(f"unknown incident: {incident_id}")
    if state not in TRANSITIONS.get(previous, set()):
        raise IncidentError(f"illegal transition {previous} -> {state}")

    entry = {
        "incident_id": incident_id,
        "timestamp": _now(),
        "case_id": None,
        "trigger_type": "human_review",
        "attempts": None,
        "problem": None,
        "machine_action": None,
        "status": state,
        "review": {
            "reviewer": reviewer.strip(),
            "decision": decision.strip(),
            "evaluation_case": evaluation_case.strip(),
            "previous_state": previous,
        },
    }
    return _append(entry, path)


def pending_review(path: Path | None = None) -> list[dict[str, Any]]:
    """Incidents still sitting at CANDIDATE, newest first.

    This is the queue a human is supposed to work through. Without it the
    CANDIDATE rows just accumulate and nobody notices.
    """
    latest: dict[str, dict[str, Any]] = {}
    for row in _read_all(path):
        ident = row.get("incident_id")
        if ident:
            latest[ident] = row
    waiting = [r for r in latest.values() if r.get("status") == "CANDIDATE"]
    return sorted(waiting, key=lambda r: r.get("timestamp", ""), reverse=True)
