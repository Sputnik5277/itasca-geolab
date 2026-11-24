"""Structured Falsified Physical Hypothesis Ledger for Formula Forensics & Closeout FAIL (BS4)."""
from __future__ import annotations

import datetime
import json
import os
import re
from pathlib import Path
from typing import Any

from ..code.env_fingerprint import collect_env_fingerprint
from ..config import OWN_LIBRARY_ROOT
from .fts_adapter import DEFAULT_PARITY_BRICKS_ROOT, upsert_falsification_card_to_fts
from .pid_resolver import path_to_pid

FALSIFICATION_SCHEMA_VERSION = "1.0"


def _is_unisolated_pytest_falsification_target(target_path: Path) -> bool:
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    if os.environ.get("ITASCA_ALLOW_PYTEST_LIVE_WRITEBACK") == "1":
        return False
    live_pb = (OWN_LIBRARY_ROOT / "parity-bricks").resolve()
    target = target_path.resolve()
    return target == live_pb or live_pb in target.parents


def _slugify(raw: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", raw.strip()).strip("-").upper()
    return slug[:72] or "UNNAMED"


def record_physics_falsification(
    falsification_id: str,
    *,
    rejected_hypothesis: str,
    counter_evidence: str,
    resolution: str,
    ppc_id: str = "",
    tb_id: str = "",
    case_ref: str = "",
    software: str = "pfc3d",
    env_fingerprint: dict[str, Any] | None = None,
    parity_bricks_root: str | Path | None = None,
    sync_fts: bool = True,
) -> dict[str, Any]:
    """Persist a structured physics falsification card under parity-bricks/falsifications/PF-*.json."""
    if not rejected_hypothesis.strip() or not counter_evidence.strip():
        return {
            "ok": False,
            "status": "REJECTED_INCOMPLETE",
            "reason": "Both rejected_hypothesis and counter_evidence are required.",
        }
    pb_root = Path(parity_bricks_root) if parity_bricks_root else DEFAULT_PARITY_BRICKS_ROOT
    fid = falsification_id.strip()
    if not fid.upper().startswith("PF-"):
        fid = f"PF-{_slugify(fid)}"
    else:
        fid = f"PF-{_slugify(fid[3:])}"

    fdir = pb_root / "falsifications"
    out_path = fdir / f"{fid}.json"
    if _is_unisolated_pytest_falsification_target(out_path):
        return {
            "ok": False,
            "status": "SKIPPED_PYTEST_ISOLATION",
            "reason": "Blocked unisolated pytest write to live parity-bricks/falsifications.",
            "falsification_id": fid,
        }

    ef = env_fingerprint or collect_env_fingerprint(solver_product=software)
    now_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
    case_pid = path_to_pid(case_ref) if case_ref else ""

    card = {
        "schema_version": FALSIFICATION_SCHEMA_VERSION,
        "kind": "physics_falsification",
        "falsification_id": fid,
        "ppc_id": ppc_id.strip(),
        "tb_id": tb_id.strip(),
        "case_pid": case_pid,
        "software": software.strip().lower() or "pfc3d",
        "evidence_status": "runtime_falsified",
        "rejected_hypothesis": rejected_hypothesis.strip(),
        "counter_evidence": counter_evidence.strip(),
        "resolution": resolution.strip(),
        "env_fingerprint_sha256": ef.get("fingerprint_sha256"),
        "geolab_git_sha": ef.get("geolab_git_sha"),
        "recorded_at_utc": now_utc,
    }
    fdir.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(out_path)

    fts_synced = False
    _skip_live_fts = bool(os.environ.get("PYTEST_CURRENT_TEST") and os.environ.get("ITASCA_ALLOW_PYTEST_LIVE_WRITEBACK") != "1")
    if sync_fts and not _skip_live_fts:
        try:
            upsert_falsification_card_to_fts(out_path)
            fts_synced = True
        except Exception:
            fts_synced = False

    return {
        "ok": True,
        "status": "RECORDED_PHYSICS_FALSIFICATION",
        "falsification_id": fid,
        "card_path": str(out_path),
        "case_pid": case_pid,
        "fts_synced": fts_synced,
    }
