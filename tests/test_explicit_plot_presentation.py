import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastmcp.tools.tool import ToolResult

from itasca_personal import gui_plot, gui_workflow


def application(*, reveal=True, minimized=False, main_visible=True, attach_to_main=True, parked=False):
    app = SimpleNamespace(selected="unrelated old dock")

    class ReadOnlyMain(SimpleNamespace):
        def __getattribute__(self, name):
            if name in {"onShowPlot", "showNormal", "raise_", "activateWindow"}:
                raise AssertionError("Qt presentation methods must not be accessed")
            return super().__getattribute__(name)

    def widget(cls, parent=None, title=lambda: ""):
        return SimpleNamespace(metaObject=lambda: SimpleNamespace(className=lambda: cls),
            windowTitle=title, objectName=lambda: cls, isVisible=lambda: True,
            parentWidget=lambda: parent, visibleRegion=lambda: SimpleNamespace(isEmpty=lambda: False),
            width=lambda: 855, height=lambda: 876)

    main = ReadOnlyMain(**vars(widget("itascaxd::MainWindow")))
    main.inherits = lambda cls: cls == "QMainWindow"
    main.isVisible = lambda: main_visible
    main.isMinimized = lambda: minimized
    app.topLevelWidgets = lambda: [main]
    container = widget("ParkedWidget" if parked else "QWidget", main if attach_to_main else None)
    viewer = widget("itascaxd::TiledViewer", container)
    dock = widget("itascaxd::ItascaDockWidget", viewer, lambda: app.selected)
    page = widget("itasca2d::PlotPage", dock)
    display = widget("itasca2d::PlotDisplay", page)
    app.allWidgets = lambda: [dock, page, display]
    def forbidden():
        raise AssertionError("The Qt event loop must not be pumped")

    app.processEvents = forbidden
    app.native_command = lambda text: setattr(app, "selected", text.split("'")[1]) if reveal and text.endswith(" current") else None
    return app


def engine(count=2, error=None, application=None):
    commands = []

    def command(text):
        commands.append(text)
        if error and text.endswith(" current"):
            raise RuntimeError(error)
        if application is not None:
            application.native_command(text)

    return SimpleNamespace(command=command, commands=commands, cycle=lambda: 4447,
                           ball=SimpleNamespace(count=lambda: count))


def test_existing_empty_live_plot_is_rebuilt_and_explicitly_selected():
    app = application()
    it = engine(application=app)
    result = gui_plot.present_engine_plot(it, "MCP Live Model", refresh_model=True, require_model=True,
                                          application=app)
    assert "plot 'MCP Live Model' clear" in it.commands
    assert "plot 'MCP Live Model' item create ball" in it.commands
    assert "plot view reset" in it.commands
    assert result["current_requested"] == "MCP Live Model" and result["model_count"] == 2
    assert result["visible"] and result["cycle"] == 4447


def test_unrelated_visible_dock_does_not_prove_requested_plot_visible():
    with pytest.raises(RuntimeError, match="not actually visible"):
        gui_plot.present_engine_plot(engine(), "current-stage", application=application(reveal=False))


def test_non_qobject_inventory_entry_does_not_mask_real_target_or_prove_visibility():
    app = application()
    widgets = app.allWidgets()
    app.allWidgets = lambda: [SimpleNamespace(), *widgets]
    observed = gui_plot.present_engine_plot(engine(application=app), "current-stage", application=app)
    assert observed["visible"] and observed["ignored_invalid_widgets"] == 1
    app.allWidgets = lambda: [SimpleNamespace()]
    assert not gui_plot.inspect_engine_plot(engine(), "current-stage", application=app)["visible"]


def test_already_visible_exact_target_uses_only_native_presentation():
    app = application()
    app.selected = "current-stage"
    it = engine()
    observed = gui_plot.present_engine_plot(it, "current-stage", application=app)
    assert observed["visible"] and observed["reused_visible_target"]
    assert "plot 'current-stage' current" in it.commands
    assert "plot 'current-stage' show" in it.commands


@pytest.mark.parametrize("state", [
    {"minimized": True}, {"main_visible": False}, {"attach_to_main": False}, {"parked": True},
])
def test_native_command_success_does_not_prove_visible_main_contents(state):
    app = application(**state)
    it = engine(application=app)
    with pytest.raises(RuntimeError, match="not actually visible"):
        gui_plot.present_engine_plot(it, "current-stage", application=app)
    assert "plot 'current-stage' current" in it.commands
    assert "plot 'current-stage' show" in it.commands


def test_after_return_observation_is_read_only_and_does_not_reuse_visible_receipt():
    app = application()
    it = engine(application=app)
    assert gui_plot.present_engine_plot(it, "current-stage", application=app)["visible"]
    commands = list(it.commands)
    app.selected = "another-stage"
    observed = gui_plot.inspect_engine_plot(it, "current-stage", application=app)
    assert not observed["visible"]
    assert it.commands == commands


def test_arbitrary_selection_error_does_not_create_an_empty_plot():
    it = engine(error="engine/license unavailable")
    with pytest.raises(RuntimeError, match="Could not select"):
        gui_plot.present_engine_plot(it, "MCP Live Model", refresh_model=True, application=application())
    assert not any("create" in text for text in it.commands)


def test_restore_does_not_report_empty_model_as_presented():
    with pytest.raises(RuntimeError, match="has no ball"):
        gui_plot.present_engine_plot(engine(count=0), "MCP Live Model", refresh_model=True,
                                     require_model=True, application=application())


@pytest.mark.parametrize("code,expected", [
    ("import itasca\nitasca.command(\"model restore 'loaded.sav'\")", True),
    ("it.command(f\"project restore '{path}'\")", True),
    ("print(\"model restore 'not executed'\")", False),
    ("# it.command(\"model restore 'comment'\")\npass", False),
    ("it.command(\"fish list symbols\")", False),
])
def test_restore_detection_uses_executed_command_calls(code, expected):
    assert gui_workflow.code_restores_model(code) is expected


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["correct", "wrong_target", "empty", "suppressed"])
async def test_explicit_front_requires_target_and_contents(monkeypatch, kind):
    payload = {"name": "current-stage", "current_requested": "current-stage", "current_command_completed": True,
               "visible": True, "window_visible": True, "window_minimized": False, "model_count": 2,
               "main_content_visible": True}
    marker = "PLOT_PRESENT "
    if kind == "wrong_target":
        payload["name"] = "old-stage"
    elif kind == "empty":
        payload["model_count"] = 0
    elif kind == "suppressed":
        marker = "PLOT_FRONT "
        payload = {"suppressed": True, "visible": False}
    client = SimpleNamespace(execute_code=AsyncMock(return_value={"status": "success", "data": {"output": marker + json.dumps(payload)}}))
    monkeypatch.setattr(gui_workflow, "get_bridge_client", AsyncMock(return_value=client))
    if kind == "correct":
        assert (await gui_workflow._front_plot("ball", target="current-stage", require_model=True))["visible"]
    else:
        with pytest.raises(gui_workflow.PlotPreflightError):
            await gui_workflow._front_plot("ball", target="current-stage", require_model=True)


@pytest.mark.asyncio
async def test_restore_display_failure_preserves_execution_success_and_forbids_reexecution(monkeypatch):
    monkeypatch.delenv("ITASCA_MCP_INTERNAL_GUI_PROBE", raising=False)
    monkeypatch.setattr(gui_workflow, "_check_no_active_tasks", AsyncMock())
    monkeypatch.setattr(gui_workflow, "prepare_gui", AsyncMock(side_effect=[{"instance": {"pid": 9}}, RuntimeError("target dock hidden")]))
    downstream = AsyncMock(return_value=ToolResult(content="done", structured_content={"ok": True, "data": {"restored": True}}))
    context = SimpleNamespace(message=SimpleNamespace(name="itasca_execute_code", arguments={"code": "it.command(\"model restore 'x.sav'\")"}))
    result = await gui_workflow.VisibleGuiWorkflow().on_call_tool(context, downstream)
    assert result.structured_content["error"]["code"] == "restore_presentation_failed"
    assert result.structured_content["error"]["details"]["execution_completed"] is True
    assert result.structured_content["error"]["details"]["dispatched"] is True
    assert downstream.await_count == 1
