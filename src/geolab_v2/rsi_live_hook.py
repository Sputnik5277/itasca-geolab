"""Live RSI failure-cluster ledger hook & parallel auditor_verdict.v1 hard veto."""
from __future__ import annotations

import json
import os
import re
import threading

_RSI_BG_LOCK = threading.Lock()
import time
from pathlib import Path
from typing import Any

NON_FORMAL_CASE_RE = re.compile(r"(?:^(?:smoke[_-]|pytest|test[_-]|tmp|demo[_-]|sandbox[_-]|scratch[_-]|dev[_-]|v99[_-])|(?:_test|_smoke|_probe|_tmp|_demo|_sandbox)$)", re.IGNORECASE)


def is_non_formal_case_id(case_id: str | None) -> bool:
    cid = (case_id or "").strip()
    if not cid:
        return True
    return bool(NON_FORMAL_CASE_RE.search(cid))


def record_live_failure_to_cluster_ledger(
    runtime_dir: str | Path,
    *,
    job_id: str,
    case_id: str,
    product: str,
    error_text: str,
    source: str = "supervisor_job",
    log_path: str | Path | None = None,
    force_allow_test: bool = False,
    trigger_rsi_async: bool | None = None,
) -> dict[str, Any]:
    """Append a structured failure record to failure_cluster_ledger.jsonl (includes CMP_* benchmarks; skips smoke_/pytest)."""
    if not force_allow_test and os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            _prod_rt = (Path(__file__).resolve().parents[2] / "runtime" / "v2-supervisor").resolve()
            if Path(runtime_dir).resolve() == _prod_rt:
                return {"recorded": False, "skipped_reason": "pytest_prod_ledger_guard"}
        except Exception:
            pass
    if not force_allow_test and is_non_formal_case_id(case_id):
        return {"recorded": False, "skipped_reason": "non_formal_case_id", "case_id": case_id}

    rdir = Path(runtime_dir)
    rdir.mkdir(parents=True, exist_ok=True)
    ledger_p = rdir / "failure_cluster_ledger.jsonl"

    from .rsi_signal_extract import classify_failure_signals, extract_rich_error_from_log

    rich_err = extract_rich_error_from_log(error_text, log_path=log_path)
    headline = ""
    for ln in rich_err.splitlines():
        s = ln.strip()
        if s:
            headline = s[:180]
            break

    rec = {
        "ts_epoch_ms": int(time.time() * 1000),
        "job_id": str(job_id or ""),
        "case_id": str(case_id or ""),
        "product": str(product or ""),
        "source": str(source),
        "signals": classify_failure_signals(rich_err),
        "headline": headline,
        "error_tail": rich_err[-400:],
    }
    with ledger_p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    eff_trigger = (not bool(os.environ.get("PYTEST_CURRENT_TEST"))) if trigger_rsi_async is None else bool(trigger_rsi_async)
    if eff_trigger and _RSI_BG_LOCK.acquire(blocking=False):
        def _bg() -> None:
            try:
                from .rsi_promoter import run_cycle
                run_cycle(runtime_dir=rdir)
            except Exception as exc:
                import sys; print(f'[rsi-live-eval] {type(exc).__name__}: {exc}', file=sys.stderr)
            finally:
                _RSI_BG_LOCK.release()
        threading.Thread(target=_bg, daemon=True, name="rsi-live-eval").start()

    return {"recorded": True, "ledger_path": str(ledger_p), "record": rec}


def evaluate_auditor_verdict(case_dir: str | Path, *, require_present: bool = False) -> dict[str, Any]:
    """Read and enforce evidence/auditor_verdict.json (auditor_verdict.v1) 3-state verdict & 2-lock veto.

    Allowed verdicts: PASS | PASS_WITH_PAPER_DISCREPANCY | BLOCKING_FAIL.
    PASS_WITH_PAPER_DISCREPANCY requires disc_confirmed=True plus all 3 ironclad evidence fields
    (ocr_source_coords, numeric_counterproof, figure_jpg_check); otherwise auto-downgrades to BLOCKING_FAIL.
    When require_present=True (e.g. mode='full'), a missing auditor_verdict.json vetoes closeout as BLOCKING_FAIL.
    """
    from itasca_geolab.closeout.assertions import (
        AUDITOR_VERDICT_STATES,
        PAPER_DISCREPANCY_EVIDENCE_FIELDS,
    )

    cdir = Path(case_dir)
    vp = cdir / "evidence" / "auditor_verdict.json"
    if not vp.is_file():
        if require_present:
            return {
                "checked": True,
                "present": False,
                "vetoed": True,
                "verdict": "BLOCKING_FAIL",
                "effective_verdict": "BLOCKING_FAIL",
                "reasons": ["auditor_verdict_missing_in_full_mode"],
            }
        return {"checked": False, "present": False, "vetoed": False, "reasons": []}
    try:
        doc = json.loads(vp.read_text(encoding="utf-8"))
    except Exception as exc:
        return {
            "checked": True,
            "present": True,
            "vetoed": True,
            "verdict": "BLOCKING_FAIL",
            "effective_verdict": "BLOCKING_FAIL",
            "reasons": [f"auditor_verdict_parse_error:{exc}"],
        }

    reasons: list[str] = []
    if str(doc.get("schema_version") or "") != "auditor_verdict.v1":
        reasons.append(f"invalid_auditor_schema:{doc.get('schema_version')!r}")

    verdict = str(doc.get("verdict") or "").strip().upper()
    downgraded = False
    paper_disc_certified = False

    if verdict == "BLOCKING_FAIL":
        reasons.append("auditor_verdict:BLOCKING_FAIL")
    elif verdict == "PASS_WITH_PAPER_DISCREPANCY":
        disc_ok = doc.get("disc_confirmed") is True
        if not disc_ok:
            reasons.append("auditor_veto:disc_not_confirmed")
        ev_map = doc.get("discrepancy_evidence") if isinstance(doc.get("discrepancy_evidence"), dict) else {}
        missing_ev: list[str] = []
        for fld in PAPER_DISCREPANCY_EVIDENCE_FIELDS:
            val = doc.get(fld) if doc.get(fld) is not None else ev_map.get(fld)
            if val is None or (isinstance(val, str) and not val.strip()) or (isinstance(val, (list, dict)) and len(val) == 0):
                missing_ev.append(fld)
        if missing_ev:
            reasons.append("auditor_veto:missing_discrepancy_evidence:" + ",".join(missing_ev))
        if not disc_ok or missing_ev:
            downgraded = True
        else:
            paper_disc_certified = True
    elif verdict not in AUDITOR_VERDICT_STATES:
        reasons.append(f"auditor_verdict_unknown:{verdict!r}")

    if doc.get("bypassed_mcp") is True:
        reasons.append("auditor_veto:bypassed_mcp")
    if doc.get("p0_falsification_cleared") is False:
        reasons.append("auditor_veto:p0_falsification_not_cleared")
    if doc.get("ocr_4node_checked") is False:
        reasons.append("auditor_veto:ocr_4node_unchecked")
    for br in doc.get("blocking_reasons") or []:
        if str(br).strip():
            reasons.append(f"auditor_blocking:{str(br).strip()}")

    vetoed = len(reasons) > 0
    effective_verdict = "BLOCKING_FAIL" if vetoed else verdict
    return {
        "checked": True,
        "present": True,
        "vetoed": vetoed,
        "verdict": verdict,
        "effective_verdict": effective_verdict,
        "downgraded_from_paper_discrepancy": downgraded,
        "paper_discrepancy_certified": paper_disc_certified and not vetoed,
        "reasons": reasons,
        "path": str(vp),
    }
