"""Fail-closed pre-restart guard: aborts non-zero if any live RUNNING job exists in v2-workflow.sqlite3."""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

DEFAULT_DB = Path(r"D:\CodexSidecars\itasca-geolab\runtime\v2-supervisor\v2-workflow.sqlite3")
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259


def is_pid_alive(pid: int) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong(0)
            if k32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return int(code.value) == _STILL_ACTIVE
            return False
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def inspect_running_jobs(
    db_path: str | Path,
    *,
    now: float | None = None,
    pid_alive_fn: Any = is_pid_alive,
    launch_grace_s: float = 120.0,
) -> dict[str, Any]:
    p = Path(db_path)
    if not p.is_file():
        return {"ok": True, "active_running": [], "stale_running": [], "db_missing": True}
    ts = time.time() if now is None else float(now)
    con = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=5.0)
    try:
        rows = con.execute(
            "SELECT job_id, case_id, product, worker_pid, updated_at, lease_expires_at "
            "FROM jobs WHERE status = 'RUNNING'"
        ).fetchall()
    finally:
        con.close()

    active: list[dict[str, Any]] = []
    stale: list[dict[str, Any]] = []
    for job_id, case_id, product, worker_pid, updated_at, lease_expires_at in rows:
        rec = {
            "job_id": str(job_id),
            "case_id": str(case_id or ""),
            "product": str(product or ""),
            "worker_pid": int(worker_pid) if worker_pid is not None else None,
            "age_s": round(max(0.0, ts - float(updated_at or 0.0)), 1),
        }
        if worker_pid is not None and pid_alive_fn(int(worker_pid)):
            active.append(rec)
        elif worker_pid is None and (ts - float(updated_at or 0.0)) <= launch_grace_s:
            active.append(rec)
        else:
            stale.append(rec)
    return {"ok": len(active) == 0, "active_running": active, "stale_running": stale, "db_missing": False}


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Pre-restart RUNNING job safety guard for GeoLab v2 supervisor.")
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--json", dest="as_json", action="store_true")
    args = ap.parse_args()

    res = inspect_running_jobs(args.db)
    if args.as_json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        for st in res["stale_running"]:
            print(f"[WARN] stale RUNNING row (dead PID): job_id={st['job_id']} case={st['case_id']} pid={st['worker_pid']}")
        if res["active_running"]:
            for a in res["active_running"]:
                print(f"[BLOCKED] active RUNNING job: job_id={a['job_id']} case={a['case_id']} product={a['product']} pid={a['worker_pid']} age_s={a['age_s']}")
        else:
            print("[OK] 0 active RUNNING jobs; safe to restart :19080")
    return 0 if res["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
