"""IT23 failure truth and frozen-selection integration; never use a live GUI."""

import asyncio
import copy
import json
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP
from jsonschema import validate

from itasca_personal import module_engine, module_manifest, module_runtime, semantic_selection
from itasca_personal import workflow_recovery as recovery
from itasca_personal.workflow_evidence import inspect_evidence
from tests import test_granular_module_import as granular_fixtures
from tests import test_module_runtime as rt_fixtures

HISTORICAL = Path("D:/CodexSidecars/work/itasca-granular-modules-20261114")


@pytest.fixture
def plan(monkeypatch, tmp_path):
    return rt_fixtures.plan.__wrapped__(monkeypatch, tmp_path)


@pytest.fixture
def imported(monkeypatch, tmp_path):
    granular_fixtures.synthetic_source_files.__wrapped__(monkeypatch, tmp_path)
    engine, plan = granular_fixtures.imported.__wrapped__(monkeypatch, tmp_path)
    granular_fixtures.adapter.certify_import(engine, plan)
    return engine, plan


def test_real_failed_restore_stage_is_unknown_across_restore():
    path = HISTORICAL / "runs/module-import-9a5de7f56a4540efa9fd3535/compositions/901023e466c2c47abd195926/render-receipt.json"
    stage = json.loads(path.read_text(encoding="utf-8"))
    result = recovery.stage_recovery(stage, receipt_ref=str(path))
    assert result["execution"] == "failed" and result["phase"] == "project_restore.enter"
    assert result["effects"]["model"]["status"] == "unknown"
    assert result["dispatch"]["state"] == "unknown"
    assert result["automatic_retry"] is False


def test_real_job_completed_legacy_structure_and_review_stay_separate():
    path = HISTORICAL / "runs/module-import-c0c6084757ef4b7298307f99/compositions/901023e466c2c47abd195926/review-rejected-88c5bc/job-run.json"
    job = json.loads(path.read_text(encoding="utf-8"))
    result = recovery.job_recovery(job)
    assert result["identity"]["task_id"] == "88c5bc"
    assert result["execution"] == "completed" and result["artifact_verification"] == "unknown"
    assert result["effects"]["model"]["status"] == "unknown"  # job alone has no independent checkpoint generation
    job["artifact_verification"] = {"task_id": "88c5bc", "status": "failed"}
    assert recovery.job_recovery(job)["execution"] == "completed"
    assert recovery.job_recovery(job)["artifact_verification"] == "unknown"  # no bound checker report
    job["state"] = "presentation_failed"
    job["job_id"] = "historical-job-example"
    job["presentation"]["state"] = "failed"
    shown = recovery.job_recovery(job, local_session=True)
    action = next(a for a in shown["next_actions"] if a["arguments"].get("action") == "execute_code")
    assert action["arguments"]["code"] == "pass" and action["automatic"] is False
    job["steps"]["status"]["data"]["task_id"] = "different"
    assert not any(a["arguments"].get("action") == "execute_code" for a in recovery.job_recovery(job, local_session=True)["next_actions"])
    unbound = recovery.job_recovery(job)
    assert unbound["execution"] == unbound["presentation"] == unbound["artifact_verification"] == "unknown"


def test_real_historical_replay_preserves_failure_phase_and_attempt_identity():
    result = inspect_evidence(str(HISTORICAL))
    failed = next(a for a in result["attempts"] if a.get("task_id") == "970651")
    assert failed["recovery"]["execution"] == "failed"
    assert failed["recovery"]["dispatch"]["state"] == "dispatched"
    assert failed["recovery"]["phase"] == "project_restore.enter"
    assert failed["recovery"]["effects"]["model"]["status"] == "unknown"
    rejected = next(a for a in result["attempts"] if a.get("task_id") == "88c5bc")
    assert rejected["recovery"]["execution"] == "completed"
    assert result["live_current"] == "unknown"


def test_diagnostics_keep_original_error():
    def broken():
        raise ValueError("diagnostic only")
    original = {"ok": False, "error": {"code": "source_changed", "message": "original"}}
    output = recovery.attach_recovery(original, recovery.safe_recovery(broken))
    assert output["error"]["code"] == "source_changed" and output["error"]["message"] == "original"
    assert output["error"]["details"]["recovery"]["diagnostic_error"]["type"] == "ValueError"
    assert original == {"ok": False, "error": {"code": "source_changed", "message": "original"}}


@pytest.mark.asyncio
async def test_source_changed_real_runtime_catch_has_canonical_and_escape_route(plan, monkeypatch):
    server = FastMCP("it23-source-change")
    calls = []

    @server.tool()
    async def itasca_gui_job(action: str) -> dict:
        calls.append(action)
        raise AssertionError("preflight rejection cannot dispatch")

    record_path = module_manifest.REGISTRY / (plan["plan_id"] + ".json")
    record = module_manifest.read_json(record_path)
    physical = next(k for k in record["pins"] if k.endswith(".dat"))
    record["pins"][physical] = "f" * 64
    module_engine._write(record_path, record)
    module_runtime.register(server, asyncio.Lock())
    async with Client(server) as client:
        output = (await client.call_tool("itasca_module_runtime", {"action": "status", "plan_id": plan["plan_id"]})).data
    assert output["ok"] is False and output["error"]["code"] == "source_changed"
    assert output["error"]["details"]["canonical_code"] == "itasca_module_source_changed"
    detail = output["error"]["details"]["recovery"]
    assert detail["dispatch"]["state"] == "not_dispatched"
    assert all(v["status"] == "unknown" for v in detail["effects"].values())
    assert detail["next_actions"][0]["tool"] == "itasca_workflow_inspect" and calls == []


@pytest.mark.asyncio
async def test_status_uses_frozen_request_and_wrong_identity_is_local_unknown(imported, monkeypatch):
    _, plan = imported
    plan, config = module_manifest.register_composition(plan["plan_id"], granular_fixtures._composition_spec())
    from itasca_personal import module_capabilities

    monkeypatch.setattr(module_capabilities, "select", lambda *a: (_ for _ in ()).throw(AssertionError("historical status must not select")))
    monkeypatch.setattr(semantic_selection, "select", module_capabilities.select)
    server = FastMCP("it23-frozen-status")
    module_runtime.register(server, asyncio.Lock())
    async with Client(server) as client:
        args = {"action": "status", "plan_id": plan["plan_id"], "request_id": config["request_id"]}
        good = (await client.call_tool("itasca_module_runtime", args)).data
        assert good["ok"], good
        explained = good["data"]["semantic_selection"]
        assert explained["scope"] == "historical_frozen_request"
        assert explained["identity"]["request_id"] == config["request_id"]
        bad = copy.deepcopy(config)
        bad["request"]["panels"][0]["curves"][0]["y"] = "granular.wall.stress_yy"
        module_engine._write(Path(config["config_path"]), bad)
        output = (await client.call_tool("itasca_module_runtime", args)).data
        assert output["ok"] is True
        assert output["data"]["semantic_selection"]["status"] == "unknown"
        assert output["data"]["semantic_selection"]["reason"] == "composition_identity_conflict"
        unknown = (await client.call_tool("itasca_module_runtime", {**args, "request_id": "e" * 24})).data
        assert unknown["ok"] and unknown["data"]["semantic_selection"]["status"] == "unknown"


@pytest.mark.asyncio
async def test_downstream_error_and_transport_unknown_never_resubmit(plan, monkeypatch):
    from itasca_personal import case_workflow
    monkeypatch.setattr(case_workflow, "preflight", lambda **kwargs: {})
    server = FastMCP("it23-failed-submit")
    calls = []

    @server.tool()
    async def itasca_gui_job(action: str, job_id: str, entry_script: str) -> dict:
        calls.append(action)
        raise ConnectionError("fixture response unavailable after submit")

    module_runtime.register(server, asyncio.Lock())
    async with Client(server) as client:
        args = {"action": "run", "plan_id": plan["plan_id"], "job_id": "owned-fixture-job"}
        first = (await client.call_tool("itasca_module_runtime", args)).data
        second = (await client.call_tool("itasca_module_runtime", args)).data
    assert first["ok"] is False
    assert first["error"]["details"]["recovery"]["dispatch"]["state"] == "unknown"
    assert second["error"]["code"] == "already_attempted" and calls == ["run"]
    assert all(a["arguments"].get("action") not in {"run", "render", "open", "close"} for a in first["error"]["details"]["recovery"]["next_actions"])


@pytest.mark.asyncio
async def test_direct_handler_rejection_has_recovery_and_schema_valid_actions(plan, monkeypatch):
    from itasca_personal import case_workflow, workflow_inspect
    monkeypatch.setattr(case_workflow, "preflight", lambda **kwargs: {})
    server = FastMCP("it23-direct-rejection")

    @server.tool()
    async def itasca_gui_job(action: str, job_id: str | None = None, entry_script: str | None = None) -> dict:
        return {"ok": False, "error": {"code": "fixture_refused", "message": "preserved", "details": {"dispatched": False}}}

    module_runtime.register(server, asyncio.Lock())
    workflow_inspect.register(server)
    async with Client(server) as client:
        output = (await client.call_tool("itasca_module_runtime", {"action": "run", "plan_id": plan["plan_id"], "job_id": "fixture"})).data
        tools = {t.name: t.inputSchema for t in await client.list_tools()}
    assert output["error"]["code"] == "fixture_refused" and output["error"]["message"] == "preserved"
    assert output["error"]["details"]["recovery"]["dispatch"]["state"] == "not_dispatched"
    for action in output["error"]["details"]["recovery"]["next_actions"]:
        validate(action["arguments"], tools[action["tool"]])


def test_engine_failed_stage_preserves_original_and_no_exception_time_probe(plan, monkeypatch):
    import sys
    engine = rt_fixtures.Engine()
    original = engine.command

    def fail_restore(command):
        if command.startswith("project restore"):
            engine.commands.append(command)
            raise ValueError("protected directory fixture")
        return original(command)

    monkeypatch.setattr(engine, "command", fail_restore)
    monkeypatch.setitem(sys.modules, "itasca", engine)
    with pytest.raises(ValueError, match="protected directory"):
        module_engine.execute(plan["plan_path"], "solve")
    stage = module_manifest.read_json(Path(plan["run_dir"]) / "solve-receipt.json")
    assert stage["error"] == "protected directory fixture"
    assert stage["recovery"]["phase"] == "project_restore.enter"
    assert stage["recovery"]["effects"]["model"]["status"] == "unknown"
    assert stage["semantic_selection"]["scope"] == "declared_stage_plan"
    assert len(engine.commands) == 2


@pytest.mark.asyncio
async def test_render_returns_same_frozen_binding_as_dispatched_entry(imported):
    _, plan = imported
    server = FastMCP("it23-render-binding")
    calls = []

    @server.tool()
    async def itasca_gui_job(action: str, job_id: str, entry_script: str) -> dict:
        calls.append(entry_script)
        return {"ok": True, "data": {"job_id": job_id, "task_id": "fixture-task", "state": "running"}}

    module_runtime.register(server, asyncio.Lock())
    async with Client(server) as client:
        output = (await client.call_tool("itasca_module_runtime", {
            "action": "render", "plan_id": plan["plan_id"], "job_id": "fixture-job",
            "composition": granular_fixtures._composition_spec()})).data
    assert output["ok"], output
    data = output["data"]
    config = module_manifest.read_json(module_manifest._composition_path(plan["plan_id"], data["request_id"]))
    assert data["semantic_selection"]["identity"]["request_id"] == config["request_id"]
    assert data["semantic_selection"]["selection_valid"] is True
    assert data["render_request"] == config["request"]
    assert calls == [config["entry_script"]]
    assert data["recovery"]["dispatch"]["state"] == "dispatched"


@pytest.mark.asyncio
async def test_runtime_snapshot_history_rejection_has_real_unmet_and_no_dispatch(plan):
    server = FastMCP("it23-snapshot-rejection")
    module_runtime.register(server, asyncio.Lock())
    spec = {"schema_version": 2, "model": {"items": ["ball"]},
            "curves": [{"id": "disp", "x": "step", "y": "rt.wall.top.disp_y"}]}
    async with Client(server) as client:
        output = (await client.call_tool("itasca_module_runtime", {
            "action": "render", "plan_id": plan["plan_id"], "composition": spec})).data
    assert output["ok"] is False
    assert output["error"]["code"] == "semantic_selection_rejected"
    assert output["error"]["details"]["semantic_selection"]["unmet"][0]["code"] == "snapshot_not_history"
    assert output["error"]["details"]["recovery"]["dispatch"]["state"] == "not_dispatched"


@pytest.mark.parametrize("mismatch", ["run", "request", "generation", "legacy_no_binding", None])
def test_stage_slot_recovery_never_upgrades_foreign_or_unbound_artifact(imported, mismatch):
    _, plan = imported
    plan, config = module_manifest.register_composition(plan["plan_id"], granular_fixtures._composition_spec())
    root = Path(config["directory"])
    state = module_manifest.read_json(module_manifest.completed_receipt_path(plan))["after"]
    receipt = {"run_id": plan["run_id"], "phase": "render", "state": "completed", "stage": "completed",
               "request_id": config["request_id"], "preset_id": None, "checkpoint_generation": config["checkpoint_sha256"],
               "before": state, "after": state, "exports": [str(root / "composition.p2dat")],
               "composition": {"input": str(root / "render-plot-input.json"), "presentation": {"name": "composition_" + config["request_id"]}},
               "artifact_verification": {"status": "passed", "checks": [], "evidence_binding": {
                   "run_id": plan["run_id"], "request_id": config["request_id"], "preset_id": None,
                   "generation": config["checkpoint_sha256"], "native_path": str(root / "composition.p2dat"),
                   "input_path": str(root / "render-plot-input.json")}}}
    if mismatch in {"run", "request", "generation"}:
        receipt[{"run": "run_id", "request": "request_id", "generation": "checkpoint_generation"}[mismatch]] = "foreign"
    elif mismatch == "legacy_no_binding":
        receipt = {"run_id": plan["run_id"], "phase": "render", "state": "completed", "before": state, "after": state,
                   "artifact_verification": {"status": "passed"}}
    module_engine._write(Path(config["receipt_path"]), receipt)
    data = module_runtime._local_stage_evidence(plan)
    selected = data["stage_recovery"]["compositions"][config["request_id"]]
    if mismatch:
        assert selected["execution"] == selected["artifact_verification"] == "unknown"
        assert selected["effects"]["model"]["status"] == "unknown"
        assert selected["identity"]["plan_id"] == plan["plan_id"]
    else:
        assert selected["execution"] == "completed" and selected["artifact_verification"] == "passed"
        assert selected["effects"]["model"]["status"] == "observed_unchanged"


@pytest.mark.asyncio
@pytest.mark.parametrize("other_kind", ["composition", "preset", "foreign_run"])
async def test_status_request_a_does_not_inherit_current_job_b(imported, other_kind):
    _, plan = imported
    plan, config = module_manifest.register_composition(plan["plan_id"], granular_fixtures._composition_spec())
    module_engine._write(Path(plan["run_dir"]) / "dispatch.json", {"job_id": "fixture-job", "phases": {}})
    job_recovery = recovery.recovery_context(operation="render", execution="completed", presentation="visible",
        identity={"plan_id": plan["plan_id"], "run_id": "foreign-run" if other_kind == "foreign_run" else plan["run_id"],
                  "request_id": "e" * 24 if other_kind == "composition" else config["request_id"] if other_kind == "foreign_run" else None,
                  "preset_id": None if other_kind == "composition" else "stress_cracks_raw", "generation": config["checkpoint_sha256"]})
    server = FastMCP("it23-query-isolation")

    @server.tool()
    async def itasca_gui_job(action: str, job_id: str) -> dict:
        return {"ok": True, "data": {"state": "completed", "recovery": job_recovery}}

    module_runtime.register(server, asyncio.Lock())
    async with Client(server) as client:
        output = (await client.call_tool("itasca_module_runtime", {"action": "status", "plan_id": plan["plan_id"], "request_id": config["request_id"]})).data
    assert output["ok"]
    assert output["data"]["recovery"]["identity"]["request_id"] == config["request_id"]
    assert output["data"]["recovery"]["execution"] == "unknown"
    assert output["data"]["job"]["data"]["recovery"] == job_recovery
