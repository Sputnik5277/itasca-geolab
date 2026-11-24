"""Explicit, bounded capture of locally declared task inputs."""

from __future__ import annotations

import base64
import hashlib
import stat
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any

from .evidence import store_evidence

MAX_FILE = 1024 * 1024
MAX_TOTAL = 8 * MAX_FILE
DECLARED_SOURCE_ROOTS = (PureWindowsPath("E:/ItascaTests"),)


@dataclass(frozen=True)
class SnapshotContext:
    manifest_id: str
    execution_id: str
    endpoint_key: str
    manifest_path: str


snapshot_context: ContextVar[SnapshotContext | None] = ContextVar("itasca_snapshot", default=None)
audit_failed: ContextVar[bool] = ContextVar("itasca_snapshot_audit_failed", default=False)


def _lexical_path(value: str) -> Path:
    path = PureWindowsPath(value)
    parts = tuple(part.casefold() for part in path.parts[1:])
    protected = {".ssh", ".aws", ".azure", ".gnupg", ".codex", ".claude", ".git", "credentials", "secrets"}
    sensitive_files = {"credentials.json", "credentials.ini", "secrets.json", "id_rsa", "id_ed25519"}
    protected_roots = tuple(
        PureWindowsPath(p)
        for p in (
            "D:/CodexSidecars/itasca-mcp/local-overlay/knowledge",
            "D:/CodexSidecars/itasca-mcp/local-overlay/history",
            "D:/CodexSidecars/itasca-mcp/local-overlay/docs/source-relations",
            "D:/CodexSidecars/itasca-mcp/own-library/05-docs/catalog",
            "D:/Codex待删除",
        )
    )
    if (
        not path.is_absolute()
        or (
            path.drive.upper() not in {"C:", "D:"}
            and not any(path.is_relative_to(root) for root in DECLARED_SOURCE_ROOTS)
        )
        or value.startswith(("\\\\", "//"))
        or ".." in path.parts
        or any(":" in part for part in path.parts[1:])
        or any(part in protected or part.startswith(".env") for part in parts)
        or bool(parts and parts[-1] in sensitive_files)
        or any(path.is_relative_to(root) for root in protected_roots)
    ):
        raise ValueError("input path is outside the permitted declared local sources")
    return Path(path)


def _check_file(path: Path) -> int:
    for item in (*reversed(path.parents), path):
        info = item.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("input traverses a link or reparse point")
        if item != path and not stat.S_ISDIR(info.st_mode):
            raise ValueError("input parent is not a directory")
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("input is not a regular file")
    return info.st_size


def output_metadata(path: Path) -> dict[str, Any]:
    """Check each component without following links; never read file contents."""
    for item in (*reversed(path.parents), path):
        try:
            info = item.lstat()
        except FileNotFoundError:
            return {"status": "missing"}
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("output traverses a link or reparse point")
        if item != path and not stat.S_ISDIR(info.st_mode):
            raise ValueError("output parent is not a directory")
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("output is not a regular file")
    return {"status": "present", "size": info.st_size, "mtime_ns": info.st_mtime_ns}


def prepare(
    entry: str,
    dependencies: list[str] | None,
    manifest_id: str,
    refs: list[dict[str, Any]],
    output_files: list[str] | None = None,
    outputs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    values = [entry, *(dependencies or [])]
    if len(values) > 16:
        raise ValueError("at most 16 input files may be declared")
    if output_files is not None and len(output_files) > 64:
        raise ValueError("at most 64 output files may be declared")
    # Validate *all* declarations before probing any input or output.
    paths = [_lexical_path(value) for value in values]
    output_paths = [_lexical_path(value) for value in (output_files or [])]
    if outputs is not None:
        outputs.extend(
            {"path": value, "baseline": output_metadata(path)}
            for value, path in zip(output_files or [], output_paths, strict=True)
        )
    sizes = [_check_file(path) for path in paths]
    if any(size > MAX_FILE for size in sizes) or sum(sizes) > MAX_TOTAL:
        raise ValueError("declared inputs exceed snapshot limits")
    total = 0
    for original, path in zip(values, paths, strict=True):
        limit = min(MAX_FILE, MAX_TOTAL - total)
        with path.open("rb") as stream:
            content = stream.read(limit + 1)
        if len(content) > limit:
            raise ValueError("input grew beyond snapshot limits")
        total += len(content)
        digest = hashlib.sha256(content).hexdigest()
        reference = store_evidence(
            {
                "original_path": original,
                "encoding": "base64",
                "content_base64": base64.b64encode(content).decode("ascii"),
                "sha256": digest,
                "byte_length": len(content),
            }
        )
        refs.append({"original_path": original, "sha256": digest, "byte_length": len(content), **reference})
    manifest = {
        "manifest_id": manifest_id,
        "coverage": "declared_inputs_only",
        "dependency_completeness": "unverified",
        "actual_execution_source_match": "unverified",
        "inputs": refs,
        "output_files": outputs if output_files is not None else None,
    }
    return store_evidence(manifest)
