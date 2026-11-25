"""Shared atomic JSON I/O, canonical hashing, and PYTEST live-write isolation guards."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from .paths import OWN_LIBRARY_ROOT

DEFAULT_CANONICAL_IGNORE_KEYS: tuple[str, ...] = (
    "distilled_at_utc",
    "ingested_at_utc",
    "generated_at_utc",
    "updated_at_utc",
    "content_sha256",
)


def sha256_bytes(data: bytes) -> str:
    """Return lowercase SHA-256 hex digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path) -> str | None:
    """Return SHA-256 hex digest of an existing file, or None if missing."""
    p = Path(path)
    if not p.is_file():
        return None
    return sha256_bytes(p.read_bytes())


def canonical_sha256(
    doc: dict[str, Any],
    *,
    ignore_keys: tuple[str, ...] = DEFAULT_CANONICAL_IGNORE_KEYS,
) -> str:
    """Deterministic SHA-256 over a JSON mapping excluding volatile timestamps."""
    cleaned = {k: v for k, v in doc.items() if k not in ignore_keys}
    raw = json.dumps(cleaned, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def is_pytest_live_target_blocked(
    target: str | Path,
    *,
    protected_roots: tuple[Path, ...] | None = None,
) -> bool:
    """Return True when running under pytest and target points inside a protected live directory."""
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    if os.environ.get("ITASCA_ALLOW_PYTEST_LIVE_WRITEBACK") == "1":
        return False
    try:
        resolved = Path(target).resolve()
    except Exception:
        resolved = Path(target)
    roots = protected_roots if protected_roots is not None else (OWN_LIBRARY_ROOT,)
    for root in roots:
        try:
            r_res = Path(root).resolve()
        except Exception:
            r_res = Path(root)
        if resolved == r_res or r_res in resolved.parents:
            return True
    return False


def assert_isolated_write_target(
    target: str | Path,
    *,
    protected_roots: tuple[Path, ...] | None = None,
) -> None:
    """Raise PermissionError if pytest attempts an unisolated write to a protected live path."""
    if is_pytest_live_target_blocked(target, protected_roots=protected_roots):
        raise PermissionError(f"Unisolated pytest write blocked for protected live target: {target}")


def atomic_write_json(
    path: str | Path,
    doc: dict[str, Any],
    *,
    idempotent: bool = False,
    guard_live: bool = True,
    protected_roots: tuple[Path, ...] | None = None,
) -> tuple[str | None, bool]:
    """Atomically write JSON with optional live-target isolation and canonical idempotency."""
    p = Path(path)
    if guard_live and is_pytest_live_target_blocked(p, protected_roots=protected_roots):
        return None, False
    if idempotent and p.is_file():
        try:
            old = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            if isinstance(old, dict) and canonical_sha256(old) == canonical_sha256(doc):
                return sha256_file(p), False
        except Exception:
            pass
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    raw = (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    tmp.write_bytes(raw)
    os.replace(tmp, p)
    return sha256_bytes(raw), True
