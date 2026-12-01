from __future__ import annotations

import logging
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .admission import AdmissionPipeline
from .capabilities import CapabilityRegistry
from .cas import ContentAddressableStore
from .drivers import DriverJobSpec, ItascaRuntimeDriver
from .drivers.console_batch import ConsoleBatchDriver
from .drivers.gui_render_sidecar import GuiRenderSidecarDriver
from .drivers.udec_conpty import UdecConptyDriver
from .errors import CanonicalErrorCode
from .ledger import TERMINAL_STATES, DurableLedger
from .win32_job import Win32JobObject, is_pid_alive


class OutOfProcessSupervisor:
    """Windows Session 1 Out-of-Process Supervisor (B5 lease heartbeat + Fence Token, 2A idle_ttl_s)."""

    def __init__(
        self,
        runtime_dir: Path | str,
        *,
        registry: CapabilityRegistry | None = None,
        gui_sidecar_port: int = 0,
        keep_gui_warm: bool = False,
        gui_idle_ttl_s: float = 0.0,
        lease_ttl_s: float = 15.0,
        max_concurrent_jobs: int = 4,
        enforce_dual_host_lock: bool = True,
    ) -> None:
        self.runtime_dir = Path(runtime_dir)
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.supervisor_id = f"sup-{uuid.uuid4().hex[:8]}"
        self.lease_ttl_s = max(3.0, float(lease_ttl_s))
        self.registry = registry or CapabilityRegistry()
        self.admission = AdmissionPipeline(self.registry)
        self.ledger = DurableLedger(self.runtime_dir / "v2-workflow.sqlite3")
        self.cas = ContentAddressableStore(self.runtime_dir / "cas")
        self.work_root = self.runtime_dir / "jobs"
        self.dump_dir = self.runtime_dir / "crash_dumps"
        self.work_root.mkdir(parents=True, exist_ok=True)
        self.dump_dir.mkdir(parents=True, exist_ok=True)

        self.gui_driver = GuiRenderSidecarDriver(
            self.registry, port=gui_sidecar_port, keep_warm=keep_gui_warm, idle_ttl_s=gui_idle_ttl_s
        )
        self.drivers: dict[str, ItascaRuntimeDriver] = {
            "ConsoleBatchDriver": ConsoleBatchDriver(self.registry),
            "UdecConptyDriver": UdecConptyDriver(self.registry),
            "GuiRenderSidecarDriver": self.gui_driver,
        }
        self._active_lock = threading.Lock()
        self._active_jobs: dict[str, tuple[int, Win32JobObject]] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._in_flight_jobs: int = 0
        self._concurrency_sem = threading.BoundedSemaphore(max(1, int(max_concurrent_jobs)))
        self._enforce_dual_host_lock = bool(enforce_dual_host_lock)
        self._shutdown_lock = threading.Lock()
        self._shutdown_done = False
        self.reconciled_on_startup = self.ledger.reconcile_stale_on_startup(is_pid_alive)

    def submit_job(
        self,
        *,
        product: str,
        script_text: str,
        operation: str = "solve",
        language: str = "dat",
        idempotency_key: str | None = None,
        timeout_seconds: float = 180.0,
        expected_sav_name: str | None = None,
        input_cas_sha: str | None = None,
        sav_origin: str | None = None,
        output_png_name: str = "render_2400x1600.png",
        plot_title: str = "Itasca-GeoLab v2 Benchmark",
        inject_threads: bool = True,
        work_dir: Path | str | None = None,
        trace_id: str | None = None,
        bypass_auto_rules: list[str] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        eff_trace_id = (trace_id or "").strip() or f"trc-{uuid.uuid4().hex[:12]}"
        if self._enforce_dual_host_lock:
            try:
                from itasca_geolab.code.dual_host_lock import assert_host_lock_available
                assert_host_lock_available(host="simulation-v2")
            except ImportError as imp_exc:
                return {
                    "job_id": None,
                    "admitted": False,
                    "error": {"code": CanonicalErrorCode.ADMISSION_REJECTED, "message": f"dual_host_lock unavailable: {imp_exc}"},
                }
            except Exception as lock_exc:
                if type(lock_exc).__name__ == "DualHostLockConflict":
                    return {
                        "job_id": None,
                        "admitted": False,
                        "error": {"code": CanonicalErrorCode.ADMISSION_REJECTED, "message": str(lock_exc)},
                    }
                return {
                    "job_id": None,
                    "admitted": False,
                    "error": {
                        "code": CanonicalErrorCode.ADMISSION_REJECTED,
                        "message": f"dual_host_lock check failed ({type(lock_exc).__name__}): {lock_exc}",
                    },
                }

        if input_cas_sha:
            try:
                self.cas.get_path(input_cas_sha, ".sav")
            except FileNotFoundError as exc:
                return {
                    "job_id": None,
                    "admitted": False,
                    "error": {"code": CanonicalErrorCode.ARTIFACT_INTEGRITY_ERROR, "message": str(exc)},
                }

        batch_hint = max(1, int((extra or {}).get("batch_size") or 1))
        with self._active_lock:
            planned_workers = max(batch_hint, self._in_flight_jobs + 1)
        adm = self.admission.evaluate(
            product=product,
            script_text=script_text,
            operation=operation,
            language=language,
            concurrent_workers=planned_workers,
            inject_threads=inject_threads,
            work_dir=work_dir,
            sav_origin=sav_origin,
            trace_id=eff_trace_id,
            source=f"submit:{operation}",
            bypass_auto_rules=bypass_auto_rules,
            case_id=str((extra or {}).get("case_id") or ""),
        )
        job_id, created = self.ledger.create_job(
            product=adm.product,
            driver=adm.driver,
            operation=adm.operation,
            admission=adm.to_dict(),
            idempotency_key=idempotency_key,
            input_cas_sha=input_cas_sha,
            trace_id=adm.trace_id,
            threads_assigned=adm.recommended_threads,
            case_id=str((extra or {}).get("case_id") or ""),
        )
        if not created:
            existing_job = self.ledger.get_job(job_id) or {}
            return {"job_id": job_id, "trace_id": existing_job.get("trace_id") or adm.trace_id, "deduplicated": True, "job": existing_job}
        _cid_sub = str((extra or {}).get("case_id") or "")
        _croot_sub = Path(extra["cases_root"]) if (extra or {}).get("cases_root") else None
        if not adm.admitted:
            from .code_archive import archive_job_script_to_case, write_rejected_script
            rej_p, rej_sha = write_rejected_script(
                self.work_root / job_id, job_id, script_text,
                product=adm.product, language=language, operation=adm.operation,
            )
            rej_case_arch: dict[str, Any] = {}
            if _cid_sub:
                try:
                    from .case_bridge import resolve_case_dir
                    from itasca_geolab.core.io_guards import is_pytest_live_target_blocked
                    _rej_cdir = resolve_case_dir(_cid_sub, cases_root=_croot_sub)
                    if _rej_cdir.is_dir() and not is_pytest_live_target_blocked(_rej_cdir):
                        rej_case_arch = archive_job_script_to_case(
                            _rej_cdir, job_id=job_id, product=adm.product, operation=adm.operation,
                            status="REJECTED", trace_id=adm.trace_id, script_src=rej_p,
                        )
                except Exception:
                    rej_case_arch = {}
            from .lineage_events import emit_lineage_event
            emit_lineage_event(
                event_type="VERIFY_GATE_HIT",
                payload={
                    "admitted": False,
                    "intercepted_by": (adm.lineage_receipt or {}).get("intercepted_by", []),
                    "rejected_script_path": str(rej_p),
                    "script_sha256": rej_sha,
                },
                trace_id=adm.trace_id, case_id=_cid_sub, job_id=job_id, cases_root=_croot_sub, ledger=self.ledger,
            )
            return {
                "job_id": job_id, "trace_id": adm.trace_id, "admitted": False,
                "admission": adm.to_dict(), "lineage_receipt": adm.lineage_receipt,
                "rejected_script_path": str(rej_p), "script_sha256": rej_sha,
                "code_archive": rej_case_arch, "job": self.ledger.get_job(job_id),
            }

        from .code_archive import write_raw_script_if_mutated
        raw_script_p = write_raw_script_if_mutated(
            self.work_root / job_id, job_id, script_text,
            product=adm.product, language=language, operation=adm.operation,
            mutations_applied=adm.mutations_applied,
        )
        spec = DriverJobSpec(
            job_id=job_id,
            product=adm.product,
            operation=adm.operation,
            script_text=adm.mutated_script,
            language=language,
            timeout_seconds=timeout_seconds,
            expected_sav_name=expected_sav_name,
            output_png_name=output_png_name,
            plot_title=plot_title,
            extra={
                **dict(extra or {}),
                "trace_id": adm.trace_id,
                "threads_assigned": adm.recommended_threads,
                **({"raw_script_path": str(raw_script_p)} if raw_script_p is not None else {}),
            },
        )
        if input_cas_sha:
            job_wd = self.work_root / job_id
            spec.input_sav_path = self.cas.stage_readonly_copy(input_cas_sha, ".sav", job_wd, "input_cas.sav")

        with self._active_lock:
            self._in_flight_jobs += 1
            t = threading.Thread(target=self._run_worker, args=(job_id, adm.driver, spec), daemon=True)
            self._threads[job_id] = t
        t.start()
        from .lineage_events import emit_lineage_event
        emit_lineage_event(
            event_type="TRIAL_SUBMITTED",
            payload={"product": adm.product, "operation": adm.operation, "driver": adm.driver},
            trace_id=adm.trace_id, case_id=_cid_sub, job_id=job_id, cases_root=_croot_sub, ledger=self.ledger,
        )
        return {
            "job_id": job_id,
            "trace_id": adm.trace_id,
            "admitted": True,
            "driver": adm.driver,
            "threads_assigned": adm.recommended_threads,
            "mutations_applied": adm.mutations_applied,
            "lineage_receipt": adm.lineage_receipt,
        }

    def _run_worker(self, job_id: str, driver_name: str, spec: DriverJobSpec) -> None:
        acquired_sem = False
        try:
            self._concurrency_sem.acquire()
            acquired_sem = True
            self._run_worker_leased(job_id, driver_name, spec)
        finally:
            if acquired_sem:
                self._concurrency_sem.release()
            with self._active_lock:
                self._threads.pop(job_id, None)
                self._in_flight_jobs = max(0, self._in_flight_jobs - 1)

    def _run_worker_leased(self, job_id: str, driver_name: str, spec: DriverJobSpec) -> None:
        fence = self.ledger.acquire_lease(job_id, self.supervisor_id, ttl_seconds=self.lease_ttl_s)
        if fence is None:
            return
        self.ledger.transition(
            job_id, status="RUNNING", fence_token=fence,
            event_type="LEASE_ACQUIRED", event_payload={"owner": self.supervisor_id, "fence_token": fence},
        )
        stop_hb = threading.Event()

        def _heartbeat() -> None:
            interval = max(0.5, self.lease_ttl_s / 3.0)
            while not stop_hb.wait(interval):
                ok = self.ledger.renew_lease(job_id, self.supervisor_id, fence, ttl_seconds=self.lease_ttl_s)
                if not ok:
                    return

        hb = threading.Thread(target=_heartbeat, daemon=True)
        hb.start()
        driver = self.drivers[driver_name]
        work_dir = self.work_root / job_id

        def _on_event(ev_type: str, payload: dict[str, Any]) -> None:
            self.ledger.append_event(job_id, ev_type, payload)

        def _on_pid(pid: int, job_obj: Win32JobObject) -> None:
            with self._active_lock:
                self._active_jobs[job_id] = (pid, job_obj)
            self.ledger.transition(
                job_id, status="RUNNING", fence_token=fence, worker_pid=pid,
                event_type="WORKER_PID_BOUND", event_payload={"pid": pid, "fence_token": fence},
            )

        t0_mono = time.perf_counter()
        start_epoch_ms = int(time.time() * 1000)
        try:
            outcome = driver.run(spec, work_dir, self.dump_dir, _on_event, _on_pid)
            dur_ms = round(max(0.0, (time.perf_counter() - t0_mono) * 1000.0), 2)
            end_epoch_ms = max(int(time.time() * 1000), start_epoch_ms + int(round(dur_ms)))
            out_sha = None
            cas_hashes: dict[str, str] = {}
            for kind, fpath in outcome.produced_files.items():
                if fpath.is_file():
                    blob = self.cas.put_file(fpath, kind=kind)
                    self.ledger.register_blob(blob.sha256, blob.kind, blob.ext, blob.size_bytes, str(blob.path))
                    if out_sha is None or kind in ("sav", "png"):
                        out_sha = blob.sha256
                    cas_hashes[kind] = blob.sha256
                    outcome.result[f"{kind}_cas_sha256"] = blob.sha256
                    outcome.result[f"{kind}_cas_path"] = str(blob.path)
            case_id = spec.extra.get("case_id")
            trace_id_val = str(spec.extra.get("trace_id") or "")
            threads_val = int(spec.extra.get("threads_assigned") or 1)
            cases_root_opt = spec.extra.get("cases_root")
            mir: dict[str, Any] | None = None
            if case_id:
                from .case_bridge import mirror_job_outputs_to_case, resolve_case_dir
                _croot_p = Path(cases_root_opt) if cases_root_opt else None
                _should_mirror = (outcome.status == "SUCCEEDED")
                if not _should_mirror:
                    try:
                        _should_mirror = resolve_case_dir(str(case_id), cases_root=_croot_p).is_dir()
                    except ValueError:
                        _should_mirror = False
                if _should_mirror:
                    mir = mirror_job_outputs_to_case(
                        case_id=str(case_id),
                        job_id=job_id,
                        product=spec.product,
                        operation=spec.operation,
                        produced_files=outcome.produced_files,
                        cas_hashes=cas_hashes,
                        work_dir=work_dir,
                        trace_id=trace_id_val,
                        threads_assigned=threads_val,
                        cases_root=_croot_p,
                        status=outcome.status,
                        mirror_files=(outcome.status == "SUCCEEDED"),
                    )
                    outcome.result["case_mirror"] = mir
            from .code_archive import locate_job_script, sha256_file
            if not outcome.result.get("script_path"):
                _loc_sp = locate_job_script(work_dir, job_id, operation=spec.operation)
                if _loc_sp is not None:
                    outcome.result["script_path"] = str(_loc_sp)
                    outcome.result.setdefault("script_sha256", sha256_file(_loc_sp))
            cur = self.ledger.get_job(job_id)
            final_status = "CANCELLED" if (cur and cur["status"] == "CANCELLED") else outcome.status
            self._emit_v2_timing_span(
                job_id=job_id,
                spec=spec,
                final_status=final_status,
                dur_ms=dur_ms,
                start_epoch_ms=start_epoch_ms,
                end_epoch_ms=end_epoch_ms,
                cas_hashes=cas_hashes,
                mir=mir,
                result_target=outcome.result,
            )
            self.ledger.transition(
                job_id, status=final_status, fence_token=fence,
                worker_pid=outcome.worker_pid, exit_code=outcome.exit_code,
                peak_memory_bytes=outcome.peak_memory_bytes,
                log_path=str(outcome.log_path) if outcome.log_path else None,
                crash_dump_path=str(outcome.crash_dump_path) if outcome.crash_dump_path else None,
                output_cas_sha=out_sha, result=outcome.result, error=outcome.error,
            )
            from .lineage_events import emit_lineage_event
            if spec.operation == "render":
                emit_lineage_event(
                    event_type="RENDER_COMPLETED",
                    payload={
                        "status": final_status,
                        "operation": spec.operation,
                        "exit_code": outcome.exit_code,
                        "cas_hashes": dict(cas_hashes),
                    },
                    trace_id=trace_id_val,
                    case_id=str(case_id or ""),
                    job_id=job_id,
                    cases_root=Path(cases_root_opt) if cases_root_opt else None,
                    ledger=self.ledger,
                    event_id=f"render:{job_id}:{final_status.lower()}",
                )
            else:
                emit_lineage_event(
                    event_type="TRIAL_PROMOTED_SILVER" if final_status == "SUCCEEDED" else "TRIAL_FAILED",
                    payload={"status": final_status, "operation": spec.operation, "exit_code": outcome.exit_code},
                    trace_id=trace_id_val,
                    case_id=str(case_id or ""),
                    job_id=job_id,
                    cases_root=Path(cases_root_opt) if cases_root_opt else None,
                    ledger=self.ledger,
                )
                if final_status != "SUCCEEDED":
                    try:
                        from .rsi_live_hook import record_live_failure_to_cluster_ledger
                        record_live_failure_to_cluster_ledger(
                            self.runtime_dir,
                            job_id=job_id,
                            case_id=str(case_id or ""),
                            product=spec.product,
                            error_text=str(getattr(outcome, "error_message", "") or getattr(outcome, "stderr_tail", "") or final_status),
                            source="supervisor_job", log_path=getattr(outcome, "log_path", None) or (self.runtime_dir / "logs" / f"{job_id}.log"),
                            force_allow_test=bool(spec.extra.get("force_rsi_record")),
                            trigger_rsi_async=not bool(spec.extra.get("force_rsi_record")),
                        )
                    except Exception as _rsi_exc:
                        logging.getLogger(__name__).warning("rsi_live_hook(job) failed: %s", _rsi_exc)
        except Exception as exc:
            crash_dur_ms = round(max(0.0, (time.perf_counter() - t0_mono) * 1000.0), 2)
            crash_end_ms = max(int(time.time() * 1000), start_epoch_ms + int(round(crash_dur_ms)))
            self._emit_v2_timing_span(
                job_id=job_id,
                spec=spec,
                final_status="CRASHED",
                dur_ms=crash_dur_ms,
                start_epoch_ms=start_epoch_ms,
                end_epoch_ms=crash_end_ms,
                cas_hashes={},
                mir=None,
                result_target={},
            )
            self.ledger.transition(
                job_id, status="CRASHED", fence_token=fence,
                error={"code": CanonicalErrorCode.SUPERVISOR_INTERNAL, "message": f"{type(exc).__name__}: {exc}"},
            )
            try:
                from .lineage_events import emit_lineage_event
                emit_lineage_event(
                    event_type="RENDER_COMPLETED" if spec.operation == "render" else "TRIAL_FAILED",
                    payload={
                        "status": "CRASHED",
                        "operation": spec.operation,
                        "error": f"{type(exc).__name__}: {exc}",
                    },
                    trace_id=str(spec.extra.get("trace_id") or ""),
                    case_id=str(spec.extra.get("case_id") or ""),
                    job_id=job_id,
                    cases_root=Path(spec.extra["cases_root"]) if spec.extra.get("cases_root") else None,
                    ledger=self.ledger,
                    event_id=f"render:{job_id}:crashed" if spec.operation == "render" else None,
                )
            except Exception:
                pass
        finally:
            stop_hb.set()
            hb.join(timeout=1.0)
            with self._active_lock:
                self._active_jobs.pop(job_id, None)


    def _emit_v2_timing_span(
        self,
        *,
        job_id: str,
        spec: DriverJobSpec,
        final_status: str,
        dur_ms: float,
        start_epoch_ms: int | None = None,
        end_epoch_ms: int | None = None,
        cas_hashes: dict[str, str],
        mir: dict[str, Any] | None,
        result_target: dict[str, Any],
    ) -> None:
        case_id = spec.extra.get("case_id")
        trace_id_val = str(spec.extra.get("trace_id") or "")
        threads_val = int(spec.extra.get("threads_assigned") or 1)
        cases_root_opt = spec.extra.get("cases_root")
        try:
            from itasca_geolab.execution.timing_ledger import record_timing_span
            t_phase = "plotting_render" if spec.operation == "render" else "loading_solve"
            tl_path = self.runtime_dir / "timing-ledger.jsonl"
            if mir and mir.get("case_dir"):
                tl_path = Path(mir["case_dir"]) / "evidence" / "timing-ledger.jsonl"
            elif case_id:
                from .case_bridge import resolve_case_dir
                try:
                    cdir = resolve_case_dir(str(case_id), cases_root=Path(cases_root_opt) if cases_root_opt else None)
                    # Only write under case_dir when the case directory ALREADY exists (prevents ghost dirs on bad IDs)
                    if cdir.is_dir():
                        tl_path = cdir / "evidence" / "timing-ledger.jsonl"
                except Exception:
                    pass
            g_idx = spec.extra.get("global_index_path")
            parent_span_id = spec.extra.get("parent_span_id")
            agent_id = spec.extra.get("agent_id")
            geolab_module = spec.extra.get("geolab_module")
            module_stage = spec.extra.get("module_stage")
            if not geolab_module and not module_stage:
                geolab_module = {
                    "solve": "M4",
                    "render": "M5",
                    "verify": "M3",
                    "closeout": "M7",
                }.get(str(spec.operation or "").lower())
            span = record_timing_span(
                tl_path,
                case_id=str(case_id or job_id),
                source_tool="geolab_v2",
                phase=t_phase,
                duration_ms=dur_ms,
                status=final_status,
                execution_id=job_id,
                trace_id=trace_id_val,
                threads=threads_val,
                parent_span_id=str(parent_span_id) if parent_span_id else None,
                agent_id=str(agent_id) if agent_id else None,
                geolab_module=str(geolab_module) if geolab_module else None,
                module_stage=str(module_stage) if module_stage else None,
                start_epoch_ms=start_epoch_ms,
                end_epoch_ms=end_epoch_ms,
                artifacts=list(cas_hashes.values()),
                breakdown={
                    "job_id": job_id,
                    "product": spec.product,
                    "operation": spec.operation,
                    "normalized_core_sec": round((dur_ms / 1000.0) * max(1, threads_val), 3),
                },
                update_global_index=True,
                global_index_path=Path(g_idx) if g_idx else None,
            )
            result_target["timing_span_id"] = span.get("span_id")
            result_target["trace_id"] = trace_id_val
        except Exception as _te:
            result_target["timing_warning"] = f"{type(_te).__name__}: {_te}"

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        return self.ledger.get_job(job_id)

    def wait_job(self, job_id: str, timeout: float = 180.0, poll_interval: float = 0.08) -> dict[str, Any]:
        deadline = time.perf_counter() + timeout
        while time.perf_counter() < deadline:
            j = self.ledger.get_job(job_id)
            if j and j["status"] in TERMINAL_STATES:
                return j
            time.sleep(poll_interval)
        raise TimeoutError(f"Timed out waiting for job {job_id}")

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        with self._active_lock:
            entry = self._active_jobs.get(job_id)
        if entry:
            pid, job_obj = entry
            job_obj.terminate_and_drain(130)
            self.ledger.transition(job_id, status="CANCELLED", exit_code=130, event_type="JOB_TERMINATED_BY_SUPERVISOR", event_payload={"pid": pid})
            return {"job_id": job_id, "state": "CANCELLED", "terminated_pid": pid}
        j = self.ledger.get_job(job_id)
        if j and j["status"] in ("ADMITTED", "RUNNING"):
            self.ledger.transition(job_id, status="CANCELLED", exit_code=130, event_type="JOB_CANCELLED_BEFORE_SPAWN", event_payload={"prior_status": j["status"]})
            return {"job_id": job_id, "state": "CANCELLED", "terminated_pid": None}
        return {"job_id": job_id, "state": j["status"] if j else "NOT_FOUND"}

    def list_jobs(
        self,
        offset: int = 0,
        limit: int = 20,
        *,
        case_id: str | None = None,
        trace_id: str | None = None,
    ) -> dict[str, Any]:
        return self.ledger.list_jobs(offset=offset, limit=limit, case_id=case_id, trace_id=trace_id)

    def shutdown(self) -> None:
        with self._shutdown_lock:
            if self._shutdown_done:
                return
            self._shutdown_done = True
        with self._active_lock:
            for _, (_, job_obj) in list(self._active_jobs.items()):
                job_obj.terminate_and_drain(0)
        self.gui_driver.shutdown_warm()
