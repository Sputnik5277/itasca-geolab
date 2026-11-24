"""Human-readable text for the personal layer's machine codes.

The layer had two ways of degrading a failure into noise:

* ``tools.py`` wrapped everything as ``build_error(code, str(exc))``, so a
  caller got a Python exception sentence and nothing that said what to do next.
* ``stage_tools._error`` set ``message`` to the code itself, so ``unknown_session``
  came back as ``{"code": "unknown_session", "message": "unknown_session"}`` -
  accurate, and useless to an agent that has to decide its next move.

Both are fixed by mapping codes to sentences. The mapping is data, not control
flow: nothing here changes what the tools do, only what they say. Codes that are
not in the table keep their previous text, so adding a mapping can never hide a
failure.
"""

from __future__ import annotations

from .fields import ERROR_TYPES, SEARCH_BACKENDS, VERSION_CONFIDENCES

__all__ = ["TOOL_ERROR_MESSAGES", "WORKFLOW_NEXT_ACTIONS", "next_action_for_workflow"]


TOOL_ERROR_MESSAGES: dict[str, str] = {
    # --- upstream tool layer -------------------------------------------------
    "bridge_unavailable": (
        "The Itasca bridge is not reachable. Start itasca-mcp-bridge inside the "
        "engine GUI, then retry; a console build's console.exe can start it "
        "unattended if no GUI is open."
    ),
    "not_found": (
        "That task_id is unknown to this bridge. List itasca_list_tasks to find "
        "the current id; do not resubmit the script on the assumption it was lost."
    ),
    "interrupted": (
        "The engine interrupted the snippet itself. Read the output already "
        "produced with itasca_check_task_status; the engine state is preserved."
    ),
    "submission_failed": (
        "The bridge refused the submission. Confirm entry_script is an absolute "
        "path that exists, then retry once; if it refuses again, read the bridge "
        "log rather than resubmitting."
    ),
    "interrupt_failed": (
        "The interrupt signal was not accepted. Check whether the task is still "
        "running with itasca_check_task_status; a task already in a terminal "
        "state cannot be interrupted."
    ),
    "list_failed": (
        "The bridge did not return a task list. This usually means the bridge is "
        "starting up or the product GUI was closed; retry once, then check the "
        "bridge process."
    ),
    # --- personal layer ------------------------------------------------------
    "personal_read_failed": (
        "The entry could not be read. Prefer entry_id from itasca_personal_search; "
        "a path must sit inside an approved knowledge root."
    ),
    "personal_search_failed": (
        "The personal index could not be searched. Add a software filter to narrow "
        "the scan, or reindex with dry_run=true to see whether the index is intact."
    ),
    "personal_search_errors_failed": (
        "The known-error library could not be read. It is a separate store from "
        "itasca_personal_search and starts empty on this machine."
    ),
    "personal_source_read_failed": (
        "The declared source file could not be read. Re-run "
        "itasca_personal_source_files to get a current source_file_id; the catalog "
        "rejects arbitrary paths by design."
    ),
    "personal_source_files_failed": (
        "The source catalog could not be listed. Give a source_id from the "
        "manifest, or an entry_id whose associated files you want to see."
    ),
    "personal_task_context_failed": (
        "Task context could not be assembled. No GUI, model execution or index "
        "write is involved; retry with a narrower query and a software filter."
    ),
    "personal_reindex_failed": (
        "The index was not rebuilt. A failed reindex leaves the previous index in "
        "place; re-run with dry_run=true to see the planned change first."
    ),
    "personal_record_failed": (
        "The experience record was not written. Records are immutable: fix the "
        "content and write a new one rather than trying to edit this id."
    ),
    "personal_error_record_failed": (
        "The error record was not written. Versions outside the supported range "
        "are rejected rather than guessed - use \"unknown\" when there is no "
        "version evidence."
    ),
    "personal_save_code_version_failed": (
        "The code version was not saved. Files are never overwritten and never "
        "executed; choose a new version in the same session_id."
    ),
    "personal_mark_best_failed": (
        "The best-version marker was not changed. Version numbers come from "
        "itasca_personal_code_history; marking a different version is reversible."
    ),
    "personal_query_pattern_failed": (
        "The pattern library could not be read. Load by exact pattern name when "
        "you know it; keyword search covers names, metadata and bodies."
    ),
    "personal_save_pattern_failed": (
        "The pattern was not saved. Patterns are overwritten by name, so reusing a "
        "name replaces the previous content deliberately."
    ),
    "personal_version_context_failed": (
        "The version could not be resolved. This resolver never starts a product; "
        "an absent install directory stays \"unresolved\" rather than guessed."
    ),
    "personal_code_history_failed": (
        "The code history could not be read. A session with an unreadable "
        "history.json is skipped; other sessions remain listed."
    ),
    # --- case workflow -------------------------------------------------------
    "case_workflow_rejected": (
        "The case gate refused the submission and nothing was dispatched. Follow "
        "next_actions; do not retry the same call."
    ),
    "case_closeout_rejected": (
        "The case was not accepted. next_actions names the exact file to fix or "
        "entry to run; do not re-run an accepted case."
    ),
    "case_repair_rejected": (
        "The repair was not recorded and no render budget changed. next_actions "
        "names the unmet condition; no engine code was dispatched."
    ),
    "gui_job_failed": (
        "The GUI job action failed. The job state is unchanged; use action=status "
        "to read the receipt before deciding whether to close."
    ),
    "gui_preflight_failed": (
        "The visible GUI is busy with another job. Close that job before starting "
        "another, or submit through the registered entry instead."
    ),
    "official_plots_unreadable": (
        "The project file could not be read. Confirm the .prj path and that the "
        "file was not moved or truncated."
    ),
    "official_plots_decode_failed": (
        "The project's plots could not be decoded. Per-plot errors are reported "
        "inside the result rather than hiding the remaining plots."
    ),
    # --- v2 observer layer ---------------------------------------------------
    "unknown_session": (
        "That session_id is not known to this observer. Call "
        "itasca_session_open first to get one; sessions do not survive a server "
        "restart."
    ),
    "invalid_selector_or_pagination": (
        "The selector was invalid. execution_id and task_id are mutually "
        "exclusive; skip_newest must be >= 0 and limit within its stated range."
    ),
    "execution_endpoint_mismatch": (
        "That execution_id belongs to a different bridge endpoint, so this "
        "session cannot query it. Open a session on the endpoint that ran it."
    ),
    "registry_unavailable": (
        "Neither a live observation nor a stored record is available. Do not "
        "resend an uncertain execution."
    ),
    "registry_timeout": (
        "The registry did not answer in time. The engine code was not sent; "
        "retry once before concluding the bridge is down."
    ),
    "bridge_unreachable": (
        "The bridge could not be reached. Nothing was sent to the engine; start "
        "or recover the bridge, then retry."
    ),
    "protocol_error": (
        "The bridge answered with a protocol the client does not understand. "
        "Check that the bridge and this server are the same generation."
    ),
    "evidence_capture_failed": (
        "The execution ran but its evidence could not be captured. The source "
        "reference in the result still resolves the stored bytes."
    ),
    "internal_error": (
        "The tool failed internally. Report the tool name and arguments; no "
        "engine code was dispatched."
    ),
}


def _join(values: tuple[str, ...] | list[str]) -> str:
    return ", ".join(values)


WORKFLOW_NEXT_ACTIONS: dict[str, list[str]] = {
    "pin": [
        "Tell the user that the named file's sha256 no longer matches the value "
        "pinned in case_entrypoints.json.",
        "Have the user confirm the change, then update the manifest's pinned hash.",
        "Do not edit the manifest yourself: the pin is the reviewed implementation.",
    ],
    "ttl": [
        "The per-figure render budget is exhausted, so retrying the same call "
        "cannot succeed.",
        "Report the exhausted budget to the user and stop; a repair authorization "
        "must come from outside this process.",
        "It is recorded through itasca_case_repair, which needs a resolvable "
        "authorization reference and the user's reason.",
    ],
    "unregistered": [
        "Submit one of the two entry scripts named in the message instead.",
        "Old wrapper files stay refused even when their contents were rewritten.",
    ],
    "product": [
        "Submit to the itasca-<product> server that matches the case's product.",
        "The bridge port identifies the product; a mismatch would corrupt the run.",
    ],
    "solve_export": [
        "Remove the export from the solve entry; presentation images come from "
        "the registered render entry.",
    ],
    "render_entry": [
        "The render entry must call the shared diagnostic renderer "
        "(render_case + gui_diag_recipes).",
        "Fix the entry, then re-render; do not draw figures by hand.",
    ],
    "plot_write": [
        "Rendering must go through the registered render entry.",
        "Formal plot output cannot be produced by itasca_execute_code or "
        "itasca_execute_task.",
    ],
    "inline": [
        "Submit the canonical entry_script instead of executing an inline copy.",
    ],
    "scope": [
        "Correct the figure ids in evidence/render-scope.json; the message lists "
        "the ids that are not declared.",
        "Render the case fully once if no previous receipt row covers this stage.",
    ],
    "recital": [
        "Write evidence/PROMPT-RECITAL.md with the four required sections before "
        "the next render.",
    ],
}


def next_action_for_workflow(message: str, *, structured: bool = False, identity: dict | None = None) -> list:
    """Map a ``case_workflow_rejected`` message to concrete next steps.

    ``guard_execution`` used to return only ``{"dispatched": False}`` for all
    thirteen rejection reasons, so an agent could not tell a pin drift from an
    exhausted budget. Each branch here names a cause-specific action; the
    fallback stays concrete rather than saying "check the evidence".
    """
    if structured:
        from .workflow_recovery import recovery_context
        return recovery_context(operation="workflow_preflight", identity=identity,
            dispatch={"state": "not_dispatched", "basis": "guard_rejected_before_submission"},
            error_code="case_workflow_rejected")["next_actions"]
    text = message.lower()
    if "reviewed entry/helper changed" in text or "pin" in text:
        return WORKFLOW_NEXT_ACTIONS["pin"]
    if "ttl=" in text or "hop" in text or "budget" in text:
        return WORKFLOW_NEXT_ACTIONS["ttl"]
    if "unregistered case entry" in text:
        return WORKFLOW_NEXT_ACTIONS["unregistered"]
    if "product" in text:
        return WORKFLOW_NEXT_ACTIONS["product"]
    if "must not export presentation images" in text:
        return WORKFLOW_NEXT_ACTIONS["solve_export"]
    if "shared diagnostic renderer" in text:
        return WORKFLOW_NEXT_ACTIONS["render_entry"]
    if "formal plot" in text or "export" in text:
        return WORKFLOW_NEXT_ACTIONS["plot_write"]
    if "inline execution cannot bypass" in text or "canonical entry_script" in text:
        return WORKFLOW_NEXT_ACTIONS["inline"]
    if "render scope" in text or "figure id" in text:
        return WORKFLOW_NEXT_ACTIONS["scope"]
    if "recital" in text:
        return WORKFLOW_NEXT_ACTIONS["recital"]
    return [
        "Read the rejection message and act on the file or entry it names.",
        "Nothing was dispatched, so no engine state changed.",
    ]
