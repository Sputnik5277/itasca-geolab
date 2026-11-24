import asyncio
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastmcp import Client, FastMCP

from itasca_personal import case_workflow, gui_job, gui_plot, module_engine, module_runtime
from itasca_personal import module_manifest as manifest


@pytest.fixture(autouse=True)
def observed_plot_application(monkeypatch):
    app = SimpleNamespace(selected="")
    def widget(cls, parent=None, title=lambda: ""):
        return SimpleNamespace(metaObject=lambda: SimpleNamespace(className=lambda: cls),
            windowTitle=title, objectName=lambda: cls, isVisible=lambda: True,
            parentWidget=lambda: parent, visibleRegion=lambda: SimpleNamespace(isEmpty=lambda: False),
            width=lambda: 855, height=lambda: 876)
    main = SimpleNamespace(**vars(widget("itascaxd::MainWindow")),
                           onShowPlot=lambda name, *_: setattr(app, "selected", name),
                           showNormal=lambda: None, raise_=lambda: None, activateWindow=lambda: None,
                           isMinimized=lambda: False,
                           inherits=lambda cls: cls == "QMainWindow")
    app.topLevelWidgets = lambda: [main]
    viewer = widget("itascaxd::TiledViewer", main)
    dock = widget("itascaxd::ItascaDockWidget", viewer, lambda: app.selected)
    page = widget("itasca2d::PlotPage", dock)
    display = widget("itasca2d::PlotDisplay", page)
    app.allWidgets = lambda: [dock, page, display]
    app.processEvents = lambda: None
    present = gui_plot.present_engine_plot

    def _present(engine, name, item="ball", **kwargs):
        orig_command = engine.command

        def _sync_plot_command(cmd):
            res = orig_command(cmd)
            if isinstance(cmd, str) and cmd.startswith("plot '") and cmd.endswith("' current"):
                app.selected = cmd.split("'", 2)[1]
            return res

        engine.command = _sync_plot_command
        try:
            return present(engine, name, item, application=app, **kwargs)
        finally:
            engine.command = orig_command

    monkeypatch.setattr(gui_plot, "present_engine_plot", _present)


@pytest.fixture
def plan(monkeypatch, tmp_path):
    monkeypatch.setattr(manifest, "REGISTRY", tmp_path / "registry")
    monkeypatch.setattr(case_workflow, "STATE", tmp_path / "ttl.sqlite3")
    monkeypatch.setenv("ITASCA_MCP_BRIDGE_URL", "http://127.0.0.1:9014")
    return manifest.build_plan(case_id="rocktesting", dimension="2d", material="parallel_bonded", test="ucs",
                               start_mode="baseline", work_dir=str(tmp_path / "runs"), cycle_limit=20)


class Engine:
    """Independent fake for sequencing/state assertions; no native syntax acceptance claim."""
    def __init__(self):
        self.commands = []
        self.step = 7
        self.rows = {}
        self.tables = {}
        self.corrupt_table_export = False
        self.ball = SimpleNamespace(list=lambda: [SimpleNamespace(pos_x=lambda x=x: x, pos_y=lambda y=y: y, radius=lambda: .001)
                                                 for x, y in [(-.02, -.04), (.02, .04)]])
        self.wall = SimpleNamespace(list=lambda: [SimpleNamespace(id=lambda: 1), SimpleNamespace(id=lambda: 2)],
                                    find=lambda i: SimpleNamespace(pos_y=lambda: .05 if i == 1 else -.05))
        self.fish = SimpleNamespace(get=lambda n: {"sample_height": .1, "cross_sectional_area": .042, "crack_num": 0}[n])
        self.history = SimpleNamespace(get=self.get)

    def cycle(self):
        return self.step

    def get(self, name):
        if name not in self.rows:
            raise ValueError("History not registered: " + name)
        return self.rows[name]

    def command(self, command):
        self.commands.append(command)
        if "[track_init]" in command:
            self.rows = {"1": [], "2": [], "3": []}
        m = re.fullmatch(r"model cycle (\d+)", command)
        if m:
            for _ in range(int(m.group(1))):
                self.step += 1
                for key in self.rows:
                    value = 0 if key == "3" else -self.step * (1000 if key == "1" else .0001)
                    self.rows[key].append([float(self.step), float(value)])
        if command.startswith("model save "):
            Path(command.split("'", 2)[1]).write_bytes(b"fake-engine-sav")
        table_add = re.fullmatch(r"table '([^']+)' add (.+)", command)
        if table_add:
            pairs = re.findall(r"\(([^,]+),([^\)]+)\)", table_add.group(2))
            self.tables.setdefault(table_add.group(1), []).extend([[float(x), float(y)] for x, y in pairs])
        table_export = re.fullmatch(r"table '([^']+)' export '([^']+)' csv", command)
        if table_export:
            rows = [row[:] for row in self.tables[table_export.group(1)]]
            if self.corrupt_table_export:
                rows[0][1] *= 2
            Path(table_export.group(2)).write_text("\n".join(f"{x:.16e},{y:.16e}" for x, y in rows), encoding="utf-8")
        if "export bitmap filename " in command or "export datafile filename " in command:
            Path(command.split("filename '", 1)[1].split("'", 1)[0]).write_bytes(b"fake-export-not-image-evidence")


def test_single_task_real_compiler_before_cycles_and_restore_only_render(plan, monkeypatch):
    engine = Engine()
    monkeypatch.setitem(sys.modules, "itasca", engine)
    module_engine.execute(plan["plan_path"], "solve")
    receipt = manifest.read_json(Path(plan["run_dir"]) / "solve-receipt.json")
    assert receipt["cycle_delta"] == 20
    assert engine.step == 27
    assert receipt["peak_stress_status"] == "not_tracked_by_pure_cycle"
    compiled = manifest.read_json(Path(plan["run_dir"]) / "live-plot-compiled.json")
    assert compiled["requirements"]["initialization_only"] is True
    assert compiled["requirements"]["valid_result_figure"] is False
    plot_index = next(i for i, c in enumerate(engine.commands) if " copy 'module_" in c)
    cycle_index = engine.commands.index("model cycle 20")
    assert plot_index < cycle_index
    assert engine.commands[0] == "python-reset-state false"
    assert engine.commands[1].startswith("project restore")
    assert next(i for i, c in enumerate(engine.commands) if c.startswith("project restore")) < next(
        i for i, c in enumerate(engine.commands) if c.startswith("model restore"))
    previous = len(engine.commands)
    module_engine.execute(plan["plan_path"], "render")
    rendering = engine.commands[previous:]
    assert not any(c.startswith("model cycle") or "[track_init]" in c for c in rendering)
    render = manifest.read_json(Path(plan["run_dir"]) / "render-receipt.json")
    assert render["state_unchanged"]
    assert render["composition"]["requirements"]["valid_result_figure"] is True


def test_resume_preserves_histories_and_does_not_initialize(plan, monkeypatch, tmp_path):
    engine = Engine()
    monkeypatch.setitem(sys.modules, "itasca", engine)
    module_engine.execute(plan["plan_path"], "solve")
    resumed = manifest.build_plan(case_id="rocktesting", dimension="2d", material="parallel_bonded", test="ucs",
                                 start_mode="resume", checkpoint=plan["plan_id"],
                                 work_dir=str(tmp_path / "resumed"), cycle_limit=3)
    admission = case_workflow.preflight(entry_script=resumed["solve_script"], reserve_hops=False)
    assert admission["start_mode"] == "resume"
    assert admission["resume_requires_fresh_instance"] is True
    previous = len(engine.commands)
    module_engine.execute(resumed["plan_path"], "solve")
    assert engine.step == 30
    commands = engine.commands[previous:]
    assert not any("setup_wall" in c or "track_init" in c or "fish history" in c for c in commands)
    out = manifest.read_json(Path(resumed["run_dir"]) / "solve-receipt.json")
    assert len(out["after"]["histories"]["axial_stress"]["samples"]) == 23


def test_resume_budget_includes_all_existing_history_rows(plan, monkeypatch, tmp_path):
    engine = Engine()
    monkeypatch.setitem(sys.modules, "itasca", engine)
    module_engine.execute(plan["plan_path"], "solve")
    with pytest.raises(manifest.ModuleError) as exc:
        manifest.build_plan(case_id="rocktesting", dimension="2d", material="parallel_bonded", test="ucs",
                            start_mode="resume", checkpoint=plan["plan_id"],
                            work_dir=str(tmp_path / "resumed"), cycle_limit=16650)
    assert exc.value.code == "history_budget_exceeded"


def test_native_exit_leaves_exact_resume_boundary_and_no_cycles(plan, monkeypatch, tmp_path):
    class NativeExit(BaseException):
        pass

    engine = Engine()
    monkeypatch.setitem(sys.modules, "itasca", engine)
    module_engine.execute(plan["plan_path"], "solve")
    resumed = manifest.build_plan(case_id="rocktesting", dimension="2d", material="parallel_bonded", test="ucs",
                                 start_mode="resume", checkpoint=plan["plan_id"],
                                 work_dir=str(tmp_path / "resumed"), cycle_limit=3)
    command = engine.command

    def stop_at_save(text):
        if text.startswith("model save ") and text.endswith("initialized.sav'"):
            raise NativeExit()
        command(text)

    monkeypatch.setattr(engine, "command", stop_at_save)
    with pytest.raises(NativeExit):
        module_engine.execute(resumed["plan_path"], "solve")
    receipt = manifest.read_json(Path(resumed["run_dir"]) / "solve-receipt.json")
    assert receipt["stage"] == "initialized_save.enter"
    assert receipt["state"] == "running"
    assert receipt["restored_identity"]["cycle"] == 27
    assert any(p["stage"] == "resume_state.compare.done" for p in receipt["progress"])
    assert engine.step == 27


def test_history_rows_are_not_silently_truncated(plan):
    engine = Engine()
    engine.rows = {"1": [[1, 2, 3]], "2": [], "3": []}
    with pytest.raises(ValueError, match="exactly step/value"):
        module_engine._samples(engine, plan, require_nonempty=False)


@pytest.mark.parametrize("corrupt", [False, True])
def test_mpa_variant_checks_all_native_values_against_original_histories(plan, monkeypatch, corrupt):
    it = Engine()
    monkeypatch.setitem(sys.modules, "itasca", it)
    monkeypatch.setattr(module_engine, "_table_absent", lambda *args: True)
    module_engine.execute(plan["plan_path"], "solve")
    _, variant = manifest.register_render_variant(plan["plan_id"], "stress_strain_mpa_snapshot")
    it.corrupt_table_export = corrupt
    before_cycle = it.step
    if corrupt:
        with pytest.raises(ValueError, match="differs from independent"):
            module_engine.execute(plan["plan_path"], "render", variant["config_path"])
    else:
        module_engine.execute(plan["plan_path"], "render", variant["config_path"])
        result = manifest.read_json(Path(variant["receipt_path"]))
        proof = result["composition"]["native_table_readback"][0]
        assert proof["verified"] and proof["rows"] == 20
        assert proof["independent_formula"] == ["-original_strain", "-original_stress_Pa * 1e-6"]
        assert result["state_unchanged"]
    assert it.step == before_cycle


def test_actual_table_conflict_is_checked_before_any_add(plan, monkeypatch):
    it = Engine()
    monkeypatch.setitem(sys.modules, "itasca", it)
    module_engine.execute(plan["plan_path"], "solve")
    _, variant = manifest.register_render_variant(plan["plan_id"], "stress_strain_mpa_snapshot")
    lookup = []
    monkeypatch.setattr(module_engine, "_table_absent", lambda engine, name, directory: lookup.append(name) or False)
    with pytest.raises(ValueError) as exc:
        module_engine.execute(plan["plan_path"], "render", variant["config_path"])
    assert getattr(exc.value, "code", None) == "resource_conflict"
    assert len(lookup) == 1 and not it.tables


def test_mpa_preset_cannot_initialize_live_solve(tmp_path):
    with pytest.raises(manifest.ModuleError) as exc:
        manifest.build_plan(case_id="rocktesting", dimension="2d", material="parallel_bonded", test="ucs",
                            start_mode="baseline", work_dir=str(tmp_path), preset_id="stress_strain_mpa_snapshot")
    assert exc.value.code == "preset_phase_unsupported"


def _free_spec():
    return {"schema_version": 2, "panels": [
        {"id": "stress", "curves": [{"id": "stress", "x": "step", "y": "axial_stress", "mode": "table",
          "y_unit": "MPa", "y_sign": "compression_positive"}],
         "snapshot_text": [{"quantity": "rt.wall.top.disp_y", "label": "上墙Y位移", "unit": "mm", "sign": "global_y_positive"}]},
        {"id": "strain", "curves": [{"id": "strain", "x": "step", "y": "axial_strain"}]}]}


def test_free_composition_registers_source_capabilities_and_reuses_checkpoint(plan, monkeypatch):
    import copy

    engine = Engine()
    find = engine.wall.find
    engine.wall.find = lambda ident: SimpleNamespace(pos_y=find(ident).pos_y, disp_y=lambda: -5e-6)
    monkeypatch.setitem(sys.modules, "itasca", engine)
    module_engine.execute(plan["plan_path"], "solve")
    _, config = manifest.register_composition(plan["plan_id"], _free_spec())
    renamed = copy.deepcopy(_free_spec())
    renamed["plot_name"] = "another_name"
    renamed["panels"][0]["id"] = "renamed_panel"
    renamed["panels"][0]["curves"][0]["id"] = "renamed_curve"
    _, same = manifest.register_composition(plan["plan_id"], renamed)
    assert same["request_id"] == config["request_id"]
    preview = case_workflow.preflight(entry_script=config["entry_script"], reserve_hops=False)
    assert preview["request_id"] == config["request_id"] and preview["reservations"][0]["hop"] == 1
    assert preview["reservations"][0]["figure"] == "composition:" + config["request_id"]
    before_cycles = list(c for c in engine.commands if c.startswith("model cycle"))
    monkeypatch.setattr(module_engine, "_table_absent", lambda *args: True)
    module_engine.execute(plan["plan_path"], "render", config["config_path"])
    receipt = manifest.read_json(Path(config["receipt_path"]))
    assert receipt["state"] == "completed" and receipt["state_unchanged"]
    assert list(c for c in engine.commands if c.startswith("model cycle")) == before_cycles
    result = receipt["composition"]
    snapshot = result["snapshot_values"][0]
    assert snapshot["quantity"] == "rt.wall.top.disp_y" and snapshot["value"] == -.005
    assert result["native_table_readback"][0]["rows"] == 20
    assert result["native_table_readback"][0]["verified"]
    observed = next(o for o in result["observations"] if o["sampling_kind"] == "snapshot")
    assert not ({"samples", "history_name"} & set(observed["binding"]))
    assert case_workflow.preflight(entry_script=config["entry_script"])["reservations"][0]["hop"] == 1
    assert case_workflow.preflight(entry_script=config["entry_script"])["reservations"][0]["hop"] == 2
    with pytest.raises(case_workflow.WorkflowError, match="TTL=2"):
        case_workflow.preflight(entry_script=config["entry_script"])


@pytest.mark.parametrize("spec", [{"schema_version": 2, "panels": [None]},
    {"curves": [1]}, {"schema_version": 2, "panels": [{"curves": "code"}]}])
def test_free_composition_rejects_invalid_structure_before_registration(plan, monkeypatch, spec):
    engine = Engine()
    monkeypatch.setitem(sys.modules, "itasca", engine)
    module_engine.execute(plan["plan_path"], "solve")
    with pytest.raises(manifest.ModuleError) as exc:
        manifest.register_composition(plan["plan_id"], spec)
    assert exc.value.code == "invalid_composition"
    assert not (Path(plan["run_dir"]) / "compositions").exists()


@pytest.mark.parametrize("state,result_completed", [("unknown", False), ("running", False), ("completed", True), ("presentation_failed", True)])
def test_free_composition_does_not_retry_uncertain_or_display_only_result(tmp_path, state, result_completed):
    (tmp_path / "run.json").write_text(json.dumps({"state": state, "task_id": "task",
        "result_completed": result_completed, "steps": {"status": {"status": "failed"}}}), encoding="utf-8")
    dispatch = {"phases": {"render:composition:key": {"response": {"data": {"directory": str(tmp_path)}}}}}
    with pytest.raises(manifest.ModuleError, match="known terminal failed"):
        manifest.composition_retry_key(dispatch, "render:composition:key")


def test_free_composition_known_failure_has_one_explicit_second_intent(tmp_path):
    (tmp_path / "run.json").write_text(json.dumps({"state": "failed", "task_id": "failed_task",
        "steps": {"status": {"status": "failed"}}}), encoding="utf-8")
    key = "render:composition:key"
    dispatch = {"phases": {key: {"response": {"data": {"directory": str(tmp_path)}}}}}
    assert manifest.composition_retry_key(dispatch, key) == key + ":attempt:2"
    dispatch["phases"][key + ":attempt:2"] = {"state": "dispatch_intent"}
    with pytest.raises(manifest.ModuleError, match="two dispatch intents"):
        manifest.composition_retry_key(dispatch, key)


@pytest.mark.asyncio
async def test_catalog_and_unavailable_observe_are_real_runtime_tool_actions(plan):
    server = FastMCP("capability-contract")
    module_runtime.register(server, asyncio.Lock())
    async with Client(server) as client:
        catalog = (await client.call_tool("itasca_module_runtime", {"action": "catalog", "plan_id": plan["plan_id"]})).structured_content
        assert catalog["ok"]
        assert "granular" in {row["case_id"] for row in catalog["data"]["families"]}
        result = (await client.call_tool("itasca_module_runtime", {"action": "observe", "plan_id": plan["plan_id"],
            "quantity_ids": ["invented", "granular.wall.stress_yy"]})).structured_content
        assert result["ok"] and result["data"]["dispatched"] is False
        assert [v["availability"]["status"] for v in result["data"]["observations"]] == ["quantity_not_registered", "not_applicable"]


@pytest.mark.parametrize("uncertain", [False, True])
def test_explicit_variant_repair_keeps_generation_and_grants_only_one_attempt(plan, monkeypatch, tmp_path, uncertain):
    engine = Engine()
    monkeypatch.setitem(sys.modules, "itasca", engine)
    module_engine.execute(plan["plan_path"], "solve")
    _, variant = manifest.register_render_variant(plan["plan_id"], "stress_strain_mpa_snapshot")
    entry = variant["entry_script"]
    first = case_workflow.preflight(entry_script=entry)["reservations"][0]
    second = case_workflow.preflight(entry_script=entry)["reservations"][0]
    assert (first["hop"], second["hop"]) == (1, 2)
    original_variant = Path(variant["config_path"]).read_bytes()
    Path(variant["receipt_path"]).write_text(json.dumps({"state": "failed", "error": "known native query error"}), encoding="utf-8")
    job = {"state": "unknown" if uncertain else "failed", "task_id": "failed-native-task",
           "case_workflow": {"plan_id": plan["plan_id"], "preset_id": variant["preset_id"], "receipt_path": variant["receipt_path"]},
           "steps": {"status": {"status": "unknown" if uncertain else "failed"}}}
    job_path = tmp_path / "failed-job.json"
    job_path.write_text(json.dumps(job), encoding="utf-8")
    approval = tmp_path / "approval.txt"
    approval.write_text("Explicit single repair approval", encoding="utf-8")
    kwargs = dict(authorization_ref=str(approval), failed_job_receipt=str(job_path),
                  failed_task_id="failed-native-task", reason="Correct known query error")
    if uncertain:
        with pytest.raises(manifest.ModuleError, match="known terminal failed"):
            manifest.authorize_render_variant_repair(plan["plan_id"], variant["preset_id"], **kwargs)
        return
    binding = manifest.authorize_render_variant_repair(plan["plan_id"], variant["preset_id"], **kwargs)
    assert Path(variant["config_path"]).read_bytes() == original_variant
    assert (Path(binding["archive"]) / "job-run.json").is_file()
    for _ in range(2):
        preview = case_workflow.preflight(entry_script=entry, reserve_hops=False)["reservations"][0]
        assert preview["hop"] == 3 and preview["generation"] == first["generation"]
    third = case_workflow.preflight(entry_script=entry)["reservations"][0]
    assert third["hop"] == 3 and third["failed_task_id"] == "failed-native-task"
    assert third["repair_authorization_ref"] == str(approval)
    with pytest.raises(case_workflow.WorkflowError, match="TTL=2"):
        case_workflow.preflight(entry_script=entry)
    with pytest.raises(manifest.ModuleError, match="single repair authorization"):
        manifest.authorize_render_variant_repair(plan["plan_id"], variant["preset_id"], **kwargs)


@pytest.mark.asyncio
async def test_runtime_uses_existing_job_and_never_retries_uncertain_dispatch(plan):
    server = FastMCP("module-orchestration")
    calls = []

    @server.tool()
    async def itasca_gui_job(action: str, work_dir: str | None = None, job_id: str | None = None, entry_script: str | None = None) -> dict:
        calls.append(action)
        if action == "open":
            return {"ok": True, "data": {"job_id": "job1", "state": "ready"}}
        if action == "run":
            return {"ok": True, "data": {"job_id": "job1", "state": "running", "task_id": "task1"}}
        return {"ok": True, "data": {"job_id": "job1", "state": "running", "task_id": "task1"}}

    module_runtime.register(server, asyncio.Lock())
    async with Client(server) as client:
        first = (await client.call_tool("itasca_module_runtime", {"action": "run", "plan_id": plan["plan_id"]})).structured_content
        assert first["data"]["task_id"] == "task1"
        second = (await client.call_tool("itasca_module_runtime", {"action": "run", "plan_id": plan["plan_id"]})).structured_content
        assert second["error"]["code"] == "already_attempted"
        monitor = (await client.call_tool("itasca_module_runtime", {"action": "monitor", "plan_id": plan["plan_id"]})).structured_content
        assert monitor["error"]["code"] == "engine_busy_or_incomplete"
    assert calls == ["open", "run", "status"]


@pytest.mark.asyncio
@pytest.mark.parametrize("rejection", ["fresh", "unknown", "fresh_with_task"])
async def test_only_proven_undispatched_fresh_rejection_allows_a_corrected_job(plan, monkeypatch, tmp_path, rejection):
    engine = Engine()
    monkeypatch.setitem(sys.modules, "itasca", engine)
    module_engine.execute(plan["plan_path"], "solve")
    resumed = manifest.build_plan(case_id="rocktesting", dimension="2d", material="parallel_bonded", test="ucs",
                                 start_mode="resume", checkpoint=plan["plan_id"],
                                 work_dir=str(tmp_path / "resumed"), cycle_limit=3)
    server = FastMCP("correct-fresh-job-only")
    runs = []

    @server.tool()
    async def itasca_gui_job(action: str, job_id: str | None = None, entry_script: str | None = None) -> dict:
        runs.append(job_id)
        if len(runs) == 1:
            details = {"dispatched": False}
            if rejection != "fresh":
                details["task_id"] = "possibly-started"
            return {"ok": False, "error": {"code": "bridge_unavailable" if rejection == "unknown" else "resume_requires_fresh_instance",
                                            "message": "blocked", "details": details}}
        return {"ok": True, "data": {"job_id": job_id, "state": "running", "task_id": None}}

    module_runtime.register(server, asyncio.Lock())
    async with Client(server) as client:
        async def run(job):
            return (await client.call_tool("itasca_module_runtime", {"action": "run", "plan_id": resumed["plan_id"], "job_id": job})).structured_content

        assert not (await run("old-job"))["ok"]
        corrected = await run("fresh-job")
        if rejection == "fresh":
            assert corrected["ok"]
            record = manifest.read_json(Path(resumed["run_dir"]) / "dispatch.json")
            assert record["pre_dispatch_rejections"][0]["state"] == "not_dispatched"
            assert runs == ["old-job", "fresh-job"]
        else:
            assert corrected["error"]["code"] == "already_attempted"
            assert runs == ["old-job"]


@pytest.mark.asyncio
async def test_uncertain_submission_keeps_correlated_task_and_does_not_retry(plan, tmp_path):
    failure = {"ok": False, "error": {"code": "bridge_unavailable", "message": "lost after submit",
                                       "details": {"task_id": "258b0c"}}}
    tool = SimpleNamespace(run=AsyncMock(return_value=SimpleNamespace(structured_content=failure)))
    server = SimpleNamespace(get_tool=AsyncMock(return_value=tool))
    job = gui_job.Job("job", "http://127.0.0.1:9014", {"product": "pfc2d", "started": True,
                      "instance": {"instance_id": "one", "pid": 1}}, tmp_path)
    admission = case_workflow.preflight(entry_script=plan["solve_script"], reserve_hops=False)
    await gui_job._execute_case(server, job, Path(plan["solve_script"]), admission, "")
    assert job.state == "unknown"
    assert job.task_id == job.view()["task_id"] == "258b0c"
    assert job.receipt["execution_result"] == "unknown"
    assert job.receipt["task_id"] == "258b0c"
    assert tool.run.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["fresh", "attached", "completed", "short_code"])
async def test_resume_policy_requires_a_fresh_unused_owned_instance(monkeypatch, tmp_path, scenario):
    server = FastMCP("resume-fresh-instance")
    admission = {"kind": "module", "phase": "module_solve", "module_phase": "solve",
                 "resume_requires_fresh_instance": scenario != "completed"}
    monkeypatch.setattr(case_workflow, "preflight", lambda **kwargs: admission)
    monkeypatch.setattr(gui_job, "prepare_gui", AsyncMock(return_value={
        "product": "pfc2d", "port": 9014, "started": scenario != "attached",
        "instance": {"instance_id": "new-instance", "pid": 99}}))
    same, idle = AsyncMock(), AsyncMock()
    monkeypatch.setattr(gui_job, "_same_instance", same)
    monkeypatch.setattr(gui_job, "_require_idle", idle)
    executions = []

    async def execute(mcp, job, script, admitted, plot):
        executions.append(str(script))
        job.task_id = "known-task"
        job.state = "completed"

    monkeypatch.setattr(gui_job, "_execute_case", execute)

    @server.tool()
    async def itasca_execute_code(code: str, timeout: int) -> dict:
        return {"ok": True, "data": {"output": "read-only-test"}}

    gui_job.register(server, asyncio.Lock())
    script = tmp_path / "reviewed-entry.py"
    script.write_text("pass\n", encoding="utf-8")
    async with Client(server) as client:
        async def call(action, **args):
            return (await client.call_tool("itasca_gui_job", dict(action=action, **args))).structured_content

        job = (await call("open", work_dir=str(tmp_path)))["data"]["job_id"]
        if scenario == "completed":
            await call("run", job_id=job, entry_script=str(script))
            await asyncio.sleep(0)
            admission["resume_requires_fresh_instance"] = True
        if scenario == "short_code":
            await call("execute_code", job_id=job, code="print('query')")
        previous = len(executions)
        prior_checks = (same.await_count, idle.await_count)
        result = await call("run", job_id=job, entry_script=str(script))
        if scenario == "fresh":
            assert result["ok"]
            await asyncio.sleep(0)
            assert len(executions) == previous + 1
        else:
            assert result["error"]["code"] == "resume_requires_fresh_instance"
            assert result["error"]["details"]["dispatched"] is False
            assert len(executions) == previous
            assert (same.await_count, idle.await_count) == prior_checks


@pytest.mark.asyncio
@pytest.mark.parametrize("presentation_failure", [False, True])
async def test_same_job_completed_module_stage_uses_registered_execute_task(plan, monkeypatch, tmp_path, presentation_failure):
    server = FastMCP("module-job-contract")
    submits = []

    @server.tool()
    async def itasca_execute_code(code: str, timeout: int) -> dict:
        assert code == "pass"
        return {"ok": True, "data": {}}

    @server.tool()
    async def itasca_execute_task(entry_script: str, description: str) -> dict:
        # Exercise the actual admission at submission, not a fabricated success marker.
        admission = case_workflow.preflight(entry_script=entry_script)
        phase = admission["module_phase"]
        result = {"state": "completed", "run_id": plan["run_id"],
                  "live_plot" if phase == "solve" else "composition": {"presentation": {"name": "final-" + phase}}}
        if phase == "solve":
            Path(plan["checkpoint_path"]).write_bytes(b"completed-fake-snapshot")
            result.update(checkpoint_sha256=manifest.digest(Path(plan["checkpoint_path"])))
        else:
            image = tmp_path / "composition.png"
            image.write_bytes(b"test-image")
            result["exports"] = [str(image)]
        Path(admission["receipt_path"]).write_text(json.dumps(result), encoding="utf-8")
        submits.append(entry_script)
        return {"ok": True, "data": {"task_id": "task-" + str(len(submits))}}

    client = SimpleNamespace(check_task_status=AsyncMock(return_value={"status": "completed"}))
    monkeypatch.setattr(gui_job, "get_bridge_client", AsyncMock(return_value=client))
    monkeypatch.setattr(gui_job, "prepare_gui", AsyncMock(return_value={"product": "pfc2d", "port": 9014, "started": False,
                                                                     "instance": {"instance_id": "one", "pid": 1},
                                                                     "plot_presentation": {"visible": True}}))
    inspect = AsyncMock(return_value={"visible": True, "main_content_visible": True})
    if presentation_failure:
        inspect.side_effect = [{"visible": True}, RuntimeError("main content hidden"), {"visible": True}]
    monkeypatch.setattr(gui_job, "inspect_target_plot", inspect)
    same = AsyncMock()
    idle = AsyncMock()
    monkeypatch.setattr(gui_job, "_same_instance", same)
    monkeypatch.setattr(gui_job, "_require_idle", idle)
    gui_job.register(server, asyncio.Lock())
    async with Client(server) as mcp_client:
        async def call(action, **args):
            return (await mcp_client.call_tool("itasca_gui_job", dict(action=action, **args))).structured_content

        job = (await call("open", work_dir=str(tmp_path)))["data"]["job_id"]
        assert (await call("run", job_id=job, entry_script=plan["solve_script"]))["ok"]
        async def terminal():
            for _ in range(100):
                status = await call("status", job_id=job)
                if status["data"]["state"] != "running":
                    return status
                await asyncio.sleep(0.02)
            pytest.fail("Job did not become terminal")
        assert (await terminal())["data"]["state"] == "completed"
        next_phase = await call("run", job_id=job, entry_script=plan["render_script"])
        assert next_phase["ok"]
        assert next_phase["data"]["task_id"] is None
        assert next_phase["data"]["receipt"]["case_workflow"]["module_phase"] == "render"
        assert next_phase["data"]["phase_history"][0]["task_id"] == "task-1"
        status = await terminal()
        assert status["data"]["state"] == ("presentation_failed" if presentation_failure else "completed")
        assert status["data"]["phase_history"][0]["task_id"] == "task-1"
        assert status["data"]["task_id"] == "task-2"
        assert same.await_count == 4 and idle.await_count == 4
        assert [call.args[1] for call in inspect.await_args_list] == ["final-solve", "final-render"]
        if presentation_failure:
            assert status["data"]["result_completed"] is True
            assert not (await call("run", job_id=job, entry_script=plan["render_script"]))["ok"]
            assert not (await call("execute_code", job_id=job, code="pass", front_plot="wrong"))["ok"]
            repaired = await call("execute_code", job_id=job, code="pass", front_plot="final-render")
            assert repaired["ok"] and repaired["data"]["state"] == "completed"
            assert repaired["data"]["task_id"] == "task-2"
        receipt = json.loads((Path(status["data"]["directory"]) / "run.json").read_text(encoding="utf-8"))
        assert receipt["state"] == "completed" and receipt["result_completed"]
        assert "error" not in receipt
        if presentation_failure:
            assert receipt["presentation_failures"][0]["error"] == "main content hidden"
        assert receipt["presentation"]["target"] == "final-render"
        ordinary = tmp_path / "ordinary.py"
        ordinary.write_text("pass\n", encoding="utf-8")
        rejected = await call("run", job_id=job, entry_script=str(ordinary))
        assert not rejected["ok"]
    assert len(submits) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario",["native_attached","wrong_pid","wrong_instance","legacy","short_code","owned_ready"])
async def test_native_resume_allows_only_unused_attached_job_on_certified_instance(monkeypatch,tmp_path,scenario):
    server=FastMCP("native-attached-continuation")
    expected={"instance_id":"certified-native-instance","engine_pid":99}
    admission={"kind":"module","phase":"module_solve","module_phase":"solve","code_stage":"loading_stop",
        "resume_requires_fresh_instance":False,"resume_same_instance":expected,"resume_native_attached":scenario!="legacy"}
    monkeypatch.setattr(case_workflow,"preflight",lambda **kwargs:admission)
    instance={"instance_id":"other-instance" if scenario=="wrong_instance" else expected["instance_id"],
        "pid":100 if scenario=="wrong_pid" else 99}
    monkeypatch.setattr(gui_job,"prepare_gui",AsyncMock(return_value={"product":"pfc3d","port":9012,
        "started":scenario=="owned_ready","instance":instance}))
    same,idle=AsyncMock(),AsyncMock()
    monkeypatch.setattr(gui_job,"_same_instance",same)
    monkeypatch.setattr(gui_job,"_require_idle",idle)
    executions=[]
    async def execute(mcp,job,script,admitted,plot):
        executions.append(admitted)
        job.task_id="continued-task"
        job.state="completed"
    monkeypatch.setattr(gui_job,"_execute_case",execute)
    @server.tool()
    async def itasca_execute_code(code:str,timeout:int)->dict:
        return {"ok":True,"data":{"output":"query"}}
    gui_job.register(server,asyncio.Lock())
    script=tmp_path/"native-resume.py";script.write_text("pass",encoding="utf-8")
    async with Client(server) as client:
        async def call(action,**kwargs):
            return (await client.call_tool("itasca_gui_job",dict(action=action,**kwargs))).structured_content
        job=(await call("open",work_dir=str(tmp_path)))["data"]["job_id"]
        if scenario=="short_code": await call("execute_code",job_id=job,code="print('query')")
        before=(same.await_count,idle.await_count)
        result=await call("run",job_id=job,entry_script=str(script))
        await asyncio.sleep(0)
    if scenario=="native_attached":
        assert result["ok"] and len(executions)==1
        assert same.await_count>before[0] and idle.await_count>before[1]
    else:
        assert result["error"]["code"]=="resume_instance_mismatch"
        assert result["error"]["details"]["dispatched"] is False and not executions
