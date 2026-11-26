"""M1 trace span propagation, geolab_module (M1-M7) normalization, and /health server_epoch_ms tests."""
from __future__ import annotations

import asyncio
import importlib.util
import inspect
import json
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_script_module(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


async def _asgi_get_json(app: Any, path: str) -> tuple[int, dict[str, Any]]:
    status_code = 0
    chunks: list[bytes] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg: dict[str, Any]) -> None:
        nonlocal status_code
        if msg["type"] == "http.response.start":
            status_code = int(msg["status"])
        elif msg["type"] == "http.response.body":
            chunks.append(bytes(msg.get("body") or b""))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": [(b"host", b"127.0.0.1:19080")],
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 19080),
    }
    await app(scope, receive, send)
    body = json.loads(b"".join(chunks).decode("utf-8"))
    return status_code, body


def test_m1_health_exposes_server_epoch_ms(tmp_path: Path) -> None:
    rot = _load_script_module("rotate_v2_token_m1", "scripts/rotate_v2_token.py")
    svc = _load_script_module("v2_supervisor_service_m1", "scripts/v2_supervisor_service.py")
    tok_file = tmp_path / "tokens.json"
    rot.init_or_rotate_token(tok_file, rotate=False)
    app, sup = svc.create_app(
        runtime_dir=tmp_path / "rt",
        token_file=tok_file,
        capabilities_path=REPO_ROOT / "config" / "engine_capabilities.json",
        allowed_hosts=frozenset({"127.0.0.1", "localhost", "100.68.108.108"}),
    )

    async def _run() -> tuple[int, dict[str, Any]]:
        async with app.app.lifespan(app.app):
            return await _asgi_get_json(app, "/health")

    try:
        before_ms = int(time.time() * 1000) - 2000
        status_code, body = asyncio.run(_run())
        after_ms = int(time.time() * 1000) + 2000
        assert status_code == 200
        assert body["status"] == "ok"
        assert body["tools_count"] == 7
        assert isinstance(body.get("server_epoch_ms"), int)
        assert before_ms <= body["server_epoch_ms"] <= after_ms
    finally:
        sup.shutdown()


def test_m1_timing_ledger_optional_trace_fields_and_legacy_compat(tmp_path: Path) -> None:
    from itasca_geolab.execution.timing_ledger import (
        normalize_geolab_module,
        record_timing_span,
        summarize_timing_ledger,
    )

    assert normalize_geolab_module("m4") == "M4"
    assert normalize_geolab_module(None, "code") == "M3"
    assert normalize_geolab_module("INVALID_99") is None

    ledger_p = tmp_path / "evidence" / "timing-ledger.jsonl"
    # 1. Legacy call without new M1 parameters must continue working and auto-populate epoch endpoints
    sp_legacy = record_timing_span(
        ledger_p,
        case_id="V04_test",
        source_tool="geolab_v2",
        phase="loading_solve",
        duration_ms=1250.0,
        status="SUCCEEDED",
    )
    assert sp_legacy["duration_ms"] == 1250.0
    assert isinstance(sp_legacy.get("start_epoch_ms"), int)
    assert isinstance(sp_legacy.get("end_epoch_ms"), int)
    assert sp_legacy["end_epoch_ms"] - sp_legacy["start_epoch_ms"] >= 1250

    # 2. Explicit geolab_module="M4"
    sp_m1 = record_timing_span(
        ledger_p,
        case_id="V04_test",
        source_tool="geolab_v2",
        phase="loading_solve",
        duration_ms=2500.0,
        status="SUCCEEDED",
        parent_span_id="call_root_abc",
        agent_id="agent-sub-1",
        geolab_module="M4",
        start_epoch_ms=1795608000000,
        end_epoch_ms=1795608002500,
    )
    assert sp_m1["parent_span_id"] == "call_root_abc"
    assert sp_m1["agent_id"] == "agent-sub-1"
    assert sp_m1["geolab_module"] == "M4"
    assert sp_m1["start_epoch_ms"] == 1795608000000
    assert sp_m1["end_epoch_ms"] == 1795608002500

    # 3. Legacy module_stage="code" normalizes to geolab_module="M3"
    sp_alias = record_timing_span(
        ledger_p,
        case_id="V04_test",
        source_tool="geolab_v2",
        phase="loading_solve",
        duration_ms=500.0,
        status="SUCCEEDED",
        module_stage="code",
    )
    assert sp_alias["geolab_module"] == "M3"

    # 4. Invalid geolab_module is safely ignored (not written)
    sp_invalid = record_timing_span(
        ledger_p,
        case_id="V04_test",
        source_tool="geolab_v2",
        phase="loading_solve",
        duration_ms=200.0,
        status="SUCCEEDED",
        geolab_module="INVALID_99",
    )
    assert "geolab_module" not in sp_invalid

    summary = summarize_timing_ledger(ledger_p)
    assert summary["gantt_spans"][1]["parent_span_id"] == "call_root_abc"
    assert summary["gantt_spans"][1]["agent_id"] == "agent-sub-1"
    assert summary["gantt_spans"][1]["geolab_module"] == "M4"
    assert summary["gantt_spans"][1]["start_epoch_ms"] == 1795608000000
    assert summary["gantt_spans"][2]["geolab_module"] == "M3"


def test_m1_supervisor_and_mcp_server_propagate_optional_trace_fields(tmp_path: Path) -> None:
    from geolab_v2.drivers import DriverJobSpec, DriverOutcome
    from geolab_v2.mcp_server import build_v2_server
    from geolab_v2.supervisor import OutOfProcessSupervisor
    from itasca_geolab.execution.timing_ledger import read_timing_spans

    class _FakeDriver:
        def run(self, spec, work_dir, dump_dir, on_event, on_pid):
            work_dir.mkdir(parents=True, exist_ok=True)
            return DriverOutcome(status="SUCCEEDED", exit_code=0, worker_pid=1234, result={"ok": True})

    sup = OutOfProcessSupervisor(
        runtime_dir=tmp_path / "rt",
        enforce_dual_host_lock=False,
    )
    sup.drivers["ConsoleBatchDriver"] = _FakeDriver()
    sup.drivers["GuiRenderSidecarDriver"] = _FakeDriver()
    try:
        # 1. Explicit geolab_module
        job_id, _ = sup.ledger.create_job(
            product="pfc3d", driver="ConsoleBatchDriver", operation="solve",
            admission={"admitted": True},
            idempotency_key="m1-fake-1", trace_id="tr_m1_1",
        )
        spec = DriverJobSpec(
            job_id=job_id,
            product="pfc3d",
            operation="solve",
            language="dat",
            script_text="model new",
            extra={
                "case_id": "V_M1_FAKE",
                "cases_root": str(tmp_path / "cases"),
                "trace_id": "tr_m1_1",
                "parent_span_id": "call_parent_9",
                "agent_id": "agent-root-1",
                "geolab_module": "M4",
            },
        )
        sup._run_worker_leased(job_id, "ConsoleBatchDriver", spec)

        # 2. Default operation -> geolab_module auto-attribution (solve->M4, render->M5)
        job_solve, _ = sup.ledger.create_job(
            product="pfc3d", driver="ConsoleBatchDriver", operation="solve",
            admission={"admitted": True},
            idempotency_key="m1-fake-2", trace_id="tr_m1_2",
        )
        sup._run_worker_leased(
            job_solve,
            "ConsoleBatchDriver",
            DriverJobSpec(
                job_id=job_solve,
                product="pfc3d",
                operation="solve",
                language="dat",
                script_text="model new",
                extra={"case_id": "V_M1_FAKE", "cases_root": str(tmp_path / "cases"), "trace_id": "tr_m1_2"},
            ),
        )
        job_render, _ = sup.ledger.create_job(
            product="pfc3d", driver="GuiRenderSidecarDriver", operation="render",
            admission={"admitted": True},
            idempotency_key="m1-fake-3", trace_id="tr_m1_3",
        )
        sup._run_worker_leased(
            job_render,
            "GuiRenderSidecarDriver",
            DriverJobSpec(
                job_id=job_render,
                product="pfc3d",
                operation="render",
                language="python",
                script_text="",
                extra={"case_id": "V_M1_FAKE", "cases_root": str(tmp_path / "cases"), "trace_id": "tr_m1_3"},
            ),
        )

        spans = read_timing_spans(tmp_path / "cases" / "V_M1_FAKE" / "evidence" / "timing-ledger.jsonl")
        assert len(spans) == 3
        assert spans[0].get("parent_span_id") == "call_parent_9"
        assert spans[0].get("agent_id") == "agent-root-1"
        assert spans[0].get("geolab_module") == "M4"
        assert isinstance(spans[0].get("start_epoch_ms"), int)
        assert isinstance(spans[0].get("end_epoch_ms"), int)
        assert spans[0]["end_epoch_ms"] >= spans[0]["start_epoch_ms"]
        assert spans[1].get("geolab_module") == "M4"
        assert spans[2].get("geolab_module") == "M5"

        # Verify 6-primitive signature backward compatibility
        mcp = build_v2_server(sup)
        tools = {t.name: t for t in asyncio.run(mcp.list_tools())}
        assert len(tools) == 7
        for tname in ("itasca_submit", "itasca_render"):
            params = inspect.signature(tools[tname].fn).parameters
            for opt in ("parent_span_id", "agent_id", "geolab_module"):
                assert opt in params and params[opt].default is None
    finally:
        sup.shutdown()
