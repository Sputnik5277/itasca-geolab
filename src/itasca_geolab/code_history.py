"""Versioned code-history sessions with mark_best, migrated from the legacy system.

The legacy ``CodeHistory`` stored per-product sessions with ``history.json``
and ``v001.py``-style files. This rewrite keeps the same model but stores
everything under the approved knowledge root, adds software and product
version metadata to every version, and never executes code. The legacy
session directories were inspected and contain no data, so there is nothing
to import; this library starts empty.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter
from datetime import datetime
from typing import Any
from pathlib import Path

from .config import EVIDENCE_STATUSES, RECORDS_DIR
HISTORY_ROOT = RECORDS_DIR / "code_history"

LANGUAGE_EXTENSIONS = {"python": ".py", "dat": ".dat", "fish": ".fis"}
COMMENT_PREFIX = {".py": "#", ".dat": ";", ".fis": ";"}
MAX_CODE_BYTES = 1_000_000

_HEADER_KEYS = ("Session", "Version-Number", "Software", "Product-Version", "Label", "Saved-At")
_HEADER_RE = re.compile(
    r"^\s*[#;]\s*(Session|Version-Number|Software|Product-Version|Label|Saved-At)\s*:\s*(.+?)\s*$",
    flags=re.IGNORECASE,
)


def stable_entry_id(software: str, session: str, version_number: int) -> str:
    """Stable index id that survives mark_best file renames."""
    digest = hashlib.sha1(f"{software}|{session}".encode("utf-8")).hexdigest()[:10]
    return f"code-history:{digest}:v{version_number:03d}"


def parse_version_header(text: str) -> dict[str, Any]:
    """Parse the metadata comment block written by save_code_version."""
    found: dict[str, Any] = {}
    for line in text.splitlines()[:24]:
        match = _HEADER_RE.match(line)
        if not match:
            continue
        key = match.group(1).casefold().replace("-", "_")
        found[key] = match.group(2).strip()
    if "version_number" in found:
        try:
            found["version_number"] = int(found["version_number"])
        except (TypeError, ValueError):
            return {}
    else:
        return {}
    if "session" not in found:
        return {}
    return found


def _session_slug(session_id: str) -> str:
    if not session_id or ".." in session_id:
        raise ValueError("session_id must be a non-empty name without path traversal")
    from .index import _safe_slug

    slug = _safe_slug(session_id.replace(" ", "_"))
    if slug in {"", "experience", "error"}:
        raise ValueError("session_id resolves to a reserved name")
    return slug


def _session_dir(software: str, session_id: str) -> Any:
    return HISTORY_ROOT / software / _session_slug(session_id)


def _history_path(directory: Any) -> Any:
    return directory / "history.json"


def _load_history(directory: Any) -> dict[str, Any]:
    path = _history_path(directory)
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"unreadable history.json in {directory}: {exc}") from exc


def _normalize_version_field(product_version: str) -> str:
    from .errors import _validated_version

    return _validated_version(product_version)


def save_code_version(
    *,
    session_id: str,
    code: str,
    software: str = "unknown",
    product_version: str = "unknown",
    label: str | None = None,
    notes: str = "",
    evidence_status: str = "unknown",
    language: str = "python",
) -> dict[str, Any]:
    """Save one immutable code version inside a session and index it."""
    if evidence_status not in EVIDENCE_STATUSES:
        raise ValueError(f"evidence_status must be one of: {', '.join(EVIDENCE_STATUSES)}")
    if not code or not code.strip():
        raise ValueError("code must not be empty")
    if len(code.encode("utf-8")) > MAX_CODE_BYTES:
        raise ValueError("code exceeds the 1 MiB limit")
    extension = LANGUAGE_EXTENSIONS.get(language.strip().casefold())
    if extension is None:
        raise ValueError(f"language must be one of: {', '.join(LANGUAGE_EXTENSIONS)}")
    from .index import normalize_software

    software_value = (
        "unknown"
        if software.strip().casefold() in {"", "unknown", "none", "general"}
        else normalize_software(software, session_id, code)
    )
    version = _normalize_version_field(product_version)
    slug = _session_slug(session_id)
    directory = _session_dir(software_value, session_id)
    directory.mkdir(parents=True, exist_ok=True)
    history = _load_history(directory)
    if not history:
        history = {
            "session": slug,
            "software": software_value,
            "product_version": version,
            "created": datetime.now().astimezone().isoformat(timespec="seconds"),
            "best_version": None,
            "versions": [],
        }
    next_number = max((int(v.get("version") or 0) for v in history.get("versions", [])), default=0) + 1
    label_slug = ""
    if label and label.strip():
        from .index import _safe_slug

        label_slug = "_" + _safe_slug(label)
    filename = f"v{next_number:03d}{label_slug}{extension}"
    file_path = directory / filename
    prefix = COMMENT_PREFIX[extension]
    saved_at = datetime.now().astimezone().isoformat(timespec="seconds")
    header = "\n".join(
        (
            f"{prefix} itasca-personal code-version metadata",
            f"{prefix} Session: {slug}",
            f"{prefix} Version-Number: {next_number}",
            f"{prefix} Software: {software_value}",
            f"{prefix} Product-Version: {version}",
            f"{prefix} Label: {(label or '').strip()}",
            f"{prefix} Saved-At: {saved_at}",
            "",
        )
    )
    body = code if code.endswith("\n") else code + "\n"
    descriptor = os.open(file_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(header)
            handle.write(body)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        raise
    history["versions"].append(
        {
            "version": next_number,
            "file": filename,
            "label": (label or "").strip(),
            "notes": notes.strip(),
            "saved_at": saved_at,
            "evidence_status": evidence_status,
        }
    )
    history["updated"] = saved_at
    _write_history(directory, history)
    entry_id = _index_code_version(file_path)
    return {
        "session": slug,
        "software": software_value,
        "product_version": version,
        "version": next_number,
        "file": str(file_path),
        "entry_id": entry_id,
        "best_version": history.get("best_version"),
    }


def _write_history(directory: Any, history: dict[str, Any]) -> None:
    path = _history_path(directory)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(history, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    temporary.replace(path)


def _index_code_version(file_path: Any) -> str:
    """Add or refresh the unified-index entry for one code version file."""
    from .index import _entry_from_file, upsert_index_entry_fast

    entry = _entry_from_file(Path(file_path))
    upsert_index_entry_fast(entry, replace=True)
    return str(entry["id"])


def _find_session(session_id: str, software: str | None = None) -> tuple[Any, dict[str, Any]]:
    slug = _session_slug(session_id)
    candidates: list[Any] = []
    if software:
        from .index import normalize_software

        software_value = normalize_software(software, session_id, "")
        candidates.append(HISTORY_ROOT / software_value / slug)
    else:
        if not HISTORY_ROOT.exists():
            return None, {}
        for product_dir in sorted(HISTORY_ROOT.iterdir()):
            if product_dir.is_dir():
                candidates.append(product_dir / slug)
    for directory in candidates:
        if _history_path(directory).exists():
            return directory, _load_history(directory)
    return None, {}


def get_history(session_id: str, software: str | None = None) -> dict[str, Any]:
    """Return one session's history with file existence and best markers."""
    directory, history = _find_session(session_id, software)
    if directory is None:
        raise ValueError(f"unknown code-history session: {session_id}")
    versions = []
    for item in history.get("versions", []):
        path = directory / str(item.get("file") or "")
        versions.append(
            {
                **item,
                "exists": path.exists(),
                "is_best": int(history.get("best_version") or 0) == int(item.get("version") or -1),
            }
        )
    return {
        "session": history.get("session"),
        "software": history.get("software"),
        "product_version": history.get("product_version"),
        "created": history.get("created"),
        "updated": history.get("updated"),
        "best_version": history.get("best_version"),
        "versions": versions,
        "directory": str(directory),
    }


def list_sessions() -> list[dict[str, Any]]:
    """List all code-history sessions across products."""
    sessions: list[dict[str, Any]] = []
    if not HISTORY_ROOT.exists():
        return sessions
    for history_path in sorted(HISTORY_ROOT.glob("*/*/history.json")):
        try:
            history = json.loads(history_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        sessions.append(
            {
                "session": history.get("session"),
                "software": history.get("software"),
                "product_version": history.get("product_version"),
                "created": history.get("created"),
                "updated": history.get("updated"),
                "best_version": history.get("best_version"),
                "version_count": len(history.get("versions") or []),
                "directory": str(history_path.parent),
            }
        )
    return sessions


def mark_best(session_id: str, version: int, software: str | None = None) -> dict[str, Any]:
    """Mark one version as best, renaming files with the legacy _best suffix."""
    directory, history = _find_session(session_id, software)
    if directory is None:
        raise ValueError(f"unknown code-history session: {session_id}")
    versions = history.get("versions") or []
    target = next((item for item in versions if int(item.get("version") or -1) == int(version)), None)
    if target is None:
        available = [int(item.get("version") or 0) for item in versions]
        raise ValueError(f"version {version} not found; available: {available}")
    previous_best = history.get("best_version")
    if previous_best is not None and int(previous_best) != int(version):
        old = next((item for item in versions if int(item.get("version") or -1) == int(previous_best)), None)
        if old:
            old_path = directory / str(old.get("file") or "")
            if old_path.exists() and "_best" in old_path.stem:
                restored = old_path.with_name(old_path.name.replace("_best", ""))
                old_path.rename(restored)
                old["file"] = restored.name
    target_path = directory / str(target.get("file") or "")
    if not target_path.exists():
        raise ValueError(f"version file is missing: {target_path}")
    if "_best" not in target_path.stem:
        marked = target_path.with_name(f"{target_path.stem}_best{target_path.suffix}")
        target_path.rename(marked)
        target["file"] = marked.name
    history["best_version"] = int(version)
    history["updated"] = datetime.now().astimezone().isoformat(timespec="seconds")
    _write_history(directory, history)
    entry_id = stable_entry_id(
        str(history.get("software") or "unknown"),
        str(history.get("session") or ""),
        int(version),
    )
    _refresh_best_entry(directory, entry_id, str(target.get("file") or ""))
    return get_history(str(history.get("session") or session_id), str(history.get("software") or software))


def _refresh_best_entry(directory: Any, entry_id: str, new_file: str) -> None:
    from .index import (
        INDEX_SCHEMA_VERSION,
        _index_write_lock,
        _save_index_unlocked,
        load_index,
        normalize_existing_entries,
        now_iso,
    )

    from .index import INDEX_PATH as _IDX_PATH
    if (not _IDX_PATH.exists()) or _IDX_PATH.stat().st_size >= 50_000_000:
        return
    with _index_write_lock():
        document = load_index()
        existing = normalize_existing_entries(list(document.get("entries") or []))
        changed = False
        for item in existing:
            if str(item.get("id")) == entry_id:
                resolved = (Path(directory) / new_file).resolve()
                item["local_path"] = str(resolved)
                item["source_path"] = str(resolved)
                tags = list(item.get("tags") or [])
                if "best" not in tags:
                    tags.append("best")
                item["tags"] = tags
                changed = True
        if changed:
            document["schema_version"] = INDEX_SCHEMA_VERSION
            document["generated_at"] = now_iso()
            document["entries"] = existing
            _save_index_unlocked(document, backup=True, lightweight=True)


