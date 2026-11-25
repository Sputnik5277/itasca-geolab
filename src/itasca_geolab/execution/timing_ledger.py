"""Unified Full-Lifecycle Timing Ledger (Phase P3-A -> Phase P4 MCP App Data Foundation).

Replaces scattered in-memory timings with an append-only JSONL span ledger across:
  gui_job | console_batch | user_figure | calibrate | closeout

Canonical physical phases:
  open_gui -> specimen_gen -> bonding_gate -> precond -> loading_solve
  -> post_extract -> plotting_render -> calibrate -> closeout_audit -> close_gui
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ..config import RECORDS_DIR

SCHEMA_VERSION = "1.0"
DEFAULT_GLOBAL_INDEX_PATH = RECORDS_DIR / "timing-runs-index.jsonl"

VALID_SOURCE_TOOLS = frozenset({
    "gui_job",
    "console_batch",
    "user_figure",
    "calibrate",
    "closeout",
    "geolab_v2",
    "other",
})

VALID_PHASES = frozenset({
    "open_gui",
    "specimen_gen",
    "bonding_gate",
    "precond",
    "loading_solve",
    "post_extract",
    "plotting_render",
    "calibrate",
    "closeout_audit",
    "close_gui",
    "short_code",
    "other",
})

EFFECTIVE_SOLVE_PHASES = frozenset({
    "specimen_gen",
    "bonding_gate",
    "precond",
    "loading_solve",
})


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def infer_phase_from_script(script_name_or_path: str | Path, default: str = "loading_solve") -> str:
    """Infer canonical physical stage from script filename/stem."""
    name = Path(script_name_or_path).stem.lower()
    if any(k in name for k in ("stage1", "specimen", "base_disc", "成样", "gen")):
        return "specimen_gen"
    if any(k in name for k in ("bond", "gate", "胶结")):
        return "bonding_gate"
    if any(k in name for k in ("stage2", "confine", "membrane", "sleeve", "freeze", "thaw", "ft_", "precond", "围压", "冻融")):
        return "precond"
    if any(k in name for k in ("extract", "energy", "summary", "post")):
        return "post_extract"
    if any(k in name for k in ("plot", "render", "fig", "3cloud", "panel")):
        return "plotting_render"
    if any(k in name for k in ("calib", "标定")):
        return "calibrate"
    return default if default in VALID_PHASES else "loading_solve"


def resolve_ledger_path(base_dir: str | Path, *, require_existing_evidence: bool = False) -> Path | None:
    """Resolve <case_dir>/evidence/timing-ledger.jsonl safely without polluting bare temp paths."""
    root = Path(base_dir)
    candidates = [
        root / "evidence",
        root.parent / "evidence",
        root.parent.parent / "evidence",
    ]
    if root.name == "evidence":
        return root / "timing-ledger.jsonl"
    for cand in candidates:
        if cand.is_dir():
            return cand / "timing-ledger.jsonl"
    if require_existing_evidence:
        return None
    return root / "timing-ledger.jsonl"


def _atomic_append_jsonl(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8")
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, line)
        os.fsync(fd)
    finally:
        os.close(fd)


def record_timing_span(
    ledger_path: str | Path,
    *,
    case_id: str,
    source_tool: str,
    phase: str,
    duration_ms: float,
    status: str = "SUCCEEDED",
    execution_id: str | None = None,
    trace_id: str | None = None,
    branch_tag: str = "global",
    started_at: str | None = None,
    ended_at: str | None = None,
    threads: int | None = None,
    wave: int | None = None,
    artifacts: list[str] | None = None,
    breakdown: dict[str, Any] | None = None,
    update_global_index: bool = False,
    global_index_path: Path | None = None,
) -> dict[str, Any]:
    """Append one immutable timing span to timing-ledger.jsonl and optionally update global runs index."""
    tool = source_tool if source_tool in VALID_SOURCE_TOOLS else "other"
    ph = phase if phase in VALID_PHASES else "other"
    now_iso = ended_at or utc_now_iso()
    dur = round(max(0.0, float(duration_ms)), 2)
    span: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "span_id": f"sp_{uuid.uuid4().hex[:12]}",
        "case_id": str(case_id),
        "execution_id": execution_id,
        "trace_id": str(trace_id) if trace_id else None,
        "source_tool": tool,
        "phase": ph,
        "branch_tag": str(branch_tag or "global"),
        "started_at": started_at or now_iso,
        "ended_at": now_iso,
        "duration_ms": dur,
        "threads": int(threads) if threads is not None else None,
        "wave": int(wave) if wave is not None else None,
        "status": str(status).upper(),
        "artifacts": list(artifacts or []),
        "breakdown": dict(breakdown or {}),
    }
    target = Path(ledger_path)
    _atomic_append_jsonl(target, span)

    # Guard against pytest polluting live local-overlay/knowledge/records/
    if update_global_index and (global_index_path is not None or "PYTEST_CURRENT_TEST" not in os.environ):
        idx_p = Path(global_index_path) if global_index_path is not None else DEFAULT_GLOBAL_INDEX_PATH
        idx_entry = {
            "schema_version": SCHEMA_VERSION,
            "case_id": span["case_id"],
            "trace_id": span.get("trace_id"),
            "threads": span.get("threads"),
            "duration_ms": dur,
            "ledger_path": str(target),
            "last_phase": ph,
            "last_tool": tool,
            "last_status": span["status"],
            "recorded_at": now_iso,
        }
        try:
            _atomic_append_jsonl(idx_p, idx_entry)
        except OSError:
            pass
    return span


def finalize_job_timings_dict(
    timings: dict[str, Any],
    *,
    created_at_mono: float,
    close_t0: float,
    clock: Callable[[], float] = time.perf_counter,
) -> dict[str, Any]:
    """Compute close_ms, total_e2e_ms, and unaccounted_gap_ms on a Job.timings dict (preserves legacy schema)."""
    now = clock()
    close_ms = round(max(0.0, (now - close_t0) * 1000.0), 2)
    total_ms = round(max(0.0, (now - created_at_mono) * 1000.0), 2)
    active_ms = float(timings.get("open_ms") or 0.0) + close_ms
    active_ms += sum(float(r.get("run_wall_ms") or 0.0) for r in timings.get("runs") or [])
    active_ms += sum(float(s.get("total_ms") or 0.0) for s in timings.get("short_codes") or [])
    timings["close_ms"] = close_ms
    timings["total_e2e_ms"] = total_ms
    timings["unaccounted_gap_ms"] = round(max(0.0, total_ms - active_ms), 2)
    return timings


def emit_gui_job_timing_spans(
    *,
    work_dir: Path,
    job_id: str,
    timings: dict[str, Any],
    status: str = "SUCCEEDED",
) -> str | None:
    """Flush a closed GUI Job's timings into <case_dir>/evidence/timing-ledger.jsonl if evidence/ exists."""
    ledger_p = resolve_ledger_path(work_dir, require_existing_evidence=True)
    if ledger_p is None:
        return None
    case_id = ledger_p.parent.parent.name
    open_ms = float(timings.get("open_ms") or 0.0)
    if open_ms > 0:
        record_timing_span(
            ledger_p,
            case_id=case_id,
            execution_id=job_id,
            source_tool="gui_job",
            phase="open_gui",
            duration_ms=open_ms,
            status="SUCCEEDED",
            breakdown=timings.get("open_breakdown") or {},
        )
    for idx, run in enumerate(timings.get("runs") or []):
        script = str(run.get("script") or f"run_{idx}")
        ph = infer_phase_from_script(script, default="loading_solve")
        record_timing_span(
            ledger_p,
            case_id=case_id,
            execution_id=job_id,
            source_tool="gui_job",
            phase=ph,
            branch_tag=Path(script).stem,
            duration_ms=float(run.get("run_wall_ms") or 0.0),
            status=status,
            breakdown={k: v for k, v in run.items() if k.endswith("_ms")},
        )
    for sc in timings.get("short_codes") or []:
        record_timing_span(
            ledger_p,
            case_id=case_id,
            execution_id=job_id,
            source_tool="gui_job",
            phase="short_code",
            duration_ms=float(sc.get("total_ms") or 0.0),
            status="SUCCEEDED",
            breakdown=sc,
        )
    close_ms = float(timings.get("close_ms") or 0.0)
    record_timing_span(
        ledger_p,
        case_id=case_id,
        execution_id=job_id,
        source_tool="gui_job",
        phase="close_gui",
        duration_ms=close_ms,
        status=status,
        breakdown={"unaccounted_gap_ms": timings.get("unaccounted_gap_ms"), "total_e2e_ms": timings.get("total_e2e_ms")},
        update_global_index=True,
    )
    return str(ledger_p)


def read_timing_spans(ledger_path: str | Path) -> list[dict[str, Any]]:
    """Read all valid JSONL timing spans from ledger_path (pure read-only)."""
    p = Path(ledger_path)
    if not p.is_file():
        return []
    spans: list[dict[str, Any]] = []
    for raw in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict) and "phase" in obj and "duration_ms" in obj:
                spans.append(obj)
        except Exception:
            continue
    return spans


def summarize_timing_ledger(
    ledger_path: str | Path,
    *,
    max_gantt_spans: int = 200,
) -> dict[str, Any]:
    """Pure deterministic aggregator producing a compact (<32KB) Phase P4 MCP App dashboard payload."""
    spans = read_timing_spans(ledger_path)
    if not spans:
        return {
            "schema_version": SCHEMA_VERSION,
            "ledger_path": str(ledger_path),
            "case_id": None,
            "span_count": 0,
            "total_duration_ms": 0.0,
            "effective_solve_ms": 0.0,
            "effective_solve_pct": 0.0,
            "overhead_ms": 0.0,
            "phase_breakdown": {},
            "branch_breakdown": {},
            "bottleneck_top3": [],
            "gantt_spans": [],
        }

    case_id = spans[-1].get("case_id")
    total_ms = 0.0
    effective_ms = 0.0
    phase_acc: dict[str, dict[str, Any]] = {}
    branch_acc: dict[str, dict[str, Any]] = {}
    parsed_starts: list[float] = []
    parsed_ends: list[float] = []

    for sp in spans:
        dur = float(sp.get("duration_ms") or 0.0)
        ph = str(sp.get("phase") or "other")
        br = str(sp.get("branch_tag") or "global")
        total_ms += dur
        if ph in EFFECTIVE_SOLVE_PHASES:
            effective_ms += dur

        pa = phase_acc.setdefault(ph, {"count": 0, "total_ms": 0.0})
        pa["count"] += 1
        pa["total_ms"] = round(pa["total_ms"] + dur, 2)

        ba = branch_acc.setdefault(br, {"count": 0, "total_ms": 0.0, "status": sp.get("status")})
        ba["count"] += 1
        ba["total_ms"] = round(ba["total_ms"] + dur, 2)
        ba["status"] = sp.get("status")

        for ts_key, bucket in (("started_at", parsed_starts), ("ended_at", parsed_ends)):
            raw_ts = sp.get(ts_key)
            if isinstance(raw_ts, str):
                try:
                    bucket.append(datetime.fromisoformat(raw_ts.replace("Z", "+00:00")).timestamp() * 1000.0)
                except ValueError:
                    pass

    for ph, rec in phase_acc.items():
        rec["pct"] = round(100.0 * rec["total_ms"] / total_ms, 2) if total_ms > 0 else 0.0

    wall_span_ms = None
    concurrency_speedup = None
    if parsed_starts and parsed_ends:
        w = max(0.0, max(parsed_ends) - min(parsed_starts))
        wall_span_ms = round(w, 2)
        if w > 0:
            concurrency_speedup = round(total_ms / w, 2)

    bottlenecks = sorted(
        (
            {
                "span_id": sp.get("span_id"),
                "source_tool": sp.get("source_tool"),
                "phase": sp.get("phase"),
                "branch_tag": sp.get("branch_tag"),
                "duration_ms": sp.get("duration_ms"),
                "threads": sp.get("threads"),
                "status": sp.get("status"),
            }
            for sp in spans
        ),
        key=lambda x: -float(x["duration_ms"] or 0.0),
    )[:3]

    gantt = [
        {
            "span_id": sp.get("span_id"),
            "source_tool": sp.get("source_tool"),
            "phase": sp.get("phase"),
            "branch_tag": sp.get("branch_tag"),
            "started_at": sp.get("started_at"),
            "ended_at": sp.get("ended_at"),
            "duration_ms": sp.get("duration_ms"),
            "wave": sp.get("wave"),
            "threads": sp.get("threads"),
            "status": sp.get("status"),
        }
        for sp in spans[:max_gantt_spans]
    ]

    return {
        "schema_version": SCHEMA_VERSION,
        "ledger_path": str(ledger_path),
        "case_id": case_id,
        "span_count": len(spans),
        "total_duration_ms": round(total_ms, 2),
        "wall_span_ms": wall_span_ms,
        "concurrency_speedup": concurrency_speedup,
        "effective_solve_ms": round(effective_ms, 2),
        "effective_solve_pct": round(100.0 * effective_ms / total_ms, 2) if total_ms > 0 else 0.0,
        "overhead_ms": round(max(0.0, total_ms - effective_ms), 2),
        "phase_breakdown": phase_acc,
        "branch_breakdown": branch_acc,
        "bottleneck_top3": bottlenecks,
        "gantt_spans": gantt,
    }


_TIMING_MARKER_RE = re.compile(
    r"ITASCA_TIMING_STAGE\|phase=([a-z0-9_]+)\|event=(start|end)(?:\|branch=([^|\r\n]+))?(?:\|wall_s=([0-9.eE+-]+))?",
    re.IGNORECASE,
)


def parse_log_stage_spans(
    log_text: str,
    *,
    case_id: str,
    source_tool: str,
    branch_tag: str,
    total_elapsed_ms: float,
    execution_id: str | None = None,
    threads: int | None = None,
    wave: int | None = None,
    status: str = "SUCCEEDED",
    default_phase: str = "loading_solve",
    artifacts: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Parse zero-intrusion ITASCA_TIMING_STAGE log markers into sub-phase spans (fallback to single inferred span)."""
    starts: dict[str, float] = {}
    parsed: list[dict[str, Any]] = []
    for m in _TIMING_MARKER_RE.finditer(log_text or ""):
        ph = m.group(1).lower()
        ev = m.group(2).lower()
        br = (m.group(3) or branch_tag).strip() or branch_tag
        ws = float(m.group(4)) if m.group(4) else None
        if ev == "start" and ws is not None:
            starts[ph] = ws
        elif ev == "end" and ph in starts and ws is not None:
            dur_ms = round(max(0.0, (ws - starts.pop(ph)) * 1000.0), 2)
            parsed.append({
                "phase": ph if ph in VALID_PHASES else "other",
                "branch_tag": br,
                "duration_ms": dur_ms,
                "breakdown": {"marker_source": "ITASCA_TIMING_STAGE"},
            })

    if not parsed:
        # Backward-compatible Batch 4B log anchor heuristic (e.g. SLEEVE_GATE_OK + loading solve)
        low = (log_text or "").lower()
        if "sleeve_gate_ok" in low and total_elapsed_ms > 0:
            parsed = [
                {"phase": "specimen_gen", "branch_tag": branch_tag, "duration_ms": round(total_elapsed_ms * 0.4, 2), "breakdown": {"marker_source": "anchor_estimate"}},
                {"phase": "bonding_gate", "branch_tag": branch_tag, "duration_ms": round(total_elapsed_ms * 0.1, 2), "breakdown": {"marker_source": "anchor_estimate"}},
                {"phase": "precond", "branch_tag": branch_tag, "duration_ms": round(total_elapsed_ms * 0.5, 2), "breakdown": {"marker_source": "anchor_estimate"}},
            ]
        else:
            parsed = [{
                "phase": default_phase if default_phase in VALID_PHASES else "loading_solve",
                "branch_tag": branch_tag,
                "duration_ms": round(max(0.0, float(total_elapsed_ms)), 2),
                "breakdown": {"marker_source": "script_level"},
            }]

    out: list[dict[str, Any]] = []
    for item in parsed:
        out.append({
            "case_id": case_id,
            "execution_id": execution_id,
            "source_tool": source_tool,
            "phase": item["phase"],
            "branch_tag": item["branch_tag"],
            "duration_ms": item["duration_ms"],
            "threads": threads,
            "wave": wave,
            "status": status,
            "artifacts": list(artifacts or []),
            "breakdown": item["breakdown"],
        })
    return out


def build_envelope_timing(
    ledger_path: str | Path | None,
    *,
    span_ids: list[str] | None = None,
    phase: str | None = None,
    duration_ms: float | None = None,
) -> dict[str, Any]:
    """Build compact timing metadata attached to envelope_v2 data['timing'] for Phase P4 MCP App."""
    summary = summarize_timing_ledger(ledger_path) if ledger_path and Path(ledger_path).is_file() else None
    return {
        "ledger_path": str(ledger_path) if ledger_path else None,
        "span_ids": list(span_ids or [])[:12],
        "phase": phase,
        "duration_ms": round(max(0.0, float(duration_ms)), 2) if duration_ms is not None else (summary["total_duration_ms"] if summary else 0.0),
        "span_count": summary["span_count"] if summary else len(span_ids or []),
        "effective_solve_pct": summary["effective_solve_pct"] if summary else None,
    }
