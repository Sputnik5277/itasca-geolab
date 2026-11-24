import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastmcp import Client, FastMCP

from itasca_mcp.bridge import context as bridge_context
from itasca_mcp.tools import execute_code
from itasca_personal import gui_job


@pytest.mark.asyncio
@pytest.mark.parametrize("save_option", ["save_project", "save_model"])
@pytest.mark.parametrize("owned,discard,saves", [(True, False, True), (False, False, False), (True, True, False)])
async def test_save_close_never_stops_without_a_saved_file(monkeypatch, tmp_path, owned, discard, saves, save_option):
    server = FastMCP("project-save-test")
    calls = []

    @server.tool()
    async def itasca_execute_code(code: str, timeout: int) -> dict:
        calls.append((code, timeout))
        return {"ok": True, "data": {}}

    gui_job.register(server, asyncio.Lock())
    monkeypatch.setattr(gui_job, "prepare_gui", AsyncMock(return_value={
        "product": "pfc3d", "port": 9012, "started": owned,
        "instance": {"instance_id": "bridge", "pid": 123},
    }))
    monkeypatch.setattr(gui_job, "_same_instance", AsyncMock())
    monkeypatch.setattr(gui_job, "_require_idle", AsyncMock())
    stop = AsyncMock()
    monkeypatch.setattr(gui_job, "_run", stop)
    async with Client(server) as client:
        opened = await client.call_tool("itasca_gui_job", {"action": "open", "work_dir": str(tmp_path)})
        job_id = opened.structured_content["data"]["job_id"]
        result = await client.call_tool("itasca_gui_job", {
            "action": "close", "job_id": job_id, save_option: True, "discard_unsaved": discard,
        })
    assert result.structured_content["ok"] is False
    assert result.structured_content["error"]["details"]["job"]["state"] == "ready"
    assert bool(calls) is saves
    if saves:
        assert f"{save_option.removeprefix('save_')} save" in calls[0][0]
    stop.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("owned", [False, True])
async def test_mcp_job_close_respects_running_and_ownership(monkeypatch, tmp_path, owned):
    server = FastMCP("job-test")
    gui_job.register(server, asyncio.Lock())
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(gui_job, "prepare_gui", AsyncMock(return_value={
        "product": "pfc3d", "port": 9012, "started": owned,
        "instance": {"instance_id": "bridge", "pid": 123},
    }))
    monkeypatch.setattr(gui_job, "_same_instance", AsyncMock())
    monkeypatch.setattr(gui_job, "_require_idle", AsyncMock())
    stop = AsyncMock(return_value=(
        "proc  pfc3d900_gui  CLOSED pid=123 forced=False\n"
        "port  9012 FREE\n"
        "STOP_RESULT "
        '{"Product":"pfc3d","Legacy":false,"Ok":true,"Failures":[],'
        '"CloseRequests":[{"pid":123,"submitted":true,"error":null}],'
        '"At":"2026-11-05 12:00:00"}'
    ))
    monkeypatch.setattr(gui_job, "_run", stop)
    await_release = AsyncMock()
    monkeypatch.setattr(gui_job, "_await_release", await_release)
    release = asyncio.Event()

    async def execute(job, *args):
        await release.wait()
        job.state = "completed"

    monkeypatch.setattr(gui_job, "_execute", execute)
    script = tmp_path / "case.py"
    script.write_text("pass\n", encoding="utf-8")
    async with Client(server) as client:
        async def call(action, **kwargs):
            result = await client.call_tool("itasca_gui_job", {"action": action, **kwargs})
            return result.structured_content

        job_id = (await call("open", work_dir=str(tmp_path)))["data"]["job_id"]
        assert (await call("run", job_id=job_id, entry_script=str(script)))["data"]["state"] == "running"
        assert not (await call("execute_code", job_id=job_id, code="print('no')"))["ok"]
        assert not (await call("close", job_id=job_id))["ok"]
        stop.assert_not_awaited()
        release.set()
        await asyncio.sleep(0)
        closed = await call("close", job_id=job_id)
        assert closed["data"]["state"] == "closed"
        if owned:
            assert stop.await_args.args[-5:] == ("pfc3d", "-ExpectedPid", "123", "-KeepOrphans", "-GracefulOnly")
            evidence = closed["data"]["close_evidence"]
            assert evidence["Ok"] is True
            assert evidence["Failures"] == []
            assert evidence["CloseRequests"][0] == {"pid": 123, "submitted": True, "error": None}
            await_release.assert_not_awaited()
        else:
            stop.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["probe_confirms", "probe_rejects", "probe_fails", "stop_error"])
async def test_close_success_without_stop_evidence_never_misreports_closed(monkeypatch, tmp_path, mode):
    server = FastMCP(f"job-close-success-{mode}-test")
    gui_job.register(server, asyncio.Lock())
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(gui_job, "prepare_gui", AsyncMock(return_value={
        "product": "pfc3d", "port": 9012, "started": True,
        "instance": {"instance_id": "bridge", "pid": 38176},
    }))
    monkeypatch.setattr(gui_job, "_same_instance", AsyncMock())
    monkeypatch.setattr(gui_job, "_require_idle", AsyncMock())
    if mode == "stop_error":
        stop = AsyncMock(side_effect=RuntimeError("stop helper exited 3: unexpected failure"))
    elif mode == "probe_confirms":
        stop = AsyncMock(return_value=(
            "proc  pfc3d900_gui  CLOSED pid=38176 forced=False\n"
            "STOP_RESULT "
            '{"Product":"pfc3d","Legacy":false,"Ok":true,"Failures":[],'
            '"CloseRequests":[{"pid":38176,"submitted":true,"error":null}],'
            '"At":"2026-11-05 12:00:00"}'
        ))
    else:
        stop = AsyncMock(return_value="proc  pfc3d900_gui  CLOSED pid=38176 forced=False\n")
    monkeypatch.setattr(gui_job, "_run", stop)
    if mode == "probe_confirms":
        await_release = AsyncMock(return_value={
            "pid_alive": False, "port_listening": False, "port_pid": None, "probe_ok": True,
        })
    elif mode == "probe_rejects":
        await_release = AsyncMock(side_effect=[
            {"pid_alive": True, "port_listening": True, "port_pid": 38176, "probe_ok": True},
            {"pid_alive": False, "port_listening": False, "port_pid": None, "probe_ok": True},
        ])
    elif mode == "probe_fails":
        await_release = AsyncMock(side_effect=RuntimeError("Release probe timed out"))
    else:
        await_release = AsyncMock()
    monkeypatch.setattr(gui_job, "_await_release", await_release)

    async def execute(job, *args):
        job.state = "completed"

    monkeypatch.setattr(gui_job, "_execute", execute)
    script = tmp_path / "case.py"
    script.write_text("pass\n", encoding="utf-8")
    async with Client(server) as client:
        async def call(action, **kwargs):
            result = await client.call_tool("itasca_gui_job", {"action": action, **kwargs})
            return result.structured_content

        job_id = (await call("open", work_dir=str(tmp_path)))["data"]["job_id"]
        await call("run", job_id=job_id, entry_script=str(script))
        await asyncio.sleep(0)
        if mode == "probe_confirms":
            closed = await call("close", job_id=job_id)
            assert closed["ok"]
            assert closed["data"]["state"] == "closed"
            evidence = closed["data"]["close_evidence"]
            assert evidence["Reconciled"] is True
            assert evidence["StopDispatched"] is True
            assert evidence["PreviousState"] == "completed"
            assert evidence["StopResult"]["Ok"] is True
            assert evidence["Probe"]["pid_alive"] is False
            assert await_release.await_args.args == (38176, 9012, 5)
        else:
            rejected = await call("close", job_id=job_id)
            assert not rejected["ok"]
            if mode == "stop_error":
                assert rejected["error"]["code"] == "gui_job_failed"
                assert "unexpected failure" in rejected["error"]["message"]
                await_release.assert_not_awaited()
            else:
                assert rejected["error"]["code"] == "close_release_unconfirmed"
                if mode == "probe_fails":
                    assert rejected["error"]["details"]["probe_failed"] is True
                else:
                    assert rejected["error"]["details"]["release"]["pid_alive"] is True
            assert stop.await_count == 1
            if mode == "stop_error":
                status = (await call("status", job_id=job_id))["data"]
                assert status["state"] == "completed"
                assert status["close_evidence"] is None
            else:
                status = (await call("status", job_id=job_id))["data"]
                assert status["state"] == "close_pending"
                evidence = status["close_evidence"]
                assert evidence["Reconciled"] is False
                assert evidence["StopDispatched"] is True
                assert evidence["PreviousState"] == "completed"
                assert evidence["StopResult"] is None
                if mode == "probe_fails":
                    assert evidence["Probe"] is None
                    again = await call("close", job_id=job_id)
                    assert not again["ok"]
                    assert again["error"]["code"] == "close_release_unconfirmed"
                    assert again["error"]["details"]["probe_failed"] is True
                else:
                    closed = await call("close", job_id=job_id)
                    assert closed["ok"]
                    assert closed["data"]["state"] == "closed"
                    final = closed["data"]["close_evidence"]
                    assert final["Reconciled"] is True
                    assert final["StopDispatched"] is True
                    assert final["StopResult"] is None
                    assert final["Probe"]["pid_alive"] is False
                assert await_release.await_count == 2


@pytest.mark.asyncio
async def test_close_after_wait_timeout_accepts_late_release(monkeypatch, tmp_path):
    server = FastMCP("job-close-late-release-test")
    gui_job.register(server, asyncio.Lock())
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(gui_job, "prepare_gui", AsyncMock(return_value={
        "product": "pfc3d", "port": 9012, "started": True,
        "instance": {"instance_id": "bridge", "pid": 47940},
    }))
    same_instance = AsyncMock()
    require_idle = AsyncMock()
    monkeypatch.setattr(gui_job, "_same_instance", same_instance)
    monkeypatch.setattr(gui_job, "_require_idle", require_idle)
    stop = AsyncMock(side_effect=RuntimeError(
        "proc  pfc3d900_gui  STILL_RUNNING pid=47940\n"
        "port  9012 LISTENING pid=47940\n"
        "STOP_RESULT "
        '{"Product":"pfc3d","Legacy":false,"Ok":false,'
        '"Failures":["pfc3d900_gui still running","pfc3d port 9012 still listening"],'
        '"At":"2026-11-05 02:48:17"}'
    ))
    probe = AsyncMock(return_value={
        "pid_alive": False, "port_listening": False, "port_pid": None, "probe_ok": True,
    })
    monkeypatch.setattr(gui_job, "_run", stop)
    monkeypatch.setattr(gui_job, "_check_released", probe)

    async def execute(job, *args):
        job.state = "completed"

    monkeypatch.setattr(gui_job, "_execute", execute)
    script = tmp_path / "case.py"
    script.write_text("pass\n", encoding="utf-8")
    async with Client(server) as client:
        async def call(action, **kwargs):
            result = await client.call_tool("itasca_gui_job", {"action": action, **kwargs})
            return result.structured_content

        job_id = (await call("open", work_dir=str(tmp_path)))["data"]["job_id"]
        await call("run", job_id=job_id, entry_script=str(script))
        await asyncio.sleep(0)
        same_instance_count = same_instance.await_count
        require_idle_count = require_idle.await_count
        closed = await call("close", job_id=job_id)
        assert closed["ok"]
        assert "error" not in closed
        status = (await call("status", job_id=job_id))["data"]
        assert status["state"] == "closed"
        assert status["close_evidence"]["Failures"][0] == "pfc3d900_gui still running"
        assert status["close_evidence"]["Reconciled"] is True
        assert status["close_evidence"]["Probe"] == probe.return_value
        assert stop.await_count == 1

        assert probe.await_count == 1
        assert stop.await_count == 1
        assert same_instance.await_count == same_instance_count + 1
        assert require_idle.await_count == require_idle_count + 1


@pytest.mark.asyncio
async def test_close_pending_recheck_closes_without_repeating_stop(monkeypatch, tmp_path):
    server = FastMCP("job-close-pending-recheck-test")
    gui_job.register(server, asyncio.Lock())
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(gui_job, "prepare_gui", AsyncMock(return_value={
        "product": "pfc3d", "port": 9012, "started": True,
        "instance": {"instance_id": "bridge", "pid": 38176},
    }))
    same_instance = AsyncMock()
    require_idle = AsyncMock()
    monkeypatch.setattr(gui_job, "_same_instance", same_instance)
    monkeypatch.setattr(gui_job, "_require_idle", require_idle)
    stop = AsyncMock(side_effect=RuntimeError(
        "proc  pfc3d900_gui  STILL_RUNNING pid=38176\n"
        "port  9012 LISTENING pid=38176\n"
        "STOP_RESULT "
        '{"Product":"pfc3d","Legacy":false,"Ok":false,'
        '"Failures":["pfc3d900_gui still running","pfc3d port 9012 still listening"],'
        '"At":"2026-11-05 02:52:49"}'
    ))
    await_release = AsyncMock(side_effect=[
        {"pid_alive": True, "port_listening": True, "port_pid": 38176, "probe_ok": True},
        None,
        {"pid_alive": False, "port_listening": False, "port_pid": None, "probe_ok": True},
    ])
    monkeypatch.setattr(gui_job, "_run", stop)
    monkeypatch.setattr(gui_job, "_await_release", await_release)

    async def execute(job, *args):
        job.state = "completed"

    monkeypatch.setattr(gui_job, "_execute", execute)
    script = tmp_path / "case.py"
    script.write_text("pass\n", encoding="utf-8")
    async with Client(server) as client:
        async def call(action, **kwargs):
            result = await client.call_tool("itasca_gui_job", {"action": action, **kwargs})
            return result.structured_content

        job_id = (await call("open", work_dir=str(tmp_path)))["data"]["job_id"]
        await call("run", job_id=job_id, entry_script=str(script))
        await asyncio.sleep(0)
        same_instance_count = same_instance.await_count
        require_idle_count = require_idle.await_count
        failed = await call("close", job_id=job_id)
        assert not failed["ok"]
        assert failed["error"]["code"] == "close_wait_timeout"
        assert (await call("status", job_id=job_id))["data"]["state"] == "close_pending"
        assert not (await call("run", job_id=job_id, entry_script=str(script)))["ok"]
        assert not (await call("execute_code", job_id=job_id, code="print('no')"))["ok"]

        unavailable = await call("close", job_id=job_id)
        assert unavailable["error"]["code"] == "close_release_unconfirmed"
        assert unavailable["error"]["details"]["probe_failed"] is True
        assert unavailable["error"]["details"]["job"]["state"] == "close_pending"
        closed = await call("close", job_id=job_id)
        assert closed["ok"]
        assert closed["data"]["state"] == "closed"
        assert closed["data"]["close_evidence"]["Ok"] is False
        assert closed["data"]["close_evidence"]["Failures"][0] == "pfc3d900_gui still running"
        assert closed["data"]["close_evidence"]["Reconciled"] is True
        assert closed["data"]["close_evidence"]["Probe"]["pid_alive"] is False
        assert await_release.await_count == 3
        assert stop.await_count == 1
        assert same_instance.await_count == same_instance_count + 1
        assert require_idle.await_count == require_idle_count + 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["port_replaced", "probe_failed"])
async def test_close_recheck_never_repeats_close(monkeypatch, tmp_path, mode):
    server = FastMCP(f"job-close-recheck-{mode}-test")
    gui_job.register(server, asyncio.Lock())
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(gui_job, "prepare_gui", AsyncMock(return_value={
        "product": "pfc3d", "port": 9012, "started": True,
        "instance": {"instance_id": "bridge", "pid": 38176},
    }))
    monkeypatch.setattr(gui_job, "_same_instance", AsyncMock())
    monkeypatch.setattr(gui_job, "_require_idle", AsyncMock())
    stop = AsyncMock(side_effect=RuntimeError(
        "proc  pfc3d900_gui  STILL_RUNNING pid=38176\n"
        "port  9012 LISTENING pid=38176\n"
        "STOP_RESULT "
        '{"Product":"pfc3d","Legacy":false,"Ok":false,'
        '"Failures":["pfc3d900_gui still running","pfc3d port 9012 still listening"],'
        '"At":"2026-11-05 02:52:49"}'
    ))
    if mode == "port_replaced":
        probe = AsyncMock(return_value={
            "pid_alive": False, "port_listening": True, "port_pid": 999, "probe_ok": True,
        })
    else:
        probe = AsyncMock(side_effect=RuntimeError("Release probe timed out"))
    monkeypatch.setattr(gui_job, "_run", stop)
    monkeypatch.setattr(gui_job, "_check_released", probe)

    async def execute(job, *args):
        job.state = "completed"

    monkeypatch.setattr(gui_job, "_execute", execute)
    script = tmp_path / "case.py"
    script.write_text("pass\n", encoding="utf-8")
    async with Client(server) as client:
        async def call(action, **kwargs):
            result = await client.call_tool("itasca_gui_job", {"action": action, **kwargs})
            return result.structured_content

        job_id = (await call("open", work_dir=str(tmp_path)))["data"]["job_id"]
        await call("run", job_id=job_id, entry_script=str(script))
        await asyncio.sleep(0)
        assert not (await call("close", job_id=job_id))["ok"]

        unconfirmed = await call("close", job_id=job_id)
        assert not unconfirmed["ok"]
        assert unconfirmed["error"]["code"] == "close_release_unconfirmed"
        assert (await call("status", job_id=job_id))["data"]["state"] == "close_pending"
        assert not (await call("close", job_id=job_id))["ok"]
        assert probe.await_count == 3
        assert stop.await_count == 1


@pytest.mark.asyncio
async def test_close_discard_timeout_does_not_recheck(monkeypatch, tmp_path):
    server = FastMCP("job-close-discard-test")
    gui_job.register(server, asyncio.Lock())
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(gui_job, "prepare_gui", AsyncMock(return_value={
        "product": "pfc3d", "port": 9012, "started": True,
        "instance": {"instance_id": "bridge", "pid": 38176},
    }))
    monkeypatch.setattr(gui_job, "_same_instance", AsyncMock())
    monkeypatch.setattr(gui_job, "_require_idle", AsyncMock())
    stop = AsyncMock(side_effect=RuntimeError(
        "proc  pfc3d900_gui  STILL_RUNNING pid=38176\n"
        "port  9012 LISTENING pid=38176\n"
        "STOP_RESULT "
        '{"Product":"pfc3d","Legacy":false,"Ok":false,'
        '"Failures":["pfc3d900_gui still running","pfc3d port 9012 still listening"],'
        '"At":"2026-11-05 02:52:49"}'
    ))
    probe = AsyncMock()
    monkeypatch.setattr(gui_job, "_run", stop)
    monkeypatch.setattr(gui_job, "_check_released", probe)

    async def execute(job, *args):
        job.state = "completed"

    monkeypatch.setattr(gui_job, "_execute", execute)
    script = tmp_path / "case.py"
    script.write_text("pass\n", encoding="utf-8")
    async with Client(server) as client:
        async def call(action, **kwargs):
            result = await client.call_tool("itasca_gui_job", {"action": action, **kwargs})
            return result.structured_content

        job_id = (await call("open", work_dir=str(tmp_path)))["data"]["job_id"]
        await call("run", job_id=job_id, entry_script=str(script))
        await asyncio.sleep(0)
        job_dir = tmp_path / f"itasca-job-{job_id}"
        (job_dir / "run.json").write_text(json.dumps({"task_id": "t1"}), encoding="utf-8")
        (job_dir / "final.png").write_bytes(b"final")
        failed = await call("close", job_id=job_id, discard_unsaved=True)
        assert not failed["ok"]
        assert failed["error"]["code"] == "gui_job_failed"
        status = (await call("status", job_id=job_id))["data"]
        assert status["state"] == "completed"
        assert status["close_evidence"] is None
        assert stop.await_count == 1
        probe.assert_not_awaited()


@pytest.mark.asyncio
async def test_check_released_rejects_ambiguous_evidence(monkeypatch):
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    runner = AsyncMock(return_value="{}")
    monkeypatch.setattr(gui_job, "_run", runner)
    with pytest.raises(RuntimeError, match="invalid evidence"):
        await gui_job._check_released(123, 9012, timeout=5)

    runner = AsyncMock(side_effect=RuntimeError("Get-NetTCPConnection failed"))
    monkeypatch.setattr(gui_job, "_run", runner)
    with pytest.raises(RuntimeError, match="Get-NetTCPConnection failed"):
        await gui_job._check_released(123, 9012, timeout=5)


@pytest.mark.asyncio
async def test_check_released_normalizes_and_validates_port_pid(monkeypatch):
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    runner = AsyncMock(return_value=(
        '{"pid_alive":false,"port_listening":false,"port_pid":{}}'
    ))
    monkeypatch.setattr(gui_job, "_run", runner)
    release = await gui_job._check_released(123, 9012, timeout=5)
    assert release["port_pid"] is None

    runner = AsyncMock(return_value=(
        '{"pid_alive":false,"port_listening":true}'
    ))
    monkeypatch.setattr(gui_job, "_run", runner)
    with pytest.raises(RuntimeError, match="invalid evidence"):
        await gui_job._check_released(123, 9012, timeout=5)


@pytest.mark.asyncio
async def test_await_release_stops_on_foreign_port(monkeypatch):
    monkeypatch.setattr(gui_job, "_monotonic", lambda: 100.0)
    check = AsyncMock(return_value={
        "pid_alive": False, "port_listening": True, "port_pid": 999, "probe_ok": True,
    })
    monkeypatch.setattr(gui_job, "_check_released", check)
    release = await gui_job._await_release(123, 9012, timeout=5)
    assert release["port_pid"] == 999
    check.assert_awaited_once()


@pytest.mark.asyncio
async def test_await_release_returns_last_evidence_after_budget(monkeypatch):
    clock = iter([100.0, 100.0, 105.0])
    monkeypatch.setattr(gui_job, "_monotonic", lambda: next(clock))
    check = AsyncMock(return_value={
        "pid_alive": True, "port_listening": True, "port_pid": 123, "probe_ok": True,
    })
    monkeypatch.setattr(gui_job, "_check_released", check)
    release = await gui_job._await_release(123, 9012, timeout=5)
    assert release["pid_alive"] is True
    check.assert_awaited_once()
    assert check.await_args.kwargs["timeout"] == 5


@pytest.mark.asyncio
async def test_await_release_polls_original_occupant_until_released(monkeypatch):
    monkeypatch.setattr(gui_job, "_monotonic", lambda: 100.0)
    check = AsyncMock(side_effect=[
        {"pid_alive": True, "port_listening": True, "port_pid": 123, "probe_ok": True},
        {"pid_alive": False, "port_listening": False, "port_pid": None, "probe_ok": True},
    ])
    monkeypatch.setattr(gui_job, "_check_released", check)
    release = await gui_job._await_release(123, 9012, timeout=5)
    assert not release["pid_alive"]
    assert not release["port_listening"]
    assert check.await_count == 2


@pytest.mark.asyncio
async def test_await_release_keeps_evidence_when_tail_probe_cannot_run(monkeypatch):
    now = {"value": 100.0}
    monkeypatch.setattr(gui_job, "_monotonic", lambda: now["value"])
    timeouts = []

    async def check(pid, port, timeout=0):
        timeouts.append(timeout)
        if timeout < 0.95:
            raise RuntimeError(f"probe timed out after {timeout}s")
        now["value"] += 0.95
        return {"pid_alive": True, "port_listening": True, "port_pid": pid, "probe_ok": True}

    async def advance_sleep(delay):
        now["value"] += delay

    monkeypatch.setattr(gui_job.asyncio, "sleep", advance_sleep)
    monkeypatch.setattr(gui_job, "_check_released", check)
    release = await gui_job._await_release(123, 9012, timeout=5)
    assert release["pid_alive"] is True
    assert release["port_pid"] == 123
    assert timeouts == pytest.approx([5.0, 3.8, 2.6, 1.4])
    assert now["value"] <= 105.0


@pytest.mark.asyncio
async def test_close_without_probe_budget_does_not_probe(monkeypatch, tmp_path):
    server = FastMCP("job-close-zero-budget-test")
    gui_job.register(server, asyncio.Lock())
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(gui_job, "prepare_gui", AsyncMock(return_value={
        "product": "pfc3d", "port": 9012, "started": True,
        "instance": {"instance_id": "bridge", "pid": 38176},
    }))
    monkeypatch.setattr(gui_job, "_same_instance", AsyncMock())
    monkeypatch.setattr(gui_job, "_require_idle", AsyncMock())
    stop = AsyncMock(side_effect=RuntimeError(
        "proc  pfc3d900_gui  STILL_RUNNING pid=38176\n"
        "port  9012 LISTENING pid=38176\n"
        "STOP_RESULT "
        '{"Product":"pfc3d","Legacy":false,"Ok":false,'
        '"Failures":["pfc3d900_gui still running","pfc3d port 9012 still listening"],'
        '"At":"2026-11-05 02:52:49"}'
    ))
    awaiter = AsyncMock()
    monkeypatch.setattr(gui_job, "_run", stop)
    clock = iter([100.0, 130.0])
    monkeypatch.setattr(gui_job, "_monotonic", lambda: next(clock))
    monkeypatch.setattr(gui_job, "_await_release", awaiter)

    async def execute(job, *args):
        job.state = "completed"

    monkeypatch.setattr(gui_job, "_execute", execute)
    script = tmp_path / "case.py"
    script.write_text("pass\n", encoding="utf-8")
    async with Client(server) as client:
        async def call(action, **kwargs):
            result = await client.call_tool("itasca_gui_job", {"action": action, **kwargs})
            return result.structured_content

        job_id = (await call("open", work_dir=str(tmp_path)))["data"]["job_id"]
        await call("run", job_id=job_id, entry_script=str(script))
        await asyncio.sleep(0)
        failed = await call("close", job_id=job_id)
        assert not failed["ok"]
        assert failed["error"]["code"] == "close_wait_timeout"
        assert not failed["error"]["details"]["release"]
        assert failed["error"]["details"]["stop_result"]["Ok"] is False
        assert failed["error"]["details"]["probe_failed"] is True
        awaiter.assert_not_awaited()
        status = (await call("status", job_id=job_id))["data"]
        assert status["state"] == "close_pending"
        assert status["close_evidence"]["Ok"] is False


@pytest.mark.asyncio
async def test_short_code_reuses_engine_tool_after_job_checks(monkeypatch, tmp_path):
    server = FastMCP("short-code-test")
    execute_code.register(server)
    gui_job.register(server, asyncio.Lock())
    instance = {"instance_id": "bridge", "pid": 123}
    prepare = AsyncMock(return_value={
        "product": "pfc3d", "port": 9012, "started": False, "instance": instance,
    })
    monkeypatch.setattr(gui_job, "prepare_gui", prepare)
    monkeypatch.setattr(gui_job, "_same_instance", AsyncMock())
    idle = AsyncMock()
    monkeypatch.setattr(gui_job, "_require_idle", idle)
    monkeypatch.setattr(bridge_context, "fetch_bridge_context", AsyncMock(return_value=None))
    engine = AsyncMock(return_value={"status": "success", "data": {"output": "墙坐标\n"}})
    bridge = AsyncMock()
    bridge.execute_code = engine
    monkeypatch.setattr(execute_code, "get_bridge_client", AsyncMock(return_value=bridge))

    async with Client(server) as client:
        opened = await client.call_tool("itasca_gui_job", {"action": "open", "work_dir": str(tmp_path)})
        job_id = opened.structured_content["data"]["job_id"]
        args = {"action": "execute_code", "job_id": job_id, "code": "print('墙坐标')", "code_timeout": 7}
        result = await client.call_tool("itasca_gui_job", args)
        assert result.structured_content["data"]["execution"]["output"] == "墙坐标\n"
        assert result.structured_content["data"]["state"] == "ready"
        engine.assert_awaited_once_with(code=args["code"], timeout_ms=7000)
        assert prepare.await_count == 3
        assert prepare.await_args_list[1].kwargs == {"expected_instance": instance}
        assert prepare.await_args_list[2].kwargs == {"expected_instance": instance}
        idle.assert_awaited_once()

        engine.reset_mock()
        prepare.side_effect = RuntimeError("Bridge instance changed")
        result = await client.call_tool("itasca_gui_job", args)
        assert not result.structured_content["ok"]
        engine.assert_not_awaited()


@pytest.mark.asyncio
async def test_observation_timeout_keeps_job_running_until_terminal(monkeypatch, tmp_path):
    server = FastMCP("job-observe-test")
    gui_job.register(server, asyncio.Lock())
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(gui_job, "prepare_gui", AsyncMock(return_value={
        "product": "pfc3d", "port": 9012, "started": False,
        "instance": {"instance_id": "bridge", "pid": 123},
    }))
    monkeypatch.setattr(gui_job, "_same_instance", AsyncMock())
    monkeypatch.setattr(gui_job, "_require_idle", AsyncMock())
    calls = []
    release = asyncio.Event()

    async def runner_run(*args, timeout):
        calls.append(args)
        out = Path(args[args.index("--json-out") + 1])
        if "--resume-task" not in args:
            out.write_text(json.dumps({
                "steps": {"status": {"task_status": "running", "note": "client timeout after 30s"}},
                "task_id": "t1", "task_status": "running", "observation": "client_timeout",
            }), encoding="utf-8")
            raise RuntimeError("itasca_task_run.py exited 2: observation budget exhausted")
        await release.wait()
        if "--export" in args:
            Path(args[args.index("--export") + 1]).write_bytes(b"final-bytes")
        out.write_text(json.dumps({
            "task_id": "t1", "steps": {"status": {"task_status": "completed"}},
        }), encoding="utf-8")
        return "ok"

    monkeypatch.setattr(gui_job, "_run", runner_run)
    script = tmp_path / "case.py"
    script.write_text("pass\n", encoding="utf-8")
    async with Client(server) as client:
        async def call(action, **kwargs):
            result = await client.call_tool("itasca_gui_job", {"action": action, **kwargs})
            return result.structured_content

        job_id = (await call("open", work_dir=str(tmp_path)))["data"]["job_id"]
        await call("run", job_id=job_id, entry_script=str(script))
        for _ in range(200):
            status = (await call("status", job_id=job_id))["data"]
            if status["task_id"] == "t1" and len(calls) >= 2:
                break
            await asyncio.sleep(0)
        assert status["state"] == "running"
        assert status["task_id"] == "t1"
        assert not (await call("close", job_id=job_id))["ok"]
        release.set()
        for _ in range(200):
            status = (await call("status", job_id=job_id))["data"]
            if status["state"] == "completed":
                break
            await asyncio.sleep(0)
        assert status["state"] == "completed"
        assert status["error"] is None
        assert status["task_id"] == "t1"
        assert len(calls) == 2
        assert "--resume-task" not in calls[0]
        assert calls[1][calls[1].index("--resume-task") + 1] == "t1"
        assert calls[0][calls[0].index("--bridge-instance-id") + 1] == "bridge"
        assert calls[1][calls[1].index("--bridge-instance-id") + 1] == "bridge"
        assert calls[0][calls[0].index("--json-out") + 1] == calls[1][calls[1].index("--json-out") + 1]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["engine_failed", "bridge_gone"])
async def test_observation_timeout_failure_is_diagnosable(monkeypatch, tmp_path, mode):
    server = FastMCP("job-observe-fail-test")
    gui_job.register(server, asyncio.Lock())
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    if mode == "bridge_gone":
        monkeypatch.setattr(gui_job, "_same_instance",
                            AsyncMock(side_effect=[None, RuntimeError("Bridge instance changed")]))
    else:
        monkeypatch.setattr(gui_job, "_same_instance", AsyncMock())
    monkeypatch.setattr(gui_job, "prepare_gui", AsyncMock(return_value={
        "product": "pfc3d", "port": 9012, "started": False,
        "instance": {"instance_id": "bridge", "pid": 123},
    }))
    monkeypatch.setattr(gui_job, "_require_idle", AsyncMock())
    calls = []

    async def runner_run(*args, timeout):
        calls.append(args)
        out = Path(args[args.index("--json-out") + 1])
        if "--resume-task" not in args:
            out.write_text(json.dumps({
                "steps": {"status": {"task_status": "running"}},
                "task_id": "t1", "task_status": "running", "observation": "client_timeout",
            }), encoding="utf-8")
            raise RuntimeError("itasca_task_run.py exited 2")
        out.write_text(json.dumps({
            "task_id": "t1",
            "steps": {"status": {"task_status": "failed", "error": "solver crashed"}},
            "solver": {"status": "failed", "completed": False, "task_id": "t1",
                       "receipt_written": True},
        }), encoding="utf-8")
        raise RuntimeError("itasca_task_run.py exited 1")

    monkeypatch.setattr(gui_job, "_run", runner_run)
    script = tmp_path / "case.py"
    script.write_text("pass\n", encoding="utf-8")
    async with Client(server) as client:
        async def call(action, **kwargs):
            result = await client.call_tool("itasca_gui_job", {"action": action, **kwargs})
            return result.structured_content

        job_id = (await call("open", work_dir=str(tmp_path)))["data"]["job_id"]
        await call("run", job_id=job_id, entry_script=str(script))
        for _ in range(200):
            status = (await call("status", job_id=job_id))["data"]
            if status["state"] == "failed":
                break
            await asyncio.sleep(0)
        assert status["state"] == "failed"
        assert status["error"]
        if mode == "bridge_gone":
            assert len(calls) == 1
        else:
            assert len(calls) == 2
            assert calls[1][calls[1].index("--resume-task") + 1] == "t1"
        if mode == "engine_failed":
            assert status["receipt"]["steps"]["status"]["task_status"] == "failed"
            assert status["receipt"]["solver"] == {
                "status": "failed", "completed": False,
                "task_id": "t1", "receipt_written": True,
            }
        assert not (tmp_path / f"itasca-job-{job_id}" / "final.png").exists()


@pytest.mark.asyncio
async def test_close_reconciles_released_owned_gui(monkeypatch, tmp_path):
    server = FastMCP("job-close-reconcile-test")
    gui_job.register(server, asyncio.Lock())
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(gui_job, "prepare_gui", AsyncMock(return_value={
        "product": "pfc3d", "port": 9012, "started": True,
        "instance": {"instance_id": "bridge", "pid": 47678},
    }))
    monkeypatch.setattr(gui_job, "_same_instance", AsyncMock(side_effect=[
        None,
        RuntimeError("Bridge instance changed or is unavailable; no operation dispatched"),
    ]))
    require_idle = AsyncMock()
    monkeypatch.setattr(gui_job, "_require_idle", require_idle)
    stop = AsyncMock()
    monkeypatch.setattr(gui_job, "_run", stop)
    await_release = AsyncMock(return_value={
        "pid_alive": False, "port_listening": False, "port_pid": None, "probe_ok": True,
    })
    monkeypatch.setattr(gui_job, "_await_release", await_release)

    async def execute(job, *args):
        job.receipt = {"task_id": "t1", "solver": {"status": "completed", "completed": True}}
        job.state = "completed"

    monkeypatch.setattr(gui_job, "_execute", execute)
    script = tmp_path / "case.py"
    script.write_text("pass\n", encoding="utf-8")
    async with Client(server) as client:
        async def call(action, **kwargs):
            result = await client.call_tool("itasca_gui_job", {"action": action, **kwargs})
            return result.structured_content

        job_id = (await call("open", work_dir=str(tmp_path)))["data"]["job_id"]
        await call("run", job_id=job_id, entry_script=str(script))
        await asyncio.sleep(0)
        closed = await call("close", job_id=job_id)
        assert closed["ok"]
        assert closed["data"]["state"] == "closed"
        assert closed["data"]["task_id"] == "t1"
        assert closed["data"]["receipt"]["task_id"] == "t1"
        evidence = closed["data"]["close_evidence"]
        assert evidence["Reconciled"] is True
        assert evidence["StopDispatched"] is False
        assert evidence["PreviousState"] == "completed"
        assert evidence["Product"] == "pfc3d"
        assert evidence["Probe"]["pid_alive"] is False
        stop.assert_not_awaited()
        assert require_idle.await_count == 1
        assert await_release.await_args.args == (47678, 9012, 5)
        reopened = await call("open", work_dir=str(tmp_path))
        assert reopened["ok"]
        assert reopened["data"]["job_id"] != job_id


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [
    "alive_pid", "foreign_port", "probe_failed", "release_none", "not_owned",
])
async def test_close_reconcile_rejects_unreleased_or_unowned(monkeypatch, tmp_path, mode):
    server = FastMCP(f"job-close-reconcile-{mode}-test")
    gui_job.register(server, asyncio.Lock())
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(gui_job, "prepare_gui", AsyncMock(return_value={
        "product": "pfc3d", "port": 9012, "started": mode != "not_owned",
        "instance": {"instance_id": "bridge", "pid": 47678},
    }))
    monkeypatch.setattr(gui_job, "_same_instance", AsyncMock(side_effect=[
        None,
        RuntimeError("Bridge instance changed or is unavailable; no operation dispatched"),
    ]))
    monkeypatch.setattr(gui_job, "_require_idle", AsyncMock())
    stop = AsyncMock()
    monkeypatch.setattr(gui_job, "_run", stop)
    if mode == "alive_pid":
        await_release = AsyncMock(return_value={
            "pid_alive": True, "port_listening": True, "port_pid": 47678, "probe_ok": True,
        })
    elif mode == "foreign_port":
        await_release = AsyncMock(return_value={
            "pid_alive": False, "port_listening": True, "port_pid": 999, "probe_ok": True,
        })
    elif mode == "probe_failed":
        await_release = AsyncMock(side_effect=RuntimeError("Release probe timed out"))
    elif mode == "release_none":
        await_release = AsyncMock(return_value=None)
    else:
        await_release = AsyncMock(return_value={
            "pid_alive": False, "port_listening": True, "port_pid": 999, "probe_ok": True,
        })
    monkeypatch.setattr(gui_job, "_await_release", await_release)

    async def execute(job, *args):
        job.state = "completed"

    monkeypatch.setattr(gui_job, "_execute", execute)
    script = tmp_path / "case.py"
    script.write_text("pass\n", encoding="utf-8")
    async with Client(server) as client:
        async def call(action, **kwargs):
            result = await client.call_tool("itasca_gui_job", {"action": action, **kwargs})
            return result.structured_content

        job_id = (await call("open", work_dir=str(tmp_path)))["data"]["job_id"]
        await call("run", job_id=job_id, entry_script=str(script))
        await asyncio.sleep(0)
        rejected = await call("close", job_id=job_id)
        assert not rejected["ok"]
        status = (await call("status", job_id=job_id))["data"]
        assert status["state"] == "completed"
        assert status["close_evidence"] is None
        stop.assert_not_awaited()
        if mode == "not_owned":
            assert rejected["error"]["code"] == "close_release_unconfirmed"
            assert rejected["error"]["details"]["release"]["port_listening"] is True
            assert await_release.await_args.args == (47678, 9012, 5)
        else:
            assert rejected["error"]["code"] == "close_release_unconfirmed"
            if mode == "probe_failed":
                assert rejected["error"]["details"]["probe_failed"] is True
            elif mode == "release_none":
                assert rejected["error"]["message"] == (
                    "Original GUI release was not confirmed; no release evidence was obtained"
                )
                assert rejected["error"]["details"]["release"] is None
            else:
                assert rejected["error"]["details"]["release"]["port_listening"] is True
        blocked = await call("open", work_dir=str(tmp_path))
        assert not blocked["ok"]
        assert blocked["error"]["message"] == "Close the current job first"


@pytest.mark.asyncio
async def test_close_reconciles_crashed_attached_gui(monkeypatch, tmp_path):
    server = FastMCP("job-close-crashed-attached-test")
    gui_job.register(server, asyncio.Lock())
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(gui_job, "prepare_gui", AsyncMock(side_effect=[
        {"product": "pfc3d", "port": 9012, "started": False, "instance": {"instance_id": "bridge-1", "pid": 80804}},
        {"product": "pfc3d", "port": 9012, "started": True, "instance": {"instance_id": "bridge-2", "pid": 90904}},
    ]))
    monkeypatch.setattr(gui_job, "_same_instance", AsyncMock(side_effect=[
        None,
        RuntimeError("Bridge instance changed or is unavailable; no operation dispatched"),
    ]))
    monkeypatch.setattr(gui_job, "_require_idle", AsyncMock())
    stop = AsyncMock()
    monkeypatch.setattr(gui_job, "_run", stop)
    await_release = AsyncMock(return_value={
        "pid_alive": False, "port_listening": False, "port_pid": None, "probe_ok": True,
    })
    monkeypatch.setattr(gui_job, "_await_release", await_release)

    async def execute(job, *args):
        job.receipt = {"task_id": "99ca77", "solver": {"status": "completed", "completed": True}, "result_completed": True}
        job.state = "presentation_failed"

    monkeypatch.setattr(gui_job, "_execute", execute)
    script = tmp_path / "case.py"
    script.write_text("pass\n", encoding="utf-8")
    async with Client(server) as client:
        async def call(action, **kwargs):
            result = await client.call_tool("itasca_gui_job", {"action": action, **kwargs})
            return result.structured_content

        job_id = (await call("open", work_dir=str(tmp_path)))["data"]["job_id"]
        await call("run", job_id=job_id, entry_script=str(script))
        await asyncio.sleep(0)
        closed = await call("close", job_id=job_id)
        assert closed["ok"], closed
        assert closed["data"]["state"] == "closed"
        assert closed["data"]["result_completed"] is True
        ev = closed["data"]["close_evidence"]
        assert ev["Reconciled"] is True
        assert ev["StopDispatched"] is False
        assert ev["OwnsGui"] is False
        assert ev["PreviousState"] == "presentation_failed"
        assert ev["Probe"]["pid_alive"] is False
        stop.assert_not_awaited()
        await_release.assert_awaited_once_with(80804, 9012, 5)
        reopened = await call("open", work_dir=str(tmp_path))
        assert reopened["ok"]
        assert reopened["data"]["job_id"] != job_id


@pytest.mark.asyncio
async def test_close_reconcile_keeps_running_gate(monkeypatch, tmp_path):
    server = FastMCP("job-close-reconcile-running-test")
    gui_job.register(server, asyncio.Lock())
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(gui_job, "prepare_gui", AsyncMock(return_value={
        "product": "pfc3d", "port": 9012, "started": True,
        "instance": {"instance_id": "bridge", "pid": 47678},
    }))
    monkeypatch.setattr(gui_job, "_same_instance", AsyncMock(side_effect=[
        None,
        RuntimeError("Bridge instance changed or is unavailable; no operation dispatched"),
    ]))
    monkeypatch.setattr(gui_job, "_require_idle", AsyncMock())
    stop = AsyncMock()
    monkeypatch.setattr(gui_job, "_run", stop)
    await_release = AsyncMock()
    monkeypatch.setattr(gui_job, "_await_release", await_release)
    release = asyncio.Event()

    async def execute(job, *args):
        await release.wait()

    monkeypatch.setattr(gui_job, "_execute", execute)
    script = tmp_path / "case.py"
    script.write_text("pass\n", encoding="utf-8")
    async with Client(server) as client:
        async def call(action, **kwargs):
            result = await client.call_tool("itasca_gui_job", {"action": action, **kwargs})
            return result.structured_content

        job_id = (await call("open", work_dir=str(tmp_path)))["data"]["job_id"]
        await call("run", job_id=job_id, entry_script=str(script))
        await asyncio.sleep(0)
        rejected = await call("close", job_id=job_id)
        assert not rejected["ok"]
        assert rejected["error"]["message"] == "Job is still running"
        stop.assert_not_awaited()
        await_release.assert_not_awaited()
        release.set()


@pytest.mark.asyncio
async def test_discard_unsaved_allows_failed_job_and_general_solve_without_final_png(monkeypatch, tmp_path):
    server = FastMCP("discard-unlock-test")
    gui_job.register(server, asyncio.Lock())
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(gui_job, "prepare_gui", AsyncMock(return_value={
        "product": "pfc3d", "port": 9012, "started": True,
        "instance": {"instance_id": "bridge", "pid": 12345},
    }))
    monkeypatch.setattr(gui_job, "_same_instance", AsyncMock())
    monkeypatch.setattr(gui_job, "_require_idle", AsyncMock())
    stop = AsyncMock(return_value='DIALOG_RESULT {"found":true,"clicked":true}\nproc pfc3d CLOSED pid=12345 forced=False')
    monkeypatch.setattr(gui_job, "_run", stop)
    monkeypatch.setattr(gui_job, "_await_release", AsyncMock(return_value={"pid_alive": False, "port_listening": False, "probe_ok": True}))

    # 1. Verify general solve _execute runs without --export and completes without final.png
    job = gui_job.Job("test_job", "http://127.0.0.1:9012", {"product": "pfc3d", "port": 9012, "started": True, "instance": {"pid": 12345, "instance_id": "b1"}}, tmp_path)
    exec_calls = []

    async def fake_task_run(*args, timeout):
        exec_calls.append(args)
        assert "--export" not in args, "Generic solve job must not pass --export to itasca_task_run.py"
        out = Path(args[args.index("--json-out") + 1])
        out.write_text(json.dumps({"task_id": "t_ok", "steps": {"status": {"task_status": "completed"}}}), encoding="utf-8")
        return "ok"

    monkeypatch.setattr(gui_job, "_run", fake_task_run)
    script_ok = tmp_path / "solve_only.py"
    script_ok.write_text("pass\n", encoding="utf-8")
    await gui_job._execute(job, script_ok, "", 30)
    assert job.state == "completed"
    assert len(exec_calls) == 1
    assert not (tmp_path / "final.png").exists()

    monkeypatch.setattr(gui_job, "_run", stop)

    # 2. Verify close with discard_unsaved works on failed job
    async with Client(server) as client:
        async def call(action, **kwargs):
            return (await client.call_tool("itasca_gui_job", {"action": action, **kwargs})).structured_content

        job_id = (await call("open", work_dir=str(tmp_path)))["data"]["job_id"]
        job_dir = tmp_path / f"itasca-job-{job_id}"
        (job_dir / "run.json").write_text(json.dumps({"task_id": "t1"}), encoding="utf-8")

        async def fail_exec(j, *args):
            j.state = "failed"
            j.error = "simulation diverged"
        monkeypatch.setattr(gui_job, "_execute", fail_exec)
        script = tmp_path / "run.py"
        script.write_text("pass\n", encoding="utf-8")
        await call("run", job_id=job_id, entry_script=str(script))
        await asyncio.sleep(0.01)

        status = (await call("status", job_id=job_id))["data"]
        assert status["state"] == "failed"

        # Now discard_unsaved must successfully close the failed job
        closed = await call("close", job_id=job_id, discard_unsaved=True)
        assert closed["ok"], closed
        assert closed["data"]["state"] == "closed"
        assert stop.await_count == 1
        assert "-DialogAction" in stop.await_args.args
        assert "Discard" in stop.await_args.args

        # 3. Verify close with discard_unsaved also works on a ready job (e.g. after execute_code)
        ready_id = (await call("open", work_dir=str(tmp_path)))["data"]["job_id"]
        closed_ready = await call("close", job_id=ready_id, discard_unsaved=True)
        assert closed_ready["ok"], closed_ready
        assert closed_ready["data"]["state"] == "closed"
        assert stop.await_count == 2
        assert "-DialogAction" in stop.await_args.args
        assert "Discard" in stop.await_args.args


@pytest.mark.asyncio
async def test_modeling_recipes_resources_and_backend_family_alignment():
    from itasca_personal import modeling_recipes, user_figure

    assert user_figure.backend_verified_families("pfc3d") == user_figure.FAMILIES

    server = FastMCP("modeling-recipes-test")
    modeling_recipes.register_resources(server)
    async with Client(server) as client:
        catalog_res = await client.read_resource("itasca://recipes/modeling")
        catalog = json.loads(catalog_res[0].text)
        assert catalog["count"] == 3
        names = [r["name"] for r in catalog["recipes"]]
        assert names == [
            "custom_fish_contact_model",
            "event_moving_boundary",
            "tunnel_excavation_template",
        ]
        for rname in names:
            rec_res = await client.read_resource(f"itasca://recipes/modeling/{rname}")
            rec = json.loads(rec_res[0].text)
            assert rec["name"] == rname
            assert len(rec["code"]) > 200
            assert "fish " in rec["code"]


@pytest.mark.asyncio
async def test_status_without_job_id_returns_current_job(monkeypatch, tmp_path):
    server = FastMCP("job-status-default-id-test")
    gui_job.register(server, asyncio.Lock())
    monkeypatch.setattr(gui_job, "prepare_gui", AsyncMock(return_value={
        "product": "pfc3d", "port": 9012, "started": False,
        "instance": {"instance_id": "bridge", "pid": 51652},
    }))
    monkeypatch.setattr(gui_job, "_same_instance", AsyncMock())
    monkeypatch.setattr(gui_job, "_require_idle", AsyncMock())
    async with Client(server) as client:
        before = (await client.call_tool("itasca_gui_job", {"action": "status"})).structured_content
        assert before["ok"] is False
        assert "Unknown job_id" in before["error"]["message"]

        opened = (await client.call_tool("itasca_gui_job", {"action": "open", "work_dir": str(tmp_path)})).structured_content
        assert opened["ok"] is True
        job_id = opened["data"]["job_id"]

        status_no_id = (await client.call_tool("itasca_gui_job", {"action": "status"})).structured_content
        assert status_no_id["ok"] is True
        assert status_no_id["data"]["job_id"] == job_id
        assert status_no_id["data"]["state"] == "ready"


@pytest.mark.asyncio
@pytest.mark.parametrize("via", ["open_case", "close_save_before_close"])
async def test_f6_close_policy_case_saves_model_and_project_before_graceful_exit(monkeypatch, tmp_path, via):
    server = FastMCP(f"f6-case-{via}-test")
    saved_cmds = []

    @server.tool()
    async def itasca_execute_code(code: str, timeout: int) -> dict:
        saved_cmds.append(code)
        for line in code.splitlines():
            if "save '" in line:
                target = Path(line.split("save '", 1)[1].rsplit("'", 1)[0])
                target.write_bytes(b"saved-artifact")
        return {"ok": True, "data": {}}

    gui_job.register(server, asyncio.Lock())
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(gui_job, "prepare_gui", AsyncMock(return_value={
        "product": "pfc3d", "port": 9012, "started": True,
        "instance": {"instance_id": "bridge", "pid": 54321},
    }))
    monkeypatch.setattr(gui_job, "_same_instance", AsyncMock())
    monkeypatch.setattr(gui_job, "_require_idle", AsyncMock())
    stop = AsyncMock(return_value=(
        "proc  pfc3d900_gui  CLOSED pid=54321 forced=False\n"
        "port  9012 FREE\n"
        "STOP_RESULT "
        '{"Product":"pfc3d","Legacy":false,"Ok":true,"Failures":[],'
        '"CloseRequests":[{"pid":54321,"submitted":true,"error":null}],'
        '"At":"2026-11-17 10:35:00"}'
    ))
    monkeypatch.setattr(gui_job, "_run", stop)
    async with Client(server) as client:
        open_args = {"action": "open", "work_dir": str(tmp_path)}
        if via == "open_case":
            open_args["job_type"] = "case"
        opened = (await client.call_tool("itasca_gui_job", open_args)).structured_content
        assert opened["ok"]
        job_id = opened["data"]["job_id"]
        assert opened["data"]["job_type"] == ("case" if via == "open_case" else "auto")

        close_args = {"action": "close", "job_id": job_id}
        if via == "close_save_before_close":
            close_args["save_before_close"] = True
        closed = (await client.call_tool("itasca_gui_job", close_args)).structured_content
        assert closed["ok"], closed
        assert closed["data"]["state"] == "closed"
        assert closed["data"]["saved_model"].endswith(".sav")
        assert closed["data"]["saved_project"].endswith(".prj")
        assert closed["data"]["close_evidence"]["ClosePolicy"] == "case_save_graceful"
        assert any("model save" in c for c in saved_cmds)
        assert any("project save" in c for c in saved_cmds)
        assert "-GracefulOnly" in stop.await_args.args


@pytest.mark.asyncio
async def test_f6_close_policy_test_discards_without_save_and_allows_presentation_failed(monkeypatch, tmp_path):
    server = FastMCP("f6-test-discard")
    gui_job.register(server, asyncio.Lock())
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(gui_job, "prepare_gui", AsyncMock(return_value={
        "product": "pfc3d", "port": 9012, "started": True,
        "instance": {"instance_id": "bridge", "pid": 65432},
    }))
    monkeypatch.setattr(gui_job, "_same_instance", AsyncMock())
    monkeypatch.setattr(gui_job, "_require_idle", AsyncMock())
    stop = AsyncMock(return_value=(
        "proc  pfc3d900_gui  CLOSED pid=65432 forced=False\n"
        "port  9012 FREE\n"
        "STOP_RESULT "
        '{"Product":"pfc3d","Legacy":false,"Ok":true,"Failures":[],'
        '"CloseRequests":[{"pid":65432,"submitted":true,"error":null}],'
        '"At":"2026-11-17 10:36:00"}'
    ))
    monkeypatch.setattr(gui_job, "_run", stop)
    async with Client(server) as client:
        opened = (await client.call_tool("itasca_gui_job", {
            "action": "open", "work_dir": str(tmp_path), "job_type": "test",
        })).structured_content
        job_id = opened["data"]["job_id"]
        assert opened["data"]["job_type"] == "test"

        # Conflicting close flags are rejected cleanly
        conflict = (await client.call_tool("itasca_gui_job", {
            "action": "close", "job_id": job_id, "save_before_close": True,
        })).structured_content
        assert not conflict["ok"]

        closed = (await client.call_tool("itasca_gui_job", {
            "action": "close", "job_id": job_id,
        })).structured_content
        assert closed["ok"], closed
        assert closed["data"]["state"] == "closed"
        assert closed["data"]["close_evidence"]["ClosePolicy"] == "test_discard"
        assert closed["data"]["saved_model"] is None
        assert ("-DialogAction", "Discard") == stop.await_args.args[-3:-1] or "Discard" in stop.await_args.args
