"""Typed contracts for Block 5 (Five-Substore Experience History Layer)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

SUBSTORES = ("errors", "patterns", "experiences", "code_history", "evolution_runs")


@dataclass(frozen=True)
class HistoryRecord:
    substore: str
    title: str
    content: str
    software: str = "unknown"
    version: str = "9.0"
    evidence_status: str = "unknown"
    tags: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class HistorySearch:
    query: str
    substores: tuple[str, ...] = SUBSTORES
    software: str | None = None
    verified_only: bool = False
    limit: int = 10


@dataclass
class HistorySummary:
    records_root: str
    counts: dict[str, int] = field(default_factory=dict)
    total_files: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
