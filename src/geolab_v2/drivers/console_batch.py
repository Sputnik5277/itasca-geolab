from __future__ import annotations
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from ..capabilities import CapabilityRegistry
from ..errors import CanonicalErrorCode
from ..win32_job import Win32JobObject, decode_exit_code, write_crash_evidence
from . import DriverJobSpec, DriverOutcome

_MODAL_FATAL_RE = re.compile(r"Data format error on restore|integer bytepack|Ok\(o\)\s*:", re.IGNORECASE)
_ITASCA_ERROR_RE = re.compile(r"^\s*\*\*\*\s+(?!\*)(.+)$", re.MULTILINE)
_PY_TRACEBACK_RE = re.compile(r"^\s*Traceback \(most recent call last\):", re.MULTILINE)


class ConsoleBatchDriver:
    """Headless-First driver executing Itasca 9.0 *_console.exe inside a CREATE_SUSPENDED Win32 Job Object
    with real-time streaming fail-fast (<2s abort on *** syntax stall or bytepack modal)."""

    driver_name = "ConsoleBatchDriver"
    supported_products = ("pfc3d", "pfc2d", "flac3d", "flac2d", "3dec")

    def __init__(self, registry: CapabilityRegistry, syntax_grace_sec: float = 1.2) -> None:
        self.registry = registry
        self.syntax_grace_sec = float(syntax_grace_sec)

    def run(
        self,
        spec: DriverJobSpec,
        work_dir: Path,
        dump_dir: Path,
        on_event: Callable[[str, dict[str, Any]], None],
        on_pid: Callable[[int, Any], None],
    ) -> DriverOutcome:
        cap = self.registry.get_product(spec.product)
        exe = Path(cap.console_exe)
        if not exe.is_file():
            return DriverOutcome(
                status="FAILED",
                error={"code": CanonicalErrorCode.PROCESS_SPAWN_FAILED, "message": f"Missing {exe}"},
            )

        work_dir.mkdir(parents=True, exist_ok=True)
        log_path = work_dir / f"{spec.job_id}.console.log"
        script_ext = ".py" if spec.language == "python" else ".dat"
        script_path = work_dir / f"job_{spec.job_id}{script_ext}"

        if spec.language == "python":
            script_path.write_text(spec.script_text, encoding="utf-8")
            wrapper = work_dir / f"run_{spec.job_id}.dat"
            wrapper.write_text(
                f'python-reset-state false\npython exec(open(r"{script_path}", encoding="utf-8").read())\nprogram quit\n',
                encoding="utf-8",
            )
            call_target = wrapper
        else:
            body = spec.script_text.rstrip()
            if not re.search(r"(?im)^\s*(?:program\s+)?quit\b", body):
                body += "\nprogram quit\n"
            if spec.product.startswith("pfc"):
                from itasca_geolab.code.pfc_script_hygiene import write_p3dat_crlf
                write_p3dat_crlf(script_path, body)
            else:
                script_path.write_text(body, encoding="utf-8")
            call_target = script_path

        from ..code_archive import sha256_file
        script_meta = {"script_path": str(script_path), "script_sha256": sha256_file(script_path)}
        cmd = [str(exe), "call", str(call_target)]
        t0 = time.perf_counter()
        job_obj = Win32JobObject()
        pid = None
        peak_mem = 0
        rc = None
        timed_out = False
        fail_fast_reason: str | None = None
        fail_fast_code: CanonicalErrorCode | None = None
        stop_mon = threading.Event()
        mproc = None

        def _fail_fast_monitor() -> None:
            nonlocal fail_fast_reason, fail_fast_code
            syntax_first_seen: float | None = None
            seen_offset = 0
            pending_line = ""
            while not stop_mon.is_set():
                if log_path.exists():
                    try:
                        with log_path.open("rb") as fh:
                            fh.seek(seen_offset)
                            chunk = fh.read()
                            seen_offset += len(chunk)
                        if chunk:
                            decoded = chunk.decode("utf-8", errors="replace")
                            norm = (pending_line + decoded).replace("\r\n", "\n").replace("\r", "\n").replace("\x08", "")
                            if "\n" in norm:
                                last_nl = norm.rfind("\n")
                                pending_line = norm[last_nl + 1 :][-512:]
                            else:
                                pending_line = norm[-512:]
                            txt = norm
                            if _MODAL_FATAL_RE.search(txt):
                                fail_fast_reason = "CORRUPT_SAV_MODAL_KILLED (integer bytepack / Ok(o))"
                                fail_fast_code = CanonicalErrorCode.CORRUPT_SAV_MODAL
                                job_obj.terminate(65)
                                return
                            m_err = _ITASCA_ERROR_RE.search(txt)
                            if m_err and syntax_first_seen is None:
                                syntax_first_seen = time.perf_counter()
                                fail_fast_reason = m_err.group(1).strip()
                                fail_fast_code = CanonicalErrorCode.ENGINE_SCRIPT_ERROR
                            elif _PY_TRACEBACK_RE.search(txt) and syntax_first_seen is None:
                                syntax_first_seen = time.perf_counter()
                                fail_fast_reason = "Python Traceback in console output"
                                fail_fast_code = CanonicalErrorCode.ENGINE_SCRIPT_ERROR
                    except OSError:
                        pass
                if syntax_first_seen is not None and (time.perf_counter() - syntax_first_seen) >= self.syntax_grace_sec:
                    job_obj.terminate(66)
                    return
                stop_mon.wait(0.06)

        mon_thread = threading.Thread(target=_fail_fast_monitor, daemon=True)
        try:
            on_event("DRIVER_SPAWN", {"driver": self.driver_name, "exe": str(exe), "cmd": cmd, "atomic_suspended": True})
            mproc = job_obj.spawn_in_job(cmd, cwd=work_dir, log_path=log_path, no_window=True)
            pid = mproc.pid
            on_pid(pid, job_obj)
            mon_thread.start()
            try:
                rc = mproc.wait(timeout=spec.timeout_seconds)
            except subprocess.TimeoutExpired:
                timed_out = True
                job_obj.terminate_and_drain(124)
                rc = 124
            peak_mem = job_obj.peak_memory_bytes()
        finally:
            stop_mon.set()
            mon_thread.join(timeout=1.5)
            job_obj.terminate_and_drain(1)
            if mproc is not None:
                mproc.close_handles()
            job_obj.close()

        elapsed = time.perf_counter() - t0
        log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""

        if fail_fast_code is not None:
            dump = write_crash_evidence(
                dump_dir, job_id=spec.job_id, pid=pid or 0, exit_code=rc if rc is not None else 66,
                product=spec.product, driver=self.driver_name, log_path=log_path,
                peak_mem_bytes=peak_mem, extra={"fail_fast_reason": fail_fast_reason},
            )
            return DriverOutcome(
                status="FAILED", worker_pid=pid, exit_code=rc,
                peak_memory_bytes=peak_mem, elapsed_seconds=elapsed,
                log_path=log_path, crash_dump_path=dump,
                error={"code": fail_fast_code, "message": fail_fast_reason, "fail_fast_elapsed_s": round(elapsed, 3)},
            )

        if timed_out:
            dump = write_crash_evidence(
                dump_dir, job_id=spec.job_id, pid=pid or 0, exit_code=124,
                product=spec.product, driver=self.driver_name, log_path=log_path,
                peak_mem_bytes=peak_mem, extra={"reason": "TIMEOUT"},
            )
            return DriverOutcome(
                status="FAILED", worker_pid=pid, exit_code=124,
                peak_memory_bytes=peak_mem, elapsed_seconds=elapsed,
                log_path=log_path, crash_dump_path=dump,
                error={"code": CanonicalErrorCode.SOLVE_TIMEOUT, "message": f"Exceeded {spec.timeout_seconds}s"},
            )

        u32 = (rc or 0) & 0xFFFFFFFF
        if rc != 0:
            is_crash = u32 >= 0x80000000 or rc in (-1, 137, 0xC0000005, 0xC0000409)
            dump = write_crash_evidence(
                dump_dir, job_id=spec.job_id, pid=pid or 0, exit_code=rc if rc is not None else -1,
                product=spec.product, driver=self.driver_name, log_path=log_path,
                peak_mem_bytes=peak_mem, extra={"detected_crash": is_crash},
            )
            return DriverOutcome(
                status="CRASHED" if is_crash else "FAILED",
                worker_pid=pid, exit_code=rc,
                peak_memory_bytes=peak_mem, elapsed_seconds=elapsed,
                log_path=log_path, crash_dump_path=dump,
                result=dict(script_meta),
                error={
                    "code": CanonicalErrorCode.PROCESS_CRASHED if is_crash else CanonicalErrorCode.ENGINE_SCRIPT_ERROR,
                    "exit_code": rc,
                    "decoded": decode_exit_code(rc),
                    "crash_dump": str(dump),
                },
            )

        m_err = _ITASCA_ERROR_RE.search(log_text)
        m_tb = _PY_TRACEBACK_RE.search(log_text)
        if m_err or m_tb or _MODAL_FATAL_RE.search(log_text):
            reason = m_err.group(1).strip() if m_err else "Console error/traceback detected"
            dump = write_crash_evidence(
                dump_dir, job_id=spec.job_id, pid=pid or 0, exit_code=0,
                product=spec.product, driver=self.driver_name, log_path=log_path,
                peak_mem_bytes=peak_mem, extra={"engine_error": reason},
            )
            return DriverOutcome(
                status="FAILED", worker_pid=pid, exit_code=0,
                peak_memory_bytes=peak_mem, elapsed_seconds=elapsed,
                log_path=log_path, crash_dump_path=dump,
                result=dict(script_meta),
                error={"code": CanonicalErrorCode.ENGINE_SCRIPT_ERROR, "message": reason},
            )

        produced: dict[str, Path] = {}
        if spec.expected_sav_name:
            sav_p = work_dir / spec.expected_sav_name
            if sav_p.is_file() and sav_p.stat().st_size > 0:
                produced["sav"] = sav_p
            else:
                return DriverOutcome(
                    status="FAILED", worker_pid=pid, exit_code=0,
                    peak_memory_bytes=peak_mem, elapsed_seconds=elapsed,
                    log_path=log_path,
                    error={
                        "code": CanonicalErrorCode.ARTIFACT_INTEGRITY_ERROR,
                        "message": f"Expected .sav artifact '{spec.expected_sav_name}' was not produced in {work_dir}",
                    },
                )
        else:
            savs = sorted(work_dir.glob("*.sav"), key=lambda p: p.stat().st_mtime, reverse=True)
            if savs:
                produced["sav"] = savs[0]

        return DriverOutcome(
            status="SUCCEEDED",
            worker_pid=pid,
            exit_code=0,
            peak_memory_bytes=peak_mem,
            elapsed_seconds=elapsed,
            log_path=log_path,
            produced_files=produced,
            result={
                "elapsed_seconds": round(elapsed, 3),
                "peak_memory_mb": round(peak_mem / (1024 * 1024), 2),
                "log_bytes": log_path.stat().st_size if log_path.exists() else 0,
                "produced_sav": str(produced.get("sav")) if "sav" in produced else None,
                **script_meta,
            },
        )
