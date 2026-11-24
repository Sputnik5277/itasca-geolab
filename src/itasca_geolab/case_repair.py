"""Owner-authorized repair of an exhausted case render budget.

The render budget exists to stop an unbounded draw loop: each figure may be
rendered at most TTL=2 times per reviewed generation. When it runs out the gate
refuses, and - correctly - no tool could grant more. The refusal message used to
say ``authorize_repair(..., rebind=True)``, but that function was never exposed
as a tool, so an agent hit a dead end whose only instruction named something it
could not call. It could only retry the same call and receive the same refusal.

This module closes that loop. The authorization still cannot come from the agent:
``authorization_ref`` must resolve to a real object (an ``alma://`` URI or an
existing file, optionally with an ``#anchor``), which is the same evidence
``case_workflow`` already requires. What changes is that the caller now has a way
to act on the instruction.
"""

from __future__ import annotations

import re
from typing import Any

from fastmcp import FastMCP
from pydantic import Field

from itasca_geolab.contracts import build_error, build_ok

from .case_workflow import WorkflowError, authorize_repair, catalog
from .messages import TOOL_ERROR_MESSAGES

from mcp.types import ToolAnnotations


def _budget_rows() -> list[dict[str, Any]]:
    """Per-case budget state, summarised from the same store the gate enforces.

    The gate returns ``hop`` only on a successful reservation and nothing at all
    when the budget is spent, so an agent could not tell "2 of 2 used" from "this
    case was never rendered". Both are now answerable.

    Rows are aggregated per case rather than listed per figure: the store holds
    one row per figure per generation, which on this machine is hundreds of rows
    and a response large enough to be truncated by the envelope's size guard.
    The question the tool answers is per case anyway - "can this case still be
    rendered?" - and a case is blocked when any figure is spent, so the minimum
    remaining count is the number that matters.
    """
    import sqlite3

    from .case_workflow import STATE

    if not STATE.is_file():
        return []
    summary: dict[str, dict[str, Any]] = {}
    with sqlite3.connect(STATE, timeout=30) as db:
        db.execute("PRAGMA busy_timeout=5000;")
        try:
            cursor = db.execute("SELECT case_id, figure, hops FROM attempts")
        except sqlite3.OperationalError:
            return []
        for case_id, figure, hops in cursor.fetchall():
            used = int(hops or 0)
            entry = summary.setdefault(
                case_id,
                {"case_id": case_id, "figures": 0, "figures_exhausted": 0,
                 "min_hops_remaining": 2, "max_hops_used": 0},
            )
            entry["figures"] += 1
            entry["max_hops_used"] = max(entry["max_hops_used"], used)
            entry["min_hops_remaining"] = min(entry["min_hops_remaining"], max(0, 2 - used))
            if used >= 2:
                entry["figures_exhausted"] += 1
    for entry in summary.values():
        entry["budget_exhausted"] = entry["min_hops_remaining"] == 0
        entry["hops_remaining"] = entry.pop("min_hops_remaining")
    return [summary[key] for key in sorted(summary)]


def register(mcp: FastMCP) -> None:
    @mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=False))
    def itasca_case_budget() -> dict[str, Any]:
        """Read the render budget for every case that has consumed one.

        Each figure may be rendered at most twice per reviewed generation. The
        gate reports the remaining count only when a render succeeds, so this is
        the way to answer "can this case still be rendered?" before submitting.

        Rows are per case, not per figure: ``hops_remaining`` is the smallest
        remaining count across the case's figures, because one spent figure
        blocks the render. An empty list means no render has been attempted.
        Use itasca_case_repair to record an authorization once the budget is spent.
        """
        return build_ok({"ttl_per_figure": 2, "rows": _budget_rows()})

    @mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=False, destructiveHint=True,
    idempotentHint=False, openWorldHint=False))
    def itasca_case_repair(
        case_id: str = Field(
            ...,
            description="Registered case id. Use itasca_case_list to see the valid ids.",
        ),
        authorization_ref: str = Field(
            ...,
            description=(
                "Where the user's approval is recorded: an alma:// URI to a live object, "
                "or an existing file path (an '#anchor' suffix is allowed). A fabricated "
                "reference is rejected, so this cannot be self-authorized."
            ),
        ),
        reason: str = Field(..., description="Why the repair is needed, in the user's words."),
        scope: str = Field(
            ...,
            description=(
                "What the authorization covers: which figures, and what changed. "
                "The repair binds to the reviewed implementation at call time."
            ),
        ),
        mode: str = Field(
            "rebind",
            description=(
                "rebind: re-point the existing repair at a corrected implementation, "
                "carrying the spent hops over (total allowance stays at 2 per figure). "
                "renew: start a fresh TTL=2 allowance for a corrected generation; "
                "requires a new authorization_ref, so an old approval cannot grant itself "
                "more budget."
            ),
        ),
    ) -> dict[str, Any]:
        """Record an owner-authorized repair when a case's render budget is spent.

        Call this only after the user has approved the repair and named where that
        approval lives. Repeating the identical registration is idempotent and does
        not create a fresh budget.

        A rejected repair returns next_actions naming the unmet condition; the
        figures and SAVs must be unchanged for a rebind, and a renewed generation
        needs a new authorization reference.
        """
        if not _CASE_ID_RE.fullmatch(case_id or ""):
            return build_error(
                "case_repair_rejected",
                "case_id must contain only letters, digits, dot, underscore and hyphen",
                {"valid_case_ids": sorted(catalog())},
            )
        rebind = mode != "renew"
        try:
            result = authorize_repair(
                case_id,
                authorization_ref=authorization_ref,
                reason=reason,
                scope=scope,
                rebind=rebind,
                renew=not rebind,
            )
        except (WorkflowError, ValueError, KeyError, OSError) as exc:
            return build_error(
                "case_repair_rejected",
                str(exc),
                {"authorization_ref": authorization_ref, "mode": mode},
                # Same rule as closeout: next_actions lives in data on both paths,
                # so a caller does not have to know which branch it is in.
                data={"next_actions": _repair_next_actions(str(exc))},
            )
        except Exception as exc:  # unexpected store failure
            return build_error(
                "case_repair_rejected",
                TOOL_ERROR_MESSAGES.get("case_repair_rejected", str(exc)),
                {"reason": str(exc)},
            )
        return build_ok(
            {
                **result,
                "next_actions": [
                    "Re-render through the registered render entry; the repair is now bound.",
                    "If the implementation changes again, authorize a fresh rebind.",
                ],
            }
        )


_CASE_ID_RE = re.compile(r"[A-Za-z0-9_.-]+")


def _repair_next_actions(message: str) -> list[str]:
    """Name the unmet condition instead of leaving the caller to guess."""
    text = message.lower()
    if "authorization reference" in text and ("resolve" in text or "fabricated" in text):
        return [
            "The authorization reference does not resolve. Point it at a live alma:// object or an existing file.",
            "Ask the user where the approval is recorded; do not invent a path.",
        ]
    if "already exists and cannot be replaced" in text:
        return [
            "A repair is already recorded for this case and differs from this request.",
            "Use mode='renew' with a new authorization reference, or keep the existing repair.",
        ]
    if "renewal needs a new authorization reference" in text:
        return [
            "A renew requires a new authorization reference; the existing one cannot grant itself more budget.",
            "Ask the user for a fresh approval and pass it as authorization_ref.",
        ]
    if "reviewed entry/helper changed" in text or "pin" in text:
        return [
            "The reviewed implementation no longer matches the manifest's pinned hashes.",
            "Update case_entrypoints.json after the user confirms the change, then repair again.",
        ]
    if "exhausted ttl=2 budget" in text:
        return [
            "A repair requires the original TTL=2 budget to be fully spent for every figure.",
            "Render the case once more through the registered entry, then repair.",
        ]
    if "requires an explicit authorization" in text:
        return ["authorization_ref, reason and scope are all required and must not be blank."]
    return [
        "Read the rejection message and satisfy the condition it names.",
        "No render was dispatched and no budget changed.",
    ]
