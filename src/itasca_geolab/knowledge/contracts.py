"""Typed contracts for Block 1 (Knowledge Engine)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class KnowledgeQuery:
    query: str
    software: str | list[str] | None = None
    product_version: str | None = None
    kind: str | None = None
    evidence_status: str | None = None
    include_udec: bool = False
    include_overlay_900: bool = True
    limit: int = 10
    backend: str = "auto"


@dataclass
class KnowledgeHit:
    id: str
    title: str
    software: str
    version: str
    kind: str
    tier: str
    score: float
    path: str
    snippet: str = ""
    evidence_status: str = "unknown"
    line_range: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class KnowledgeResult:
    query: str
    backend: str
    hits: list[KnowledgeHit] = field(default_factory=list)
    citations: list[str] = field(default_factory=list)
    overlay_hits: list[dict[str, Any]] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "backend": self.backend,
            "hits": [h.to_dict() for h in self.hits],
            "citations": self.citations,
            "overlay_hits": self.overlay_hits,
            "summary": self.summary,
        }
