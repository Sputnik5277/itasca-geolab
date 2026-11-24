"""Async GUI job execution, observation, bridge health & release-probe runners sliced from gui_job.py."""
from __future__ import annotations

import asyncio
import httpx
import json
import os
import re
import shutil
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

from . import gui_job as _gj
from .job_helpers import (
    _receipt,
    _receipt_task_id,
    _tail_bridge_error,
    _verify_completed,
)
from .job_state import Job
from ..workflow_recovery import safe_recovery, stage_recovery


async def _notify_desktop(title: str, message: str) -> bool:
    if sys.platform != "win32" or os.environ.get("ITASCA_DISABLE_DESKTOP_NOTIFY") == "1":
        return False
    safe_title = title.replace("'", "''")[:120]
    safe_msg = message.replace("'", "''")[:240]
    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$n = New-Object System.Windows.Forms.NotifyIcon; "
        "$n.Icon = [System.Drawing.SystemIcons]::Information; "
        "$n.Visible = $true; "
        f"$n.ShowBalloonTip(3000, '{safe_title}', '{safe_msg}', [System.Windows.Forms.ToolTipIcon]::Info); "
        "Start-Sleep -Milliseconds 300; $n.Dispose()"
    )
    powershell = str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe")
    flags = getattr(os, "CREATE_NO_WINDOW", 0x08000000)
    try:
        proc = await asyncio.create_subprocess_exec(
            powershell, "-NoProfile", "-NonInteractive", "-Command", ps_script,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            creationflags=flags,
        )
        await asyncio.wait_for(proc.wait(), timeout=3.0)
        return proc.returncode == 0
    except Exception:
        return False


async def _same_instance(job: Job) -> None:
    health = await _gj._health(job.url)
    if not health or health.get("instance") != job.route["instance"]:
        raise RuntimeError("Bridge instance changed or is unavailable; no operation dispatched")


async def _require_idle() -> None:
    client = await _gj.get_bridge_client()
    offset = 0
    while True:
        response = await client.list_tasks(offset=offset, limit=100)
        if response.get("status") != "success":
            raise RuntimeError("Could not verify active Bridge tasks")
        tasks = response.get("data") or []
        if any(task.get("status") in {"pending", "running"} for task in tasks):
            raise RuntimeError("Bridge has an active task; wait or interrupt it first")
        offset += len(tasks)
        if offset >= (response.get("pagination") or {}).get("total_count", offset):
            return
        if not tasks:
            raise RuntimeError("Could not complete the Bridge task inventory")


async def _check_released(pid: int, port: int, timeout: float = 5) -> dict:
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    command = (
        "$ErrorActionPreference = 'Stop'; "
        "try { $null = [System.Diagnostics.Process]::GetProcessById(" + str(pid) + "); "
        "$pidAlive = $true } catch [System.ArgumentException] { $pidAlive = $false } "
        "$connections = @(Get-NetTCPConnection -State Listen -ErrorAction Stop); "
        "$listening = $connections | Where-Object { $_.LocalPort -eq " + str(port) + " }; "
        "[PSCustomObject]@{pid_alive=[bool]$pidAlive;port_listening=[bool]$listening;"
        "port_pid=$(if ($listening) { $listening[0].OwningProcess })} | ConvertTo-Json -Compress"
    )
    output = await _gj._run(
        str(powershell), "-NoProfile", "-NonInteractive", "-Command", command, timeout=timeout,
    )
    try:
        evidence = json.loads(output)
    except ValueError as exc:
        raise RuntimeError("Release probe returned no valid evidence") from exc
    pid_alive = evidence.get("pid_alive")
    port_listening = evidence.get("port_listening")
    if not isinstance(pid_alive, bool) or not isinstance(port_listening, bool):
        raise RuntimeError("Release probe returned invalid evidence")
    port_pid = evidence.get("port_pid")
    if port_listening:
        if isinstance(port_pid, bool) or not isinstance(port_pid, int) or port_pid <= 0:
            raise RuntimeError("Release probe returned invalid evidence")
    else:
        port_pid = None
    return {
        "pid_alive": pid_alive,
        "port_listening": port_listening,
        "port_pid": port_pid,
        "probe_ok": True,
    }


async def _await_release(pid: int, port: int, timeout: float) -> dict | None:
    if timeout <= 0:
        return None
    deadline = _gj._monotonic() + timeout
    release: dict | None = None
    while True:
        remaining = deadline - _gj._monotonic()
        if remaining <= 0:
            return release
        if release is not None and remaining < _gj._RELEASE_PROBE_MIN_TIMEOUT:
            return release
        release = await _gj._check_released(pid, port, timeout=remaining)
        released = not release["pid_alive"] and not release["port_listening"]
        foreign_port = release["port_listening"] and release["port_pid"] != pid
        if released or foreign_port:
            return release
        remaining = deadline - _gj._monotonic()
        if remaining <= 0:
            return release
        await asyncio.sleep(min(0.25, remaining))


async def _observe(job: Job, script: Path, plot: str, receipt: Path, task_id: str,
                   *, t_run0: float | None = None) -> None:
    t0 = t_run0 if t_run0 is not None else _gj._timing_clock()
    await _gj._same_instance(job)
    await _gj._run(
        sys.executable, "-X", "utf8", str(_gj.HELPERS / "itasca_task_run.py"),
        "--product", job.route["product"], "--port", str(job.route["port"]),
        "--script", str(script), "--resume-task", task_id, "--front-plot", plot,
        "--bridge-instance-id", str(job.route["instance"]["instance_id"]),
        "--json-out", str(receipt),
        "--timeout", str(86400), timeout=86400,
    )
    data = _receipt(job)
    _verify_completed(job, data)
    job.receipt = data
    job.state = "completed"
    _gj._write_progress(job, status=job.state, detail="resume_observe completed")
    job.timings["runs"].append({
        "phase": "resume_observe",
        "task_id": job.task_id,
        "state": job.state,
        "run_wall_ms": round(max(0.0, (_gj._timing_clock() - t0) * 1000.0), 2),
        "runner_timings": (data or {}).get("timings") or {},
    })


async def _execute(job: Job, script: Path, plot: str, timeout: int) -> None:
    t_run0 = _gj._timing_clock()
    receipt = job.directory / "run.json"
    try:
        try:
            await _gj._run(
                sys.executable, "-X", "utf8", str(_gj.HELPERS / "itasca_task_run.py"),
                "--product", job.route["product"], "--port", str(job.route["port"]),
                "--script", str(script), "--front-plot", plot,
                "--bridge-instance-id", str(job.route["instance"]["instance_id"]),
                "--json-out", str(receipt),
                "--timeout", str(timeout), timeout=timeout + 100,
            )
        except RuntimeError:
            data = _receipt(job)
            if not (data and data.get("observation") == "client_timeout" and data.get("task_id")):
                raise
        else:
            data = _receipt(job)
        observed_id = _receipt_task_id(data)
        if observed_id:
            job.task_id = observed_id
        if data and data.get("observation") == "client_timeout" and data.get("task_id"):
            job.state = "running"
            await _gj._observe(job, script, plot, receipt, str(data["task_id"]), t_run0=t_run0)
            return
        _verify_completed(job, data)
        if isinstance(data, dict):
            data["result_completed"] = True
        job.receipt = data
        job.state = "completed"
        job.timings["runs"].append({
            "phase": "script_run",
            "task_id": job.task_id,
            "state": job.state,
            "run_wall_ms": round(max(0.0, (_gj._timing_clock() - t_run0) * 1000.0), 2),
            "runner_timings": (data or {}).get("timings") or {},
        })
        _gj._write_progress(job, status=job.state, detail="script_run completed")
        await _gj._notify_desktop(f"Itasca {job.route['product'].upper()} 完成", f"Job {job.id} completed")
    except Exception as exc:
        job.error = str(exc)
        saved = _receipt(job)
        if saved is not None:
            job.receipt = saved
            saved_id = _receipt_task_id(saved)
            if saved_id:
                job.task_id = saved_id
        status_err = (((saved or {}).get("steps") or {}).get("status") or {}).get("error") or (saved or {}).get("error")
        if status_err:
            job.error = f"{job.error} | status_error: {str(status_err)[:500]}"
        elif not (bool((saved or {}).get("solver", {}).get("completed"))):
            bridge_tail = _tail_bridge_error(job.route.get("product", "pfc3d"), job.route.get("port", 9012))
            if bridge_tail:
                job.error = f"{job.error} | bridge: {bridge_tail}"
        solver_ok = bool((saved or {}).get("solver", {}).get("completed"))
        pres = (saved or {}).get("presentation") or {}
        pres_failed = pres.get("status") == "failed"
        pres_step = pres.get("step")
        if solver_ok and pres_failed and pres_step != "final_export":
            job.state = "completed"
            job.error = None
            job.receipt["result_completed"] = True
            reason = str(pres.get("reason") or exc)
            job.receipt["presentation"] = {
                "status": "warning",
                "step": pres_step or "final_plot_front",
                "reason": reason,
            }
            job.receipt.setdefault("warnings", []).append({
                "step": pres_step or "final_plot_front",
                "reason": reason,
            })
            receipt.write_text(json.dumps(job.receipt, ensure_ascii=False, indent=2), encoding="utf-8")
        elif solver_ok and pres_failed and not plot:
            job.state = "presentation_failed"
            job.receipt["result_completed"] = True
        else:
            job.state = "failed"
        job.timings["runs"].append({
            "phase": "script_run",
            "task_id": job.task_id,
            "state": job.state,
            "run_wall_ms": round(max(0.0, (_gj._timing_clock() - t_run0) * 1000.0), 2),
            "runner_timings": (saved or {}).get("timings") or {},
        })
        _gj._write_progress(job, status=job.state, detail=job.error)
        await _gj._notify_desktop(f"Itasca {job.route['product'].upper()} {job.state}", f"Job {job.id}: {(job.error or job.state)[:120]}")


async def _execute_case(mcp: FastMCP, job: Job, script: Path, admission: dict, plot: str) -> None:
    """Use the existing handlers; never replay a task or export outside its recipe."""
    t_case0 = _gj._timing_clock()
    case_timings: dict[str, Any] = {
        "phase": admission.get("phase"),
        "submit_ms": 0.0,
        "solve_ms": 0.0,
        "post_solve_ms": 0.0,
        "presentation_ms": 0.0,
        "run_wall_ms": 0.0,
    }
    receipt = {"script": str(script), "case_workflow": admission, "steps": {}, "timings": case_timings}
    receipt_path = job.directory / "run.json"

    def persist():
        case_timings["run_wall_ms"] = round(max(0.0, (_gj._timing_clock() - t_case0) * 1000.0), 2)
        job.receipt = receipt
        receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")

    try:
        task_tool = await mcp.get_tool("itasca_execute_task")
        if task_tool is None:
            raise RuntimeError("The existing execute_task tool is not registered")
        t_sub0 = _gj._timing_clock()
        submitted = (await task_tool.run({"entry_script": str(script), "description": "Registered case " + admission["phase"]})).structured_content
        case_timings["submit_ms"] = round(max(0.0, (_gj._timing_clock() - t_sub0) * 1000.0), 2)
        receipt["steps"]["submit"] = submitted
        persist()
        if not submitted or not submitted.get("ok"):
            uncertain_id = _receipt_task_id(receipt)
            if uncertain_id and (submitted or {}).get("error", {}).get("code") == "bridge_unavailable":
                job.task_id = uncertain_id
                receipt["execution_result"] = "unknown"
                receipt["task_id"] = uncertain_id
            raise RuntimeError("Case submission rejected: " + json.dumps(submitted, ensure_ascii=False))
        job.task_id = submitted["data"]["task_id"]
        receipt["task_id"] = job.task_id
        client = await _gj.get_bridge_client()
        t_sol0 = _gj._timing_clock()
        while True:
            try:
                response = await client.check_task_status(job.task_id, limit=64)
            except (httpx.TransportError, TimeoutError, ConnectionError) as exc:
                # A large restore/export can delay the bridge. Observe the same
                # task again; uncertainty never authorizes another submission.
                receipt["observation_error"] = str(exc) or type(exc).__name__
                persist()
                await asyncio.sleep(1)
                continue
            instance = response.get("bridge_instance") or {}
            if instance and instance.get("instance_id") != job.route["instance"]["instance_id"]:
                raise RuntimeError("Bridge instance changed during case observation")
            receipt.pop("observation_error", None)
            receipt["steps"]["status"] = response
            persist()
            status = response.get("status")
            if status == "completed":
                break
            if status in {"failed", "interrupted", "not_found"}:
                case_timings["solve_ms"] = round(max(0.0, (_gj._timing_clock() - t_sol0) * 1000.0), 2)
                raise RuntimeError("Case task failed; solve will not be retried: " + json.dumps(response, ensure_ascii=False))
            await asyncio.sleep(1)
        case_timings["solve_ms"] = round(max(0.0, (_gj._timing_clock() - t_sol0) * 1000.0), 2)
        t_post0 = _gj._timing_clock()
        if admission["phase"] == "render":
            render = json.loads((script.parent / "evidence/render-receipt.json").read_text(encoding="utf-8"))
            if render.get("status") != "completed" or not render.get("stages"):
                raise RuntimeError("Missing completed render receipt")
            # Reuse the recipe's output for the job thumbnail; no second export.
            source = Path(render["stages"][-1]["exports"][-1])
            if not source.is_file() or not source.stat().st_size:
                raise RuntimeError("Missing final recipe image")
            shutil.copyfile(source, job.directory / "final.png")
            receipt["final_image_source"] = str(source)
        if admission.get("kind") == "module":
            result = json.loads(Path(admission["receipt_path"]).read_text(encoding="utf-8"))
            if result.get("state") != "completed" or result.get("run_id") != admission["run_id"]:
                raise RuntimeError("Module task completed without a matching completed stage receipt")
            if admission.get("module_phase") == "restore_import":
                from ..module_engine import _write
                from ..softbonded_runtime import validate_restore_proof
                result["tracked_restore_proof"] = validate_restore_proof(result, admission, script,
                    receipt["steps"]["submit"], receipt["steps"]["status"], job.route["instance"], job.task_id)
                _write(Path(admission["receipt_path"]), result)
            if admission.get("module_phase") == "solve" and admission.get("code_stage") == "loading_stop":
                from ..module_engine import _write
                from ..rocktesting_adapter import validate_execution_proof
                result["tracked_execution_proof"] = validate_execution_proof(result, admission, script,
                    receipt["steps"]["submit"], receipt["steps"]["status"], job.route["instance"], job.task_id)
                _write(Path(admission["receipt_path"]), result)
            if admission.get("module_phase") == "solve" and admission.get("code_stage") == "bond_break_window":
                from ..module_engine import _write
                from ..pb_event_stage import validate_execution_proof
                result["tracked_execution_proof"] = validate_execution_proof(result, admission, script,
                    receipt["steps"]["submit"], receipt["steps"]["status"], job.route["instance"], job.task_id)
                _write(Path(admission["receipt_path"]), result)
            receipt["module_result"] = result
            from ..module_engine import artifact_verification_summary
            generations = {r.get("generation") for r in admission.get("reservations", [])}
            receipt["artifact_verification"] = {
                **artifact_verification_summary(result, run_id=admission["run_id"],
                    request_id=admission.get("request_id"),
                    preset_id=admission.get("preset_id"),
                    expected_generation=next(iter(generations)) if len(generations) == 1 else None,
                    receipt_ref=admission["receipt_path"]),
                "task_id": job.task_id,
            }
            if admission["module_phase"] == "render":
                source = Path(result["exports"][0])
                if not source.is_file() or not source.stat().st_size:
                    raise RuntimeError("Missing module composition image")
                shutil.copyfile(source, job.directory / "final.png")
                receipt["final_image_source"] = str(source)
        receipt["result_completed"] = True
        case_timings["post_solve_ms"] = round(max(0.0, (_gj._timing_clock() - t_post0) * 1000.0), 2)
        final_plot_target = plot
        if admission.get("kind") == "module":
            result_plot = result.get("composition") if admission["module_phase"] == "render" else result.get("live_plot")
            final_plot_target = (result_plot or {}).get("presentation", {}).get("name")
            if not final_plot_target:
                receipt["presentation"] = {"state": "failed", "error": "Module result has no final target Plot identity"}
                raise RuntimeError("Completed module result has no final target Plot identity")
        if final_plot_target:
            t_pres0 = _gj._timing_clock()
            receipt["presentation"] = {"state": "pending", "target": final_plot_target, "after_task_completion": True}
            persist()
            try:
                await _gj._same_instance(job)
                await _gj._require_idle()
                await asyncio.sleep(0.25)
                prep_kwargs = {"expected_instance": job.route["instance"], "front_plot": final_plot_target, "require_model": admission.get("kind") == "module"}
                if job.live_plot_preset is not None:
                    prep_kwargs["live_plot_preset"] = job.live_plot_preset
                shown = await _gj.prepare_gui(job.url, **prep_kwargs)
                if not shown or not (shown.get("plot_presentation") or {}).get("visible"):
                    raise RuntimeError("Final target Plot did not pass explicit visibility verification")
                await asyncio.sleep(0.25)
                item = {"pfc2d": "ball", "pfc3d": "ball", "flac3d": "zone active on", "3dec": "block"}[job.route["product"]]
                observed = await _gj.inspect_target_plot(item, final_plot_target, require_model=admission.get("kind") == "module")
                receipt["presentation"] = {"state": "visible", "target": final_plot_target, "after_task_completion": True,
                                           "presented": shown["plot_presentation"], "independent_observation": observed}
            except Exception as pres_exc:
                if admission.get("kind") == "module":
                    raise
                receipt["presentation"] = {"state": "warning", "target": final_plot_target,
                                           "after_task_completion": True, "error": str(pres_exc)}
                receipt.setdefault("warnings", []).append({"step": "final_plot_front", "reason": str(pres_exc)})
            case_timings["presentation_ms"] = round(max(0.0, (_gj._timing_clock() - t_pres0) * 1000.0), 2)
        job.state = "completed"
    except Exception as exc:
        job.error = str(exc)
        # A failed restore may already have changed the model. Read only its
        # own existing stage receipt; do not issue a diagnostic engine query.
        if admission.get("kind") == "module" and not receipt.get("result_completed"):
            try:
                stage = json.loads(Path(admission["receipt_path"]).read_text(encoding="utf-8"))
                terminal = (receipt.get("steps") or {}).get("status") or {}
                window = terminal.get("data") or {}
                progress = stage.get("progress") or []
                if (stage.get("run_id") == admission.get("run_id") and progress
                        and all(window["start_time"] <= row["utc_epoch"] <= window["end_time"] for row in progress)):
                    from ..workflow_recovery import stage_recovery
                    receipt["stage_recovery"] = safe_recovery(stage_recovery, stage,
                        receipt_ref=admission["receipt_path"], identity={"plan_id": admission.get("plan_id")})
            except Exception as diagnostic:
                receipt["recovery_evidence_error"] = {"type": type(diagnostic).__name__, "message": str(diagnostic)[:160]}
        if receipt.get("result_completed"):
            job.state = "presentation_failed"
            receipt.setdefault("presentation", {})["state"] = "failed"
            receipt["presentation"]["error"] = str(exc)
        else:
            job.state = "unknown" if receipt.get("execution_result") == "unknown" else "failed"
        receipt["error"] = str(exc)
    finally:
        receipt["state"] = job.state
        persist()
        job.timings["runs"].append({
            **case_timings,
            "task_id": job.task_id,
            "state": job.state,
        })
        _gj._write_progress(job, status=job.state, detail=job.error or "case phase finished")
        if job.state in {"completed", "failed", "presentation_failed"}:
            await _gj._notify_desktop(f"Itasca {job.route['product'].upper()} {job.state}", f"Job {job.id} ({job.case_phase})")
