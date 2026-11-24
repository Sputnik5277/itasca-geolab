"""Copy-first migration of the legacy official case DAT indexes.

The legacy product repositories under the Desktop hold prebuilt JSON indexes
of the official example ``dat`` files. This module copies those JSON files
into the approved knowledge root (never the reverse), records sha256
manifests, and turns each indexed case into a unified-index entry. The
original files on the Desktop are read-only inputs.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import KNOWLEDGE_DIR
from .version_profiles import version_family as classify_version_family

COPIES_DIR = KNOWLEDGE_DIR / "cases" / "dat_index"

# The legacy UDEC generator scans "D:/Program Files/Itasca/UDEC700/Datafiles",
# so its unversioned index is assigned 7.0 with build-script evidence.
LEGACY_SOURCES: tuple[dict[str, str], ...] = (
    {
        "product": "flac3d",
        "file": "dat_index.json",
        "source": r"D:\Users\Lu\Desktop\itasca-mcp\flac3d-mcp\src\flac3d_mcp\knowledge\resources\dat_index\dat_index.json",
        "items_key": "files",
    },
    {
        "product": "flac3d",
        "file": "dat_index_70.json",
        "source": r"D:\Users\Lu\Desktop\itasca-mcp\flac3d-mcp\src\flac3d_mcp\knowledge\resources\dat_index\dat_index_70.json",
        "items_key": "files",
    },
    {
        "product": "3dec",
        "file": "dat_index.json",
        "source": r"D:\Users\Lu\Desktop\itasca-mcp\3dec-mcp\src\trec_mcp\knowledge\resources\dat_index\dat_index.json",
        "items_key": "files",
    },
    {
        "product": "pfc",
        "file": "dat_index.json",
        "source": r"D:\Users\Lu\Desktop\itasca-mcp\pfc-mcp\src\pfc_mcp\knowledge\resources\dat_index\dat_index.json",
        "items_key": "files",
    },
    {
        "product": "udec",
        "file": "dat_index.json",
        "source": r"D:\Users\Lu\Desktop\itasca-mcp\udec-mcp\src\udec_mcp\knowledge\resources\dat_index\dat_index.json",
        "items_key": "entries",
    },
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _version_for(spec: dict[str, str], document: dict[str, Any]) -> tuple[str, str, str, str]:
    """Return (version, version_source, confidence, note) for one legacy index."""
    product = spec["product"]
    if product == "flac3d" and spec["file"] == "dat_index_70.json":
        return "7.0", "metadata", "high", "legacy dat_index_70.json source_version"
    declared = str(document.get("source_version") or document.get("version") or "").strip()
    if declared:
        return declared, "metadata", "high", "legacy index source_version field"
    if product == "udec":
        return (
            "7.0",
            "build_script",
            "medium",
            "legacy generator scans UDEC700/Datafiles; index itself is unversioned",
        )
    return "unknown", "unknown", "none", "no version evidence in legacy index"


def ensure_legacy_copies() -> dict[str, Any]:
    """Copy missing legacy indexes into the knowledge root and refresh manifests.

    Existing copies are never overwritten; the manifest records both sha256
    values so drift between source and copy stays visible.
    """
    report: dict[str, Any] = {"copies_dir": str(COPIES_DIR), "files": []}
    for spec in LEGACY_SOURCES:
        product = spec["product"]
        source = Path(spec["source"])
        product_dir = COPIES_DIR / product
        target = product_dir / spec["file"]
        file_report: dict[str, Any] = {
            "product": product,
            "file": spec["file"],
            "source": str(source),
            "copied": False,
        }
        if not source.exists():
            file_report["status"] = "source_missing"
            report["files"].append(file_report)
            continue
        product_dir.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            shutil.copy2(source, target)
            file_report["copied"] = True
        try:
            document = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            file_report["status"] = f"copy_unreadable: {exc}"
            report["files"].append(file_report)
            continue
        version, version_source, confidence, note = _version_for(spec, document)
        items = document.get(spec["items_key"]) or []
        file_report.update(
            {
                "status": "ok",
                "sha256_source": _sha256(source),
                "sha256_copy": _sha256(target),
                "item_count": len(items),
                "version": version,
                "version_source": version_source,
                "version_confidence": confidence,
                "version_note": note,
            }
        )
        report["files"].append(file_report)
        manifest = {
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "product": product,
            "source_repo": "D:/Users/Lu/Desktop/itasca-mcp (read-only legacy)",
            "files": [entry for entry in report["files"] if entry.get("product") == product],
        }
        manifest_path = product_dir / "manifest.json"
        temporary = manifest_path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        temporary.replace(manifest_path)
    return report


def is_copied_index_file(path: Path) -> bool:
    """Whether a walked file is one of the copied legacy index JSON files."""
    try:
        path.relative_to(COPIES_DIR)
    except ValueError:
        return False
    for spec in LEGACY_SOURCES:
        if path.parent == COPIES_DIR / spec["product"] and path.name == spec["file"]:
            return True
    return False


def _item_models(item: dict[str, Any]) -> list[str]:
    models = item.get("constitutive_models")
    if models is None:
        models = item.get("cmodels") or []
    return [str(model) for model in models]


def _item_problem_types(item: dict[str, Any]) -> list[str]:
    types = item.get("problem_types")
    if types:
        return [str(value) for value in types]
    categories = [str(item.get(key)) for key in ("category", "subcategory") if item.get(key)]
    return categories


def _item_commands(item: dict[str, Any]) -> list[str]:
    commands = item.get("top_commands")
    if isinstance(commands, dict):
        return [str(key) for key in commands]
    if isinstance(commands, list):
        return [str(value) for value in commands]
    return [str(value) for value in item.get("commands") or []]


def _case_title(item: dict[str, Any], product: str, version: str) -> str:
    name = str(item.get("file") or "unknown.dat")
    return f"{name} [{product} {version}]"


def normalize_case_entry(original: dict[str, Any]) -> dict[str, Any]:
    """Correct only explicit target/dimension evidence; keep imported IDs stable."""
    entry = dict(original)
    case = dict(entry.get("legacy_case") or {})
    raw_product = str(case.get("indexed_product") or entry.get("product") or "")
    if raw_product != "pfc":
        return entry
    relative = str(case.get("legacy_relative_path") or "")
    # A unified installation root or a project container header is not a target.
    # Only standalone product labels count; PFC2D-PFC3D remains a shared family.
    targets: set[str] = set()
    for label in re.findall(r"\(([^()]*)\)", relative):
        if re.fullmatch(r"(?:FLAC2D|FLAC3D|PFC2D|PFC3D|3DEC)(?:[-/ ]+(?:FLAC2D|FLAC3D|PFC2D|PFC3D|3DEC))*", label, re.I):
            targets.update(value.casefold() for value in re.findall(r"FLAC2D|FLAC3D|PFC2D|PFC3D|3DEC", label, re.I))
    targets = sorted(targets)
    if len(targets) == 1 and targets[0] in {"flac2d", "flac3d"}:
        product = targets[0]
        case.setdefault("indexed_product", raw_product)
        case["target_product_basis"] = "standalone project directory product label"
        old_title = str(entry.get("title") or "")
        new_title = old_title.replace(f"[{raw_product} ", f"[{product} ")
        entry.update(product=product, software=product, title=new_title)
        entry["tags"] = [product if tag == raw_product else tag for tag in entry.get("tags") or []]
        entry["search_text"] = str(entry.get("search_text") or "").replace(old_title, new_title, 1)
    elif len(targets) > 1 and not set(targets) <= {"pfc2d", "pfc3d"}:
        case["target_product_conflict"] = targets
    path_dims = set(re.findall(r"(?:^|[/\\])DataFiles([23])D(?:[/\\]|$)", relative, re.I))
    source_text = str(case.get("description") or entry.get("search_text") or "")
    header_dims = set(re.findall(r"fname\s*:\s*[^\r\n]*?\.p([23])(?:dat|fis)\b", source_text, re.I))
    if len(path_dims) == 1:
        dimension = next(iter(path_dims)) + "D"
        if header_dims and header_dims != path_dims:
            case["dimension_conflict"] = {"path": dimension, "fname": sorted(header_dims)}
        elif str(case.get("dimension") or "") != dimension:
            case.setdefault("indexed_dimension", case.get("dimension") or "")
            case["dimension"] = dimension
            case["dimension_basis"] = "DataFiles2D/3D path segment; no conflicting fname dimension"
            lines = str(entry.get("search_text") or "").splitlines()
            if lines and lines[-1] in {"2D", "3D"}:
                lines[-1] = dimension
                entry["search_text"] = "\n".join(lines)
    entry["legacy_case"] = case
    return entry


OFFICIAL_READ_ROOTS: dict[tuple[str, str], tuple[Path, ...]] = {
    (product, "9.0"): tuple(
        Path(r"D:\Program Files\Itasca\ItascaSoftware900\exe64") / folder
        for folder in ("DataFiles2D", "DataFiles3D")
    )
    for product in ("pfc", "flac3d", "3dec")
}
OFFICIAL_READ_ROOTS[("flac3d", "7.0")] = (Path(r"D:\Program Files\Itasca\FLAC3D700\DataFiles3D"),)
OFFICIAL_READ_ROOTS[("udec", "7.0")] = (Path(r"D:\Program Files\Itasca\UDEC700\Datafiles"),)


def resolve_source_path(entry: dict[str, Any]) -> Path:
    """Allow indexed official sources only under their fixed DataFiles roots."""
    from .config import path_has_parent_reference, path_has_sensitive_part, validate_read_path

    # The index itself must retain approved-root provenance.
    validate_read_path(str(entry.get("local_path") or ""))
    case = entry.get("legacy_case") or {}
    product = str(case.get("indexed_product") or entry.get("product") or "")
    roots = OFFICIAL_READ_ROOTS.get((product, str(entry.get("version"))), ())
    raw = str(case.get("install_path") or "")
    if not raw and product == "udec" and roots:
        relative = str(case.get("legacy_relative_path") or "")
        if not relative or Path(relative).is_absolute():
            raise ValueError("official source unreadable: invalid UDEC relative path")
        raw = str(roots[0] / relative)
    if not raw or "\x00" in raw or path_has_parent_reference(raw) or path_has_sensitive_part(raw):
        raise ValueError("official source unreadable: invalid or protected source path")
    candidate = Path(raw)
    if not candidate.is_absolute():
        raise ValueError("official source unreadable: an absolute source path is required")
    resolved = candidate.resolve()
    if not any(resolved.is_relative_to(root.resolve()) for root in roots):
        raise ValueError("official source unreadable: outside approved official DataFiles roots")
    if not resolved.is_file():
        raise ValueError(f"official source unreadable: source file missing: {resolved}")
    return resolved


def build_entries() -> list[dict[str, Any]]:
    """Build unified-index entries from the copied legacy DAT indexes."""
    entries: list[dict[str, Any]] = []
    if not COPIES_DIR.exists():
        return entries
    for spec in LEGACY_SOURCES:
        copy_path = COPIES_DIR / spec["product"] / spec["file"]
        if not copy_path.exists():
            continue
        try:
            document = json.loads(copy_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        product = spec["product"]
        version, version_source, confidence, _note = _version_for(spec, document)
        items = document.get(spec["items_key"]) or []
        for item in items:
            if not isinstance(item, dict):
                continue
            relative = str(item.get("path") or item.get("file") or "")
            digest = hashlib.sha1(f"{product}|{version}|{relative}".encode("utf-8")).hexdigest()[:12]
            title = _case_title(item, product, version)
            models = _item_models(item)
            problem_types = _item_problem_types(item)
            commands = _item_commands(item)
            language = str(item.get("language") or "dat")
            search_text = "\n".join(
                (
                    title,
                    relative,
                    str(item.get("description") or ""),
                    " ".join(models),
                    " ".join(problem_types),
                    " ".join(commands),
                    language,
                    str(item.get("dimension") or ""),
                )
            )
            entries.append(
                {
                    "id": f"personal:legacy-dat-index:{digest}",
                    "kind": "case",
                    "product": product,
                    "software": product,
                    "software_explicit": True,
                    "version": version,
                    "version_source": version_source,
                    "version_confidence": confidence,
                    "evidence_status": "legacy_pattern",
                    "title": title,
                    "tags": ["legacy-dat-index", product, version, language],
                    "source": str(copy_path),
                    "local_path": str(copy_path),
                    "source_path": str(copy_path),
                    "collection": "legacy-dat-index",
                    "size_bytes": int(float(item.get("size_kb") or 0) * 1024),
                    "modified_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "line_basis": "indexed_search_text",
                    "is_text": True,
                    "search_text": search_text,
                    "legacy_case": {
                        "legacy_relative_path": relative,
                        "description": str(item.get("description") or ""),
                        "install_path": str(item.get("abs_path") or ""),
                        "language": language,
                        "dimension": str(item.get("dimension") or ""),
                        "lines": item.get("lines"),
                        "constitutive_models": models,
                        "structures": [str(value) for value in item.get("structures") or []],
                        "problem_types": problem_types,
                        "top_commands": commands,
                    },
                    "version_family": classify_version_family(version),
                }
            )
            entries[-1] = normalize_case_entry(entries[-1])
    return entries


def copy_status() -> dict[str, Any]:
    """Summarize the copied legacy indexes for index/reindex reports."""
    status: dict[str, Any] = {"copies_dir": str(COPIES_DIR), "products": {}, "copied": False}
    for spec in LEGACY_SOURCES:
        copy_path = COPIES_DIR / spec["product"] / spec["file"]
        product_status = status["products"].setdefault(spec["product"], {})
        if copy_path.exists():
            status["copied"] = True
            product_status[spec["file"]] = "present"
        else:
            product_status[spec["file"]] = "missing"
    return status
