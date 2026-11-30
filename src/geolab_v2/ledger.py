from __future__ import annotations
import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

TERMINAL_STATES = frozenset({"SUCCEEDED", "FAILED", "CANCELLED", "CRASHED"})


class DurableLedger:
    """SQLite WAL Durable Workflow store with init-only WAL PRAGMA, atomic lease, and Fence Token."""

    def __init__(self, db_path: Path | str, busy_timeout_ms: int = 5000) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.busy_timeout_ms = int(busy_timeout_ms)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self, *, readonly: bool = False) -> sqlite3.Connection:
        if readonly and self.db_path.exists():
            con = sqlite3.connect(
                f"file:{self.db_path}?mode=ro", uri=True,
                timeout=self.busy_timeout_ms / 1000.0, isolation_level=None,
            )
        else:
            con = sqlite3.connect(
                str(self.db_path), timeout=self.busy_timeout_ms / 1000.0, isolation_level=None
            )
        con.row_factory = sqlite3.Row
        con.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
        return con

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            con = self._connect(readonly=False)
            try:
                con.execute("BEGIN IMMEDIATE")
                yield con
                con.execute("COMMIT")
            except Exception:
                try:
                    con.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            finally:
                con.close()

    def _init_schema(self) -> None:
        with self._lock:
            con = self._connect(readonly=False)
            try:
                con.execute("PRAGMA journal_mode=WAL")
                con.execute("PRAGMA synchronous=FULL")
                con.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS jobs (
                        job_id TEXT PRIMARY KEY,
                        idempotency_key TEXT UNIQUE,
                        product TEXT NOT NULL,
                        driver TEXT NOT NULL,
                        operation TEXT NOT NULL,
                        status TEXT NOT NULL,
                        lease_owner TEXT,
                        lease_expires_at REAL,
                        fence_token INTEGER NOT NULL DEFAULT 0,
                        worker_pid INTEGER,
                        exit_code INTEGER,
                        peak_memory_bytes INTEGER DEFAULT 0,
                        log_path TEXT,
                        crash_dump_path TEXT,
                        input_cas_sha TEXT,
                        output_cas_sha TEXT,
                        admission_json TEXT NOT NULL,
                        result_json TEXT,
                        error_json TEXT,
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS job_events (
                        seq INTEGER PRIMARY KEY AUTOINCREMENT,
                        job_id TEXT NOT NULL,
                        event_type TEXT NOT NULL,
                        payload_json TEXT NOT NULL,
                        occurred_at REAL NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_job_events_job ON job_events(job_id, seq);
                    CREATE TABLE IF NOT EXISTS cas_blobs (
                        sha256 TEXT PRIMARY KEY,
                        kind TEXT NOT NULL,
                        ext TEXT NOT NULL,
                        size_bytes INTEGER NOT NULL,
                        path TEXT NOT NULL,
                        created_at REAL NOT NULL
                    );
                    """
                )
                # Backward-compatible migrations for older DBs
                cols = {r[1] for r in con.execute("PRAGMA table_info(jobs)").fetchall()}
                if "fence_token" not in cols:
                    con.execute("ALTER TABLE jobs ADD COLUMN fence_token INTEGER NOT NULL DEFAULT 0")
                if "trace_id" not in cols:
                    con.execute("ALTER TABLE jobs ADD COLUMN trace_id TEXT NOT NULL DEFAULT ''")
                if "threads_assigned" not in cols:
                    con.execute("ALTER TABLE jobs ADD COLUMN threads_assigned INTEGER")
                if "case_id" not in cols:
                    con.execute("ALTER TABLE jobs ADD COLUMN case_id TEXT NOT NULL DEFAULT ''")
                ev_cols = {r[1] for r in con.execute("PRAGMA table_info(job_events)").fetchall()}
                if "trace_id" not in ev_cols:
                    con.execute("ALTER TABLE job_events ADD COLUMN trace_id TEXT NOT NULL DEFAULT ''")
                con.execute("CREATE INDEX IF NOT EXISTS idx_jobs_trace_id ON jobs(trace_id)")
                con.execute("CREATE INDEX IF NOT EXISTS idx_jobs_case_id ON jobs(case_id)")
            finally:
                con.close()

    def create_job(
        self,
        *,
        product: str,
        driver: str,
        operation: str,
        admission: dict[str, Any],
        idempotency_key: str | None = None,
        input_cas_sha: str | None = None,
        trace_id: str | None = None,
        threads_assigned: int | None = None,
        case_id: str | None = None,
    ) -> tuple[str, bool]:
        now = time.time()
        with self._tx() as con:
            admitted = bool(admission.get("admitted"))
            if idempotency_key and admitted:
                row = con.execute("SELECT job_id FROM jobs WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
                if row:
                    return str(row["job_id"]), False
            job_id = uuid.uuid4().hex[:16]
            eff_trace_id = (trace_id or admission.get("trace_id") or "").strip() or f"trc-{uuid.uuid4().hex[:12]}"
            status = "ADMITTED" if admitted else "FAILED"
            # Do not poison idempotency_key when rejected at admission so fixed resubmissions succeed.
            stored_idem_key = idempotency_key if admitted else None
            err_json = None if admitted else json.dumps(
                {"code": "ADMISSION_REJECTED", "violations": admission.get("violations", [])},
                ensure_ascii=False,
            )
            con.execute(
                """
                INSERT INTO jobs (
                    job_id, idempotency_key, product, driver, operation, status,
                    input_cas_sha, admission_json, error_json, created_at, updated_at,
                    trace_id, threads_assigned, case_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id, stored_idem_key, product, driver, operation, status,
                    input_cas_sha, json.dumps(admission, ensure_ascii=False), err_json, now, now,
                    eff_trace_id, threads_assigned, str(case_id or "").strip(),
                ),
            )
            con.execute(
                "INSERT INTO job_events(job_id, trace_id, event_type, payload_json, occurred_at) VALUES (?, ?, ?, ?, ?)",
                (job_id, eff_trace_id, f"JOB_{status}", json.dumps({"driver": driver, "operation": operation, "trace_id": eff_trace_id}), now),
            )
            return job_id, True

    def acquire_lease(self, job_id: str, owner: str, ttl_seconds: float = 15.0) -> int | None:
        """Atomically acquire lease & increment fence_token. Returns fence_token (int) or None."""
        now = time.time()
        exp = now + ttl_seconds
        with self._tx() as con:
            cur = con.execute(
                """
                UPDATE jobs
                SET lease_owner = ?, lease_expires_at = ?, fence_token = fence_token + 1, updated_at = ?
                WHERE job_id = ?
                  AND status NOT IN ('SUCCEEDED', 'FAILED', 'CANCELLED', 'CRASHED')
                  AND (lease_owner IS NULL OR lease_owner = ? OR lease_expires_at < ?)
                """,
                (owner, exp, now, job_id, owner, now),
            )
            if cur.rowcount != 1:
                return None
            row = con.execute("SELECT fence_token FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            return int(row["fence_token"]) if row else None

    def renew_lease(self, job_id: str, owner: str, fence_token: int, ttl_seconds: float = 15.0) -> bool:
        now = time.time()
        with self._tx() as con:
            cur = con.execute(
                "UPDATE jobs SET lease_expires_at = ?, updated_at = ? "
                "WHERE job_id = ? AND lease_owner = ? AND fence_token = ?",
                (now + ttl_seconds, now, job_id, owner, int(fence_token)),
            )
            return cur.rowcount == 1

    def transition(
        self,
        job_id: str,
        *,
        status: str,
        fence_token: int | None = None,
        worker_pid: int | None = None,
        exit_code: int | None = None,
        peak_memory_bytes: int | None = None,
        log_path: str | None = None,
        crash_dump_path: str | None = None,
        output_cas_sha: str | None = None,
        result: dict[str, Any] | None = None,
        error: dict[str, Any] | None = None,
        event_type: str | None = None,
        event_payload: dict[str, Any] | None = None,
    ) -> bool:
        """Fenced state transition: stale worker with outdated fence_token is rejected (0 split-brain)."""
        now = time.time()
        with self._tx() as con:
            sets = ["status = ?", "updated_at = ?"]
            vals: list[Any] = [status, now]
            if status in TERMINAL_STATES:
                sets.append("lease_owner = NULL")
                sets.append("lease_expires_at = NULL")
            for col, val in (
                ("worker_pid", worker_pid),
                ("exit_code", exit_code),
                ("peak_memory_bytes", peak_memory_bytes),
                ("log_path", log_path),
                ("crash_dump_path", crash_dump_path),
                ("output_cas_sha", output_cas_sha),
            ):
                if val is not None:
                    sets.append(f"{col} = ?")
                    vals.append(val)
            if result is not None:
                sets.append("result_json = ?")
                vals.append(json.dumps(result, ensure_ascii=False))
            if error is not None:
                sets.append("error_json = ?")
                vals.append(json.dumps(error, ensure_ascii=False))
            where = "job_id = ? AND status NOT IN ('SUCCEEDED', 'FAILED', 'CANCELLED', 'CRASHED')"
            vals.append(job_id)
            if fence_token is not None:
                where += " AND fence_token = ?"
                vals.append(int(fence_token))
            cur = con.execute(f"UPDATE jobs SET {', '.join(sets)} WHERE {where}", vals)
            if cur.rowcount != 1:
                return False
            r_tr = con.execute("SELECT trace_id FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            eff_tid = str(r_tr["trace_id"] or "") if r_tr else ""
            con.execute(
                "INSERT INTO job_events(job_id, trace_id, event_type, payload_json, occurred_at) VALUES (?, ?, ?, ?, ?)",
                (job_id, eff_tid, event_type or f"JOB_{status}", json.dumps(event_payload or {}, ensure_ascii=False), now),
            )
            return True

    def append_event(self, job_id: str, event_type: str, payload: dict[str, Any], *, trace_id: str = "") -> int:
        now = time.time()
        ev_id = str((payload or {}).get("event_id") or "").strip()
        with self._tx() as con:
            if ev_id:
                existing = con.execute(
                    "SELECT seq FROM job_events WHERE event_type = ? AND json_extract(payload_json, '$.event_id') = ? LIMIT 1",
                    (event_type, ev_id),
                ).fetchone()
                if existing is not None:
                    return int(existing["seq"])
            tid = trace_id
            if not tid:
                r = con.execute("SELECT trace_id FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
                tid = str(r["trace_id"] or "") if r else ""
            cur = con.execute(
                "INSERT INTO job_events(job_id, trace_id, event_type, payload_json, occurred_at) VALUES (?, ?, ?, ?, ?)",
                (job_id, tid, event_type, json.dumps(payload, ensure_ascii=False), now),
            )
            return int(cur.lastrowid)

    def register_blob(self, sha256: str, kind: str, ext: str, size_bytes: int, path: str) -> None:
        with self._tx() as con:
            con.execute(
                "INSERT OR IGNORE INTO cas_blobs(sha256, kind, ext, size_bytes, path, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (sha256, kind, ext, size_bytes, path, time.time()),
            )

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        con = self._connect(readonly=True)
        try:
            row = con.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            for k in ("admission_json", "result_json", "error_json"):
                if d.get(k):
                    d[k.replace("_json", "")] = json.loads(d[k])
                del d[k]
            return d
        finally:
            con.close()

    def list_jobs(
        self,
        *,
        offset: int = 0,
        limit: int = 20,
        case_id: str | None = None,
        trace_id: str | None = None,
    ) -> dict[str, Any]:
        con = self._connect(readonly=True)
        try:
            clauses: list[str] = []
            params: list[Any] = []
            if trace_id and trace_id.strip():
                clauses.append("trace_id = ?")
                params.append(trace_id.strip())
            if case_id and case_id.strip():
                cid_clean = case_id.strip()
                esc_cid = cid_clean.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                pat = f"%{esc_cid}%"
                clauses.append("(case_id = ? OR (case_id = '' AND (idempotency_key LIKE ? ESCAPE '\\' OR result_json LIKE ? ESCAPE '\\')))")
                params.extend([cid_clean, pat, pat])
            where_sql = f"WHERE {' AND '.join(clauses)} " if clauses else ""
            rows = con.execute(
                "SELECT job_id, case_id, trace_id, threads_assigned, product, driver, operation, status, fence_token, worker_pid, exit_code, output_cas_sha, created_at, updated_at "
                f"FROM jobs {where_sql}ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (*params, limit + 1, offset),
            ).fetchall()
            has_more = len(rows) > limit
            items = [dict(r) for r in rows[:limit]]
            return {"jobs": items, "count": len(items), "has_more": has_more, "next_offset": (offset + len(items)) if has_more else None}
        finally:
            con.close()

    def get_events_since(self, job_id: str | None = None, last_seq: int = 0, limit: int = 200) -> list[dict[str, Any]]:
        con = self._connect(readonly=True)
        try:
            if job_id:
                rows = con.execute(
                    "SELECT seq, job_id, trace_id, event_type, payload_json, occurred_at FROM job_events "
                    "WHERE job_id = ? AND seq > ? ORDER BY seq ASC LIMIT ?",
                    (job_id, last_seq, limit),
                ).fetchall()
            else:
                rows = con.execute(
                    "SELECT seq, job_id, trace_id, event_type, payload_json, occurred_at FROM job_events "
                    "WHERE seq > ? ORDER BY seq ASC LIMIT ?",
                    (last_seq, limit),
                ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["payload"] = json.loads(d.pop("payload_json"))
                out.append(d)
            return out
        finally:
            con.close()

    def reconcile_stale_on_startup(self, is_pid_alive_fn) -> list[str]:
        converged: list[str] = []
        now = time.time()
        with self._tx() as con:
            rows = con.execute("SELECT job_id, worker_pid FROM jobs WHERE status IN ('RUNNING', 'ADMITTED')").fetchall()
            for r in rows:
                pid = r["worker_pid"]
                if not pid or not is_pid_alive_fn(int(pid)):
                    con.execute(
                        "UPDATE jobs SET status='CRASHED', lease_owner=NULL, lease_expires_at=NULL, "
                        "fence_token = fence_token + 1, error_json=?, updated_at=? WHERE job_id=?",
                        (json.dumps({"code": "PROCESS_CRASHED", "reason": "SUPERVISOR_RECONCILED_ORPHAN", "prior_pid": pid}), now, r["job_id"]),
                    )
                    con.execute(
                        "INSERT INTO job_events(job_id, event_type, payload_json, occurred_at) VALUES (?, ?, ?, ?)",
                        (r["job_id"], "JOB_RECONCILED_CRASHED", json.dumps({"prior_pid": pid}), now),
                    )
                    converged.append(str(r["job_id"]))
        return converged
