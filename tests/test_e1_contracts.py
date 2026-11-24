"""E1 tools exercised with fake transport and storage injected before import."""

import asyncio
import json
import os
import tempfile
import time
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastmcp import FastMCP

os.environ.setdefault("ITASCA_E1_TEST_ROOT", str(Path(tempfile.gettempdir()) / "itasca-e1-contract-tests"))

from itasca_personal import audit
from itasca_personal import stage_tools as stages
from itasca_personal.ledger import get_ledger


@pytest.fixture(autouse=True)
def isolation(monkeypatch, tmp_path):
    monkeypatch.setenv("ITASCA_E1_TEST_ROOT", str(tmp_path / "ledger"))
    monkeypatch.setenv("ITASCA_MCP_BRIDGE_URL", "http://127.0.0.1:65500")
    stages._sessions.clear()
    monkeypatch.setattr(audit, "_degraded", False)
    monkeypatch.setattr(audit, "_failure_count", 0)


def health():
    return {"status": "success", "version": "0.6.5", "runtime_mode": "mock"}


def listing(*, has_more=False):
    return {
        "status": "success",
        "data": [{"task_id": str(index), "status": "completed"} for index in range(100)] if has_more else [],
        "pagination": {
            "has_more": has_more,
            "displayed_count": 100 if has_more else 0,
            "total_count": 101 if has_more else 0,
        },
    }


async def open_fake(monkeypatch, handler=None):
    calls = []

    async def exchange(self, command, payload):
        calls.append((command, payload))
        if handler:
            value = handler(command, payload)
            if isinstance(value, BaseException):
                raise value
            return value
        return health() if command == "health" else listing()

    monkeypatch.setattr(stages.RegistryReader, "_exchange", exchange)
    result = await stages.session_open()
    return result, calls


@pytest.mark.asyncio
async def test_three_schemas_and_no_registration_io(monkeypatch, tmp_path):
    def forbidden(*args, **kwargs):
        raise AssertionError("registry import must not create ledger")

    monkeypatch.setattr(audit, "get_ledger", forbidden)
    mcp = FastMCP("isolated-e1")
    stages.register(mcp)
    tools = await mcp.list_tools()
    assert {tool.name for tool in tools} == {"itasca_session_open", "itasca_run_status"}
    assert not (tmp_path / "ledger").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid", [{}, {"status": "failed"}, {"status": "success", "version": None, "runtime_mode": "mock"}]
)
async def test_health_protocol_gate_never_creates_session(monkeypatch, invalid):
    result, calls = await open_fake(monkeypatch, lambda command, payload: invalid)
    assert result["ok"] is False and result["session_id"] is None
    assert result["state"] == "NOT_APPLICABLE" and result["error"]["code"] == "protocol_error"
    assert len(calls) == 1 and not stages._sessions


@pytest.mark.asyncio
async def test_valid_health_registry_failure_is_degraded_success(monkeypatch):
    result, calls = await open_fake(
        monkeypatch, lambda command, payload: health() if command == "health" else TimeoutError()
    )
    assert result["ok"] is True and result["session_id"]
    assert result["data"]["registry_query_ok"] is False
    assert result["data"]["engine_ready"] is None
    assert result["data"]["software"] is None
    assert result["data"]["main_thread_executable"] == "unverified"
    assert len(calls) == 3


@pytest.mark.asyncio
async def test_handle_reentry_and_failed_reconnect_do_not_prove_epoch(monkeypatch):
    opened, _ = await open_fake(monkeypatch)
    reopened = await stages.session_open()
    assert opened["session_id"] == reopened["session_id"]
    assert reopened["data"]["bridge_epoch"] == "unverified"
    failed, _ = await open_fake(monkeypatch, lambda command, payload: httpx.ConnectError("offline"))
    assert failed["session_id"] is None and failed["ok"] is False
    assert len(stages._sessions) == 1  # local handle is not a bridge identity claim
    stages._sessions.clear()  # equivalent local-observer restart, not a bridge probe
    fresh, _ = await open_fake(monkeypatch)
    assert fresh["session_id"] != opened["session_id"]


@pytest.mark.asyncio
async def test_partial_list_does_not_claim_global_idle(monkeypatch):
    result, _ = await open_fake(
        monkeypatch, lambda command, payload: health() if command == "health" else listing(has_more=True)
    )
    active = result["data"]["active_task_observation"]
    assert active["complete"] is False and active["atomic_execution_gate"] is False
    assert any(warning["code"] == "task_list_incomplete" for warning in result["warnings"])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raw,end,expected",
    [
        ("failed", 10, "FAILED"),
        ("failed", None, "UNKNOWN"),
        ("completed", 10, "UNKNOWN"),
        ("not_found", None, "UNKNOWN"),
        ("future_state", None, "UNKNOWN"),
        ("running", None, "RUNNING"),
        ("interrupted", 10, "INTERRUPTED"),
        ("interrupted", None, "UNKNOWN"),
    ],
)
async def test_registry_observation_is_not_query_failure(monkeypatch, raw, end, expected):
    opened, _ = await open_fake(monkeypatch)
    calls = []

    async def exchange(self, command, payload):
        calls.append((command, payload))
        return {"status": raw, "data": {"end_time": end, "output": "partial", "start_time": 1}}

    monkeypatch.setattr(stages.RegistryReader, "_exchange", exchange)
    result = await stages.run_status(opened["session_id"], task_id="abc123", skip_newest=5, limit=3)
    assert result["ok"] is True and result["state"] == expected and "error" not in result
    assert set(result["data"]["provenance"]) == {"bridge", "artifact"}
    assert calls == [("check_task_status", {"task_id": "abc123", "skip_newest": 5, "limit": 3})]
    assert result["logs"]["complete"] is False


@pytest.mark.asyncio
async def test_deadline_is_overall_and_cancels_exchange(monkeypatch):
    cancelled = asyncio.Event()

    async def blocked(self, command, payload):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    monkeypatch.setattr(stages.RegistryReader, "_exchange", blocked)
    monkeypatch.setattr(stages, "READ_DEADLINE", 0.02)
    started = time.monotonic()
    with pytest.raises(stages.ReadFailureError) as failure:
        await stages.RegistryReader("configured-only").read("check_task_status", {}, retry=False)
    assert failure.value.code == "registry_timeout"
    assert cancelled.is_set() and time.monotonic() - started < 0.5
    assert len(failure.value.metadata["attempts"]) == 1


@pytest.mark.asyncio
async def test_caller_cancel_propagates_without_retry(monkeypatch):
    entered = asyncio.Event()
    count = 0

    async def blocked(self, command, payload):
        nonlocal count
        count += 1
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(stages.RegistryReader, "_exchange", blocked)
    task = asyncio.create_task(stages.RegistryReader("configured-only").read("list_tasks", {}))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert count == 1


@pytest.mark.asyncio
async def test_protocol_errors_are_not_retried(monkeypatch):
    count = 0

    async def broken(self, command, payload):
        nonlocal count
        count += 1
        return {"status": "success", "data": "bad-list"}

    monkeypatch.setattr(stages.RegistryReader, "_exchange", broken)
    with pytest.raises(stages.ReadFailureError) as failure:
        await stages.RegistryReader("configured-only").read("list_tasks", {})
    assert failure.value.code == "protocol_error" and count == 1


def append_history(execution_id, *, endpoint="http://127.0.0.1:65500", kind="call_returned", payload=None):
    return get_ledger().append(
        {
            "event_id": str(uuid4()),
            "execution_id": execution_id,
            "process_instance_id": str(uuid4()),
            "session_id": None,
            "endpoint_key": endpoint,
            "event_type": kind,
            "occurred_at": "2026-11-01T01:02:03+08:00",
            "payload": payload or {"task_id": "abc123", "raw_status": "running"},
        }
    )


@pytest.mark.asyncio
async def test_history_only_never_becomes_current_running_or_new_time(monkeypatch):
    opened, _ = await open_fake(monkeypatch)
    execution_id = str(uuid4())
    event = append_history(execution_id)

    async def offline(self, command, payload):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(stages.RegistryReader, "_exchange", offline)
    result = await stages.run_status(opened["session_id"], execution_id=execution_id)
    assert result["ok"] is True and result["state"] == "UNKNOWN"
    assert result["data"]["observed_task_state"] == "running"
    assert result["data"]["history_observed_at"] == event["occurred_at"]
    assert result["data"]["freshness"] == "unverified"
    again = await stages.run_status(opened["session_id"], execution_id=execution_id)
    assert again["data"]["history_observed_at"] == event["occurred_at"]


@pytest.mark.asyncio
async def test_cross_endpoint_collision_and_invalid_selector(monkeypatch):
    opened, calls = await open_fake(monkeypatch)
    foreign = str(uuid4())
    append_history(foreign, endpoint="http://other.invalid")
    result = await stages.run_status(opened["session_id"], execution_id=foreign)
    assert result["error"]["code"] == "execution_endpoint_mismatch" and len(calls) == 2
    assert (await stages.run_status(opened["session_id"]))["ok"] is False
    assert (await stages.run_status("missing", task_id="abc123"))["ok"] is False
    assert (await stages.run_status(opened["session_id"], task_id="abc123", execution_id=foreign))["ok"] is False


@pytest.mark.asyncio
async def test_task_id_collision_retains_conflict(monkeypatch):
    opened, _ = await open_fake(monkeypatch)
    append_history(str(uuid4()))
    append_history(str(uuid4()))

    async def exchange(self, command, payload):
        return {"status": "completed", "data": {"end_time": 10}}

    monkeypatch.setattr(stages.RegistryReader, "_exchange", exchange)
    result = await stages.run_status(opened["session_id"], task_id="abc123")
    assert result["state"] == "UNKNOWN"
    assert result["data"]["provenance"]["bridge"]["target_ref"]["binding_status"] == "conflict"


@pytest.mark.asyncio
async def test_actual_registered_tool_returns_v2(monkeypatch):
    await open_fake(monkeypatch)
    mcp = FastMCP("tool-boundary")
    stages.register(mcp)
    called = await mcp.call_tool("itasca_session_open", {})
    result = json.loads(called.content[0].text)
    assert result["schema_version"] == "2.0" and result["state"] == "NOT_APPLICABLE"


@pytest.mark.asyncio
async def test_actual_httpx_adapter_uses_only_health_and_registry(monkeypatch):
    requests = []
    real_client = httpx.AsyncClient

    def handler(request):
        requests.append(request)
        if request.url.path == "/health":
            return httpx.Response(200, json=health())
        if request.url.path == "/list_tasks":
            return httpx.Response(200, json=listing())
        if request.url.path == "/check_task_status":
            return httpx.Response(
                200, json={"status": "completed", "data": {"end_time": 10}, "opaque_extra": "preserve me"}
            )
        raise AssertionError("unexpected engine endpoint: " + request.url.path)

    def factory(**kwargs):
        return real_client(**kwargs, transport=httpx.MockTransport(handler))

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    opened = await stages.session_open()
    result = await stages.run_status(opened["session_id"], task_id="abc123")
    assert result["state"] == "UNKNOWN"
    assert result["data"]["raw_registry_response"]["opaque_extra"] == "preserve me"
    assert [request.url.path for request in requests] == ["/health", "/list_tasks", "/check_task_status"]
    assert all(request.url.port == 65500 for request in requests)


@pytest.mark.asyncio
async def test_registry_one_timeout_then_success(monkeypatch):
    count = 0

    async def exchange(self, command, payload):
        nonlocal count
        count += 1
        if count == 1:
            raise TimeoutError()
        return {"status": "running", "data": {}}

    monkeypatch.setattr(stages.RegistryReader, "_exchange", exchange)
    response, observation = await stages.RegistryReader("configured-only").read("check_task_status", {})
    assert response["status"] == "running" and count == 2
    assert [attempt["status"] for attempt in observation["attempts"]] == ["registry_timeout", "ok"]
    assert observation["attempts"][0]["observation_id"] != observation["attempts"][1]["observation_id"]


@pytest.mark.asyncio
async def test_wrong_task_identity_is_conflict(monkeypatch):
    opened, _ = await open_fake(monkeypatch)

    async def exchange(self, command, payload):
        return {"status": "failed", "data": {"task_id": "another", "end_time": 10}}

    monkeypatch.setattr(stages.RegistryReader, "_exchange", exchange)
    result = await stages.run_status(opened["session_id"], task_id="abc123")
    assert result["state"] == "UNKNOWN" and result["data"]["failure_observed"] is True
    assert result["data"]["provenance"]["bridge"]["target_ref"]["observed_task_id"] == "another"


@pytest.mark.asyncio
async def test_remote_protocol_error_is_not_retried(monkeypatch):
    count = 0

    async def exchange(self, command, payload):
        nonlocal count
        count += 1
        raise httpx.RemoteProtocolError("bad protocol")

    monkeypatch.setattr(stages.RegistryReader, "_exchange", exchange)
    with pytest.raises(stages.ReadFailureError) as failure:
        await stages.RegistryReader("configured-only").read("check_task_status", {})
    assert failure.value.code == "protocol_error" and count == 1


@pytest.mark.asyncio
async def test_incomplete_intent_recovers_unknown_without_execution(monkeypatch):
    opened, calls = await open_fake(monkeypatch)
    execution_id = str(uuid4())
    intent = append_history(execution_id, kind="call_intent", payload={"method": "execute_code"})
    result = await stages.run_status(opened["session_id"], execution_id=execution_id)
    assert result["ok"] is True and result["state"] == "UNKNOWN"
    assert result["data"]["history_observed_at"] == intent["occurred_at"]
    assert len(calls) == 2
    records = get_ledger().find(execution_id)
    recovery = [event for event in records if event["event_type"] == "recovery_observation"]
    assert len(recovery) == 1 and recovery[0]["payload"]["outcome"] == "unknown"
    await stages.run_status(opened["session_id"], execution_id=execution_id)
    assert (
        len([event for event in get_ledger().find(execution_id) if event["event_type"] == "recovery_observation"]) == 1
    )


@pytest.mark.asyncio
async def test_submission_after_idle_snapshot_stays_registry_only(monkeypatch):
    opened, calls = await open_fake(monkeypatch)
    assert opened["data"]["active_task_observation"]["complete"] is True

    async def newly_running(self, command, payload):
        calls.append((command, payload))
        assert command == "check_task_status"
        return {"status": "running", "data": {"task_id": "abc123"}}

    monkeypatch.setattr(stages.RegistryReader, "_exchange", newly_running)
    result = await stages.run_status(opened["session_id"], task_id="abc123")
    assert result["state"] == "RUNNING"
    assert [command for command, payload in calls] == ["health", "list_tasks", "check_task_status"]


@pytest.mark.asyncio
@pytest.mark.parametrize("selector", ["execution_id", "task_id"])
@pytest.mark.parametrize("raw", ["running", "failed"])
async def test_r1_f1_overlapping_short_id_is_ambiguous_for_both_selectors(monkeypatch, selector, raw):
    opened, _ = await open_fake(monkeypatch)
    selected, other = str(uuid4()), str(uuid4())
    for identity in (selected, other):
        append_history(identity, kind="call_intent", payload={"task_id": "abc123", "script_path": "D:/fixture/run.py"})
        append_history(identity, payload={"task_id": "abc123", "raw_status": "pending"})
    from datetime import datetime

    start = datetime.fromisoformat("2026-11-01T01:02:03+08:00").timestamp()

    async def exchange(self, command, payload):
        return {
            "status": raw,
            "data": {
                "task_id": "abc123",
                "script_path": "D:/fixture/run.py",
                "start_time": start,
                "end_time": start + 10 if raw == "failed" else None,
            },
        }

    monkeypatch.setattr(stages.RegistryReader, "_exchange", exchange)
    result = await stages.run_status(
        opened["session_id"], **{selector: selected if selector == "execution_id" else "abc123"}
    )
    assert result["state"] == "UNKNOWN"
    assert result["data"]["provenance"]["bridge"]["target_ref"]["binding_status"] == "conflict"
    assert result["data"]["failure_observed"] is (raw == "failed")
    assert result["data"]["task_mapping"]["execution_ids"] == sorted((selected, other))
    assert result["execution_id"] == (selected if selector == "execution_id" else None)


@pytest.mark.asyncio
@pytest.mark.parametrize("selector", ["execution_id", "task_id"])
async def test_r1_f1_other_endpoint_is_not_a_local_collision(monkeypatch, selector):
    opened, _ = await open_fake(monkeypatch)
    selected = str(uuid4())
    append_history(selected)
    append_history(str(uuid4()), endpoint="http://other.invalid")

    async def exchange(self, command, payload):
        return {"status": "running", "data": {"task_id": "abc123"}}

    monkeypatch.setattr(stages.RegistryReader, "_exchange", exchange)
    result = await stages.run_status(
        opened["session_id"], **{selector: selected if selector == "execution_id" else "abc123"}
    )
    assert result["state"] == "RUNNING"
    assert result["data"]["task_mapping"]["execution_ids"] == [selected]


@pytest.mark.asyncio
@pytest.mark.parametrize("selector", ["execution_id", "task_id"])
async def test_r1_f1_mapping_read_failure_does_not_claim_unique_target(monkeypatch, selector):
    opened, _ = await open_fake(monkeypatch)
    selected = str(uuid4())
    append_history(selected)
    actual_store = get_ledger()

    class MappingUnavailable:
        def find(self, identity):
            return actual_store.find(identity)

        def find_task(self, endpoint, identity):
            raise OSError("fixture mapping unavailable")

    async def exchange(self, command, payload):
        return {"status": "failed", "data": {"task_id": "abc123", "start_time": 2, "end_time": 3}}

    monkeypatch.setattr(stages, "get_ledger", lambda: MappingUnavailable())
    monkeypatch.setattr(stages.RegistryReader, "_exchange", exchange)
    result = await stages.run_status(
        opened["session_id"], **{selector: selected if selector == "execution_id" else "abc123"}
    )
    assert result["ok"] is True and result["state"] == "UNKNOWN"
    assert result["data"]["failure_observed"] is True
    assert result["data"]["task_mapping"]["status"] == "unavailable"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad",
    [
        {"data": [], "pagination": "bad"},
        {"data": ["bad-row"], "pagination": {"total_count": 1, "displayed_count": 1, "has_more": False}},
        {"data": [{"task_id": "x"}], "pagination": None},
        {"data": [{"status": "completed"}], "pagination": None},
        {"data": [], "pagination": {"has_more": "false"}},
        {"data": [], "pagination": {"total_count": -1}},
        {"data": [], "pagination": {"displayed_count": True}},
        {"data": [], "pagination": {"offset": -1}},
        {"data": [], "pagination": {"total_count": 0, "displayed_count": 1, "has_more": False}},
    ],
)
async def test_r1_f2_registered_session_preserves_health_on_malformed_registry(monkeypatch, bad):
    raw_response = {"status": "success", **bad}
    calls = []

    async def exchange(self, command, payload):
        calls.append(command)
        return health() if command == "health" else raw_response

    monkeypatch.setattr(stages.RegistryReader, "_exchange", exchange)
    mcp = FastMCP("r1-protocol")
    stages.register(mcp)
    result = json.loads((await mcp.call_tool("itasca_session_open", {})).content[0].text)
    assert result["ok"] is True and result["session_id"]
    assert result["data"]["transport_alive"] is True and result["data"]["registry_query_ok"] is False
    assert result["data"]["raw_health_response"] == health()
    assert result["data"]["raw_registry_response"] == raw_response
    assert result["data"]["active_task_observation"]["complete"] is False
    assert any(warning["code"] == "protocol_error" for warning in result["warnings"])
    assert calls == ["health", "list_tasks"]


@pytest.mark.asyncio
@pytest.mark.parametrize("selector", ["execution_id", "task_id"])
@pytest.mark.parametrize("raw", ["failed", "interrupted"])
async def test_r1_f3_selector_integration_retains_invalid_bridge_times(monkeypatch, selector, raw):
    opened, _ = await open_fake(monkeypatch)
    identity = str(uuid4())
    append_history(identity)

    async def exchange(self, command, payload):
        return {"status": raw, "data": {"task_id": "abc123", "start_time": 200, "end_time": 100}}

    monkeypatch.setattr(stages.RegistryReader, "_exchange", exchange)
    result = await stages.run_status(
        opened["session_id"], **{selector: identity if selector == "execution_id" else "abc123"}
    )
    assert result["state"] == "UNKNOWN"
    bridge = result["data"]["provenance"]["bridge"]
    assert bridge["start_time"] == 200 and bridge["end_time"] == 100
    assert result["data"]["failure_observed"] is (raw == "failed")


@pytest.mark.asyncio
async def test_r1_f3_bridge_times_do_not_compare_with_local_audit_clock(monkeypatch):
    opened, _ = await open_fake(monkeypatch)
    identity = str(uuid4())
    append_history(identity, kind="call_intent", payload={"task_id": "abc123", "script_path": "D:/fixture/run.py"})
    append_history(identity)

    async def exchange(self, command, payload):
        return {
            "status": "failed",
            "data": {"task_id": "abc123", "script_path": "D:/fixture/run.py", "start_time": 100, "end_time": 200},
        }

    monkeypatch.setattr(stages.RegistryReader, "_exchange", exchange)
    result = await stages.run_status(opened["session_id"], execution_id=identity)
    assert result["state"] == "FAILED" and result["data"]["failure_observed"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("selector", ["execution_id", "task_id"])
async def test_r1_f1_mapping_created_during_registry_call_is_not_missed(monkeypatch, selector):
    opened, _ = await open_fake(monkeypatch)
    selected, other = str(uuid4()), str(uuid4())
    append_history(selected)

    async def exchange(self, command, payload):
        append_history(other)
        return {"status": "running", "data": {"task_id": "abc123"}}

    monkeypatch.setattr(stages.RegistryReader, "_exchange", exchange)
    result = await stages.run_status(
        opened["session_id"], **{selector: selected if selector == "execution_id" else "abc123"}
    )
    assert result["state"] == "UNKNOWN"
    assert result["data"]["task_mapping"]["execution_ids"] == sorted((selected, other))
    assert result["data"]["task_mapping"]["atomic_with_registry"] is False


@pytest.mark.asyncio
async def test_r1_f1_ambiguous_history_does_not_choose_latest_execution(monkeypatch):
    opened, _ = await open_fake(monkeypatch)
    append_history(str(uuid4()), payload={"task_id": "abc123", "raw_status": "failed"})
    append_history(str(uuid4()), payload={"task_id": "abc123", "raw_status": "running"})

    async def offline(self, command, payload):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(stages.RegistryReader, "_exchange", offline)
    result = await stages.run_status(opened["session_id"], task_id="abc123")
    assert result["ok"] is True and result["state"] == "UNKNOWN"
    assert result["data"]["observed_task_state"] is None
    assert result["data"]["history_observed_at"] is None
    assert result["data"]["historical_failure_observed"] is True


@pytest.mark.asyncio
async def test_r1_f1_post_observation_mapping_failure_keeps_target_unverified(monkeypatch):
    opened, _ = await open_fake(monkeypatch)
    identity = str(uuid4())
    append_history(identity)
    actual_store = get_ledger()

    class MappingUnavailableAfterRegistry:
        count = 0

        def find(self, execution_id):
            return actual_store.find(execution_id)

        def find_task(self, endpoint, task_id):
            self.count += 1
            if self.count == 2:
                raise OSError("post observation unavailable")
            return actual_store.find_task(endpoint, task_id)

    store = MappingUnavailableAfterRegistry()

    async def exchange(self, command, payload):
        return {"status": "running", "data": {"task_id": "abc123"}}

    monkeypatch.setattr(stages, "get_ledger", lambda: store)
    monkeypatch.setattr(stages.RegistryReader, "_exchange", exchange)
    result = await stages.run_status(opened["session_id"], execution_id=identity)
    assert result["state"] == "UNKNOWN" and store.count == 2
    assert result["data"]["task_mapping"]["status"] == "unavailable"
    assert result["data"]["observed_task_state"] == "running"
