"""Zero-dependency Win32 ConPTY & batch driver for UDEC 7.00 Release 105.

Implements the P0 hardening rules identified in L197 benchmark against Microsoft
ConPTY guidelines:
1. Dedicated background ReadFile drain thread preventing 4-64 KB pipe deadlocks.
2. Explicit dwFlags=0 on CreatePseudoConsole (forbids PSEUDOCONSOLE_INHERIT_CURSOR).
3. STARTF_USESTDHANDLES NULL isolation so UDEC stdio never leaks to parent/MCP stdout.
4. Prompt-paced line dispatch + `program log on/off` flush + unique sentinel sync.
5. Timeout-enforced TerminateProcess cleanup + `quit`/`d` exit against Fortran abort.
6. Deterministic teardown ordering: CancelIoEx -> CloseHandle(pty_out_r) -> ClosePseudoConsole.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Any, Protocol
import uuid

DEFAULT_UDEC_CONSOLE_EXE = Path(
    r"D:\Program Files\Itasca\UDEC700\exe64\udec700_console.exe"
)

PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE = 0x00020016
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
STARTF_USESTDHANDLES = 0x00000100
WAIT_OBJECT_0 = 0x00000000

_RE_ANSI = re.compile(
    r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x08"
)
# Forbidden under UDEC 7.0: udec700.dll lacks module2d007 singleton -> 0xC0000409.
_RE_LOAD_PYTHON = re.compile(
    r"(?:\bload\s+module\s+['\"]?python['\"]?|\bprogram\s+load\b.*\bpython\b)",
    re.IGNORECASE,
)
# Forbidden in headless mode: PLOT / GIICPLOT stall or crash without GUI.
_RE_HEADLESS_PLOT = re.compile(r"^\s*(?:plot|giicplot)\b", re.IGNORECASE)
_RE_DISCARD_CONFIRM_CMD = re.compile(r"^\s*(?:model\s+(?:new|restore)|new)\b", re.IGNORECASE)


class UdecSafetyError(ValueError):
    """Raised when a UDEC command violates headless/host safety guardrails."""


def resolve_udec_console_exe(udec_exe: str | Path | None = None) -> Path:
    """Locate `udec700_console.exe` from explicit arg, env var, or default path."""
    raw = (
        str(udec_exe).strip()
        if udec_exe is not None and str(udec_exe).strip()
        else os.environ.get("ITASCA_UDEC_CONSOLE_EXE", "").strip()
    )
    path = Path(raw) if raw else DEFAULT_UDEC_CONSOLE_EXE
    if not path.is_file():
        raise FileNotFoundError(f"udec700_console.exe not found: {path}")
    return path


def validate_udec_commands(
    commands: str, *, allow_plot: bool = False, work_dir: str | Path | None = None, _visited: set[Path] | None = None, _depth: int = 0
) -> None:
    """Block fatal/unsupported UDEC 7.0 commands, REA-151 CRITICALs, and nested `call` targets."""
    if not isinstance(commands, str) or not commands.strip():
        raise UdecSafetyError("UDEC commands must not be empty.")
    for lineno, raw_line in enumerate(commands.splitlines(), start=1):
        code = raw_line.split(";", 1)[0].strip()
        if not code:
            continue
        if _RE_LOAD_PYTHON.search(code):
            raise UdecSafetyError(f"Line {lineno}: UDEC 7.0 has no embedded Python host; 'program load module python' triggers 0xC0000409 fastfail.")
        if not allow_plot and _RE_HEADLESS_PLOT.match(code):
            raise UdecSafetyError(f"Line {lineno}: headless UDEC 7.0 forbids PLOT/GIICPLOT commands.")
    from itasca_geolab.code.udec import validate_udec_call_targets_and_rea151
    validate_udec_call_targets_and_rea151(commands, allow_plot=allow_plot, work_dir=work_dir, _visited=_visited, _depth=_depth)


def strip_ansi(text: str) -> str:
    """Strip ConPTY VT100 control sequences from raw terminal stream."""
    return _RE_ANSI.sub("", text)


def _strip_echo_and_sentinel(lines: list[str], sentinel: str) -> str:
    """Drop trailing echoed `udec>['sentinel']` and sentinel lines."""
    out = list(lines)
    while out and not out[-1].strip():
        out.pop()
    if out and out[-1].strip() == sentinel:
        out.pop()
    if out and sentinel in out[-1] and "['" in out[-1]:
        out.pop()
    return "\n".join(out)


def parse_log_delta(delta_text: str, sentinel: str) -> tuple[bool, str, list[str]]:
    """Check whether standalone sentinel line arrived in log delta and extract errors."""
    normalized = delta_text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    found_idx = -1
    for idx, line in enumerate(lines):
        if line.strip() == sentinel:
            found_idx = idx
            break
    if found_idx < 0:
        return False, "", []
    clean_output = _strip_echo_and_sentinel(lines[: found_idx + 1], sentinel)
    errors = [ln for ln in clean_output.splitlines() if ln.lstrip().startswith("***")]
    return True, clean_output, errors


def clean_exec_log_delta(delta_text: str, sentinel: str) -> tuple[str, list[str]]:
    """Extract clean output and `***` errors from flushed `program log on..off` delta."""
    normalized = delta_text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    # Drop leading `Logging started` header block if present at start of delta.
    if lines and lines[0].startswith("*****"):
        star_seen = 0
        cut = 0
        for idx, ln in enumerate(lines[:12]):
            if ln.startswith("*****"):
                star_seen += 1
                if star_seen >= 2:
                    cut = idx + 1
                    break
        lines = lines[cut:]

    found_idx = -1
    for idx, line in enumerate(lines):
        if line.strip() == sentinel:
            found_idx = idx
            break
    if found_idx >= 0:
        clean_output = _strip_echo_and_sentinel(lines[: found_idx + 1], sentinel)
    else:
        # Fallback: strip trailing `program log off` footer if sentinel wasn't logged.
        while lines and (not lines[-1].strip() or "Logging ended" in lines[-1] or lines[-1].startswith("*****") or "program log off" in lines[-1]):
            lines.pop()
        clean_output = "\n".join(lines)
    errors = [ln for ln in clean_output.splitlines() if ln.lstrip().startswith("***")]
    return clean_output, errors


class Win32Backend(Protocol):
    """Minimal Win32 ConPTY & process backend protocol (injectable for tests)."""

    def create_pipe(self) -> tuple[Any, Any]: ...
    def create_pseudo_console(self, cols: int, rows: int, h_in_r: Any, h_out_w: Any) -> Any: ...
    def init_attr_list(self, h_pc: Any) -> Any: ...
    def delete_attr_list(self, attr_buf: Any) -> None: ...
    def create_process(self, cmd_line: str, work_dir: str | None, attr_buf: Any) -> tuple[Any, Any, int]: ...
    def read_file(self, handle: Any, size: int = 8192) -> tuple[bytes, int]: ...
    def write_file(self, handle: Any, data: bytes) -> int: ...
    def cancel_io_ex(self, handle: Any) -> bool: ...
    def wait_process(self, h_proc: Any, timeout_ms: int) -> int: ...
    def get_exit_code(self, h_proc: Any) -> int: ...
    def terminate_process(self, h_proc: Any, code: int = 1) -> bool: ...
    def close_handle(self, handle: Any) -> None: ...
    def close_pseudo_console(self, h_pc: Any) -> None: ...


class _COORD(ctypes.Structure):
    _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]


class _STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.c_void_p),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
        ("lpAttributeList", ctypes.c_void_p),
    ]


class _PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


class _RealWin32Api:
    """Direct ctypes kernel32 wrapper (64-bit safe HANDLE/pointer argtypes)."""

    def __init__(self) -> None:
        if os.name != "nt":
            raise RuntimeError("Win32 ConPTY backend is only available on Windows.")
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)

        k32.CreatePipe.argtypes = [
            ctypes.POINTER(wintypes.HANDLE),
            ctypes.POINTER(wintypes.HANDLE),
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        k32.CreatePipe.restype = wintypes.BOOL

        k32.CreatePseudoConsole.argtypes = [
            _COORD,
            wintypes.HANDLE,
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        k32.CreatePseudoConsole.restype = ctypes.c_long

        k32.ClosePseudoConsole.argtypes = [ctypes.c_void_p]
        k32.ClosePseudoConsole.restype = None

        k32.InitializeProcThreadAttributeList.argtypes = [
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        k32.InitializeProcThreadAttributeList.restype = wintypes.BOOL

        k32.UpdateProcThreadAttribute.argtypes = [
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.c_size_t,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        k32.UpdateProcThreadAttribute.restype = wintypes.BOOL

        k32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
        k32.DeleteProcThreadAttributeList.restype = None

        k32.CreateProcessW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.LPWSTR,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.BOOL,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.LPCWSTR,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        k32.CreateProcessW.restype = wintypes.BOOL

        k32.ReadFile.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p,
        ]
        k32.ReadFile.restype = wintypes.BOOL

        k32.WriteFile.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p,
        ]
        k32.WriteFile.restype = wintypes.BOOL

        k32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        k32.CancelIoEx.restype = wintypes.BOOL

        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.WaitForSingleObject.restype = wintypes.DWORD

        k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.GetExitCodeProcess.restype = wintypes.BOOL

        k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k32.TerminateProcess.restype = wintypes.BOOL

        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL

        self._k32 = k32

    def create_pipe(self) -> tuple[wintypes.HANDLE, wintypes.HANDLE]:
        h_r, h_w = wintypes.HANDLE(), wintypes.HANDLE()
        if not self._k32.CreatePipe(ctypes.byref(h_r), ctypes.byref(h_w), None, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        return h_r, h_w

    def create_pseudo_console(self, cols: int, rows: int, h_in_r: Any, h_out_w: Any) -> ctypes.c_void_p:
        h_pc = ctypes.c_void_p()
        # Explicitly keep dwFlags=0 (never set PSEUDOCONSOLE_INHERIT_CURSOR).
        hr = self._k32.CreatePseudoConsole(_COORD(cols, rows), h_in_r, h_out_w, 0, ctypes.byref(h_pc))
        if hr != 0:
            raise OSError(f"CreatePseudoConsole failed: HRESULT={hr:#x}")
        return h_pc

    def init_attr_list(self, h_pc: Any) -> Any:
        size = ctypes.c_size_t(0)
        self._k32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        buf = ctypes.create_string_buffer(size.value)
        if not self._k32.InitializeProcThreadAttributeList(buf, 1, 0, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        pc_ptr = h_pc.value if isinstance(h_pc, ctypes.c_void_p) else int(h_pc)
        if not self._k32.UpdateProcThreadAttribute(
            buf,
            0,
            PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE,
            ctypes.c_void_p(pc_ptr),
            ctypes.sizeof(ctypes.c_void_p),
            None,
            None,
        ):
            self._k32.DeleteProcThreadAttributeList(buf)
            raise ctypes.WinError(ctypes.get_last_error())
        return buf

    def delete_attr_list(self, attr_buf: Any) -> None:
        self._k32.DeleteProcThreadAttributeList(attr_buf)

    def create_process(self, cmd_line: str, work_dir: str | None, attr_buf: Any) -> tuple[Any, Any, int]:
        si = _STARTUPINFOEXW()
        si.cb = ctypes.sizeof(_STARTUPINFOEXW)
        # Isolate child stdio from parent pipes (e.g. pytest / FastMCP stdio) -> bind to ConPTY.
        si.dwFlags = STARTF_USESTDHANDLES
        si.hStdInput = None
        si.hStdOutput = None
        si.hStdError = None
        si.lpAttributeList = ctypes.cast(attr_buf, ctypes.c_void_p)
        pi = _PROCESS_INFORMATION()
        cmd_buf = ctypes.create_unicode_buffer(cmd_line)
        ok = self._k32.CreateProcessW(
            None,
            cmd_buf,
            None,
            None,
            False,
            EXTENDED_STARTUPINFO_PRESENT,
            None,
            work_dir,
            ctypes.byref(si),
            ctypes.byref(pi),
        )
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
        return pi.hProcess, pi.hThread, int(pi.dwProcessId)

    def read_file(self, handle: Any, size: int = 8192) -> tuple[bytes, int]:
        buf = ctypes.create_string_buffer(size)
        nread = wintypes.DWORD(0)
        ok = self._k32.ReadFile(handle, buf, size, ctypes.byref(nread), None)
        if not ok:
            return b"", int(ctypes.get_last_error())
        return buf.raw[: nread.value], 0

    def write_file(self, handle: Any, data: bytes) -> int:
        written = wintypes.DWORD(0)
        buf = ctypes.create_string_buffer(data, len(data))
        ok = self._k32.WriteFile(handle, buf, len(data), ctypes.byref(written), None)
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
        return int(written.value)

    def cancel_io_ex(self, handle: Any) -> bool:
        return bool(self._k32.CancelIoEx(handle, None))

    def wait_process(self, h_proc: Any, timeout_ms: int) -> int:
        return int(self._k32.WaitForSingleObject(h_proc, timeout_ms))

    def get_exit_code(self, h_proc: Any) -> int:
        code = wintypes.DWORD(999)
        self._k32.GetExitCodeProcess(h_proc, ctypes.byref(code))
        return int(code.value)

    def terminate_process(self, h_proc: Any, code: int = 1) -> bool:
        return bool(self._k32.TerminateProcess(h_proc, code))

    def close_handle(self, handle: Any) -> None:
        self._k32.CloseHandle(handle)

    def close_pseudo_console(self, h_pc: Any) -> None:
        self._k32.ClosePseudoConsole(h_pc)


@dataclass
class UdecConptySession:
    """Persistent headless UDEC 7.0 REPL session backed by Win32 ConPTY."""

    udec_exe: str | Path | None = None
    work_dir: str | Path | None = None
    allow_plot: bool = False
    cols: int = 120
    rows: int = 40
    backend: Win32Backend | None = None

    pid: int | None = field(default=None, init=False)
    log_path: Path | None = field(default=None, init=False)
    drained_bytes: int = field(default=0, init=False)
    terminated_forcibly: bool = field(default=False, init=False)
    exit_code: int | None = field(default=None, init=False)

    _api: Win32Backend | None = field(default=None, init=False, repr=False)
    _pty_in_w: Any = field(default=None, init=False, repr=False)
    _pty_out_r: Any = field(default=None, init=False, repr=False)
    _h_pc: Any = field(default=None, init=False, repr=False)
    _attr_buf: Any = field(default=None, init=False, repr=False)
    _h_proc: Any = field(default=None, init=False, repr=False)
    _h_thread: Any = field(default=None, init=False, repr=False)
    _drain_thread: threading.Thread | None = field(default=None, init=False, repr=False)
    _stop_drain: threading.Event = field(default_factory=threading.Event, init=False, repr=False)
    _pty_buf: bytearray = field(default_factory=bytearray, init=False, repr=False)
    _pty_buf_base: int = field(default=0, init=False, repr=False)
    _ring_lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _io_lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _owns_tmpdir: bool = field(default=False, init=False, repr=False)
    _session_dir: Path | None = field(default=None, init=False, repr=False)
    _opened: bool = field(default=False, init=False, repr=False)
    _closed: bool = field(default=False, init=False, repr=False)
    _close_summary: dict[str, Any] | None = field(default=None, init=False, repr=False)

    _MAX_PTY_BUF = 131072

    def _drain_loop(self) -> None:
        api = self._api
        out_r = self._pty_out_r
        if api is None or out_r is None:
            return
        while not self._stop_drain.is_set():
            chunk, err = api.read_file(out_r, 8192)
            if chunk:
                with self._ring_lock:
                    self.drained_bytes += len(chunk)
                    self._pty_buf.extend(chunk)
                    if len(self._pty_buf) > self._MAX_PTY_BUF:
                        drop = len(self._pty_buf) - self._MAX_PTY_BUF
                        del self._pty_buf[:drop]
                        self._pty_buf_base += drop
                continue
            if err != 0 or self._stop_drain.is_set():
                break

    def _pty_mark(self) -> int:
        with self._ring_lock:
            return self.drained_bytes

    def _pty_since(self, mark: int) -> str:
        with self._ring_lock:
            rel = max(0, mark - self._pty_buf_base)
            raw = bytes(self._pty_buf[rel:])
        return strip_ansi(raw.decode("utf-8", errors="replace"))

    def _write_all(self, text: str) -> None:
        assert self._api is not None and self._pty_in_w is not None
        normalized = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
        payload = normalized.encode("utf-8")
        view = memoryview(payload)
        sent = 0
        while sent < len(payload):
            chunk = bytes(view[sent : sent + 4096])
            n = self._api.write_file(self._pty_in_w, chunk)
            if n <= 0:
                raise OSError("WriteFile wrote 0 bytes to ConPTY input pipe")
            sent += n

    def _wait_pty_prompt(
        self,
        mark: int,
        deadline: float,
        *,
        sentinel: str | None = None,
        require_newline: bool = True,
        auto_discard: bool = False,
    ) -> tuple[bool, bool, str]:
        assert self._api is not None and self._h_proc is not None
        discard_sent = False
        while True:
            text = self._pty_since(mark)
            norm = text.replace("\r\n", "\n").replace("\r", "\n")
            if auto_discard and not discard_sent and "Discard(d)" in norm:
                self._write_all("d\n")
                discard_sent = True
            stripped = norm.rstrip()
            prompt_ok = stripped.endswith("udec>") or stripped.endswith("Fish>")
            newline_ok = (not require_newline) or ("\n" in norm)
            sentinel_ok = True
            if sentinel is not None:
                sentinel_ok = any(ln.strip() == sentinel for ln in norm.split("\n"))
            if prompt_ok and newline_ok and sentinel_ok:
                return True, False, norm

            if self._api.wait_process(self._h_proc, 0) == WAIT_OBJECT_0:
                text = self._pty_since(mark)
                norm = text.replace("\r\n", "\n").replace("\r", "\n")
                return False, False, norm

            if time.monotonic() >= deadline:
                return False, True, norm
            time.sleep(0.01)

    def _send_line_wait(
        self,
        line: str,
        deadline: float,
        *,
        sentinel: str | None = None,
    ) -> tuple[bool, bool, str]:
        mark = self._pty_mark()
        self._write_all(line + "\n")
        auto_discard = bool(_RE_DISCARD_CONFIRM_CMD.match(line))
        return self._wait_pty_prompt(
            mark,
            deadline,
            sentinel=sentinel,
            require_newline=True,
            auto_discard=auto_discard,
        )

    def _read_log_from(self, offset: int) -> str:
        if self.log_path is None or not self.log_path.is_file():
            return ""
        with open(self.log_path, "rb") as fp:
            fp.seek(offset)
            raw = fp.read()
        return raw.decode("utf-8", errors="replace")

    def _log_size(self) -> int:
        if self.log_path is None or not self.log_path.is_file():
            return 0
        return self.log_path.stat().st_size

    def _force_terminate(self) -> None:
        if self._api is not None and self._h_proc is not None:
            if self._api.wait_process(self._h_proc, 0) != WAIT_OBJECT_0:
                self._api.terminate_process(self._h_proc, 1)
                self._api.wait_process(self._h_proc, 5000)
                self.terminated_forcibly = True

    def open(self, timeout_s: float = 20.0) -> dict[str, Any]:
        if self._opened and not self._closed:
            return self.status()
        self._api = self.backend if self.backend is not None else _RealWin32Api()
        exe = (
            resolve_udec_console_exe(self.udec_exe)
            if self.backend is None
            else Path(self.udec_exe or DEFAULT_UDEC_CONSOLE_EXE)
        )

        if self.work_dir is not None:
            self._session_dir = Path(self.work_dir).resolve()
            self._session_dir.mkdir(parents=True, exist_ok=True)
            self._owns_tmpdir = False
        else:
            self._session_dir = Path(tempfile.mkdtemp(prefix="udec_conpty_"))
            self._owns_tmpdir = True

        self.log_path = self._session_dir / f"conpty_{uuid.uuid4().hex[:8]}.log"

        api = self._api
        in_r, in_w = api.create_pipe()
        out_r, out_w = api.create_pipe()
        self._pty_in_w = in_w
        self._pty_out_r = out_r
        try:
            self._h_pc = api.create_pseudo_console(self.cols, self.rows, in_r, out_w)
        finally:
            api.close_handle(in_r)
            api.close_handle(out_w)

        self._attr_buf = api.init_attr_list(self._h_pc)
        self._h_proc, self._h_thread, self.pid = api.create_process(
            f'"{exe}"', str(self._session_dir), self._attr_buf
        )
        self._stop_drain.clear()
        self._drain_thread = threading.Thread(
            target=self._drain_loop, name=f"udec-drain-{self.pid}", daemon=True
        )
        self._drain_thread.start()
        self._opened = True

        deadline = time.monotonic() + timeout_s
        # Wait for UDEC's initial `udec>` prompt before sending any conio input.
        ok, timed_out, boot_text = self._wait_pty_prompt(0, deadline, require_newline=False)
        if not ok:
            self._force_terminate()
            self.close()
            raise TimeoutError(f"UDEC ConPTY boot prompt failed (timed_out={timed_out}): {boot_text[-400:]}")

        log_posix = self.log_path.as_posix()
        ok, timed_out, t1 = self._send_line_wait(f"program log-file '{log_posix}'", deadline)
        if not ok:
            self._force_terminate()
            self.close()
            raise TimeoutError(f"UDEC log-file setup failed (timed_out={timed_out}): {t1[-400:]}")

        return {
            "ok": True,
            "pid": self.pid,
            "log_path": str(self.log_path),
            "drained_bytes": self.drained_bytes,
            "boot_output": boot_text,
            "errors": [],
        }

    def execute(self, commands: str, *, timeout_s: float = 60.0) -> dict[str, Any]:
        if not self._opened or self._closed:
            raise RuntimeError("UDEC ConPTY session is not open.")
        validate_udec_commands(commands, allow_plot=self.allow_plot)
        with self._io_lock:
            if not self.is_alive():
                raise RuntimeError("UDEC process has already exited.")
            deadline = time.monotonic() + timeout_s

            ok_on, to_on, pty_on = self._send_line_wait("program log on", deadline)
            if not ok_on:
                if to_on:
                    self._force_terminate()
                close_info = self.close()
                return {
                    "ok": False,
                    "timed_out": to_on,
                    "terminated_forcibly": self.terminated_forcibly,
                    "output": pty_on,
                    "errors": ["Failed while enabling UDEC log-file."],
                    "drained_bytes": self.drained_bytes,
                    "close": close_info,
                }

            start_off = self._log_size()
            for raw_line in commands.splitlines():
                ok_ln, to_ln, pty_ln = self._send_line_wait(raw_line, deadline)
                if not ok_ln:
                    if to_ln:
                        self._force_terminate()
                    close_info = self.close()
                    return {
                        "ok": False,
                        "timed_out": to_ln,
                        "terminated_forcibly": self.terminated_forcibly,
                        "output": pty_ln,
                        "errors": [
                            f"Execution {'timed out' if to_ln else 'exited'} after {timeout_s}s; TerminateProcess invoked."
                            if to_ln
                            else "UDEC exited unexpectedly before command completion."
                        ],
                        "drained_bytes": self.drained_bytes,
                        "close": close_info,
                    }

            sentinel = f"__UDEC_SYNC_{uuid.uuid4().hex[:12]}__"
            ok_s, to_s, pty_s = self._send_line_wait(
                f"['{sentinel}']", deadline, sentinel=sentinel
            )
            if not ok_s:
                if to_s:
                    self._force_terminate()
                close_info = self.close()
                return {
                    "ok": False,
                    "timed_out": to_s,
                    "terminated_forcibly": self.terminated_forcibly,
                    "output": pty_s,
                    "errors": [
                        f"Sentinel sync timed out after {timeout_s}s; TerminateProcess invoked."
                        if to_s
                        else "UDEC exited unexpectedly before sentinel."
                    ],
                    "drained_bytes": self.drained_bytes,
                    "close": close_info,
                }

            # Toggle `program log off` to flush C FILE* block buffer cleanly to disk.
            ok_off, to_off, pty_off = self._send_line_wait("program log off", deadline)
            if not ok_off and to_off:
                self._force_terminate()
                close_info = self.close()
                return {
                    "ok": False,
                    "timed_out": True,
                    "terminated_forcibly": self.terminated_forcibly,
                    "output": pty_off,
                    "errors": [f"Log flush timed out after {timeout_s}s; TerminateProcess invoked."],
                    "drained_bytes": self.drained_bytes,
                    "close": close_info,
                }

            delta = self._read_log_from(start_off)
            output, errors = clean_exec_log_delta(delta, sentinel)
            return {
                "ok": len(errors) == 0,
                "timed_out": False,
                "terminated_forcibly": False,
                "output": output,
                "errors": errors,
                "drained_bytes": self.drained_bytes,
            }

    def is_alive(self) -> bool:
        if self._closed or self._api is None or self._h_proc is None:
            return False
        return self._api.wait_process(self._h_proc, 0) != WAIT_OBJECT_0

    def status(self) -> dict[str, Any]:
        alive = self.is_alive()
        tail = self._pty_since(max(0, self.drained_bytes - 1024))
        return {
            "ok": True,
            "opened": self._opened,
            "closed": self._closed,
            "alive": alive,
            "pid": self.pid,
            "log_path": str(self.log_path) if self.log_path else None,
            "drained_bytes": self.drained_bytes,
            "exit_code": self.exit_code,
            "terminated_forcibly": self.terminated_forcibly,
            "pty_tail": tail,
        }

    def close(self, *, grace_timeout_s: float = 5.0) -> dict[str, Any]:
        if self._closed and self._close_summary is not None:
            return dict(self._close_summary)
        self._closed = True
        api = self._api
        if api is None:
            self._close_summary = {
                "ok": True,
                "exit_code": None,
                "terminated_forcibly": False,
                "drained_bytes": 0,
            }
            return dict(self._close_summary)

        # 1. Graceful exit sequence: `quit` + conditional `d` confirm to suppress Fortran abort.
        if self._h_proc is not None and api.wait_process(self._h_proc, 0) != WAIT_OBJECT_0:
            try:
                self._write_all("quit\n")
            except OSError:
                pass
            if api.wait_process(self._h_proc, 200) != WAIT_OBJECT_0:
                try:
                    self._write_all("d\n")
                except OSError:
                    pass
            wait_rc = api.wait_process(self._h_proc, int(max(0.1, grace_timeout_s) * 1000))
            if wait_rc != WAIT_OBJECT_0:
                self._force_terminate()

        if self._h_proc is not None:
            self.exit_code = api.get_exit_code(self._h_proc)

        # 2. Strict teardown ordering (Microsoft ConPTY deadlock prevention):
        #    stop signal -> close input -> CancelIoEx(out) -> join drain -> CloseHandle(out) -> ClosePseudoConsole.
        self._stop_drain.set()
        if self._pty_in_w is not None:
            api.close_handle(self._pty_in_w)
            self._pty_in_w = None
        if self._pty_out_r is not None:
            api.cancel_io_ex(self._pty_out_r)
        if self._drain_thread is not None and self._drain_thread.is_alive():
            self._drain_thread.join(timeout=1.5)
        if self._pty_out_r is not None:
            api.close_handle(self._pty_out_r)
            self._pty_out_r = None
        if self._h_pc is not None:
            api.close_pseudo_console(self._h_pc)
            self._h_pc = None
        if self._attr_buf is not None:
            api.delete_attr_list(self._attr_buf)
            self._attr_buf = None
        if self._h_thread is not None:
            api.close_handle(self._h_thread)
            self._h_thread = None
        if self._h_proc is not None:
            api.close_handle(self._h_proc)
            self._h_proc = None

        self._close_summary = {
            "ok": True,
            "pid": self.pid,
            "exit_code": self.exit_code,
            "terminated_forcibly": self.terminated_forcibly,
            "drained_bytes": self.drained_bytes,
            "log_path": str(self.log_path) if self.log_path else None,
        }
        return dict(self._close_summary)


def run_udec_batch_call(
    commands: str,
    *,
    udec_exe: str | Path | None = None,
    timeout_s: float = 120.0,
    work_dir: str | Path | None = None,
    allow_plot: bool = False,
) -> dict[str, Any]:
    """Route 1 stateless batch execution via `udec700_console.exe call <dat>`."""
    validate_udec_commands(commands, allow_plot=allow_plot, work_dir=work_dir)
    exe = resolve_udec_console_exe(udec_exe)
    owns_dir = work_dir is None
    run_dir = Path(work_dir).resolve() if work_dir is not None else Path(tempfile.mkdtemp(prefix="udec_batch_"))
    run_dir.mkdir(parents=True, exist_ok=True)
    dat_path = run_dir / f"job_{uuid.uuid4().hex[:8]}.dat"
    script = commands.rstrip("\r\n")
    if not re.search(r"(?im)^\s*(?:quit|exit)\b", script):
        script += "\nquit"
    dat_path.write_text(script + "\n", encoding="utf-8")
    try:
        from ..code.sav_extractor import run_console_fail_fast

        rc, out_s, err_s, timed_out = run_console_fail_fast(
            [str(exe), "call", str(dat_path)],
            timeout_sec=int(max(1, timeout_s)),
            cwd=run_dir,
        )
        errors = [
            ln for ln in out_s.splitlines()
            if ln.lstrip().startswith("***") and not set(ln.strip()) == {"*"}
        ]
        if timed_out:
            return {
                "ok": False,
                "timed_out": True,
                "returncode": None,
                "stdout": out_s,
                "errors": [f"Batch call timed out after {timeout_s}s (note: UDEC `call` stops on *** errors before `quit`)."],
            }
        if err_s == "CONSOLE_SYNTAX_ERROR_KILLED" and not errors:
            errors = ["UDEC batch call stopped on *** error (killed fail-fast)."]
        return {
            "ok": rc == 0 and len(errors) == 0 and not err_s,
            "returncode": rc,
            "stdout": out_s,
            "stderr": err_s,
            "errors": errors,
        }
    finally:
        if owns_dir:
            shutil.rmtree(run_dir, ignore_errors=True)
