"""Immutable job script persistence and case-level outputs/code/runs archiving (geolab_v2)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

_CODE_ARCHIVE_LOCK = threading.Lock()
_SAFE_TOKEN_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def _safe_tok(val: str, fallback: str = "unknown") -> str:
    cleaned = _SAFE_TOKEN_RE.sub("_", str(val or "").strip()).strip("._")
    return cleaned[:48] if cleaned else fallback


def script_ext_for(product: str, language: str = "dat", operation: str = "solve") -> str:
    if operation == "render" or language == "python":
        return ".py"
    if str(product or "").lower() == "udec":
        return ".udat"
    return ".dat"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def _atomic_write_bytes(dst: Path, data: bytes) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, dst)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def write_render_script(work_dir: Path, job_id: str, render_py: str) -> tuple[Path, str]:
    """Persist the exact GUI sidecar render Python script BEFORE execute_code()."""
    work_dir.mkdir(parents=True, exist_ok=True)
    dst = work_dir / f"render_{job_id}.py"
    data = render_py.encode("utf-8")
    _atomic_write_bytes(dst, data)
    return dst, hashlib.sha256(data).hexdigest()


def write_rejected_script(
    work_dir: Path,
    job_id: str,
    script_text: str,
    *,
    product: str,
    language: str = "dat",
    operation: str = "solve",
) -> tuple[Path, str]:
    """Persist an admission-rejected script inside the job directory for forensic audit."""
    work_dir.mkdir(parents=True, exist_ok=True)
    ext = script_ext_for(product, language, operation)
    dst = work_dir / f"rejected_{job_id}{ext}"
    data = (script_text or "").encode("utf-8")
    _atomic_write_bytes(dst, data)
    return dst, hashlib.sha256(data).hexdigest()


def write_raw_script_if_mutated(
    work_dir: Path,
    job_id: str,
    raw_script_text: str,
    *,
    product: str,
    language: str = "dat",
    operation: str = "solve",
    mutations_applied: list[str] | tuple[str, ...] | None = None,
) -> Path | None:
    """Persist pre-mutation original script whenever AdmissionPipeline mutated it."""
    if not mutations_applied or not raw_script_text:
        return None
    work_dir.mkdir(parents=True, exist_ok=True)
    ext = script_ext_for(product, language, operation)
    dst = work_dir / f"raw_{job_id}{ext}"
    _atomic_write_bytes(dst, raw_script_text.encode("utf-8"))
    return dst


def locate_job_script(
    work_dir: Path | None,
    job_id: str,
    *,
    operation: str = "solve",
) -> Path | None:
    """Locate the primary executed script inside a v2 job work directory."""
    if work_dir is None or not work_dir.is_dir():
        return None
    candidates = (
        [f"render_{job_id}.py"]
        if operation == "render"
        else [
            f"job_{job_id}.py",
            f"job_{job_id}.dat",
            f"udec_{job_id}.udat",
            f"render_{job_id}.py",
        ]
    )
    candidates.extend([f"rejected_{job_id}.py", f"rejected_{job_id}.dat", f"rejected_{job_id}.udat"])
    for name in candidates:
        p = work_dir / name
        if p.is_file():
            return p
    return None


def locate_raw_script(work_dir: Path | None, job_id: str) -> Path | None:
    if work_dir is None or not work_dir.is_dir():
        return None
    for ext in (".py", ".dat", ".udat"):
        p = work_dir / f"raw_{job_id}{ext}"
        if p.is_file():
            return p
    return None


def archive_job_script_to_case(
    cdir: Path,
    *,
    job_id: str,
    product: str,
    operation: str,
    status: str,
    trace_id: str = "",
    script_src: Path | None = None,
    raw_script_src: Path | None = None,
    work_dir: Path | None = None,
    cas_hashes: dict[str, str] | None = None,
    mirrored_outputs: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Copy a job's executed script (and optional pre-mutation raw script) into
    `<case_dir>/outputs/code/runs/` and append a non-truncating entry to `index.jsonl`.
    """
    src = script_src if (script_src is not None and script_src.is_file()) else locate_job_script(
        work_dir, job_id, operation=operation
    )
    if src is None or not src.is_file():
        return {}

    raw_src = raw_script_src if (raw_script_src is not None and raw_script_src.is_file()) else locate_raw_script(
        work_dir, job_id
    )
    runs_dir = cdir / "outputs" / "code" / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)

    safe_jid = _safe_tok(job_id, "job")
    safe_op = _safe_tok(operation.lower(), "run")
    safe_st = _safe_tok(status.lower(), "done")
    ext = src.suffix.lower() or ".dat"
    src_bytes = src.read_bytes()
    digest = hashlib.sha256(src_bytes).hexdigest()

    with _CODE_ARCHIVE_LOCK:
        existing = sorted(
            p for p in runs_dir.glob(f"*_{safe_jid}_{safe_op}_*{ext}")
            if not p.stem.endswith(".raw")
        )
        if existing:
            dst = existing[-1]
        else:
            ts_compact = time.strftime("%Y%m%d_%H%M%S")
            dst = runs_dir / f"{ts_compact}_{safe_jid}_{safe_op}_{safe_st}{ext}"
        _atomic_write_bytes(dst, src_bytes)

        raw_rel: str | None = None
        if raw_src is not None and raw_src.is_file():
            raw_bytes = raw_src.read_bytes()
            if hashlib.sha256(raw_bytes).hexdigest() != digest:
                raw_ext = raw_src.suffix.lower() or ext
                raw_dst = dst.with_name(f"{dst.stem}.raw{raw_ext}")
                _atomic_write_bytes(raw_dst, raw_bytes)
                raw_rel = raw_dst.relative_to(cdir).as_posix()

        rel_path = dst.relative_to(cdir).as_posix()
        index_p = runs_dir / "index.jsonl"
        index_rel = index_p.relative_to(cdir).as_posix()
        rec = {
            "schema": "geolab.v2_code_run_index@1.0",
            "job_id": job_id,
            "trace_id": trace_id or "",
            "product": product,
            "operation": operation,
            "status": status,
            "script_rel_path": rel_path,
            "script_abs_path": str(dst),
            "script_sha256": digest,
            "raw_script_rel_path": raw_rel,
            "source_job_script": str(src),
            "mirrored_outputs": dict(mirrored_outputs or {}),
            "cas_hashes": dict(cas_hashes or {}),
            "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        with index_p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    return {
        "script_path": str(dst),
        "script_rel_path": rel_path,
        "script_sha256": digest,
        "raw_script_rel_path": raw_rel,
        "code_index_path": str(index_p),
        "code_index_rel_path": index_rel,
    }
