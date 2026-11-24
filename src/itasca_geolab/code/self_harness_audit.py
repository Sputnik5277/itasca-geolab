"""Read-only deterministic RSI self-harness audit (failure clustering + Signal Quality Gate + wall-clock ledger)."""
from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any, Sequence

from .failure_cluster_ledger import evaluate_signal_quality_gate, scan_paths_to_cluster_ledger

DEFAULT_WORK_ROOT = Path(r"D:\CodexSidecars\work")
DEFAULT_OWN_CASES_ROOT = Path(r"D:\CodexSidecars\itasca-mcp\own-library\cases")


def _parse_iso_ts(raw: Any) -> float | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        return datetime.datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def _summarize_timing_ledgers(ledger_paths: Sequence[Path]) -> dict[str, Any]:
    wall_s = 0.0
    solve_s = 0.0
    span_cnt = 0
    scanned: list[str] = []
    for lp in ledger_paths:
        if not lp.is_file():
            continue
        scanned.append(str(lp))
        timestamps: list[float] = []
        file_total_s = 0.0
        for ln in lp.read_text(encoding="utf-8", errors="replace").splitlines():
            if not ln.strip():
                continue
            try:
                obj = json.loads(ln)
            except Exception:
                continue
            span_cnt += 1
            dur = float(obj.get("duration_sec") or (float(obj.get("duration_ms") or 0.0) / 1000.0))
            file_total_s += max(0.0, dur)
            phase = str(obj.get("phase") or "").lower()
            if "solve" in phase or phase in ("run", "loading", "consolidation", "servo"):
                solve_s += max(0.0, dur)
            ts = _parse_iso_ts(obj.get("ts") or obj.get("recorded_at") or obj.get("ended_at") or obj.get("started_at"))
            if ts is not None:
                timestamps.append(ts)
        if len(timestamps) >= 2:
            ts_sorted = sorted(timestamps)
            active_wall = sum(
                (ts_sorted[k] - ts_sorted[k - 1])
                for k in range(1, len(ts_sorted))
                if 0.0 <= (ts_sorted[k] - ts_sorted[k - 1]) <= 1800.0
            )
            wall_s += max(active_wall, file_total_s)
        else:
            wall_s += file_total_s

    overhead_s = max(0.0, wall_s - solve_s)
    eff_pct = round((solve_s / wall_s) * 100.0, 1) if wall_s > 1e-9 else 0.0
    return {
        "wall_clock_min": round(wall_s / 60.0, 2),
        "effective_solve_min": round(solve_s / 60.0, 2),
        "overhead_loss_min": round(overhead_s / 60.0, 2),
        "wall_effective_pct": eff_pct,
        "ledger_spans": span_cnt,
        "ledgers_scanned": scanned,
    }


def _auto_discover_artifacts(
    roots: Path | Sequence[Path], *, limit: int = 16, log_limit: int = 24
) -> tuple[list[Path], list[Path]]:
    root_list = [roots] if isinstance(roots, Path) else list(roots)
    raw_ledgers: list[Path] = []
    raw_logs: list[Path] = []
    for rt in root_list:
        if not rt.is_dir():
            continue
        raw_ledgers.extend(rt.glob("*/evidence/timing-ledger.jsonl"))
        raw_ledgers.extend(rt.glob("*/outputs/**/timing-ledger.jsonl"))
        raw_logs.extend(rt.glob("*/evidence/*.log"))
        raw_logs.extend(rt.glob("*/evidence/*.tsv"))
        raw_logs.extend(rt.glob("*/outputs/**/*.log"))
    ledgers = sorted(set(raw_ledgers), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
    logs = sorted(set(raw_logs), key=lambda p: p.stat().st_mtime, reverse=True)[:log_limit]
    return logs, ledgers


def run_self_harness_audit(
    *,
    scan_paths: Sequence[str | Path] | None = None,
    timing_ledgers: Sequence[str | Path] | None = None,
    proposal_text: str | None = None,
    auto_discover_work_root: str | Path | None = None,
) -> dict[str, Any]:
    """Pure read-only, deterministic RSI audit combining zero-FP clustering, Signal Quality Gate, and timing visibility."""
    logs: list[Path] = [Path(p) for p in (scan_paths or [])]
    ledgers: list[Path] = [Path(p) for p in (timing_ledgers or [])]
    if scan_paths is None and timing_ledgers is None:
        roots = [Path(auto_discover_work_root)] if auto_discover_work_root else [DEFAULT_OWN_CASES_ROOT, DEFAULT_WORK_ROOT]
        logs, ledgers = _auto_discover_artifacts(roots)

    ledger = scan_paths_to_cluster_ledger(logs)
    import re as _re
    _spin_roots = [Path(auto_discover_work_root)] if auto_discover_work_root else [DEFAULT_OWN_CASES_ROOT]
    _spin_hits: list[str] = []
    for _rt in _spin_roots:
        if not _rt.is_dir():
            continue
        for _tdir in _rt.glob("*/outputs/**/trials"):
            if not _tdir.is_dir():
                continue
            _stems: dict[str, set[int]] = {}
            for _sub in _tdir.iterdir():
                if _sub.is_dir():
                    _m = _re.match(r"^(.+?)_v(\d+)(?:_\d+)?$", _sub.name, _re.I)
                    if _m:
                        _stems.setdefault(f"{_tdir.parents[2].name}/{_m.group(1)}", set()).add(int(_m.group(2)))
            for _k, _vs in _stems.items():
                if len(_vs) >= 4:
                    _spin_hits.append(f"{_k}(v{min(_vs)}..v{max(_vs)},n={len(_vs)})")
    if _spin_hits:
        _spin_cl = {
            "signature": "UNKNOWN_TRIAL_SPIN",
            "count": len(_spin_hits),
            "must_escalate_mechanical": True,
            "recommended_fix": f"Audit metric formula/premise on spinning trials: {', '.join(_spin_hits[:5])}",
        }
        ledger["clusters"].append(_spin_cl)
        ledger["cluster_count"] = len(ledger["clusters"])
        ledger["escalation_candidates"].append(_spin_cl)
        ledger["total_hits"] = int(ledger.get("total_hits", 0)) + len(_spin_hits)
    timing_vis = _summarize_timing_ledgers(ledgers)

    proposals = []
    for cl in ledger["clusters"]:
        prop_txt = f"Mechanical pytest + src/ fix for {cl['signature']}: {cl['recommended_fix']}"
        proposals.append({**cl, "signal_quality_gate": evaluate_signal_quality_gate(prop_txt)})

    out: dict[str, Any] = {
        "read_only": True,
        "deterministic": True,
        "merge_policy": "HUMAN_APPROVAL_REQUIRED_NO_AUTO_PUSH",
        "timing_visibility": timing_vis,
        "failure_ledger": ledger,
        "proposals": proposals,
    }
    if proposal_text is not None:
        out["proposal_signal_gate"] = evaluate_signal_quality_gate(proposal_text)
    return out
