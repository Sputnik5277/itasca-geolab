"""Graceful/discard GUI close & release reconciliation handler sliced from gui_job.py."""
from __future__ import annotations

import os
import shutil
import uuid
from pathlib import Path
from typing import Any

from . import gui_job as _gj
from .job_helpers import (
    _error_envelope,
    _stop_result_payload,
    _stop_success_evidence,
    _wait_timeout_evidence,
    should_dispatch_gui_stop,
)


async def handle_close_action(
    *,
    mcp: Any,
    current: Any,
    job_type: str,
    discard_unsaved: bool,
    save_before_close: bool | None,
    save_mode: str,
    save_model: bool,
    save_project: bool,
    keep_gui_open: bool,
) -> dict[str, Any] | None:
    """Execute action=='close' lifecycle; returns error/early dict or None to fall through to ok view."""
    close_t0 = _gj._timing_clock()
    effective_type = job_type if job_type != "auto" else current.job_type
    want_save = (effective_type == "case" and not discard_unsaved) or save_before_close is True
    want_discard = bool(discard_unsaved or effective_type == "test" or save_mode == "discard_test")
    if save_before_close is True and (discard_unsaved or effective_type == "test" or save_mode == "discard_test"):
        raise ValueError("Conflicting F-6 close policy: save_before_close=True cannot combine with test or discard_unsaved")
    if (save_before_close is False or save_mode == "discard_test") and effective_type == "case":
        raise ValueError("Conflicting F-6 close policy: case job requires saving unless explicitly overridden")
    if (save_model or save_project) and (want_discard or not current.route["started"]):
        raise ValueError("Saving requires a job-owned GUI and graceful close")
    if want_save and not current.route["started"]:
        raise ValueError("Saving requires a job-owned GUI and graceful close")
    has_exec_tool = False
    try:
        has_exec_tool = (await mcp.get_tool("itasca_execute_code")) is not None
    except Exception:
        has_exec_tool = False
    auto_save_project = bool(
        save_mode == "save_project"
        and not want_discard
        and not save_model
        and not save_project
        and not want_save
        and current.route.get("started")
        and has_exec_tool
    )
    eff_save_model = bool(save_model or (want_save and not current.saved_model))
    eff_save_project = bool(save_project or ((want_save or auto_save_project) and not current.saved_project))
    prj_suffix = (
        "p3prj"
        if (auto_save_project and current.route.get("product") == "pfc3d")
        else "prj"
    )
    close_policy = (
        "case_save_graceful" if (want_save or eff_save_model or eff_save_project)
        else ("test_discard" if want_discard else "auto_graceful")
    )
    if current.close_evidence is None:
        if current.state == "running":
            raise RuntimeError("Job is still running")
        try:
            await _gj._same_instance(current)
        except RuntimeError:
            try:
                release = await _gj._await_release(
                    current.route["instance"]["pid"], current.route["port"], 5,
                )
            except Exception as exc:
                return {"ok": False, "error": _error_envelope(
                    "close_release_unconfirmed",
                    str(exc) or type(exc).__name__,
                    {"job": current.view(), "probe_failed": True},
                )}
            if release is None:
                return {"ok": False, "error": _error_envelope(
                    "close_release_unconfirmed",
                    "Original GUI release was not confirmed; no release evidence was obtained",
                    {"job": current.view(), "release": None},
                )}
            if release["pid_alive"] or release["port_listening"]:
                return {"ok": False, "error": _error_envelope(
                    "close_release_unconfirmed",
                    "Original GUI PID is alive or the product port is still occupied",
                    {"job": current.view(), "release": release},
                )}
            current.close_evidence = {
                "Product": current.route["product"],
                "Reconciled": True,
                "StopDispatched": False,
                "OwnsGui": bool(current.route["started"]),
                "PreviousState": current.state,
                "Probe": release,
            }
            current.state = "closed"
            _gj._finalize_close_timings(current, close_t0)
            return {"ok": True, "data": current.view()}
        else:
            await _gj._require_idle()
        allow_stop, stop_guard_reason = should_dispatch_gui_stop(
            current.route, keep_gui_open=bool(keep_gui_open)
        )
        if allow_stop:
            for enabled, kind, suffix in (
                (eff_save_model, "model", "sav"),
                (eff_save_project, "project", prj_suffix),
            ):
                if not enabled:
                    continue
                target = current.directory / f"close-{uuid.uuid4().hex[:12]}.{suffix}"
                if target.exists() or target.is_symlink():
                    raise RuntimeError(f"{kind.capitalize()} save target already exists")
                command = f"{kind} save '{target.as_posix()}'"
                tool = await mcp.get_tool("itasca_execute_code")
                if tool is None:
                    raise RuntimeError("The existing execute_code tool is not registered")
                saved = await tool.run({
                    "code": f"import itasca\nitasca.command({command!r})",
                    "timeout": 20,
                })
                if (not isinstance(saved.structured_content, dict)
                        or not saved.structured_content.get("ok")
                        or not target.is_file() or not target.stat().st_size):
                    raise RuntimeError(f"{kind.capitalize()} save was not confirmed; GUI was not closed")
                if kind == "model":
                    current.saved_model = str(target)
                else:
                    current.saved_project = str(target)
                    if suffix == "prj" and current.route.get("product") == "pfc3d":
                        p3prj_copy = target.with_suffix(".p3prj")
                        if not p3prj_copy.exists():
                            shutil.copyfile(target, p3prj_copy)
            if want_discard:
                if current.state not in {"ready", "completed", "failed", "presentation_failed"}:
                    raise RuntimeError("Discard requires a ready, completed, failed, or presentation_failed job")
                if current.state == "completed" and discard_unsaved:
                    if not (current.directory / "run.json").is_file():
                        raise RuntimeError("Discard requires a completed job with verified artifacts")
                    if current.case_phase == "render":
                        final_png = current.directory / "final.png"
                        if not final_png.is_file() or not final_png.stat().st_size:
                            raise RuntimeError("Discard requires a completed render job with verified image")
            powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            stop_started = _gj._monotonic()
            try:
                stop_output = await _gj._run(
                    str(powershell), "-NoProfile", "-NonInteractive", "-File",
                    str(_gj.HELPERS / "stop_itasca_mcp_gui.ps1"), "-Product", current.route["product"],
                    "-ExpectedPid", str(current.route["instance"]["pid"]),
                    "-KeepOrphans",
                    # Discard may only dismiss the 'Save changes?' box of THIS pid (ExpectedPid above);
                    # without want_discard the close stays graceful-only and touches no dialog.
                    *(("-DialogAction", "Discard") if want_discard else ("-GracefulOnly",)),
                    timeout=30,
                )
            except RuntimeError as exc:
                if want_discard:
                    raise
                evidence = _wait_timeout_evidence(
                    str(exc), current.route["product"], current.route["port"],
                    current.route["instance"]["pid"],
                )
                if evidence is None:
                    raise
                current.close_evidence = evidence
                current.state = "close_pending"
                elapsed = _gj._monotonic() - stop_started
                probe_timeout = min(5.0, max(0.0, 30 - elapsed))
                release = None
                if probe_timeout:
                    try:
                        release = await _gj._await_release(
                            current.route["instance"]["pid"],
                            current.route["port"], probe_timeout,
                        )
                    except Exception:
                        release = None
                    if release and not release["pid_alive"] and not release["port_listening"]:
                        current.close_evidence["Probe"] = release
                        current.close_evidence["Reconciled"] = True
                        current.state = "closed"
                        _gj._finalize_close_timings(current, close_t0)
                        _gj._write_progress(current, status="closed", detail="gui closed")
                        return {"ok": True, "data": current.view()}
                return {"ok": False, "error": _error_envelope(
                    "close_wait_timeout",
                    "GUI close is waiting; use close again for a bounded read-only release check",
                    {
                        "job": current.view(), "stop_result": evidence,
                        "release": release, "probe_failed": release is None,
                    },
                )}
            stop_evidence = _stop_success_evidence(
                stop_output, current.route["product"], current.route["port"],
                current.route["instance"]["pid"],
            )
            if stop_evidence is not None:
                current.close_evidence = {**stop_evidence, "ClosePolicy": close_policy}
            else:
                elapsed = _gj._monotonic() - stop_started
                probe_timeout = min(5.0, max(0.0, 30 - elapsed))
                release = None
                if probe_timeout:
                    try:
                        release = await _gj._await_release(
                            current.route["instance"]["pid"],
                            current.route["port"], probe_timeout,
                        )
                    except Exception:
                        release = None
                confirmed = bool(release) and not release["pid_alive"] and not release["port_listening"]
                current.close_evidence = {
                    "Product": current.route["product"],
                    "Reconciled": confirmed,
                    "StopDispatched": True,
                    "ClosePolicy": close_policy,
                    "PreviousState": current.state,
                    "StopResult": _stop_result_payload(stop_output),
                    "Probe": release,
                }
                if not confirmed:
                    current.state = "close_pending"
                    return {"ok": False, "error": _error_envelope(
                        "close_release_unconfirmed",
                        "Stop helper reported success but release evidence was insufficient",
                        {
                            "job": current.view(),
                            "stop_result": current.close_evidence["StopResult"],
                            "release": release,
                            "probe_failed": release is None,
                        },
                    )}
        current.state = "closed"
        _gj._finalize_close_timings(current, close_t0)
        _gj._write_progress(current, status="closed", detail="gui closed")
    else:
        try:
            release = await _gj._await_release(
                current.route["instance"]["pid"], current.route["port"], 5,
            )
        except Exception as exc:
            return {"ok": False, "error": _error_envelope(
                "close_release_unconfirmed",
                str(exc) or type(exc).__name__,
                {"job": current.view(), "probe_failed": True},
            )}
        if not release or release["pid_alive"] or release["port_listening"]:
            return {"ok": False, "error": _error_envelope(
                "close_release_unconfirmed",
                "Original GUI and port release were not confirmed",
                {"job": current.view(), "release": release, "probe_failed": release is None},
            )}
        current.close_evidence["Probe"] = release
        current.close_evidence["Reconciled"] = True
        current.state = "closed"
        _gj._finalize_close_timings(current, close_t0)
        _gj._write_progress(current, status="closed", detail="gui closed")
    return None
