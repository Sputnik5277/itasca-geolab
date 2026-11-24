"""Offline transparent-audit tests with independent fake clients and MCP tools."""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import tempfile
from copy import deepcopy
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

# Set before audit imports. This names a test-only path without creating it.
os.environ.setdefault("ITASCA_E1_TEST_ROOT", str(Path(tempfile.gettempdir()) / f"e1-audit-import-{uuid4()}"))


class MemoryLedger:
    def __init__(self, fail_phase: str | None = None) -> None:
        self.events: list[dict[str, Any]] = []
        self.fail_phase = fail_phase

    def append(self, event: dict[str, Any]) -> dict[str, Any]:
        if event["event_type"] == self.fail_phase:
            raise OSError(f"fixture {self.fail_phase} storage failure")
        saved = json.loads(json.dumps(event, ensure_ascii=False, allow_nan=False))
        self.events.append(saved)
        return saved


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[Any, MemoryLedger]:
    monkeypatch.setenv("ITASCA_E1_TEST_ROOT", str(tmp_path))
    audit = importlib.import_module("itasca_personal.audit")
    store = MemoryLedger()
    monkeypatch.setattr(audit, "get_ledger", lambda: store)
    monkeypatch.setattr(audit, "_degraded", False)
    monkeypatch.setattr(audit, "_failure_count", 0)
    monkeypatch.setattr(audit, "_sessions", {})
    yield audit, store
    assert audit._call.get() is None


def _client_class() -> type[Any]:
    """Fresh class per test: class-level wrapping never leaks to other tests."""

    class FakeClient:
        def __init__(self) -> None:
            self.url = "fixture://bridge/"
            self.response: Any = {"status": "success", "data": {"output": "fixture output", "result": 7}}
            self.error: BaseException | None = None
            self.fail_before_id = False
            self.calls: list[tuple[str, dict[str, Any]]] = []
            self.transports: list[tuple[dict[str, Any], float]] = []
            self.context_consumes = 0
            self.active = False
            self.wait_for: asyncio.Event | None = None
            self.entered: asyncio.Event | None = None

        async def _send_request(self, message: dict[str, Any], timeout_s: float) -> Any:
            self.transports.append((message, timeout_s))
            if self.fail_before_id and self.error is not None:
                raise self.error
            message["request_id"] = (
                f"actual-{len(self.transports)}-{message.get('task_id', message.get('code', 'query'))}"
            )
            if self.entered is not None:
                self.entered.set()
            if self.wait_for is not None:
                await self.wait_for.wait()
            if self.error is not None:
                raise self.error
            # A compliant kernel echoes the id the transport stamped. Without
            # this the hard contract rejects the response as unverifiable.
            # Mutate in place so object identity is preserved -- the parity
            # tests compare ``actual is response``.
            if isinstance(self.response, dict):
                self.response["request_id"] = message.get("request_id")
            return self.response

        async def execute_code(self, code: str, timeout_ms: int = 10000) -> Any:
            self.calls.append(("execute_code", {"code": code, "timeout_ms": timeout_ms}))
            return await self._send_request(
                {"type": "execute_code", "code": code, "timeout_ms": timeout_ms}, timeout_ms / 1000 + 5
            )

        async def execute_task(self, script_path: str, description: str, task_id: str, source: str = "agent") -> Any:
            self.calls.append(
                (
                    "execute_task",
                    {"script_path": script_path, "description": description, "task_id": task_id, "source": source},
                )
            )
            return await self._send_request(
                {
                    "type": "execute_task",
                    "script_path": script_path,
                    "description": description,
                    "task_id": task_id,
                    "source": source,
                },
                10.0,
            )

        async def list_tasks(self, offset: int, limit: int) -> dict[str, Any]:
            self.calls.append(("list_tasks", {"offset": offset, "limit": limit}))
            return {"status": "success", "data": [{"task_id": "active", "status": "pending"}] if self.active else []}

        async def health(self) -> Any:
            return await self._send_request({"type": "health"}, 3.0)

        async def consume_console_history(self) -> dict[str, Any]:
            self.context_consumes += 1
            return {
                "status": "success",
                "data": {
                    "entries": [
                        {"source": "python", "input": "print('user')", "output": "user", "success": True},
                        {
                            "source": "view",
                            "input": "fixture-plot",
                            "data": {"event": "active", "kind": "plot", "active": True},
                        },
                    ]
                },
            }

    return FakeClient


async def _invoke(client: Any, method: str) -> Any:
    if method == "execute_code":
        return await client.execute_code("print('fixture-secret')", timeout_ms=17000)
    return await client.execute_task("E:/opaque/original.py", "fixture description", "task-1", source="fixture")


@pytest.mark.parametrize("method", ["execute_code", "execute_task"])
async def test_install_is_idempotent_and_original_identity_parameters_preserved(
    harness: tuple[Any, MemoryLedger], method: str
) -> None:
    audit, store = harness
    client_class = _client_class()
    client = client_class()
    audit.bind_session("fixture://bridge", "local-session")
    audit.install_audit(client_class)
    installed = (client_class.execute_code, client_class.execute_task, client_class._send_request)
    audit.install_audit(client_class)
    assert installed == (client_class.execute_code, client_class.execute_task, client_class._send_request)
    result = await _invoke(client, method)
    assert result is client.response
    assert len(client.calls) == len(client.transports) == 1
    expected_timeout = 22.0 if method == "execute_code" else 10.0
    assert client.transports[0][1] == expected_timeout
    assert [event["event_type"] for event in store.events] == [
        "call_intent",
        "transport_entered",
        "transport_returned",
        "call_returned",
    ]
    assert len({event["execution_id"] for event in store.events}) == 1
    assert all(UUID(event["execution_id"]).version == 4 for event in store.events)
    assert all(event["session_id"] == "local-session" for event in store.events)
    assert store.events[1]["payload"]["request_id"] is None
    assert store.events[-1]["payload"]["request_id"] == client.transports[0][0]["request_id"]
    intent = store.events[0]["payload"]
    if method == "execute_code":
        assert intent["timeout_ms"] == 17000 and len(intent["script_sha256"]) == 64
        assert "code" not in intent and "fixture-secret" not in json.dumps(intent)
    else:
        assert intent["script_path"] == "E:/opaque/original.py"
        assert intent["script_sha256"] is None


@pytest.mark.parametrize("method", ["execute_code", "execute_task"])
@pytest.mark.parametrize(
    "error",
    [
        TimeoutError("fixture timeout"),
        RuntimeError("fixture transport"),
        asyncio.CancelledError("fixture cancellation"),
    ],
)
@pytest.mark.parametrize("before_id", [False, True])
async def test_original_exception_identity_cancellation_and_uncertainty_preserved(
    harness: tuple[Any, MemoryLedger], method: str, error: BaseException, before_id: bool
) -> None:
    audit, store = harness
    client_class = _client_class()
    client = client_class()
    client.error, client.fail_before_id = error, before_id
    audit.install_audit(client_class)
    with pytest.raises(type(error)) as caught:
        await _invoke(client, method)
    assert caught.value is error
    assert len(client.calls) == len(client.transports) == 1
    uncertain = next(event for event in store.events if event["event_type"] == "transport_uncertain")
    assert uncertain["payload"]["request_id"] == (None if before_id else client.transports[0][0]["request_id"])
    assert store.events[-1]["event_type"] == (
        "call_cancelled" if isinstance(error, asyncio.CancelledError) else "call_raised"
    )
    assert not any(event["event_type"] == "call_returned" for event in store.events)


@pytest.mark.parametrize("phase", ["call_intent", "transport_entered", "transport_returned", "call_returned"])
async def test_append_failure_does_not_block_or_repeat_execution(
    harness: tuple[Any, MemoryLedger], phase: str, capsys: pytest.CaptureFixture[str]
) -> None:
    audit, store = harness
    store.fail_phase = phase
    client_class = _client_class()
    audit.install_audit(client_class)
    client = client_class()
    assert await _invoke(client, "execute_code") is client.response
    assert len(client.calls) == len(client.transports) == 1
    assert audit.audit_status()["degraded"] is True
    assert "AUDIT_WRITE_FAILED" in capsys.readouterr().err


async def test_failed_audit_and_diagnostic_preserve_original_exception(
    harness: tuple[Any, MemoryLedger], monkeypatch: pytest.MonkeyPatch
) -> None:
    audit, store = harness
    store.fail_phase = "call_raised"

    def broken_diagnostic(record: Any) -> None:
        raise OSError("fixture stderr unavailable")

    monkeypatch.setattr(audit, "diagnostic", broken_diagnostic)
    client_class = _client_class()
    audit.install_audit(client_class)
    client = client_class()
    error = RuntimeError("original")
    client.error = error
    with pytest.raises(RuntimeError) as caught:
        await _invoke(client, "execute_task")
    assert caught.value is error
    assert len(client.calls) == len(client.transports) == 1


@pytest.mark.parametrize("failure", ["serialization", "evidence", "diagnostic"])
async def test_capture_and_replaced_stderr_failures_preserve_original_return(
    harness: tuple[Any, MemoryLedger], monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    audit, store = harness
    client_class = _client_class()
    audit.install_audit(client_class)
    client = client_class()

    def fail(*args: Any, **kwargs: Any) -> Any:
        raise OSError("fixture capture unavailable")

    if failure == "serialization":
        client.response = {"status": "success", "non_json": object()}
    elif failure == "evidence":
        client.response = {"status": "success", "data": "x" * 9000}
        monkeypatch.setattr(audit, "store_evidence", fail)
    else:
        monkeypatch.setattr(audit, "diagnostic", fail)
    assert await _invoke(client, "execute_code") is client.response
    assert len(client.calls) == len(client.transports) == 1
    assert audit.audit_status()["degraded"] is True
    returned = next(event for event in store.events if event["event_type"] == "call_returned")
    if failure != "diagnostic":
        assert returned["payload"]["capture_complete"] is False


async def test_concurrent_contexts_do_not_cross_and_nonexecution_is_not_audited(
    harness: tuple[Any, MemoryLedger],
) -> None:
    audit, store = harness
    client_class = _client_class()
    audit.install_audit(client_class)
    first, second = client_class(), client_class()
    release = asyncio.Event()
    first.entered, second.entered = asyncio.Event(), asyncio.Event()
    first.wait_for = second.wait_for = release
    a = asyncio.create_task(first.execute_task("E:/one.py", "first", "task-first"))
    b = asyncio.create_task(second.execute_task("E:/two.py", "second", "task-second"))
    await first.entered.wait()
    await second.entered.wait()
    release.set()
    assert await a is first.response
    assert await b is second.response
    grouped: dict[str, list[dict[str, Any]]] = {}
    for event in store.events:
        grouped.setdefault(event["execution_id"], []).append(event)
    assert len(grouped) == 2
    assert {tuple({event["payload"]["task_id"] for event in events}) for events in grouped.values()} == {
        ("task-first",),
        ("task-second",),
    }
    before = len(store.events)
    await first.health()
    await first.list_tasks(0, 100)
    await first.consume_console_history()
    assert len(store.events) == before
    assert first.context_consumes == 1 and second.context_consumes == 0


async def test_e_path_is_opaque_without_stat_read_or_hash(
    harness: tuple[Any, MemoryLedger], monkeypatch: pytest.MonkeyPatch
) -> None:
    audit, store = harness

    def forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("opaque script path must not touch disk")

    monkeypatch.setattr(Path, "stat", forbidden)
    monkeypatch.setattr(Path, "lstat", forbidden)
    monkeypatch.setattr(Path, "open", forbidden)
    client_class = _client_class()
    audit.install_audit(client_class)
    client = client_class()
    assert await _invoke(client, "execute_task") is client.response
    assert store.events[0]["payload"]["script_path"] == "E:/opaque/original.py"


async def test_nested_execution_restores_outer_context(harness: tuple[Any, MemoryLedger]) -> None:
    audit, store = harness
    base_class = _client_class()

    class NestedClient(base_class):
        async def execute_code(self, code: str, timeout_ms: int = 10000) -> Any:
            await self.execute_task("E:/nested.py", "nested fixture", "inner-task")
            return await super().execute_code(code, timeout_ms)

    audit.install_audit(NestedClient)
    client = NestedClient()
    assert await _invoke(client, "execute_code") is client.response
    assert len(client.calls) == len(client.transports) == 2
    intents = [event for event in store.events if event["event_type"] == "call_intent"]
    assert len(intents) == 2 and intents[0]["execution_id"] != intents[1]["execution_id"]
    outer, inner = intents[0]["execution_id"], intents[1]["execution_id"]
    returned = {event["execution_id"]: event for event in store.events if event["event_type"] == "call_returned"}
    assert returned[outer]["payload"]["request_id"] == client.transports[1][0]["request_id"]
    assert returned[inner]["payload"]["request_id"] == client.transports[0][0]["request_id"]
    assert returned[outer]["payload"]["task_id"] is None
    assert returned[inner]["payload"]["task_id"] == "inner-task"


async def test_cancelled_audit_append_failure_preserves_cancelled_error(harness: tuple[Any, MemoryLedger]) -> None:
    audit, store = harness
    store.fail_phase = "call_cancelled"
    client_class = _client_class()
    audit.install_audit(client_class)
    client = client_class()
    cancellation = asyncio.CancelledError("fixture original cancellation")
    client.error = cancellation
    with pytest.raises(asyncio.CancelledError) as caught:
        await _invoke(client, "execute_code")
    assert caught.value is cancellation
    assert len(client.calls) == len(client.transports) == 1
    assert audit.audit_status()["degraded"] is True


async def _actual_tool(
    monkeypatch: pytest.MonkeyPatch, client: Any, name: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    from fastmcp import FastMCP

    context = importlib.import_module("itasca_mcp.bridge.context")
    module = importlib.import_module(
        "itasca_mcp.tools.execute_task" if name == "itasca_execute_task" else "itasca_mcp.tools.execute_code"
    )

    async def get_client() -> Any:
        return client

    monkeypatch.setattr(module, "get_bridge_client", get_client)
    monkeypatch.setattr(context, "get_bridge_client", get_client)
    if name == "itasca_execute_task":
        monkeypatch.setattr(module.uuid, "uuid4", lambda: UUID("12345678-1234-4234-8234-123456789abc"))
    mcp = FastMCP("isolated-e1-audit-fixture")
    module.register(mcp)
    result = await mcp.call_tool(name, arguments)
    return result.structured_content


@pytest.mark.parametrize("status", ["success", "timeout", "terminated", "interrupted", "error"])
async def test_actual_code_tool_full_result_context_and_old_truncation_unchanged(
    harness: tuple[Any, MemoryLedger], monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    audit, store = harness
    baseline_class, audited_class = _client_class(), _client_class()
    baseline, audited = baseline_class(), audited_class()
    response = {
        "status": status,
        "message": "fixture",
        "data": {"output": "煤" * 18000, "result": 7},
        "error": {"code": "fixture", "message": "fixture", "details": {"method": "stuck_in_c"}},
    }
    baseline.response, audited.response = deepcopy(response), deepcopy(response)
    expected = await _actual_tool(
        monkeypatch, baseline, "itasca_execute_code", {"code": "print('fixture')", "timeout": 17}
    )
    audit.install_audit(audited_class)
    actual = await _actual_tool(
        monkeypatch, audited, "itasca_execute_code", {"code": "print('fixture')", "timeout": 17}
    )
    assert actual == expected
    assert "_context" in actual and "user_console" in actual["_context"] and "gui" in actual["_context"]
    assert baseline.context_consumes == audited.context_consumes == 1
    assert baseline.calls == audited.calls
    assert len(audited.transports) == 1 and audited.transports[0][1] == 22.0
    assert len([event for event in store.events if event["event_type"] == "call_intent"]) == 1


@pytest.mark.parametrize("status", ["pending", "failed", "timeout"])
async def test_actual_task_tool_result_and_context_unchanged(
    harness: tuple[Any, MemoryLedger], monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    audit, store = harness
    baseline_class, audited_class = _client_class(), _client_class()
    baseline, audited = baseline_class(), audited_class()
    baseline.response = audited.response = {"status": status, "message": "fixture submission"}
    arguments = {"entry_script": "E:/opaque/run.py", "description": "fixture task"}
    expected = await _actual_tool(monkeypatch, baseline, "itasca_execute_task", arguments)
    audit.install_audit(audited_class)
    actual = await _actual_tool(monkeypatch, audited, "itasca_execute_task", arguments)
    assert actual == expected and actual["_context"] == expected["_context"]
    assert baseline.calls == audited.calls
    assert baseline.context_consumes == audited.context_consumes == 1
    assert len(audited.transports) == 1 and audited.transports[0][1] == 10.0
    assert store.events[0]["payload"]["task_id"] == "123456"


@pytest.mark.parametrize(
    "name,arguments",
    [
        ("itasca_execute_code", {"code": "print('blocked')"}),
        ("itasca_execute_task", {"entry_script": "E:/opaque.py", "description": "fixture"}),
    ],
)
async def test_actual_getclient_failure_creates_no_execution_audit(
    harness: tuple[Any, MemoryLedger], monkeypatch: pytest.MonkeyPatch, name: str, arguments: dict[str, Any]
) -> None:
    from fastmcp import FastMCP

    _, store = harness
    context = importlib.import_module("itasca_mcp.bridge.context")
    module = importlib.import_module(
        "itasca_mcp.tools.execute_task" if name == "itasca_execute_task" else "itasca_mcp.tools.execute_code"
    )

    async def unavailable() -> Any:
        raise ConnectionError("fixture unavailable")

    monkeypatch.setattr(module, "get_bridge_client", unavailable)
    monkeypatch.setattr(context, "get_bridge_client", unavailable)
    mcp = FastMCP("isolated-unavailable")
    module.register(mcp)
    result = (await mcp.call_tool(name, arguments)).structured_content
    assert result["ok"] is False and result["error"]["code"] == "bridge_unavailable"
    assert store.events == []


async def test_audit_events_really_commit_in_isolated_ledger(
    harness: tuple[Any, MemoryLedger], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    audit, _ = harness
    ledger = importlib.import_module("itasca_personal.ledger").Ledger(tmp_path)
    monkeypatch.setattr(audit, "get_ledger", lambda: ledger)
    observed: list[dict[str, Any]] = []
    original_append = ledger.append

    def append(event: dict[str, Any]) -> dict[str, Any]:
        saved = original_append(event)
        observed.append(saved)
        return saved

    monkeypatch.setattr(ledger, "append", append)
    client_class = _client_class()
    audit.install_audit(client_class)
    client = client_class()
    assert await _invoke(client, "execute_task") is client.response
    events = ledger.find(observed[0]["execution_id"])
    assert [event["event_type"] for event in events] == [
        "call_intent",
        "transport_entered",
        "transport_returned",
        "call_returned",
    ]
    assert (tmp_path / "e1-ledger.sqlite3").is_file()
