"""Canonical names for the personal layer's machine interface.

Three surfaces in this repository had drifted into several dialects for the
same concept:

* **error codes** - ``bridge_unavailable``, ``case_closeout_rejected``,
  ``unsupported_version`` and ``command_not_found`` sat in one flat namespace,
  so a caller could not tell a transport failure from a gate refusal.
* **list-valued output fields** - the same "here are the rows" payload was
  published under six names (``entries``, ``tasks``, ``results``, ``items``,
  ``images``, ``evidence``).
* **parameter names** - ``version`` meant three different things, and
  ``software`` had four vocabularies.

This module is the single place that maps every legacy spelling onto its
canonical one. Nothing here renames a parameter or drops a code: callers that
branch on the old strings keep working, and new callers get one unambiguous
name to use.

Rules
-----
1. **The legacy code stays the primary.** Every existing caller branches on
   ``error.code``; changing that string would break them silently, and a
   deprecation period cannot help a caller that never learns about it. The
   canonical name is therefore published *alongside* it, in
   ``error.canonical_code`` and ``error.details.canonical_code``.
2. **Parameters are never renamed.** A renamed parameter breaks every existing
   agent call site at once, while the conflict it fixes is cosmetic. The
   disambiguation therefore lives in the parameter *description*, and the
   mapping is recorded in ``TERMINOLOGY.md``.
3. **List aliases are scoped to the personal knowledge layer.** A global alias
   would be actively harmful: ``entries`` is the documentation tools' own
   contract (``DocsData.entries``), and ``evidence`` is the v2 observer
   envelope's own contract. Injecting a task list under those names would
   corrupt both. The personal layer therefore publishes one canonical field
   (``items``) for its three row lists and keeps the legacy names as aliases
   that carry the *same rows*, with ``deprecated_fields`` naming them.
4. **An alias never changes a type.** ``items`` is an integer count in
   ``official_plots`` (``"items": 1``), so that payload is not aliased at all.

This module imports nothing from the package, so ``itasca_mcp.contracts`` can
use it without a cycle and a bare upstream install is unaffected.
"""

from __future__ import annotations

from typing import Any, Iterable

__all__ = [
    "ERROR_CODE_DOMAINS",
    "ERROR_CODE_MAP",
    "DYNAMIC_CODE_PREFIXES",
    "PERSONAL_LIST_FIELD",
    "PERSONAL_LIST_ALIASES",
    "canonical_error_code",
    "legacy_error_code",
    "is_known_error_code",
    "standardize_error",
    "standardize_envelope",
    "standardize_personal_list",
    "iter_legacy_codes",
]


# --------------------------------------------------------------------------
# Error codes
# --------------------------------------------------------------------------
# domain -> canonical prefix. The prefix is what a caller filters on; the
# domain is what a human reads.
ERROR_CODE_DOMAINS: dict[str, str] = {
    "bridge": "itasca_bridge",
    "task": "itasca_task",
    "doc": "itasca_doc",
    "personal": "itasca_geolab",
    "case": "itasca_case",
    "gui": "itasca_gui",
    "observer": "itasca_observer",
    "plot": "itasca_plot",
}

# legacy code -> canonical code. Keys are the exact strings callers already
# branch on; values are the prefixed names published in ``details`` and
# ``canonical_code``. Codes absent from this table are already canonical or
# are internal detail codes that never cross the tool boundary.
ERROR_CODE_MAP: dict[str, str] = {
    # bridge / task transport
    "bridge_unavailable": "itasca_bridge_unavailable",
    "bridge_unreachable": "itasca_bridge_unreachable",
    "not_found": "itasca_task_not_found",
    "interrupted": "itasca_task_interrupted",
    "submission_failed": "itasca_task_submission_failed",
    "interrupt_failed": "itasca_task_interrupt_failed",
    "list_failed": "itasca_task_list_failed",
    "snapshot_prepare_failed": "itasca_task_snapshot_prepare_failed",
    "protocol_error": "itasca_bridge_protocol_error",
    # documentation
    "unsupported_version": "itasca_doc_unsupported_version",
    "command_not_found": "itasca_doc_command_not_found",
    "command_unavailable_for_version": "itasca_doc_command_unavailable_for_version",
    "category_not_found": "itasca_doc_category_not_found",
    "category_index_not_found": "itasca_doc_category_index_not_found",
    "section_not_found": "itasca_doc_section_not_found",
    "sub_item_not_found": "itasca_doc_sub_item_not_found",
    "intrinsic_not_found": "itasca_doc_intrinsic_not_found",
    "item_not_found": "itasca_doc_item_not_found",
    "item_unavailable_for_version": "itasca_doc_item_unavailable_for_version",
    "function_not_found": "itasca_doc_function_not_found",
    "method_not_found": "itasca_doc_method_not_found",
    "module_not_found": "itasca_doc_module_not_found",
    "object_not_found": "itasca_doc_object_not_found",
    "unknown_parse_type": "itasca_doc_unknown_parse_type",
    # case workflow
    "case_workflow_rejected": "itasca_case_workflow_rejected",
    "case_closeout_rejected": "itasca_case_closeout_rejected",
    "case_repair_rejected": "itasca_case_repair_rejected",
    # module admission and selection (legacy spelling remains primary)
    "source_changed": "itasca_module_source_changed",
    "composition_source_changed": "itasca_module_composition_source_changed",
    "composition_identity_conflict": "itasca_module_composition_identity_conflict",
    "semantic_selection_rejected": "itasca_module_semantic_selection_rejected",
    "semantic_identity_mismatch": "itasca_module_semantic_identity_mismatch",
    "module_runtime_failed": "itasca_module_runtime_failed",
    # GUI
    "gui_job_failed": "itasca_gui_job_failed",
    "gui_preflight_failed": "itasca_gui_preflight_failed",
    "session_required": "itasca_gui_session_required",
    "close_release_unconfirmed": "itasca_gui_close_release_unconfirmed",
    "close_wait_timeout": "itasca_gui_close_wait_timeout",
    # official plots
    "official_plots_unreadable": "itasca_plot_unreadable",
    "official_plots_decode_failed": "itasca_plot_decode_failed",
    # observer / E1 session layer
    "unknown_session": "itasca_observer_session_unknown",
    "invalid_selector_or_pagination": "itasca_observer_selector_invalid",
    "execution_endpoint_mismatch": "itasca_observer_endpoint_mismatch",
    "registry_unavailable": "itasca_observer_registry_unavailable",
    "registry_observation_unavailable": "itasca_observer_registry_unavailable",
    "registry_timeout": "itasca_observer_registry_timeout",
    "evidence_capture_failed": "itasca_observer_evidence_capture_failed",
    "internal_error": "itasca_observer_internal_error",
    "audit_degraded": "itasca_observer_audit_degraded",
    "audit_history_unavailable": "itasca_observer_audit_history_unavailable",
    "task_mapping_unavailable": "itasca_observer_task_mapping_unavailable",
    "task_list_incomplete": "itasca_observer_task_list_incomplete",
    "execution_not_found": "itasca_observer_execution_not_found",
    "operation_failed": "itasca_observer_operation_failed",
    # personal knowledge layer (already prefixed; the canonical form makes the
    # domain explicit so a caller can filter on itasca_personal_* uniformly)
    "personal_read_failed": "itasca_personal_read_failed",
    "personal_search_failed": "itasca_personal_search_failed",
    "personal_search_errors_failed": "itasca_personal_search_errors_failed",
    "personal_source_read_failed": "itasca_personal_source_read_failed",
    "personal_source_files_failed": "itasca_personal_source_files_failed",
    "personal_task_context_failed": "itasca_personal_task_context_failed",
    "personal_task_context_sources_failed": "itasca_personal_task_context_sources_failed",
    "personal_reindex_failed": "itasca_personal_reindex_failed",
    "personal_record_failed": "itasca_personal_record_failed",
    "personal_error_record_failed": "itasca_personal_error_record_failed",
    "personal_save_code_version_failed": "itasca_personal_save_code_version_failed",
    "personal_mark_best_failed": "itasca_personal_mark_best_failed",
    "personal_query_pattern_failed": "itasca_personal_query_pattern_failed",
    "personal_save_pattern_failed": "itasca_personal_save_pattern_failed",
    "personal_version_context_failed": "itasca_personal_version_context_failed",
    "personal_code_history_failed": "itasca_personal_code_history_failed",
}


# Codes the tools build by concatenation rather than by literal:
# ``build_error("personal_source_" + status, ...)``. Enumerating every status
# here would leave a gap each time the resolver grew one, and the gap is silent -
# the error still carries a code, just no canonical form. A prefix rule covers
# the family and any member added later.
DYNAMIC_CODE_PREFIXES: tuple[tuple[str, str], ...] = (
    ("personal_source_", "itasca_personal_source_"),
)


_CANONICAL_CODES = frozenset(ERROR_CODE_MAP.values())


def canonical_error_code(code: str) -> str:
    """Return the canonical, domain-prefixed form of ``code``.

    Unknown codes are returned unchanged: an envelope built by a newer layer
    must not be mangled by an older reader. Codes assembled at runtime from a
    known prefix take that prefix's domain, so a status added to the resolver
    tomorrow is canonical without a table edit.
    """
    if code in ERROR_CODE_MAP:
        return ERROR_CODE_MAP[code]
    for prefix, canonical_prefix in DYNAMIC_CODE_PREFIXES:
        if code.startswith(prefix):
            return canonical_prefix + code[len(prefix):]
    return code


def legacy_error_code(code: str) -> str | None:
    """Return the legacy spelling for a canonical code, if one exists.

    The inverse lookup is intentional: a caller that has already migrated to
    the canonical name can still learn which old string a legacy peer expects.
    """
    if code in ERROR_CODE_MAP:
        return code
    for legacy, canonical in ERROR_CODE_MAP.items():
        if canonical == code:
            return legacy
    return None


def is_known_error_code(code: str) -> bool:
    """True when ``code`` belongs to a known domain.

    The dynamic families count as known by prefix: a caller asking "do I
    understand this code?" would otherwise answer no for every code the tools
    assemble at runtime, even though ``canonical_error_code`` handles it.
    """
    if code in ERROR_CODE_MAP or code in _CANONICAL_CODES:
        return True
    return any(code.startswith(canonical_prefix)
               for _prefix, canonical_prefix in DYNAMIC_CODE_PREFIXES)


# --------------------------------------------------------------------------
# List-valued output fields (personal knowledge layer only)
# --------------------------------------------------------------------------
# The personal layer's three row lists - search hits, known-error hits and
# pattern hits - are published under one canonical name, ``items``, with the
# legacy names kept as aliases carrying the same rows.
#
# ``entries`` / ``evidence`` / ``tasks`` are NOT in this alias set: they are
# the documentation tools' and the v2 observer envelope's own contract, and
# injecting a personal row list under those names would corrupt those
# payloads. See TERMINOLOGY.md.
PERSONAL_LIST_FIELD = "items"
PERSONAL_LIST_ALIASES: tuple[str, ...] = ("results", "entries")


def standardize_personal_list(
    payload: dict[str, Any],
    legacy_field: str,
) -> dict[str, Any]:
    """Publish the canonical ``items`` alias for a personal row list, in place.

    ``legacy_field`` is the name the function already used (``entries``,
    ``results`` or ``patterns``). The canonical ``items`` key points at the
    same list object, so no rows are duplicated, and ``deprecated_fields``
    names every legacy key still filled so a caller can migrate deliberately.

    A payload whose legacy field is missing or not a list is returned
    unchanged: an alias must never invent rows or change a type.
    """
    rows = payload.get(legacy_field)
    if not isinstance(rows, list):
        return payload
    payload[PERSONAL_LIST_FIELD] = rows
    filled = [name for name in (legacy_field, *PERSONAL_LIST_ALIASES) if name in payload]
    payload["deprecated_fields"] = filled
    return payload


# --------------------------------------------------------------------------
# Envelope helpers
# --------------------------------------------------------------------------
def standardize_error(
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a ``ToolError`` mapping with both spellings published.

    ``code`` stays exactly what the caller passed, so every existing branch on
    the legacy string keeps working. ``details.canonical_code`` carries the
    canonical name; it is omitted for a code that is already canonical, which
    keeps the details payload free of noise.
    """
    canonical = canonical_error_code(code)
    payload: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        payload["details"] = dict(details)
    if canonical != code:
        payload.setdefault("details", {})["canonical_code"] = canonical
    return payload


def standardize_envelope(
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return ``{"ok": False, "error": {...}}`` with both code spellings."""
    return {"ok": False, "error": standardize_error(code, message, details)}


def iter_legacy_codes() -> Iterable[str]:
    """Yield every legacy spelling in the table (for tests and audits)."""
    return iter(sorted(ERROR_CODE_MAP))
