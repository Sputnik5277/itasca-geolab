from __future__ import annotations
import ctypes
from ctypes import wintypes
import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)

JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9
JOB_OBJECT_BASIC_PROCESS_ID_LIST_CLASS = 3
JOB_OBJECT_ASSOCIATE_COMPLETION_PORT_CLASS = 7
JOB_OBJECT_MSG_ACTIVE_PROCESS_ZERO = 4
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
PROCESS_ALL_ACCESS = 0x1F0FFF
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
CREATE_SUSPENDED = 0x00000004
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000
STARTF_USESTDHANDLES = 0x00000100
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
CREATE_ALWAYS = 2
FILE_ATTRIBUTE_NORMAL = 0x80
HANDLE_FLAG_INHERIT = 0x00000001
INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value

NTSTATUS_NAMES = {
    0xC0000005: "STATUS_ACCESS_VIOLATION (0xC0000005)",
    0xC0000409: "STATUS_STACK_BUFFER_OVERRUN (0xC0000409)",
    0xC00000FD: "STATUS_STACK_OVERFLOW (0xC00000FD)",
    0xC000013A: "STATUS_CONTROL_C_EXIT (0xC000013A)",
    0x40010004: "DBG_TERMINATE_PROCESS (0x40010004)",
}

DISALLOWED_WINDOW_CLASSES = frozenset({
    "#32770",          # Win32 modal dialog / error box
    "QSplashScreen",   # Qt startup splash
    "QMessageBox",     # Qt modal dialog
    "QDialog",         # Qt transient dialog
    "QToolTip",
})


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", ctypes.c_void_p),
        ("bInheritHandle", wintypes.BOOL),
    ]


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR), ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD), ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.POINTER(ctypes.c_byte)),
        ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD),
    ]


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64), ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64), ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64), ("OtherTransferCount", ctypes.c_uint64),
    ]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class JOBOBJECT_ASSOCIATE_COMPLETION_PORT(ctypes.Structure):
    _fields_ = [('CompletionKey', ctypes.c_void_p), ('CompletionPort', wintypes.HANDLE)]


class _PIDListHeader(ctypes.Structure):
    _fields_ = [
        ("NumberOfAssignedProcesses", wintypes.DWORD),
        ("NumberOfProcessIdsInList", wintypes.DWORD),
        ("ProcessIdList", ctypes.c_size_t * 64),
    ]


kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
kernel32.CreateJobObjectW.restype = wintypes.HANDLE
kernel32.CreateIoCompletionPort.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.c_size_t, wintypes.DWORD]
kernel32.CreateIoCompletionPort.restype = wintypes.HANDLE
kernel32.GetQueuedCompletionStatus.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(ctypes.c_void_p), wintypes.DWORD]
kernel32.GetQueuedCompletionStatus.restype = wintypes.BOOL
kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
kernel32.SetInformationJobObject.restype = wintypes.BOOL
kernel32.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
kernel32.QueryInformationJobObject.restype = wintypes.BOOL
kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
kernel32.TerminateJobObject.restype = wintypes.BOOL
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
kernel32.ResumeThread.restype = wintypes.DWORD
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.WaitForSingleObject.restype = wintypes.DWORD
kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
kernel32.GetExitCodeProcess.restype = wintypes.BOOL
kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(SECURITY_ATTRIBUTES), wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.CreateProcessW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(STARTUPINFOW), ctypes.POINTER(PROCESS_INFORMATION)]
kernel32.CreateProcessW.restype = wintypes.BOOL


def decode_exit_code(rc: int | None) -> str:
    if rc is None:
        return "STILL_RUNNING"
    u32 = rc & 0xFFFFFFFF
    if u32 in NTSTATUS_NAMES:
        return NTSTATUS_NAMES[u32]
    if u32 >= 0x80000000:
        return f"NTSTATUS_0x{u32:08X}"
    return f"EXIT_{rc}"


class ManagedProcess:
    """Handle wrapper for a process atomically bound to a Win32JobObject via CREATE_SUSPENDED."""

    def __init__(self, pid: int, h_process: int, h_log: int | None = None) -> None:
        self.pid = int(pid)
        self._h_process = h_process
        self._h_log = h_log
        self.returncode: int | None = None

    def poll(self) -> int | None:
        if self.returncode is not None:
            return self.returncode
        if not self._h_process:
            return self.returncode
        code = wintypes.DWORD(0)
        if kernel32.GetExitCodeProcess(self._h_process, ctypes.byref(code)):
            if code.value != 259:  # STILL_ACTIVE
                self.returncode = int(code.value)
                return self.returncode
        return None

    def wait(self, timeout: float | None = None) -> int:
        if self.returncode is not None:
            return self.returncode
        ms = 0xFFFFFFFF if timeout is None else max(0, int(timeout * 1000))
        res = kernel32.WaitForSingleObject(self._h_process, ms)
        if res == 0x00000102:  # WAIT_TIMEOUT
            raise subprocess.TimeoutExpired(cmd=f"pid={self.pid}", timeout=timeout or 0)
        code = wintypes.DWORD(0)
        kernel32.GetExitCodeProcess(self._h_process, ctypes.byref(code))
        self.returncode = int(code.value)
        return self.returncode

    def close_handles(self) -> None:
        if self._h_log and self._h_log != INVALID_HANDLE_VALUE:
            kernel32.CloseHandle(self._h_log)
            self._h_log = None
        if self._h_process:
            kernel32.CloseHandle(self._h_process)
            self._h_process = None


class Win32JobObject:
    """Win32 Job Object with KILL_ON_JOB_CLOSE, atomic CREATE_SUSPENDED spawn, and synchronous drain."""

    def __init__(self, name: str | None = None) -> None:
        self.handle = kernel32.CreateJobObjectW(None, name)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = kernel32.SetInformationJobObject(
            self.handle,
            JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        if not ok:
            err = ctypes.get_last_error()
            self.close()
            raise ctypes.WinError(err)
        self._iocp = kernel32.CreateIoCompletionPort(INVALID_HANDLE_VALUE, None, 0, 1)
        if self._iocp:
            assoc = JOBOBJECT_ASSOCIATE_COMPLETION_PORT(ctypes.c_void_p(self.handle), self._iocp)
            kernel32.SetInformationJobObject(self.handle, JOB_OBJECT_ASSOCIATE_COMPLETION_PORT_CLASS, ctypes.byref(assoc), ctypes.sizeof(assoc))
        self._spawned_handles: list[int] = []

    def assign_pid(self, pid: int) -> None:
        hproc = kernel32.OpenProcess(PROCESS_ALL_ACCESS, False, int(pid))
        if not hproc:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            ok = kernel32.AssignProcessToJobObject(self.handle, hproc)
            if not ok:
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            kernel32.CloseHandle(hproc)

    def spawn_in_job(
        self,
        cmd: list[str],
        *,
        cwd: Path | str | None = None,
        log_path: Path | None = None,
        no_window: bool = True,
    ) -> ManagedProcess:
        """Atomically spawn process CREATE_SUSPENDED -> AssignProcessToJobObject -> ResumeThread (0 TOCTOU)."""
        cmdline = subprocess.list2cmdline([str(x) for x in cmd])
        cmd_buf = ctypes.create_unicode_buffer(cmdline)
        si = STARTUPINFOW()
        si.cb = ctypes.sizeof(STARTUPINFOW)
        pi = PROCESS_INFORMATION()

        h_log = None
        h_nul = None
        inherit = False
        if log_path is not None:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            sa = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), None, True)
            h_log = kernel32.CreateFileW(
                str(log_path), GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE,
                ctypes.byref(sa), CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, None,
            )
            if h_log == INVALID_HANDLE_VALUE:
                raise ctypes.WinError(ctypes.get_last_error())
            h_nul = kernel32.CreateFileW(
                "NUL", 0x80000000, FILE_SHARE_READ | FILE_SHARE_WRITE,
                ctypes.byref(sa), 3, FILE_ATTRIBUTE_NORMAL, None,
            )
            si.dwFlags = STARTF_USESTDHANDLES
            si.hStdInput = h_nul if h_nul != INVALID_HANDLE_VALUE else None
            si.hStdOutput = h_log
            si.hStdError = h_log
            inherit = True

        flags = CREATE_SUSPENDED | CREATE_NEW_PROCESS_GROUP | (CREATE_NO_WINDOW if no_window else 0)
        ok = kernel32.CreateProcessW(
            None, cmd_buf, None, None, inherit, flags, None,
            str(cwd) if cwd else None, ctypes.byref(si), ctypes.byref(pi),
        )
        if h_nul and h_nul != INVALID_HANDLE_VALUE:
            kernel32.CloseHandle(h_nul)
        if not ok:
            err = ctypes.get_last_error()
            if h_log and h_log != INVALID_HANDLE_VALUE:
                kernel32.CloseHandle(h_log)
            raise ctypes.WinError(err)

        try:
            if not kernel32.AssignProcessToJobObject(self.handle, pi.hProcess):
                err = ctypes.get_last_error()
                kernel32.TerminateProcess(pi.hProcess, 1)
                raise ctypes.WinError(err)
            if kernel32.ResumeThread(pi.hThread) == 0xFFFFFFFF:
                err = ctypes.get_last_error()
                kernel32.TerminateProcess(pi.hProcess, 1)
                raise ctypes.WinError(err)
        finally:
            kernel32.CloseHandle(pi.hThread)
        # Close our parent copy of log handle immediately so only child holds it (enables clean drain)
        if h_log and h_log != INVALID_HANDLE_VALUE:
            kernel32.CloseHandle(h_log)
            h_log = None
        self._spawned_handles.append(pi.hProcess)
        return ManagedProcess(pi.dwProcessId, pi.hProcess, None)

    def active_pids(self) -> list[int]:
        if not self.handle:
            return []
        buf = _PIDListHeader()
        ret_len = wintypes.DWORD(0)
        ok = kernel32.QueryInformationJobObject(
            self.handle, JOB_OBJECT_BASIC_PROCESS_ID_LIST_CLASS,
            ctypes.byref(buf), ctypes.sizeof(buf), ctypes.byref(ret_len),
        )
        if not ok:
            return []
        return [int(buf.ProcessIdList[i]) for i in range(int(buf.NumberOfProcessIdsInList))]

    def peak_memory_bytes(self) -> int:
        if not self.handle:
            return 0
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        ret_len = wintypes.DWORD(0)
        ok = kernel32.QueryInformationJobObject(
            self.handle, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
            ctypes.byref(info), ctypes.sizeof(info), ctypes.byref(ret_len),
        )
        return int(info.PeakJobMemoryUsed) if ok else 0

    def terminate(self, exit_code: int = 1) -> None:
        if self.handle:
            kernel32.TerminateJobObject(self.handle, exit_code)

    def terminate_and_drain(self, exit_code: int = 1, wait_timeout_s: float = 5.0) -> list[int]:
        """Terminate Job tree and wait for IOCP JOB_OBJECT_MSG_ACTIVE_PROCESS_ZERO + handle release (0 WinError 32)."""
        self.terminate(exit_code)
        deadline = time.perf_counter() + wait_timeout_s
        if getattr(self, "_iocp", None):
            nbytes = wintypes.DWORD(0)
            ckey = ctypes.c_size_t(0)
            ov = ctypes.c_void_p(0)
            while time.perf_counter() < deadline:
                if not self.active_pids():
                    break
                rem_ms = max(20, min(200, int((deadline - time.perf_counter()) * 1000)))
                ok = kernel32.GetQueuedCompletionStatus(self._iocp, ctypes.byref(nbytes), ctypes.byref(ckey), ctypes.byref(ov), rem_ms)
                if ok and nbytes.value == JOB_OBJECT_MSG_ACTIVE_PROCESS_ZERO:
                    break
        # Also wait on every spawned root process handle + brief NTFS handle-reclaim settle
        for hp in getattr(self, "_spawned_handles", ()):
            if hp:
                kernel32.WaitForSingleObject(hp, 500)
        while time.perf_counter() < deadline:
            if not self.active_pids():
                time.sleep(0.08)
                return []
            time.sleep(0.03)
        return self.active_pids()

    def close(self) -> None:
        if getattr(self, "_iocp", None):
            kernel32.CloseHandle(self._iocp)
            self._iocp = None
        if self.handle:
            kernel32.CloseHandle(self.handle)
            self.handle = None

    def __enter__(self) -> "Win32JobObject":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        try:
            self.terminate_and_drain(1)
        finally:
            self.close()


def is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, int(pid))
    if not h:
        return False
    try:
        code = wintypes.DWORD(0)
        if not kernel32.GetExitCodeProcess(h, ctypes.byref(code)):
            return False
        return code.value == 259
    finally:
        kernel32.CloseHandle(h)


def enumerate_process_windows(pid: int) -> list[dict[str, Any]]:
    """Return visible top-level windows with class name and title for a given PID."""
    found: list[dict[str, Any]] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, lparam):
        win_pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(win_pid))
        if win_pid.value == pid and user32.IsWindowVisible(hwnd) and user32.GetWindow(hwnd, 4) == 0:
            cls_buf = ctypes.create_unicode_buffer(256)
            ttl_buf = ctypes.create_unicode_buffer(512)
            user32.GetClassNameW(hwnd, cls_buf, 256)
            user32.GetWindowTextW(hwnd, ttl_buf, 512)
            found.append({"hwnd": int(hwnd), "class_name": cls_buf.value, "title": ttl_buf.value})
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return found


DISALLOWED_STARTUP_TITLES = frozenset({
    "pfc2d900", "pfc3d900", "flac2d900", "flac3d900", "3dec900", "udec700",
    "itasca user interface", "qtopenglproxytest", "default ime", "msctfime ui",
})


def get_main_window_handle(pid: int, *, expected_title_tokens: tuple[str, ...] = ()) -> int:
    """Return non-zero HWND only for a genuine main window (filters out SplashScreen, #32770 & transient startup titles)."""
    for w in enumerate_process_windows(pid):
        cls = w["class_name"]
        ttl = w["title"].strip()
        if cls in DISALLOWED_WINDOW_CLASSES or "Splash" in cls or "MessageBox" in cls:
            continue
        if ttl.lower() in DISALLOWED_STARTUP_TITLES:
            continue
        if expected_title_tokens:
            low = ttl.lower()
            if not any(tok.lower() in low for tok in expected_title_tokens):
                continue
        elif not ttl:
            continue
        return int(w["hwnd"])
    return 0


def write_crash_evidence(
    dump_dir: Path,
    *,
    job_id: str,
    pid: int,
    exit_code: int,
    product: str,
    driver: str,
    log_path: Path | None,
    peak_mem_bytes: int,
    extra: dict[str, Any] | None = None,
) -> Path:
    dump_dir.mkdir(parents=True, exist_ok=True)
    tail = ""
    if log_path and log_path.exists():
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-4000:]
    manifest = {
        "job_id": job_id,
        "pid": pid,
        "exit_code": exit_code,
        "exit_code_hex": f"0x{(exit_code & 0xFFFFFFFF):08X}",
        "decoded_status": decode_exit_code(exit_code),
        "product": product,
        "driver": driver,
        "peak_memory_bytes": peak_mem_bytes,
        "captured_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "log_path": str(log_path) if log_path else None,
        "log_tail": tail,
        "extra": extra or {},
    }
    out = dump_dir / f"crash_{job_id}_{pid}.json"
    out.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return out
