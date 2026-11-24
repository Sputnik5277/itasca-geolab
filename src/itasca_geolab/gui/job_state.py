"""Job state model, progress file persistence & timing-ledger bridges sliced from gui_job.py."""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import gui_job as _gj
from .job_helpers import _build_workflow_todo, _receipt, _receipt_task_id, _record_state_delta, _verify_completed
from ..workflow_recovery import job_recovery, safe_recovery


@dataclass
class Job:
    id: str
    url: str
    route: dict
    directory: Path
    job_type: str = "auto"
    state: str = "ready"
    runner: asyncio.Task | None = None
    receipt: dict | None = None
    error: str | None = None
    task_id: str | None = None
    case_phase: str | None = None
    close_evidence: dict | None = None
    saved_project: str | None = None
    saved_model: str | None = None
    phase_history: list[dict] = field(default_factory=list)
    short_code_executed: bool = False
    live_plot_preset: str | None = None
    case_root: str | None = None
    last_reported_state: str | None = None
    transition_seq: int = 0
    last_delta: dict | None = None
    created_at_mono: float = field(default_factory=lambda: _gj._timing_clock())
    timings: dict = field(default_factory=lambda: {
        "open_ms": 0.0,
        "open_breakdown": {},
        "runs": [],
        "short_codes": [],
        "close_ms": None,
        "total_e2e_ms": None,
        "unaccounted_gap_ms": None,
    })

    def view(self) -> dict:
        receipt = self.receipt
        if receipt is None and self.state == "running":
            try:
                receipt = json.loads((self.directory / "run.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
        t_snap = dict(self.timings)
        t_snap["live_elapsed_ms"] = round(max(0.0, (_gj._timing_clock() - self.created_at_mono) * 1000.0), 2)
        delta_snap = dict(self.last_delta) if self.last_delta else {
            "seq": self.transition_seq,
            "changed": False,
            "from_state": self.last_reported_state,
            "to_state": self.state,
            "summary": f"steady:{self.state}",
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        }
        view = {
            "job_id": self.id, "job_type": self.job_type, "state": self.state, "product": self.route["product"],
            "owns_gui": self.route["started"], "directory": str(self.directory),
            "task_id": self.task_id or _receipt_task_id(receipt),
            "receipt": receipt, "error": self.error,
            "close_evidence": self.close_evidence,
            "saved_project": self.saved_project,
            "saved_model": self.saved_model,
            "result_completed": bool(receipt and receipt.get("result_completed")),
            "presentation": (receipt or {}).get("presentation"),
            "artifact_verification": (receipt or {}).get("artifact_verification", {"status": "unknown", "reason": "no_task_bound_verification"}),
            "bridge_instance": self.route["instance"],
            "phase_history": self.phase_history,
            "workflow_todo": _build_workflow_todo(self, receipt),
            "state_delta": delta_snap,
            "timings": t_snap,
        }

        if self.state == "completed":
            view["recommended_next_tools"] = ["itasca_history_read", "itasca_user_figure"]
            has_valid_summary = bool(view.get("result_completed")) or bool(self.saved_project)
            view["pareto_evaluation"] = {
                "hard_gate_100_passed": has_valid_summary,
                "pareto_knee_reached": has_valid_summary,
                "pareto_target_band": "55-65%",
                "stop_directive": "STOP_RE_SOLVING" if has_valid_summary else "VERIFY_SUMMARY_BEFORE_PROCEEDING",
            }
        for summary_candidate in (
            self.directory / "outputs" / "results_summary.json",
            self.directory / "results_summary.json",
        ):
            if summary_candidate.is_file():
                try:
                    s_data = json.loads(summary_candidate.read_text(encoding="utf-8"))
                    if isinstance(s_data, dict) and isinstance(s_data.get("stage_timings_sec"), dict):
                        view["stage_timings_sec"] = s_data["stage_timings_sec"]
                        break
                except Exception:
                    pass
        view["disk_diagnostics"] = _collect_sav_diagnostics(self.directory, getattr(self, "case_root", None))
        view["recovery"] = safe_recovery(job_recovery, view, local_session=True)
        return view


def _collect_sav_diagnostics(
    directory: Path,
    case_root: str | None = None,
    *,
    small_threshold_bytes: int = 262_144,
) -> dict:
    """Zero-side-effect SAV byte fingerprint for gui_job(status) (closes S-03 P6)."""
    roots: list[Path] = []
    for cand in (directory, directory / "outputs", Path(case_root) if case_root else None):
        if cand is not None and cand.is_dir() and cand not in roots:
            roots.append(cand)
    savs: list[tuple[float, int, Path]] = []
    seen: set[Path] = set()
    for r in roots:
        try:
            for p in r.glob("*.sav"):
                rp = p.resolve()
                if rp in seen or not p.is_file():
                    continue
                seen.add(rp)
                st = p.stat()
                savs.append((st.st_mtime, st.st_size, p))
        except OSError:
            continue
    if not savs:
        return {"sav_count": 0, "latest_sav": None, "small_sav_warning": False}
    savs.sort(key=lambda item: item[0], reverse=True)
    mtime, sz, latest = savs[0]
    return {
        "sav_count": len(savs),
        "latest_sav": {
            "path": str(latest),
            "bytes": sz,
            "mtime_age_s": round(max(0.0, time.time() - mtime), 1),
        },
        "small_sav_warning": sz < small_threshold_bytes,
    }


def _emit_live_gui_span(job: Job, *, phase: str, duration_ms: float, branch_tag: str = "global", status: str = "SUCCEEDED", breakdown: dict | None = None, log_text: str = "") -> None:
    """Append real-time span(s) to <case_dir>/evidence/timing-ledger.jsonl during open/run so crashes never lose earlier stages."""
    try:
        from ..execution.timing_ledger import parse_log_stage_spans, record_timing_span, resolve_ledger_path
        ledger_p = resolve_ledger_path(job.directory.parent, require_existing_evidence=True)
        if ledger_p is None:
            return
        cid = ledger_p.parent.parent.name
        if log_text:
            for sp in parse_log_stage_spans(
                log_text, case_id=cid, source_tool="gui_job", branch_tag=branch_tag,
                total_elapsed_ms=duration_ms, execution_id=job.id, status=status, default_phase=phase,
            ):
                record_timing_span(ledger_p, **sp)
        else:
            record_timing_span(
                ledger_p, case_id=cid, execution_id=job.id, source_tool="gui_job",
                phase=phase, branch_tag=branch_tag, duration_ms=duration_ms, status=status, breakdown=breakdown,
            )
    except Exception:
        pass


def _finalize_close_timings(job: Job, close_t0: float) -> None:
    from ..execution.timing_ledger import emit_gui_job_timing_spans, finalize_job_timings_dict

    finalize_job_timings_dict(
        job.timings,
        created_at_mono=job.created_at_mono,
        close_t0=close_t0,
        clock=_gj._timing_clock,
    )
    try:
        emit_gui_job_timing_spans(
            work_dir=job.directory.parent,
            job_id=job.id,
            timings=job.timings,
            status="SUCCEEDED" if job.state == "closed" else "FAILED",
        )
    except Exception:
        pass


def _write_progress(
    job: Job,
    *,
    status: str,
    detail: str | None = None,
    extra: dict | None = None,
) -> Path:
    delta = _record_state_delta(job, status, detail)
    payload = {
        "job_id": job.id,
        "product": job.route["product"],
        "state": job.state,
        "status": status,
        "case_phase": job.case_phase,
        "task_id": job.task_id,
        "live_plot_preset": job.live_plot_preset,
        "updated_at": delta["updated_at"],
        "elapsed_s": round(max(0.0, _gj._timing_clock() - job.created_at_mono), 3),
        "detail": detail,
        "workflow_todo": _build_workflow_todo(job),
        "state_delta": delta,
        "extra": extra or {},
    }
    out = job.directory / "progress.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out
