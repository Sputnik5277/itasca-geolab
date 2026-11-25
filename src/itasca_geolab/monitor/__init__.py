"""Block 4: Process Monitoring, PB Event Classification, Wave M1 Analytics & Intermediate-State Guards."""
from __future__ import annotations

import importlib

from . import (
    ae_statistics,
    contact_fabric_rose,
    contact_rose_3d,
    contracts,
    energy_budget,
    measure_crosshair,
    moment_tensor_ae,
    pb_classifier,
    sff_anisotropy,
    telemetry,
)
from .contracts import MonitorQuery, MonitorSnapshot
from .pb_classifier import classify_pb_event, detect_intermediate_anomalies, summarize_crack_events
from .telemetry import build_monitor_snapshot

__all__ = [
    "MonitorQuery",
    "MonitorSnapshot",
    "ae_statistics",
    "build_monitor_snapshot",
    "classify_pb_event",
    "contact_fabric_rose",
    "contact_rose_3d",
    "contracts",
    "detect_intermediate_anomalies",
    "energy_budget",
    "measure_crosshair",
    "moment_tensor_ae",
    "pb_classifier",
    "sff_anisotropy",
    "summarize_crack_events",
    "run_wave_m1_analysis",
    "telemetry",
    "continuity_runner",
    "postprocess_presets",
    "wave_m1_runner",
]


def __getattr__(name: str):
    if name in ("wave_m1_runner", "continuity_runner", "postprocess_presets"):
        return importlib.import_module(f".{name}", __package__)
    if name == "run_wave_m1_analysis":
        mod = importlib.import_module(".wave_m1_runner", __package__)
        return getattr(mod, "run_wave_m1_analysis")
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
