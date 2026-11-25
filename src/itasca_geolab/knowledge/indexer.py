"""Searchable index for personal Itasca notes, cases, code, and evidence."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import uuid
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Sequence

from .. import bm25
from .. import dat_index as legacy_dat_index
from ..patterns import is_tool_probe
from ..code_history import parse_version_header, stable_entry_id
from ..config import (
    APPROVED_ROOTS,
    BASE_DIR,
    BINARY_METADATA_EXTENSIONS,
    DEFAULT_MAX_SEARCH_CHARS,
    DEFAULT_MAX_TEXT_BYTES,
    EXPERIENCE_LOG_PATH,
    IMAGE_EXTENSIONS,
    INDEX_PATH,
    KNOWLEDGE_DIR,
    RECORDS_DIR,
    SKIP_DIR_NAMES,
    SOFTWARE_ALIASES,
    TEXT_EXTENSIONS,
    EVIDENCE_STATUSES,
    path_in_approved_root,
    root_label,
    validate_read_path,
)
from ..version_profiles import (
    DEFAULT_VERSION_PREFERENCE,
    normalize_family_filter,
    normalize_version,
    version_family as classify_version_family,
    version_matches,
    version_preference_rank,
)


import sys as _sys


def _shim_var(name: str, local_val):
    mod = _sys.modules.get("itasca_geolab.index")
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    return local_val


def _call_shim(name: str, fallback, *args, **kwargs):
    mod = _sys.modules.get("itasca_geolab.index")
    fn = getattr(mod, name, None) if mod is not None else None
    if fn is not None and fn is not fallback:
        return fn(*args, **kwargs)
    return fallback(*args, **kwargs)

INDEX_SCHEMA_VERSION = "2.0"
BATCH_STATE_DIR = BASE_DIR / "batch-state"
INDEX_FILE_NAMES = {
    "unified_search_index.json",
    "knowledge_search_index.json",
    "retained_search_index.json",
}


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


_SOFTWARE_TOKENS = (
    ("pfc2d", "pfc2d"),
    ("pfc3d", "pfc3d"),
    ("flac3d", "flac3d"),
    ("flac2d", "flac2d"),
    ("3dec", "3dec"),
    ("udec", "udec"),
    ("pfc", "pfc"),
    ("flac", "flac3d"),
)


def _software_in_text(value: str | None) -> str | None:
    """Find a concrete product token, preferring specific names over PFC/FLAC."""
    if not value:
        return None
    haystack = value.casefold().replace("_", "").replace("-", "")
    if haystack in SOFTWARE_ALIASES:
        return SOFTWARE_ALIASES[haystack]
    for token, canonical in _SOFTWARE_TOKENS:
        if token in haystack:
            return canonical
    return None


def normalize_software(value: str | None, path: str = "", content: str = "") -> str:
    """Normalize a software label, preferring title/path over body text."""
    path_product = _software_in_text(path)
    if path_product:
        return path_product
    explicit_product = _software_in_text(value)
    if explicit_product:
        return explicit_product
    content_product = _software_in_text(content[:10000])
    return content_product or "unknown"


# `pfc` covers the whole family: someone asking for PFC does not want to repeat
# the query once per solver, and pfc/pfc2d/pfc3d are the same product line.
_SOFTWARE_FAMILIES = {
    "pfc": {"pfc", "pfc2d", "pfc3d"},
    "flac": {"flac3d", "flac2d"},
}


def _wanted_software_set(software) -> set[str] | None:
    """The set of software labels a query may match, or None for no filter.

    Accepts one label or several, because the two situations have different
    costs. A single label narrows the scan and is what a routine lookup should
    use; several labels exist for the coupled-reading case where a result is only
    meaningful across products (a FLAC3D model compared against a PFC3D one).
    Passing None still scans everything and is the slow path - measured on
    2026-11-09, an unfiltered query over 102468 entries took 27.6s against 0.63s
    for software='pfc'.

    Family labels expand here rather than at every call site, so 'pfc' means the
    same thing everywhere and a new family member only needs adding to the table.
    """
    if software is None:
        return None
    labels = [software] if isinstance(software, str) else list(software)
    wanted: set[str] = set()
    for label in labels:
        if not label:
            continue
        text = str(label).strip().casefold()
        # Check the family table before normalizing. normalize_software() maps
        # 'flac' to 'flac3d' because that is the right guess when labelling a
        # document, but as a QUERY 'flac' means the family - normalizing first
        # would silently drop flac2d from the result.
        if text in _SOFTWARE_FAMILIES:
            wanted |= _SOFTWARE_FAMILIES[text]
            continue
        normalized = normalize_software(text)
        # A label the classifier does not recognise must not collapse to
        # 'unknown': that would silently turn a typo into a scan of every
        # unclassified entry (9116 of them) instead of returning nothing.
        if normalized == 'unknown' and text != 'unknown':
            wanted.add(text)
            continue
        wanted.add(normalized)
    return wanted or None


def infer_version(content: str, path: str = "") -> str:
    """Extract a useful Itasca version, otherwise return ``unknown``."""
    haystack = path + "\n" + content[:20000]
    product_version = re.search(
        r"\b(?:itascasoftware|itasca|flac3d|flac2d|pfc2d|pfc3d|pfc|3dec|udec)"
        r"[-_ ]?([5-9](?:\.\d+){1,2})\b",
        haystack,
        flags=re.IGNORECASE,
    )
    if product_version:
        candidate = product_version.group(1)
        return _canonical_version(candidate) if _version_is_plausible(candidate) else "unknown"
    version_keyword = re.search(
        r"\b(?:version|ver\.?|版本)\s*[:=]?\s*([5-9](?:\.\d+){1,2})\b",
        haystack,
        flags=re.IGNORECASE,
    )
    if version_keyword:
        candidate = version_keyword.group(1)
        return _canonical_version(candidate) if _version_is_plausible(candidate) else "unknown"
    product_major = re.search(
        r"\b(?:itasca|flac3d|pfc2d|pfc3d|pfc|3dec|udec)[-_ ]?([5-9])(?![0-9.])",
        haystack,
        flags=re.IGNORECASE,
    )
    if product_major:
        return f"{product_major.group(1)}.0"
    install_suffix = re.search(
        r"\b(?:itascasoftware|flac3d|pfc2d|pfc3d|pfc|3dec|udec)[-_ ]?(\d{3})\b",
        haystack,
        flags=re.IGNORECASE,
    )
    if install_suffix:
        return _compact_install_version(install_suffix.group(1))
    return "unknown"


def _compact_install_version(value: str) -> str:
    """Convert install suffixes such as 520/600/900 to 5.2/6.0/9.0."""
    if len(value) != 3 or not value.isdigit():
        return value
    major = value[:-2]
    minor = value[-2:]
    if minor.endswith("0"):
        minor = minor[:-1]
    return f"{major}.{minor or '0'}"


def _canonical_version(value: str) -> str:
    """Collapse legacy display forms such as 5.00/6.00 to 5.0/6.0."""
    parts = value.split(".")
    if len(parts) < 2 or not all(part.isdigit() for part in parts):
        return value
    if all(int(part) == 0 for part in parts[1:]):
        return f"{parts[0]}.0"
    return value


def _version_is_plausible(value: str) -> bool:
    """Reject common numeric false positives such as gravity 9.81."""
    match = re.fullmatch(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?", value.strip())
    if not match:
        return False
    major = int(match.group(1))
    minor = int(match.group(2) or 0)
    if major < 5 or major > 9:
        return False
    if major == 5:
        return minor <= 30
    if major == 9:
        # The unified catalog documents 9.0/9.1; 9.7/9.8 in legacy material
        # are gravity constants or unverified mentions, not official versions.
        return minor <= 1
    return minor <= 20


def _decode_bytes(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def read_text(path: Path, max_bytes: int = DEFAULT_MAX_TEXT_BYTES) -> str:
    """Read text with Windows/Chinese encoding fallbacks."""
    with path.open("rb") as handle:
        raw = handle.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raw = raw[:max_bytes]
        text = _decode_bytes(raw)
        return text + "\n... (source read truncated at the configured byte limit)"
    return _decode_bytes(raw)


def _frontmatter(text: str) -> dict[str, Any]:
    if not text.startswith("---"):
        return {}
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    end = None
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            end = index
            break
    if end is None:
        return {}
    data: dict[str, Any] = {}
    for line in lines[1:end]:
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip().strip("\"'")
        if value.startswith("[") and value.endswith("]"):
            data[key] = [item.strip().strip("\"'") for item in value[1:-1].split(",") if item.strip()]
        else:
            data[key] = value
    return data


def _title_from(text: str, path: Path) -> str:
    meta = _frontmatter(text)
    if isinstance(meta.get("title"), str) and meta["title"].strip():
        return meta["title"].strip()
    for line in text.splitlines()[:80]:
        match = re.match(r"^\s*#\s+(.+?)\s*$", line)
        if match:
            return match.group(1).strip()
    return path.stem


def _evidence_status(path: Path, text: str, existing_kind: str | None = None) -> str:
    lower_path = path.as_posix().casefold()
    lower_name = path.name.casefold()
    suffix = path.suffix.casefold()
    if existing_kind == "history":
        return "runtime_evidence"
    if existing_kind in {"pattern", "case"}:
        return "legacy_pattern"
    evidence_names = (
        "run_log",
        "receipt",
        "verification",
        "resume_progress",
        "full_task_",
        "all_project_reopen_verification",
    )
    if suffix in {".log"} or any(name in lower_name for name in evidence_names):
        return "runtime_evidence"
    if "/results/" in lower_path and any(
        marker in text.casefold()
        for marker in ("task_id", "no_solve", "completed", "failed", "passed", "pid")
    ):
        return "runtime_evidence"
    if suffix in {".py", ".ps1", ".dat", ".fis", ".prj", ".p2fis", ".p3fis"}:
        return "source_code"
    if suffix in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}:
        return "unknown"
    if suffix == ".md":
        return "tutorial_claim"
    return "unknown"


def _kind_for(path: Path, text: str, existing_kind: str | None = None) -> str:
    if existing_kind:
        return existing_kind
    suffix = path.suffix.casefold()
    lower_name = path.name.casefold()
    if suffix in IMAGE_EXTENSIONS:
        return "asset"
    if suffix in {".log"} or any(
        name in lower_name
        for name in (
            "run_log",
            "receipt",
            "verification",
            "resume_progress",
            "full_task_",
        )
    ):
        return "runtime-evidence"
    if suffix in {".py", ".ps1", ".psm1", ".bat", ".cmd", ".dat", ".fis", ".p2fis", ".p3fis", ".p2dat", ".p3dat"}:
        return "source-code"
    if suffix == ".md":
        return "tutorial" if "learning" in path.as_posix().casefold() or "itasca" in path.as_posix().casefold() else "note"
    if suffix in {".csv", ".json", ".txt"}:
        return "data"
    return "asset"


def _entry_id(root_label_value: str, relative: str) -> str:
    digest = hashlib.sha1(relative.encode("utf-8")).hexdigest()[:12]
    return f"personal:{root_label_value}:{digest}"


def _relative_for(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _has_skipped_part(path: Path) -> bool:
    return any(part.casefold() in SKIP_DIR_NAMES for part in path.parts)


def _iter_files(root: Path) -> Iterable[Path]:
    if not root.exists():
        return
    for current, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if name.casefold() not in SKIP_DIR_NAMES]
        current_path = Path(current)
        if _has_skipped_part(current_path):
            continue
        for filename in filenames:
            path = current_path / filename
            if _has_skipped_part(path):
                continue
            if path.suffix.casefold() == ".pyc":
                continue
            if path.name in INDEX_FILE_NAMES:
                continue
            yield path


def _is_pattern_manifest(path: Path) -> bool:
    normalized = path.as_posix().casefold()
    return (
        normalized.endswith("/manifest.json")
        and "/knowledge/records/patterns/" in normalized
    )


def _entry_from_file(path: Path, *, existing_kind: str | None = None, existing: dict[str, Any] | None = None) -> dict[str, Any]:
    suffix = path.suffix.casefold()
    size = path.stat().st_size
    text = ""
    is_text = suffix in TEXT_EXTENSIONS and size <= DEFAULT_MAX_TEXT_BYTES
    if is_text:
        text = read_text(path)
    title = _title_from(text, path) if text else path.stem
    meta = _frontmatter(text) if text else {}
    tags = meta.get("tags") if isinstance(meta.get("tags"), list) else []
    declared_software = str(meta.get("software") or meta.get("product") or "").strip()
    if declared_software.casefold() in {"", "unknown", "none", "general"}:
        product = "unknown" if declared_software else normalize_software("", f"{title}\n{path}", text)
    else:
        product = _software_in_text(declared_software) or normalize_software(declared_software, f"{title}\n{path}", text)
    declared_version = str(meta.get("version") or "").strip()
    if declared_version and declared_version.casefold() not in {"none", "unknown"}:
        version = declared_version
        version_source = "metadata"
        version_confidence = "high"
    else:
        version = infer_version(text, str(path))
        if version == "unknown":
            version_source = "unknown"
            version_confidence = "none"
        elif infer_version("", str(path)) == version:
            version_source = "path_name"
            version_confidence = "medium"
        else:
            version_source = "content_mention"
            version_confidence = "low"
    kind = _kind_for(path, text, existing_kind)
    normalized_path_text = path.as_posix().casefold()
    is_experience_record = "/knowledge/records/experiences/" in normalized_path_text
    is_error_record = "/knowledge/records/errors/" in normalized_path_text and suffix == ".md"
    is_code_version = (
        "/knowledge/records/code_history/" in normalized_path_text
        and suffix in {".py", ".dat", ".fis"}
    )
    is_sim_pattern = (
        "/knowledge/records/patterns/" in normalized_path_text and suffix == ".md"
    )
    pattern_product = path.parent.name.casefold() if is_sim_pattern else ""
    if pattern_product == "patterns":
        pattern_product = ""
    code_header = parse_version_header(text) if is_code_version else {}
    if is_experience_record:
        kind = "experience"
    if is_error_record:
        kind = "error"
    if is_code_version and code_header:
        kind = "code-version"
    if is_sim_pattern:
        kind = "pattern"
    declared_evidence = str(meta.get("evidence_status") or "").strip()
    evidence = _evidence_status(path, text, existing_kind)
    if declared_evidence in EVIDENCE_STATUSES:
        evidence = declared_evidence
    elif existing and existing.get("evidence_status") in EVIDENCE_STATUSES:
        evidence = str(existing["evidence_status"])
    search_text = "\n".join((title, path.as_posix(), text[:DEFAULT_MAX_SEARCH_CHARS]))
    label = root_label(path)
    matching_root = next(
        (
            root
            for root in APPROVED_ROOTS
            if path_in_approved_root(root)
            and str(path).casefold().startswith(str(root).casefold())
        ),
        path.parent,
    )
    entry: dict[str, Any] = {
        "id": str(meta.get("id") or "").strip()
        or (existing or {}).get("id")
        or _entry_id(label, _relative_for(matching_root, path)),
        "kind": kind,
        "product": product,
        "software": product,
        "version": version,
        "version_source": version_source,
        "version_confidence": version_confidence,
        "evidence_status": evidence,
        "title": title,
        "tags": tags or [kind, product, path.suffix.lstrip(".")],
        "source": (existing or {}).get("source") or str(path),
        "local_path": str(path),
        "source_path": str(path),
        "collection": "experience-records" if is_experience_record else label,
        "size_bytes": size,
        "modified_at": datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="seconds"),
        "line_basis": "source_file" if is_text else "binary_metadata",
        "is_text": is_text,
        "search_text": search_text,
    }
    if declared_software:
        entry["software_explicit"] = True
    if is_experience_record:
        entry["tags"] = list(tags or []) + ["experience", product]
    if is_error_record:
        entry["collection"] = "error-records"
        entry["tags"] = list(entry["tags"] or []) + ["error-record"]
    if is_code_version and code_header:
        header_software = str(code_header.get("software") or "").strip() or product
        header_number = code_header.get("version_number") or 0
        if header_number:
            entry["id"] = stable_entry_id(
                header_software, str(code_header.get("session")), int(header_number)
            )
        entry["kind"] = "code-version"
        entry["collection"] = "code-history"
        entry["software"] = header_software
        entry["product"] = header_software
        entry["software_explicit"] = True
        header_version = str(code_header.get("product_version") or "").strip()
        if header_version and header_version.casefold() not in {"unknown", "none"}:
            entry["version"] = header_version
            entry["version_source"] = "metadata"
            entry["version_confidence"] = "high"
        entry["tags"] = list(entry["tags"] or []) + [
            "code-version",
            str(code_header.get("session")),
        ]
        entry["code_session"] = str(code_header.get("session"))
        entry["code_version_number"] = header_number
    if is_sim_pattern:
        # A refresh must keep the identity already registered for this file.
        # A pattern bound through a manifest (``pattern:...``) and the working
        # sim-pattern view can share one path; deriving a new sim-pattern ID
        # would collide with the sibling row instead of refreshing this one.
        entry["id"] = (
            str(meta.get("id") or "").strip()
            or str((existing or {}).get("id") or "").strip()
            or f"sim-pattern:{pattern_product}:{path.stem}"
        )
        entry["kind"] = "pattern"
        entry["collection"] = str((existing or {}).get("collection") or "sim-patterns")
        if pattern_product:
            entry["software"] = pattern_product
            entry["product"] = pattern_product
            entry["software_explicit"] = True
        if (
            declared_evidence not in EVIDENCE_STATUSES
            and str((existing or {}).get("evidence_status") or "") not in EVIDENCE_STATUSES
        ):
            entry["evidence_status"] = "legacy_pattern"
        entry["tags"] = [
            tag
            for tag in (
                list(entry.get("tags") or [])
                + ["sim-pattern", str(meta.get("type") or ""), pattern_product]
            )
            if tag
        ]
    if suffix in IMAGE_EXTENSIONS or suffix in BINARY_METADATA_EXTENSIONS and not is_text:
        entry["binary"] = True
    return entry


def _load_document(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, list):
        return {"entries": raw}
    return {"entries": []}


_INDEX_CACHE: dict[str, Any] = {"stamp": None, "document": None}

# Pickled copy of the parsed document, alongside the JSON.
#
# Measured on this machine (91,462 entries, 1.1 GB JSON):
#   json.load 6.0 s -> 1.24 s from pickle, and the dict comes back 977 MB on
#   disk instead of 1.1 GB of text. The BM25 sidecar removes the build cost;
#   this removes the parse cost.
# Same invalidation rule as the in-memory cache: the file signature IS the key,
# so a reindex invalidates both without an explicit call.
DOCUMENT_SIDECAR_SUFFIX = ".document.pickle"
DOCUMENT_SIDECAR_VERSION = 2


def _document_sidecar_path() -> Path:
    idx_path = _shim_var("INDEX_PATH", INDEX_PATH)
    return idx_path.with_name(idx_path.name + DOCUMENT_SIDECAR_SUFFIX)


def _load_document_sidecar(stamp: tuple) -> dict[str, Any] | None:
    """Return the pickled document if it matches ``stamp``, else None.

    Any problem (missing, truncated, older version, foreign signature) means
    'parse the JSON instead', never an error: this is an optimisation.
    """
    import pickle

    path = _document_sidecar_path()
    try:
        if not path.is_file():
            return None
        with path.open("rb") as handle:
            payload = pickle.load(handle)
    except Exception:
        return None
    if not isinstance(payload, dict) or payload.get("version") != DOCUMENT_SIDECAR_VERSION:
        return None
    if tuple(payload.get("source_stamp") or ()) != tuple(stamp):
        return None
    document = payload.get("document")
    return document if isinstance(document, dict) else None


def _write_document_sidecar(stamp: tuple, document: dict[str, Any]) -> None:
    """Persist the parsed document; failure is non-fatal."""
    import os
    import pickle

    path = _document_sidecar_path()
    temp = path.with_name(path.name + f".{os.getpid()}.tmp")
    try:
        with temp.open("wb") as handle:
            pickle.dump({"version": DOCUMENT_SIDECAR_VERSION, "source_stamp": stamp,
                         "document": document}, handle, protocol=5)
        os.replace(temp, path)
    except Exception:
        try:
            temp.unlink()
        except Exception:
            pass


def load_index() -> dict[str, Any]:
    """Load the unified index, reusing the parsed document while it is unchanged.

    Order: process cache -> pickle sidecar -> JSON parse (then write the
    sidecar). The index file is on the order of a gigabyte, so re-parsing it on
    every query costs seconds; the cache key is (size, mtime_ns) for the
    in-memory copy and the full file signature for the on-disk one, so a reindex
    invalidates both without an explicit call. The returned document is shared,
    so callers must treat it as read-only.
    """
    idx_path = _shim_var("INDEX_PATH", INDEX_PATH)
    if not idx_path.exists():
        return {
            "schema_version": INDEX_SCHEMA_VERSION,
            "generated_at": now_iso(),
            "collections": {},
            "entries": [],
        }
    stat = idx_path.stat()
    stamp = (stat.st_size, stat.st_mtime_ns)
    if _INDEX_CACHE.get("path") == str(idx_path) and _INDEX_CACHE["stamp"] == stamp and _INDEX_CACHE["document"] is not None:
        return _INDEX_CACHE["document"]
    signature = (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)
    document = _load_document_sidecar(signature)
    if document is None:
        with idx_path.open("r", encoding="utf-8") as handle:
            document = _load_document(json.load(handle))
        try:
            _call_shim("_write_document_sidecar", _write_document_sidecar, signature, document)
        except Exception:
            pass
    document.setdefault("entries", [])
    _INDEX_CACHE["path"] = str(idx_path)
    _INDEX_CACHE["stamp"] = stamp
    _INDEX_CACHE["document"] = document
    return document


def _map_legacy_path(raw_path: str) -> str:
    if not raw_path:
        return raw_path
    path = Path(raw_path)
    old = Path(r"D:\CodexSidecars\itasca-mcp-local")
    new = BASE_DIR
    try:
        relative = path.relative_to(old)
        return str(new / relative)
    except ValueError:
        return raw_path


def normalize_existing_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Preserve entries while correcting the old sidecar root and adding fields."""
    result: list[dict[str, Any]] = []
    for original in entries:
        entry = dict(original)
        if str(entry.get("collection") or "").startswith("source-catalog:") and entry.get("source_read_mode"):
            # Registered sources are refreshed through reviewed batches.
            # Generic legacy inference must not promote directory hints or
            # replace provenance-bound reading with a scanned-file record.
            result.append(entry)
            continue
        local_path = _map_legacy_path(str(entry.get("local_path") or entry.get("source_path") or ""))
        entry["local_path"] = local_path
        entry["source_path"] = local_path
        stored_software = str(entry.get("product") or entry.get("software") or "")
        if entry.get("software_explicit") or entry.get("collection") == "experience-records":
            product = _software_in_text(stored_software) or "unknown"
            entry["software_explicit"] = True
        else:
            product = normalize_software(
                stored_software,
                f"{entry.get('title') or ''}\n{local_path}",
                str(entry.get("search_text") or ""),
            )
        entry["product"] = product
        entry["software"] = product
        stored_version = str(entry.get("version") or "unknown")
        has_valid_index_version = (
            stored_version != "unknown" and _version_is_plausible(stored_version)
        )
        if stored_version != "unknown" and not has_valid_index_version:
            entry["version_rejected"] = "implausible_legacy_version"
        if has_valid_index_version:
            normalized_version = _canonical_version(stored_version)
            inferred_source = "legacy_index"
            inferred_confidence = "low"
        else:
            path_version = infer_version("", local_path)
            content_version = infer_version(str(entry.get("search_text") or ""), "")
            if path_version != "unknown":
                normalized_version = path_version
                inferred_source = "path_name"
                inferred_confidence = "medium"
            elif content_version != "unknown":
                normalized_version = content_version
                inferred_source = "content_mention"
                inferred_confidence = "low"
            else:
                normalized_version = "unknown"
                inferred_source = "unknown"
                inferred_confidence = "none"
        entry["version"] = normalized_version
        if not entry.get("version_source"):
            entry["version_source"] = inferred_source
            entry["version_confidence"] = inferred_confidence
        if entry.get("evidence_status") not in EVIDENCE_STATUSES:
            kind = str(entry.get("kind") or "")
            if kind == "history":
                entry["evidence_status"] = "runtime_evidence"
            elif kind in {"pattern", "case"}:
                entry["evidence_status"] = "legacy_pattern"
            elif Path(local_path).suffix.casefold() in {".py", ".ps1", ".bat", ".cmd", ".dat", ".fis"}:
                entry["evidence_status"] = "source_code"
            else:
                entry["evidence_status"] = "unknown"
        entry.setdefault("collection", "legacy-knowledge")
        entry.setdefault("line_basis", "indexed_search_text")
        result.append(entry)
    return result


def _existing_by_path(entries: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Map one normalized path to every identity registered against it.

    A path can legitimately carry several responsibilities (manifest-bound
    pattern, sim-pattern working view, one or more provenance-bound sources).
    A single value would silently hide every entry except the last one.
    """
    mapping: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        keys: set[str] = set()
        for key in ("local_path", "source_path"):
            raw = entry.get(key)
            if raw:
                keys.add(os.path.normcase(os.path.realpath(str(raw))))
        for normalized in keys:
            mapping.setdefault(normalized, []).append(entry)
    return mapping


_REFRESH_CONTENT_FIELDS = (
    "title",
    "size_bytes",
    "modified_at",
    "line_basis",
    "is_text",
    "search_text",
    "version",
    "version_source",
    "version_confidence",
)


def _is_snapshot_entry(entry: dict[str, Any]) -> bool:
    """Registered sources are provenance snapshots, not files to re-read."""
    return (
        str(entry.get("collection") or "").startswith("source-catalog:")
        and bool(entry.get("source_read_mode"))
    )


def _refresh_entry_content(
    existing: dict[str, Any], path: Path, *, full: bool
) -> dict[str, Any]:
    """Refresh one registered identity without changing its responsibility.

    ``full`` keeps the historical single-identity refresh behavior. Shared
    paths use content-only refresh so an ID, collection, kind, evidence level,
    manifest binding or provenance patch is never rewritten by a file walk.
    ``modified_at`` is preserved when the indexed content did not change, so a
    touch-only mtime update does not create a business diff.
    """
    fresh = _entry_from_file(
        path,
        existing_kind=str(existing.get("kind") or "") or None,
        existing=existing,
    )
    merged = dict(existing)
    if full:
        merged.update(fresh)
    else:
        for field in _REFRESH_CONTENT_FIELDS:
            if field in fresh:
                merged[field] = fresh[field]
        if "binary" in fresh:
            merged["binary"] = fresh["binary"]
        elif "binary" in merged:
            merged.pop("binary")
    if (
        merged.get("size_bytes") == existing.get("size_bytes")
        and merged.get("search_text") == existing.get("search_text")
    ):
        merged["modified_at"] = existing.get("modified_at", merged.get("modified_at"))
    return merged


def _legacy_pattern_counterpart(path: Path) -> Path | None:
    """Return the records/patterns twin of an old knowledge/patterns file."""
    try:
        relative = path.resolve().relative_to(KNOWLEDGE_DIR.resolve())
    except (OSError, ValueError):
        return None
    parts = relative.parts
    if len(parts) < 3 or parts[0].casefold() != "patterns":
        return None
    return RECORDS_DIR.joinpath("patterns", *parts[1:])


def build_index(*, include_udec: bool = True) -> tuple[dict[str, Any], int, int, int, int]:
    """Rebuild the unified index from preserved entries plus fixed roots."""
    document = load_index()
    preserved_batch_state = {key: document[key] for key in
                             ("_batch_revision", "_batch_record_revisions") if key in document}
    raw_entries = list(document.get("entries") or [])
    raw_version_by_id: dict[str, str] = {}
    for raw_entry in raw_entries:
        raw_id = str(raw_entry.get("id") or "")
        if raw_id:
            raw_version_by_id[raw_id] = str(raw_entry.get("version") or "unknown")
    entries = normalize_existing_entries(raw_entries)
    seen = _existing_by_path(entries)
    added = 0
    skipped = 0
    refreshed = 0
    for root in APPROVED_ROOTS:
        for path in _iter_files(root):
            try:
                resolved = path.resolve()
            except OSError:
                skipped += 1
                continue
            if not path_in_approved_root(resolved):
                skipped += 1
                continue
            if legacy_dat_index.is_copied_index_file(resolved):
                skipped += 1
                continue
            if _is_pattern_manifest(resolved):
                skipped += 1
                continue
            key = os.path.normcase(os.path.realpath(str(resolved)))
            targets = seen.get(key)
            if targets:
                single = len(targets) == 1
                for existing_entry in targets:
                    # Container sub-records (case_index) and rebuilt legacy
                    # entries are not independent files; refreshing them from
                    # the container bytes would flatten every sibling to one
                    # record. Registered sources are snapshots, not re-reads.
                    if (
                        _is_snapshot_entry(existing_entry)
                        or str(existing_entry.get("collection") or "") == "legacy-dat-index"
                        or existing_entry.get("case_index") is not None
                    ):
                        skipped += 1
                        continue
                    # Existing files must be refreshed so corrected version and
                    # evidence inference is not frozen in an older index schema.
                    try:
                        merged = _refresh_entry_content(existing_entry, resolved, full=single)
                    except (OSError, UnicodeError, ValueError):
                        skipped += 1
                        continue
                    if merged != existing_entry:
                        existing_entry.clear()
                        existing_entry.update(merged)
                    refreshed += 1
                continue
            counterpart = _legacy_pattern_counterpart(resolved)
            if counterpart is not None and counterpart.exists():
                # Old knowledge/patterns layout next to the migrated
                # records/patterns file: keep the original file, do not index
                # a fifth near-duplicate row for the same content.
                skipped += 1
                continue
            if path.suffix.casefold() not in TEXT_EXTENSIONS | BINARY_METADATA_EXTENSIONS:
                skipped += 1
                continue
            try:
                entry = _entry_from_file(resolved)
            except (OSError, UnicodeError, ValueError):
                skipped += 1
                continue
            if not include_udec and entry.get("software") == "udec":
                skipped += 1
                continue
            # Keep IDs stable if a previous entry with the same source exists.
            entries.append(entry)
            seen[key] = [entry]
            added += 1
    dat_entries = legacy_dat_index.build_entries()
    existing_dat_ids = {
        str(existing_entry.get("id"))
        for existing_entry in entries
        if str(existing_entry.get("collection")) == "legacy-dat-index"
    }
    existing_dat_relations = {str(e.get("id")): e for e in entries
                              if str(e.get("collection")) == "legacy-dat-index"}
    entries = [
        existing_entry
        for existing_entry in entries
        if str(existing_entry.get("collection")) != "legacy-dat-index"
    ]
    for dat_entry in dat_entries:
        previous = existing_dat_relations.get(str(dat_entry.get("id")), {})
        relations = {k: v for k, v in previous.items() if k.startswith("d01_")}
        if relations:
            old_source = str((previous.get("legacy_case") or {}).get("install_path") or "")
            new_source = str((dat_entry.get("legacy_case") or {}).get("install_path") or "")
            dat_entry.update(relations)
            if os.path.normcase(os.path.normpath(old_source)) != os.path.normcase(os.path.normpath(new_source)):
                dat_entry["d01_relation_status"] = "source_path_changed_requires_review"
        if str(dat_entry.get("id")) in existing_dat_ids:
            refreshed += 1
        else:
            added += 1
        entries.append(dat_entry)
    version_changed = 0
    for entry in entries:
        previous_version = raw_version_by_id.get(str(entry.get("id") or ""))
        if previous_version is not None and previous_version != str(
            entry.get("version") or "unknown"
        ):
            version_changed += 1
    reassigned, samples = _dedupe_entry_ids(entries)
    if reassigned:
        print(
            f"[reindex] reassigned {reassigned} duplicate entry id(s); first holder kept the id",
            file=sys.stderr,
            flush=True,
        )
        for old_id, new_id, location in samples:
            print(f"  {old_id} -> {new_id}  ({location})", file=sys.stderr, flush=True)
        if reassigned > len(samples):
            print(f"  ... and {reassigned - len(samples)} more", file=sys.stderr, flush=True)
    counts = Counter(str(entry.get("collection") or "unknown") for entry in entries)
    document = {
        **preserved_batch_state,
        "schema_version": INDEX_SCHEMA_VERSION,
        "generated_at": now_iso(),
        "collections": dict(counts),
        "roots": [str(root) for root in APPROVED_ROOTS],
        "legacy_dat_index": legacy_dat_index.copy_status(),
        "entries": entries,
    }
    return document, added, skipped, refreshed, version_changed, reassigned


def _path_entry_id(raw_path: str) -> str:
    """Derive the path-based identity a file would get on its own.

    Used only to recover from an ID collision: the first owner of an ID keeps
    it, everyone else is re-identified from its own root label and relative
    path, which is exactly what ``_entry_from_file`` computes for that file.
    """
    if not raw_path:
        return ""
    try:
        path = Path(raw_path)
    except (OSError, ValueError):
        return ""
    matching_root = next(
        (
            root
            for root in APPROVED_ROOTS
            if path_in_approved_root(root)
            and str(path).casefold().startswith(str(root).casefold())
        ),
        path.parent,
    )
    return _entry_id(root_label(path), _relative_for(matching_root, path))


def _dedupe_entry_ids(entries: list[dict[str, Any]]) -> tuple[int, list[tuple[str, str, str]]]:
    """Reassign colliding entry IDs so every record keeps a unique identity.

    Copies migrated between approved roots inherit the ID computed under the
    old root; scanning the new root recomputes the same ID from the path, so
    the two records collide. ``_save_index_unlocked`` refuses such a document,
    which made ``reindex`` fail outright instead of repairing the index.

    Rules: the first record keeps its ID, a later duplicate is re-identified
    from its own path, and a candidate that is still taken gets a ``-2`` /
    ``-3`` suffix. No record is dropped, the order is untouched, and every
    reassignment is reported (count plus samples) instead of happening silently.

    Returns ``(reassigned_count, samples)``, each sample being
    ``(old_id, new_id, local_path)``.
    """
    used: set[str] = set()
    reassigned = 0
    samples: list[tuple[str, str, str]] = []
    for entry in entries:
        original = str(entry.get("id") or "")
        if original and original not in used:
            used.add(original)
            continue
        location = str(entry.get("local_path") or entry.get("source_path") or "")
        candidate = _path_entry_id(location) or original or "personal:unidentified"
        unique = candidate
        suffix = 1
        while unique in used:
            suffix += 1
            unique = f"{candidate}-{suffix}"
        entry["id"] = unique
        used.add(unique)
        reassigned += 1
        if len(samples) < 5:
            samples.append((original, unique, location))
    return reassigned, samples


BACKUP_KEEP = 3
BACKUP_MIN_INTERVAL_S = 3600


def _prune_backups(*, lightweight: bool = False) -> None:
    """Keep the newest BACKUP_KEEP *full* index backups.

    Backups accumulated without a limit: 26 copies of a 1.2 GB index, 30 GB in
    all, because every ordinary write copied the whole file. Only reindex needs
    that guarantee - it rewrites the index from source, so a bad rebuild is the
    one failure a backup exists to undo. Ordinary writers only add records and
    take a hard link instead, which costs no space and so is not worth pruning
    against the full set: a light prune would delete the copies that matter.
    """
    root = _shim_var("BASE_DIR", BASE_DIR) / "backups"
    keep_n = int(_shim_var("BACKUP_KEEP", BACKUP_KEEP))
    idx_path = _shim_var("INDEX_PATH", INDEX_PATH)
    if not root.is_dir():
        return
    entries = sorted((path for path in root.iterdir() if path.is_dir()), reverse=True)
    if not lightweight:
        for stale in entries[keep_n:]:
            shutil.rmtree(stale, ignore_errors=True)
        return
    # Lightweight pass: reap earlier hard-linked snapshots only, leaving the
    # full copies alone. Hard links are identified by link count > 1.
    linked = []
    for path in entries:
        target = path / idx_path.name
        try:
            if target.exists() and os.stat(target).st_nlink > 1:
                linked.append(path)
        except OSError:
            continue
    for stale in linked[keep_n:]:
        shutil.rmtree(stale, ignore_errors=True)


def _backup_index(*, lightweight: bool = False) -> Path | None:
    """Snapshot the index before a write, or None when there is nothing to copy.

    ``lightweight`` uses a same-volume hard link instead of a full copy. The
    index is replaced atomically (``os.replace``) and never edited in place, so
    the linked inode stays a complete, unmodified snapshot while costing no
    extra space. A cross-volume link fails and falls back to a copy.

    Ordinary record writers use the lightweight form; a full reindex keeps the
    copy, because it is the operation whose failure a backup must undo.
    """
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    base_dir = _shim_var("BASE_DIR", BASE_DIR)
    idx_path = _shim_var("INDEX_PATH", INDEX_PATH)
    backup_root = base_dir / "backups" / f"reindex_{stamp}"
    if not idx_path.exists():
        # The index being absent is not a backup situation. Creating an empty
        # directory anyway made callers believe a snapshot existed.
        return None
    backup_root.mkdir(parents=True, exist_ok=False)
    target = backup_root / idx_path.name
    if lightweight:
        try:
            os.link(idx_path, target)
        except OSError:
            shutil.copy2(idx_path, target)
    else:
        shutil.copy2(idx_path, target)
    _prune_backups(lightweight=lightweight)
    return backup_root


@contextmanager
def _index_write_lock():
    """Serialize read-modify-write cycles across the four MCP processes."""
    kdir = _shim_var('INDEX_PATH', INDEX_PATH).parent
    kdir.mkdir(parents=True, exist_ok=True)
    lock_path = kdir / ".index.lock"
    descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if os.fstat(descriptor).st_size == 0:
            os.write(descriptor, b"\0")
        os.lseek(descriptor, 0, os.SEEK_SET)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(descriptor, msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(descriptor, fcntl.LOCK_EX)
        try:
            # Recovery runs under the same lock used by all existing index
            # writers. No journal directory means a read-only no-op.
            from ..batch_store import recover_pending_locked
            recovered = recover_pending_locked(INDEX_PATH, BATCH_STATE_DIR)
            if recovered:
                bm25.invalidate()
            yield
        finally:
            os.lseek(descriptor, 0, os.SEEK_SET)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def _save_index_unlocked(
    document: dict[str, Any], *, backup: bool = True, lightweight: bool = False
) -> Path | None:
    # All updated ordinary writers participate in optimistic generation checks
    # and per-record revisions, including a later write back to the same value.
    current = load_index()
    revision = current.get("_batch_revision", 0)
    expected = document.get("_batch_revision", 0)
    if type(revision) is not int or revision < 0 or type(expected) is not int or expected != revision:
        raise ValueError("Index generation changed since load; re-read before saving")
    def records(doc):
        rows = doc.get("entries", [])
        result = {r["id"]: r for r in rows if isinstance(r, dict) and isinstance(r.get("id"), str)}
        if len(result) != len(rows):
            raise ValueError("Index has invalid or duplicate entry IDs")
        return result
    old, new = records(current), records(document)
    changed = {key for key in old.keys() | new.keys() if old.get(key) != new.get(key)}
    record_revisions = dict(current.get("_batch_record_revisions") or {})
    record_revisions.update({key: revision + 1 for key in changed})
    document = {**document, "_batch_revision": revision + 1,
                "_batch_record_revisions": record_revisions,
                "collections": dict(Counter(str(r.get("collection") or "unknown") for r in new.values()))}
    idx_path = _shim_var('INDEX_PATH', INDEX_PATH)
    backup_path = _backup_index(lightweight=lightweight) if backup else None
    atomic_write_json(idx_path, document)
    return backup_path


def save_index(document: dict[str, Any], *, backup: bool = True) -> Path | None:
    with _index_write_lock():
        backup_path = _save_index_unlocked(document, backup=backup)
    bm25.invalidate()
    return backup_path


def reindex(*, include_udec: bool = True, dry_run: bool = False) -> dict[str, Any]:
    with _index_write_lock():
        document, added, skipped, refreshed, version_changed, reassigned = build_index(
            include_udec=include_udec
        )
        backup_path = None
        parity_bricks_synced = 0
        if not dry_run:
            backup_path = _save_index_unlocked(document, backup=True)
            bm25.invalidate()
            try:
                from ..bricks.fts_adapter import sync_parity_bricks_to_fts
                from .fts_store import resolve_fts_db_path as _resolve_fts
                idx_path = _shim_var("INDEX_PATH", INDEX_PATH)
                parity_bricks_synced = sync_parity_bricks_to_fts(db_path=_resolve_fts(idx_path.parent))
            except Exception:
                parity_bricks_synced = 0
    return {
        "entry_count": len(document["entries"]),
        "parity_bricks_synced": parity_bricks_synced,
        "added": added,
        "skipped": skipped,
        "refreshed": refreshed,
        "version_changed": version_changed,
        "reassigned": reassigned,
        "backup_path": str(backup_path) if backup_path else None,
        "dry_run": dry_run,
        "collections": document["collections"],
        "legacy_dat_index": document.get("legacy_dat_index"),
    }






def _safe_slug(value: str) -> str:
    slug = re.sub(r"[^\w\u3400-\u9fff-]+", "_", value.strip(), flags=re.UNICODE).strip("_")
    return (slug[:48] or "experience").strip("_")


def _append_jsonl(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8")
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(descriptor, line)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)



from ..config import guard_pytest_live_target as _guard_pytest_live_target

def record_experience(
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
    if not title.strip():
        raise ValueError("title must not be empty")
    if evidence_status not in EVIDENCE_STATUSES:
        raise ValueError(f"evidence_status must be one of: {', '.join(EVIDENCE_STATUSES)}")
    validated_related: list[str] = []
    for raw in related_paths or []:
        validated_related.append(str(validate_read_path(raw)))
    software_key = software.strip().casefold()
    software_value = (
        "unknown"
        if software_key in {"", "unknown", "none", "general"}
        else normalize_software(software, title, content)
    )
    record_id = f"experience:{datetime.now().strftime('%Y%m%dT%H%M%S')}:{uuid.uuid4().hex[:10]}"
    rec_dir = _shim_var("RECORDS_DIR", RECORDS_DIR)
    exp_log = _shim_var("EXPERIENCE_LOG_PATH", EXPERIENCE_LOG_PATH)
    _guard_pytest_live_target(rec_dir / "experiences")
    _guard_pytest_live_target(exp_log)
    rec_dir.mkdir(parents=True, exist_ok=True)
    experience_dir = rec_dir / "experiences"
    experience_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{_safe_slug(title)}_{uuid.uuid4().hex[:8]}.md"
    record_path = experience_dir / filename
    body = "\n".join(
        (
            "---",
            f"id: {record_id}",
            f"title: {title.strip()}",
            f"software: {software_value}",
            f"version: {version or 'unknown'}",
            f"evidence_status: {evidence_status}",
            f"recorded_at: {now_iso()}",
            f"task_id: {task_id or ''}",
            f"tags: {json.dumps(tags or [], ensure_ascii=False)}",
            f"related_paths: {json.dumps(validated_related, ensure_ascii=False)}",
            "---",
            "",
            f"# {title.strip()}",
            "",
            content.rstrip(),
            "",
        )
    )
    descriptor = os.open(record_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(body)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        raise
    record = {
        "id": record_id,
        "title": title.strip(),
        "path": str(record_path),
        "software": software_value,
        "version": version or "unknown",
        "evidence_status": evidence_status,
        "task_id": task_id,
        "related_paths": validated_related,
        "tags": tags or [],
        "recorded_at": now_iso(),
    }
    _append_jsonl(exp_log, record)
    entry = _entry_from_file(record_path)
    entry["id"] = record_id
    entry["collection"] = "experience-records"
    entry["evidence_status"] = evidence_status
    entry["software"] = software_value
    entry["product"] = software_value
    entry["software_explicit"] = True
    entry["version"] = version or "unknown"
    entry["tags"] = list(tags or []) + ["experience", software_value]
    from .fts_store import resolve_fts_db_path as _resolve_fts, upsert_entry as _fts_upsert
    idx_path = _shim_var("INDEX_PATH", INDEX_PATH)
    _fts_db = _resolve_fts(idx_path.parent)
    _fts_upsert(entry, db_path=_fts_db)
    if (not idx_path.exists() and _fts_db.is_file()) or (idx_path.exists() and idx_path.stat().st_size >= 50_000_000):
        # Large production monolith (>=50 MB): write lightweight delta sidecar instead of rewriting 1.14 GiB JSON.
        delta_path = idx_path.parent / "records_delta_index.json"
        with _index_write_lock():
            try:
                delta_doc = json.loads(delta_path.read_text(encoding="utf-8")) if delta_path.is_file() else {"entries": []}
            except Exception:
                delta_doc = {"entries": []}
            d_entries = list(delta_doc.get("entries") or [])
            if not any(str(item.get("id")) == record_id for item in d_entries):
                d_entries.append(entry)
            delta_doc["entries"] = d_entries
            delta_doc["updated_at"] = now_iso()
            atomic_write_json(delta_path, delta_doc)
    else:
        with _index_write_lock():
            document = load_index()
            existing = normalize_existing_entries(list(document.get("entries") or []))
            if not any(str(item.get("id")) == record_id for item in existing):
                existing.append(entry)
            document["schema_version"] = INDEX_SCHEMA_VERSION
            document["generated_at"] = now_iso()
            document["collections"] = dict(Counter(str(item.get("collection") or "unknown") for item in existing))
            document["entries"] = existing
            _save_index_unlocked(document, backup=True, lightweight=True)
    return {
        "record_id": record_id,
        "record_path": str(record_path),
        "log_path": str(exp_log),
        "entry_id": record_id,
        "index_path": str(idx_path),
        "evidence_status": evidence_status,
        "software": software_value,
        "version": version or "unknown",
    }


def upsert_index_entry_fast(entry: dict[str, Any], *, replace: bool = True) -> Path:
    """Upsert one record into FTS5 and delta/small index without rewriting >=50MB monolith JSON."""
    from .fts_store import resolve_fts_db_path as _resolve_fts, upsert_entry as _fts_upsert

    idx_path = _shim_var("INDEX_PATH", INDEX_PATH)
    entry_id = str(entry.get("id") or "")
    _fts_db = _resolve_fts(idx_path.parent)
    _fts_upsert(entry, db_path=_fts_db)
    if (not idx_path.exists() and _fts_db.is_file()) or (idx_path.exists() and idx_path.stat().st_size >= 50_000_000):
        delta_path = idx_path.parent / "records_delta_index.json"
        with _index_write_lock():
            try:
                delta_doc = json.loads(delta_path.read_text(encoding="utf-8")) if delta_path.is_file() else {"entries": []}
            except Exception:
                delta_doc = {"entries": []}
            d_entries = list(delta_doc.get("entries") or [])
            if replace:
                d_entries = [item for item in d_entries if str(item.get("id")) != entry_id]
                d_entries.append(entry)
            elif not any(str(item.get("id")) == entry_id for item in d_entries):
                d_entries.append(entry)
            delta_doc["entries"] = d_entries
            delta_doc["updated_at"] = now_iso()
            atomic_write_json(delta_path, delta_doc)
        return delta_path
    with _index_write_lock():
        document = load_index()
        existing = normalize_existing_entries(list(document.get("entries") or []))
        if replace:
            existing = [item for item in existing if str(item.get("id")) != entry_id]
            existing.append(entry)
        elif not any(str(item.get("id")) == entry_id for item in existing):
            existing.append(entry)
        document["schema_version"] = INDEX_SCHEMA_VERSION
        document["generated_at"] = now_iso()
        document["collections"] = dict(Counter(str(item.get("collection") or "unknown") for item in existing))
        document["entries"] = existing
        _save_index_unlocked(document, backup=True, lightweight=True)
    return idx_path
