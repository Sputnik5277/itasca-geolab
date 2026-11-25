"""Headless Itasca console fail-fast runner (bytepack/Ok(o) modal + *** syntax stall killer)."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import re
import subprocess
import sys
import threading
from pathlib import Path


def _kernel32_job_api():
    """Return kernel32 handle with explicit 64-bit Win32 Job API argtypes/restype."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.SetInformationJobObject.restype = wintypes.BOOL
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.AssignProcessToJobObject.restype = wintypes.BOOL
    k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k32.TerminateJobObject.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL
    return k32


def _attach_kill_on_close_job(pid: int) -> int | None:
    """Attach a Windows KILL_ON_JOB_CLOSE Job Object to pid so OS kernel guarantees 0 zombies."""
    if sys.platform != "win32" or pid <= 0:
        return None
    try:
        k32 = _kernel32_job_api()
        hjob = k32.CreateJobObjectW(None, None)
        if not hjob:
            return None

        class _IO(ctypes.Structure):
            _fields_ = [(f"f{i}", ctypes.c_uint64) for i in range(6)]

        class _BASIC(ctypes.Structure):
            _fields_ = [
                ("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
                ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("e", wintypes.DWORD),
                ("f", ctypes.c_size_t), ("g", wintypes.DWORD), ("h", wintypes.DWORD),
            ]

        class _EXT(ctypes.Structure):
            _fields_ = [
                ("Basic", _BASIC), ("Io", _IO),
                ("p1", ctypes.c_size_t), ("p2", ctypes.c_size_t),
                ("p3", ctypes.c_size_t), ("p4", ctypes.c_size_t),
            ]

        info = _EXT()
        info.Basic.LimitFlags = 0x00002000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(hjob, 9, ctypes.byref(info), ctypes.sizeof(info)):
            k32.CloseHandle(hjob)
            return None
        hproc = k32.OpenProcess(0x1F0FFF, False, int(pid))
        if not hproc:
            k32.CloseHandle(hjob)
            return None
        try:
            if not k32.AssignProcessToJobObject(hjob, hproc):
                k32.CloseHandle(hjob)
                return None
        finally:
            k32.CloseHandle(hproc)
        return int(hjob)
    except Exception:
        return None


def _close_job_handle(hjob: int | None, *, terminate: bool = False) -> None:
    if not hjob or sys.platform != "win32":
        return
    try:
        k32 = _kernel32_job_api()
        if terminate:
            k32.TerminateJobObject(hjob, 1)
        k32.CloseHandle(hjob)
    except Exception:
        pass

_MODAL_FATAL_RE = re.compile(
    r"Data format error on restore|integer bytepack|Ok\(o\)\s*:", re.IGNORECASE
)
_CONSOLE_SYNTAX_ERROR_RE = re.compile(r"^\s*\*{3}\s+(?!\*)\S")
_PY_TRACEBACK_RE = re.compile(r"^\s*Traceback \(most recent call last\):", re.MULTILINE)
_PY_EXC_LINE_RE = re.compile(
    r"^\s*(?:[A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception)|AssertionError|SystemExit|KeyboardInterrupt)\s*:\s*.*$"
)


def detect_console_failure_reason(stdout: str) -> str | None:
    """Detect fatal console/Python failure lines even when `finally: program exit` yields rc=0."""
    if not stdout:
        return None
    if _MODAL_FATAL_RE.search(stdout):
        return "CORRUPT_SAV_MODAL_KILLED"
    lines = stdout.splitlines()
    for ln in lines:
        if _CONSOLE_SYNTAX_ERROR_RE.match(ln):
            return ln.strip()[:200]
    has_tb = bool(_PY_TRACEBACK_RE.search(stdout))
    for ln in reversed(lines):
        if _PY_EXC_LINE_RE.match(ln):
            prefix = "Python Traceback: " if has_tb else "Python Error: "
            return (prefix + ln.strip())[:220]
    if has_tb:
        return "Python Traceback (most recent call last)"
    return None


def _kill_process_tree(proc: subprocess.Popen[str]) -> None:
    """Terminate the entire solver process tree on Windows (`taskkill /T /F`) with safe fallback."""
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
            return
        except Exception:
            pass
    try:
        proc.kill()
    except Exception:
        pass


def run_console_fail_fast(
    cmd: list[str],
    *,
    timeout_sec: int = 120,
    cwd: str | Path | None = None,
    syntax_grace_sec: float = 1.5,
) -> tuple[int, str, str, bool]:
    """Run headless Itasca console with stdin=DEVNULL and <2s kill on modal or *** syntax stalls."""
    popen_kwargs: dict[str, object] = {}
    if sys.platform == "win32" and hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd) if cwd is not None else None,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        **popen_kwargs,
    )
    hjob = _attach_kill_on_close_job(getattr(proc, "pid", 0))
    chunks: list[str] = []
    fatal_hit = threading.Event()
    syntax_killed = threading.Event()
    syntax_timer: list[threading.Timer | None] = [None]

    def _kill_syntax_stall() -> None:
        if proc.poll() is None:
            syntax_killed.set()
            try:
                _kill_process_tree(proc)
            except Exception:
                pass

    def _reader() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            chunks.append(line)
            if _MODAL_FATAL_RE.search(line):
                fatal_hit.set()
                try:
                    _kill_process_tree(proc)
                except Exception:
                    pass
                break
            if syntax_timer[0] is None and _CONSOLE_SYNTAX_ERROR_RE.match(line):
                tm = threading.Timer(max(0.2, float(syntax_grace_sec)), _kill_syntax_stall)
                tm.daemon = True
                syntax_timer[0] = tm
                tm.start()

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    timed_out = False
    try:
        proc.wait(timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            _kill_process_tree(proc)
        except Exception:
            pass
    finally:
        if syntax_timer[0] is not None:
            syntax_timer[0].cancel()
        _close_job_handle(hjob, terminate=(timed_out or fatal_hit.is_set() or syntax_killed.is_set()))
    t.join(timeout=2.0)
    out = "".join(chunks)
    if fatal_hit.is_set():
        return 65, out, "CORRUPT_SAV_MODAL_KILLED", False
    if syntax_killed.is_set():
        return 66, out, "CONSOLE_SYNTAX_ERROR_KILLED", False
    if timed_out:
        return 124, out, "", True
    rc = int(proc.returncode or 0)
    if rc == 0:
        hidden_err = detect_console_failure_reason(out)
        if hidden_err:
            return 67, out, f"CONSOLE_TRACEBACK_OR_ERROR: {hidden_err}", False
    return rc, out, "", False


def detect_branch_retry_spin(
    scripts: list[Path],
    trials_dir: Path | None = None,
    *,
    threshold: int = 3,
) -> dict[str, object] | None:
    """Detect >=threshold versioned retries (e.g. A1_dry_v4+) on the same branch stem to trigger premise audit."""
    ver_re = re.compile(r"^(.+?)_v(\d+)$", re.IGNORECASE)
    for scr in scripts:
        m = ver_re.match(Path(scr).stem)
        if m and int(m.group(2)) > threshold:
            return {
                "code": "FUSE_RETRY_SPIN_WARNING",
                "branch_stem": m.group(1),
                "version": int(m.group(2)),
                "threshold": threshold,
                "action": "Stop blind parameter retries; audit metric formula, denominator scale, and boundary premise first.",
            }
    if trials_dir is not None and Path(trials_dir).parent.is_dir():
        stems: dict[str, set[int]] = {}
        for d in Path(trials_dir).parent.iterdir():
            if d.is_dir():
                m = ver_re.match(d.name)
                if m:
                    stems.setdefault(m.group(1), set()).add(int(m.group(2)))
        for st, vers in stems.items():
            if len(vers) >= threshold:
                return {"code": "FUSE_RETRY_SPIN_WARNING", "branch_stem": st, "versions": sorted(vers), "threshold": threshold}
    return None
