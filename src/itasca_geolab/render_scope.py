"""Render scope: backfill a few figures without re-rendering an accepted case.

Why this exists. Adding one figure to an already-accepted case used to be
impossible in practice: ``render_case`` re-rendered every declared figure, and the
workflow gate reserves one hop per figure, so any figure already at its TTL=2
limit aborted the whole submission. Backfilling one figure therefore cost the
entire case's remaining budget.

Scope is declared in the case's own evidence directory, not on the command line,
so the registered render entries stay byte-identical and their reviewed pins do
not churn:

    evidence/render-scope.json   {"only": ["tt-sr1-stress-strain-en", ...]}

Both the gate (``case_workflow.preflight``) and the renderer
(``case_render.render_case``) read the same file, so the reservation and the work
always cover the same set. ``only`` names figure ids exactly as they appear in
``case_entrypoints.json``.
"""
from __future__ import annotations

import json
from pathlib import Path

SCOPE_NAME = "render-scope.json"
CONSUMED_NAME = "render-scope-consumed.json"


class ScopeError(ValueError):
    """The declared render scope is unusable."""


def scope_path(case_root) -> Path:
    return Path(case_root) / "evidence" / SCOPE_NAME


def read_scope(case_root):
    """Return the declared figure ids, or None when no scope was requested."""
    path = scope_path(case_root)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ScopeError(f"cannot read {SCOPE_NAME}: {exc}") from exc
    only = payload.get("only")
    if only is None:
        return None
    if not isinstance(only, list) or not all(isinstance(item, str) for item in only):
        raise ScopeError(f"{SCOPE_NAME} needs a list of figure ids under \"only\"")
    return [item.strip() for item in only if item.strip()]


def write_scope(case_root, figure_ids) -> Path:
    path = scope_path(case_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"only": list(figure_ids)}, ensure_ascii=False, indent=2),
                    encoding="utf-8")
    return path


def clear_scope(case_root) -> None:
    """Remove the pending scope so a later full render is not accidentally narrow."""
    path = scope_path(case_root)
    if path.is_file():
        path.unlink()


def archive_scope(case_root, consumed) -> None:
    """Keep an audit trail of what a scoped render was allowed to touch."""
    path = scope_path(case_root)
    if not path.is_file():
        return
    target = Path(case_root) / "evidence" / CONSUMED_NAME
    payload = {"consumed_ids": list(consumed)}
    original = path.read_text(encoding="utf-8")
    try:
        payload["requested"] = json.loads(original)
    except ValueError:
        payload["requested_raw"] = original
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    path.unlink()


def select_figures(spec, only):
    """Restrict a case's declared figures to the scoped ids.

    Returns the same shape as ``spec["figures"]`` so callers can feed either the
    gate's snapshot or the renderer's plan. Every requested id must be declared;
    an unknown id is an error rather than a silent no-op, because a typo would
    otherwise produce a partial render that looks successful.
    """
    declared = [figure["id"] for figure in spec["figures"]]
    if only is None:
        return [figure for figure in spec["figures"]]
    unknown = [item for item in only if item not in declared]
    if unknown:
        raise ScopeError("unknown figure id(s) in render scope: " + ", ".join(unknown))
    selected = [figure for figure in spec["figures"] if figure["id"] in set(only)]
    return selected


def group_by_stage(figures):
    """Map stage -> declared figure ids, preserving declaration order."""
    stages = {}
    for figure in figures:
        stages.setdefault(figure["stage"], []).append(figure["id"])
    return stages
