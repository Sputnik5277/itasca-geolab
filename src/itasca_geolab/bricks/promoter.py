"""Guarded bidirectional calibration promotion back into Paper Parity Cards (BS1)."""
from __future__ import annotations

import datetime
import json
import os
from pathlib import Path
from typing import Any

from ..code.env_fingerprint import collect_env_fingerprint
from ..config import OWN_LIBRARY_ROOT
from .fts_adapter import DEFAULT_PARITY_BRICKS_ROOT, sync_parity_bricks_to_fts
from .pid_resolver import path_to_pid


def _is_unisolated_pytest_bricks_target(ppc_path: Path) -> bool:
    """Block unisolated pytest runs from mutating live own-library/parity-bricks/."""
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    if os.environ.get("ITASCA_ALLOW_PYTEST_LIVE_WRITEBACK") == "1":
        return False
    live_pb = (OWN_LIBRARY_ROOT / "parity-bricks").resolve()
    target = ppc_path.resolve()
    return target == live_pb or live_pb in target.parents


def _atomic_write_json(path: Path, doc: dict[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def promote_calibration_to_ppc(
    paper_id: str,
    calibrated_slots: dict[str, float | int],
    *,
    case_ref: str,
    verdict: str = "PASS",
    env_fingerprint: dict[str, Any] | None = None,
    holdout_tested: bool = False,
    notes: str = "",
    parity_bricks_root: str | Path | None = None,
    sync_fts: bool = True,
) -> dict[str, Any]:
    """Promote verified Grade-C calibration values into `parity-bricks/papers/<paper_id>.json`.

    Hard gates:
      1. `verdict` MUST be `"PASS"` (any FAIL/PENDING/UNKNOWN verdict is rejected).
      2. Every slot MUST exist in `parameters.grade_C_missing_calibrate`.
      3. Every numeric value MUST lie within `[lo, hi]` `physical_bounds`.
      4. Pytest live-target isolation prevents tests from mutating production bricks.
    """
    if str(verdict).upper() != "PASS":
        return {
            "ok": False,
            "status": "REJECTED_VERDICT",
            "reason": f"Only verdict='PASS' may promote Grade-C parameters (got {verdict!r}).",
            "paper_id": paper_id,
        }
    if not calibrated_slots:
        return {
            "ok": False,
            "status": "REJECTED_EMPTY_SLOTS",
            "reason": "calibrated_slots must be a non-empty mapping of {slot: value}.",
            "paper_id": paper_id,
        }

    pb_root = Path(parity_bricks_root) if parity_bricks_root else DEFAULT_PARITY_BRICKS_ROOT
    fname = paper_id if paper_id.endswith(".json") else f"{paper_id}.json"
    ppc_path = pb_root / "papers" / fname
    if not ppc_path.is_file():
        return {
            "ok": False,
            "status": "MISSING_PPC_CARD",
            "reason": f"Paper parity card not found: {ppc_path}",
            "paper_id": paper_id,
        }
    if _is_unisolated_pytest_bricks_target(ppc_path):
        return {
            "ok": False,
            "status": "SKIPPED_PYTEST_ISOLATION",
            "reason": "Blocked unisolated pytest write to live parity-bricks.",
            "paper_id": paper_id,
        }

    doc = json.loads(ppc_path.read_text(encoding="utf-8"))
    grade_c = doc.get("parameters", {}).get("grade_C_missing_calibrate")
    if not isinstance(grade_c, list) or not grade_c:
        return {
            "ok": False,
            "status": "NO_GRADE_C_SLOTS",
            "reason": f"{paper_id} has no grade_C_missing_calibrate slots.",
            "paper_id": paper_id,
        }

    by_slot = {item.get("slot"): item for item in grade_c if isinstance(item, dict) and item.get("slot")}
    violations: list[str] = []
    for slot, raw_val in calibrated_slots.items():
        if slot not in by_slot:
            violations.append(f"Unknown Grade-C slot: {slot!r}")
            continue
        if not isinstance(raw_val, (int, float)) or isinstance(raw_val, bool):
            violations.append(f"Non-numeric calibrated value for {slot!r}: {raw_val!r}")
            continue
        bounds = by_slot[slot].get("physical_bounds")
        if isinstance(bounds, list) and len(bounds) == 2:
            lo, hi = float(bounds[0]), float(bounds[1])
            if not (lo <= float(raw_val) <= hi):
                violations.append(
                    f"OUT_OF_PHYSICAL_BOUNDS: {slot}={raw_val} outside [{lo}, {hi}]"
                )
    if violations:
        return {
            "ok": False,
            "status": "REJECTED_BOUNDS_OR_SCHEMA",
            "reason": "; ".join(violations),
            "violations": violations,
            "paper_id": paper_id,
        }

    ef = env_fingerprint or collect_env_fingerprint()
    case_pid = path_to_pid(case_ref)
    now_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
    promoted: list[str] = []
    skipped_verified: list[str] = []
    target_slot_status = "calibrated" if holdout_tested else "provisional_calibrated"
    for slot, val in calibrated_slots.items():
        entry = by_slot[slot]
        # Anti-self-poisoning: never let an unverified single-case fit overwrite a holdout-verified slot.
        if not holdout_tested and entry.get("status") == "calibrated" and (entry.get("calibration_receipt") or {}).get("holdout_tested") is True:
            skipped_verified.append(slot)
            continue
        entry["status"] = target_slot_status
        entry["calibrated_value"] = float(val) if isinstance(val, float) else val
        entry["calibration_receipt"] = {
            "schema_version": "1.0",
            "case_pid": case_pid,
            "verdict": "PASS",
            "promoted_at_utc": now_utc,
            "env_fingerprint_sha256": ef.get("fingerprint_sha256"),
            "geolab_git_sha": ef.get("geolab_git_sha"),
            "holdout_tested": bool(holdout_tested),
            "notes": notes,
        }
        promoted.append(slot)

    remaining = [
        item.get("slot")
        for item in grade_c
        if isinstance(item, dict) and item.get("status") != "calibrated"
    ]
    doc["last_promotion"] = {
        "schema_version": "1.0",
        "case_pid": case_pid,
        "promoted_slots": promoted,
        "skipped_verified_slots": skipped_verified,
        "holdout_tested": bool(holdout_tested),
        "remaining_uncalibrated_slots": remaining,
        "promoted_at_utc": now_utc,
        "env_fingerprint_sha256": ef.get("fingerprint_sha256"),
        "geolab_git_sha": ef.get("geolab_git_sha"),
    }
    if holdout_tested and not remaining:
        doc["evidence_status"] = "verified_on_case"
    elif not holdout_tested and doc.get("evidence_status") != "verified_on_case":
        doc["evidence_status"] = "single_case_provisional"

    _atomic_write_json(ppc_path, doc)

    fts_synced = False
    _skip_live_fts = bool(os.environ.get("PYTEST_CURRENT_TEST") and os.environ.get("ITASCA_ALLOW_PYTEST_LIVE_WRITEBACK") != "1")
    if sync_fts and not _skip_live_fts:
        try:
            sync_parity_bricks_to_fts(parity_bricks_root=pb_root)
            fts_synced = True
        except Exception:
            fts_synced = False

    return {
        "ok": True,
        "status": "PASS_PPC_PROMOTED" if holdout_tested else "PASS_PPC_PROVISIONAL",
        "promotion_tier": "holdout_verified" if holdout_tested else "single_case_provisional",
        "holdout_tested": bool(holdout_tested),
        "skipped_verified_slots": skipped_verified,
        "paper_id": doc.get("paper_id") or paper_id,
        "case_pid": case_pid,
        "promoted_slots": promoted,
        "remaining_uncalibrated_slots": remaining,
        "ppc_path": str(ppc_path),
        "fts_synced": fts_synced,
    }
