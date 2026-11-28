from __future__ import annotations
import ctypes
from ctypes import wintypes
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

from ..capabilities import CapabilityRegistry
from ..errors import CanonicalErrorCode
from ..win32_job import Win32JobObject, decode_exit_code, write_crash_evidence
from . import DriverJobSpec, DriverOutcome

_UDEC_ERROR_RE = re.compile(r"^\s*\*\*\*\s+(.+)$", re.MULTILINE)
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")
# B7 fix: strictly anchored to end-of-stream prompt, never false-triggers on "udec>" mid-output!
_PROMPT_END_RE = re.compile(r"(?:^|\r|\n)\s*(?:udec|Fish)>\s*$")


def is_udec_prompt_ready(raw_text: str) -> bool:
    clean = _ANSI_RE.sub("", raw_text)
    return bool(_PROMPT_END_RE.search(clean))


class UdecConptyDriver:
    """Headless UDEC 7.0 driver (B7 hardened: anchored prompt regex + zero-leak handle cleanup + CREATE_SUSPENDED Job bind)."""

    driver_name = "UdecConptyDriver"
    supported_products = ("udec",)

    def __init__(self, registry: CapabilityRegistry) -> None:
        self.registry = registry

    def run(
        self,
        spec: DriverJobSpec,
        work_dir: Path,
        dump_dir: Path,
        on_event: Callable[[str, dict[str, Any]], None],
        on_pid: Callable[[int, Any], None],
    ) -> DriverOutcome:
        cap = self.registry.get_product("udec")
        exe = Path(cap.console_exe)
        if not exe.is_file():
            return DriverOutcome(
                status="FAILED",
                error={"code": CanonicalErrorCode.PROCESS_SPAWN_FAILED, "message": f"Missing {exe}"},
            )
        work_dir.mkdir(parents=True, exist_ok=True)
        log_path = work_dir / f"{spec.job_id}.udec.log"
        udat = work_dir / f"udec_{spec.job_id}.udat"
        if not udat.is_file():
            udat.write_text(spec.script_text.rstrip() + "\nprogram log off\nquit\n", encoding="utf-8")
        from ..code_archive import sha256_file
        script_meta = {"script_path": str(udat), "script_sha256": sha256_file(udat)}
        if spec.extra.get("udec_mode", "conpty") == "batch":
            out = self._run_batch(exe, spec, work_dir, dump_dir, log_path, on_event, on_pid)
        else:
            out = self._run_conpty(exe, spec, work_dir, dump_dir, log_path, on_event, on_pid)
        out.result.update(script_meta)
        return out

    def _run_batch(
        self, exe: Path, spec: DriverJobSpec, work_dir: Path, dump_dir: Path, log_path: Path,
        on_event: Callable[[str, dict[str, Any]], None], on_pid: Callable[[int, Any], None],
    ) -> DriverOutcome:
        dat = work_dir / f"udec_{spec.job_id}.udat"
        dat.write_text(spec.script_text.rstrip() + "\nprogram log off\nquit\n", encoding="utf-8")
        t0 = time.perf_counter()
        job_obj = Win32JobObject()
        mproc = None
        pid = None
        rc = None
        peak_mem = 0
        try:
            on_event("DRIVER_SPAWN", {"driver": self.driver_name, "mode": "batch", "exe": str(exe)})
            mproc = job_obj.spawn_in_job([str(exe), "call", str(dat)], cwd=work_dir, log_path=log_path, no_window=True)
            pid = mproc.pid
            on_pid(pid, job_obj)
            try:
                rc = mproc.wait(timeout=spec.timeout_seconds)
            except Exception:
                job_obj.terminate_and_drain(124)
                rc = 124
            peak_mem = job_obj.peak_memory_bytes()
        finally:
            job_obj.terminate_and_drain(1)
            if mproc is not None:
                mproc.close_handles()
            job_obj.close()
        elapsed = time.perf_counter() - t0
        txt = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
        if rc != 0 or _UDEC_ERROR_RE.search(txt):
            dump = write_crash_evidence(
                dump_dir, job_id=spec.job_id, pid=pid or 0, exit_code=rc if rc is not None else -1,
                product="udec", driver=self.driver_name, log_path=log_path, peak_mem_bytes=peak_mem,
            )
            return DriverOutcome(
                status="CRASHED" if rc and (rc & 0xFFFFFFFF) >= 0x80000000 else "FAILED",
                worker_pid=pid, exit_code=rc, peak_memory_bytes=peak_mem,
                elapsed_seconds=elapsed, log_path=log_path, crash_dump_path=dump,
                error={"code": CanonicalErrorCode.ENGINE_SCRIPT_ERROR, "exit_code": rc, "decoded": decode_exit_code(rc)},
            )
        savs = sorted(work_dir.glob("*.sav"), key=lambda p: p.stat().st_mtime, reverse=True)
        return DriverOutcome(
            status="SUCCEEDED", worker_pid=pid, exit_code=0,
            peak_memory_bytes=peak_mem, elapsed_seconds=elapsed, log_path=log_path,
            produced_files={"sav": savs[0]} if savs else {},
            result={"mode": "batch", "elapsed_seconds": round(elapsed, 3)},
        )

    def _run_conpty(
        self, exe: Path, spec: DriverJobSpec, work_dir: Path, dump_dir: Path, log_path: Path,
        on_event: Callable[[str, dict[str, Any]], None], on_pid: Callable[[int, Any], None],
    ) -> DriverOutcome:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE = 0x00020016
        EXTENDED_STARTUPINFO_PRESENT = 0x00080000
        CREATE_SUSPENDED = 0x00000004
        STARTF_USESTDHANDLES = 0x00000100

        class COORD(ctypes.Structure):
            _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]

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

        class STARTUPINFOEXW(ctypes.Structure):
            _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]

        class PROCESS_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
                ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD),
            ]

        t0 = time.perf_counter()
        in_r, in_w = wintypes.HANDLE(), wintypes.HANDLE()
        out_r, out_w = wintypes.HANDLE(), wintypes.HANDLE()
        hpc = ctypes.c_void_p()
        attr_buf = None
        attr_inited = False
        pi = PROCESS_INFORMATION()
        job_obj = Win32JobObject()
        pid = None
        rc = None
        peak_mem = 0
        chunks: list[bytes] = []
        stop_ev = threading.Event()
        reader: threading.Thread | None = None

        try:
            if not k32.CreatePipe(ctypes.byref(in_r), ctypes.byref(in_w), None, 0):
                raise ctypes.WinError(ctypes.get_last_error())
            if not k32.CreatePipe(ctypes.byref(out_r), ctypes.byref(out_w), None, 0):
                raise ctypes.WinError(ctypes.get_last_error())

            k32.CreatePipe.argtypes = [ctypes.POINTER(wintypes.HANDLE), ctypes.POINTER(wintypes.HANDLE), ctypes.c_void_p, wintypes.DWORD]
            k32.CreatePipe.restype = wintypes.BOOL
            k32.CreatePseudoConsole.argtypes = [COORD, wintypes.HANDLE, wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
            k32.CreatePseudoConsole.restype = ctypes.c_long
            k32.ClosePseudoConsole.argtypes = [ctypes.c_void_p]
            k32.ClosePseudoConsole.restype = None
            k32.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_size_t)]
            k32.InitializeProcThreadAttributeList.restype = wintypes.BOOL
            k32.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
            k32.UpdateProcThreadAttribute.restype = wintypes.BOOL
            k32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
            k32.DeleteProcThreadAttributeList.restype = None
            k32.CreateProcessW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p]
            k32.CreateProcessW.restype = wintypes.BOOL
            k32.ResumeThread.argtypes = [wintypes.HANDLE]
            k32.ResumeThread.restype = wintypes.DWORD
            k32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
            k32.ReadFile.restype = wintypes.BOOL
            k32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
            k32.WriteFile.restype = wintypes.BOOL
            k32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
            k32.CancelIoEx.restype = wintypes.BOOL
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            k32.CloseHandle.restype = wintypes.BOOL
            k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            k32.WaitForSingleObject.restype = wintypes.DWORD
            k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            k32.GetExitCodeProcess.restype = wintypes.BOOL
            hr = k32.CreatePseudoConsole(COORD(120, 40), in_r, out_w, 0, ctypes.byref(hpc))
            if hr != 0:
                raise OSError(f"CreatePseudoConsole failed HRESULT=0x{hr & 0xFFFFFFFF:08X}")
            k32.CloseHandle(in_r); in_r = wintypes.HANDLE()
            k32.CloseHandle(out_w); out_w = wintypes.HANDLE()

            attr_size = ctypes.c_size_t(0)
            k32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(attr_size))
            attr_buf = ctypes.create_string_buffer(attr_size.value)
            if not k32.InitializeProcThreadAttributeList(attr_buf, 1, 0, ctypes.byref(attr_size)):
                raise ctypes.WinError(ctypes.get_last_error())
            attr_inited = True
            if not k32.UpdateProcThreadAttribute(
                attr_buf, 0, PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE, hpc, ctypes.sizeof(ctypes.c_void_p), None, None
            ):
                raise ctypes.WinError(ctypes.get_last_error())

            si = STARTUPINFOEXW()
            si.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)
            si.StartupInfo.dwFlags = STARTF_USESTDHANDLES
            si.StartupInfo.hStdInput = None
            si.StartupInfo.hStdOutput = None
            si.StartupInfo.hStdError = None
            si.lpAttributeList = ctypes.addressof(attr_buf)

            def _drain():
                buf = ctypes.create_string_buffer(4096)
                nread = wintypes.DWORD(0)
                while not stop_ev.is_set():
                    ok = k32.ReadFile(out_r, buf, 4096, ctypes.byref(nread), None)
                    if not ok or nread.value == 0:
                        break
                    chunks.append(buf.raw[: nread.value])

            on_event("DRIVER_SPAWN", {"driver": self.driver_name, "mode": "conpty", "exe": str(exe)})
            cmd_buf = ctypes.create_unicode_buffer(f'"{exe}"')
            ok = k32.CreateProcessW(
                None, cmd_buf, None, None, False,
                EXTENDED_STARTUPINFO_PRESENT | CREATE_SUSPENDED, None, str(work_dir),
                ctypes.byref(si), ctypes.byref(pi),
            )
            if not ok:
                raise ctypes.WinError(ctypes.get_last_error())
            pid = int(pi.dwProcessId)
            job_obj.assign_pid(pid)
            k32.ResumeThread(pi.hThread)
            on_pid(pid, job_obj)

            reader = threading.Thread(target=_drain, daemon=True)
            reader.start()

            def _wait_prompt(since_idx: int, deadline: float) -> bool:
                while time.perf_counter() < deadline:
                    text = b"".join(chunks[since_idx:]).decode("utf-8", "replace")
                    if is_udec_prompt_ready(text):
                        return True
                    time.sleep(0.05)
                return False

            def _send(line: str) -> None:
                data = (line + "\r\n").encode("utf-8")
                nw = wintypes.DWORD(0)
                k32.WriteFile(in_w, data, len(data), ctypes.byref(nw), None)

            deadline = time.perf_counter() + spec.timeout_seconds
            if not _wait_prompt(0, min(deadline, time.perf_counter() + 20.0)):
                raise TimeoutError("UDEC ConPTY initial prompt timeout (20s)")
            for raw_line in spec.script_text.splitlines():
                ln = raw_line.strip()
                if not ln or ln.startswith(";"):
                    continue
                idx = len(chunks)
                _send(ln)
                if not _wait_prompt(idx, deadline):
                    raise TimeoutError(f"UDEC ConPTY prompt timeout on: {ln}")

            _send("program log off")
            time.sleep(0.2)
            _send("quit")
            time.sleep(0.2)
            _send("d")
            if k32.WaitForSingleObject(pi.hProcess, 8000) != 0:
                job_obj.terminate_and_drain(0)
            exit_code = wintypes.DWORD(0)
            k32.GetExitCodeProcess(pi.hProcess, ctypes.byref(exit_code))
            rc = int(exit_code.value)
            peak_mem = job_obj.peak_memory_bytes()
        except Exception as exc:
            job_obj.terminate_and_drain(1)
            rc = 124 if isinstance(exc, TimeoutError) else 1
            peak_mem = job_obj.peak_memory_bytes()
        finally:
            stop_ev.set()
            if out_r.value:
                k32.CancelIoEx(out_r, None)
            if reader is not None:
                reader.join(timeout=2.0)
            if hpc.value:
                k32.ClosePseudoConsole(hpc)
            for h in (in_r, in_w, out_r, out_w):
                if h.value:
                    k32.CloseHandle(h)
            if pi.hThread:
                k32.CloseHandle(pi.hThread)
            if pi.hProcess:
                k32.CloseHandle(pi.hProcess)
            if attr_inited and attr_buf is not None:
                k32.DeleteProcThreadAttributeList(attr_buf)
            job_obj.terminate_and_drain(1)
            job_obj.close()

        elapsed = time.perf_counter() - t0
        clean_out = _ANSI_RE.sub("", b"".join(chunks).decode("utf-8", "replace"))
        log_path.write_text(clean_out, encoding="utf-8")

        m_err = _UDEC_ERROR_RE.search(clean_out)
        if rc != 0 or m_err:
            dump = write_crash_evidence(
                dump_dir, job_id=spec.job_id, pid=pid or 0, exit_code=rc if rc is not None else -1,
                product="udec", driver=self.driver_name, log_path=log_path, peak_mem_bytes=peak_mem,
                extra={"udec_error": m_err.group(1).strip() if m_err else None},
            )
            return DriverOutcome(
                status="FAILED", worker_pid=pid, exit_code=rc, peak_memory_bytes=peak_mem,
                elapsed_seconds=elapsed, log_path=log_path, crash_dump_path=dump,
                error={"code": CanonicalErrorCode.ENGINE_SCRIPT_ERROR, "message": m_err.group(1).strip() if m_err else decode_exit_code(rc)},
            )
        savs = sorted(work_dir.glob("*.sav"), key=lambda p: p.stat().st_mtime, reverse=True)
        return DriverOutcome(
            status="SUCCEEDED", worker_pid=pid, exit_code=0,
            peak_memory_bytes=peak_mem, elapsed_seconds=elapsed, log_path=log_path,
            produced_files={"sav": savs[0]} if savs else {},
            result={"mode": "conpty", "elapsed_seconds": round(elapsed, 3)},
        )
