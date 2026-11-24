#!/usr/bin/env python3
"""Auto-discovering fast-rail regression gate for itasca-geolab (<10s, zero live ports, zero live FTS5 writes).

Any brand-new `tests/test_*.py` added in the future is AUTOMATICALLY included without editing this script.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Frozen pre-2026-11-25 non-fast/legacy test files (only allowed to shrink as legacy suites are migrated).
LEGACY_OR_SLOW_EXCLUSIONS: frozenset[str] = frozenset([
    "test_8d_cross_verify_invariants.py",
    "test_agentic_resource.py",
    "test_audit_reachability_guards.py",
    "test_axial_display_defaults.py",
    "test_backend_resolution.py",
    "test_batch4b_p0_fixes.py",
    "test_batch_backup_reclaim.py",
    "test_block2_code.py",
    "test_block3_plot.py",
    "test_block4_monitor.py",
    "test_block5_history.py",
    "test_bm25_sidecar.py",
    "test_calibrate_v2_and_tool.py",
    "test_case_workflow.py",
    "test_case_workflow_queries.py",
    "test_cases_bucket_validation.py",
    "test_cases_catalog.py",
    "test_cases_docs_source.py",
    "test_cn_localisation_reporting.py",
    "test_context_decorator.py",
    "test_cpp_plugin_brick.py",
    "test_current_state_adoption.py",
    "test_doc_resource.py",
    "test_doc_tools_merged.py",
    "test_document_sidecar.py",
    "test_dual_host_lock.py",
    "test_e1_audit.py",
    "test_e1_contracts.py",
    "test_e1_evidence.py",
    "test_e1_ledger.py",
    "test_e2_results.py",
    "test_e2_snapshot.py",
    "test_error_code_domains.py",
    "test_error_code_dynamic_prefixes.py",
    "test_examples_catalog.py",
    "test_execution_contract.py",
    "test_explicit_plot_presentation.py",
    "test_ft_physics_gate.py",
    "test_full_chain_e2e_wiring.py",
    "test_granular_module_import.py",
    "test_gui_dialog_resolve.py",
    "test_gui_job.py",
    "test_gui_job_dialog_wiring.py",
    "test_gui_job_guard.py",
    "test_gui_layout_dpi.py",
    "test_incident_review.py",
    "test_incremental_render.py",
    "test_index_backup_policy.py",
    "test_index_id_dedup.py",
    "test_lumain_recurrence_fixes.py",
    "test_module_capabilities.py",
    "test_module_runtime.py",
    "test_monitor_tools.py",
    "test_native_plot_verification.py",
    "test_native_verification_integration.py",
    "test_observation_artifact.py",
    "test_official_plots.py",
    "test_p0_pfc9_guards_and_native_curve.py",
    "test_p1_batch2_gates.py",
    "test_pack1_v02_hardening.py",
    "test_pack2_n1_n4_gates.py",
    "test_pack5_fts5_filters.py",
    "test_paper_archetypes.py",
    "test_personal_migration.py",
    "test_personal_read_ref_routing.py",
    "test_phase2_tools.py",
    "test_pillar5_theory_and_flow.py",
    "test_plot_composition.py",
    "test_postprocess_presets_continuity.py",
    "test_promoted_templates.py",
    "test_r2_visual_and_order_gate.py",
    "test_r3_self_harness.py",
    "test_recipe_reachability.py",
    "test_recital_gate.py",
    "test_render_scope_gate.py",
    "test_render_scope_merge.py",
    "test_reviewed_normal_render_repair.py",
    "test_rocktesting3d_loading.py",
    "test_rocktesting3d_loading_recovery.py",
    "test_rocktesting3d_pb_loading.py",
    "test_rocktesting3d_restore.py",
    "test_rule_catalog_parity.py",
    "test_s02_poteto_regression.py",
    "test_sav_extractor_wave_m1.py",
    "test_semantic_selection.py",
    "test_softbonded_adapter.py",
    "test_softbonded_runtime.py",
    "test_software_scoping.py",
    "test_task_runner_observation.py",
    "test_timing_ledger.py",
    "test_tool_annotations.py",
    "test_tool_feedback_contracts.py",
    "test_udec_conpty.py",
    "test_upstream_boundary_contract.py",
    "test_user_figure.py",
    "test_user_figure_composite.py",
    "test_user_figure_families.py",
    "test_user_figure_presets.py",
    "test_user_figure_review_stub.py",
    "test_v02_option_a_polish.py",
    "test_v03b_plot_regressions.py",
    "test_wave1_reframe_fixes.py",
    "test_wave2_complete_mediation.py",
    "test_wave3_convergence_observability.py",
    "test_wave_m1_mcp_runner.py",
    "test_wave_m1_plots.py",
    "test_workflow_inspect.py",
    "test_workflow_recovery.py"
])


def discover_fast_suites(tests_dir: Path | None = None) -> list[str]:
    """Return all tests/test_*.py except frozen legacy/slow exclusions (auto-includes all future new tests)."""
    tdir = tests_dir or (ROOT / "tests")
    return [
        f"tests/{p.name}"
        for p in sorted(tdir.glob("test_*.py"))
        if p.name not in LEGACY_OR_SLOW_EXCLUSIONS
    ]


def main() -> int:
    suites = discover_fast_suites()
    cmd = [
        sys.executable, "-m", "pytest", "-q",
        "-m", "not legacy_fork and not live_port and not slow",
        *suites,
    ]
    print(f"[fast-ci] running {len(suites)} auto-discovered test suites...")
    return subprocess.run(cmd, cwd=str(ROOT)).returncode


if __name__ == "__main__":
    raise SystemExit(main())
