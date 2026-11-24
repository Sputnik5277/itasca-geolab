"""MCP-owned lifecycle for one visible Itasca job per server session."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import httpx
from fastmcp import FastMCP
from pydantic import Field

from itasca_mcp.bridge import get_bridge_client
from itasca_mcp.config import get_bridge_config
from itasca_mcp.utils import ConsoleCode, ConsoleTimeoutSeconds

from .gui_workflow import HELPERS, RUNTIME, _health, _run, code_restores_model, inspect_target_plot, prepare_gui
from .job_helpers import (
    _build_workflow_todo,
    _error_envelope,
    _receipt,
    _receipt_task_id,
    _record_state_delta,
    _stop_result_payload,
    _stop_success_evidence,
    _tail_bridge_error,
    _verify_completed,
    _wait_timeout_evidence,
    should_dispatch_gui_stop,
)
from ..terminology import canonical_error_code
from ..workflow_recovery import error_recovery, job_recovery, safe_recovery

from mcp.types import ToolAnnotations


_timing_clock = time.perf_counter


def _monotonic() -> float:
    return asyncio.get_running_loop().time()









































_RELEASE_PROBE_MIN_TIMEOUT = 1.0












def register(mcp: FastMCP, lock: asyncio.Lock) -> Callable[[], bool]:
    current: Job | None = None

    @mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=False, destructiveHint=True,
    idempotentHint=False, openWorldHint=False))
    async def itasca_gui_job(
        action: Literal["open", "execute_code", "run", "plot_sav", "status", "close"] = Field(
            ...,
            description=(
                "open: start a GUI for work_dir and return a job_id. "
                "run: submit entry_script and return immediately. "
                "plot_sav: restore a headless Console .sav in GUI and apply plot preset / export. "
                "status: read the receipt and progress (no side effects). "
                "close: release the GUI; optionally save first. "
                "execute_code: run a short snippet in this job's GUI."
            ),
        ),
        job_id: str | None = Field(
            None,
            description="From action=open; required for run, execute_code, and close (optional for status to inspect the current session job).",
        ),
        work_dir: str | None = Field(
            None,
            description="action=open only: an existing absolute directory. A job directory is created inside it.",
        ),
        entry_script: str | None = Field(
            None,
            description="action=run only: absolute path to the entry Python script. Use itasca_case_list to find a case's entry.",
        ),
        front_plot: str = Field("", description="run/execute_code: explicit target Plot to show and verify; restore snippets default to a populated MCP Live Model."),
        timeout_seconds: int = Field(
            1800,
            ge=1,
            le=86400,
            description="action=run only: wall-clock limit for observing the run, 1-86400 seconds.",
        ),
        discard_unsaved: bool = Field(
            False,
            description="action=close only: allow termination without saving, after verifying the job is idle and its receipt exists.",
        ),
        keep_gui_open: bool = Field(
            False,
            description="action=close: when True, close the MCP job record without shutting down a live resident GUI window.",
        ),
        save_project: bool = Field(
            False,
            description="action=close only: write a new .prj into the job directory before a graceful exit. Does not overwrite the original project.",
        ),
        save_model: bool = Field(
            False,
            description="action=close only: write a separate model .sav into the job directory. Saved before the project when both are requested.",
        ),
        save_mode: Literal["save_project", "discard_test"] = Field(
            "save_project",
            description="action=close only: 'save_project' (default) saves .p3prj/.prj before graceful exit; 'discard_test' exits without saving for test probes to prevent dialog hang.",
        ),
        job_type: Literal["auto", "case", "test"] = Field(
            "auto",
            description="open/close (F-6 policy): 'case' ensures model/project are saved before graceful exit; 'test' enables fast discard close; 'auto' keeps explicit save/discard flags.",
        ),
        save_before_close: bool | None = Field(
            None,
            description="action=close only (F-6 policy): True enforces saving model and project before graceful exit; False conflicts with case jobs.",
        ),
        code: ConsoleCode | None = Field(None, description="action=execute_code only: Python to run in this job's GUI."),
        code_timeout: ConsoleTimeoutSeconds = Field(
            10, description="action=execute_code only: seconds before the bridge aborts the snippet."
        ),
        live_plot_preset: Literal["3cloud", "none"] | None = Field(
            None,
            description="open/run/plot_sav: live view preset ('3cloud' default on custom PFC/FLAC run & plot_sav; pass 'none' to opt out).",
        ),
        sav_path: str | None = Field(
            None,
            description="action=plot_sav only: absolute path to a headless Console .sav file to restore and plot in GUI.",
        ),
        export_path: str | None = Field(
            None,
            description="action=plot_sav only: optional PNG path to export from the GUI plot after restoring sav_path.",
        ),
    ) -> dict:
        """Manage one visible GUI job on this MCP server's configured product.

        A job is one GUI instance plus one entry run. Use the same MCP session
        for every action: the job lives in server memory, so a restart makes its
        job_id unusable. For unfamiliar engine commands or FISH, use
        itasca_query_doc and itasca_browse_doc for the selected product and
        version. For case scripts and prior run evidence, use
        itasca_personal_search and itasca_case_list.

        Sequence: open -> run -> status (repeat) -> close. A run needs the job's
        state to be 'ready', so solve and render are two open/run/close cycles
        rather than one. An observation timeout does not fail the job: the
        runner resumes watching the same bridge task until it reaches a terminal
        status, then exports.

        While a case runs, use status, or interrupt through
        itasca_interrupt_task with the task_id from the receipt. Close preserves
        a reused GUI and closes only the GUI this job started. Close can leave
        the job in a 'close_pending' state; call close again to finish, or
        status to inspect it.
        """
        nonlocal current
        discard_unsaved, keep_gui_open, save_project, save_model = (
            discard_unsaved is True, keep_gui_open is True, save_project is True, save_model is True
        )
        async with lock:
            try:
                if action in {"open", "run", "execute_code", "plot_sav"}:
                    from itasca_geolab.code.dual_host_lock import assert_host_lock_available
                    assert_host_lock_available(scope=f"gui_job:{action}")
                if action == "open":
                    if current and current.state != "closed":
                        raise RuntimeError("Close the current job first")
                    open_t0 = _timing_clock()
                    root = Path(work_dir or "")
                    if not root.is_absolute() or not root.is_dir() or any(c in str(root) for c in "'\"\r\n"):
                        raise ValueError("work_dir must be an existing absolute directory without quotes")
                    identifier = uuid.uuid4().hex[:12]
                    directory = root / f"itasca-job-{identifier}"
                    directory.mkdir()
                    url = get_bridge_config().url
                    route = await (
                        prepare_gui(url, live_plot_preset=live_plot_preset)
                        if live_plot_preset is not None
                        else prepare_gui(url)
                    )
                    if not route or not route["instance"].get("instance_id") or not route["instance"].get("pid"):
                        raise RuntimeError("No supported local GUI route with a verifiable instance")
                    current = Job(identifier, url, route, directory, job_type=job_type, live_plot_preset=live_plot_preset)
                    current.timings["open_ms"] = round(max(0.0, (_timing_clock() - open_t0) * 1000.0), 2)
                    current.timings["open_breakdown"] = dict((route or {}).get("timings") or {})
                    _emit_live_gui_span(current, phase="open_gui", duration_ms=current.timings["open_ms"], breakdown=current.timings.get("open_breakdown"))
                    _write_progress(current, status="ready", detail="gui opened")
                else:
                    if action == "status" and not job_id and current is not None:
                        job_id = current.id
                    if current is None or job_id != current.id:
                        raise RuntimeError("Unknown job_id in this MCP session")
                    if current.state == "close_pending" and action not in {"status", "close"}:
                        raise RuntimeError("Close confirmation is pending; use close or status")
                    if action == "execute_code":
                        sc_t0 = _timing_clock()
                        presentation_repair = (current.state == "presentation_failed" and code and code.strip() == "pass"
                            and front_plot == (current.receipt or {}).get("presentation", {}).get("target"))
                        if current.state not in {"ready", "completed"} and not presentation_repair:
                            raise RuntimeError("Short code requires a ready or completed job")
                        if not code or not code.strip():
                            raise ValueError("code must contain a short Python snippet")
                        if any(c in front_plot for c in "'\"\\\r\n;"):
                            raise ValueError("Invalid target Plot name")
                        from itasca_geolab.case_workflow import preflight
                        preflight(code=code, reserve_hops=False)
                        await _same_instance(current)
                        await _require_idle()
                        sc_prep_t0 = _timing_clock()
                        route = await (
                            prepare_gui(
                                current.url,
                                expected_instance=current.route["instance"],
                                live_plot_preset=current.live_plot_preset,
                            )
                            if current.live_plot_preset is not None
                            else prepare_gui(current.url, expected_instance=current.route["instance"])
                        )
                        sc_prep_ms = round(max(0.0, (_timing_clock() - sc_prep_t0) * 1000.0), 2)
                        if route is None:
                            raise RuntimeError("Could not prepare the job GUI")
                        tool = await mcp.get_tool("itasca_execute_code")
                        if tool is None:
                            raise RuntimeError("The existing execute_code tool is not registered")
                        # Reuse the registered tool directly. The job owns the GUI
                        # preflight and lock, so do not re-enter standalone middleware.
                        current.short_code_executed = True
                        sc_exec_t0 = _timing_clock()
                        result = await tool.run({"code": code, "timeout": code_timeout})
                        sc_exec_ms = round(max(0.0, (_timing_clock() - sc_exec_t0) * 1000.0), 2)
                        payload = result.structured_content
                        if not isinstance(payload, dict) or not isinstance(payload.get("ok"), bool):
                            raise RuntimeError("execute_code returned no valid response envelope")
                        if not payload["ok"]:
                            sc_timing = {
                                "ok": False,
                                "prepare_ms": sc_prep_ms,
                                "exec_ms": sc_exec_ms,
                                "presentation_ms": 0.0,
                                "total_ms": round(max(0.0, (_timing_clock() - sc_t0) * 1000.0), 2),
                            }
                            current.timings["short_codes"].append(sc_timing)
                            return {**payload, "timings": sc_timing}
                        target = front_plot or ("MCP Live Model" if code_restores_model(code) else None)
                        sc_pres_t0 = _timing_clock()
                        if target:
                            post_prep_kwargs = {"expected_instance": current.route["instance"], "front_plot": target, "require_model": True}
                            if current.live_plot_preset is not None:
                                post_prep_kwargs["live_plot_preset"] = current.live_plot_preset
                            presented = await prepare_gui(current.url, **post_prep_kwargs)
                        else:
                            presented = await prepare_gui(current.url, expected_instance=current.route["instance"])
                        sc_pres_ms = round(max(0.0, (_timing_clock() - sc_pres_t0) * 1000.0), 2)
                        if presentation_repair:
                            item = {"pfc2d": "ball", "pfc3d": "ball", "flac3d": "zone active on", "3dec": "block"}[current.route["product"]]
                            await asyncio.sleep(0.25)
                            observed = await inspect_target_plot(item, front_plot, require_model=True)
                            current.receipt.setdefault("presentation_failures", []).append(current.receipt["presentation"])
                            current.receipt["presentation"] = {"state": "visible", "target": front_plot,
                                "repair_only": True, "presented": presented["plot_presentation"], "independent_observation": observed}
                            current.state = "completed"
                            current.error = None
                            current.receipt["state"] = "completed"
                            current.receipt.pop("error", None)
                            (current.directory / "run.json").write_text(json.dumps(current.receipt, ensure_ascii=False, indent=2), encoding="utf-8")
                        sc_timing = {
                            "ok": True,
                            "prepare_ms": sc_prep_ms,
                            "exec_ms": sc_exec_ms,
                            "presentation_ms": sc_pres_ms,
                            "total_ms": round(max(0.0, (_timing_clock() - sc_t0) * 1000.0), 2),
                        }
                        current.timings["short_codes"].append(sc_timing)
                        _write_progress(current, status=current.state, detail="short_code completed")
                        return {**payload, "data": {**current.view(), "execution": payload["data"],
                                                    "plot_presentation": (presented or {}).get("plot_presentation"),
                                                    "step_timings": sc_timing}}
                    elif action == "run":
                        script = Path(entry_script or "")
                        if not script.is_absolute() or script.suffix.lower() != ".py" or not script.is_file():
                            raise ValueError("entry_script must be an existing absolute .py file")
                        if any(c in front_plot for c in "'\"\\\r\n") or not 1 <= timeout_seconds <= 86400:
                            raise ValueError("Invalid plot name or timeout_seconds")
                        from itasca_geolab.case_workflow import preflight
                        admission = preflight(entry_script=str(script), reserve_hops=False)
                        if admission and admission.get("resume_same_instance"):
                            expected = admission["resume_same_instance"]
                            actual = current.route["instance"]
                            native_attached_ready = (
                                admission.get("resume_native_attached") is True
                                and current.state == "ready" and current.route.get("started") is False
                                and current.task_id is None and current.receipt is None
                                and current.case_phase is None and not current.phase_history
                                and not current.short_code_executed
                            )
                            if (actual.get("instance_id") != expected.get("instance_id")
                                    or actual.get("pid") != expected.get("engine_pid")
                                    or not (current.state == "completed" or native_attached_ready)):
                                return {"ok": False, "error": _error_envelope("resume_instance_mismatch",
                                    "3D resume requires the certified existing instance and a completed job or unused native attached job; no restore fallback",
                                    {"dispatched": False})}
                        if admission and admission.get("resume_requires_fresh_instance") and not (
                            current.state == "ready" and current.route.get("started") is True
                            and current.task_id is None and current.receipt is None
                            and current.case_phase is None and not current.phase_history
                            and not current.short_code_executed
                        ):
                            return {"ok": False, "error": _error_envelope(
                                "resume_requires_fresh_instance",
                                "Resume requires a fresh job-owned GUI instance with no previous execution. "
                                "Save/close the current job, then open a new job and use its job_id. "
                                "Never resubmit an uncertain prior task.",
                                {"dispatched": False, "job": current.view(),
                                 "required_actions": ["save_and_close", "open_fresh_gui", "run_resume_plan"]},
                            )}
                        if current.state != "ready" and not (
                            current.state == "completed" and admission and admission.get("kind") == "module"
                        ):
                            raise RuntimeError("Job is not ready for submission; only admitted module stages can follow completion")
                        await _same_instance(current)
                        await _require_idle()
                        if current.state == "completed":
                            current.phase_history.append({
                                "task_id": current.task_id, "case_phase": current.case_phase,
                                "receipt": current.receipt, "state": current.state,
                            })
                            (current.directory / f"phase-{len(current.phase_history)}.json").write_text(
                                json.dumps(current.phase_history[-1], ensure_ascii=False, indent=2), encoding="utf-8")
                            current.task_id = None
                            current.receipt = None
                            current.error = None
                        if admission and admission.get("kind") == "module":
                            # Bind the view to this phase before scheduling its runner.
                            # Otherwise view() can read the preceding run.json and
                            # misreport its task_id while the new submission is pending.
                            current.receipt = {"script": str(script), "case_workflow": admission,
                                               "steps": {}, "state": "dispatching"}
                            (current.directory / "run.json").write_text(
                                json.dumps(current.receipt, ensure_ascii=False, indent=2), encoding="utf-8")
                        if live_plot_preset is not None:
                            current.live_plot_preset = None if live_plot_preset == "none" else live_plot_preset
                        elif current.live_plot_preset is None and not admission and str((current.route or {}).get("product", "")).lower() in {"pfc3d", "pfc2d", "flac3d"}:
                            _stxt = script.read_text(encoding="utf-8", errors="replace").lower() if script.is_file() else ""
                            if "model solve" in _stxt or "model cycle" in _stxt:
                                current.live_plot_preset = "3cloud"
                        if current.live_plot_preset == "3cloud":
                            await prepare_gui(
                                current.url,
                                expected_instance=current.route["instance"],
                                front_plot=front_plot or "MCP Live Model",
                                live_plot_preset="3cloud",
                            )
                        current.state = "running"
                        _write_progress(current, status="running", detail=str(script))
                        if admission:
                            current.case_phase = admission["phase"]
                            current.runner = asyncio.create_task(_execute_case(mcp, current, script, admission, front_plot))
                        else:
                            current.runner = asyncio.create_task(_execute(current, script, front_plot, timeout_seconds))
                    elif action == "plot_sav":
                        if current.state not in {"ready", "completed"}:
                            raise RuntimeError("plot_sav requires a ready or completed job")
                        sav_file = Path(sav_path or "")
                        if not sav_file.is_absolute() or not sav_file.is_file():
                            raise ValueError("sav_path must be an existing absolute .sav file")
                        sav_case_root = str(sav_file.parent.resolve())
                        if current.case_root is not None and current.case_root != sav_case_root:
                            raise RuntimeError("Single-GUI case mutex (C43): close current job before restoring a different case .sav")
                        current.case_root = sav_case_root
                        await _same_instance(current)
                        await _require_idle()
                        effective_preset = live_plot_preset or current.live_plot_preset or "3cloud"
                        current.live_plot_preset = effective_preset
                        target_plot = front_plot or "MCP Live Model"
                        _write_progress(current, status="gui_plotting", detail=str(sav_file), extra={"export_path": export_path})
                        from ..case_workflow import build_hybrid_postsolve_commands
                        cmds = build_hybrid_postsolve_commands(
                            str(sav_file),
                            plot_name=target_plot,
                            preset=effective_preset,
                            export_path=export_path,
                        )
                        tool = await mcp.get_tool("itasca_execute_code")
                        if tool is None:
                            raise RuntimeError("The existing execute_code tool is not registered")
                        py_code = "import itasca\nfor _c in " + repr(cmds) + ":\n    itasca.command(_c)\n"
                        result = await tool.run({"code": py_code, "timeout": min(20, max(10, code_timeout))})
                        payload = result.structured_content
                        if not isinstance(payload, dict) or not payload.get("ok"):
                            _write_progress(current, status="failed", detail=str((payload or {}).get("error") or "plot_sav failed"))
                            await _notify_desktop(f"Itasca {current.route['product'].upper()} 绘图失败", f"Job {current.id} plot_sav failed")
                            raise RuntimeError("Hybrid plot_sav execution failed: " + json.dumps(payload, ensure_ascii=False))
                        await prepare_gui(
                            current.url,
                            expected_instance=current.route["instance"],
                            front_plot=target_plot,
                            require_model=True,
                            live_plot_preset=effective_preset,
                        )
                        current.state = "completed"
                        _write_progress(current, status="completed", detail="hybrid plot_sav completed", extra={"sav_path": str(sav_file), "export_path": export_path})
                        await _notify_desktop(f"Itasca {current.route['product'].upper()} 出图完成", f"Job {current.id} plot_sav completed")
                        return {**payload, "data": {**current.view(), "sav_path": str(sav_file), "export_path": export_path, "plot": target_plot}}
                    elif action == "close" and current.state != "closed":
                        from .job_close import handle_close_action
                        early = await handle_close_action(
                            mcp=mcp, current=current, job_type=job_type,
                            discard_unsaved=discard_unsaved, save_before_close=save_before_close,
                            save_mode=save_mode, save_model=save_model,
                            save_project=save_project, keep_gui_open=bool(keep_gui_open),
                        )
                        if early is not None:
                            return early
                return {"ok": True, "data": current.view()}
            except Exception as exc:
                return {"ok": False, "error": _error_envelope(
                    "gui_job_failed", str(exc) or type(exc).__name__,
                    {"job": current.view() if current else None, "action": action})}

    return lambda: current is not None and current.state != "closed"


# Re-export sliced submodules at bottom so gui_job remains the single monkeypatch surface.
from .job_state import (  # noqa: E402, F401
    Job,
    _emit_live_gui_span,
    _finalize_close_timings,
    _write_progress,
)
from .job_runner import (  # noqa: E402, F401
    _await_release,
    _check_released,
    _execute,
    _execute_case,
    _notify_desktop,
    _observe,
    _require_idle,
    _same_instance,
)
