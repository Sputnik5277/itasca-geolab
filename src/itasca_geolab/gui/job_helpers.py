"""Pure stateless contract, receipt, workflow-todo, and ownership-guard helpers sliced from gui_job.py."""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

from .gui_workflow import RUNTIME
from ..case_closeout import _validate_results_summary
from ..terminology import canonical_error_code
from ..workflow_recovery import error_recovery, job_recovery, safe_recovery


def _build_workflow_todo(job: Job, receipt: dict | None = None) -> list[dict]:
    rec = receipt if receipt is not None else job.receipt
    pres_ok = bool(((rec or {}).get("presentation") or {}).get("state") == "visible") or bool(job.saved_project)
    has_run = (
        bool(job.timings.get("runs"))
        or job.short_code_executed
        or bool(job.saved_model)
        or bool(job.case_root)
        or bool((rec or {}).get("result_completed"))
    )
    has_ctx = (
        job.state in {"running", "gui_plotting", "completed", "presentation_failed", "close_pending", "closed"}
        or bool(job.case_phase)
        or has_run
    )
    s1 = "done" if has_ctx else ("in_progress" if job.state == "ready" else "pending")
    s2 = (
        "done"
        if (job.state in {"gui_plotting", "completed", "presentation_failed"} or (job.state in {"close_pending", "closed"} and has_run))
        else ("in_progress" if job.state == "running" else ("failed" if job.state == "failed" else "pending"))
    )
    s3 = (
        "done"
        if (job.state in {"gui_plotting", "completed", "presentation_failed", "close_pending", "closed"} and has_run)
        else ("in_progress" if job.state == "running" else "pending")
    )
    s4 = (
        "done"
        if (job.state in {"completed", "close_pending", "closed"} and (pres_ok or job.live_plot_preset in {"3cloud", "mode_b"}))
        else ("failed" if job.state == "presentation_failed" else ("in_progress" if job.state in {"completed", "gui_plotting"} else "pending"))
    )
    s5 = "done" if job.state == "closed" else ("in_progress" if job.state in {"completed", "close_pending"} else "pending")
    return [
        {"step": "1_context_retrieval", "label": "BM25 / 4-Store / Official Recipes Retrieval", "status": s1},
        {"step": "2_code_solve", "label": "Native Template / Module Solve", "status": s2},
        {"step": "3_monitor_history", "label": "Status & Read-only History Check", "status": s3},
        {"step": "4_plot_mode_b", "label": "Native 2400x1600 Plot & .p3prj Verify", "status": s4},
        {"step": "5_case_closeout", "label": "Closeout Conservation & 4-Store Writeback", "status": s5},
    ]


def _record_state_delta(job: Job, new_status: str, detail: str | None = None) -> dict:
    prev = job.last_reported_state
    changed = prev != new_status
    if changed:
        job.transition_seq += 1
    delta = {
        "seq": job.transition_seq,
        "changed": changed,
        "from_state": prev,
        "to_state": new_status,
        "summary": detail or (f"{prev or 'none'} -> {new_status}" if changed else f"steady:{new_status}"),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    job.last_reported_state = new_status
    job.last_delta = delta
    return delta


def _error_envelope(code: str, message: str, details: dict | None = None) -> dict:
    """An error dict that keeps the legacy code and adds the canonical one.

    ``code`` stays the string callers branch on; the canonical, domain-prefixed
    spelling is published alongside it so a caller can migrate without a flag
    day. A code already carrying a prefix is returned unchanged.
    """
    error: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        error["details"] = details
    canonical = canonical_error_code(code)
    if canonical != code:
        error["canonical_code"] = canonical
        if details is not None:
            error.setdefault("details", {})["canonical_code"] = canonical
    error.setdefault("details", {})["recovery"] = safe_recovery(error_recovery, code, details)
    return error


def _receipt(job: Job) -> dict | None:
    try:
        return json.loads((job.directory / "run.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _tail_bridge_error(product: str, port: int | str, *, log_root: Path | None = None, max_bytes: int = 32768) -> str | None:
    """Read the last exception/error tail from the local Bridge log without loading huge logs."""
    root = log_root or (RUNTIME / "logs")
    log_path = root / f"{product}-bridge-{port}-gui-v2.log"
    if not log_path.is_file():
        return None
    try:
        with log_path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - max_bytes), os.SEEK_SET)
            chunk = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    lines = [ln.strip() for ln in chunk.splitlines() if ln.strip()]
    if not lines:
        return None
    for idx in range(len(lines) - 1, -1, -1):
        low = lines[idx].lower()
        if any(tok in low for tok in ("traceback (most recent", "assertionerror:", "valueerror:", "runtimeerror:", "syntaxerror:", "error - ")):
            tail = " | ".join(lines[idx:][-6:])
            return tail[-600:]
    return None


def _receipt_task_id(receipt: dict | None) -> str | None:
    if not receipt:
        return None
    task_id = receipt.get("task_id")
    if not task_id:
        submit = (receipt.get("steps") or {}).get("submit") or {}
        task_id = (submit.get("task_id") or (submit.get("data") or {}).get("task_id")
                   or ((submit.get("error") or {}).get("details") or {}).get("task_id"))
    return str(task_id) if task_id else None


def _wait_timeout_evidence(error: str, product: str, port: int, expected_pid: int) -> dict | None:
    match = re.search(r"STOP_RESULT\s+(\{.*\})", error)
    if not match:
        return None
    try:
        evidence = json.loads(match.group(1))
    except ValueError:
        return None
    failures = evidence.get("Failures")
    if (not isinstance(failures, list)
            or evidence.get("Product") != product
            or evidence.get("Legacy") is not False
            or evidence.get("Ok") is not False):
        return None
    running = re.findall(r"proc\s+(\S+)\s+STILL_RUNNING\s+pid=(\d+)", error, re.MULTILINE)
    owned = [(name, identifier) for name, identifier in running if int(identifier) == expected_pid]
    if (len(owned) != 1
            or f"{owned[0][0]} still running" not in failures
            or f"{product} port {port} still listening" not in failures):
        return None
    return evidence


def should_dispatch_gui_stop(route: dict[str, Any], *, keep_gui_open: bool = False) -> tuple[bool, str]:
    """Resident GUI guard (Batch 4B Pitfall 9): never kill a reused/external GUI or a GUI explicitly kept open."""
    if keep_gui_open:
        return False, "kept_open_by_request"
    if not bool((route or {}).get("started")):
        return False, "reused_external_resident_gui"
    return True, "owned_gui_stop_allowed"


def _stop_result_payload(output: str) -> dict | None:
    match = re.search(r"STOP_RESULT\s+(\{.*\})", output)
    if not match:
        return None
    try:
        return json.loads(match.group(1))
    except ValueError:
        return None


def _stop_success_evidence(output: str, product: str, port: int, expected_pid: int) -> dict | None:
    stop_result = _stop_result_payload(output)
    if not isinstance(stop_result, dict):
        return None
    failures = stop_result.get("Failures")
    if (not isinstance(failures, list) or failures
            or stop_result.get("Product") != product
            or stop_result.get("Legacy") is not False
            or stop_result.get("Ok") is not True):
        return None
    if not re.search(
            rf"proc\s+{re.escape(product)}900_gui\s+CLOSED\s+pid={expected_pid}\b",
            output, re.MULTILINE):
        return None
    if not re.search(rf"port\s+{port}\s+FREE\b", output, re.MULTILINE):
        return None
    return stop_result


def _verify_completed(job: Job, receipt: dict | None) -> None:
    status = ((receipt or {}).get("steps") or {}).get("status") or {}
    if status.get("task_status") != "completed":
        raise RuntimeError("Task completion was not verified")
    if job.task_id and _receipt_task_id(receipt) != job.task_id:
        raise RuntimeError("Task completion was not verified")
    final_png = job.directory / "final.png"
    if final_png.exists() and not final_png.stat().st_size:
        raise RuntimeError("Final export was empty")
    from ..case_closeout import _validate_results_summary

    for summary_path in (job.directory / "outputs" / "results_summary.json", job.directory / "results_summary.json"):
        if summary_path.is_file():
            try:
                _validate_results_summary(summary_path)
            except ValueError as exc:
                raise RuntimeError(str(exc)) from exc
            break
