import importlib.util
import json
import re
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest


def _load_runner():
    path = (Path(__file__).resolve().parents[1]
            / "scripts" / "local-gui-runtime" / "scripts" / "itasca_task_run.py")
    spec = importlib.util.spec_from_file_location("itasca_task_run_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


runner = _load_runner()


def _args(tmp_path, *, timeout=30, front_plot="", resume_task="", export=None):
    return SimpleNamespace(
        port=9014,
        product="pfc3d",
        script=str(tmp_path / "case.py"),
        description="task_run",
        export=str(tmp_path / "final.png") if export is None else export,
        front_plot=front_plot,
        front_at=15.0,
        front_tries=3,
        json_out=str(tmp_path / "run.json"),
        timeout=timeout,
        resume_task=resume_task,
        bridge_instance_id="bridge",
    )


def _patch_runner(monkeypatch, *, statuses, times, submit_id="t1", health_responses=None):
    calls = []

    def envelope(payload, is_error=False):
        content = SimpleNamespace(text=json.dumps(payload))
        return SimpleNamespace(content=[content], isError=is_error)

    class FakeSession:
        def __init__(self, read, write):
            self.read = read
            self.write = write

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc_info):
            return False

        async def initialize(self):
            return None

        async def call_tool(self, tool, args):
            if tool == "itasca_execute_task":
                calls.append(("submit", args))
                return envelope({"ok": True, "data": {"task_id": submit_id, "task_status": "pending"}})
            if tool == "itasca_check_task_status":
                calls.append(("status", args))
                payload = dict(next(statuses))
                return envelope(payload, is_error=bool(payload.pop("__is_error__", False)))
            if tool == "itasca_execute_code":
                calls.append(("code", args))
                match = re.search(r"filename '([^']+)'", str(args.get("code") or ""))
                if match:
                    Path(match.group(1)).write_bytes(b"final-bytes")
                return envelope({"ok": True, "data": {"output": "EXPORT_DONE\n"}})
            raise AssertionError(f"unexpected tool call: {tool}")

    @asynccontextmanager
    async def fake_stdio(params):
        yield None, None

    clock = iter(times)
    terminal_time = times[-1] if times else 0.0

    monkeypatch.setattr(runner, "stdio_client", fake_stdio)
    monkeypatch.setattr(runner, "ClientSession", FakeSession)
    monkeypatch.setattr(runner, "front", AsyncMock(return_value={"step": None, "plot": {"visible": True}}))
    monkeypatch.setattr(runner, "front_named", AsyncMock(return_value={"step": None, "plot": {"visible": True}}))
    healthy = {"instance": {"instance_id": "bridge"}}
    if health_responses is None:
        monkeypatch.setattr(runner, "bridge_health", AsyncMock(return_value=healthy))
    else:
        monkeypatch.setattr(runner, "bridge_health", AsyncMock(side_effect=health_responses))
    def fake_time():
        try:
            return next(clock)
        except StopIteration:
            return terminal_time

    monkeypatch.setattr(runner, "time", SimpleNamespace(time=fake_time))
    return calls


def _receipt(tmp_path):
    return json.loads((tmp_path / "run.json").read_text(encoding="utf-8"))


@pytest.mark.asyncio
async def test_observation_timeout_returns_receipt_with_task_id(monkeypatch, tmp_path):
    statuses = iter([{"ok": True, "data": {"task_status": "running", "elapsed_time": 31.0}}])
    calls = _patch_runner(monkeypatch, statuses=statuses, times=[0.0, 31.0])

    exit_code = await runner.run(_args(tmp_path, timeout=30))

    assert exit_code == 2
    receipt = _receipt(tmp_path)
    assert receipt["task_id"] == "t1"
    assert receipt["task_status"] == "running"
    assert receipt["observation"] == "client_timeout"
    assert receipt["steps"]["status"]["task_status"] == "running"
    assert "client timeout after 30s" in receipt["steps"]["status"]["note"]
    assert [name for name, _ in calls].count("submit") == 1
    assert all(name != "code" for name, _ in calls)
    assert not (tmp_path / "final.png").exists()
    assert receipt["timings"]["solve_ms"] >= 0.0
    assert receipt["timings"]["total_runner_ms"] >= 0.0


@pytest.mark.asyncio
async def test_resume_observes_same_task_past_original_budget(monkeypatch, tmp_path):
    statuses = iter([
        {"ok": True, "data": {"task_status": "running", "elapsed_time": 45.0}},
        {"ok": True, "data": {"task_status": "completed", "result": "done"}},
    ])
    calls = _patch_runner(monkeypatch, statuses=statuses, times=[0.0, 45.0, 45.0])

    exit_code = await runner.run(_args(tmp_path, timeout=30, front_plot="Case Plot", resume_task="t1"))

    assert exit_code == 0
    receipt = _receipt(tmp_path)
    assert receipt["steps"]["status"]["task_status"] == "completed"
    assert receipt["steps"]["plot_live"]["elapsed"] == 45.0
    assert receipt["export"]["bytes"] == len(b"final-bytes")
    assert receipt["solver"] == {
        "status": "completed", "completed": True,
        "task_id": "t1", "receipt_written": True,
    }
    assert receipt["bridge_instance_id"] == "bridge"
    assert receipt["bridge_instance_id_role"] == "expected"
    assert receipt["presentation"] == {"status": "completed", "step": "final_export"}
    assert (tmp_path / "final.png").read_bytes() == b"final-bytes"
    assert all(name != "submit" for name, _ in calls)
    runner.front.assert_not_awaited()
    runner.front_named.assert_awaited()


@pytest.mark.asyncio
async def test_resume_not_found_fails_without_resubmit(monkeypatch, tmp_path):
    statuses = iter([{"ok": False, "error": {"code": "not_found", "message": "Task not found"}}])
    calls = _patch_runner(monkeypatch, statuses=statuses, times=[0.0])

    exit_code = await runner.run(_args(tmp_path, resume_task="gone"))

    assert exit_code == 1
    receipt = _receipt(tmp_path)
    assert receipt["steps"]["status"]["task_status"] == "not_found"
    assert receipt["steps"]["status"]["note"] == "status query failed; the task was not resubmitted"
    assert all(name != "submit" for name, _ in calls)
    assert all(name != "code" for name, _ in calls)
    assert not (tmp_path / "final.png").exists()


@pytest.mark.asyncio
async def test_resume_bridge_error_marks_unknown_without_resubmit(monkeypatch, tmp_path):
    statuses = iter([{"ok": False, "error": {"code": "bridge_unavailable", "message": "down"}}])
    calls = _patch_runner(monkeypatch, statuses=statuses, times=[0.0])

    exit_code = await runner.run(_args(tmp_path, resume_task="t1"))

    assert exit_code == 1
    receipt = _receipt(tmp_path)
    assert receipt["steps"]["status"]["task_status"] == "unknown"
    assert receipt["steps"]["status"]["error"]["code"] == "bridge_unavailable"
    assert all(name != "submit" for name, _ in calls)
    assert not (tmp_path / "final.png").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [
    {"error": {"code": "boom"}},
    {"ok": True, "data": {}},
    {"ok": True, "data": {"task_status": "weird"}},
    {"ok": True, "data": {"task_status": "running"}, "__is_error__": True},
])
async def test_malformed_status_response_fails_without_resubmit(monkeypatch, tmp_path, payload):
    statuses = iter([payload])
    calls = _patch_runner(monkeypatch, statuses=statuses, times=[0.0])

    exit_code = await runner.run(_args(tmp_path, resume_task="t1"))

    assert exit_code == 1
    receipt = _receipt(tmp_path)
    assert receipt["steps"]["status"]["task_status"] == "unknown"
    assert receipt["steps"]["status"]["note"] == "status query failed; the task was not resubmitted"
    assert all(name != "submit" for name, _ in calls)
    assert not (tmp_path / "final.png").exists()


@pytest.mark.asyncio
async def test_resume_updates_prior_receipt_and_preserves_trace(monkeypatch, tmp_path):
    statuses = iter([{"ok": True, "data": {"task_status": "completed"}}])
    calls = _patch_runner(monkeypatch, statuses=statuses, times=[0.0])
    (tmp_path / "run.json").write_text(json.dumps({
        "product": "pfc3d", "port": 9014, "script": "case.py",
        "task_id": "t1", "task_status": "running", "observation": "client_timeout",
        "steps": {
            "plot_before": {"visible": True},
            "submit": {"task_id": "t1"},
            "plot_live": {"attempts": 1, "elapsed": 31.0},
            "status": {"task_status": "running", "note": "client timeout after 30s"},
        },
    }), encoding="utf-8")

    exit_code = await runner.run(_args(tmp_path, timeout=30, resume_task="t1"))

    assert exit_code == 0
    receipt = _receipt(tmp_path)
    assert receipt["steps"]["submit"] == {"task_id": "t1"}
    assert receipt["steps"]["plot_before"] == {"visible": True}
    assert receipt["steps"]["plot_live_before_resume"] == {"attempts": 1, "elapsed": 31.0}
    assert receipt["steps"]["status_before_resume"]["note"] == "client timeout after 30s"
    assert receipt["steps"]["status"]["task_status"] == "completed"
    assert "observation" not in receipt
    assert "task_status" not in receipt
    assert receipt["solver"]["completed"] is True
    assert all(name != "submit" for name, _ in calls)
    assert (tmp_path / "final.png").read_bytes() == b"final-bytes"
    assert receipt["timings"]["total_runner_ms"] >= 0.0
    assert receipt["timings"]["submit_ms"] == 0.0


@pytest.mark.asyncio
async def test_real_failure_is_reported_not_success(monkeypatch, tmp_path):
    statuses = iter([
        {"ok": True, "data": {"task_status": "running"}},
        {"ok": True, "data": {"task_status": "failed", "error": "solver died"}},
    ])
    calls = _patch_runner(monkeypatch, statuses=statuses, times=[0.0, 5.0])

    exit_code = await runner.run(_args(tmp_path, timeout=30))

    assert exit_code == 1
    receipt = _receipt(tmp_path)
    assert receipt["steps"]["status"]["task_status"] == "failed"
    assert receipt["steps"]["status"]["error"] == "solver died"
    assert receipt["solver"] == {
        "status": "failed", "completed": False,
        "task_id": "t1", "receipt_written": True,
    }
    assert "presentation" not in receipt
    assert [name for name, _ in calls].count("submit") == 1
    assert all(name != "code" for name, _ in calls)
    assert not (tmp_path / "final.png").exists()
    assert receipt["timings"]["solve_ms"] >= 0.0
    assert receipt["timings"]["total_runner_ms"] >= 0.0


@pytest.mark.asyncio
@pytest.mark.parametrize("health", [None, {"instance": {"instance_id": "changed"}}])
async def test_terminal_health_failure_skips_presentation_code(monkeypatch, tmp_path, health):
    statuses = iter([
        {"ok": True, "data": {"task_status": "running"}},
        {"ok": True, "data": {"task_status": "completed", "result": "done"}},
    ])
    calls = _patch_runner(
        monkeypatch, statuses=statuses, times=[0.0, 5.0],
        health_responses=[{"instance": {"instance_id": "bridge"}}, health],
    )

    exit_code = await runner.run(_args(tmp_path, timeout=30, front_plot="Case Plot"))

    assert exit_code == 1
    receipt = _receipt(tmp_path)
    assert receipt["solver"]["completed"] is True
    expected_reason = (
        "Bridge health check was unavailable" if health is None else "Bridge instance changed"
    )
    assert receipt["presentation"] == {
        "status": "failed",
        "step": "bridge_health_before_final_front",
        "reason": expected_reason,
    }
    assert receipt["acceptance"] == {
        "accepted": False,
        "reason": receipt["presentation"]["reason"],
    }
    runner.front_named.assert_not_awaited()
    assert all(name != "code" for name, _ in calls)
    assert not (tmp_path / "final.png").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("health", [None, {"instance": {"instance_id": "changed"}}])
async def test_explicit_terminal_identity_mismatch_does_not_submit(monkeypatch, tmp_path, health):
    statuses = iter([{"ok": True, "data": {"task_status": "completed", "result": "unused"}}])
    calls = _patch_runner(
        monkeypatch, statuses=statuses, times=[0.0], health_responses=[health]
    )
    args = _args(tmp_path, timeout=30, front_plot="Case Plot", resume_task="t1")
    args.bridge_instance_id = "bridge"

    exit_code = await runner.run(args)

    assert exit_code == 1
    receipt = _receipt(tmp_path)
    assert receipt["presentation"]["step"] == "bridge_health_before_final_front"
    assert receipt["solver"]["completed"] is True
    assert all(name != "submit" for name, _ in calls)
    assert all(name != "code" for name, _ in calls)


@pytest.mark.asyncio
async def test_submitted_run_records_instance_identity(monkeypatch, tmp_path):
    statuses = iter([
        {"ok": True, "data": {"task_status": "running"}},
        {"ok": True, "data": {"task_status": "completed", "result": "done"}},
    ])
    calls = _patch_runner(monkeypatch, statuses=statuses, times=[0.0, 5.0, 5.0])
    args = _args(tmp_path, timeout=30, front_plot="Case Plot")
    args.bridge_instance_id = ""

    exit_code = await runner.run(args)

    assert exit_code == 0
    receipt = _receipt(tmp_path)
    assert receipt["bridge_instance_id"] == "bridge"
    assert receipt["bridge_instance_id_role"] == "observed_before_submit"
    assert [name for name, _ in calls].count("submit") == 1
    assert receipt["presentation"]["status"] == "completed"


@pytest.mark.asyncio
async def test_expected_instance_mismatch_blocks_initial_front_and_submit(monkeypatch, tmp_path):
    statuses = iter([{"ok": True, "data": {"task_status": "completed", "result": "unused"}}])
    calls = _patch_runner(
        monkeypatch, statuses=statuses, times=[0.0],
        health_responses=[{"instance": {"instance_id": "changed"}}],
    )
    args = _args(tmp_path, timeout=30, front_plot="Case Plot")
    args.bridge_instance_id = "bridge"

    exit_code = await runner.run(args)

    assert exit_code == 1
    receipt = _receipt(tmp_path)
    assert receipt["bridge_instance_id"] == "bridge"
    assert receipt["bridge_instance_id_role"] == "expected"
    assert receipt["presentation"] == {
        "status": "failed",
        "step": "bridge_health_before_submit",
        "reason": "Bridge instance changed",
    }
    assert receipt["acceptance"]["accepted"] is False
    runner.front.assert_not_awaited()
    runner.front_named.assert_not_awaited()
    assert all(name != "submit" for name, _ in calls)
    assert all(name != "code" for name, _ in calls)


@pytest.mark.asyncio
async def test_front_transport_exception_writes_presentation_failure(monkeypatch, tmp_path):
    statuses = iter([
        {"ok": True, "data": {"task_status": "running"}},
        {"ok": True, "data": {"task_status": "completed", "result": "done"}},
    ])
    calls = _patch_runner(monkeypatch, statuses=statuses, times=[0.0, 5.0, 5.0])
    runner.front_named = AsyncMock(side_effect=RuntimeError("front transport down"))

    exit_code = await runner.run(_args(tmp_path, timeout=30, front_plot="Case Plot"))

    assert exit_code == 1
    receipt = _receipt(tmp_path)
    assert receipt["solver"]["completed"] is True
    assert receipt["presentation"] == {
        "status": "failed", "step": "final_plot_front", "reason": "front transport down",
    }
    assert receipt["acceptance"]["accepted"] is False
    assert all(name != "code" for name, _ in calls)
    assert not (tmp_path / "final.png").exists()


@pytest.mark.asyncio
async def test_export_transport_exception_writes_presentation_failure(monkeypatch, tmp_path):
    statuses = iter([
        {"ok": True, "data": {"task_status": "running"}},
        {"ok": True, "data": {"task_status": "completed", "result": "done"}},
    ])
    calls = _patch_runner(monkeypatch, statuses=statuses, times=[0.0, 5.0, 5.0, 5.0])
    monkeypatch.setattr(
        runner, "final_export", AsyncMock(side_effect=RuntimeError("export transport down"))
    )

    exit_code = await runner.run(_args(tmp_path, timeout=30, front_plot="Case Plot"))

    assert exit_code == 1
    receipt = _receipt(tmp_path)
    assert receipt["solver"]["completed"] is True
    assert receipt["presentation"] == {
        "status": "failed", "step": "final_export", "reason": "export transport down",
    }
    assert receipt["acceptance"]["accepted"] is False
    assert all(name != "code" for name, _ in calls)
    assert not (tmp_path / "final.png").exists()


@pytest.mark.asyncio
async def test_final_front_failure_skips_export_but_keeps_completed_solver(monkeypatch, tmp_path):
    statuses = iter([
        {"ok": True, "data": {"task_status": "running"}},
        {"ok": True, "data": {"task_status": "completed", "result": "done"}},
    ])
    calls = _patch_runner(monkeypatch, statuses=statuses, times=[0.0, 5.0])
    runner.front_named = AsyncMock(return_value={"step": None, "plot": {
        "name": "Case Plot", "visible": False, "error": "missing",
    }})

    exit_code = await runner.run(_args(tmp_path, timeout=30, front_plot="Case Plot"))

    assert exit_code == 1
    receipt = _receipt(tmp_path)
    assert receipt["solver"]["completed"] is True
    assert receipt["presentation"] == {
        "status": "failed", "step": "final_plot_front", "reason": "missing",
    }
    assert receipt["acceptance"]["accepted"] is False
    assert all(name != "code" for name, _ in calls)
    assert not (tmp_path / "final.png").exists()


@pytest.mark.asyncio
async def test_completed_front_without_export_is_presentation_complete(monkeypatch, tmp_path):
    statuses = iter([
        {"ok": True, "data": {"task_status": "running"}},
        {"ok": True, "data": {"task_status": "completed", "result": "done"}},
    ])
    calls = _patch_runner(monkeypatch, statuses=statuses, times=[0.0, 5.0])

    exit_code = await runner.run(_args(tmp_path, timeout=30, front_plot="Case Plot", export=""))

    assert exit_code == 0
    receipt = _receipt(tmp_path)
    assert receipt["solver"]["completed"] is True
    assert receipt["presentation"] == {"status": "completed", "step": "final_plot_front"}
    assert "export" not in receipt
    assert [name for name, _ in calls].count("submit") == 1
    assert all(name != "code" for name, _ in calls)
    for k in ("mcp_connect_ms", "preflight_ms", "submit_ms", "solve_ms", "presentation_ms", "total_runner_ms"):
        assert k in receipt["timings"]
        assert receipt["timings"][k] is None or isinstance(receipt["timings"][k], (int, float))
    assert receipt["timings"]["total_runner_ms"] >= 0.0


@pytest.mark.asyncio
async def test_post_solve_without_front_plot_or_export_skips_live_front(monkeypatch, tmp_path):
    statuses = iter([
        {"ok": True, "data": {"task_status": "running"}},
        {"ok": True, "data": {"task_status": "completed", "result": "done"}},
    ])
    calls = _patch_runner(monkeypatch, statuses=statuses, times=[0.0, 5.0])

    exit_code = await runner.run(_args(tmp_path, timeout=30, front_plot="", export=""))

    assert exit_code == 0
    receipt = _receipt(tmp_path)
    assert receipt["solver"]["completed"] is True
    assert receipt["presentation"]["status"] == "skipped"
    assert receipt["presentation"]["step"] == "final_plot_front"
    assert receipt["acceptance"] == {"accepted": True}
    # front() called once pre-submit, NOT post-solve
    assert runner.front.await_count == 1
    assert runner.front_named.await_count == 0
    assert all(name != "code" for name, _ in calls)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["health_none", "front_transport_error", "not_visible"])
async def test_front_plot_failure_without_export_warns_and_accepts_solver(monkeypatch, tmp_path, mode):
    statuses = iter([
        {"ok": True, "data": {"task_status": "running"}},
        {"ok": True, "data": {"task_status": "completed", "result": "done"}},
    ])
    health = [
        {"instance": {"instance_id": "bridge"}},
        None if mode == "health_none" else {"instance": {"instance_id": "bridge"}},
    ]
    _patch_runner(monkeypatch, statuses=statuses, times=[0.0, 5.0], health_responses=health)
    if mode == "front_transport_error":
        runner.front_named = AsyncMock(side_effect=RuntimeError("qt dock suppressed"))
    elif mode == "not_visible":
        runner.front_named = AsyncMock(return_value={"step": None, "plot": {
            "name": "Case Plot", "visible": False, "error": "suppressed by Console*",
        }})

    exit_code = await runner.run(_args(tmp_path, timeout=30, front_plot="Case Plot", export=""))

    assert exit_code == 0
    receipt = _receipt(tmp_path)
    assert receipt["solver"]["completed"] is True
    assert receipt["presentation"]["status"] == "warning"
    assert receipt["acceptance"]["accepted"] is True
    assert len(receipt.get("warnings") or []) == 1
