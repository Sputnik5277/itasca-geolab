"""Offline boundary and cross-attempt contamination tests; no engine fixtures."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP

from itasca_personal import workflow_evidence as evidence
from itasca_personal import workflow_inspect as inspect

PLAN = "a" * 24
REQUEST = "b" * 24
GENERATION = "c" * 64
JOB = "d" * 12
TASK = "e" * 6


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    monkeypatch.setattr(evidence, "EVIDENCE_BASE", tmp_path)
    root = tmp_path / "evidence"
    run = root / "runs" / ("module-run-" + PLAN)
    composition = run / "compositions" / REQUEST
    script = str(composition / "module-render.py")
    workflow = {"plan_id": PLAN, "request_id": REQUEST, "receipt_path": str(composition / "render-receipt.json"),
                "reservations": [{"generation": GENERATION}]}
    job = {"task_id": TASK, "script": script, "case_workflow": workflow,
           "result_completed": True, "state": "completed", "module_result": {"state": "completed"},
           "presentation": {"state": "visible", "target": "composition_" + REQUEST,
                            "independent_observation": {"name": "composition_" + REQUEST, "visible": True,
                                                       "main_content_visible": True, "cycle": 42}},
           "steps": {"submit": {"data": {"task_id": TASK, "entry_script": script}},
                     "status": {"status": "completed", "data": {"task_id": TASK, "entry_script": script,
                                                                   "start_time": 100, "end_time": 110}}}}
    stage = {"run_id": PLAN, "phase": "render", "state": "completed", "after": {"cycle": 42},
             "progress": [{"stage": "completed", "utc_epoch": 105}],
             "exports": [str(composition / "composition.p2dat")], "state_unchanged": True}
    write(run / "plan.json", {"schema_version": 1, "plan_id": PLAN, "run_id": PLAN})
    write(run / "solve-receipt.json", {"run_id": PLAN, "state": "completed", "checkpoint_sha256": GENERATION})
    write(composition / "render-receipt.json", stage)
    (composition / "composition.p2dat").write_text("native export", encoding="utf-8")
    write(root / ("itasca-job-" + JOB) / "run.json", job)
    handoff = {"job_id": JOB, "task_id": TASK, "plan_id": PLAN, "request_id": REQUEST, "generation": GENERATION,
               "report": str(root / "runtime-report.md"), "save_receipts": []}
    (root / "runtime-report.md").write_text("accepted by a person; not a machine vote", encoding="utf-8")
    write(root / "final-state/handoff.json", handoff)
    return root, run, composition, job, stage, handoff


def test_bound_completion_remains_historical_and_manual_review_is_not_accepted(bundle):
    root, *_ = bundle
    got = evidence.inspect_evidence(str(root))
    attempt = got["attempts"][0]
    assert attempt["execution"] == "completed"
    assert attempt["presentation"] == "historical_visible"
    assert attempt["review"] == "referenced_not_machine_verified"
    assert got["live_current"] == "unknown"
    assert "module_result" not in attempt
    assert len(json.dumps(got)) < 8000


@pytest.mark.parametrize("observed", ["failed", "pending", "running", "not_found"])
def test_old_cached_completed_does_not_promote_own_operation(bundle, observed):
    root, _, _, job, _, _ = bundle
    job["steps"]["status"]["status"] = observed
    write(root / ("itasca-job-" + JOB) / "run.json", job)
    got = evidence.inspect_evidence(str(root))["attempts"][0]
    assert got["execution"] == ("failed" if observed == "failed" else "unknown")
    assert got["presentation"] == "unknown"


@pytest.mark.parametrize("field", ["task", "script", "window", "plan", "generation"])
def test_cross_identity_and_later_repair_receipt_cannot_certify_old_attempt(bundle, field):
    root, run, composition, job, stage, _ = bundle
    if field == "task":
        job["steps"]["status"]["data"]["task_id"] = "ffffff"
    elif field == "script":
        job["steps"]["status"]["data"]["entry_script"] = "old-script.py"
    elif field == "window":
        stage["progress"][0]["utc_epoch"] = 115  # later task, same plan/request
    elif field == "plan":
        stage["run_id"] = "f" * 24
    else:
        write(run / "solve-receipt.json", {"run_id": PLAN, "state": "completed", "checkpoint_sha256": "f" * 64})
    write(root / ("itasca-job-" + JOB) / "run.json", job)
    write(composition / "render-receipt.json", stage)
    got = evidence.inspect_evidence(str(root))["attempts"][0]
    assert got["execution"] == "unknown"
    assert got["binding_status"] == "conflict"


def test_handoff_alone_and_unrelated_plan_cannot_certify_selected_job(bundle):
    root, _, _, job, _, _ = bundle
    job["steps"] = {}
    write(root / ("itasca-job-" + JOB) / "run.json", job)
    other = dict(job, task_id="ffffff", state="completed", result_completed=True)
    write(root / "itasca-job-ffffffffffff/run.json", other)
    assert evidence.inspect_evidence(str(root))["attempts"][0]["execution"] == "unknown"


def add_archive(bundle):
    root, _, composition, job, stage, handoff = bundle
    rejected = "123abc"
    archive = composition / ("review-rejected-" + rejected)
    old = json.loads(json.dumps(job))
    old["task_id"] = rejected
    old["steps"]["submit"]["data"]["task_id"] = rejected
    old["steps"]["status"]["data"].update(task_id=rejected, start_time=80, end_time=90)
    old_stage = dict(stage, progress=[{"stage": "completed", "utc_epoch": 85}])
    write(archive / "job-run.json", old)
    write(archive / "render-receipt.json", old_stage)
    write(root / "completed-with-series-defect.json", {"task_id": rejected, "result_completed": True,
          "native_duplicate_series_issue": "reported duplicate series", "reservations": [{"generation": GENERATION, "figure": "composition:" + REQUEST}]})
    handoff["attempt_history"] = [{"task": rejected}, {"task": TASK}]
    write(root / "final-state/handoff.json", handoff)
    return archive, old


def test_repair_does_not_turn_rejected_archive_green(bundle):
    add_archive(bundle)
    root, *_ = bundle
    attempts = evidence.inspect_evidence(str(root))["attempts"]
    assert [(a["task_id"], a["execution"], a["review"]) for a in attempts] == [
        (TASK, "completed", "referenced_not_machine_verified"), ("123abc", "completed", "review_rejected")]


@pytest.mark.parametrize("mutation", ["task", "defect_figure"])
def test_wrong_archived_task_or_defect_composition_cannot_receive_rejection(bundle, mutation):
    archive, old = add_archive(bundle)
    root, *_ = bundle
    if mutation == "task":
        old["task_id"] = old["steps"]["submit"]["data"]["task_id"] = old["steps"]["status"]["data"]["task_id"] = "abc123"
        write(archive / "job-run.json", old)
    else:
        defect_path = root / "completed-with-series-defect.json"
        defect = json.loads(defect_path.read_text(encoding="utf-8"))
        defect["reservations"][0]["figure"] = "composition:" + "f" * 24
        write(defect_path, defect)
    got = evidence.inspect_evidence(str(root))["attempts"][1]
    assert got["review"] == "unknown"
    if mutation == "task":
        assert got["execution"] == "unknown" and got["binding_status"] == "conflict"


def add_saves(bundle):
    root, _, _, _, _, handoff = bundle
    paths = []
    for key, kind, stamp, ended in [("sav", "model", "00:02:00", "00:02:05"), ("prj", "project", "00:02:10", "00:02:15")]:
        target = root / ("saved." + key)
        target.write_bytes(b"saved artifact")
        handoff[key] = str(target)
        path = root / (key + "-handler.json")
        write(path, {"utc_started": "1970-01-01T" + stamp + "+00:00", "utc_completed": "1970-01-01T" + ended + "+00:00", "request": {"name": "itasca_gui_job", "arguments": {
            "action": "execute_code", "job_id": JOB, "code": "itasca.command(" + repr(kind + " save '" + str(target.as_posix()) + "'") + ")"}},
            "response": {"structuredContent": {"ok": True, "data": {"job_id": JOB, "task_id": TASK, "execution": {"output": "saved"}}}}})
        paths.append(str(path))
    handoff["save_receipts"] = paths
    handoff["late_observation"] = "late.json"
    write(root / "late.json", {"utc_started": "1970-01-01T00:02:20+00:00", "request": {
        "name": "itasca_gui_job", "arguments": {"action": "execute_code", "job_id": JOB}}, "response": {"structuredContent": {
            "ok": True, "data": {"job_id": JOB, "task_id": TASK, "execution": {"output": "FINAL_SAVED_COMPOSITION " + json.dumps({
                "name": "composition_" + REQUEST, "visible": True, "main_content_visible": True, "cycle": 42})}}}}})
    write(root / "final-state/handoff.json", handoff)


@pytest.mark.parametrize("mutation", [None, "name", "action", "time_before_save", "time_during_save", "save_end_missing", "time_missing", "data_job", "print_path"])
def test_saved_observation_must_be_own_real_operation_after_both_saves(bundle, mutation):
    add_saves(bundle)
    root, *_ = bundle
    path = root / "late.json"
    late = json.loads(path.read_text(encoding="utf-8"))
    if mutation == "name":
        late["request"]["name"] = "unrelated"
    elif mutation == "action":
        late["request"]["arguments"]["action"] = "status"
    elif mutation == "time_before_save":
        late["utc_started"] = "1970-01-01T00:02:05+00:00"
    elif mutation == "time_during_save":
        late["utc_started"] = "1970-01-01T00:02:12+00:00"
    elif mutation == "save_end_missing":
        save_path = root / "sav-handler.json"
        doc = json.loads(save_path.read_text(encoding="utf-8"))
        doc.pop("utc_completed")
        write(save_path, doc)
    elif mutation == "time_missing":
        late.pop("utc_started")
    elif mutation == "data_job":
        late["response"]["structuredContent"]["data"]["job_id"] = "f" * 12
    elif mutation == "print_path":
        save_path = root / "sav-handler.json"
        doc = json.loads(save_path.read_text(encoding="utf-8"))
        doc["request"]["arguments"]["code"] = "print(" + repr(str(root / "saved.sav")) + ")"
        write(save_path, doc)
    write(path, late)
    saved = evidence.inspect_evidence(str(root))["attempts"][0]["saved"]
    assert saved["post_save_presentation"] == ("historical_visible" if mutation is None else "unknown")
    if mutation == "print_path":
        assert saved["checks"][0]["status"] == "unknown"


def test_presentation_failure_does_not_change_completed_execution(bundle):
    root, _, _, job, _, _ = bundle
    job["presentation"]["state"] = "failed"
    write(root / ("itasca-job-" + JOB) / "run.json", job)
    got = evidence.inspect_evidence(str(root))["attempts"][0]
    assert got["execution"] == "completed" and got["presentation"] == "failed"


@pytest.mark.parametrize("mutation,code", [("missing", "missing_evidence"), ("invalid", "invalid_evidence"),
                                         ("array", "unsupported_evidence"), ("selector", "evidence_identity_conflict")])
def test_bad_index_is_explicit(bundle, mutation, code):
    root, _, _, _, _, handoff = bundle
    path = root / "final-state/handoff.json"
    if mutation == "missing":
        path.unlink()
    elif mutation == "invalid":
        path.write_text("{", encoding="utf-8")
    elif mutation == "array":
        write(path, [])
    else:
        write(path, dict(handoff, task_id="123abc"))
    with pytest.raises(evidence.InspectionError) as exc:
        evidence.inspect_evidence(str(root))
    assert exc.value.code == code


def test_unknown_plan_schema_cannot_succeed(bundle):
    root, run, _, _, _, _ = bundle
    write(run / "plan.json", {"schema_version": 99, "plan_id": PLAN, "run_id": PLAN})
    got = evidence.inspect_evidence(str(root))["attempts"][0]
    assert got["execution"] == "unknown"
    assert "unsupported_evidence" in got["checks"][-1]["basis"]


def test_native_verification_is_an_existing_record_and_must_match_task(bundle):
    root, _, composition, _, _, _ = bundle
    record = {"task_id": TASK, "verified": True, "presentation_target": "composition_" + REQUEST,
              "source": str(composition / "composition.p2dat"), "reservation": [{"generation": GENERATION}]}
    write(root / "native-series-verification.json", record)
    got = evidence.inspect_evidence(str(root))["attempts"][0]["native_validation"]
    assert got["status"] == "historical_verification_record"
    assert "not reparsed" in got["basis"]
    write(root / "native-series-verification.json", dict(record, task_id="123abc"))
    assert evidence.inspect_evidence(str(root))["attempts"][0]["native_validation"]["status"] == "unknown"


def test_source_catalog_is_projected_and_placeholders_stay_pending(monkeypatch):
    from itasca_personal import module_capabilities
    monkeypatch.setattr(module_capabilities, "discover", lambda **kw: {"capabilities": [
        {"id": "source.changed", "unit": "fresh", "sampling_kind": "snapshot", "availability": {"status": "provider_unimplemented"}}],
        "availability_semantics": "declaration is not measurement"})
    got = inspect.feature_map("native_composition", "granular")
    assert got["quantity_catalog"]["items"][0]["id"] == "source.changed"
    assert got["quantity_catalog"]["items"][0]["unit"] == "fresh"
    composition = got["features"][0]["templates"][1]["arguments"]["composition"]
    assert composition["schema_version"] == 2
    assert composition["panels"][0]["curves"][0]["y"].startswith("<")
    with pytest.raises(evidence.InspectionError, match="Choose one"):
        inspect.feature_map("unknown")


@pytest.mark.asyncio
async def test_real_tool_boundary_readonly_no_io_mutation_or_engine(bundle, monkeypatch):
    root, *_ = bundle
    import httpx

    from itasca_mcp.bridge import client as bridge
    from itasca_personal import case_workflow, gui_workflow, module_engine, module_manifest

    def forbidden(*args, **kwargs):
        raise AssertionError("inspection attempted a write/dispatch/GUI operation")

    monkeypatch.setattr(bridge, "get_bridge_client", forbidden)
    monkeypatch.setattr(gui_workflow, "prepare_gui", forbidden)
    monkeypatch.setattr(module_manifest, "build_plan", forbidden)
    monkeypatch.setattr(module_manifest, "register_composition", forbidden)
    monkeypatch.setattr(case_workflow, "preflight", forbidden)
    monkeypatch.setattr(case_workflow, "reserve", forbidden)
    monkeypatch.setattr(module_engine, "_write", forbidden)
    monkeypatch.setattr(httpx, "AsyncClient", forbidden)
    monkeypatch.setattr(Path, "write_text", forbidden)
    monkeypatch.setattr(Path, "write_bytes", forbidden)
    import subprocess
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    import builtins
    original_open, original_path_open = builtins.open, Path.open

    def guarded_open(file, mode="r", *args, **kwargs):
        assert not any(flag in mode for flag in "wax+")
        return original_open(file, mode, *args, **kwargs)

    def guarded_path_open(path, mode="r", *args, **kwargs):
        assert not any(flag in mode for flag in "wax+")
        return original_path_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(Path, "open", guarded_path_open)
    server = FastMCP("offline-inspection-test")
    inspect.register(server)
    async with Client(server) as client:
        tools = await client.list_tools()
        assert tools[0].annotations.readOnlyHint is True
        f = (await client.call_tool("itasca_workflow_inspect", {"action": "features", "feature_id": "terminal_presentation"})).data
        assert f["ok"] is True
        e = (await client.call_tool("itasca_workflow_inspect", {"action": "evidence", "evidence_root": str(root)})).data
        assert e["ok"] is True and e["data"]["attempts"][0]["execution"] == "completed"
        bad = (await client.call_tool("itasca_workflow_inspect", {"action": "features", "feature_id": "missing"})).data
        assert bad["ok"] is False and bad["error"]["code"] == "unknown_feature"


def test_outside_and_parent_traversal_rejected(bundle):
    root, *_ = bundle
    with pytest.raises(evidence.InspectionError, match="traversal"):
        evidence.inspect_evidence(str(root / ".." / "evidence"))
    with pytest.raises(evidence.InspectionError):
        evidence.inspect_evidence(str(root.parent.parent))
