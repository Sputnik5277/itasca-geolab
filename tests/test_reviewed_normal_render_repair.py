"""Explicit visual rejection consumes hop2 without increasing the normal budget."""

import json
from types import SimpleNamespace

import pytest

from itasca_personal import case_workflow as workflow
from itasca_personal import module_manifest as manifest


@pytest.fixture
def context(monkeypatch, tmp_path):
    monkeypatch.setattr(manifest, "REGISTRY", tmp_path / "registry")
    monkeypatch.setattr(workflow, "STATE", tmp_path / "attempts.sqlite3")
    monkeypatch.setattr(workflow, "_check_product", lambda *args: None)
    manifest.REGISTRY.mkdir()
    run = tmp_path / "run"
    run.mkdir()
    output = run / "composition"
    output.mkdir()
    source = tmp_path / "source.sav"
    source.write_bytes(b"fixture checkpoint, not a PFC save")
    generation = manifest.digest(source)
    plan_id, request_id = "a" * 24, "b" * 24
    plan = {
        "plan_id": plan_id,
        "run_id": plan_id,
        "product": "pfc3d",
        "start_mode": "import",
        "run_dir": str(run),
        "checkpoint_path": str(source),
        "origin": "imported_checkpoint",
        "selection": {"case_id": "softbonded", "dimension": "3d", "material": "soft_bonded", "test": "triax-p10000"},
    }
    stage = output / "render-receipt.json"
    stage.write_text(json.dumps({"state": "completed"}), encoding="utf-8")
    (run / "import-receipt.json").write_text(
        json.dumps({"state": "completed", "checkpoint_sha256": generation}), encoding="utf-8"
    )
    entry = output / "module-render.py"
    text = "# itasca-module-plan:" + plan_id + "\n# itasca-module-composition:" + request_id + "\n"
    entry.write_text(text, encoding="utf-8")
    variant = {
        "plan_id": plan_id,
        "request_id": request_id,
        "preset_id": None,
        "directory": str(output),
        "receipt_path": str(stage),
        "checkpoint_sha256": generation,
        "ttl_figure": "composition:" + request_id,
        "entry_script": str(entry),
        "pins": {str(entry): manifest.digest(entry)},
        "requirements": {"evidence_kind": "raw_history_dynamic"},
    }
    config = manifest._composition_path(plan_id, request_id)
    config.write_text(json.dumps(variant), encoding="utf-8")
    review, authorization = tmp_path / "review.md", tmp_path / "authorization.json"
    review.write_text("Explicit fixture visual rejection: clipped exponent", encoding="utf-8")
    authorization.write_text("{}", encoding="utf-8")
    job = {
        "state": "completed",
        "result_completed": True,
        "task_id": "own-task",
        "steps": {"status": {"status": "completed"}},
        "case_workflow": {"plan_id": plan_id, "request_id": request_id, "preset_id": None, "receipt_path": str(stage)},
    }
    job_path = tmp_path / "job.json"
    job_path.write_text(json.dumps(job), encoding="utf-8")
    monkeypatch.setattr(manifest, "load_plan", lambda *args, **kwargs: plan)
    case = "module:softbonded:3d:soft_bonded:triax-p10000"
    workflow.reserve(case, [(variant["ttl_figure"], generation)])
    return SimpleNamespace(**locals())


def authorize(c, remaining=True):
    return manifest.authorize_render_variant_repair(
        c.plan_id,
        None,
        authorization_ref=str(c.authorization),
        failed_job_receipt=str(c.job_path),
        reason="Explicitly reviewed clipped exponent",
        request_id=c.request_id,
        review_ref=str(c.review),
        rejected_task_id="own-task",
        use_remaining_attempt=remaining,
    )


def test_reviewed_repair_consumes_original_hop2_and_blocks_hop3(context, monkeypatch):
    c = context
    binding = authorize(c)
    assert binding["extra_attempts"] == 0 and binding["budget_mode"] == "remaining_normal_attempt"
    assert workflow.reserve(c.case, [(c.variant["ttl_figure"], c.generation)], consume=False)[0]["hop"] == 2
    variant = {**c.variant, "single_repair": binding}
    monkeypatch.setattr(manifest, "load_composition", lambda *args: (c.plan, variant))
    admitted = manifest.admission(c.entry, c.text, reserve_hops=True)
    assert admitted["reservations"][0]["hop"] == 2
    assert "single_repair" not in admitted["reservations"][0]
    assert (c.output / "review-rejected-own-task" / "variant.json").is_file()
    with pytest.raises(workflow.WorkflowError, match="TTL=2"):
        manifest.admission(c.entry, c.text, reserve_hops=True)


@pytest.mark.parametrize("wrong", ["request", "generation", "review", "task", "budget"])
def test_wrong_identity_review_or_exhausted_budget_cannot_create_repair(context, wrong):
    c = context
    if wrong == "request":
        c.job["case_workflow"]["request_id"] = "c" * 24
        c.job_path.write_text(json.dumps(c.job), encoding="utf-8")
    elif wrong == "generation":
        c.variant["checkpoint_sha256"] = "d" * 64
        c.config.write_text(json.dumps(c.variant), encoding="utf-8")
    elif wrong == "review":
        c.review.unlink()
    elif wrong == "task":
        c.job["task_id"] = "foreign-task"
        c.job_path.write_text(json.dumps(c.job), encoding="utf-8")
    else:
        workflow.reserve(c.case, [(c.variant["ttl_figure"], c.generation)])
    with pytest.raises(manifest.ModuleError):
        authorize(c)
    assert not c.config.with_suffix(".repair.json").exists()
    assert not (c.output / "review-rejected-own-task").exists()


def test_existing_extra_repair_mode_is_still_explicit_hop3(context, monkeypatch):
    c = context
    workflow.reserve(c.case, [(c.variant["ttl_figure"], c.generation)])
    binding = authorize(c, remaining=False)
    assert binding["extra_attempts"] == 1 and "budget_mode" not in binding
    monkeypatch.setattr(manifest, "load_composition", lambda *args: (c.plan, {**c.variant, "single_repair": binding}))
    result = manifest.admission(c.entry, c.text, reserve_hops=True)
    assert result["reservations"][0]["hop"] == 3 and result["reservations"][0]["single_repair"]


def test_render_only_binding_cannot_submit_restore_stage(context):
    c = context
    c.plan.update(
        adapter="softbonded",
        code_stage="restore_import",
        active_binding_id="reviewed-render",
        plan_path=str(c.run / "plan.json"),
        source_root=str(c.run),
        restore_import_script=str(c.run / "module-restore-import.py"),
    )
    from pathlib import Path

    entry = Path(c.plan["restore_import_script"])
    text = manifest.generated_entry(c.plan, "restore_import")
    with pytest.raises(manifest.ModuleError) as exc:
        manifest.admission(entry, text, reserve_hops=False)
    assert exc.value.code == "render_binding_scope"



def test_known_failed_repair_uses_original_hop2_and_archives_failure(context,monkeypatch):
    c=context
    c.job.update(state="failed",result_completed=False)
    c.job["steps"]["status"]["status"]="failed"
    c.job_path.write_text(json.dumps(c.job),encoding="utf-8")
    c.stage.write_text(json.dumps({"state":"failed","error":"Bad conversion Magenta"}),encoding="utf-8")
    original=c.config.read_bytes()
    binding=manifest.authorize_render_variant_repair(c.plan_id,None,authorization_ref=str(c.authorization),
        failed_job_receipt=str(c.job_path),reason="Use canonical native lowercase color",request_id=c.request_id,
        failed_task_id="own-task",use_remaining_attempt=True)
    assert binding["extra_attempts"]==0 and binding["budget_mode"]=="remaining_normal_attempt"
    assert c.config.read_bytes()==original
    archived=json.loads(__import__('pathlib').Path(binding["failed_job_receipt"]).read_text(encoding="utf-8"))
    assert archived["task_id"]=="own-task" and archived["state"]=="failed"
    monkeypatch.setattr(manifest,"load_composition",lambda *args:(c.plan,{**c.variant,"single_repair":binding}))
    admitted=manifest.admission(c.entry,c.text,reserve_hops=True)
    assert admitted["reservations"][0]["hop"]==2
    with pytest.raises(workflow.WorkflowError,match="TTL=2"):
        manifest.admission(c.entry,c.text,reserve_hops=True)



def test_unentered_compatibility_failure_reuses_hop2_once_without_refund(context):
    c=context
    c.job.update(state="failed",result_completed=False)
    c.job["steps"]["status"]["status"]="failed"
    c.job_path.write_text(json.dumps(c.job),encoding="utf-8")
    c.stage.write_text(json.dumps({"state":"failed","error":"Bad conversion Magenta"}),encoding="utf-8")
    manifest.authorize_render_variant_repair(c.plan_id,None,authorization_ref=str(c.authorization),
        failed_job_receipt=str(c.job_path),reason="Canonical color fix",request_id=c.request_id,
        failed_task_id="own-task",use_remaining_attempt=True)
    reservation=workflow.reserve(c.case,[(c.variant["ttl_figure"],c.generation)])[0]
    assert reservation["hop"]==2
    entry_job=dict(c.job,task_id="entry-task")
    entry_job["case_workflow"]={**c.job["case_workflow"],"entry_script":str(c.entry),"reservations":[reservation]}
    entry_job["steps"]={"status":{"status":"failed","message":"Remaining normal attempt requires the same case and explicit completed-render review"}}
    failed_entry=c.tmp_path/"entry-job.json";failed_entry.write_text(json.dumps(entry_job),encoding="utf-8")
    original_config=c.config.read_bytes();original_repair=c.config.with_suffix(".repair.json").read_bytes()
    retry=manifest.authorize_render_entry_retry(c.plan_id,c.request_id,authorization_ref=str(c.authorization),
        failed_job_receipt=str(failed_entry),failed_task_id="entry-task")
    assert c.config.read_bytes()==original_config and c.config.with_suffix(".repair.json").read_bytes()==original_repair
    assert manifest.reuse_entry_failure_reservation(retry,consume=False)[0]["hop"]==2
    assert manifest.reuse_entry_failure_reservation(retry,consume=True)[0]["reused_after_unentered_task"]=="entry-task"
    with pytest.raises(manifest.ModuleError,match="already submitted"):
        manifest.reuse_entry_failure_reservation(retry,consume=True)
    import sqlite3
    with sqlite3.connect(str(workflow.STATE)) as db:
        assert db.execute("SELECT hops FROM attempts WHERE case_id=? AND figure=? AND generation=?",(c.case,c.variant["ttl_figure"],c.generation)).fetchone()[0]==2
    with pytest.raises(manifest.ModuleError,match="already has"):
        manifest.authorize_render_entry_retry(c.plan_id,c.request_id,authorization_ref=str(c.authorization),
            failed_job_receipt=str(failed_entry),failed_task_id="entry-task")
