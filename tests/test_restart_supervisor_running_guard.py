"""Red->Green tests for restart_supervisor_s1.ps1 pre-kill RUNNING job guard."""
from __future__ import annotations

import importlib.util
import os
import sqlite3
import subprocess
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
GUARD_SCRIPT = REPO_ROOT / "scripts" / "check_running_jobs_guard.py"
PS_SCRIPT = REPO_ROOT / "scripts" / "restart_supervisor_s1.ps1"


def _load_guard():
    spec = importlib.util.spec_from_file_location("check_running_jobs_guard", GUARD_SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_jobs_db(db_path: Path, rows: list[tuple]) -> Path:
    con = sqlite3.connect(db_path)
    con.execute(
        "CREATE TABLE jobs (job_id TEXT PRIMARY KEY, case_id TEXT, product TEXT, "
        "status TEXT NOT NULL, worker_pid INTEGER, updated_at REAL, lease_expires_at REAL)"
    )
    con.executemany(
        "INSERT INTO jobs (job_id, case_id, product, status, worker_pid, updated_at, lease_expires_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        rows,
    )
    con.commit()
    con.close()
    return db_path


def test_running_guard_blocks_live_pid_and_allows_zombie_or_idle(tmp_path: Path) -> None:
    guard = _load_guard()
    now = time.time()

    # Live RUNNING job (current test process PID is guaranteed alive) -> BLOCK
    db_live = _make_jobs_db(
        tmp_path / "live.sqlite3",
        [("j_live", "CMP_V01_Yu2026_v3", "pfc2d", "RUNNING", os.getpid(), now, now + 300)],
    )
    r_live = guard.inspect_running_jobs(db_live, now=now)
    assert r_live["ok"] is False and len(r_live["active_running"]) == 1
    assert r_live["active_running"][0]["job_id"] == "j_live"

    # Zombie RUNNING row with dead PID -> WARN only, does NOT false-block
    db_zombie = _make_jobs_db(
        tmp_path / "zombie.sqlite3",
        [("j_dead", "CMP_OLD", "pfc2d", "RUNNING", 99999999, now - 3600, now - 3000)],
    )
    r_zombie = guard.inspect_running_jobs(db_zombie, now=now, pid_alive_fn=lambda _pid: False)
    assert r_zombie["ok"] is True and len(r_zombie["stale_running"]) == 1

    # Idle queue (SUCCEEDED only) -> PASS
    db_idle = _make_jobs_db(
        tmp_path / "idle.sqlite3",
        [("j_done", "CMP_V01_Yu2026_v3", "pfc2d", "SUCCEEDED", os.getpid(), now - 10, now + 300)],
    )
    r_idle = guard.inspect_running_jobs(db_idle, now=now)
    assert r_idle["ok"] is True and r_idle["active_running"] == []


def test_restart_ps1_check_only_integration_red_to_green(tmp_path: Path) -> None:
    now = time.time()
    db_live = _make_jobs_db(
        tmp_path / "ps_live.sqlite3",
        [("j_ps_live", "CMP_V01_Yu2026_v3", "pfc2d", "RUNNING", os.getpid(), now, now + 300)],
    )
    p_block = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(PS_SCRIPT), "-CheckOnly", "-DbPath", str(db_live)],
        capture_output=True, text=True, timeout=20,
    )
    assert p_block.returncode == 2 and "BLOCKED" in p_block.stdout

    db_idle = _make_jobs_db(
        tmp_path / "ps_idle.sqlite3",
        [("j_ps_ok", "CMP_V01_Yu2026_v3", "pfc2d", "SUCCEEDED", os.getpid(), now - 5, now + 300)],
    )
    p_ok = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(PS_SCRIPT), "-CheckOnly", "-DbPath", str(db_idle)],
        capture_output=True, text=True, timeout=20,
    )
    assert p_ok.returncode == 0 and "[OK]" in p_ok.stdout
