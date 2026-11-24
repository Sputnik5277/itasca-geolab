#!/usr/bin/env python3
"""Thin CLI wrapper over itasca_personal.code.console_batch (preserves all exported helpers for compatibility)."""
from __future__ import annotations

import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from itasca_personal.code.console_batch import (  # noqa: E402, F401
    DEFAULT_CONSOLE_EXE,
    _restore_default_threads,
    _wrap_script_with_threads,
    build_isolated_extract_script,
    classify_extract_outcome,
    compute_script_fingerprint,
    estimate_script_weight,
    extract_sav_isolated,
    main,
    next_trial_dir,
    reconcile_log_and_his_peaks,
    run_batch,
    schedule_lpt_waves,
    should_skip_completed,
)

if __name__ == "__main__":
    sys.exit(main())
