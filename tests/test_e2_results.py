"""Offline declared-result association tests."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from itasca_mcp.tools import execute_task
from itasca_personal import audit, snapshot, stage_tools
from itasca_personal.ledger import get_ledger


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("ITASCA_E1_TEST_ROOT", str(tmp_path / "ledger"))
    monkeypatch.setattr("itasca_mcp.config.get_bridge_config", lambda: SimpleNamespace(url="http://fixture"))
    monkeypatch.setattr(stage_tools, "_endpoint", lambda: "http://fixture")
    monkeypatch.setattr(stage_tools, "_sessions", {"session": {"endpoint_key": "http://fixture"}})
    script = tmp_path / "run.py"
    script.write_text("print(1)")

    class Client:
        url = "http://fixture"

        async def execute_task(self, **kwargs):
            # Echo the id this request generated, as a compliant kernel does.
            return {"status": "pending", "request_id": kwargs.get("request_id")}

    client = Client()
    client.execute_task = audit._execution_wrapper(Client.execute_task, "execute_task").__get__(client)

    async def connect():
        return client

    monkeypatch.setattr(execute_task, "get_bridge_client", connect)
    return script


async def observe(monkeypatch, status):
    async def read(self, command, payload, **kwargs):
        return {"status": status, "data": {"task_id": payload["task_id"], "start_time": 1, "end_time": 2}}, {
            "observed_at": audit.now()
        }

    monkeypatch.setattr(stage_tools.RegistryReader, "read", read)


async def use_client(monkeypatch, instance):
    class Client:
        url = "http://fixture"

        async def execute_task(self, **kwargs):
            # Echo the id this request generated, as a compliant kernel does.
            return {
                "status": "pending",
                "bridge_instance": instance,
                "request_id": kwargs.get("request_id"),
            }

    client = Client()
    client.execute_task = audit._execution_wrapper(Client.execute_task, "execute_task").__get__(client)

    async def connect():
        return client

    monkeypatch.setattr(execute_task, "get_bridge_client", connect)


async def observe_on(monkeypatch, status, instance):
    async def read(self, command, payload, **kwargs):
        return {
            "status": status,
            "data": {"task_id": payload["task_id"], "start_time": 1, "end_time": 2},
            "bridge_instance": instance,
        }, {"observed_at": audit.now()}

    monkeypatch.setattr(stage_tools.RegistryReader, "read", read)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["completed", "failed", "interrupted"])
async def test_results_persist_once_and_offline(env, monkeypatch, status):
    existing = env.parent / "existing.sav"
    existing.write_bytes(b"old")
    new = env.parent / "new.sav"
    missing = env.parent / "missing.sav"
    submission = await execute_task._snapshot_task(str(env), "test", None, [str(existing), str(new), str(missing)])
    association = submission["data"]["snapshot"]
    eid = association["execution_id"]
    await observe(monkeypatch, "pending")
    original = snapshot.output_metadata
    monkeypatch.setattr(snapshot, "output_metadata", lambda p: pytest.fail("pending output probe"))
    pending = await stage_tools.run_status("session", execution_id=eid)
    assert all(x["observation"]["status"] == "not_checked" for x in pending["data"]["result_files"])
    assert pending["data"]["result_observed_at"] is None
    assert pending["data"]["provenance"]["artifact"]["status"] == "pending"
    assert pending["data"]["provenance"]["artifact"]["queried"] is False
    monkeypatch.setattr(snapshot, "output_metadata", original)
    new.write_bytes(b"new")
    await observe(monkeypatch, status)
    result = await stage_tools.run_status("session", execution_id=eid)
    assert result["data"]["code_snapshot"]["inputs"][0]["original_path"] == str(env)
    assert [x["observation"]["status"] for x in result["data"]["result_files"]] == [
        "preexisting_unchanged",
        "present",
        "missing",
    ]
    artifact = result["data"]["provenance"]["artifact"]
    assert artifact["status"] == "incomplete"
    assert artifact["reason"] == "declared_outputs_preexisting_unchanged"
    assert artifact["supports"] == "unknown"
    assert artifact["complete"] is False
    assert artifact["target_ref"]["binding_status"] == "bound"
    assert artifact["target_ref"]["declared_count"] == 3
    assert result["data"]["independent_sources"] == 0
    if status != "completed":
        assert result["state"] == status.upper()
    monkeypatch.setattr(snapshot, "output_metadata", lambda p: pytest.fail("duplicate result probe"))
    again = await stage_tools.run_status("session", task_id=association["task_id"])
    assert again["data"]["result_files"] == result["data"]["result_files"]
    assert again["data"]["result_observed_at"] == result["data"]["result_observed_at"]
    assert result["data"]["result_observed_at"] == next(
        e["occurred_at"] for e in get_ledger().find(eid) if e["event_type"] == "result_observation"
    )
    assert sum(e["event_type"] == "result_observation" for e in get_ledger().find(eid)) == 1

    async def offline(*args, **kwargs):
        raise stage_tools.ReadFailureError("registry_timeout", {})

    monkeypatch.setattr(stage_tools.RegistryReader, "read", offline)
    offline_result = await stage_tools.run_status("session", execution_id=eid)
    assert offline_result["data"]["result_files"] == result["data"]["result_files"]
    assert offline_result["data"]["result_observed_at"] == result["data"]["result_observed_at"]
    assert offline_result["data"]["provenance"]["artifact"]["status"] == "stale"
    assert offline_result["data"]["provenance"]["artifact"]["supports"] == "unknown"
    assert offline_result["data"]["independent_sources"] == 0


@pytest.mark.asyncio
async def test_artifact_source_all_declared_outputs_present(env, monkeypatch):
    out = env.parent / "only.sav"
    submitted = await execute_task._snapshot_task(str(env), "test", None, [str(out)])
    eid = submitted["data"]["snapshot"]["execution_id"]
    await observe(monkeypatch, "completed")
    out.write_bytes(b"new")

    result = await stage_tools.run_status("session", execution_id=eid)

    assert result["data"]["result_files"][0]["observation"]["status"] == "present"
    artifact = result["data"]["provenance"]["artifact"]
    assert artifact["status"] == "ok"
    assert artifact["reason"] == "declared_outputs_observed"
    assert artifact["supports"] == "success"
    assert artifact["complete"] is True
    assert artifact["target_ref"]["binding_status"] == "bound"
    assert artifact["target_ref"]["declared_count"] == 1
    assert result["data"]["independent_sources"] == 1
    assert result["state"] == "UNKNOWN"
    assert "single_independent_source" in result["data"]["reason_codes"]


@pytest.mark.asyncio
async def test_artifact_source_missing_output_does_not_vote(env, monkeypatch):
    out = env.parent / "missing-only.sav"
    submitted = await execute_task._snapshot_task(str(env), "test", None, [str(out)])
    eid = submitted["data"]["snapshot"]["execution_id"]
    await observe(monkeypatch, "completed")

    result = await stage_tools.run_status("session", execution_id=eid)

    artifact = result["data"]["provenance"]["artifact"]
    assert artifact["status"] == "incomplete"
    assert artifact["reason"] == "declared_outputs_incomplete"
    assert artifact["supports"] == "unknown"
    assert artifact["complete"] is False
    assert artifact["target_ref"]["binding_status"] == "bound"
    assert result["data"]["independent_sources"] == 0
    assert result["state"] == "UNKNOWN"


@pytest.mark.asyncio
async def test_invalid_output_precedes_any_probe_and_connection(env, monkeypatch):
    monkeypatch.setattr(Path, "lstat", lambda p: pytest.fail("unexpected path probe"))

    async def forbidden():
        pytest.fail("unexpected connection")

    monkeypatch.setattr(execute_task, "get_bridge_client", forbidden)
    result = await execute_task._snapshot_task(str(env), "test", None, ["E:/forbidden.sav"])
    assert result["error"]["code"] == "snapshot_prepare_failed"


@pytest.mark.asyncio
async def test_binding_failure_does_not_resend(env, monkeypatch):
    writes = audit.write_event

    def write(ctx, event, payload):
        return False if event == "task_binding" else writes(ctx, event, payload)

    monkeypatch.setattr(audit, "write_event", write)
    result = await execute_task._snapshot_task(str(env), "test", None, [str(env.parent / "out.sav")])
    assert result["ok"] and result["data"]["task_status"] == "pending"
    assert result["data"]["snapshot"]["evidence_degraded"]


@pytest.mark.asyncio
async def test_collision_and_endpoint_mismatch_never_bind(env, monkeypatch):
    from uuid import uuid4

    out = env.parent / "out.sav"
    submitted = await execute_task._snapshot_task(str(env), "test", None, [str(out)])
    assoc = submitted["data"]["snapshot"]
    await observe(monkeypatch, "completed")
    audit.write_event(
        {"execution_id": str(uuid4()), "endpoint_key": "http://fixture", "task_id": assoc["task_id"]}, "call_intent", {}
    )
    monkeypatch.setattr(snapshot, "output_metadata", lambda p: pytest.fail("ambiguous output probe"))
    result = await stage_tools.run_status("session", execution_id=assoc["execution_id"])
    assert result["data"]["task_mapping"]["status"] == "ambiguous"
    assert result["data"]["code_snapshot"]["task_id"] is None
    assert result["data"]["result_files"][0]["observation"]["status"] == "not_checked"
    artifact = result["data"]["provenance"]["artifact"]
    assert artifact["status"] == "unbound"
    assert artifact["queried"] is False
    assert artifact["target_ref"]["binding_status"] == "unbound"
    stage_tools._sessions["other"] = {"endpoint_key": "http://other"}
    monkeypatch.setattr(stage_tools, "_endpoint", lambda: "http://other")
    mismatch = await stage_tools.run_status("other", execution_id=assoc["execution_id"])
    assert mismatch["error"]["code"] == "execution_endpoint_mismatch"


@pytest.mark.asyncio
async def test_result_write_failure_preserves_status(env, monkeypatch):
    submitted = await execute_task._snapshot_task(str(env), "test", None, [str(env.parent / "out.sav")])
    await observe(monkeypatch, "failed")
    ledger = get_ledger()
    append = ledger.append

    def fail_result(event):
        if event["event_type"] == "result_observation":
            raise OSError("disk full")
        return append(event)

    monkeypatch.setattr(ledger, "append", fail_result)
    monkeypatch.setattr(stage_tools, "get_ledger", lambda: ledger)
    result = await stage_tools.run_status("session", execution_id=submitted["data"]["snapshot"]["execution_id"])
    assert result["state"] == "FAILED"
    assert result["data"]["result_observed_at"] is not None
    assert any(w["code"] == "result_observation_degraded" for w in result["warnings"])


@pytest.mark.asyncio
async def test_registered_output_prepare_failure_no_connection(env, monkeypatch):
    from itasca_personal.server import mcp

    async def forbidden():
        pytest.fail("unexpected connection")

    monkeypatch.setattr(execute_task, "get_bridge_client", forbidden)
    monkeypatch.setattr("itasca_mcp.bridge.context.get_bridge_client", forbidden)
    result = await mcp.call_tool(
        "itasca_execute_task", {"entry_script": str(env), "description": "test", "output_files": ["E:/no.sav"]}
    )
    assert result.structured_content["error"]["code"] == "snapshot_prepare_failed"


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["not_submitted", "unknown"])
async def test_explicit_execution_recovers_unsubmitted_snapshot(env, monkeypatch, outcome):
    async def connect():
        if outcome == "not_submitted":
            raise OSError("offline")

        class Client:
            async def execute_task(self, **kwargs):
                raise TimeoutError("unknown")

        return Client()

    monkeypatch.setattr(execute_task, "get_bridge_client", connect)
    submitted = await execute_task._snapshot_task(str(env), "test", None, [str(env.parent / "out.sav")])
    association = submitted["error"]["details"]["snapshot"]
    events = get_ledger().find(association["execution_id"])
    manifest = next(e for e in events if e["event_type"] == "snapshot_manifest")
    assert manifest["payload"]["input_count"] == 1

    async def offline(*args, **kwargs):
        raise stage_tools.ReadFailureError("registry_timeout", {})

    monkeypatch.setattr(stage_tools.RegistryReader, "read", offline)
    monkeypatch.setattr(snapshot, "output_metadata", lambda p: pytest.fail("unsubmitted output probe"))
    result = await stage_tools.run_status("session", execution_id=association["execution_id"])
    assert result["data"]["code_snapshot"]["inputs"][0]["original_path"] == str(env)
    assert result["data"]["code_snapshot"]["task_id"] is None
    assert result["data"]["result_files"][0]["observation"]["status"] == "not_checked"


def test_output_limits_and_large_metadata_only(env, monkeypatch):
    large = env.parent / "large.sav"
    with large.open("wb") as stream:
        stream.truncate(snapshot.MAX_TOTAL + 1)
    refs, outputs = [], []
    snapshot.prepare(str(env), None, "large", refs, [str(large)], outputs)
    assert outputs[0]["baseline"]["size"] > snapshot.MAX_TOTAL
    with pytest.raises(ValueError, match="64"):
        snapshot.prepare(str(env), None, "too-many", [], [str(large)] * 65, [])
    with pytest.raises(ValueError, match="regular file"):
        snapshot.prepare(str(env), None, "directory", [], [str(env.parent)], [])


@pytest.mark.asyncio
async def test_concurrent_result_event_conflict_reuses_committed_observation(env, monkeypatch):
    from itasca_personal.ledger import EventConflictError

    submitted = await execute_task._snapshot_task(str(env), "test", None, [str(env.parent / "out.sav")])
    eid = submitted["data"]["snapshot"]["execution_id"]
    await observe(monkeypatch, "completed")
    ledger = get_ledger()
    append = ledger.append

    def concurrent_append(event):
        if event["event_type"] == "result_observation":
            competing = {
                **event,
                "occurred_at": "2026-01-01T00:00:00+00:00",
                "payload": {
                    **event["payload"],
                    "result_files": [
                        {"path": str(env.parent / "out.sav"), "observation": {"status": "present", "size": 123}}
                    ],
                },
            }
            append(competing)
            raise EventConflictError("another observer committed first")
        return append(event)

    monkeypatch.setattr(ledger, "append", concurrent_append)
    monkeypatch.setattr(stage_tools, "get_ledger", lambda: ledger)
    result = await stage_tools.run_status("session", execution_id=eid)
    assert result["data"]["result_files"][0]["observation"] == {"status": "present", "size": 123}
    assert result["data"]["result_observed_at"] == "2026-01-01T00:00:00+00:00"
    assert sum(e["event_type"] == "result_observation" for e in ledger.find(eid)) == 1


def test_artifact_provenance_classifies_without_inferring_task_success():
    common = {
        "terminal": True,
        "trusted_binding": True,
        "execution_id": "execution",
        "task_id": "task",
        "endpoint": "http://fixture",
        "start_time": 1,
        "end_time": 2,
        "observed_at": "2026-11-04T14:00:00+08:00",
    }
    empty = stage_tools._artifact_provenance([], [], **common)
    assert empty["status"] == "disabled"
    assert empty["reason"] == "no_declared_outputs"

    pending = stage_tools._artifact_provenance([{"path": "out.sav"}], [], **{**common, "terminal": False})
    assert pending["status"] == "pending"
    assert pending["queried"] is False

    unbound = stage_tools._artifact_provenance(
        [{"path": "out.sav"}], [{"observation": {"status": "not_checked"}}], **{**common, "trusted_binding": False}
    )
    assert unbound["status"] == "unbound"
    assert unbound["queried"] is False

    present = stage_tools._artifact_provenance(
        [{"path": "out.sav"}], [{"observation": {"status": "present"}}], **common
    )
    assert present["status"] == "ok"
    assert present["supports"] == "success"
    assert present["complete"] is True

    preexisting = stage_tools._artifact_provenance(
        [{"path": "out.sav"}], [{"observation": {"status": "preexisting_unchanged"}}], **common
    )
    assert preexisting["status"] == "incomplete"
    assert preexisting["supports"] == "unknown"
    assert preexisting["complete"] is False

    stale = stage_tools._artifact_provenance(
        [{"path": "out.sav"}],
        [{"observation": {"status": "present"}}],
        **{**common, "stale": True},
    )
    assert stale["status"] == "stale"
    assert stale["target_ref"]["binding_status"] == "stale"


@pytest.mark.asyncio
async def test_bridge_instance_match_binds_and_reaches_succeeded(env, monkeypatch):
    instance = {"instance_id": "a" * 32, "pid": 4242, "started_at": 1.0}
    await use_client(monkeypatch, instance)
    out = env.parent / "done.sav"
    submitted = await execute_task._snapshot_task(str(env), "test", None, [str(out)])
    eid = submitted["data"]["snapshot"]["execution_id"]
    await observe_on(monkeypatch, "completed", instance)
    out.write_bytes(b"new")

    result = await stage_tools.run_status("session", execution_id=eid)
    data = result["data"]

    binding = data["provenance"]["bridge"]["target_ref"]
    assert binding["bridge_epoch_status"] == "verified"
    assert binding["binding_status"] == "bound"
    assert data["task_mapping"]["atomic_with_registry"] is True
    assert data["freshness"] == "registry_observed_same_instance"
    assert data["provenance"]["artifact"]["target_ref"]["binding_status"] == "bound"
    assert data["independent_sources"] == 2
    assert data["state"] == "SUCCEEDED"
    assert "independent_terminal_evidence" in data["reason_codes"]


@pytest.mark.asyncio
async def test_bridge_instance_mismatch_never_binds(env, monkeypatch):
    submitted_instance = {"instance_id": "a" * 32, "pid": 4242, "started_at": 1.0}
    restarted = {"instance_id": "b" * 32, "pid": 9999, "started_at": 2.0}
    await use_client(monkeypatch, submitted_instance)
    out = env.parent / "lost.sav"
    submitted = await execute_task._snapshot_task(str(env), "test", None, [str(out)])
    eid = submitted["data"]["snapshot"]["execution_id"]
    await observe_on(monkeypatch, "completed", restarted)
    out.write_bytes(b"new")

    result = await stage_tools.run_status("session", execution_id=eid)
    data = result["data"]

    binding = data["provenance"]["bridge"]["target_ref"]
    assert binding["bridge_epoch_status"] == "restarted"
    assert binding["binding_status"] == "unbound"
    assert data["task_mapping"]["atomic_with_registry"] is False
    assert data["freshness"] == "registry_observed_epoch_unverified"
    assert data["provenance"]["artifact"]["target_ref"]["binding_status"] == "unbound"
    assert data["independent_sources"] == 0
    assert data["state"] == "UNKNOWN"
    assert "bridge_restarted_between_submit_and_status" in data["reason_codes"]


@pytest.mark.asyncio
async def test_submission_records_the_bridge_instance(env, monkeypatch):
    instance = {"instance_id": "c" * 32, "pid": 4242, "started_at": 1.0}
    await use_client(monkeypatch, instance)

    submitted = await execute_task._snapshot_task(str(env), "test", None, [str(env.parent / "x.sav")])
    eid = submitted["data"]["snapshot"]["execution_id"]
    binding = next(e for e in get_ledger().find(eid) if e["event_type"] == "task_binding")

    assert binding["payload"]["bridge_instance"] == instance


@pytest.mark.asyncio
async def test_old_bridge_without_instance_stays_registry_only(env, monkeypatch):
    submitted = await execute_task._snapshot_task(str(env), "test", None, [str(env.parent / "x.sav")])
    eid = submitted["data"]["snapshot"]["execution_id"]
    await observe(monkeypatch, "completed")

    result = await stage_tools.run_status("session", execution_id=eid)
    data = result["data"]

    assert data["provenance"]["bridge"]["target_ref"]["bridge_epoch_status"] == "unverified"
    assert data["provenance"]["bridge"]["target_ref"]["binding_status"] == "registry_only"
    assert data["task_mapping"]["atomic_with_registry"] is False
    assert data["state"] == "UNKNOWN"
