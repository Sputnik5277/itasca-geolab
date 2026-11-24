"""Computational environment & DEM determinism fingerprint capture (BS3 / CodeMeta-aligned)."""
from __future__ import annotations

import datetime
import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import Any

ENV_FINGERPRINT_SCHEMA = "1.0"
_REPO_ROOT = Path(__file__).resolve().parents[3]
_CACHED_GIT_SHA: str | None = None


def get_geolab_git_sha(repo_root: Path | None = None) -> str:
    global _CACHED_GIT_SHA
    if repo_root is None and _CACHED_GIT_SHA is not None:
        return _CACHED_GIT_SHA
    root = repo_root or _REPO_ROOT
    try:
        sha = subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "--short", "HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=3,
        ).strip()
    except Exception:
        sha = "unknown"
    if repo_root is None:
        _CACHED_GIT_SHA = sha
    return sha


def extract_script_determinism(script_text: str) -> dict[str, Any]:
    """Parse `model random <int>`, `model deterministic on|off`, and `program threads <int>`."""
    rng_seed: int | None = None
    det_mode: str | None = None
    declared_threads: int | None = None
    for raw in script_text.splitlines():
        line = raw.split(";", 1)[0].strip()
        if not line:
            continue
        m_rng = re.search(r"\bmodel\s+random\s+(\d+)\b", line, re.I)
        if m_rng:
            rng_seed = int(m_rng.group(1))
        m_det = re.search(r"\bmodel\s+deterministic\s+(on|off)\b", line, re.I)
        if m_det:
            det_mode = m_det.group(1).lower()
        m_thr = re.search(r"\bprogram\s+threads\s+(\d+)\b", line, re.I)
        if m_thr:
            declared_threads = int(m_thr.group(1))
    return {
        "rng_seed": rng_seed,
        "deterministic_mode": det_mode,
        "declared_threads": declared_threads,
    }


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def collect_env_fingerprint(
    *,
    script_path: str | Path | None = None,
    script_text: str | None = None,
    effective_threads: int | None = None,
    solver_product: str = "pfc3d",
    solver_build: str = "9.00.184",
    dll_paths: list[str | Path] | None = None,
) -> dict[str, Any]:
    """Build a deterministic JSON-serializable runtime environment fingerprint."""
    text = script_text or ""
    if not text and script_path is not None:
        p = Path(script_path)
        if p.is_file():
            text = p.read_text(encoding="utf-8", errors="ignore")
    det = extract_script_determinism(text) if text else {
        "rng_seed": None, "deterministic_mode": None, "declared_threads": None,
    }
    dll_hashes: dict[str, str] = {}
    for dp in dll_paths or []:
        p = Path(dp)
        if p.is_file():
            dll_hashes[p.name] = _file_sha256(p)

    core = {
        "schema_version": ENV_FINGERPRINT_SCHEMA,
        "rng_seed": det["rng_seed"],
        "deterministic_mode": det["deterministic_mode"] or "default_on",
        "effective_threads": effective_threads if effective_threads is not None else det["declared_threads"],
        "solver_product": str(solver_product).lower(),
        "solver_build": str(solver_build),
        "geolab_git_sha": get_geolab_git_sha(),
        "dll_sha256": dll_hashes,
    }
    fp_hash = hashlib.sha256(json.dumps(core, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
    return {
        **core,
        "fingerprint_sha256": fp_hash,
        "captured_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }


def stamp_manifest_with_env(
    manifest_path: str | Path,
    env_fingerprint: dict[str, Any],
) -> dict[str, Any]:
    """Attach `schema_version` and `env_fingerprint` to a JSON manifest file."""
    p = Path(manifest_path)
    doc = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    if not isinstance(doc, dict):
        return doc
    doc.setdefault("schema_version", ENV_FINGERPRINT_SCHEMA)
    doc["env_fingerprint"] = env_fingerprint
    doc["rng_seed"] = env_fingerprint.get("rng_seed")
    doc["effective_threads"] = env_fingerprint.get("effective_threads")
    doc["geolab_git_sha"] = env_fingerprint.get("geolab_git_sha")
    p.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return doc
