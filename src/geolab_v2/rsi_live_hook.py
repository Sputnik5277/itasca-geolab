"""Live RSI failure-cluster ledger hook & parallel auditor_verdict.v1 hard veto."""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

NON_FORMAL_CASE_RE = re.compile(r"(?:^(?:cmp[_-]|smoke[_-]|pytest|test[_-]|tmp)|(?:_test|_smoke|_probe)$)", re.IGNORECASE)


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
    force_allow_test: bool = False,
    trigger_rsi_async: bool = False,
) -> dict[str, Any]:
    """Append a structured failure record to failure_cluster_ledger.jsonl (auto-skips cmp_/smoke_/pytest)."""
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

    headline = ""
    for ln in (error_text or "").splitlines():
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
        "headline": headline,
        "error_tail": str(error_text or "")[-400:],
    }
    with ledger_p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    if trigger_rsi_async:
        def _bg() -> None:
            try:
                from .rsi_promoter import run_cycle
                run_cycle(runtime_dir=rdir)
            except Exception:
                pass
        threading.Thread(target=_bg, daemon=True, name="rsi-live-eval").start()

    return {"recorded": True, "ledger_path": str(ledger_p), "record": rec}


def evaluate_auditor_verdict(case_dir: str | Path) -> dict[str, Any]:
    """Read and enforce evidence/auditor_verdict.json (auditor_verdict.v1) one-vote veto."""
    cdir = Path(case_dir)
    vp = cdir / "evidence" / "auditor_verdict.json"
    if not vp.is_file():
        return {"checked": False, "present": False, "vetoed": False, "reasons": []}
    try:
        doc = json.loads(vp.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"checked": True, "present": True, "vetoed": True, "reasons": [f"auditor_verdict_parse_error:{exc}"]}

    reasons: list[str] = []
    if str(doc.get("schema_version") or "") != "auditor_verdict.v1":
        reasons.append(f"invalid_auditor_schema:{doc.get('schema_version')!r}")
    verdict = str(doc.get("verdict") or "").strip().upper()
    if verdict == "BLOCKING_FAIL":
        reasons.append("auditor_verdict:BLOCKING_FAIL")
    elif verdict != "PASS":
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
    return {
        "checked": True,
        "present": True,
        "vetoed": len(reasons) > 0,
        "verdict": verdict,
        "reasons": reasons,
        "path": str(vp),
    }
