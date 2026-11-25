"""Simulation pattern library migrated from the legacy PatternLoader contract.

The legacy per-product ``sim-patterns`` Markdown libraries and the
``query_sim_patterns``/``save_sim_pattern`` tool contract are preserved:
alphanumeric-underscore names, fixed ``## `` body sections, the same search
weights (name +10, metadata +5, section name +3, section body +2), and
save-overwrite semantics. New records extend the old frontmatter
(type/material/updated) with software, product_version, and evidence_status.
Legacy libraries are copied in per product directory; sources stay read-only.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from pathlib import Path
import re
from typing import Any

from .config import EVIDENCE_STATUSES, RECORDS_DIR

PATTERNS_DIR = RECORDS_DIR / "patterns"
PATTERN_LOG_PATH = RECORDS_DIR / "pattern_log.jsonl"

from .config import guard_pytest_live_target as _guard_pytest_live_target


PATTERN_NAME_RE = re.compile(r"^[a-zA-Z0-9_]+$")

VALID_PATTERN_PRODUCTS = ("flac3d", "pfc3d", "pfc2d", "3dec", "udec")


_PROBE_MARKER = "acceptance_probe"


def is_tool_probe(record: dict[str, Any]) -> bool:
    """Recognize explicit probe metadata, never runtime_evidence alone.

    Called once per entry on every search, so the cost matters: the index holds
    91k entries and their bodies total ~1 GB. A plain substring test first turns
    the common case into a C-level scan; the anchored regex only runs on the few
    bodies that actually mention the marker. Both checks are required
    conditions, so the result is unchanged.
    """
    meta = record.get("meta") or {}
    if record.get("record_role") == "tool_probe" or meta.get("type") == _PROBE_MARKER:
        return True
    text = str(record.get("search_text") or "")
    if _PROBE_MARKER not in text:
        return False
    return bool(re.search(r"(?m)^type:\s*acceptance_probe\s*$", text))

def _validated_version(product_version: str) -> str:
    from .errors import _validated_version as _validate

    return _validate(product_version)


def _validated_software(software: str) -> str:
    from .index import normalize_software

    value = normalize_software(software)
    if value not in VALID_PATTERN_PRODUCTS:
        raise ValueError(
            "software must be one concrete pattern library: "
            + ", ".join(VALID_PATTERN_PRODUCTS)
        )
    return value


def _validated_name(name: str) -> str:
    if not PATTERN_NAME_RE.match(name or ""):
        raise ValueError(
            f"Pattern name must be alphanumeric/underscore only, got: {name}"
        )
    return name


def _record_version(record: dict[str, Any]) -> tuple[str, str]:
    """Return (version, source) preferring frontmatter over content mentions."""
    meta_version = str(
        record["meta"].get("version") or record["meta"].get("product_version") or ""
    ).strip()
    if meta_version.casefold() not in {"", "unknown", "none"}:
        return meta_version, "metadata"
    from .index import infer_version

    inferred = infer_version(record["raw"], str(record["path"]))
    if inferred != "unknown":
        return inferred, "content_mention"
    return "unknown", "unknown"


def _load_pattern_records(software: str | None = None) -> list[dict[str, Any]]:
    from .errors import parse_record
    from .index import normalize_software, read_text

    wanted = normalize_software(software) if software and software.strip() else None
    records: list[dict[str, Any]] = []
    if not PATTERNS_DIR.exists():
        return records
    for product_dir in sorted(path for path in PATTERNS_DIR.iterdir() if path.is_dir()):
        product = product_dir.name.casefold()
        if wanted and product != wanted:
            continue
        for path in sorted(product_dir.glob("*.md")):
            if path.name.casefold() == "readme.md":
                continue
            try:
                raw = read_text(path)
                meta, sections = parse_record(raw)
            except (OSError, UnicodeError, ValueError):
                continue
            if not meta:
                continue
            records.append(
                {
                    "name": path.stem,
                    "path": path,
                    "software": product,
                    "meta": meta,
                    "sections": sections,
                    "raw": raw,
                }
            )
    return records


def _append_pattern_log(record: dict[str, Any]) -> None:
    _guard_pytest_live_target(PATTERN_LOG_PATH)
    from .index import _append_jsonl

    _append_jsonl(PATTERN_LOG_PATH, record)


def _upsert_index_entry(
    pattern_path: Path,
    entry_id: str,
    product: str,
    version: str,
    evidence_status: str,
    sim_type: str,
) -> None:
    from .index import _entry_from_file, upsert_index_entry_fast

    entry = _entry_from_file(pattern_path)
    entry["id"] = entry_id
    entry["kind"] = "pattern"
    entry["collection"] = "sim-patterns"
    entry["software"] = product
    entry["product"] = product
    entry["software_explicit"] = True
    entry["version"] = version
    entry["evidence_status"] = evidence_status
    entry["tags"] = [
        tag
        for tag in (list(entry.get("tags") or []) + ["sim-pattern", sim_type, product])
        if tag
    ]
    upsert_index_entry_fast(entry, replace=True)


def save_pattern(
    *,
    name: str,
    software: str,
    sim_type: str,
    material: str,
    model_setup: str,
    contact_models: str,
    loading_conditions: str,
    common_issues: str = "",
    parameter_reference: str = "",
    product_version: str = "unknown",
    evidence_status: str = "unknown",
) -> dict[str, Any]:
    """Save one simulation pattern, mirroring the legacy save contract."""
    pattern_name = _validated_name(name)
    if evidence_status not in EVIDENCE_STATUSES:
        raise ValueError(
            f"evidence_status must be one of: {', '.join(EVIDENCE_STATUSES)}"
        )
    product = _validated_software(software)
    version = _validated_version(product_version)
    from .index import now_iso

    pattern_id = f"sim-pattern:{product}:{pattern_name}"
    product_dir = PATTERNS_DIR / product
    pattern_path = product_dir / f"{pattern_name}.md"
    _guard_pytest_live_target(pattern_path)
    _guard_pytest_live_target(PATTERN_LOG_PATH)
    product_dir.mkdir(parents=True, exist_ok=True)
    overwrite = pattern_path.exists()
    frontmatter = [
        "---",
        f"id: {pattern_id}",
        f"name: {pattern_name}",
        f"type: {sim_type.strip()}",
        f"material: {material.strip()}",
        f"software: {product}",
        f"version: {version}",
        f"evidence_status: {evidence_status}",
        f"updated: {datetime.now().strftime('%Y-%m-%d')}",
        f"recorded_at: {now_iso()}",
        "---",
    ]
    body = [
        f"## Model Setup\n\n{model_setup.strip()}\n",
        f"## Contact Models\n\n{contact_models.strip()}\n",
        f"## Loading Conditions\n\n{loading_conditions.strip()}\n",
    ]
    if common_issues.strip():
        body.append(f"## Common Issues\n\n{common_issues.strip()}\n")
    if parameter_reference.strip():
        body.append(f"## Parameter Reference\n\n{parameter_reference.strip()}\n")
    content = "\n".join(frontmatter) + "\n\n" + "\n".join(body)
    with open(pattern_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)
    _append_pattern_log(
        {
            "id": pattern_id,
            "name": pattern_name,
            "path": str(pattern_path),
            "software": product,
            "version": version,
            "evidence_status": evidence_status,
            "overwrite": overwrite,
            "recorded_at": now_iso(),
        }
    )
    _upsert_index_entry(pattern_path, pattern_id, product, version, evidence_status, sim_type.strip())
    return {
        "action": "save",
        "name": pattern_name,
        "path": str(pattern_path),
        "software": product,
        "version": version,
        "evidence_status": evidence_status,
        "overwrite": overwrite,
        "entry_id": pattern_id,
        "message": (
            f"Pattern '{pattern_name}' "
            f"{'updated' if overwrite else 'saved'} successfully."
        ),
    }


def query_pattern(
    query: str | None = None,
    pattern: str | None = None,
    *,
    software: str | None = None,
    product_version: str | None = None,
    include_probes: bool = False,
    limit: int = 20,
) -> dict[str, Any]:
    """Query the pattern library: load one, keyword-search, or list all."""
    from .index import normalize_software
    from .version_profiles import normalize_version as normalize_filter_version
    from .version_profiles import version_matches

    wanted_software = (
        normalize_software(software) if software and software.strip() else None
    )
    wanted_version = (
        normalize_filter_version(product_version) if product_version else None
    )
    records = _load_pattern_records(software=wanted_software)
    for record in records:
        record["version"], record["version_source"] = _record_version(record)
    if wanted_version:
        records = [r for r in records if version_matches(r["version"], wanted_version)]

    if pattern:
        key = pattern.strip().casefold()
        matches = [r for r in records if r["name"].casefold() == key]
        if not matches:
            available = sorted(r["name"] for r in records)
            return {
                "action": "load",
                "pattern": None,
                "error_code": "pattern_not_found",
                "message": f"Pattern '{pattern}' not found",
                "available_count": len(available),
                "available_sample": available[:30],
            }
        if len(matches) > 1:
            return {
                "action": "load",
                "pattern": None,
                "ambiguous": True,
                "message": f"Pattern '{pattern}' exists in several product libraries; pass software.",
                "candidates": [_summary(r) for r in matches],
            }
        record = matches[0]
        return {
            "action": "load",
            "pattern": {
                "name": record["name"],
                "metadata": record["meta"],
                "sections": record["sections"],
                "raw": record["raw"],
                "software": record["software"],
                "version": record["version"],
                "version_source": record["version_source"],
                "evidence_status": str(
                    record["meta"].get("evidence_status") or "legacy_pattern"
                ),
                "path": str(record["path"]),
                "record_role": "tool_probe" if is_tool_probe(record) else "knowledge",
                "evidence_scope": "tool_acceptance_only" if is_tool_probe(record) else "as_recorded",
            },
        }

    if not include_probes:
        records = [record for record in records if not is_tool_probe(record)]

    if query and query.strip():
        needle = query.strip().casefold()
        scored: list[tuple[int, dict[str, Any]]] = []
        for record in records:
            score = 0
            if needle in record["name"].casefold():
                score += 10
            for key, value in record["meta"].items():
                if needle in str(value).casefold():
                    score += 5
            for section_name, section_content in record["sections"].items():
                if needle in str(section_content).casefold():
                    score += 2
                if needle in str(section_name).casefold():
                    score += 3
            if score > 0:
                scored.append((score, record))
        scored.sort(key=lambda item: (-item[0], item[1]["name"]))
        results = []
        for score, record in scored[: max(1, min(limit, 50))]:
            item = _summary(record)
            item["score"] = score
            item["sections_preview"] = {
                key: value[:2000] for key, value in record["sections"].items()
            }
            results.append(item)
        return {
            "action": "search",
            "query": query,
            "software_filter": wanted_software,
            "version_filter": wanted_version,
            "count": len(results),
            "total_patterns": len(records),
            "results": results,
            "hint": "Use itasca_personal_query_pattern(pattern=...) or itasca_personal_read for the full raw text.",
        }

    listings = sorted(records, key=lambda r: (r["software"], r["name"]))
    return {
        "action": "list",
        "software_filter": wanted_software,
        "version_filter": wanted_version,
        "patterns": [_summary(r) for r in listings[: max(1, min(limit, 200))]],
        "count": len(listings),
        "library_note": (
            "Legacy per-product sim-patterns libraries are migrated copy-first "
            "into records/patterns/<product>/ with SHA-256 manifests; new saves "
            "go through save_pattern."
        ),
    }


def _summary(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "record_role": "tool_probe" if is_tool_probe(record) else "knowledge",
        "evidence_scope": "tool_acceptance_only" if is_tool_probe(record) else "as_recorded",
        "name": record["name"],
        "software": record["software"],
        "version": record["version"],
        "version_source": record.get("version_source") or "unknown",
        "type": str(record["meta"].get("type") or "unknown"),
        "material": str(record["meta"].get("material") or "unknown"),
        "updated": str(record["meta"].get("updated") or "unknown"),
        "evidence_status": str(
            record["meta"].get("evidence_status") or "legacy_pattern"
        ),
        "path": str(record["path"]),
    }
