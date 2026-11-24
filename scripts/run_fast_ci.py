#!/usr/bin/env python3
"""Fast-rail deterministic regression suite for itasca-geolab (<10s, zero live ports, zero live FTS5 writes)."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

FAST_SUITES = [
    "tests/test_wave1_rdm_assets.py",
    "tests/test_wave2_rdm_assets.py",
    "tests/test_calibrate_3pass.py",
    "tests/test_common_transcript.py",
    "tests/test_native_3d_slots.py",
    "tests/test_softbonded_flexible_plot.py",
    "tests/test_kernel_purity.py",
    "tests/test_module_size_budget.py",
    "tests/test_b1_feedback_and_rsi_wiring.py",
    "tests/test_parity_bricks_tool.py",
    "tests/test_parity_bricks_integration.py",
    "tests/test_block1_knowledge.py",
    "tests/test_block6_closeout.py",
    "tests/test_batch_scheduler_ablation.py",
    "tests/test_batch4b_closeout.py",
    "tests/test_coupled_sav_extractor.py",
    "tests/test_console_batch.py",
    "tests/test_mcp_closure_guard.py",
    "tests/test_module_manifest.py",
    "tests/test_pb_event_provider.py",
    "tests/test_r1_base_fixes.py",
    "tests/test_visible_gui_workflow.py",
    "tests/test_wave_m1_monitor.py",
    "tests/test_wave_m1_rose3d.py",
    "tests/test_wave_m1_sff.py",
    "tests/test_backend_contract.py",
]


def main() -> int:
    suites = list(FAST_SUITES)
    for p in sorted((ROOT / "tests").glob("test_*rea151*.py")):
        suites.append(f"tests/{p.name}")
    proc = subprocess.run([sys.executable, "-m", "pytest", "-q", *suites], cwd=str(ROOT))
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
