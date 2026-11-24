"""Typed contracts for Block 4 (Process Monitoring & Intermediate Interception)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class MonitorQuery:
    run_id: str = "active"
    channels: list[str] = field(default_factory=lambda: ["stress", "strain", "crack", "energy", "unbal", "orphan"])
    export_csv: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MonitorSnapshot:
    run_id: str
    step: int
    live_refresh: bool
    crack_summary: dict[str, int] = field(default_factory=dict)
    anomalies: list[str] = field(default_factory=list)
    csv_path: str | None = None
    channels: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
