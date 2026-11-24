from pathlib import Path

import pytest

from itasca_personal.case_workflow import WorkflowError, _check_unregistered
from itasca_personal.gui_job import Job
from itasca_personal import server as personal_server


def test_guard_blocks_external_plotting_and_split_dock(tmp_path: Path) -> None:
    with pytest.raises(WorkflowError, match="External plotting"):
        _check_unregistered("import matplotlib.pyplot as plt\n", tmp_path)
    with pytest.raises(WorkflowError, match="External plotting"):
        _check_unregistered("from PIL import Image\n", tmp_path)
    with pytest.raises(WorkflowError, match="splitDockWidget"):
        _check_unregistered("win.splitDockWidget(a, b, 1)\n", tmp_path)


def test_guard_blocks_smoothjoint_type_activate_crash(tmp_path: Path) -> None:
    bad = (
        "import itasca\n"
        "itasca.command(\"fracture contact-model model 'smoothjoint' install distance 0.001 type 'ball-ball' activate\")\n"
    )
    with pytest.raises(WorkflowError, match="Qt5Core.dll"):
        _check_unregistered(bad, tmp_path)


def test_guard_allows_comments_safe_smoothjoint_and_postsolve_fragment(tmp_path: Path) -> None:
    good = (
        "# matplotlib and PIL are only mentioned in a comment\n"
        "import itasca\n"
        "itasca.command(\"; fracture contact-model type 'ball-ball' activate\")\n"
        "itasca.command(\"fracture contact-model model 'smoothjoint' install distance 0.001\")\n"
        "itasca.command(\"fragment compute\")\n"
    )
    _check_unregistered(good, tmp_path)


def test_completed_job_view_exposes_monitor_and_plot_next_tools(tmp_path: Path) -> None:
    job = Job(
        id="job-test",
        directory=tmp_path,
        url="http://127.0.0.1:9012",
        route={"product": "pfc3d", "port": 9012, "started": False, "instance": {"instance_id": "i1", "pid": 1}},
        state="completed",
    )
    view = job.view()
    assert view["recommended_next_tools"] == ["itasca_history_read", "itasca_user_figure"]


def test_server_instructions_declare_mandatory_mainline() -> None:
    text = personal_server.mcp.instructions or ""
    assert "Mandatory Mainline (Code -> Plot -> Monitor, zero GUI restart)" in text
    assert "NEVER close and reopen PFC3D" in text


def test_present_engine_plot_3cloud_preset_does_not_degrade_to_single_ball(monkeypatch) -> None:
    from itasca_personal import gui_plot

    commands: list[str] = []

    class FakeBall:
        def count(self) -> int:
            return 10

    class FakeEngine:
        ball = FakeBall()

        def command(self, cmd: str) -> None:
            commands.append(cmd)

        def cycle(self) -> int:
            return 50

    monkeypatch.setattr(
        gui_plot,
        "inspect_engine_plot",
        lambda engine, name, item, **kw: {
            "name": name,
            "visible": True,
            "window_visible": True,
            "window_minimized": False,
            "main_content_visible": True,
            "model_count": 10,
        },
    )
    res = gui_plot.present_engine_plot(
        FakeEngine(),
        "MCP Live Model",
        "ball",
        refresh_model=True,
        application=object(),
        preset="3cloud",
    )
    assert res["items_refreshed"] is True
    assert any("item create fracture" in c for c in commands)
    assert any("item create chart-history" in c for c in commands)
    assert not any(c.strip().endswith("item create ball") for c in commands)


def test_hybrid_postsolve_and_progress_json(tmp_path: Path) -> None:
    import json
    from itasca_personal.case_workflow import build_hybrid_postsolve_commands, write_hybrid_progress
    from itasca_personal.gui_job import _write_progress

    sav = tmp_path / "solved.sav"
    png = tmp_path / "out.png"
    cmds = build_hybrid_postsolve_commands(str(sav), export_path=str(png))
    assert cmds[0].startswith("model restore ")
    assert any("item create fracture" in c for c in cmds)
    assert any("export bitmap" in c for c in cmds)

    hp = write_hybrid_progress(tmp_path / "hybrid", stage="sav_ready", sav_path=str(sav), export_path=str(png))
    assert json.loads(hp.read_text(encoding="utf-8"))["stage"] == "sav_ready"

    job = Job(
        id="job-prog",
        directory=tmp_path,
        url="http://127.0.0.1:9012",
        route={"product": "pfc3d", "port": 9012, "started": False, "instance": {"instance_id": "i1", "pid": 1}},
        live_plot_preset="3cloud",
    )
    jp = _write_progress(job, status="running", detail="50 cycles")
    data = json.loads(jp.read_text(encoding="utf-8"))
    assert data["status"] == "running"
    assert data["live_plot_preset"] == "3cloud"


def test_user_figure_engine_script_restores_live_plot_front() -> None:
    from itasca_personal import user_figure

    text = user_figure.ENGINE_SCRIPT.read_text(encoding="utf-8")
    assert "def _restore_live_plot_front():" in text
    assert "plot 'MCP Live Model' current" in text
    assert "plot 'MCP Live Model' show" in text
    assert text.count("_restore_live_plot_front()") >= 3


def test_build_live_3cloud_commands_compact_titles_and_fonts() -> None:
    from itasca_personal.gui_plot import build_live_3cloud_commands, build_mode_b_commands

    cmds = "\n".join(build_live_3cloud_commands())
    assert "size 25,55" in cmds
    assert "scaled labels active true size 18" in cmds
    assert "应力-应变曲线 (青:轴向应力)' size 14 family 'Microsoft YaHei'" in cmds
    assert "微裂纹演化 (青:总 绿:拉 红:剪)' size 14 family 'Microsoft YaHei'" in cmds
    assert "labels active true size 14" in cmds
    assert "marks active true size 9" in cmds
    assert "position 52 51 size 46 44" in cmds
    assert "shape fracture shrink-factor target 0.05" in cmds
    assert "plot 'MCP Live Model' update on" in cmds

    mb = "\n".join(
        build_mode_b_commands(
            stress_tab="s.tab",
            crack_total_tab="ct.tab",
            crack_tension_tab="cten.tab",
            crack_shear_tab="cs.tab",
        )
    )
    assert "table 's_stress' import 's.tab'" in mb
    assert "chart-table active on" in mb
    assert "title active true text '单轴压缩应力-应变曲线' size 8" in mb
    assert "size 25,55" in mb
    assert "scaled labels active true size 18" in mb
    assert "labels active true size 14" in mb
    assert "labels active true size 9" not in mb

    mb_age = "\n".join(
        build_mode_b_commands(
            fracture_color_mode="age",
            upper_curves=(("c1", "c1.tab", "blue", 2, "solid"), ("c2", "c2.tab", "red", 2, "dash")),
            lower_curves=(("l1", "l1.tab", "green", 3, "solid"),),
        )
    )
    assert "color-by numeric-attribute 'age'" in mb_age
    assert "table 'c2' import 'c2.tab'" in mb_age


def test_gates_block_blind_probe_post_peak_save_and_missing_table_import(tmp_path: Path) -> None:
    from itasca_personal.case_workflow import preflight

    probe = tmp_path / "probe_blind.py"
    probe.write_text("import itasca\n", encoding="utf-8")
    with pytest.raises(WorkflowError, match="Blind probe guard"):
        preflight(entry_script=str(probe), reserve_hops=False)

    with pytest.raises(WorkflowError, match="Post-peak crash guard"):
        _check_unregistered("import itasca\nitasca.command('contact delete range contact inactive')\n", tmp_path)

    with pytest.raises(WorkflowError, match="Post-peak save guard"):
        _check_unregistered("import itasca\nitasca.command('; post-peak\\nmodel save \"bad.sav\"')\n", tmp_path)

    with pytest.raises(WorkflowError, match="C41 static probe"):
        _check_unregistered("import itasca\nitasca.command(\"plot 'p' item create chart-table table 't1'\")\n", tmp_path)


def test_job_case_root_mutex_field() -> None:
    job = Job(id="j1", directory=Path("."), url="http://127.0.0.1:9012", route={"product": "pfc3d", "port": 9012, "started": False, "instance": {"instance_id": "i1", "pid": 1}})
    assert job.case_root is None
def _scan_disallowed_engine_imports(path: Path) -> list[str]:
    """Return forbidden third-party/MCP imports reachable outside register()."""
    import ast

    forbidden = {"pydantic", "mcp", "itasca_mcp", "fastmcp", "httpx"}
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    hits: list[str] = []

    def _visit(node: ast.AST, in_register: bool) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            child_in_register = in_register or (node.name == "register")
            for child in node.body:
                _visit(child, child_in_register)
            return
        if isinstance(node, ast.ClassDef):
            for child in node.body:
                _visit(child, in_register)
            return
        if not in_register:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".", 1)[0]
                    if root in forbidden:
                        hits.append(f"{path.name}:{node.lineno}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                root = (node.module or "").split(".", 1)[0]
                if root in forbidden:
                    hits.append(f"{path.name}:{node.lineno}: from {node.module} import ...")
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                _visit(child, in_register)

    for stmt in tree.body:
        _visit(stmt, False)
    return hits


def test_engine_shared_modules_forbid_non_stdlib_runtime_imports() -> None:
    src_dir = Path(__file__).resolve().parents[1] / "src" / "itasca_personal"
    for name in ("gui/gui_plot.py", "official_plots.py", "native_plot_verification.py", "plot_style_contract.py"):
        assert _scan_disallowed_engine_imports(src_dir / name) == []


def test_ssot_case_count_and_production_session_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    import json
    from fastmcp import Client, FastMCP
    from itasca_personal.case_workflow import catalog
    from itasca_personal.gui_workflow import VisibleGuiWorkflow

    case_count = len(catalog())
    text = personal_server.mcp.instructions or ""
    assert f"all {case_count} modular official recipes" in text

    cfg_path = Path(r"C:\Users\win\.gemini\config\mcp_config.json")
    if cfg_path.is_file():
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        for srv_name in ("itasca-pfc3d", "itasca-flac3d"):
            env = cfg["mcpServers"][srv_name]["env"]
            assert env.get("ITASCA_ENFORCE_SESSION_GATE") == "1"

    monkeypatch.setenv("ITASCA_ENFORCE_SESSION_GATE", "1")
    monkeypatch.delenv("ITASCA_DYNAMIC_TOOL_VISIBILITY", raising=False)
    gate_srv = FastMCP("ssot-gate-test")

    @gate_srv.tool()
    def itasca_query_doc(q: str) -> dict:
        return {"ok": True, "q": q}

    @gate_srv.tool()
    def itasca_execute_code(code: str) -> dict:
        return {"ok": True, "code": code}

    gate_srv.add_middleware(VisibleGuiWorkflow(job_active=lambda: False))

    async def _probe() -> tuple[int, dict]:
        async with Client(gate_srv) as client:
            tools = await client.list_tools()
            res = await client.call_tool("itasca_execute_code", {"code": "print(1)"})
            return len(tools), res.structured_content

    n_tools, res = asyncio.run(_probe())
    assert n_tools == 2  # tools/list kept intact for static-cache clients
    assert res["ok"] is False and res["error"]["code"] == "session_required"
def test_session_transition_emits_tool_list_changed(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    from fastmcp import Client, FastMCP
    from itasca_personal.gui_workflow import VisibleGuiWorkflow

    active = {"open": False}
    srv = FastMCP("list-changed-test")

    @srv.tool()
    def itasca_gui_job(action: str) -> dict:
        active["open"] = action == "open"
        return {"ok": True, "open": active["open"]}

    @srv.tool()
    def itasca_execute_code(code: str) -> dict:
        return {"ok": True, "code": code}

    srv.add_middleware(VisibleGuiWorkflow(job_active=lambda: active["open"]))
    monkeypatch.setenv("ITASCA_DYNAMIC_TOOL_VISIBILITY", "1")

    seen_notifications: list[str] = []

    async def _msg_handler(msg) -> None:
        root = getattr(msg, "root", msg)
        method = getattr(root, "method", None)
        if method:
            seen_notifications.append(method)

    async def _run() -> tuple[int, int]:
        async with Client(srv, message_handler=_msg_handler) as client:
            before = len(await client.list_tools())
            await client.call_tool("itasca_gui_job", {"action": "open"})
            await asyncio.sleep(0.05)
            after = len(await client.list_tools())
            return before, after

    n_before, n_after = asyncio.run(_run())
    assert (n_before, n_after) == (1, 2)
    assert "notifications/tools/list_changed" in seen_notifications
def _check_execute_tool_docs_substituted(server_mcp) -> list[str]:
    import asyncio

    tools = {t.name: (t.description or "") for t in asyncio.run(server_mcp.list_tools())}
    errs: list[str] = []
    for name in ("itasca_execute_code", "itasca_execute_task"):
        desc = tools.get(name, "")
        if "@@SCRIPT_WRITING_RULES@@" in desc:
            errs.append(f"{name}: raw @@SCRIPT_WRITING_RULES@@ placeholder")
        if "Script-writing rules:" not in desc:
            errs.append(f"{name}: missing Script-writing rules")
    return errs


def _check_tools_no_full_reindex_on_writes(tools_py: Path) -> list[str]:
    import ast

    tree = ast.parse(tools_py.read_text(encoding="utf-8"), filename=str(tools_py))
    hits: list[str] = []
    watched = {
        "itasca_personal_record_experience",
        "itasca_personal_record_error",
        "itasca_personal_save_code_version",
        "itasca_personal_save_pattern",
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in watched:
            for inner in ast.walk(node):
                if isinstance(inner, ast.Call) and isinstance(inner.func, ast.Name) and inner.func.id == "reindex":
                    hits.append(f"{node.name}:{inner.lineno}")
    return hits


def _check_layout_ps1_no_lasterror(ps1_path: Path) -> list[str]:
    text = ps1_path.read_text(encoding="utf-8")
    return [f"L{i}" for i, ln in enumerate(text.splitlines(), 1) if "::LastError()" in ln]


def test_p0_script_rules_incremental_writes_and_layout_getlasterror() -> None:
    root = Path(__file__).resolve().parents[1]
    assert _check_execute_tool_docs_substituted(personal_server.mcp) == []
    assert _check_tools_no_full_reindex_on_writes(root / "src" / "itasca_personal" / "tools.py") == []
    assert _check_layout_ps1_no_lasterror(root / "scripts" / "local-gui-runtime" / "scripts" / "itasca_gui_layout.ps1") == []

def test_preflight_blocks_bare_range_axis_keyword_and_allows_position_axis() -> None:
    from itasca_personal.case_workflow import WorkflowError, preflight

    bad = 'import itasca\nitasca.command("wall delete walls range z -10.0 10.0")\n'
    try:
        preflight(code=bad, reserve_hops=False)
        raise AssertionError("Expected WorkflowError for bare range z")
    except WorkflowError as exc:
        assert "position-z" in str(exc)

    good_pos = 'import itasca\nitasca.command("wall delete walls range position-z -10.0 10.0")\n'
    assert preflight(code=good_pos, reserve_hops=False) is None

    good_group = """import itasca\nitasca.command("ball attribute velocity-z 0.0 range group 'z' position-z 0 1")\n"""
    assert preflight(code=good_group, reserve_hops=False) is None

def test_preflight_blocks_max_cycles_and_allows_cycles() -> None:
    from itasca_personal.case_workflow import WorkflowError, preflight

    bad = 'import itasca\nitasca.command("model solve ratio-average 1e-4 max-cycles 3000")\n'
    with pytest.raises(WorkflowError, match="max-cycles"):
        preflight(code=bad, reserve_hops=False)

    good = 'import itasca\nitasca.command("model solve ratio-average 1e-4 cycles 3000")\n'
    assert preflight(code=good, reserve_hops=False) is None


def test_task_runner_disables_dynamic_visibility_and_tail_bridge_error(tmp_path: Path) -> None:
    from itasca_personal.gui_job import _tail_bridge_error

    root = Path(__file__).resolve().parents[1]
    runner = (root / "scripts" / "local-gui-runtime" / "scripts" / "itasca_task_run.py").read_text(encoding="utf-8")
    assert '"ITASCA_DYNAMIC_TOOL_VISIBILITY": "0"' in runner

    fake_log = tmp_path / "pfc3d-bridge-9012-gui-v2.log"
    fake_log.write_text(
        ("noise line\n" * 50) + "AssertionError: Insufficient rock-rock bonds: b_rr=18780 < 20000\n",
        encoding="utf-8",
    )
    tail = _tail_bridge_error("pfc3d", 9012, log_root=tmp_path)
    assert tail is not None and "Insufficient rock-rock bonds" in tail
