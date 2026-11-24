"""Read-only Self-Optimizing Harness Audit (timing visibility + source-deduped RSI clustering + Signal Quality Gate)."""
from __future__ import annotations

import datetime
import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Sequence

from ..bricks.pid_resolver import load_pid_registry
from ..config import HISTORY_DIR, OWN_LIBRARY_ROOT, RECORDS_DIR
from .failure_cluster_ledger import evaluate_signal_quality_gate, scan_paths_to_cluster_ledger

DEFAULT_OWN_CASES_ROOT = OWN_LIBRARY_ROOT / "cases"
DEFAULT_ERRORS_ROOT = RECORDS_DIR / "errors"
DEFAULT_FALSIFICATIONS_ROOT = OWN_LIBRARY_ROOT / "parity-bricks" / "falsifications"
DEFAULT_AUTOLOOP_DB = RECORDS_DIR / "autoloop.sqlite3"
DEFAULT_E1_LEDGER_DB = HISTORY_DIR / "ledger" / "e1-ledger.sqlite3"


def _summarize_sqlite_ledgers(
    autoloop_db: Path = DEFAULT_AUTOLOOP_DB,
    e1_ledger_db: Path = DEFAULT_E1_LEDGER_DB,
) -> dict[str, Any]:
    """Read-only telemetry summary from autoloop.sqlite3 and e1-ledger.sqlite3."""
    out: dict[str, Any] = {
        "autoloop": {"present": False, "attempts": 0, "gate_events": 0, "top_gate_rules": []},
        "e1_ledger": {"present": False, "events": 0, "anomalies": {}},
    }
    if autoloop_db.is_file() and autoloop_db.stat().st_size > 0:
        try:
            con = sqlite3.connect(f"file:{autoloop_db}?mode=ro", uri=True, timeout=5.0)
            con.execute("PRAGMA busy_timeout=5000;")
            try:
                tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                att = int(con.execute("SELECT COUNT(*) FROM attempts").fetchone()[0]) if "attempts" in tables else 0
                ge = int(con.execute("SELECT COUNT(*) FROM gate_events").fetchone()[0]) if "gate_events" in tables else 0
                top = (
                    [{"rule": r[0], "count": int(r[1])} for r in con.execute(
                        "SELECT rule_name, COUNT(*) FROM gate_events GROUP BY rule_name ORDER BY COUNT(*) DESC LIMIT 10"
                    ).fetchall()]
                    if "gate_events" in tables else []
                )
                out["autoloop"] = {"present": True, "attempts": att, "gate_events": ge, "top_gate_rules": top}
            finally:
                con.close()
        except sqlite3.Error:
            pass
    if e1_ledger_db.is_file() and e1_ledger_db.stat().st_size > 0:
        try:
            con = sqlite3.connect(f"file:{e1_ledger_db}?mode=ro", uri=True, timeout=5.0)
            con.execute("PRAGMA busy_timeout=5000;")
            try:
                tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                if "events" in tables:
                    tot = int(con.execute("SELECT COUNT(*) FROM events").fetchone()[0])
                    anom = {
                        r[0]: int(r[1])
                        for r in con.execute(
                            "SELECT event_type, COUNT(*) FROM events WHERE event_type IN "
                            "('call_raised', 'transport_uncertain', 'execution_contract_violation') GROUP BY event_type"
                        ).fetchall()
                    }
                    out["e1_ledger"] = {"present": True, "events": tot, "anomalies": anom}
            finally:
                con.close()
        except sqlite3.Error:
            pass
    return out


def _default_work_root() -> Path:
    reg = load_pid_registry()
    raw = reg.get("roots", {}).get("work")
    return Path(raw) if raw else (OWN_LIBRARY_ROOT.parent.parent / "work")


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
    roots: Path | Sequence[Path], *, limit: int = 16, log_limit: int = 24, max_logs_per_case: int = 3
) -> tuple[list[Path], list[Path]]:
    """Discover timing ledgers and de-duplicated per-case logs/audits (excluding live_/trace_ mirrors)."""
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
        raw_logs.extend(rt.glob("*/evidence/verifier-audit.md"))
        for lg in rt.glob("*/outputs/**/*.log"):
            low = lg.name.lower()
            if low.startswith(("live_", "trace_")):
                continue
            raw_logs.append(lg)
    ledgers = sorted(set(raw_ledgers), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]

    # Fair per-case cap so one busy case cannot crowd out all others
    per_case: dict[str, int] = {}
    logs: list[Path] = []
    for lp in sorted(set(raw_logs), key=lambda p: p.stat().st_mtime, reverse=True):
        # Identify owning case directory (first subdir under rt)
        case_key = lp.parent.name
        for rt in root_list:
            try:
                rel = lp.relative_to(rt)
                if rel.parts:
                    case_key = rel.parts[0]
                    break
            except ValueError:
                continue
        if per_case.get(case_key, 0) >= max_logs_per_case:
            continue
        per_case[case_key] = per_case.get(case_key, 0) + 1
        logs.append(lp)
        if len(logs) >= log_limit:
            break
    return logs, ledgers


_RESOLVED_ERR_RE = re.compile(r"(?im)^(?:status:\s*resolved_by_rule|resolved_in_commit:\s*\S+)")


def _discover_structured_error_records(
    *,
    errors_root: Path = DEFAULT_ERRORS_ROOT,
    falsifications_root: Path = DEFAULT_FALSIFICATIONS_ROOT,
    limit: int = 30,
    window_days: int = 14,
    include_resolved: bool = False,
) -> tuple[list[Path], list[Path]]:
    now_ts = datetime.datetime.now(datetime.timezone.utc).timestamp()
    cutoff_ts = (now_ts - float(window_days) * 86400.0) if window_days > 0 else 0.0
    err_mds: list[Path] = []
    if errors_root.is_dir():
        for p in sorted(errors_root.rglob("*.md"), key=lambda x: x.stat().st_mtime, reverse=True):
            if cutoff_ts > 0.0 and p.stat().st_mtime < cutoff_ts:
                continue
            if not include_resolved:
                head = p.read_text(encoding="utf-8", errors="ignore")[:800]
                if _RESOLVED_ERR_RE.search(head):
                    continue
            err_mds.append(p)
            if len(err_mds) >= limit:
                break
    pf_jsons = (
        sorted(falsifications_root.glob("PF-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
        if falsifications_root.is_dir() else []
    )
    return err_mds, pf_jsons


def run_self_harness_audit(
    *,
    scan_paths: Sequence[str | Path] | None = None,
    timing_ledgers: Sequence[str | Path] | None = None,
    proposal_text: str | None = None,
    auto_discover_work_root: str | Path | None = None,
    include_structured_records: bool = True,
    window_days: int = 14,
    include_resolved: bool = False,
) -> dict[str, Any]:
    """Pure read-only, deterministic RSI audit combining source-deduped clustering, Signal Quality Gate, and timing."""
    logs: list[Path] = [Path(p) for p in (scan_paths or [])]
    ledgers: list[Path] = [Path(p) for p in (timing_ledgers or [])]
    err_mds: list[Path] = []
    pf_jsons: list[Path] = []

    if scan_paths is None and timing_ledgers is None:
        roots = [Path(auto_discover_work_root)] if auto_discover_work_root else [DEFAULT_OWN_CASES_ROOT, _default_work_root()]
        logs, ledgers = _auto_discover_artifacts(roots)
        if include_structured_records and auto_discover_work_root is None:
            err_mds, pf_jsons = _discover_structured_error_records(window_days=window_days, include_resolved=include_resolved)

    all_scan_paths = [*logs, *err_mds, *pf_jsons]
    ledger = scan_paths_to_cluster_ledger(all_scan_paths)

    spin_roots = [Path(auto_discover_work_root)] if auto_discover_work_root else [DEFAULT_OWN_CASES_ROOT]
    spin_hits: list[str] = []
    for rt in spin_roots:
        if not rt.is_dir():
            continue
        for tdir in rt.glob("*/outputs/**/trials"):
            if not tdir.is_dir():
                continue
            stems: dict[str, set[int]] = {}
            for sub in tdir.iterdir():
                if sub.is_dir():
                    m = re.match(r"^(.+?)_v(\d+)(?:_\d+)?$", sub.name, re.I)
                    if m:
                        stems.setdefault(f"{tdir.parents[2].name}/{m.group(1)}", set()).add(int(m.group(2)))
            for k, vs in stems.items():
                if len(vs) >= 4:
                    spin_hits.append(f"{k}(v{min(vs)}..v{max(vs)},n={len(vs)})")
    if spin_hits:
        spin_cl = {
            "signature": "UNKNOWN_TRIAL_SPIN",
            "count": len(spin_hits),
            "distinct_sources": len({s.split("/", 1)[0] for s in spin_hits}),
            "must_escalate_mechanical": True,
            "recommended_fix": (
                f"Enforce sim_loop_fuse / formula-forensics gate after 2 failures on spinning trials: {', '.join(spin_hits[:5])}"
            ),
        }
        ledger["clusters"].append(spin_cl)
        ledger["cluster_count"] = len(ledger["clusters"])
        ledger["escalation_candidates"].append(spin_cl)
        ledger["total_hits"] = int(ledger.get("total_hits", 0)) + len(spin_hits)

    timing_vis = _summarize_timing_ledgers(ledgers)
    # Honest Signal Quality Gate evaluation: evaluate cl["recommended_fix"] directly (NO rubber-stamp prefix!)
    proposals = [
        {**cl, "signal_quality_gate": evaluate_signal_quality_gate(str(cl.get("recommended_fix") or ""))}
        for cl in ledger["clusters"]
    ]

    runtime_ledgers = _summarize_sqlite_ledgers() if (include_structured_records and auto_discover_work_root is None) else {
        "autoloop": {"present": False, "attempts": 0, "gate_events": 0, "top_gate_rules": []},
        "e1_ledger": {"present": False, "events": 0, "anomalies": {}},
    }
    out: dict[str, Any] = {
        "read_only": True,
        "deterministic": True,
        "merge_policy": "HUMAN_APPROVAL_REQUIRED_NO_AUTO_PUSH",
        "sources_scanned": {
            "case_logs_and_audits": len(logs),
            "error_records_md": len(err_mds),
            "physics_falsifications_json": len(pf_jsons),
            "timing_ledgers": len(ledgers),
            "autoloop_gate_events": runtime_ledgers["autoloop"]["gate_events"],
            "e1_ledger_events": runtime_ledgers["e1_ledger"]["events"],
        },
        "runtime_ledgers": runtime_ledgers,
        "timing_visibility": timing_vis,
        "failure_ledger": ledger,
        "proposals": proposals,
    }
    if proposal_text is not None:
        out["proposal_signal_gate"] = evaluate_signal_quality_gate(proposal_text)
    return out
