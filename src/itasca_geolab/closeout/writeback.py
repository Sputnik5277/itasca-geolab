"""Bidirectional 7-Module Bi-Level Experience & Error Writeback Loop for Block 6 Closeout."""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from .. import errors, patterns
from ..bricks.falsification import record_physics_falsification
from ..bricks.fts_adapter import (
    DEFAULT_PARITY_BRICKS_ROOT,
    upsert_case_feedback_card_to_fts,
    upsert_contrast_card_to_fts,
    upsert_errata_card_to_fts,
)
from ..bricks.promoter import promote_calibration_to_ppc
from ..code.case_feedback_ingestor import DEFAULT_FEEDBACK_DIR, ingest_case_to_parity_feedback
from ..config import OWN_LIBRARY_ROOT, RECORDS_DIR
from ..history import HistoryFacade, HistoryRecord
from ..knowledge.fts_store import DEFAULT_FTS_DB_PATH
from .consolidator import _sha256_bytes, _sha256_file, run_m1_to_m7_case_consolidation
from .contracts import CloseoutInput, WritebackReceipt


def _is_unisolated_pytest_live_target() -> bool:
    """Prevent unisolated pytest runs from writing to live local-overlay/knowledge/records/."""
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    if os.environ.get("ITASCA_ALLOW_PYTEST_LIVE_WRITEBACK") == "1":
        return False
    live_root = RECORDS_DIR.resolve()

    def _inside_live(p: Path) -> bool:
        return p == live_root or live_root in p.parents

    return _inside_live(Path(patterns.PATTERNS_DIR).resolve()) or _inside_live(Path(errors.ERRORS_DIR).resolve())


def _resolve_effective_pb_root(parity_bricks_root: str | Path | None) -> Path:
    if parity_bricks_root is not None:
        return Path(parity_bricks_root)
    own_root = OWN_LIBRARY_ROOT.resolve()
    fb_p = Path(DEFAULT_FEEDBACK_DIR).resolve()
    if fb_p != own_root and own_root not in fb_p.parents:
        return fb_p.parent
    return DEFAULT_PARITY_BRICKS_ROOT


def _is_unisolated_pytest_feedback_target(
    pb_root: Path | None = None,
    fts_db_path: Path | None = None,
) -> bool:
    """Prevent pytest runs from polluting live own-library/parity-bricks or live FTS5 DB."""
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    if os.environ.get("ITASCA_ALLOW_PYTEST_LIVE_WRITEBACK") == "1":
        return False
    own_root = OWN_LIBRARY_ROOT.resolve()
    eff_pb = pb_root.resolve() if pb_root is not None else DEFAULT_PARITY_BRICKS_ROOT.resolve()
    fb_p = (eff_pb / "cases_feedback").resolve() if pb_root is not None else Path(DEFAULT_FEEDBACK_DIR).resolve()
    fts_p = Path(fts_db_path).resolve() if fts_db_path is not None else Path(DEFAULT_FTS_DB_PATH).resolve()
    live_fts_root = RECORDS_DIR.resolve().parent
    return (
        (eff_pb == own_root or own_root in eff_pb.parents)
        or (fb_p == own_root or own_root in fb_p.parents)
        or (fts_p == live_fts_root or live_fts_root in fts_p.parents)
    )


def emit_closeout_writeback(
    req: CloseoutInput,
    *,
    verdict: str,
    summary_text: str,
    assertions: dict[str, Any] | None = None,
    parity_bricks_root: str | Path | None = None,
    fts_db_path: str | Path | None = None,
    db_path: Path | None = None,
    ro_crate_info: dict[str, Any] | None = None,
) -> list[WritebackReceipt]:
    """Close the bi-level feedback loop across M1-M7 for both PASS (with inner trials) and FAIL."""
    if not req.write_back:
        return [WritebackReceipt(substore="none", status="SKIPPED", module_id="M7", target_pool="none", tier="SKIPPED", skip_reason="write_back_disabled")]
    if _is_unisolated_pytest_live_target():
        return [WritebackReceipt(substore="isolated_test", status="SKIPPED", module_id="M7", target_pool="none", tier="SKIPPED", skip_reason="pytest_live_target_blocked")]
    case_label = Path(req.case_id or req.case_dir or req.run_id or "unnamed_case").name
    lbl_low = case_label.lower()
    pb_root = _resolve_effective_pb_root(parity_bricks_root)
    fts_db = Path(fts_db_path) if fts_db_path is not None else DEFAULT_FTS_DB_PATH
    own_root = OWN_LIBRARY_ROOT.resolve()
    fb_p = (pb_root / "cases_feedback").resolve() if parity_bricks_root is not None else Path(DEFAULT_FEEDBACK_DIR).resolve()
    targets_live = (fb_p == own_root or own_root in fb_p.parents)
    if not os.environ.get("PYTEST_CURRENT_TEST") and targets_live and (lbl_low.startswith("_") or any(tok in lbl_low for tok in ("e2e", "smoke", "dryrun", "pytest"))):
        return [WritebackReceipt(substore="ephemeral_smoke_blocked", status="SKIPPED", module_id="M7", target_pool="none", tier="SKIPPED", skip_reason="ephemeral_smoke_blocked")]
    enforce_prov = (not os.environ.get("PYTEST_CURRENT_TEST") and targets_live) or (os.environ.get("ITASCA_ENFORCE_PROVENANCE_GATE") == "1")
    if enforce_prov:
        from ..core.io_guards import validate_live_writeback_provenance
        prov_ok, prov_reason = validate_live_writeback_provenance(
            req.case_id or case_label,
            case_dir=req.case_dir,
            assertions=assertions,
        )
        if not prov_ok:
            return [WritebackReceipt(substore="unverified_provenance_blocked", status="SKIPPED", module_id="M7", target_pool="none", tier="SKIPPED", skip_reason=prov_reason)]

    facade = HistoryFacade()
    receipts: list[WritebackReceipt] = []

    # 1. M6 History / Patterns / Errors / Evolution Ledger (preserve receipts[0] contract on PASS!)
    if verdict == "PASS":
        try:
            res = facade.write_record(
                HistoryRecord(
                    substore="patterns",
                    title=f"closeout_verified_{case_label}".replace("-", "_").replace(".", "_"),
                    content=summary_text,
                    software=req.product,
                    version=req.version,
                    evidence_status="runtime_evidence",
                    extra={
                        "sim_type": "closeout_verified",
                        "model_setup": summary_text,
                        "code": str((assertions or {}).get("case_dir") or case_label),
                    },
                )
            )
            rpath = res.get("path") or res.get("pattern_path")
            receipts.append(
                WritebackReceipt(
                    substore="patterns",
                    status="PASS_PATTERN",
                    record_id=res.get("entry_id") or res.get("pattern_id"),
                    record_path=rpath,
                    module_id="M6",
                    target_pool="local-overlay/patterns",
                    tier="SILVER",
                    sha256=_sha256_bytes(f"{res.get('entry_id') or res.get('pattern_id')}|{summary_text}".encode("utf-8")),
                )
            )
        except Exception as exc:
            receipts.append(WritebackReceipt(substore="patterns", status="ERROR", error=str(exc), module_id="M6", target_pool="local-overlay/patterns", tier="SKIPPED", skip_reason="pattern_write_error"))
    else:
        try:
            res_err = facade.write_record(
                HistoryRecord(
                    substore="errors",
                    title=f"closeout_rejected_{case_label}",
                    content=summary_text,
                    software=req.product,
                    version=req.version,
                    evidence_status="runtime_evidence",
                    extra={
                        "error_type": "error",
                        "error_message": summary_text,
                        "symptom": summary_text,
                        "cause": summary_text,
                    },
                )
            )
            rpath = res_err.get("record_path")
            receipts.append(
                WritebackReceipt(
                    substore="errors",
                    status="FAIL_ERROR",
                    record_id=res_err.get("entry_id") or res_err.get("record_id"),
                    record_path=rpath,
                    module_id="M6",
                    target_pool="local-overlay/errors",
                    tier="BRONZE",
                    sha256=_sha256_file(Path(rpath)) if rpath else None,
                )
            )
        except Exception as exc:
            receipts.append(WritebackReceipt(substore="errors", status="ERROR", error=str(exc), module_id="M6", target_pool="local-overlay/errors", tier="SKIPPED", skip_reason="error_write_failed"))

        try:
            res_inc = facade.write_record(
                HistoryRecord(
                    substore="evolution_runs",
                    title=case_label,
                    content=summary_text,
                    software=req.product,
                    version=req.version,
                    extra={"case_id": case_label, "trigger_type": "closeout_rejection", "machine_action": "CANDIDATE"},
                )
            )
            lpath = res_inc.get("ledger_path")
            receipts.append(
                WritebackReceipt(
                    substore="evolution_runs",
                    status="CANDIDATE",
                    record_id=str(res_inc.get("incident_id") or case_label),
                    record_path=lpath,
                    module_id="M6",
                    target_pool="evolution_ledger",
                    tier="HELD",
                    sha256=_sha256_file(Path(lpath)) if lpath else None,
                )
            )
        except Exception as exc:
            receipts.append(WritebackReceipt(substore="evolution_runs", status="ERROR", error=str(exc), module_id="M6", target_pool="evolution_ledger", tier="SKIPPED", skip_reason="evolution_write_failed"))

    # 2. Physics Falsification & PPC Promotion (NO LONGER locked to verdict != "PASS"!)
    pf_spec = (assertions or {}).get("physics_falsification")
    if isinstance(pf_spec, dict) and pf_spec.get("rejected_hypothesis"):
        try:
            pf_pb = pf_spec.get("parity_bricks_root") or (pb_root if parity_bricks_root is not None else None)
            pf_res = record_physics_falsification(
                str(pf_spec.get("falsification_id") or f"PF-{case_label}"),
                rejected_hypothesis=str(pf_spec["rejected_hypothesis"]),
                counter_evidence=str(pf_spec.get("counter_evidence") or summary_text),
                resolution=str(pf_spec.get("resolution") or ""),
                ppc_id=str(pf_spec.get("ppc_id") or ""),
                tb_id=str(pf_spec.get("tb_id") or ""),
                case_ref=str(pf_spec.get("case_ref") or req.case_dir or case_label),
                software=req.product,
                env_fingerprint=(assertions or {}).get("env_fingerprint"),
                parity_bricks_root=pf_pb,
                sync_fts=bool(pf_spec.get("sync_fts", True)),
            )
            cpath = pf_res.get("card_path")
            receipts.append(
                WritebackReceipt(
                    substore="physics_falsification",
                    status=str(pf_res.get("status", "ERROR")),
                    record_id=pf_res.get("falsification_id"),
                    record_path=cpath,
                    error=None if pf_res.get("ok") else str(pf_res.get("reason", "falsification_failed")),
                    module_id="M2",
                    target_pool="parity-bricks/falsifications",
                    tier="WATCH" if pf_res.get("ok") else "SKIPPED",
                    sha256=_sha256_file(Path(cpath)) if cpath else None,
                    skip_reason=None if pf_res.get("ok") else str(pf_res.get("reason", "falsification_failed")),
                )
            )
        except Exception as exc:
            receipts.append(WritebackReceipt(substore="physics_falsification", status="ERROR", error=str(exc), module_id="M2", target_pool="parity-bricks/falsifications", tier="SKIPPED", skip_reason="falsification_error"))

    ppc_promo = (assertions or {}).get("ppc_promotion")
    if verdict == "PASS" and isinstance(ppc_promo, dict) and ppc_promo.get("paper_id") and ppc_promo.get("calibrated_slots"):
        try:
            pr = promote_calibration_to_ppc(
                paper_id=str(ppc_promo["paper_id"]),
                calibrated_slots=ppc_promo["calibrated_slots"],
                case_ref=str(ppc_promo.get("case_ref") or req.case_dir or case_label),
                verdict=verdict,
                env_fingerprint=(assertions or {}).get("env_fingerprint"),
                holdout_tested=bool(ppc_promo.get("holdout_tested", False)),
                notes=str(ppc_promo.get("notes", "")),
                parity_bricks_root=ppc_promo.get("parity_bricks_root") or (pb_root if parity_bricks_root is not None else None),
                sync_fts=bool(ppc_promo.get("sync_fts", True)),
            )
            ppath = pr.get("ppc_path")
            receipts.append(
                WritebackReceipt(
                    substore="parity_bricks_ppc",
                    status=str(pr.get("status", "ERROR")),
                    record_id=pr.get("paper_id"),
                    record_path=ppath,
                    error=None if pr.get("ok") else str(pr.get("reason", "ppc_promotion_failed")),
                    module_id="M2",
                    target_pool="parity-bricks/papers",
                    tier="PROMOTED" if pr.get("holdout_tested") else "WATCH",
                    sha256=_sha256_file(Path(ppath)) if ppath else None,
                    skip_reason=None if pr.get("ok") else str(pr.get("reason", "ppc_promotion_failed")),
                )
            )
        except Exception as exc:
            receipts.append(WritebackReceipt(substore="parity_bricks_ppc", status="ERROR", error=str(exc), module_id="M2", target_pool="parity-bricks/papers", tier="SKIPPED", skip_reason="ppc_promotion_error"))

    # 3. Full M1-M7 Case Consolidation (PASS formal cases only; FAIL/CMP_/SMOKE_ must never pollute SILVER)
    is_cmp_smoke = bool(re.match(r"^(?:CMP|SMOKE)[_-]", str(req.case_id or ""), re.IGNORECASE))
    if verdict == "PASS" and not is_cmp_smoke and req.case_dir and Path(req.case_dir).is_dir() and not _is_unisolated_pytest_feedback_target(pb_root, fts_db):
        receipts.extend(
            run_m1_to_m7_case_consolidation(
                req,
                pb_root=pb_root,
                fts_db=fts_db,
                db_path=db_path,
                ro_crate_info=ro_crate_info,
            )
        )

    return receipts
