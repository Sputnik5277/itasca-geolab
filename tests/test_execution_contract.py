"""Execution-identity hard contract, requested/confirmed interruption, and the
submission-time bound on file evidence.

Every negative case here is written to be a real failure of the contract: it
asserts that a response which cannot be tied to its own dispatch is rejected,
not merely reported. The red-proof is the assertion itself - if the check were
removed, the missing or mismatched id would be accepted and the test would
fail.

The identity is the bridge protocol's own ``request_id``: the client mints one
UUID4 per dispatched request, stamps it onto the outgoing message, and the
bridge echoes it back. The contract compares the two independent copies.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

# Set before the personal package imports; no production IO.
os.environ.setdefault("ITASCA_E1_TEST_ROOT", str(Path(tempfile.gettempdir()) / f"e1-contract-{uuid4()}"))


@pytest.fixture(autouse=True)
def isolation(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("ITASCA_E1_TEST_ROOT", str(tmp_path / "ledger"))
    monkeypatch.setenv("ITASCA_MCP_BRIDGE_URL", "http://127.0.0.1:65500")


# ---------------------------------------------------------------------------
# request_id hard contract
# ---------------------------------------------------------------------------


def _contract() -> Any:
    return importlib.import_module("itasca_personal.execution_contract")


def test_new_request_id_is_a_fresh_canonical_uuid4() -> None:
    contract = _contract()
    first, second = contract.new_request_id(), contract.new_request_id()
    assert first != second
    parsed = UUID(first)
    assert parsed.version == 4 and str(parsed) == first


def test_transport_request_id_reads_only_the_protocol_field() -> None:
    contract = _contract()
    assert contract.transport_request_id({"request_id": "abc"}) == "abc"
    assert contract.transport_request_id({"request_id": "   "}) is None
    assert contract.transport_request_id({"request_id": 7}) is None
    assert contract.transport_request_id({}) is None
    # The transport must not read a private field of its own invention.
    assert contract.transport_request_id({"id": "abc"}) is None


def test_matching_echo_returns_the_response_unchanged() -> None:
    contract = _contract()
    request_id = contract.new_request_id()
    response = {"status": "success", "request_id": request_id}
    assert contract.verify_execution_response(response, request_id) is response


def test_missing_request_id_is_a_protocol_error() -> None:
    contract = _contract()
    request_id = contract.new_request_id()
    with pytest.raises(contract.ExecutionContractError) as caught:
        contract.verify_execution_response({"status": "success"}, request_id)
    assert caught.value.args[1]["reason"] == contract.REASON_MISSING


@pytest.mark.parametrize("echoed", [None, "", "   ", 7])
def test_absent_request_id_echo_is_a_protocol_error(echoed: Any) -> None:
    """A response that carries no usable id cannot be tied to its dispatch."""
    contract = _contract()
    request_id = contract.new_request_id()
    with pytest.raises(contract.ExecutionContractError) as caught:
        contract.verify_execution_response({"status": "success", "request_id": echoed}, request_id)
    assert caught.value.args[1]["reason"] == contract.REASON_MISSING


@pytest.mark.parametrize("echoed", ["not-a-uuid", str(uuid4()).upper(), "0"])
def test_non_matching_request_id_echo_is_a_protocol_error(echoed: Any) -> None:
    """An id that is present but different is a mismatch, not an absence.

    The protocol does not prescribe a format -- the bridge echoes whatever the
    client stamped -- so a non-UUID string is not invalid, only unequal. The
    uppercase UUID is a different string from its lowercase spelling.
    """
    contract = _contract()
    request_id = contract.new_request_id()
    if echoed == request_id:
        pytest.skip("fixture collided with the generated id")
    with pytest.raises(contract.ExecutionContractError) as caught:
        contract.verify_execution_response({"status": "success", "request_id": echoed}, request_id)
    assert caught.value.args[1]["reason"] == contract.REASON_MISMATCH


def test_mismatched_request_id_is_a_protocol_error() -> None:
    contract = _contract()
    request_id = contract.new_request_id()
    other = contract.new_request_id()
    assert other != request_id
    with pytest.raises(contract.ExecutionContractError) as caught:
        contract.verify_execution_response({"status": "success", "request_id": other}, request_id)
    details = caught.value.args[1]
    assert details["reason"] == contract.REASON_MISMATCH
    assert details["expected_request_id"] == request_id
    assert details["echoed_request_id"] == other


@pytest.mark.parametrize("response", [None, "text", 7, [], {"status": "success", "request_id": None}])
def test_non_mapping_response_cannot_satisfy_the_contract(response: Any) -> None:
    contract = _contract()
    request_id = contract.new_request_id()
    with pytest.raises(contract.ExecutionContractError):
        contract.verify_execution_response(response, request_id)


def test_contract_error_is_not_a_self_reported_boolean() -> None:
    """A response cannot satisfy the contract by claiming it is verified."""
    contract = _contract()
    request_id = contract.new_request_id()
    # The bridge echoes a *different* id but also asserts verified=True. The
    # flag must be ignored: the only acceptable evidence is the echoed id.
    response = {"status": "success", "request_id": contract.new_request_id(), "verified": True}
    with pytest.raises(contract.ExecutionContractError):
        contract.verify_execution_response(response, request_id)
    # And a self-reported verified flag with no echo at all is still missing.
    with pytest.raises(contract.ExecutionContractError):
        contract.verify_execution_response({"status": "success", "verified": True}, request_id)


class _FakeClient:
    """Fresh class per test: audit wrapping is class-level and must not leak."""

    def __init__(self, response: Any) -> None:
        self.url = "fixture://bridge/"
        self.response = response
        self.messages: list[dict[str, Any]] = []

    async def _send_request(self, message: dict[str, Any], timeout_s: float) -> Any:
        # The client mints and stamps the protocol's request_id before the
        # transport is entered -- exactly as ItascaBridgeClient._send_request
        # does (client.py:130-131). The recorded message must be the one that
        # actually went out, so the stamp happens first; recording before the
        # stamp would capture a message the real client never sends.
        message["request_id"] = message.get("request_id") or str(uuid4())
        self.messages.append(json.loads(json.dumps(message)))
        return self.response

    async def execute_code(self, code: str, timeout_ms: int = 10000) -> Any:
        return await self._send_request({"type": "execute_code", "code": code, "timeout_ms": timeout_ms}, 15.0)

    async def execute_task(self, script_path: str, description: str, task_id: str, source: str = "agent") -> Any:
        return await self._send_request(
            {"type": "execute_task", "script_path": script_path, "description": description, "task_id": task_id},
            10.0,
        )


class _MemoryLedger:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def append(self, event: dict[str, Any]) -> dict[str, Any]:
        self.events.append(json.loads(json.dumps(event, ensure_ascii=False)))
        return self.events[-1]


def _harness(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, _MemoryLedger]:
    audit = importlib.import_module("itasca_personal.audit")
    store = _MemoryLedger()
    monkeypatch.setattr(audit, "get_ledger", lambda: store)
    monkeypatch.setattr(audit, "_degraded", False)
    monkeypatch.setattr(audit, "_failure_count", 0)
    monkeypatch.setattr(audit, "_sessions", {})
    return audit, store


async def _run_execute_code(audit: Any, client: Any) -> Any:
    audit.install_audit(type(client))
    return await client.execute_code("print('contract')")


async def test_client_stamps_the_request_id_and_kernel_echo_is_verified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    audit, store = _harness(monkeypatch)
    # The bridge echoes what it was sent, which is the only thing that makes
    # the two-copy comparison meaningful.
    holder: dict[str, Any] = {}

    class EchoClient(_FakeClient):
        async def _send_request(self, message: dict[str, Any], timeout_s: float) -> Any:
            # Stamp before recording, as the real client does, so the holder
            # sees the message that actually went out.
            message["request_id"] = message.get("request_id") or str(uuid4())
            holder["message"] = json.loads(json.dumps(message))
            return {"status": "success", "request_id": message["request_id"], "data": {"output": "ok"}}

    client = EchoClient({"status": "success"})
    result = await _run_execute_code(audit, client)
    assert result["status"] == "success"
    # Transport side: the client stamped the request id onto the outgoing
    # payload; the audited wrapper did not need to write it.
    assert UUID(holder["message"]["request_id"]).version == 4
    # Bridge side: the echo matched, so no violation was recorded.
    assert not any(event["event_type"] == "execution_contract_violation" for event in store.events)
    returned = next(event for event in store.events if event["event_type"] == "call_returned")
    assert returned["payload"]["execution_contract"] == "verified"
    assert returned["payload"]["request_id"] == holder["message"]["request_id"]


async def test_missing_kernel_echo_raises_and_is_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    audit, store = _harness(monkeypatch)
    client = _FakeClient({"status": "success", "data": {"output": "ok"}})
    with pytest.raises(audit.ExecutionContractError) as caught:
        await _run_execute_code(audit, client)
    assert caught.value.args[1]["reason"] == audit.REASON_MISSING
    violation = next(event for event in store.events if event["event_type"] == "execution_contract_violation")
    assert violation["payload"]["reason"] == "request_id_missing"
    assert violation["payload"]["expected_request_id"] == client.messages[0]["request_id"]
    assert violation["payload"]["echoed_request_id"] is None


async def test_mismatched_kernel_echo_raises_and_is_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    audit, store = _harness(monkeypatch)
    client = _FakeClient({"status": "success", "request_id": str(uuid4()), "data": {"output": "ok"}})
    with pytest.raises(audit.ExecutionContractError) as caught:
        await _run_execute_code(audit, client)
    details = caught.value.args[1]
    assert details["reason"] == audit.REASON_MISMATCH
    # The echoed id is not the one the client stamped.
    assert details["echoed_request_id"] == client.response["request_id"]
    assert details["expected_request_id"] == client.messages[0]["request_id"]
    violation = next(event for event in store.events if event["event_type"] == "execution_contract_violation")
    assert violation["payload"]["reason"] == "request_id_mismatch"


async def test_execution_task_response_is_held_to_the_same_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    audit, _ = _harness(monkeypatch)
    client = _FakeClient({"status": "pending", "message": "submitted"})
    audit.install_audit(type(client))
    with pytest.raises(audit.ExecutionContractError):
        await client.execute_task("E:/opaque/run.py", "fixture", "task-1")
    assert client.messages[0]["type"] == "execute_task"
    assert UUID(client.messages[0]["request_id"]).version == 4


async def test_contract_failure_does_not_invent_a_successful_return(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    audit, store = _harness(monkeypatch)
    client = _FakeClient({"status": "success", "request_id": str(uuid4())})
    with pytest.raises(audit.ExecutionContractError):
        await _run_execute_code(audit, client)
    assert not any(event["event_type"] == "call_returned" for event in store.events)


# ---------------------------------------------------------------------------
# requested / confirmed separation
# ---------------------------------------------------------------------------


def _interrupt_module() -> Any:
    return importlib.import_module("itasca_mcp.tools.interrupt_task")


def _interrupt_response(status: str, **data: Any) -> dict[str, Any]:
    return {"status": status, "message": "fixture", "data": data}


@pytest.mark.parametrize(
    "response,confirmed,state",
    [
        (_interrupt_response("success", task_status="interrupted"), True, "INTERRUPTED"),
        (_interrupt_response("success", task_status="running"), False, "PENDING"),
        (_interrupt_response("success", task_status="pending"), False, "PENDING"),
        (_interrupt_response("success", task_status="completed"), False, "UNKNOWN"),
        (_interrupt_response("success", task_status="failed"), False, "UNKNOWN"),
        (_interrupt_response("success"), False, "UNKNOWN"),
        (_interrupt_response("success", task_status=None), False, "UNKNOWN"),
        (_interrupt_response("success", task_status="weird"), False, "UNKNOWN"),
    ],
)
def test_confirmed_state_separates_request_from_proof(
    response: dict[str, Any], confirmed: bool, state: str
) -> None:
    module = _interrupt_module()
    actual_confirmed, actual_state, evidence = module._confirmed_state(response)
    assert actual_confirmed is confirmed
    assert actual_state == state
    assert isinstance(evidence, dict)


def test_accepted_interrupt_is_requested_but_not_confirmed() -> None:
    """The whole point: an accepted signal is not a stopped task."""
    module = _interrupt_module()
    confirmed, state, evidence = module._confirmed_state(
        _interrupt_response("success", task_status="running")
    )
    assert confirmed is False
    assert state == "PENDING"
    assert evidence["reason"] == "task_not_terminal"


async def _call_interrupt(monkeypatch: pytest.MonkeyPatch, response: dict[str, Any]) -> dict[str, Any]:
    from fastmcp import FastMCP

    module = _interrupt_module()
    context = importlib.import_module("itasca_mcp.bridge.context")

    class Client:
        async def interrupt_task(self, task_id: str) -> dict[str, Any]:
            return response

    async def get_client() -> Any:
        return Client()

    monkeypatch.setattr(module, "get_bridge_client", get_client)
    monkeypatch.setattr(context, "get_bridge_client", get_client)
    mcp = FastMCP("isolated-interrupt")
    module.register(mcp)
    result = await mcp.call_tool("itasca_interrupt_task", {"task_id": "abc123"})
    return result.structured_content


async def test_tool_returns_requested_true_confirmed_false_for_pending(monkeypatch: pytest.MonkeyPatch) -> None:
    envelope = await _call_interrupt(monkeypatch, _interrupt_response("success", task_status="running"))
    assert envelope["ok"] is True
    assert envelope["data"]["requested"] is True
    assert envelope["data"]["interrupt_requested"] is True
    assert envelope["data"]["confirmed"] is False
    assert envelope["data"]["state"] == "PENDING"
    assert envelope["data"]["evidence"]["reason"] == "task_not_terminal"


async def test_tool_returns_confirmed_true_only_for_terminal_interrupted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    envelope = await _call_interrupt(monkeypatch, _interrupt_response("success", task_status="interrupted"))
    assert envelope["ok"] is True
    assert envelope["data"]["requested"] is True
    assert envelope["data"]["confirmed"] is True
    assert envelope["data"]["state"] == "INTERRUPTED"


async def test_tool_reports_unknown_with_source_when_state_is_unreadable(monkeypatch: pytest.MonkeyPatch) -> None:
    envelope = await _call_interrupt(monkeypatch, _interrupt_response("success"))
    assert envelope["ok"] is True
    assert envelope["data"]["requested"] is True
    assert envelope["data"]["confirmed"] is False
    assert envelope["data"]["state"] == "UNKNOWN"
    assert envelope["data"]["evidence"]["reason"] == "no_task_state_returned"


async def test_tool_never_claims_success_without_confirmation(monkeypatch: pytest.MonkeyPatch) -> None:
    """No branch may report a bare success for an unconfirmed interrupt."""
    for response in (
        _interrupt_response("success", task_status="running"),
        _interrupt_response("success", task_status="pending"),
        _interrupt_response("success"),
    ):
        envelope = await _call_interrupt(monkeypatch, response)
        assert envelope["data"]["requested"] is True
        assert envelope["data"]["confirmed"] is False
        assert envelope["data"]["state"] in {"PENDING", "UNKNOWN"}
        assert "confirmed" in envelope["data"] and "state" in envelope["data"]


async def test_rejected_interrupt_is_an_error_not_a_confirmation(monkeypatch: pytest.MonkeyPatch) -> None:
    envelope = await _call_interrupt(monkeypatch, _interrupt_response("failed", task_status="completed"))
    assert envelope["ok"] is False
    assert envelope["error"]["code"] == "failed"


# ---------------------------------------------------------------------------
# since: submission-time bound on file evidence
# ---------------------------------------------------------------------------


@pytest.fixture
def evidence_modules(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[Any, Any]:
    monkeypatch.setenv("ITASCA_E1_TEST_ROOT", str(tmp_path))
    evidence = importlib.import_module("itasca_personal.evidence")
    envelope = importlib.import_module("itasca_personal.envelope_v2")
    return evidence, envelope


def _file_source(evidence: Any, **changes: Any) -> dict[str, Any]:
    source = {
        "queried": True,
        "status": "ok",
        "observed_at": "2026-11-02T22:00:00+08:00",
        "observation_id": "observation-artifact",
        "target_ref": {
            "execution_id": "fixture-execution",
            "endpoint_key": "fixture-endpoint",
            "task_id": "123456",
            "window_id": "window-1",
            "binding_status": "bound",
        },
        "independence_group": "artifact",
        "complete": True,
        "raw_state": "completed",
        "evidence_refs": [{"evidence_id": str(uuid4()), "path": "D:/allowed/capture.json"}],
        "source_error": None,
        "supports": "success",
        "start_time": 1793627900,
        "end_time": 1793628000,
        "since": 1793627900,
    }
    source.update(changes)
    return source


def _provenance(evidence: Any, artifact: dict[str, Any]) -> dict[str, Any]:
    result = evidence.blank_provenance()
    result["bridge"] = {
        "queried": True,
        "status": "ok",
        "observed_at": "2026-11-02T22:00:00+08:00",
        "observation_id": "observation-bridge",
        "target_ref": {
            "execution_id": "fixture-execution",
            "endpoint_key": "fixture-endpoint",
            "task_id": "123456",
            "window_id": "window-1",
            "binding_status": "bound",
        },
        "independence_group": "bridge_task_manager",
        "complete": True,
        "raw_state": "completed",
        "evidence_refs": [],
        "source_error": None,
        "supports": "success",
        "start_time": 1793627900,
        "end_time": 1793628000,
    }
    result["artifact"] = artifact
    return result


def test_bound_file_evidence_succeeds_with_two_sources(evidence_modules: tuple[Any, Any]) -> None:
    evidence, _ = evidence_modules
    fused = evidence.fuse(_provenance(evidence, _file_source(evidence)))
    assert fused["state"] == "SUCCEEDED"
    assert fused["independent_sources"] == 2


@pytest.mark.parametrize("since", [None, "", "   ", True, float("nan"), float("inf"), "bad", 0, -1])
def test_file_evidence_without_a_usable_since_never_succeeds(
    evidence_modules: tuple[Any, Any], since: Any
) -> None:
    """The stale-artifact hole: presence alone must not be a vote."""
    evidence, _ = evidence_modules
    fused = evidence.fuse(_provenance(evidence, _file_source(evidence, since=since)))
    assert fused["state"] == "UNKNOWN"
    assert fused["independent_sources"] == 1
    assert "file_since_missing" in fused["reason_codes"] or "file_since_invalid" in fused["reason_codes"]


def test_untrusted_since_is_ineligible_even_when_parseable(evidence_modules: tuple[Any, Any]) -> None:
    evidence, _ = evidence_modules
    fused = evidence.fuse(
        _provenance(evidence, _file_source(evidence, since=1793627900, since_trusted=False))
    )
    assert fused["state"] == "UNKNOWN"
    assert "file_since_invalid" in fused["reason_codes"]


def test_since_is_not_taken_from_the_filesystem(evidence_modules: tuple[Any, Any]) -> None:
    """A file's own mtime must not be able to confirm itself."""
    evidence, _ = evidence_modules
    artifact = _file_source(evidence)
    artifact.pop("since")
    artifact["mtime_ns"] = 1793627900
    artifact["st_mtime"] = 1793627900
    fused = evidence.fuse(_provenance(evidence, artifact))
    assert fused["state"] == "UNKNOWN"
    assert "file_since_missing" in fused["reason_codes"]


@pytest.mark.parametrize("field", ["evidence_refs", "result_files", "declared_outputs", "observed_files"])
def test_each_file_field_triggers_the_since_requirement(
    evidence_modules: tuple[Any, Any], field: str
) -> None:
    evidence, _ = evidence_modules
    artifact = _file_source(evidence)
    for name in ("evidence_refs", "result_files", "declared_outputs", "observed_files"):
        artifact.pop(name, None)
    artifact[field] = [{"path": "D:/allowed/out.png"}]
    artifact.pop("since")
    fused = evidence.fuse(_provenance(evidence, artifact))
    assert fused["state"] == "UNKNOWN"
    assert "file_since_missing" in fused["reason_codes"]


def test_live_registry_source_does_not_need_a_since(evidence_modules: tuple[Any, Any]) -> None:
    """Only file-class sources carry the bound; a registry answer stands alone."""
    evidence, _ = evidence_modules
    provenance = evidence.blank_provenance()
    provenance["bridge"] = {
        "queried": True,
        "status": "ok",
        "observed_at": "2026-11-02T22:00:00+08:00",
        "observation_id": "observation-bridge",
        "target_ref": {
            "execution_id": "fixture-execution",
            "endpoint_key": "fixture-endpoint",
            "task_id": "123456",
            "window_id": "window-1",
            "binding_status": "bound",
        },
        "independence_group": "bridge_task_manager",
        "complete": True,
        "raw_state": "failed",
        "evidence_refs": [],
        "supports": "failure",
        "start_time": 1793627900,
        "end_time": 1793628000,
    }
    assert evidence.fuse(provenance)["state"] == "FAILED"
