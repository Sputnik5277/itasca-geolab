"""Offline snapshot invariants; no engine or production bridge required."""

import asyncio
from uuid import uuid4
import base64
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from itasca_personal import snapshot_task as execute_task
from itasca_personal import audit, snapshot


@pytest.fixture
def fixture(monkeypatch, tmp_path):
    monkeypatch.setenv("ITASCA_E1_TEST_ROOT", str(tmp_path / "ledger"))
    import itasca_mcp.config as config

    monkeypatch.setattr(config, "get_bridge_config", lambda: SimpleNamespace(url="http://fixture"))
    source = tmp_path / "input.py"
    source.write_bytes(b"\xff\x00\r\nhello\n")
    return source


def test_round_trip_and_distinct_evidence(fixture):
    refs = []
    first = snapshot.prepare(str(fixture), None, "manifest-a", refs)
    captured = json.loads(Path(refs[0]["path"]).read_text(encoding="utf-8"))
    content = base64.b64decode(captured["content_base64"])
    assert content == fixture.read_bytes()
    assert captured["sha256"] == hashlib.sha256(content).hexdigest()
    assert captured["byte_length"] == len(content)
    old = Path(refs[0]["path"]).read_bytes()
    fixture.write_bytes(b"changed")
    other = []
    second = snapshot.prepare(str(fixture), None, "manifest-b", other)
    assert first["evidence_id"] != second["evidence_id"]
    assert refs[0]["evidence_id"] != other[0]["evidence_id"]
    assert Path(refs[0]["path"]).read_bytes() == old
    manifest = json.loads(Path(first["path"]).read_text(encoding="utf-8"))
    assert manifest["inputs"] == refs


@pytest.mark.parametrize(
    "value",
    [
        "E:/BaiduSyncdisk/a.py",
        "E:/a.py",
        "D:/x/../a",
        "//server/share/a",
        "D:/x/a:stream",
        "C:/Users/win/.ssh/key",
        "D:/CodexSidecars/itasca-mcp/local-overlay/knowledge/unified_search_index.json",
        "D:/CodexSidecars/itasca-mcp/local-overlay/history/a",
        "D:/CodexSidecars/itasca-mcp/local-overlay/docs/source-relations/P1-B/catalog.json",
        "D:/CodexSidecars/itasca-mcp/own-library/05-docs/catalog/fixture.json",
    ],
)
def test_lexical_rejection_precedes_probe(monkeypatch, value):
    monkeypatch.setattr(Path, "lstat", lambda self: pytest.fail("unexpected probe"))
    monkeypatch.setattr(Path, "open", lambda *args, **kwargs: pytest.fail("unexpected read"))
    with pytest.raises(ValueError):
        snapshot.prepare(value, None, "id", [])


def test_bounded_growth(fixture, monkeypatch):
    monkeypatch.setattr(snapshot, "MAX_FILE", 4)
    monkeypatch.setattr(snapshot, "_check_file", lambda path: 1)
    with pytest.raises(ValueError, match="grew"):
        snapshot.prepare(str(fixture), None, "id", [])


def test_declared_project_script_allowed(fixture):
    source = Path(snapshot.__file__)
    refs = []
    snapshot.prepare(str(source), None, "id", refs)
    captured = json.loads(Path(refs[0]["path"]).read_text(encoding="utf-8"))
    assert base64.b64decode(captured["content_base64"]) == source.read_bytes()


def test_declared_model_config_allowed(fixture):
    project = fixture.parent / "project"
    project.mkdir()
    source = project / "config.json"
    content = b'{"model": "example"}\r\n'
    source.write_bytes(content)
    refs = []
    snapshot.prepare(str(source), None, "id", refs)
    captured = json.loads(Path(refs[0]["path"]).read_text(encoding="utf-8"))
    assert base64.b64decode(captured["content_base64"]) == content


def test_declared_e_drive_root_allowed():
    path = snapshot._lexical_path("E:/ItascaTests/pfc3d_events/case/work/run_events.py")
    assert str(path) == r"E:\ItascaTests\pfc3d_events\case\work\run_events.py"


@pytest.mark.parametrize("value", ["E:/ItascaTestsOther/a.py", "E:/ItascaTests/../BaiduSyncdisk/a.py"])
def test_declared_e_drive_prefix_rejected(value):
    with pytest.raises(ValueError):
        snapshot._lexical_path(value)


def test_limits_before_read(fixture, monkeypatch):
    monkeypatch.setattr(Path, "open", lambda *args, **kwargs: pytest.fail("input was read"))
    with pytest.raises(ValueError, match="16"):
        snapshot.prepare(str(fixture), [str(fixture)] * 16, "id", [])
    monkeypatch.setattr(snapshot, "_check_file", lambda path: snapshot.MAX_FILE + 1)
    with pytest.raises(ValueError, match="limits"):
        snapshot.prepare(str(fixture), None, "id", [])


def test_reparse_parent_rejected(fixture, monkeypatch):
    original = Path.lstat

    def fake_lstat(path):
        info = original(path)
        if path == fixture.parent:
            return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=0x400)
        return info

    monkeypatch.setattr(Path, "lstat", fake_lstat)
    with pytest.raises(ValueError, match="reparse"):
        snapshot.prepare(str(fixture), None, "id", [])


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["false", "exception"])
async def test_prepare_failure_never_calls_bridge(fixture, monkeypatch, failure):
    async def forbidden():
        pytest.fail("bridge was called")

    monkeypatch.setattr(execute_task, "get_bridge_client", forbidden)

    def write(*args):
        if failure == "exception":
            raise OSError("fixture")
        return False

    monkeypatch.setattr(audit, "write_event", write)
    result = await execute_task._snapshot_task(str(fixture), "fixture", None)
    assert result["error"]["code"] == "snapshot_prepare_failed"
    details = result["error"]["details"]
    assert details["manifest_ref"] and len(details["artifacts"]) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["connect", "unknown", "reject", "malformed", "pending", "binding_failure"])
async def test_submission_outcomes(fixture, monkeypatch, mode):
    calls = []
    events = []

    class Client:
        async def execute_task(self, **kwargs):
            calls.append(kwargs)
            if mode == "unknown":
                raise TimeoutError("uncertain")
            if mode == "malformed":
                return None
            # A compliant kernel echoes the id this request generated; the
            # contract rejects a response that cannot be tied to its dispatch.
            # The audited transport stamps that id onto the outgoing payload,
            # and the contextvar carries the same value, so the fake reads it
            # from there rather than inventing one.
            return {
                "status": "rejected" if mode == "reject" else "pending",
                "request_id": kwargs.get("request_id"),
            }

    async def get_client():
        if mode == "connect":
            raise OSError("connect failed")
        return Client()

    def write(ctx, event, payload):
        events.append((ctx.copy(), event, payload.copy()))
        return not (event == "task_binding" and mode == "binding_failure")

    monkeypatch.setattr(execute_task, "get_bridge_client", get_client)
    monkeypatch.setattr(audit, "write_event", write)
    result = await execute_task._snapshot_task(str(fixture), "fixture", None)
    detail = result["data"] if result["ok"] else result["error"]["details"]
    association = detail["snapshot"]
    assert (
        association["submission_outcome"]
        == {
            "connect": "not_submitted",
            "unknown": "unknown",
            "reject": "unknown",
            "malformed": "unknown",
            "pending": "pending",
            "binding_failure": "pending",
        }[mode]
    )
    # This fake client deliberately lacks the installed E1 wrapper.
    assert association["evidence_degraded"] == (mode != "connect")
    assert bool(association["task_id"]) == (mode != "connect")
    assert len(calls) == (0 if mode == "connect" else 1)
    assert events[0][0]["execution_id"] == events[-1][0]["execution_id"] == association["execution_id"]
    assert snapshot.snapshot_context.get() is None


@pytest.mark.asyncio
async def test_audit_context_concurrency_and_cancel(fixture, monkeypatch):
    events = []
    gate = asyncio.Event()
    entered = asyncio.Event()

    class Client:
        url = "http://fixture"

        async def execute_task(self, **kwargs):
            entered.set()
            await gate.wait()
            # Echo the id this request generated, as a compliant kernel does.
            return {"status": "pending", "request_id": kwargs.get("request_id")}

    client = Client()
    client.execute_task = audit._execution_wrapper(Client.execute_task, "execute_task").__get__(client)

    async def get_client():
        return client

    def write(ctx, event, payload):
        events.append((ctx.copy(), event, payload.copy()))
        return True

    monkeypatch.setattr(execute_task, "get_bridge_client", get_client)
    monkeypatch.setattr(audit, "write_event", write)
    one = asyncio.create_task(execute_task._snapshot_task(str(fixture), "one", None))
    two = asyncio.create_task(execute_task._snapshot_task(str(fixture), "two", None))
    await entered.wait()
    await asyncio.sleep(0)
    one.cancel()
    with pytest.raises(asyncio.CancelledError):
        await one
    gate.set()
    result = await two
    intents = [(ctx, payload) for ctx, event, payload in events if event == "call_intent"]
    manifests = [(ctx, payload) for ctx, event, payload in events if event == "snapshot_manifest"]
    assert len(intents) == len(manifests) == 2
    assert {(c["execution_id"], p["manifest_id"]) for c, p in intents} == {
        (c["execution_id"], p["manifest_id"]) for c, p in manifests
    }
    assert result["data"]["snapshot"]["execution_id"] in {c["execution_id"] for c, _ in intents}
    assert result["data"]["snapshot"]["evidence_degraded"] is False
    assert snapshot.snapshot_context.get() is None


@pytest.mark.asyncio
async def test_registered_schema_and_default_path(fixture, monkeypatch):
    from fastmcp import FastMCP
    mcp = FastMCP("isolated-snapshot-test")
    execute_task.register(mcp)

    tools = await mcp.list_tools()
    task = next(tool for tool in tools if tool.name == "itasca_execute_task")
    schema = task.parameters
    assert set(schema["properties"]) == {
        "entry_script",
        "description",
        "snapshot_enabled",
        "dependencies",
        "output_files",
    }
    assert set(schema["required"]) == {"entry_script", "description"}

    async def get_client():
        return SimpleNamespace(execute_task=send)

    async def send(**kwargs):
        assert set(kwargs) == {"script_path", "description", "task_id"}
        return {"status": "pending"}

    async def no_context():
        return None

    monkeypatch.setattr(execute_task, "get_bridge_client", get_client)
    monkeypatch.setattr("itasca_mcp.bridge.context.fetch_bridge_context", no_context)
    monkeypatch.setattr(snapshot, "prepare", lambda *args: pytest.fail("default captured input"))
    result = await mcp.call_tool("itasca_execute_task", {"entry_script": "E:/opaque.py", "description": "fixture"})
    assert result.structured_content["ok"] is True


@pytest.mark.asyncio
async def test_registered_preparation_failure_never_gets_client(fixture, monkeypatch):
    from fastmcp import FastMCP
    mcp = FastMCP("isolated-snapshot-test")
    execute_task.register(mcp)

    async def forbidden():
        pytest.fail("client accessed")

    monkeypatch.setattr(execute_task, "get_bridge_client", forbidden)
    monkeypatch.setattr("itasca_mcp.bridge.context.get_bridge_client", forbidden)
    monkeypatch.setattr(audit, "write_event", lambda *args: False)
    result = await mcp.call_tool(
        "itasca_execute_task", {"entry_script": str(fixture), "description": "fixture", "snapshot_enabled": True}
    )
    assert result.structured_content["error"]["code"] == "snapshot_prepare_failed"


@pytest.mark.asyncio
async def test_positional_enabled_failure_never_gets_client(fixture, monkeypatch):
    async def forbidden():
        pytest.fail("client accessed")

    async def call(entry, description, snapshot_enabled=False, dependencies=None):
        return await execute_task._snapshot_task(entry, description, dependencies)

    monkeypatch.setattr(execute_task, "get_bridge_client", forbidden)
    monkeypatch.setattr("itasca_mcp.bridge.context.get_bridge_client", forbidden)
    monkeypatch.setattr(audit, "write_event", lambda *args: False)
    result = await execute_task._task_context(call)(str(fixture), "fixture", True)
    assert result["error"]["code"] == "snapshot_prepare_failed"


@pytest.mark.asyncio
async def test_audit_write_failure_degrades_success(fixture, monkeypatch):
    class Client:
        url = "http://fixture"

        async def execute_task(self, **kwargs):
            # Echo the id this request generated, as a compliant kernel does.
            return {"status": "pending", "request_id": kwargs.get("request_id")}

    client = Client()
    client.execute_task = audit._execution_wrapper(Client.execute_task, "execute_task").__get__(client)

    async def get_client():
        return client

    real_write = audit.write_event

    class Ledger:
        def append(self, event):
            if event["event_type"] == "call_intent":
                raise OSError("fixture audit failure")

    monkeypatch.setattr(audit, "get_ledger", lambda: Ledger())
    monkeypatch.setattr(execute_task, "get_bridge_client", get_client)
    monkeypatch.setattr(audit, "write_event", real_write)
    result = await execute_task._snapshot_task(str(fixture), "fixture", None)
    assert result["ok"] and result["data"]["snapshot"]["evidence_degraded"]


@pytest.mark.asyncio
async def test_actual_client_request_body_unchanged(fixture, monkeypatch):
    from itasca_mcp.bridge.client import ItascaBridgeClient

    calls = []

    class Client:
        url = "http://fixture"

        async def _send_request(self, message, timeout_s):
            # A compliant client stamps the request id before the transport is
            # entered -- exactly as ItascaBridgeClient._send_request does. A fake
            # that reads the id without stamping it would be testing a protocol
            # no real client implements.
            message["request_id"] = message.get("request_id") or str(uuid4())
            calls.append((message, {"timeout_s": timeout_s}))
            # A compliant kernel echoes the id the audited transport stamped.
            return {"status": "pending", "request_id": message.get("request_id")}

        async def _request(self, payload, operation_name="execute_task", timeout_s=10.0):
            # The real client's ``execute_task`` delegates to ``_request``, which
            # stamps the protocol id and calls ``_send_request``. A double that
            # stops at ``_send_request`` breaks that chain.
            return await self._send_request(payload, timeout_s)

        execute_task = ItascaBridgeClient.execute_task

    client = Client()
    # The real transport path: _send_request is audited, so the id is stamped
    # and the echo is verified exactly as it is against the real bridge.
    client._send_request = audit._transport_wrapper(Client._send_request).__get__(client)

    async def get_client():
        return client

    monkeypatch.setattr(execute_task, "get_bridge_client", get_client)
    monkeypatch.setattr(audit, "write_event", lambda *args: True)
    result = await execute_task._snapshot_task(str(fixture), "fixture", None)
    task_id = result["data"]["task_id"]
    assert len(calls) == 1
    message, timeout = calls[0]
    # The wire payload carries the contract's ``request_id`` -- the field the
    # real client stamps and the real bridge echoes. The audited transport
    # wrapper must not add anything else: the body is the caller's declaration
    # plus that one field.
    assert message == {
        "type": "execute_task",
        "task_id": task_id,
        "script_path": str(fixture),
        "description": "fixture",
        "source": "agent",
        "request_id": message["request_id"],
    }
    assert message["request_id"], "the client must stamp a request id"
    assert timeout == {"timeout_s": 10.0}
