"""Shared atomic JSON I/O, canonical hashing, and PYTEST live-write isolation guards."""
from __future__ import annotations

import hashlib
import re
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

_LEGACY_FORMAL_CASE_RE = None


def validate_live_writeback_provenance(
    case_id: str | None,
    *,
    case_dir: str | Path | None = None,
    spec: dict[str, Any] | None = None,
    assertions: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """Ensure live write-back for new formal cases (e.g. V05+) carries real paper/lab provenance.

    Prevents synthetic/toy benchmarks from writing into live parity-bricks or FTS5.
    Historical validated cases (V01-V04 / S02-S17) remain exempt for backward compatibility.
    """
    import re

    cid = Path(str(case_id or (case_dir or ""))).name.strip()
    if not cid:
        return False, "missing_case_id_for_live_writeback"
    low = cid.lower()
    if low.startswith("_") or any(tok in low for tok in ("e2e", "smoke", "dryrun", "pytest", "cmp_")) or re.match(r"^(?:cmp|smoke)[_-]", cid, re.I):
        return False, "ephemeral_smoke_or_compare_blocked"
    if re.match(r"^(?:V0[1-4][a-z]?|S(?:0[2-9]|1[0-7]))(?:_|$)", cid, re.I):
        return True, "legacy_formal_exempt"

    def _has_real_source(obj: dict[str, Any] | None) -> bool:
        if not isinstance(obj, dict):
            return False
        if str(obj.get("data_provenance") or "").strip().lower() == "lab_experiment":
            return True
        for key in ("doi", "primary_source_md", "primary_source"):
            v = str(obj.get(key) or "").strip()
            if v and "placeholder" not in v.lower() and "synthetic" not in v.lower():
                return True
        for subkey in ("citation", "paper_metadata"):
            sub = obj.get(subkey)
            if isinstance(sub, dict) and any(str(sub.get(k) or "").strip() for k in ("doi", "primary_source_md", "journal", "title")):
                if any(str(sub.get(k) or "").strip() for k in ("doi", "primary_source_md")):
                    return True
        return False

    if _has_real_source(spec) or _has_real_source(assertions):
        return True, "spec_or_assertion_provenance_verified"
    if case_dir:
        pe_path = Path(case_dir) / "outputs" / "paper_extraction.json"
        if pe_path.is_file():
            try:
                pe_doc = json.loads(pe_path.read_text(encoding="utf-8"))
                if _has_real_source(pe_doc):
                    return True, "paper_extraction_provenance_verified"
            except Exception:
                pass
    return False, "missing_paper_or_lab_provenance"


def spill_large_output_summary(
    text: str,
    *,
    spill_path: Path | str,
    max_bytes: int = 12_288,
    head_chars: int = 1500,
    tail_chars: int = 1500,
) -> dict[str, object]:
    """Keep tool/stdout payloads bounded in agent context; spill full text to disk when > max_bytes."""
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= max_bytes:
        return {"truncated": False, "total_bytes": len(raw), "summary": text, "spill_path": None}
    sp = Path(spill_path)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_bytes(raw)
    summary = (
        f"{text[:head_chars]}\n... [TRUNCATED {len(raw) - head_chars - tail_chars} bytes; full output at {sp}] ...\n"
        f"{text[-tail_chars:]}"
    )
    return {"truncated": True, "total_bytes": len(raw), "summary": summary, "spill_path": str(sp)}


def bound_mcp_payload(
    payload: Any,
    *,
    spill_dir: Path | str,
    tag: str = "mcp_payload",
    max_bytes: int = 32_768,
) -> Any:
    """Bound oversized dict/list MCP tool responses by spilling full JSON to disk while preserving summary keys."""
    if not isinstance(payload, dict):
        return payload
    raw = json.dumps(payload, ensure_ascii=False, default=str)
    raw_b = raw.encode("utf-8", errors="replace")
    if len(raw_b) <= max_bytes:
        return payload
    safe_tag = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(tag or "mcp_payload"))[:64]
    digest = hashlib.sha256(raw_b).hexdigest()[:12]
    sp = Path(spill_dir) / f"{safe_tag}_{digest}.json"
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_bytes(raw_b)
    slim: dict[str, Any] = {
        "payload_spilled": True,
        "total_bytes": len(raw_b),
        "spill_path": str(sp),
    }
    for keep_k in (
        "ok", "accepted", "admitted", "stage", "case_id", "trace_id", "job_id",
        "status", "query", "error", "lineage_receipt", "gui_render_errors",
        "chained_gui_renders", "l1_1to1_coverage_pct", "total_rules",
    ):
        if keep_k in payload:
            val = payload[keep_k]
            if len(json.dumps(val, ensure_ascii=False, default=str).encode("utf-8")) <= 2048:
                slim[keep_k] = val
    slim["summary_preview"] = raw[:1200] + f"\n... [SPILLED {len(raw_b)}B -> {sp}]"
    return slim
