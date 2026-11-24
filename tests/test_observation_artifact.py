"""Exact observation artifacts survive the real stdout cap without engine replay."""
import asyncio
import contextlib
import importlib
import copy
import io
import json
import os
import sys
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP

from itasca_mcp.contracts import build_ok
from itasca_personal import module_capabilities, module_engine, module_manifest, module_runtime
from tests import test_workflow_recovery as fixtures


@pytest.fixture
def observed(monkeypatch, tmp_path):
    engine, plan = fixtures.imported.__wrapped__(monkeypatch, tmp_path)
    selected = module_capabilities.select(plan, list(plan["monitor_bindings"]))
    rows = [module_capabilities.observe(engine, cap) for cap in selected.values()]
    path = Path(plan["run_dir"]) / ("observations-" + "a" * 12 + ".json")
    module_engine._write(path, {"observations": rows})
    return engine, plan, selected, path


@pytest.mark.asyncio
async def test_formal_five_quantity_legacy_readback_does_not_call_engine(observed):
    _, plan, selected, path = observed
    server = FastMCP("observation-legacy")
    module_runtime.register(server, asyncio.Lock())  # deliberately no GUI handler
    async with Client(server) as client:
        result = (await client.call_tool("itasca_module_runtime", {"action": "observe", "plan_id": plan["plan_id"],
            "quantity_ids": list(selected), "observation_ref": str(path)})).data
    assert result["ok"], result
    data = result["data"]
    assert data["dispatched"] is False and data["live_current"] == "unknown"
    assert data["observation_scope"] == "checkpoint_bound_history_artifact"
    assert len(data["observations"]) == 5 and all(o["sample_count"] == 2 for o in data["observations"])
    assert all("samples" not in o["binding"] for o in data["observations"])
    assert len(json.loads(path.read_text())["observations"][0]["binding"]["samples"]) == 2


@pytest.mark.parametrize("change", ["quantity", "sample", "source", "name", "cycle", "outside", "sampling_kind"])
def test_legacy_artifact_rejects_foreign_or_changed_binding(observed, tmp_path, change):
    _, plan, selected, path = observed
    data = json.loads(path.read_text())
    first = data["observations"][0]
    if change == "quantity":
        first["quantity"] = "foreign"
    elif change == "sample":
        first["binding"]["samples"][0][1] = 999
    elif change == "source":
        first["binding"]["source_details"]["branch"] = "foreign"
    elif change == "name":
        first["binding"]["history_name"] = "52"
    elif change == "cycle":
        first["cycle"] += 1
    elif change == "sampling_kind":
        first["sampling_kind"] = "snapshot"
    else:
        path = tmp_path / path.name
    module_engine._write(path, data)
    with pytest.raises(module_manifest.ModuleError) as error:
        module_runtime.read_observation_artifact(plan, selected, str(path))
    assert error.value.code in {"observation_reference_invalid", "observation_identity_mismatch", "observation_binding_mismatch"}


@pytest.mark.asyncio
async def test_fresh_five_quantity_path_uses_short_receipt_under_real_cap(observed, monkeypatch):
    engine, plan, selected, _ = observed
    monkeypatch.setitem(sys.modules, "itasca", engine)
    server = FastMCP("observation-short-ref")
    stdout_lengths = []

    @server.tool()
    async def itasca_gui_job(action: str, job_id: str, code: str) -> dict:
        assert "importlib.reload(module_capabilities)" in code
        monkeypatch.setattr(importlib, "reload", lambda mod: mod)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            exec(code, {})  # production-generated observation code; synthetic API only
        stdout_lengths.append(len(output.getvalue()))
        bounded = build_ok({"output": output.getvalue()})
        return {"ok": True, "data": {"execution": bounded["data"], "bridge_instance": {"pid": os.getpid()}}}

    module_runtime.register(server, asyncio.Lock())
    async with Client(server) as client:
        result = (await client.call_tool("itasca_module_runtime", {"action": "observe", "plan_id": plan["plan_id"],
            "quantity_ids": list(selected), "job_id": "controlled-api"})).data
    assert result["ok"], result
    data = result["data"]
    assert len(data["observations"]) == 5 and data["observation_scope"] == "bound_observation_artifact"
    assert stdout_lengths[0] < 4000
    packet = json.loads(Path(data["observation_ref"]).read_text())
    assert packet["plan_id"] == plan["plan_id"] and packet["run_id"] == plan["run_id"]
    assert packet["checkpoint_generation"] == module_manifest.completed_checkpoint(plan)[1]["checkpoint_sha256"]
    assert data["engine_identity"]["status"] == "verified"
    assert data["engine_identity"]["engine_pid"] == os.getpid()
    assert len(packet["observations"]) == 5
    forged = copy.deepcopy(packet)
    forged["plan_id"] = "foreign"
    module_engine._write(Path(data["observation_ref"]), forged)
    with pytest.raises(module_manifest.ModuleError, match="plan/selection/generation"):
        module_runtime.read_observation_artifact(plan, selected, data["observation_ref"])


def test_completed_checkpoint_must_belong_to_same_run_stage_branch(observed):
    _, plan, selected, path = observed
    ref = module_manifest.completed_receipt_path(plan)
    packet = module_manifest.read_json(ref)
    packet["run_id"] = "foreign"
    module_engine._write(ref, packet)
    with pytest.raises(module_manifest.ModuleError, match="another run/stage/branch"):
        module_runtime.read_observation_artifact(plan, selected, str(path))


def test_historical_schema1_pid_is_unverified_without_independent_bridge(observed):
    _, plan, selected, path = observed
    packet = module_manifest.read_json(path)
    packet.update(schema_version=1, observation_id=path.stem.removeprefix("observations-"), plan_id=plan["plan_id"],
                  run_id=plan["run_id"], checkpoint_generation=module_manifest.completed_checkpoint(plan)[1]["checkpoint_sha256"],
                  quantity_ids=list(selected), engine_pid=999999)
    module_engine._write(path, packet)
    result = module_runtime.read_observation_artifact(plan, selected, str(path))
    assert "engine_pid" not in result["observation_identity"]
    assert result["engine_identity"]["status"] == "unverified" and result["engine_identity"]["engine_pid"] is None
    with pytest.raises(module_manifest.ModuleError, match="bridge instance"):
        module_runtime.read_observation_artifact(plan, selected, str(path), expected_engine_pid=69388)
