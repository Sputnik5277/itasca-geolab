"""Typed contracts for Block 6 (Closeout Assertions, Self-Repair & Experience Writeback)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class CloseoutInput:
    case_id: str | None = None
    case_dir: str | None = None
    run_id: str = ""
    product: str = "unknown"
    version: str = "9.0"
    write_back: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class WritebackReceipt:
    substore: str
    status: str  # "PASS_PATTERN" | "FAIL_ERROR" | "SKIPPED" | "CONSOLIDATED" | ...
    record_id: str | None = None
    record_path: str | None = None
    error: str | None = None
    module_id: str = ""
    target_pool: str = ""
    tier: str = ""
    sha256: str | None = None
    skip_reason: str | None = None
    record_ids: list[str] = field(default_factory=list)
    fts_synced: bool | None = None
    fts_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CloseoutBundle:
    verdict: str  # "PASS" | "FAIL"
    assertions: dict[str, Any] = field(default_factory=dict)
    autoloop_closeout_json: str | None = None
    writeback_receipts: list[WritebackReceipt] = field(default_factory=list)
    next_actions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "assertions": self.assertions,
            "autoloop_closeout_json": self.autoloop_closeout_json,
            "writeback_receipts": [r.to_dict() for r in self.writeback_receipts],
            "next_actions": self.next_actions,
        }
