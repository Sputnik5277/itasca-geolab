"""Regression tests for Block 4 (itasca_personal.monitor)."""
from __future__ import annotations

from itasca_personal.monitor import (
    MonitorQuery,
    MonitorSnapshot,
    build_monitor_snapshot,
    classify_pb_event,
    telemetry,
)


def test_pb_classifier_and_snapshot_anomalies() -> None:
    ev_t = classify_pb_event("linearpbond", [10, 1, 2.5e6, 0.012])
    ev_s = classify_pb_event("linearpbond", [11, 2, 4.0e6, 0.025])
    ev_u = classify_pb_event("linearpbond", [12, 99, None, None])
    ev_bad = classify_pb_event("linear", [1, 1])
    assert ev_t["category"] == "tension"
    assert ev_s["category"] == "shear"
    assert ev_u["category"] == "unknown"
    assert ev_bad["accepted"] is False

    snap = build_monitor_snapshot(
        MonitorQuery(run_id="s03-run"),
        step=1200,
        live_refresh=False,
        orphan_ball_cnt=2,
        pb_events=[ev_t, ev_s, ev_u, ev_bad],
    )
    assert isinstance(snap, MonitorSnapshot)
    assert snap.crack_summary["pb_bond_break_total"] == 3
    assert snap.crack_summary["pb_bond_break_tension"] == 1
    assert snap.crack_summary["pb_bond_break_shear"] == 1
    assert len(snap.anomalies) == 2


def test_monitor_telemetry_lazy_pinned_facades() -> None:
    assert hasattr(telemetry.pb_event_provider, "classify")
    assert hasattr(telemetry.monitor_tools, "register")
    assert hasattr(telemetry.workflow_inspect, "feature_map")
