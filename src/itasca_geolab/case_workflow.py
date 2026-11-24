"""Pure thin shim forwarding to itasca_geolab.code.{preflight_gate,workflow_runner}."""
from __future__ import annotations

from .code import workflow_runner as _runner
from .code import preflight_gate as _gate
from .code.workflow_runner import (
    ALMA_DB,
    BRIDGE_PORTS,
    DEFAULT_WORK_ROOT,
    EXPORT_FORMATS,
    MANIFEST,
    STATE,
    WorkflowError,
    scan_work_history_assets,
    _alma_object_exists,
    _bm25_top3_references,
    _check_product,
    _classify_gate_rule,
    _is_formal_plot_write,
    _own_product,
    _repair_covers,
    _repair_mismatch,
    _repair_mismatch_message,
    _repair_schema,
    _resolve_authorization_ref,
    _resolve_case_hint,
    _search_error_refs,
    _snapshot_figures,
    authorize_repair,
    build_hybrid_postsolve_commands,
    catalog,
    check_staged_assert_gate,
    digest,
    guard_execution,
    DEFAULT_BATCH_THREADS,
    DEFAULT_SOLO_THREADS,
    inject_program_threads,
    recommend_threads,
    record_gate_event,
    reserve,
    summarize_gate_events,
    write_hybrid_progress,
)
from .code.preflight_gate import (
    _check_fish_and_ft_corpus,
    _check_unregistered,
    _preflight_impl,
    match_own_library_templates,
    preflight,
    run_preflight_checks,
)


def __getattr__(name: str):
    if hasattr(_gate, name):
        return getattr(_gate, name)
    if hasattr(_runner, name):
        return getattr(_runner, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
