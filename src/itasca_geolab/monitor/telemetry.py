"""Block 4 telemetry entrypoint & lazy facade over SHA-pinned monitor/inspection modules."""
from __future__ import annotations

import importlib
from typing import Any, Iterable

from .contracts import MonitorQuery, MonitorSnapshot
from .pb_classifier import detect_intermediate_anomalies, summarize_crack_events

PINNED_MONITOR_MODULES = (
    "monitor_backend",
    "monitor_tools",
    "pb_event_provider",
    "pb_event_stage",
    "snapshot",
    "workflow_inspect",
)


def build_monitor_snapshot(
    query: MonitorQuery,
    *,
    step: int = 0,
    live_refresh: bool = True,
    orphan_ball_cnt: int = 0,
    unbalanced_ratio: float | None = None,
    pb_events: Iterable[dict[str, Any]] = (),
    channels: dict[str, Any] | None = None,
) -> MonitorSnapshot:
    crack_summary = summarize_crack_events(pb_events)
    anomalies = detect_intermediate_anomalies(
        live_refresh=live_refresh,
        orphan_ball_cnt=orphan_ball_cnt,
        unbalanced_ratio=unbalanced_ratio,
    )
    return MonitorSnapshot(
        run_id=query.run_id,
        step=step,
        live_refresh=live_refresh,
        crack_summary=crack_summary,
        anomalies=anomalies,
        csv_path=query.export_csv,
        channels=dict(channels or {}),
    )


def __getattr__(name: str):
    if name in PINNED_MONITOR_MODULES:
        return importlib.import_module(f"..{name}", __package__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
