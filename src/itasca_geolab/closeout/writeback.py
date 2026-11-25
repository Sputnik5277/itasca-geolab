"""Bidirectional PASS/FAIL experience & error writeback loop for Block 6 Closeout."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .. import errors, patterns
from ..bricks.fts_adapter import upsert_case_feedback_card_to_fts
from ..bricks.falsification import record_physics_falsification
from ..bricks.promoter import promote_calibration_to_ppc
from ..code.case_feedback_ingestor import DEFAULT_FEEDBACK_DIR, ingest_case_to_parity_feedback
from ..config import OWN_LIBRARY_ROOT, RECORDS_DIR
from ..history import HistoryFacade, HistoryRecord
from ..knowledge.fts_store import DEFAULT_FTS_DB_PATH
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


def _is_unisolated_pytest_feedback_target() -> bool:
    """Prevent pytest runs from polluting live own-library/parity-bricks/cases_feedback or live FTS5 DB."""
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    if os.environ.get("ITASCA_ALLOW_PYTEST_LIVE_WRITEBACK") == "1":
        return False
    own_root = OWN_LIBRARY_ROOT.resolve()
    fb_p = Path(DEFAULT_FEEDBACK_DIR).resolve()
    fts_p = Path(DEFAULT_FTS_DB_PATH).resolve()
    live_fts_root = RECORDS_DIR.resolve().parent
    return (fb_p == own_root or own_root in fb_p.parents) or (fts_p == live_fts_root or live_fts_root in fts_p.parents)


def emit_closeout_writeback(
    req: CloseoutInput,
    *,
    verdict: str,
    summary_text: str,
    assertions: dict[str, Any] | None = None,
) -> list[WritebackReceipt]:
    """Close the feedback loop: PASS -> patterns, FAIL -> errors + evolution_runs incident."""
    if not req.write_back:
        return [WritebackReceipt(substore="none", status="SKIPPED")]
    if _is_unisolated_pytest_live_target():
        return [WritebackReceipt(substore="isolated_test", status="SKIPPED")]
    case_label = Path(req.case_id or req.case_dir or req.run_id or "unnamed_case").name
    lbl_low = case_label.lower()
    own_root = OWN_LIBRARY_ROOT.resolve()
    fb_p = Path(DEFAULT_FEEDBACK_DIR).resolve()
    targets_live = (fb_p == own_root or own_root in fb_p.parents)
    if not os.environ.get("PYTEST_CURRENT_TEST") and targets_live and (lbl_low.startswith("_") or any(tok in lbl_low for tok in ("e2e", "smoke", "dryrun", "pytest"))):
        return [WritebackReceipt(substore="ephemeral_smoke_blocked", status="SKIPPED")]
    facade = HistoryFacade()
    receipts: list[WritebackReceipt] = []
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
            receipts.append(
                WritebackReceipt(
                    substore="patterns",
                    status="PASS_PATTERN",
                    record_id=res.get("entry_id") or res.get("pattern_id"),
                    record_path=res.get("path") or res.get("pattern_path"),
                )
            )
        except Exception as exc:
            receipts.append(WritebackReceipt(substore="patterns", status="ERROR", error=str(exc)))
        if req.case_dir and Path(req.case_dir).is_dir() and not _is_unisolated_pytest_feedback_target():
            try:
                fb_res = ingest_case_to_parity_feedback(req.case_dir, feedback_dir=DEFAULT_FEEDBACK_DIR)
                if fb_res.get("ok") and fb_res.get("card_path"):
                    upsert_case_feedback_card_to_fts(fb_res["card_path"], db_path=DEFAULT_FTS_DB_PATH)
                    receipts.append(
                        WritebackReceipt(
                            substore="cases_feedback",
                            status="PASS_CASE_FEEDBACK",
                            record_id=Path(fb_res["card_path"]).stem,
                            record_path=fb_res["card_path"],
                        )
                    )
                else:
                    receipts.append(
                        WritebackReceipt(
                            substore="cases_feedback",
                            status="SKIPPED",
                            error=str(fb_res.get("reason") or "missing_case_evidence"),
                        )
                    )
            except Exception as exc:
                receipts.append(WritebackReceipt(substore="cases_feedback", status="ERROR", error=str(exc)))
        ppc_promo = (assertions or {}).get("ppc_promotion")
        if isinstance(ppc_promo, dict) and ppc_promo.get("paper_id") and ppc_promo.get("calibrated_slots"):
            try:
                pr = promote_calibration_to_ppc(
                    paper_id=str(ppc_promo["paper_id"]),
                    calibrated_slots=ppc_promo["calibrated_slots"],
                    case_ref=str(ppc_promo.get("case_ref") or req.case_dir or case_label),
                    verdict=verdict,
                    env_fingerprint=(assertions or {}).get("env_fingerprint"),
                    holdout_tested=bool(ppc_promo.get("holdout_tested", False)),
                    notes=str(ppc_promo.get("notes", "")),
                    parity_bricks_root=ppc_promo.get("parity_bricks_root"),
                    sync_fts=bool(ppc_promo.get("sync_fts", True)),
                )
                receipts.append(
                    WritebackReceipt(
                        substore="parity_bricks_ppc",
                        status=str(pr.get("status", "ERROR")),
                        record_id=pr.get("paper_id"),
                        record_path=pr.get("ppc_path"),
                        error=None if pr.get("ok") else str(pr.get("reason", "ppc_promotion_failed")),
                    )
                )
            except Exception as exc:
                receipts.append(WritebackReceipt(substore="parity_bricks_ppc", status="ERROR", error=str(exc)))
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
            receipts.append(
                WritebackReceipt(
                    substore="errors",
                    status="FAIL_ERROR",
                    record_id=res_err.get("entry_id") or res_err.get("record_id"),
                    record_path=res_err.get("record_path"),
                )
            )
        except Exception as exc:
            receipts.append(WritebackReceipt(substore="errors", status="ERROR", error=str(exc)))
        pf_spec = (assertions or {}).get("physics_falsification")
        if isinstance(pf_spec, dict) and pf_spec.get("rejected_hypothesis"):
            try:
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
                    parity_bricks_root=pf_spec.get("parity_bricks_root"),
                    sync_fts=bool(pf_spec.get("sync_fts", True)),
                )
                receipts.append(
                    WritebackReceipt(
                        substore="physics_falsification",
                        status=str(pf_res.get("status", "ERROR")),
                        record_id=pf_res.get("falsification_id"),
                        record_path=pf_res.get("card_path"),
                        error=None if pf_res.get("ok") else str(pf_res.get("reason", "falsification_failed")),
                    )
                )
            except Exception as exc:
                receipts.append(WritebackReceipt(substore="physics_falsification", status="ERROR", error=str(exc)))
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
            receipts.append(
                WritebackReceipt(
                    substore="evolution_runs",
                    status="CANDIDATE",
                    record_id=str(res_inc.get("incident_id") or case_label),
                    record_path=res_inc.get("ledger_path"),
                )
            )
        except Exception as exc:
            receipts.append(WritebackReceipt(substore="evolution_runs", status="ERROR", error=str(exc)))
    return receipts
