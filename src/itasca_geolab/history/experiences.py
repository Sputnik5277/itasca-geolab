"""Substore 3 (experiences) wrapper for Block 5 History."""
from __future__ import annotations

from typing import Any

from ..knowledge.indexer import record_experience


def save_experience(
    *,
    title: str,
    content: str,
    software: str = "unknown",
    version: str = "unknown",
    evidence_status: str = "unknown",
    task_id: str | None = None,
    related_paths: list[str] | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    return record_experience(
        title=title,
        content=content,
        software=software,
        version=version,
        evidence_status=evidence_status,
        task_id=task_id,
        related_paths=related_paths,
        tags=tags,
    )
