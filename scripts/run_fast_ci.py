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
    "test_case_workflow.py",
    "test_case_workflow_queries.py",
    "test_cn_localisation_reporting.py",
    "test_doc_resource.py",
    "test_e1_ledger.py",
    "test_e2_results.py",
    "test_gui_job.py",
    "test_gui_job_dialog_wiring.py",
    "test_lumain_recurrence_fixes.py",
    "test_module_runtime.py",
    "test_monitor_tools.py",
    "test_p1_batch2_gates.py",
    "test_pack2_n1_n4_gates.py",
    "test_personal_migration.py",
    "test_plot_composition.py",
    "test_r3_self_harness.py",
    "test_rule_catalog_parity.py",
    "test_s02_poteto_regression.py",
    "test_timing_ledger.py",
    "test_user_figure.py",
    "test_user_figure_composite.py",
    "test_user_figure_review_stub.py",
    "test_v02_option_a_polish.py",
    "test_v03b_plot_regressions.py",
    "test_wave1_reframe_fixes.py"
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
