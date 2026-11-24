"""Block 4: Process Monitoring, PB Event Classification, Wave M1 Analytics & Intermediate-State Guards."""
from __future__ import annotations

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
    if name == "wave_m1_runner":
        from . import wave_m1_runner
        return wave_m1_runner
    if name == "run_wave_m1_analysis":
        from .wave_m1_runner import run_wave_m1_analysis
        return run_wave_m1_analysis
    if name == "continuity_runner":
        from . import continuity_runner
        return continuity_runner
    if name == "postprocess_presets":
        from . import postprocess_presets
        return postprocess_presets
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
