"""Unit tests for Part A S3 (recursive program call REA-151 gate) and S4 (Win32 KILL_ON_JOB_CLOSE Job Object)."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from itasca_geolab.code import console_fail_fast, preflight_gate


def _is_pid_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.GetExitCodeProcess.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL

        h = k32.OpenProcess(0x1000, False, int(pid))
        if not h:
            return False
        try:
            code = wintypes.DWORD(0)
            if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def test_s3_recursive_program_call_blocks_rea151_in_child_dat(tmp_path: Path) -> None:
    """S3: child .dat invoked via `program call` must pass check_rea151_gate."""
    bad_child = tmp_path / "bad_child.dat"
    bad_child.write_text(
        "model new\nmodel solve ratio-average 1e-4 and cycles 1000\n",
        encoding="utf-8",
    )
    parent = tmp_path / "parent.dat"
    parent.write_text(f"model new\nprogram call '{bad_child.name}'\n", encoding="utf-8")

    with pytest.raises(preflight_gate.WorkflowError, match="REA-151|PFC9_SOLVE_AND_FORCE_FULL_CYCLES"):
        preflight_gate._check_unregistered(
            parent.read_text(encoding="utf-8"), tmp_path, filename=parent.name
        )


def test_s3_nested_two_level_program_call_blocks_rea151_and_allows_clean(tmp_path: Path) -> None:
    """S3: 2-level nested `program call` catches leaf REA-151 hazard while clean chain passes."""
    leaf_bad = tmp_path / "leaf_bad.dat"
    leaf_bad.write_text("model solve ratio-average 1e-5 and cycles 500\n", encoding="utf-8")
    mid = tmp_path / "mid.dat"
    mid.write_text(f"program call '{leaf_bad.name}'\n", encoding="utf-8")
    top = tmp_path / "top.dat"
    top.write_text(f"model new\nprogram call '{mid.name}'\n", encoding="utf-8")

    with pytest.raises(preflight_gate.WorkflowError, match="REA-151|PFC9_SOLVE_AND_FORCE_FULL_CYCLES"):
        preflight_gate._check_unregistered(
            top.read_text(encoding="utf-8"), tmp_path, filename=top.name
        )

    clean_child = tmp_path / "clean_child.dat"
    clean_child.write_text("program threads 8\nmodel solve ratio-average 1e-4 or cycles 1000\n", encoding="utf-8")
    clean_top = tmp_path / "clean_top.dat"
    clean_top.write_text(f"model new\nprogram call '{clean_child.name}'\n", encoding="utf-8")
    preflight_gate._check_unregistered(
        clean_top.read_text(encoding="utf-8"), tmp_path, filename=clean_top.name
    )


def test_s4_attach_job_guards_invalid_pids_and_noop_close() -> None:
    """S4: invalid PIDs return None and closing None handle is a safe no-op."""
    assert console_fail_fast._attach_kill_on_close_job(0) is None
    assert console_fail_fast._attach_kill_on_close_job(-5) is None
    console_fail_fast._close_job_handle(None, terminate=True)
    console_fail_fast._close_job_handle(0, terminate=False)


def test_s4_console_fail_fast_normal_exit_clean_rc0(tmp_path: Path) -> None:
    """S4: normal console exit closes Job Object cleanly without false termination."""
    rc, out, reason, timed_out = console_fail_fast.run_console_fail_fast(
        [sys.executable, "-c", "print('S4_CLEAN_OK')"],
        timeout_sec=10,
        cwd=tmp_path,
    )
    assert rc == 0
    assert timed_out is False
    assert reason == ""
    assert "S4_CLEAN_OK" in out


def test_s4_console_fail_fast_job_object_kills_grandchild_tree_on_timeout(tmp_path: Path) -> None:
    """S4: Win32 KILL_ON_JOB_CLOSE Job Object leaves 0 grandchild zombies on timeout."""
    gc_pid_file = tmp_path / "grandchild.pid"
    launcher = tmp_path / "spawn_grandchild.py"
    launcher.write_text(
        "import pathlib, subprocess, sys, time\n"
        f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        f"pathlib.Path(r'{gc_pid_file}').write_text(str(p.pid), encoding='utf-8')\n"
        "print('SPAWNED', p.pid, flush=True)\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )

    rc, _out, _reason, timed_out = console_fail_fast.run_console_fail_fast(
        [sys.executable, str(launcher)],
        timeout_sec=2,
        cwd=tmp_path,
    )
    assert timed_out is True
    assert rc == 124
    assert gc_pid_file.is_file(), "Grandchild PID marker was not written before timeout"
    gc_pid = int(gc_pid_file.read_text(encoding="utf-8").strip())
    # Give OS kernel brief drain margin, then verify 0 zombies
    deadline = time.perf_counter() + 2.0
    while time.perf_counter() < deadline and _is_pid_running(gc_pid):
        time.sleep(0.05)
    assert not _is_pid_running(gc_pid), f"Grandchild PID {gc_pid} survived Job Object termination!"
