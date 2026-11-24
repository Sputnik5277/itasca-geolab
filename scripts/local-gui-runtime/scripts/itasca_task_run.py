"""Run one GUI task with the plot guaranteed to stay in front.

Why this exists
---------------
Two failures kept repeating:

* the viewer showed "[select content]" instead of the plot after a run,
* the plot was not on screen at all while the run was cycling.

Both come from the same place: opening a data file pushes the plot into the
hidden 'DOOM' container, and nothing puts it back. Probes with
``itasca_execute_code`` cannot fix this mid-run either - the project's own
guidance forbids probing a running task (it crashed PFC2D on 2026-11-02).

So the order here is fixed:

    plot front  ->  submit task  ->  poll (front case plot live)  ->  plot front (case)  ->  export

Usage
-----
    python itasca_task_run.py --port 9014 --product pfc2d ^
        --script D:/x/run.py --export D:/x/final.png

    # case scripts build their own plots; bring the important one forward too
    python itasca_task_run.py --port 9014 --product pfc2d ^
        --script D:/x/run.py --front-plot "PFC2D Combined"

    # resume observing an already-submitted task; no resubmission, no opening
    # front, and the timeout budget does not apply to the resumed observation.
    # The prior receipt for the same task is updated in place, keeping the
    # whole run traceable from submission to the final export.
    python itasca_task_run.py --port 9014 --product pfc2d ^
        --script D:/x/run.py --resume-task <bridge-task-id> --export D:/x/final.png

Exit codes:
    0 = task completed, plot visible, bitmap written
    1 = task failed or interrupted, task not found, status query failed,
        or the final export failed
    2 = the observation budget ran out before a terminal status; the receipt
        keeps the Bridge task ID and last status so the same task can be
        observed again with --resume-task
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from time import perf_counter as _wall_clock
import urllib.error
import urllib.request

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from itasca_plot_front import FRONT_CODE, PLOT_ITEM, PLOT_NAME, _python  # noqa: E402

TERMINAL = {"completed", "failed", "interrupted", "not_found"}


def _read_health(port: int) -> dict | None:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as response:
        health = json.load(response)
        return health if isinstance(health, dict) else None


async def bridge_health(port: int) -> dict | None:
    try:
        return await asyncio.to_thread(_read_health, port)
    except (OSError, ValueError, urllib.error.URLError):
        return None


def _health_failure(health: dict | None, instance_id: str | None) -> str | None:
    if not health:
        return "Bridge health check was unavailable"
    actual = (health.get("instance") or {}).get("instance_id")
    if not instance_id:
        return "Bridge instance identity was not recorded for this run"
    if actual != instance_id:
        return "Bridge instance changed"
    return None


# Like FRONT_CODE, but never creates the plot and never calls cross-thread
# `plot '<name>' current` (which mutates Qt DockWidgets from a worker thread
# and triggers Qt5Core.dll 0xc0000005 crashes at closeout).
FRONT_NAMED_CODE = '''
import json as _json

NAME = __NAMEREPR__


def _front():
    try:
        import itasca_mcp_bridge.console.project_files as pf

        reg = pf._get_registrar()
        try:
            reg._connect_editor()
        except Exception:
            pass
        app = reg._widgets.QApplication.instance()
    except Exception as exc:
        print("PLOT_FRONT " + _json.dumps(
            {"name": NAME, "visible": False, "error": "no QApplication: %s" % exc}))
        return

    restored = False
    error = ""
    target = None
    for _ in range(6):
        app.processEvents()
    for widget in app.topLevelWidgets():
        try:
            if hasattr(widget, "onShowPlot"):
                target = widget
                break
        except Exception:
            continue
    if target is None:
        error = "no top-level widget exposes onShowPlot"
    else:
        try:
            target.onShowPlot(NAME, 0)
            restored = True
        except Exception as first:
            try:
                target.onShowPlot(NAME)
                restored = True
            except Exception as second:
                error = "%s | %s" % (first, second)
    for _ in range(12):
        app.processEvents()

    visible = False
    docks = []
    for widget in app.allWidgets():
        try:
            if widget.metaObject().className().endswith("ItascaDockWidget"):
                title = str(widget.windowTitle())
                shown = bool(widget.isVisible())
                docks.append([title, shown])
                if title == NAME and shown:
                    visible = True
        except Exception:
            continue
    print("PLOT_FRONT " + _json.dumps({
        "name": NAME, "state": "EXISTS", "restored": restored,
        "visible": visible, "error": error, "docks": docks}))


_front()
'''


def _text(result) -> str:
    parts = []
    for item in getattr(result, "content", []) or []:
        chunk = getattr(item, "text", None)
        if chunk is not None:
            parts.append(chunk)
    return "\n".join(parts)


async def call(session, tool: str, args: dict) -> dict:
    result = await session.call_tool(tool, args)
    raw = _text(result)
    try:
        parsed = json.loads(raw)
    except Exception:
        parsed = {"raw": raw}
    return {"is_error": bool(getattr(result, "isError", False)), "data": parsed}


def payload_of(step: dict) -> dict:
    outer = step.get("data") or {}
    return outer.get("data") or {}


def plot_state_of(step: dict) -> dict | None:
    inner = payload_of(step)
    output = str(inner.get("output") or "")
    for line in output.splitlines():
        if line.startswith("PLOT_FRONT "):
            try:
                return json.loads(line[len("PLOT_FRONT "):])
            except Exception:
                return None
    return None


def _resume_summary(args) -> dict:
    """Load the phase-one receipt of the same task so the resume updates it."""
    if not args.json_out or not os.path.isfile(args.json_out):
        return {}
    try:
        with open(args.json_out, encoding="utf-8") as handle:
            prior = json.load(handle)
    except (OSError, ValueError):
        return {}
    if not isinstance(prior, dict) or prior.get("task_id") != args.resume_task:
        return {}
    prior.setdefault("steps", {})
    steps = prior["steps"]
    if isinstance(steps.get("status"), dict):
        steps["status_before_resume"] = steps.pop("status")
    if isinstance(steps.get("plot_live"), dict):
        steps["plot_live_before_resume"] = steps.pop("plot_live")
    prior.pop("observation", None)
    prior.pop("task_status", None)
    return prior


async def front(session, product: str) -> dict:
    code = FRONT_CODE.replace("__NAME__", PLOT_NAME).replace("__ITEM__", PLOT_ITEM[product])
    step = await call(session, "itasca_execute_code", {"code": code, "timeout": 20})
    return {"step": step, "plot": plot_state_of(step)}


async def front_named(session, name: str) -> dict:
    """Bring a case script's own plot forward; never creates it."""
    code = FRONT_NAMED_CODE.replace("__NAMEREPR__", repr(name))
    step = await call(session, "itasca_execute_code", {"code": code, "timeout": 20})
    return {"step": step, "plot": plot_state_of(step)}


async def final_export(session, args, plot_name: str) -> tuple[dict, str | None]:
    target = os.path.abspath(args.export).replace("\\", "/")
    code = (
        "import itasca\n"
        f"itasca.command(\"plot '{plot_name}' export bitmap filename '{target}'\")\n"
        + "print('EXPORT_DONE')\n"
    )
    exported = await call(session, "itasca_execute_code", {"code": code, "timeout": 20})
    size = os.path.getsize(target) if os.path.exists(target) else 0
    record = {
        "path": target,
        "bytes": size,
        "is_error": exported["is_error"],
        "plot_name": plot_name,
    }
    if size == 0 or exported["is_error"] or not payload_of(exported):
        return record, "final bitmap export failed or was empty"
    return record, None


async def _present_terminal(
    session, args, summary: dict, write_receipt, instance_id: str | None
) -> int:
    """Decoupled post-solve presentation: skip risky live-plot switches unless requested."""
    if (summary.get("solver") or {}).get("completed"):
        summary["state"] = "completed"

    def failed(step: str, reason: str) -> int:
        summary["presentation"] = {
            "status": "failed",
            "step": step,
            "reason": reason,
        }
        summary["acceptance"] = {"accepted": False, "reason": reason}
        write_receipt()
        return 1

    def warn_front(step: str, reason: str) -> int:
        summary["presentation"] = {
            "status": "warning",
            "step": step,
            "reason": reason,
        }
        summary.setdefault("warnings", []).append({"step": step, "reason": reason})
        summary["acceptance"] = {"accepted": True, "warning": reason}
        summary["state"] = "completed"
        write_receipt()
        return 0

    if not args.front_plot and not args.export:
        summary["presentation"] = {
            "status": "skipped",
            "step": "final_plot_front",
            "reason": "skipped post-solve MCP Live Model fronting when neither --front-plot nor --export is requested",
        }
        summary["acceptance"] = {"accepted": True}
        summary["state"] = "completed"
        write_receipt()
        return 0

    front_fail = warn_front if not args.export else failed
    failure = _health_failure(await bridge_health(args.port), instance_id)
    if failure:
        return front_fail("bridge_health_before_final_front", failure)

    plot_name = args.front_plot or PLOT_NAME
    front_key = "plot_case" if args.front_plot else "plot_after"
    try:
        if args.front_plot:
            attempt = await front_named(session, plot_name)
        else:
            attempt = await front(session, args.product)
    except Exception as exc:
        return front_fail("final_plot_front", str(exc) or type(exc).__name__)

    plot = attempt["plot"] or {}
    summary["steps"][front_key] = plot
    if not plot.get("visible"):
        default_reason = "case plot was not visible" if args.front_plot else "MCP Live Model was not visible"
        return front_fail(
            "final_plot_front", str(plot.get("error") or default_reason)
        )

    if not args.export:
        summary["presentation"] = {
            "status": "completed",
            "step": "final_plot_front",
        }
        summary["acceptance"] = {"accepted": True}
        summary["state"] = "completed"
        return 0

    failure = _health_failure(await bridge_health(args.port), instance_id)
    if failure:
        return failed("bridge_health_before_final_export", failure)
    try:
        export_record, failure = await final_export(session, args, plot_name)
    except Exception as exc:
        return failed("final_export", str(exc) or type(exc).__name__)
    summary["export"] = export_record
    if failure:
        return failed("final_export", failure)
    summary["presentation"] = {
        "status": "completed",
        "step": "final_export",
    }
    summary["acceptance"] = {"accepted": True}
    summary["state"] = "completed"
    return 0


async def run(args) -> int:
    t_runner0 = _wall_clock()
    bridge = f"http://127.0.0.1:{args.port}"
    params = StdioServerParameters(
        command=_python(),
        args=["-m", "itasca_personal.server", "--bridge-url", bridge],
        env={**os.environ, "ITASCA_MCP_BRIDGE_URL": bridge, "PYTHONIOENCODING": "utf-8", "ITASCA_DYNAMIC_TOOL_VISIBILITY": "0"},
    )
    script = os.path.abspath(args.script).replace("\\", "/")
    instance_id = getattr(args, "bridge_instance_id", "")
    summary: dict = {
        "product": args.product,
        "port": args.port,
        "script": script,
        "steps": {},
    }
    if args.resume_task:
        prior = _resume_summary(args)
        if prior:
            summary = prior
        summary["task_id"] = args.resume_task
    timings: dict = dict(summary.get("timings") or {})
    timings.setdefault("mcp_connect_ms", 0.0)
    timings.setdefault("preflight_ms", 0.0)
    timings.setdefault("submit_ms", 0.0)
    timings.setdefault("solve_ms", 0.0)
    timings.setdefault("bridge_elapsed_ms", None)
    timings.setdefault("presentation_ms", 0.0)
    timings["total_runner_ms"] = 0.0
    exit_code = 0

    def write_receipt():
        timings["total_runner_ms"] = round((_wall_clock() - t_runner0) * 1000.0, 2)
        summary["timings"] = dict(timings)
        if args.json_out:
            directory = os.path.dirname(os.path.abspath(args.json_out))
            os.makedirs(directory, exist_ok=True)
            tmp = args.json_out + ".tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(summary, handle, ensure_ascii=False, indent=2)
            os.replace(tmp, args.json_out)

    t_conn0 = _wall_clock()
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            timings["mcp_connect_ms"] = round((_wall_clock() - t_conn0) * 1000.0, 2)

            task_id = args.resume_task
            if task_id:
                t_pre0 = _wall_clock()
                summary["task_id"] = task_id
                instance_id = instance_id or summary.get("bridge_instance_id")
                if instance_id:
                    summary["bridge_instance_id"] = instance_id
                    summary["bridge_instance_id_role"] = "expected"
                timings["preflight_ms"] = round((_wall_clock() - t_pre0) * 1000.0, 2)
                write_receipt()
            else:
                t_pre0 = _wall_clock()
                health = await bridge_health(args.port)
                if instance_id:
                    summary["bridge_instance_id"] = instance_id
                    summary["bridge_instance_id_role"] = "expected"
                identity_failure = _health_failure(health, instance_id)
                if identity_failure and instance_id:
                    summary["error"] = identity_failure
                    summary["presentation"] = {
                        "status": "failed",
                        "step": "bridge_health_before_submit",
                        "reason": identity_failure,
                    }
                    summary["acceptance"] = {"accepted": False, "reason": identity_failure}
                    timings["preflight_ms"] = round((_wall_clock() - t_pre0) * 1000.0, 2)
                    write_receipt()
                    return 1
                if not instance_id:
                    instance_id = (health or {}).get("instance", {}).get("instance_id")
                    if not instance_id:
                        summary["error"] = "Bridge instance identity was not available before submission"
                        timings["preflight_ms"] = round((_wall_clock() - t_pre0) * 1000.0, 2)
                        write_receipt()
                        return 1
                summary["bridge_instance_id"] = instance_id
                summary["bridge_instance_id_role"] = "observed_before_submit"
                write_receipt()

                pre = await front(session, args.product)
                summary["steps"]["plot_before"] = pre["plot"]
                timings["preflight_ms"] = round((_wall_clock() - t_pre0) * 1000.0, 2)
                if not (pre["plot"] or {}).get("visible"):
                    summary["error"] = "MCP Live Model was not visible; task was not submitted"
                    write_receipt()
                    return 1

                t_sub0 = _wall_clock()
                submitted = await call(
                    session, "itasca_execute_task",
                    {"entry_script": script, "description": args.description},
                )
                timings["submit_ms"] = round((_wall_clock() - t_sub0) * 1000.0, 2)
                summary["steps"]["submit"] = payload_of(submitted)
                task_id = payload_of(submitted).get("task_id")
                if not task_id:
                    summary["error"] = "execute_task returned no task_id"
                    write_receipt()
                    print(json.dumps(summary, ensure_ascii=False, indent=2))
                    return 1
                summary["task_id"] = task_id
                write_receipt()

            status = ""
            live_front = {"attempts": 0, "elapsed": None, "visible": False, "plot": None}
            started = time.time()
            t_solve0 = _wall_clock()
            while True:
                if (
                    args.front_plot
                    and not live_front["visible"]
                    and live_front["attempts"] < args.front_tries
                    and time.time() - started >= args.front_at
                ):
                    live_front["attempts"] += 1
                    attempt = await front_named(session, args.front_plot)
                    live_front["elapsed"] = round(time.time() - started, 2)
                    live_front["plot"] = attempt["plot"]
                    live_front["visible"] = bool((attempt["plot"] or {}).get("visible"))
                polled = await call(
                    session, "itasca_check_task_status",
                    {"task_id": task_id, "wait_seconds": 20, "limit": 200},
                )
                envelope = polled.get("data") or {}
                error = envelope.get("error") if isinstance(envelope.get("error"), dict) else None
                if polled.get("is_error") or envelope.get("ok") is not True:
                    if error is None:
                        error = {"code": "invalid_envelope", "message": "status response was not an ok envelope"}
                    summary["steps"]["status"] = {
                        "task_status": "not_found" if error.get("code") == "not_found" else "unknown",
                        "error": error,
                        "note": "status query failed; the task was not resubmitted",
                    }
                    timings["solve_ms"] = round((_wall_clock() - t_solve0) * 1000.0, 2)
                    exit_code = 1
                    break
                inner = payload_of(polled)
                status = str(inner.get("task_status") or "")
                if status not in TERMINAL and status not in {"pending", "running"}:
                    summary["steps"]["status"] = {
                        "task_status": "unknown",
                        "error": {
                            "code": "unknown_status",
                            "message": f"unrecognized task_status: {status!r}",
                        },
                        "note": "status query failed; the task was not resubmitted",
                    }
                    timings["solve_ms"] = round((_wall_clock() - t_solve0) * 1000.0, 2)
                    exit_code = 1
                    break
                if status in TERMINAL:
                    timings["solve_ms"] = round((_wall_clock() - t_solve0) * 1000.0, 2)
                    if inner.get("elapsed_time") is not None:
                        try:
                            timings["bridge_elapsed_ms"] = round(float(inner["elapsed_time"]) * 1000.0, 2)
                        except (TypeError, ValueError):
                            pass
                    summary["steps"]["status"] = {
                        "task_status": status,
                        "elapsed_time": inner.get("elapsed_time"),
                        "error": inner.get("error"),
                        "result": inner.get("result"),
                    }
                    summary["solver"] = {
                        "status": status,
                        "completed": status == "completed",
                        "task_id": task_id,
                        "receipt_written": True,
                    }
                    write_receipt()
                    break
                if not args.resume_task and time.time() - started > args.timeout:
                    if live_front["attempts"]:
                        summary["steps"]["plot_live"] = live_front
                    summary["steps"]["status"] = {
                        "task_status": status,
                        "note": f"client timeout after {args.timeout}s",
                    }
                    summary["task_status"] = status
                    summary["observation"] = "client_timeout"
                    timings["solve_ms"] = round((_wall_clock() - t_solve0) * 1000.0, 2)
                    write_receipt()
                    print(json.dumps(summary, ensure_ascii=False, indent=2))
                    return 2

            if live_front["attempts"]:
                summary["steps"]["plot_live"] = live_front

            # With --front-plot the case's own plot is the view we want to leave
            # on screen; restoring MCP Live Model first only leaves a stale pane
            # ("Failed to reset") between the two calls.
            if status != "completed":
                exit_code = 1
            else:
                t_pres0 = _wall_clock()
                exit_code = await _present_terminal(
                    session, args, summary, write_receipt, instance_id
                )
                timings["presentation_ms"] = round((_wall_clock() - t_pres0) * 1000.0, 2)

    if status and status != "completed":
        exit_code = 1
    if status == "completed" and not summary.get("presentation"):
        exit_code = 1

    write_receipt()

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return exit_code


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--product", required=True, choices=sorted(PLOT_ITEM))
    parser.add_argument("--script", required=True)
    parser.add_argument("--description", default="task_run")
    parser.add_argument("--export", default="")
    parser.add_argument("--front-plot", default="")
    parser.add_argument("--front-at", type=float, default=15.0)
    parser.add_argument("--front-tries", type=int, default=3)
    parser.add_argument("--json-out", default="")
    parser.add_argument("--timeout", type=int, default=1800)
    parser.add_argument("--resume-task", default="")
    parser.add_argument("--bridge-instance-id", default="")
    args = parser.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
