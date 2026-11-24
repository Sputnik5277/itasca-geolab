from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import httpx

from itasca_personal import gui_workflow as workflow


@pytest.mark.asyncio
async def test_plot_transport_failure_reports_underlying_error(monkeypatch):
    async def execute(**_):
        try:
            raise httpx.ReadError("")
        except httpx.ReadError as cause:
            raise ConnectionError("execute_code failed: ") from cause

    monkeypatch.setattr(workflow, "get_bridge_client", AsyncMock(
        return_value=SimpleNamespace(execute_code=execute),
    ))
    with pytest.raises(workflow.PlotPreflightError, match="ReadError"):
        await workflow._front_plot("ball")


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["itasca_execute_code", "itasca_execute_task"])
async def test_preflight_failure_never_dispatches(monkeypatch, name):
    monkeypatch.delenv("ITASCA_MCP_INTERNAL_GUI_PROBE", raising=False)
    monkeypatch.setattr(workflow, "prepare_gui", AsyncMock(side_effect=RuntimeError("no split")))
    downstream = AsyncMock()
    result = await workflow.VisibleGuiWorkflow().on_call_tool(
        SimpleNamespace(message=SimpleNamespace(name=name)), downstream
    )
    assert result.structured_content["error"]["code"] == "gui_preflight_failed"
    assert result.structured_content["error"]["details"]["dispatched"] is False
    assert result.structured_content["timings"]["total_tool_ms"] >= result.structured_content["timings"]["preflight_ms"] >= 0.0
    downstream.assert_not_awaited()


@pytest.mark.asyncio
async def test_status_does_not_touch_gui(monkeypatch):
    prepare = AsyncMock()
    monkeypatch.setattr(workflow, "prepare_gui", prepare)
    downstream = AsyncMock(return_value="status")
    context = SimpleNamespace(message=SimpleNamespace(name="itasca_check_task_status"))
    assert await workflow.VisibleGuiWorkflow().on_call_tool(context, downstream) == "status"
    prepare.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("port,product", [(9011, "flac3d"), (9012, "pfc3d"), (9013, "3dec"), (9014, "pfc2d")])
@pytest.mark.parametrize("cold", [False, True])
async def test_routes_prepare_expected_product(monkeypatch, port, product, cold):
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(workflow, "RUNTIME", workflow.HELPERS.parent)
    monkeypatch.setattr(workflow.sys, "platform", "win32")
    healthy = {"runtime_mode": "gui", "version": "0.6.12"}
    monkeypatch.setattr(workflow, "_health", AsyncMock(side_effect=[None, healthy] if cold else [healthy]))
    # A real split: the two frames meet at x=512 and do not overlap. The old
    # fixture here was "0,0 528x720" and "512,0 670x720", which covers 16 px of
    # each other - the verification accepted it because it only compared origins,
    # so this fixture was pinning a false positive.
    layout = f"codex pid=12 -> 0,0 512x720\n{product} pid=34 -> 512,0 512x720"
    display = 'DISPLAY_JSON {"ok":true,"reason":"already_at_target","target":"2560x1440"}'
    commands = AsyncMock(side_effect=[display] + (["launched"] if cold else []) + [layout])
    monkeypatch.setattr(workflow, "_run", commands)
    front = AsyncMock()
    monkeypatch.setattr(workflow, "_front_plot", front)

    await workflow.prepare_gui(f"http://127.0.0.1:{port}")

    calls = commands.await_args_list
    first = calls.pop(0).args
    assert first[-5:] == (str(workflow.HELPERS / "itasca_display_ensure.ps1"), "-Width", "2560", "-Height", "1440")
    if cold:
        assert calls.pop(0).args[-2:] == ("-Product", product.upper())
    assert calls[0].args[-2:] == ("-Product", product)
    front.assert_awaited_once_with({"flac3d": "zone active on", "3dec": "block"}.get(product, "ball"))


def test_split_rejects_product_only_or_overlaid_windows():
    with pytest.raises(RuntimeError, match="codex"):
        workflow._check_split("pfc3d pid=34 -> 512,0 670x720", "pfc3d")
    with pytest.raises(RuntimeError, match="side by side"):
        workflow._check_split("codex pid=12 -> 0,0 528x720\npfc3d pid=34 -> 0,0 670x720", "pfc3d")


@pytest.mark.parametrize("exists", [False, True])
def test_front_code_idempotent_creates_only_on_new(exists):
    import io
    import json
    import sys
    from contextlib import redirect_stdout
    from itasca_personal.gui_plot import FRONT_CODE

    issued = []

    class FakeItasca:
        def command(self, cmd: str) -> None:
            issued.append(cmd)
            if cmd == "plot 'MCP Live Model' show":
                docks[-1]._visible = True
            if cmd == "plot 'MCP Live Model' current" and not exists:
                raise RuntimeError("missing plot")

    code = FRONT_CODE.replace("__NAME__", "MCP Live Model").replace("__ITEM__", "ball")
    sys.modules["itasca"] = FakeItasca()
    try:
        buf = io.StringIO()
        with redirect_stdout(buf):
            exec(compile(code, "<front_code>", "exec"), {"__name__": "__main__"})
    finally:
        sys.modules.pop("itasca", None)

    line = next(ln for ln in buf.getvalue().splitlines() if ln.startswith("PLOT_FRONT "))
    payload = json.loads(line.removeprefix("PLOT_FRONT "))
    assert payload["state"] == ("EXISTS" if exists else "CREATED")
    if not exists:
        assert "plot 'MCP Live Model' clear" in issued
        assert "plot 'MCP Live Model' legend active true placement left" in issued
        assert any(cmd.startswith("plot 'MCP Live Model' item create ball color-by vector-attribute 'displacement'") for cmd in issued)
        assert not any(cmd.startswith("plot 'MCP Live Model' item create fracture") for cmd in issued)
        assert "plot 'MCP Live Model' view reset" in issued
    else:
        # Idempotency: when plot already exists, do not clear, recreate items, or reset view
        assert "plot 'MCP Live Model' clear" not in issued
        assert "plot 'MCP Live Model' item create ball" not in issued
        assert "plot 'MCP Live Model' view reset" not in issued


@pytest.mark.asyncio
async def test_execute_code_blocked_when_tracked_task_running(monkeypatch):
    client = AsyncMock()
    client.list_tasks = AsyncMock(return_value={
        "status": "success",
        "data": [{"task_id": "task_abc", "status": "running"}],
        "pagination": {"total_count": 1},
    })
    monkeypatch.setattr(workflow, "get_bridge_client", AsyncMock(return_value=client))
    monkeypatch.setattr(workflow, "prepare_gui", AsyncMock())
    downstream = AsyncMock()
    context = SimpleNamespace(message=SimpleNamespace(name="itasca_execute_code", arguments={"code": "print(1)"}))
    result = await workflow.VisibleGuiWorkflow().on_call_tool(context, downstream)
    assert result.structured_content["error"]["code"] == "gui_preflight_failed"
    assert "Cannot execute_code while tracked task 'task_abc' is running" in result.structured_content["error"]["message"]
    client.list_tasks.assert_awaited_once_with(offset=0, limit=100)
    downstream.assert_not_awaited()


@pytest.mark.asyncio
async def test_execute_code_pagination_finds_running_task_on_later_page(monkeypatch):
    client = AsyncMock()
    page1 = [{"task_id": f"t_{i}", "status": "completed"} for i in range(100)]
    page2 = [{"task_id": "t_late", "status": "running"}]
    client.list_tasks = AsyncMock(side_effect=[
        {"status": "success", "data": page1, "pagination": {"total_count": 101}},
        {"status": "success", "data": page2, "pagination": {"total_count": 101}},
    ])
    monkeypatch.setattr(workflow, "get_bridge_client", AsyncMock(return_value=client))
    monkeypatch.setattr(workflow, "prepare_gui", AsyncMock())
    downstream = AsyncMock()
    context = SimpleNamespace(message=SimpleNamespace(name="itasca_execute_code", arguments={"code": "print(1)"}))
    result = await workflow.VisibleGuiWorkflow().on_call_tool(context, downstream)
    assert result.structured_content["error"]["code"] == "gui_preflight_failed"
    assert "Cannot execute_code while tracked task 't_late' is running" in result.structured_content["error"]["message"]
    assert client.list_tasks.await_count == 2
    assert client.list_tasks.await_args_list[0].kwargs == {"offset": 0, "limit": 100}
    assert client.list_tasks.await_args_list[1].kwargs == {"offset": 100, "limit": 100}
    downstream.assert_not_awaited()


@pytest.mark.asyncio
async def test_execute_code_rejects_on_bridge_list_tasks_error(monkeypatch):
    client = AsyncMock()
    client.list_tasks = AsyncMock(return_value={"status": "error", "message": "bridge unreachable"})
    monkeypatch.setattr(workflow, "get_bridge_client", AsyncMock(return_value=client))
    monkeypatch.setattr(workflow, "prepare_gui", AsyncMock())
    downstream = AsyncMock()
    context = SimpleNamespace(message=SimpleNamespace(name="itasca_execute_code", arguments={"code": "print(1)"}))
    result = await workflow.VisibleGuiWorkflow().on_call_tool(context, downstream)
    assert result.structured_content["error"]["code"] == "gui_preflight_failed"
    assert "Could not verify active Bridge tasks: bridge unreachable" in result.structured_content["error"]["message"]
    downstream.assert_not_awaited()


@pytest.mark.asyncio
async def test_execute_code_allows_when_all_tasks_terminal(monkeypatch):
    client = AsyncMock()
    client.list_tasks = AsyncMock(return_value={
        "status": "success",
        "data": [{"task_id": "t1", "status": "completed"}, {"task_id": "t2", "status": "failed"}],
        "pagination": {"total_count": 2},
    })
    monkeypatch.setattr(workflow, "get_bridge_client", AsyncMock(return_value=client))
    monkeypatch.setattr(workflow, "prepare_gui", AsyncMock())
    downstream = AsyncMock(return_value="executed_ok")
    context = SimpleNamespace(message=SimpleNamespace(name="itasca_execute_code", arguments={"code": "print(1)"}))
    res = await workflow.VisibleGuiWorkflow().on_call_tool(context, downstream)
    assert res == "executed_ok"
    downstream.assert_awaited_once()


def test_front_code_suppresses_fronting_when_case_plot_is_visible():
    import io
    import json
    import sys
    from contextlib import redirect_stdout
    from itasca_personal.gui_plot import FRONT_CODE

    class FakeMetaObject:
        def __init__(self, class_name):
            self._cn = class_name
        def className(self):
            return self._cn

    class FakeDockWidget:
        def __init__(self, title, visible):
            self._title = title
            self._visible = visible
            self._meta = FakeMetaObject("ItascaDockWidget")
        def metaObject(self):
            return self._meta
        def windowTitle(self):
            return self._title
        def isVisible(self):
            return self._visible

    class FakeTopLevel:
        def __init__(self):
            self.onShowPlot_called = []
        def onShowPlot(self, name, arg=0):
            self.onShowPlot_called.append((name, arg))

    top_level = FakeTopLevel()
    dock_case = FakeDockWidget("the system", True)
    dock_mcp = FakeDockWidget("MCP Live Model", False)

    class FakeApp:
        def processEvents(self):
            pass
        def topLevelWidgets(self):
            return [top_level]
        def allWidgets(self):
            return [dock_case, dock_mcp]

    class FakeRegistrar:
        _widgets = SimpleNamespace(QApplication=SimpleNamespace(instance=lambda: FakeApp()))
        def _connect_editor(self):
            pass

    class FakePf:
        @staticmethod
        def _get_registrar():
            return FakeRegistrar()

    class FakeItasca:
        def command(self, cmd: str) -> None:
            pass

    import types
    sys.modules["itasca"] = FakeItasca()
    _fake_pyside = types.ModuleType("PySide6")
    _fake_qtw = types.ModuleType("PySide6.QtWidgets")
    _fake_qtw.QApplication = SimpleNamespace(instance=lambda: FakeApp())
    _orig_ps6 = sys.modules.get("PySide6")
    _orig_qtw = sys.modules.get("PySide6.QtWidgets")
    sys.modules["PySide6"] = _fake_pyside
    sys.modules["PySide6.QtWidgets"] = _fake_qtw
    sys.modules["itasca_mcp_bridge"] = types.ModuleType("itasca_mcp_bridge")
    sys.modules["itasca_mcp_bridge.console"] = types.ModuleType("itasca_mcp_bridge.console")
    sys.modules["itasca_mcp_bridge.console.project_files"] = FakePf()
    try:
        code = FRONT_CODE.replace("__NAME__", "MCP Live Model").replace("__ITEM__", "ball")
        buf = io.StringIO()
        with redirect_stdout(buf):
            exec(compile(code, "<front_code>", "exec"), {"__name__": "__main__"})
    finally:
        sys.modules.pop("itasca", None)
        sys.modules.pop("itasca_mcp_bridge.console.project_files", None)
        sys.modules.pop("itasca_mcp_bridge.console", None)
        sys.modules.pop("itasca_mcp_bridge", None)
        if _orig_qtw is None:
            sys.modules.pop("PySide6.QtWidgets", None)
        else:
            sys.modules["PySide6.QtWidgets"] = _orig_qtw
        if _orig_ps6 is None:
            sys.modules.pop("PySide6", None)
        else:
            sys.modules["PySide6"] = _orig_ps6

    line = next(ln for ln in buf.getvalue().splitlines() if ln.startswith("PLOT_FRONT "))
    payload = json.loads(line.removeprefix("PLOT_FRONT "))
    assert payload["suppressed"] is True
    assert payload["suppressed_by"] == "the system"
    assert top_level.onShowPlot_called == []


def test_front_code_ignores_placeholder_and_system_docks():
    import io
    import json
    import sys
    import types
    from contextlib import redirect_stdout
    from itasca_personal.gui_plot import FRONT_CODE

    class FakeMetaObject:
        def __init__(self, class_name):
            self._cn = class_name
        def className(self):
            return self._cn

    class FakeDockWidget:
        def __init__(self, title, visible):
            self._title = title
            self._visible = visible
            self._meta = FakeMetaObject("ItascaDockWidget")
        def metaObject(self):
            return self._meta
        def windowTitle(self):
            return self._title
        def isVisible(self):
            return self._visible

    docks = [
        FakeDockWidget("[select content]", True),
        FakeDockWidget("FISH Global Symbols", True),
        FakeDockWidget("Project", True),
        FakeDockWidget("Console", True),
        FakeDockWidget("MCP Live Model", False),
    ]

    class FakeApp:
        def topLevelWidgets(self):
            return []
        def allWidgets(self):
            return docks

    class FakeRegistrar:
        _widgets = SimpleNamespace(QApplication=SimpleNamespace(instance=lambda: FakeApp()))
        def _connect_editor(self):
            pass

    class FakePf:
        @staticmethod
        def _get_registrar():
            return FakeRegistrar()

    issued = []

    class FakeItasca:
        def command(self, cmd: str) -> None:
            issued.append(cmd)

    sys.modules["itasca"] = FakeItasca()
    _fake_pyside = types.ModuleType("PySide6")
    _fake_qtw = types.ModuleType("PySide6.QtWidgets")
    _fake_qtw.QApplication = SimpleNamespace(instance=lambda: FakeApp())
    _orig_ps6 = sys.modules.get("PySide6")
    _orig_qtw = sys.modules.get("PySide6.QtWidgets")
    sys.modules["PySide6"] = _fake_pyside
    sys.modules["PySide6.QtWidgets"] = _fake_qtw
    sys.modules["itasca_mcp_bridge"] = types.ModuleType("itasca_mcp_bridge")
    sys.modules["itasca_mcp_bridge.console"] = types.ModuleType("itasca_mcp_bridge.console")
    sys.modules["itasca_mcp_bridge.console.project_files"] = FakePf()
    try:
        code = FRONT_CODE.replace("__NAME__", "MCP Live Model").replace("__ITEM__", "ball")
        buf = io.StringIO()
        with redirect_stdout(buf):
            exec(compile(code, "<front_code>", "exec"), {"__name__": "__main__"})
    finally:
        sys.modules.pop("itasca", None)
        sys.modules.pop("itasca_mcp_bridge.console.project_files", None)
        sys.modules.pop("itasca_mcp_bridge.console", None)
        sys.modules.pop("itasca_mcp_bridge", None)
        if _orig_qtw is None:
            sys.modules.pop("PySide6.QtWidgets", None)
        else:
            sys.modules["PySide6.QtWidgets"] = _orig_qtw
        if _orig_ps6 is None:
            sys.modules.pop("PySide6", None)
        else:
            sys.modules["PySide6"] = _orig_ps6

    line = next(ln for ln in buf.getvalue().splitlines() if ln.startswith("PLOT_FRONT "))
    payload = json.loads(line.removeprefix("PLOT_FRONT "))
    assert payload["suppressed"] is False
    assert payload["suppressed_by"] == ""
    assert payload["state"] == "EXISTS"
    assert payload["restored"] is True
    assert "plot 'MCP Live Model' current" in issued


@pytest.mark.asyncio
async def test_visible_gui_workflow_injects_timings_into_dict_structured_content(monkeypatch):
    client = AsyncMock()
    client.list_tasks = AsyncMock(return_value={"status": "success", "data": [], "pagination": {"total_count": 0}})
    monkeypatch.setattr(workflow, "get_bridge_client", AsyncMock(return_value=client))
    monkeypatch.setattr(workflow, "prepare_gui", AsyncMock(return_value={
        "product": "pfc3d", "port": 9012, "started": False, "instance": {"pid": 1, "instance_id": "i1"},
        "timings": {"display_ms": 1.2, "launch_ms": 0.0, "layout_ms": 3.4, "front_plot_ms": 2.1, "total_prepare_ms": 6.7},
    }))
    downstream = AsyncMock(return_value=SimpleNamespace(structured_content={"ok": True, "data": {"result": "1"}}))
    context = SimpleNamespace(message=SimpleNamespace(name="itasca_execute_code", arguments={"code": "print(1)"}))
    res = await workflow.VisibleGuiWorkflow().on_call_tool(context, downstream)
    t = res.structured_content["timings"]
    for key in ("preflight_ms", "prepare_breakdown", "call_next_ms", "restore_presentation_ms", "total_tool_ms"):
        assert key in t
    assert t["prepare_breakdown"]["total_prepare_ms"] == 6.7
    assert t["total_tool_ms"] >= t["preflight_ms"] >= 0.0


def test_gui_job_finalize_close_timings_computes_e2e_and_gap():
    import tempfile
    from pathlib import Path
    from itasca_personal import gui_job

    with tempfile.TemporaryDirectory() as td:
        job = gui_job.Job("j1", "http://127.0.0.1:9012", {"product": "pfc3d", "started": False, "instance": {"pid": 1, "instance_id": "x"}}, Path(td))
        job.timings["open_ms"] = 12.5
        job.timings["runs"].append({"run_wall_ms": 100.0, "submit_ms": 5.0, "solve_ms": 80.0})
        job.timings["short_codes"].append({"total_ms": 25.0})
        gui_job._finalize_close_timings(job, gui_job._timing_clock())
        snap = job.view()["timings"]
        assert snap["close_ms"] >= 0.0
        assert snap["total_e2e_ms"] >= 0.0
        assert snap["unaccounted_gap_ms"] >= 0.0
        assert isinstance(snap["live_elapsed_ms"], float)


@pytest.mark.asyncio
async def test_gui_job_execute_presentation_failed_preserves_result_completed(monkeypatch, tmp_path):
    import json
    from itasca_personal import gui_job

    job = gui_job.Job("j_pres", "http://127.0.0.1:9012", {"product": "pfc3d", "port": 9012, "started": False, "instance": {"pid": 1, "instance_id": "i1"}}, tmp_path)

    async def fake_run(*args, **kwargs):
        (tmp_path / "run.json").write_text(json.dumps({
            "task_id": "t_ok",
            "steps": {"status": {"task_status": "completed"}},
            "solver": {"status": "completed", "completed": True, "task_id": "t_ok"},
            "presentation": {"status": "failed", "step": "final_export", "reason": "export failed"},
            "timings": {"solve_ms": 42.0, "total_runner_ms": 50.0},
        }), encoding="utf-8")
        raise RuntimeError("runner exited 1")

    monkeypatch.setattr(gui_job, "_run", fake_run)
    await gui_job._execute(job, tmp_path / "case.py", "", 60)
    assert job.state == "presentation_failed"
    view = job.view()
    assert view["result_completed"] is True
    assert view["timings"]["runs"][-1]["state"] == "presentation_failed"
    assert view["timings"]["runs"][-1]["runner_timings"]["solve_ms"] == 42.0


def test_front_code_strips_dirty_asterisk_and_issues_show():
    import io
    import json
    import sys
    import types
    from contextlib import redirect_stdout
    from itasca_personal.gui_plot import FRONT_CODE

    class FakeMetaObject:
        def __init__(self, class_name):
            self._cn = class_name
        def className(self):
            return self._cn

    class FakeDockWidget:
        def __init__(self, title, visible):
            self._title = title
            self._visible = visible
            self._meta = FakeMetaObject("ItascaDockWidget")
        def metaObject(self):
            return self._meta
        def windowTitle(self):
            return self._title
        def isVisible(self):
            return self._visible

    docks = [
        FakeDockWidget("Console*", True),
        FakeDockWidget("Project*", True),
        FakeDockWidget("[select content]", True),
        FakeDockWidget("FISH Global Symbols", True),
        FakeDockWidget("MCP Live Model", False),
    ]
    class FakeApp:
        def topLevelWidgets(self):
            return []
        def allWidgets(self):
            return docks

    class FakeRegistrar:
        _widgets = SimpleNamespace(QApplication=SimpleNamespace(instance=lambda: FakeApp()))
        def _connect_editor(self):
            pass

    class FakePf:
        @staticmethod
        def _get_registrar():
            return FakeRegistrar()

    issued = []

    class FakeItasca:
        def command(self, cmd: str) -> None:
            issued.append(cmd)
            if cmd == "plot 'MCP Live Model' show":
                docks[-1]._visible = True

    sys.modules["itasca"] = FakeItasca()
    _fake_pyside = types.ModuleType("PySide6")
    _fake_qtw = types.ModuleType("PySide6.QtWidgets")
    _fake_qtw.QApplication = SimpleNamespace(instance=lambda: FakeApp())
    _orig_ps6 = sys.modules.get("PySide6")
    _orig_qtw = sys.modules.get("PySide6.QtWidgets")
    sys.modules["PySide6"] = _fake_pyside
    sys.modules["PySide6.QtWidgets"] = _fake_qtw
    sys.modules["itasca_mcp_bridge"] = types.ModuleType("itasca_mcp_bridge")
    sys.modules["itasca_mcp_bridge.console"] = types.ModuleType("itasca_mcp_bridge.console")
    sys.modules["itasca_mcp_bridge.console.project_files"] = FakePf()
    try:
        code = FRONT_CODE.replace("__NAME__", "MCP Live Model").replace("__ITEM__", "ball")
        buf = io.StringIO()
        with redirect_stdout(buf):
            exec(compile(code, "<front_code>", "exec"), {"__name__": "__main__"})
    finally:
        sys.modules.pop("itasca", None)
        sys.modules.pop("itasca_mcp_bridge.console.project_files", None)
        sys.modules.pop("itasca_mcp_bridge.console", None)
        sys.modules.pop("itasca_mcp_bridge", None)
        if _orig_qtw is None:
            sys.modules.pop("PySide6.QtWidgets", None)
        else:
            sys.modules["PySide6.QtWidgets"] = _orig_qtw
        if _orig_ps6 is None:
            sys.modules.pop("PySide6", None)
        else:
            sys.modules["PySide6"] = _orig_ps6

    line = next(ln for ln in buf.getvalue().splitlines() if ln.startswith("PLOT_FRONT "))
    payload = json.loads(line.removeprefix("PLOT_FRONT "))
    assert payload["suppressed"] is False
    assert payload["suppressed_by"] == ""
    assert payload["visible"] is True
    assert "plot 'MCP Live Model' current" in issued
    assert "plot 'MCP Live Model' show" in issued


@pytest.mark.asyncio
async def test_gui_job_execute_final_plot_front_decoupled_to_warning_and_completed(monkeypatch, tmp_path):
    import json
    from itasca_personal import gui_job

    job = gui_job.Job("j_front", "http://127.0.0.1:9012", {"product": "pfc3d", "port": 9012, "started": False, "instance": {"pid": 1, "instance_id": "i1"}}, tmp_path)

    async def fake_run(*args, **kwargs):
        (tmp_path / "run.json").write_text(json.dumps({
            "task_id": "t_ok",
            "steps": {"status": {"task_status": "completed"}},
            "solver": {"status": "completed", "completed": True, "task_id": "t_ok"},
            "presentation": {"status": "failed", "step": "final_plot_front", "reason": "Console* suppressed"},
            "timings": {"solve_ms": 42.0, "total_runner_ms": 50.0},
        }), encoding="utf-8")
        raise RuntimeError("runner exited 1")

    monkeypatch.setattr(gui_job, "_run", fake_run)
    await gui_job._execute(job, tmp_path / "case.py", "", 60)
    assert job.state == "completed"
    assert job.error is None
    view = job.view()
    assert view["result_completed"] is True
    assert view["presentation"]["status"] == "warning"
    assert len(view["receipt"]["warnings"]) == 1
    assert view["timings"]["runs"][-1]["state"] == "completed"


def test_build_live_3cloud_commands_single_window_aligned():
    from itasca_personal import gui_plot

    cmds = gui_plot.build_live_3cloud_commands(
        group_colors={"Default=ceng1": "coral", "Default=ceng2": "gold"}
    )
    joined = "\n".join(cmds)
    assert "splitDockWidget" not in joined
    assert "translate (0, 0, 0.125)" in joined
    assert "numeric-attribute 'extra' 1" in joined
    assert "translate (0, 0, -0.125)" in joined
    assert "chart-history" in joined
    assert "center (0.075,0.0,0.0)" in joined
