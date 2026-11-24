"""Block 2: Code Orchestration, Execution & Physical Preflight Dead-Gates."""
from __future__ import annotations

import importlib

from . import calibrate_3pass, contracts, cpp_plugin_brick, preflight_gate, rea151_linter, workflow_runner
from .calibrate_3pass import CalibrationSample, evaluate_calibration_window, propose_next_calibration_params
from .contracts import PreflightInput, PreflightVerdict, RunHandle
from .preflight_gate import preflight, run_preflight_checks
from .workflow_runner import DEFAULT_BATCH_THREADS, DEFAULT_SOLO_THREADS, recommend_threads

__all__ = [
    "PreflightInput",
    "PreflightVerdict",
    "RunHandle",
    "CalibrationSample",
    "calibrate_3pass",
    "contracts",
    "evaluate_calibration_window",
    "propose_next_calibration_params",
    "cpp_plugin_brick",
    "preflight",
    "preflight_gate",
    "rea151_linter",
    "DEFAULT_BATCH_THREADS",
    "DEFAULT_SOLO_THREADS",
    "recommend_threads",
    "run_preflight_checks",
    "runtime_facade",
    "udec",
    "workflow_runner",
]


def __getattr__(name: str):
    if name in ("runtime_facade", "udec"):
        return importlib.import_module(f".{name}", __package__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
