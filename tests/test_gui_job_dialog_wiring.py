"""Wiring: itasca_gui_job close passes -DialogAction Discard only with discard_unsaved, and only for the expected pid.

Mocked stop helper: this proves the argument vector, not the behaviour of a real Qt dialog (see
revision-2/dialog/close-24748.txt for the one real run).
"""
import asyncio
from unittest.mock import AsyncMock

import pytest
from fastmcp import Client, FastMCP

from itasca_personal import gui_job

STOP_OUTPUT = (
    "proc  pfc3d900_gui  CLOSED pid=321 forced=False\n"
    "port  9012 FREE\n"
    "STOP_RESULT "
    '{"Product":"pfc3d","Legacy":false,"Ok":true,"Failures":[],'
    '"CloseRequests":[{"pid":321,"submitted":false,"error":null,"dialog":"{}"}],"At":"2026-11-12 12:00:00"}'
)


@pytest.mark.asyncio
@pytest.mark.parametrize("discard,tail", [
    (False, ("-KeepOrphans", "-GracefulOnly")),
    (True, ("-KeepOrphans", "-DialogAction", "Discard")),
])
async def test_close_passes_dialog_action_only_for_discard(monkeypatch, tmp_path, discard, tail):
    server = FastMCP("job-dialog-wiring-test")
    gui_job.register(server, asyncio.Lock())
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(gui_job, "prepare_gui", AsyncMock(return_value={
        "product": "pfc3d", "port": 9012, "started": True, "instance": {"instance_id": "b", "pid": 321}}))
    monkeypatch.setattr(gui_job, "_same_instance", AsyncMock())
    monkeypatch.setattr(gui_job, "_require_idle", AsyncMock())
    stop = AsyncMock(return_value=STOP_OUTPUT)
    monkeypatch.setattr(gui_job, "_run", stop)
    monkeypatch.setattr(gui_job, "_await_release", AsyncMock())

    async def execute(job, *args):
        job.state = "completed"
        (job.directory / "run.json").write_text("{}", encoding="utf-8")
        (job.directory / "final.png").write_bytes(b"x")
    monkeypatch.setattr(gui_job, "_execute", execute)
    script = tmp_path / "case.py"
    script.write_text("pass\n", encoding="utf-8")
    async with Client(server) as client:
        async def call(action, **kw):
            return (await client.call_tool("itasca_gui_job", {"action": action, **kw})).structured_content
        job_id = (await call("open", work_dir=str(tmp_path)))["data"]["job_id"]
        await call("run", job_id=job_id, entry_script=str(script))
        await asyncio.sleep(0.05)
        closed = await call("close", job_id=job_id, discard_unsaved=discard)
    assert closed["ok"], closed
    args = stop.await_args.args
    assert tuple(args[-len(tail):]) == tail
    assert ("-DialogAction" in args) is discard
    assert args[args.index("-ExpectedPid") + 1] == "321"
