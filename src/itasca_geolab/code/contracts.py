"""Typed contracts for Block 2 (Code Orchestration & Preflight Gates)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class PreflightInput:
    script: str
    filename: str = ""
    product: str = "unknown"
    version: str = "9.0"
    stage: str = "solve"
    reserve_hops: bool = False


@dataclass
class PreflightVerdict:
    ok: bool
    blockers: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RunHandle:
    run_id: str
    product: str
    transport: str  # "gui" | "console" | "conpty"
    port: int | None = None
    work_dir: str = ""
    status: str = "initialized"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
