"""Certified completed loading restores migrate PID, never physical state."""

import asyncio
import copy
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP

from itasca_personal import module_engine, module_manifest, module_runtime
from itasca_personal import rocktesting_adapter as adapter


@pytest.fixture
def registered_loading(tmp_path, monkeypatch):
    registry = tmp_path / "registry"
    registry.mkdir()
    monkeypatch.setattr(module_manifest, "REGISTRY", registry)
    source = tmp_path / "source"
    source.mkdir()
    checkpoint = source / "loading.sav"
    checkpoint.write_bytes(b"controlled SAV fixture; not a real engine save")
    key = "c"*24
    plan = dict(adapter="rocktesting3d", code_stage="loading_stop", plan_id=key, run_id=key,
        run_dir=str(source), checkpoint_path=str(checkpoint), plan_path=str(source / "plan.json"))
    generation = module_manifest.digest(checkpoint)
    state = dict(engine_pid=101, cycle=42906, globals=dict(peak_stress=100., sample_height=.08),
                 histories=dict(stress=[[4100., -20.], [42900., -70.]]))
    proof = dict(plan_id=key, run_id=key, phase="solve", task_id="verified-task", instance_id="original-instance",
        engine_pid=101, generation=generation, source=str(checkpoint.resolve()))
    receipt = dict(state="completed", initialized=True, phase="solve", run_id=key, checkpoint_sha256=generation,
        engine_pid=101, after=state, tracked_execution_proof=proof,
        loading_ledger=dict(cumulative_cycles=39303, warmup_completed=1000))
    module_engine._write(Path(plan["plan_path"]), plan)
    module_engine._write(source / "solve-receipt.json", receipt)
    module_engine._write(registry / (key + ".json"), dict(plan_path=plan["plan_path"],
        plan_sha256=module_manifest.digest(Path(plan["plan_path"])), pins={}))
    return plan, receipt


def test_migration_allows_only_process_id(registered_loading):
    _, receipt = registered_loading
    after = copy.deepcopy(receipt["after"])
    after["engine_pid"] = 202
    assert adapter.validate_loading_migration(after, receipt["after"])["all_other_fields_equal"]
    for mutate in (lambda x: x.update(cycle=42907), lambda x: x["globals"].update(peak_stress=0),
                   lambda x: x["histories"]["stress"].append([42910., -60.]), lambda x: x.update(extra="foreign")):
        bad = copy.deepcopy(after)
        mutate(bad)
        with pytest.raises(ValueError, match="physical/reference/peak/history"):
            adapter.validate_loading_migration(bad, receipt["after"])


def test_loading_restore_rejects_foreign_path_even_with_same_bytes(registered_loading, tmp_path):
    plan, _ = registered_loading
    copied = tmp_path / "foreign.sav"
    copied.write_bytes(Path(plan["checkpoint_path"]).read_bytes())
    with pytest.raises(module_manifest.ModuleError) as caught:
        adapter.validate_loading_checkpoint(copied, plan)
    assert caught.value.code == "checkpoint_source_mismatch"
    with pytest.raises(module_manifest.ModuleError):
        adapter.validate_loading_checkpoint(Path(plan["checkpoint_path"]), dict(plan, code_stage="restore_import"))


@pytest.mark.asyncio
async def test_normal_restore_plan_pins_original_execution_without_solving(registered_loading, tmp_path):
    original, receipt = registered_loading
    server = FastMCP("IT29 recovery")
    module_runtime.register(server, asyncio.Lock())
    async with Client(server) as client:
        result = (await client.call_tool("itasca_module_runtime", dict(action="plan", case_id="rocktesting",
            dimension="3d", code_stage="restore_import", checkpoint=original["plan_id"],
            source_checkpoint=original["checkpoint_path"], work_dir=str(tmp_path / "recovery")))).structured_content
    assert result["ok"]
    plan = module_manifest.load_plan(result["data"]["plan_id"])
    assert plan["loading_trial_restore"] and plan["code_stage"] == "restore_import"
    assert plan["loading_origin_state"] == receipt["after"] and plan["cycle_limit"] == 0
    assert not plan["solve_script"]
    assert plan["import_checkpoint_sha256"] == receipt["checkpoint_sha256"]
    assert not module_manifest.completed_receipt_path(plan).exists()
    with pytest.raises(FileNotFoundError):
        module_manifest.completed_checkpoint(plan)


def test_missing_original_solve_proof_cannot_become_restore_source(registered_loading):
    plan, receipt = registered_loading
    receipt.pop("tracked_execution_proof")
    module_engine._write(Path(plan["run_dir"]) / "solve-receipt.json", receipt)
    with pytest.raises(module_manifest.ModuleError, match="execution proof"):
        adapter.validate_loading_checkpoint(Path(plan["checkpoint_path"]), plan)
