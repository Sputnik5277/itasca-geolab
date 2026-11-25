"""Block 2: Code Orchestration, Execution & Physical Preflight Dead-Gates."""
from __future__ import annotations

import importlib
from typing import Any

_SUBMODULES = frozenset({
    "calibrate_3pass",
    "contracts",
    "cpp_plugin_brick",
    "failure_cluster_ledger",
    "preflight_gate",
    "rea151_linter",
    "rea151_rsi_rules",
    "runtime_facade",
    "udec",
    "workflow_runner",
})

_REEXPORTS: dict[str, tuple[str, str]] = {
    "CalibrationSample": ("calibrate_3pass", "CalibrationSample"),
    "evaluate_calibration_window": ("calibrate_3pass", "evaluate_calibration_window"),
    "propose_next_calibration_params": ("calibrate_3pass", "propose_next_calibration_params"),
    "PreflightInput": ("contracts", "PreflightInput"),
    "PreflightVerdict": ("contracts", "PreflightVerdict"),
    "RunHandle": ("contracts", "RunHandle"),
    "preflight": ("preflight_gate", "preflight"),
    "run_preflight_checks": ("preflight_gate", "run_preflight_checks"),
    "DEFAULT_BATCH_THREADS": ("workflow_runner", "DEFAULT_BATCH_THREADS"),
    "DEFAULT_SOLO_THREADS": ("workflow_runner", "DEFAULT_SOLO_THREADS"),
    "recommend_threads": ("workflow_runner", "recommend_threads"),
}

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


def __getattr__(name: str) -> Any:
    if name in _SUBMODULES:
        return importlib.import_module(f".{name}", __package__)
    if name in _REEXPORTS:
        submod, attr = _REEXPORTS[name]
        mod = importlib.import_module(f".{submod}", __package__)
        return getattr(mod, attr)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
