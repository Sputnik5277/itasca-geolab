"""Structured error records for known simulation failures.

The legacy per-product ``auto_log/errors`` directories do not exist on this
machine, so this library starts empty by design. Records are Markdown files
with frontmatter plus fixed body sections, and every record carries
software, product_version, and evidence_status fields.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import uuid
from collections import Counter
from datetime import datetime
from typing import Any

from .config import EVIDENCE_STATUSES, RECORDS_DIR
from .version_profiles import normalize_version, version_matches


def _validated_version(product_version: str) -> str:
    from .index import _version_is_plausible

    key = (product_version or "unknown").strip().casefold()
    if key in {"", "unknown", "none"}:
        return "unknown"
    normalized = normalize_version(product_version)
    if not normalized or not _version_is_plausible(normalized):
        raise ValueError(
            f"product_version is not a recognized Itasca version: {product_version}"
        )
    return normalized

ERRORS_DIR = RECORDS_DIR / "errors"
ERROR_LOG_PATH = ERRORS_DIR / "error_log.jsonl"

from .config import guard_pytest_live_target as _guard_pytest_live_target


VALID_ERROR_TYPES = ("error", "timeout", "terminated", "warning")

_SECTION_NAMES = ("symptom", "cause", "recovery", "error_message", "code")


def _section_body(name: str, value: str) -> str:
    heading = name.replace("_", " ").title()
    text = value.strip() or "(not recorded)"
    return f"## {heading}\n\n{text}\n"


def parse_record(text: str) -> tuple[dict[str, Any], dict[str, str]]:
    """Split an error-record file into frontmatter metadata and body sections."""
    from .index import _frontmatter

    meta = _frontmatter(text)
    body = text
    if text.lstrip().startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            body = text[end + 4 :]
    sections: dict[str, str] = {}
    current: str | None = None
    lines: list[str] = []
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            if current is not None:
                sections[current] = "\n".join(lines).strip()
            current = stripped[3:].strip().casefold().replace(" ", "_")
            lines = []
        elif current is not None:
            lines.append(line)
    if current is not None:
        sections[current] = "\n".join(lines).strip()
    return meta, sections


def record_error(
    *,
    title: str,
    error_message: str,
    software: str = "unknown",
    product_version: str = "unknown",
    error_type: str = "error",
    symptom: str = "",
    cause: str = "",
    recovery: str = "",
    code: str = "",
    evidence_status: str = "unknown",
    task_id: str | None = None,
    related_paths: list[str] | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """Write one immutable error record and add it to the unified index."""
    if not title.strip():
        raise ValueError("title must not be empty")
    if not error_message.strip():
        raise ValueError("error_message must not be empty")
    if error_type not in VALID_ERROR_TYPES:
        raise ValueError(f"error_type must be one of: {', '.join(VALID_ERROR_TYPES)}")
    if evidence_status not in EVIDENCE_STATUSES:
        raise ValueError(f"evidence_status must be one of: {', '.join(EVIDENCE_STATUSES)}")
    version = _validated_version(product_version)
    from .config import validate_read_path
    from .index import _append_jsonl, _safe_slug, normalize_software, now_iso

    software_value = (
        "unknown"
        if software.strip().casefold() in {"", "unknown", "none", "general"}
        else normalize_software(software, title, error_message)
    )
    validated_related = [str(validate_read_path(raw)) for raw in related_paths or []]
    record_id = f"error:{datetime.now().strftime('%Y%m%dT%H%M%S')}:{uuid.uuid4().hex[:10]}"
    filename = (
        f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_"
        f"{_safe_slug(title)}_{uuid.uuid4().hex[:8]}.md"
    )
    record_path = ERRORS_DIR / filename
    _guard_pytest_live_target(record_path)
    _guard_pytest_live_target(ERROR_LOG_PATH)
    ERRORS_DIR.mkdir(parents=True, exist_ok=True)
    body_parts = [
        "---",
        f"id: {record_id}",
        f"title: {title.strip()}",
        f"software: {software_value}",
        f"version: {version}",
        f"error_type: {error_type}",
        f"evidence_status: {evidence_status}",
        f"recorded_at: {now_iso()}",
        f"task_id: {task_id or ''}",
        f"tags: {json.dumps(tags or [], ensure_ascii=False)}",
        f"related_paths: {json.dumps(validated_related, ensure_ascii=False)}",
        "---",
        "",
        f"# {title.strip()}",
        "",
    ]
    section_values = {
        "symptom": symptom,
        "cause": cause,
        "recovery": recovery,
        "error_message": error_message,
        "code": code,
    }
    for name in _SECTION_NAMES:
        body_parts.append(_section_body(name, str(section_values.get(name) or "")))
    descriptor = os.open(record_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(body_parts))
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        raise
    _append_jsonl(
        ERROR_LOG_PATH,
        {
            "id": record_id,
            "title": title.strip(),
            "path": str(record_path),
            "software": software_value,
            "version": version,
            "error_type": error_type,
            "evidence_status": evidence_status,
            "task_id": task_id,
            "recorded_at": now_iso(),
        },
    )
    from .index import _entry_from_file, upsert_index_entry_fast

    entry = _entry_from_file(record_path)
    entry["id"] = record_id
    entry["collection"] = "error-records"
    entry["kind"] = "error"
    entry["software"] = software_value
    entry["product"] = software_value
    entry["software_explicit"] = True
    entry["version"] = version
    entry["evidence_status"] = evidence_status
    entry["tags"] = list(tags or []) + ["error-record", error_type, software_value]
    upsert_index_entry_fast(entry, replace=False)
    return {
        "record_id": record_id,
        "record_path": str(record_path),
        "log_path": str(ERROR_LOG_PATH),
        "entry_id": record_id,
        "software": software_value,
        "version": version,
        "error_type": error_type,
        "evidence_status": evidence_status,
    }


def _load_records() -> list[dict[str, Any]]:
    from .index import read_text

    records: list[dict[str, Any]] = []
    if not ERRORS_DIR.exists():
        return records
    for path in sorted(ERRORS_DIR.glob("*.md"), reverse=True):
        try:
            text = read_text(path)
            meta, sections = parse_record(text)
        except (OSError, UnicodeError, ValueError):
            continue
        if not meta.get("id"):
            continue
        records.append({"path": path, "meta": meta, "sections": sections})
    return records


def search_errors(
    query: str = "",
    *,
    software: str | None = None,
    product_version: str | None = None,
    error_type: str | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    """Search error records with structured filters and keyword scoring."""
    from .index import _query_terms, normalize_software
    from .version_profiles import normalize_version as normalize_filter_version

    wanted_software = normalize_software(software) if software else None
    wanted_version = normalize_filter_version(product_version) if product_version else None
    wanted_type = error_type.strip().casefold() if error_type else None
    terms = _query_terms(query) if query.strip() else []
    records = _load_records()
    results: list[dict[str, Any]] = []
    excluded_version = 0
    excluded_type = 0
    excluded_no_keyword = 0
    for record in records:
        meta = record["meta"]
        sections = record["sections"]
        record_software = str(meta.get("software") or "unknown").casefold()
        if wanted_software and record_software != wanted_software:
            continue
        record_version = str(meta.get("version") or "unknown")
        if wanted_version and not version_matches(record_version, wanted_version):
            excluded_version += 1
            continue
        record_error_type = str(meta.get("error_type") or "error").casefold()
        if wanted_type and record_error_type != wanted_type:
            excluded_type += 1
            continue
        searchable = "\n".join(
            (
                str(meta.get("title") or ""),
                sections.get("symptom", ""),
                sections.get("cause", ""),
                sections.get("recovery", ""),
                sections.get("error_message", ""),
                sections.get("code", ""),
            )
        ).casefold()
        score = sum(1 for term in terms if term in searchable) if terms else 1
        if terms and score == 0:
            excluded_no_keyword += 1
            continue
        results.append(
            {
                "score": score,
                "record_id": str(meta.get("id")),
                "entry_id": str(meta.get("id")),
                "title": str(meta.get("title") or record["path"].stem),
                "path": str(record["path"]),
                "software": record_software,
                "version": record_version,
                "error_type": record_error_type,
                "evidence_status": str(meta.get("evidence_status") or "unknown"),
                "recorded_at": str(meta.get("recorded_at") or ""),
                "symptom": sections.get("symptom", "")[:300],
                "cause": sections.get("cause", "")[:300],
                "recovery": sections.get("recovery", "")[:300],
                "error_message": sections.get("error_message", "")[:300],
                "code_preview": sections.get("code", "")[:500],
            }
        )
    if terms:
        results.sort(key=lambda item: (-int(item["score"]), str(item["recorded_at"])))
    else:
        results.sort(key=lambda item: str(item["recorded_at"]), reverse=True)
    results = results[: max(1, min(limit, 50))]
    return {
        "action": "search_errors",
        "query": query,
        "software_filter": wanted_software,
        "version_filter": wanted_version,
        "error_type_filter": wanted_type,
        "count": len(results),
        "total_records": len(records),
        "results": results,
        "excluded_version_mismatch": excluded_version,
        "excluded_error_type": excluded_type,
        "excluded_no_keyword": excluded_no_keyword,
        "library_note": (
            "Legacy auto_log/errors directories did not exist on this machine; "
            "this library starts empty and grows only through recorded evidence."
        ),
        "hint": "Use itasca_personal_read with entry_id or path for the full record.",
    }
