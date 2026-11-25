"""C2 Dual-Sink Immutable Inner-Loop Event Stream (DurableLedger + evidence/lineage-events.jsonl)."""
from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any, Iterable

from itasca_geolab.config import OWN_LIBRARY_ROOT
from .ledger import DurableLedger

CANONICAL_LINEAGE_EVENTS = frozenset({
    "INTAKE_HYDRATED",
    "VERIFY_GATE_HIT",
    "TRIAL_SUBMITTED",
    "TRIAL_FAILED",
    "FORENSIC_TRIGGERED",
    "TRIAL_PROMOTED_SILVER",
    "CLOSEOUT_CONSOLIDATED",
})

_DEFAULT_RUNTIME_DIR = Path(os.environ.get("GEOLAB_V2_RUNTIME", r"D:\CodexSidecars\itasca-geolab\runtime\v2-supervisor"))
DEFAULT_WORKFLOW_DB_PATH = _DEFAULT_RUNTIME_DIR / "v2-workflow.sqlite3"
_LIVE_RUNTIME_ROOT = Path(r"D:\CodexSidecars\itasca-geolab\runtime").resolve()
_LIVE_CASES_ROOT = (OWN_LIBRARY_ROOT / "cases").resolve()


def _is_blocked_pytest_live_path(target: Path) -> bool:
    """Prevent pytest runs from writing to live runtime/ or live own-library/cases/ unless explicitly allowed."""
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    if os.environ.get("ITASCA_ALLOW_PYTEST_LIVE_WRITEBACK") == "1":
        return False
    try:
        res = target.resolve()
    except OSError:
        res = target
    return any(
        res == root or root in res.parents
        for root in (_LIVE_RUNTIME_ROOT, _LIVE_CASES_ROOT)
    )


def _resolve_case_events_path(
    *,
    case_id: str = "",
    case_dir: str | Path | None = None,
    cases_root: Path | None = None,
) -> Path | None:
    if case_dir is not None:
        cdir = Path(case_dir)
        return cdir / "evidence" / "lineage-events.jsonl"
    cid = (case_id or "").strip()
    if not cid:
        return None
    from .case_bridge import resolve_case_dir
    try:
        cdir = resolve_case_dir(cid, cases_root=cases_root)
    except ValueError:
        return None
    # Never create ghost case directories when the case directory does not yet exist.
    if not cdir.is_dir():
        return None
    return cdir / "evidence" / "lineage-events.jsonl"


def _event_id_present(path: Path, event_id: str) -> bool:
    if not path.is_file() or not event_id:
        return False
    try:
        for ln in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not ln.strip():
                continue
            try:
                if json.loads(ln).get("event_id") == event_id:
                    return True
            except Exception:
                continue
    except OSError:
        return False
    return False


def _append_jsonl_fsync(path: Path, event: dict[str, Any]) -> bool:
    if _is_blocked_pytest_live_path(path):
        return False
    ev_id = str(event.get("event_id") or "")
    if _event_id_present(path, ev_id):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, raw)
        os.fsync(fd)
    finally:
        os.close(fd)
    return True


def emit_lineage_event(
    *,
    event_type: str,
    payload: dict[str, Any],
    trace_id: str = "",
    case_id: str = "",
    job_id: str = "",
    case_dir: str | Path | None = None,
    cases_root: Path | None = None,
    ledger: DurableLedger | None = None,
    db_path: Path | None = None,
    event_id: str | None = None,
) -> dict[str, Any]:
    """Append an inner-loop event to DurableLedger.job_events AND case evidence/lineage-events.jsonl."""
    ev_type = str(event_type or "").strip() or "UNKNOWN_EVENT"
    cid = str(case_id or (Path(case_dir).name if case_dir else "") or "").strip()
    tid = str(trace_id or "").strip()
    eff_job_id = str(job_id or "").strip() or f"case:{cid or (tid or 'global')}"
    ev_id = str(event_id or "").strip() or uuid.uuid4().hex[:16]
    now = time.time()

    sql_written = False
    target_ledger = ledger
    if target_ledger is None and db_path is not None and not _is_blocked_pytest_live_path(Path(db_path)):
        target_ledger = DurableLedger(db_path)
    if target_ledger is not None and not _is_blocked_pytest_live_path(target_ledger.db_path):
        try:
            target_ledger.append_event(
                eff_job_id,
                ev_type,
                {"event_id": ev_id, "case_id": cid, **dict(payload or {})},
                trace_id=tid,
            )
            sql_written = True
        except Exception:
            sql_written = False

    jsonl_written = False
    ev_path = _resolve_case_events_path(case_id=cid, case_dir=case_dir, cases_root=cases_root)
    record = {
        "schema_version": "1.0",
        "event_id": ev_id,
        "ts": now,
        "case_id": cid,
        "trace_id": tid,
        "job_id": eff_job_id,
        "event_type": ev_type,
        "payload": dict(payload or {}),
    }
    if ev_path is not None:
        try:
            jsonl_written = _append_jsonl_fsync(ev_path, record)
        except Exception:
            jsonl_written = False

    return {
        "event_id": ev_id,
        "event_type": ev_type,
        "sql_written": sql_written,
        "jsonl_written": jsonl_written,
        "jsonl_path": str(ev_path) if ev_path is not None else None,
    }


def read_case_lineage_events(
    case_dir: str | Path,
    *,
    db_path: Path | None = None,
    trace_ids: Iterable[str] | None = None,
) -> list[dict[str, Any]]:
    """Read and deduplicate inner-loop events from JSONL and optional DurableLedger SQLite."""
    cdir = Path(case_dir)
    cid = cdir.name
    seen: set[str] = set()
    merged: list[dict[str, Any]] = []

    ev_path = cdir / "evidence" / "lineage-events.jsonl"
    if ev_path.is_file():
        for ln in ev_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not ln.strip():
                continue
            try:
                obj = json.loads(ln)
            except Exception:
                continue
            if not isinstance(obj, dict):
                continue
            eid = str(obj.get("event_id") or f"jsonl:{len(merged)}")
            if eid in seen:
                continue
            seen.add(eid)
            merged.append(obj)

    eff_db = Path(db_path) if db_path is not None else DEFAULT_WORKFLOW_DB_PATH
    tr_set = {str(t).strip() for t in (trace_ids or ()) if str(t).strip()}
    if eff_db.is_file():
        try:
            led = DurableLedger(eff_db)
            con = led._connect(readonly=True)
            try:
                if tr_set:
                    placeholders = ",".join("?" for _ in tr_set)
                    rows = con.execute(
                        f"SELECT seq, job_id, trace_id, event_type, payload_json, occurred_at "
                        f"FROM job_events WHERE trace_id IN ({placeholders}) ORDER BY seq ASC LIMIT 500",
                        sorted(tr_set),
                    ).fetchall()
                else:
                    rows = con.execute(
                        "SELECT seq, job_id, trace_id, event_type, payload_json, occurred_at "
                        "FROM job_events WHERE (job_id = ? OR json_extract(payload_json, '$.case_id') = ?) "
                        "ORDER BY seq ASC LIMIT 500",
                        (f"case:{cid}", cid),
                    ).fetchall()
                for r in rows:
                    try:
                        pl = json.loads(r["payload_json"] or "{}")
                    except Exception:
                        pl = {}
                    if not isinstance(pl, dict):
                        pl = {}
                    pl_cid = str(pl.get("case_id") or "").strip()
                    r_jid = str(r["job_id"] or "").strip()
                    if pl_cid:
                        if pl_cid != cid:
                            continue
                    elif r_jid.startswith("case:") and r_jid != f"case:{cid}":
                        continue
                    eid = str(pl.get("event_id") or f"sql:{r['seq']}")
                    if eid in seen:
                        continue
                    seen.add(eid)
                    merged.append({
                        "schema_version": "1.0",
                        "event_id": eid,
                        "ts": float(r["occurred_at"] or 0.0),
                        "case_id": str(pl.get("case_id") or cid),
                        "trace_id": str(r["trace_id"] or ""),
                        "job_id": str(r["job_id"] or ""),
                        "event_type": str(r["event_type"] or ""),
                        "payload": pl,
                    })
            finally:
                con.close()
        except Exception:
            pass

    merged.sort(key=lambda e: float(e.get("ts") or 0.0))
    return merged


def extract_intake_used_ids(events: list[dict[str, Any]]) -> list[str]:
    """Extract sorted deduplicated knowledge/rule IDs hydrated prior to closeout."""
    used: set[str] = set()
    for ev in events:
        if str(ev.get("event_type") or "") != "INTAKE_HYDRATED":
            continue
        pl = ev.get("payload") or {}
        if not isinstance(pl, dict):
            continue
        for key in ("fts_ids", "error_ids", "capability_rule_ids", "used_ids"):
            for item in pl.get(key) or []:
                s = str(item).strip()
                if s:
                    used.add(s)
    return sorted(used)
