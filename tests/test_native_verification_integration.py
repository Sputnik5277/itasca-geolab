"""Status/monitor/presentation contracts; all engine and transport are fixtures."""

import ast
import asyncio
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastmcp import Client, FastMCP

from itasca_personal import gui_job, module_engine, module_manifest, module_runtime


def stage(run_dir, run_id, request_id, status):
    root = run_dir / "compositions" / request_id
    return {"run_id": run_id, "state": "completed", "phase": "render", "exports": [str(root / "composition.p2dat")],
            "composition": {"input": str(root / "render-plot-input.json"), "presentation": {"name": "composition_" + request_id}},
            "artifact_verification": {"status": status, "reason": "fixture_structure_check", "scope": "native_chart_history_structure", "checks": [],
                "evidence_binding": {"run_id": run_id, "request_id": request_id, "preset_id": None, "stage_id": "stage",
                    "generation": "c" * 64, "input_path": str(root / "render-plot-input.json"), "native_path": str(root / "composition.p2dat")}}}


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


@pytest.mark.asyncio
@pytest.mark.parametrize("verification", ["passed", "failed", "unknown", "wrong_generation"])
async def test_verification_never_skips_completed_task_terminal_presentation(tmp_path, monkeypatch, verification):
    run_id, request_id, task_id = "a" * 24, "b" * 24, "123abc"
    result = stage(tmp_path, run_id, request_id, "passed" if verification == "wrong_generation" else verification)
    if verification == "wrong_generation":
        result["artifact_verification"]["evidence_binding"]["generation"] = "f" * 64
    image = tmp_path / "image.png"
    image.write_bytes(b"not-a-native-image-acceptance-test")
    result["exports"].insert(0, str(image))
    receipt_path = tmp_path / "stage.json"
    write(receipt_path, result)
    response = SimpleNamespace(structured_content={"ok": True, "data": {"task_id": task_id}})
    server = SimpleNamespace(get_tool=AsyncMock(return_value=SimpleNamespace(run=AsyncMock(return_value=response))))
    monkeypatch.setattr(gui_job, "get_bridge_client", AsyncMock(return_value=SimpleNamespace(check_task_status=AsyncMock(return_value={"status": "completed"}))))
    monkeypatch.setattr(gui_job, "_same_instance", AsyncMock())
    monkeypatch.setattr(gui_job, "_require_idle", AsyncMock())
    present = AsyncMock(return_value={"plot_presentation": {"visible": True}})
    monkeypatch.setattr(gui_job, "prepare_gui", present)
    inspect = AsyncMock(return_value={"visible": True, "main_content_visible": True})
    monkeypatch.setattr(gui_job, "inspect_target_plot", inspect)
    monkeypatch.setattr(gui_job.asyncio, "sleep", AsyncMock())
    job = gui_job.Job("job", "http://127.0.0.1:1", {"product": "pfc2d", "started": False,
        "instance": {"instance_id": "fixture", "pid": 1}}, tmp_path)
    admission = {"kind": "module", "phase": "module_render", "module_phase": "render", "run_id": run_id,
                 "plan_id": run_id, "request_id": request_id, "receipt_path": str(receipt_path), "reservations": [{"generation": "c" * 64}]}
    await gui_job._execute_case(server, job, tmp_path / "entry.py", admission, "")
    assert job.state == "completed" and job.receipt["result_completed"] is True
    assert job.view()["artifact_verification"]["status"] == ("unknown" if verification == "wrong_generation" else verification)
    assert job.view()["artifact_verification"]["task_id"] == task_id
    assert present.await_args.kwargs["front_plot"] == "composition_" + request_id
    assert inspect.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("wrong_generation", [False, True])
async def test_status_and_monitor_keep_distinct_request_results_and_legacy_unknown(tmp_path, monkeypatch, wrong_generation):
    run_id, request_a, request_b, request_c = "a" * 24, "b" * 24, "c" * 24, "d" * 24
    plan = {"run_id": run_id, "plan_id": run_id, "run_dir": str(tmp_path), "origin": "computed_in_runtime",
            "monitor_bindings": {"axial_stress": {"history_name": "1", "unit": "Pa"}}}
    monkeypatch.setattr(module_manifest, "load_plan", lambda *args, **kwargs: plan)
    monkeypatch.setattr(module_runtime, "plan_view", lambda p: {"plan_id": p["plan_id"]})
    # Reading status by request must not load/authorize the old executable spec.
    monkeypatch.setattr(module_manifest, "load_composition", lambda *args: pytest.fail("status authorized an execution spec"))
    rows = [[1.0, -10.0], [2.0, -20.0]]
    write(tmp_path / "solve-receipt.json", {"run_id": run_id, "state": "completed", "checkpoint_sha256": "c" * 64, "after": {
        "cycle": 2, "histories": {"axial_stress": {"samples": rows}}}})
    write(tmp_path / "dispatch.json", {"job_id": "fixture-job", "phases": {}})
    for request_id, status in [(request_a, "failed"), (request_b, "passed"), (request_c, None)]:
        receipt = stage(tmp_path, run_id, request_id, status)
        if status is None:
            receipt.pop("artifact_verification")
        elif wrong_generation and request_id == request_b:
            receipt["artifact_verification"]["evidence_binding"]["generation"] = "f" * 64
        write(tmp_path / "compositions" / request_id / "render-receipt.json", receipt)
    from itasca_personal import gui_workflow, monitor_tools
    monkeypatch.setattr(gui_workflow, "_health", AsyncMock(return_value={"instance": {"instance_id": "fixture"}}))
    digest = hashlib.sha256("\n".join(f"{x!r},{y!r}" for x, y in rows).encode("utf-8")).hexdigest()
    monkeypatch.setattr(monitor_tools, "read_histories", AsyncMock(return_value={"cycle_before": 2, "cycle_after": 2,
        "series": [{"name": "1", "data_sha256": digest}]}))
    server = FastMCP("native-verification-consumer-test")

    @server.tool()
    async def itasca_gui_job(action: str, job_id: str | None = None) -> dict:
        assert action == "status"
        return {"ok": True, "data": {"state": "completed", "bridge_instance": {"instance_id": "fixture"}}}

    module_runtime.register(server, asyncio.Lock())
    async with Client(server) as client:
        for action in ("status", "monitor"):
            arguments = {"action": action, "plan_id": run_id}
            if action == "status":
                arguments["request_id"] = request_a
            result = (await client.call_tool("itasca_module_runtime", arguments)).data
            assert result["ok"] is True, result
            by_request = result["data"]["artifact_verification"]["compositions"]
            assert {k: v["status"] for k, v in by_request.items()} == {
                request_a: "failed", request_b: "unknown" if wrong_generation else "passed", request_c: "unknown"}


def test_artifact_summary_rejects_cross_request_or_generationless_reports(tmp_path):
    receipt = stage(tmp_path, "a" * 24, "b" * 24, "passed")
    assert module_engine.artifact_verification_summary(receipt, run_id="a" * 24, request_id="f" * 24)["status"] == "unknown"
    assert module_engine.artifact_verification_summary(receipt, run_id="a" * 24, request_id="b" * 24,
        expected_generation="wrong_generation")["status"] == "unknown"
    receipt["artifact_verification"]["evidence_binding"]["generation"] = None
    assert module_engine.artifact_verification_summary(receipt, run_id="a" * 24, request_id="b" * 24)["status"] == "unknown"


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["matched", "legacy", "wrong_generation", "unavailable", "malformed_other"])
async def test_granular_observe_includes_local_historical_verification_without_extra_dispatch(tmp_path, monkeypatch, kind):
    from itasca_personal import module_capabilities

    run_id, request_id = "a" * 24, "b" * 24
    fixture_root = Path(__file__).parent / "fixtures/native_plot"
    packet = json.loads((fixture_root / "it20-input.json").read_text(encoding="utf-8"))
    packet["context"]["run_id"] = run_id
    root = tmp_path / "compositions" / request_id
    write(root / "render-plot-input.json", packet)
    native = root / "composition.p2dat"
    native.write_bytes((fixture_root / "it20-fixed.p2dat").read_bytes())
    plan = {"run_id": run_id, "plan_id": run_id, "run_dir": str(tmp_path), "plan_path": str(tmp_path / "plan.json"),
            "stage_id": packet["context"]["stage"], "origin": "imported_checkpoint"}
    checkpoint = {"run_id": run_id, "state": "completed", "checkpoint_sha256": "c" * 64}
    rendered_plan = dict(plan, run_dir=str(root), plot_request=packet["request"], render_request_id=request_id, render_preset_id=None)
    verification = module_engine._verify_render_artifact(rendered_plan, {"input": str(root / "render-plot-input.json")}, native, checkpoint)
    assert verification["status"] == "passed", verification  # real checker, no return-value stub
    receipt = stage(tmp_path, run_id, request_id, "passed")
    receipt["artifact_verification"] = verification
    if kind == "legacy":
        receipt.pop("artifact_verification")
    elif kind == "wrong_generation":
        checkpoint["checkpoint_sha256"] = "f" * 64
    write(root / "render-receipt.json", receipt)
    write(tmp_path / "import-receipt.json", checkpoint)
    if kind == "malformed_other":
        other = tmp_path / "compositions" / ("f" * 24) / "render-receipt.json"
        other.parent.mkdir(parents=True)
        other.write_text("{", encoding="utf-8")
    monkeypatch.setattr(module_manifest, "load_plan", lambda *args, **kwargs: plan)

    def select(*args):
        if kind == "unavailable":
            raise ValueError("fixture unavailable")
        return {"quantity": {"id": "fixture-quantity"}}

    monkeypatch.setattr(module_capabilities, "select", select)
    server = FastMCP("observe-native-verification-test")
    calls = []

    @server.tool()
    async def itasca_gui_job(action: str, job_id: str, code: str) -> dict:
        calls.append(action)
        assert action == "execute_code"
        tree = ast.parse(code)
        path = next(node.value.args[0].value for node in ast.walk(tree) if isinstance(node, ast.Assign)
                    and any(isinstance(target, ast.Name) and target.id == "_observation_path" for target in node.targets))
        return {"ok": True, "data": {"execution": {"output": "MODULE_OBSERVATIONS_REF " + json.dumps({"path": path})}}}

    # This suite isolates verification consumption. The packet identity/source/
    # complete-sample checks are exercised by test_observation_artifact.py.
    monkeypatch.setattr(module_runtime, "read_observation_artifact", lambda *args, **kwargs: {
        "observations": [{"ok": True, "quantity": "fixture-quantity", "cycle": 999, "sampling_kind": "snapshot"}]})

    module_runtime.register(server, asyncio.Lock())
    async with Client(server) as client:
        result = (await client.call_tool("itasca_module_runtime", {"action": "observe", "plan_id": run_id,
            "job_id": "fixture-job", "quantity_ids": ["fixture-quantity"]})).data
    assert result["ok"] is True, result
    data = result["data"]
    assert data["artifact_verification_scope"] == "historical_render_receipts"
    expected = "unknown" if kind in {"legacy", "wrong_generation"} else "passed"
    assert data["artifact_verification"]["compositions"][request_id]["status"] == expected
    if kind == "malformed_other":
        other = data["artifact_verification"]["compositions"]["f" * 24]
        assert other["status"] == "unknown" and other["reason"] == "render_receipt_unreadable"
    assert calls == ([] if kind == "unavailable" else ["execute_code"])
    if kind != "unavailable":
        assert data["observations"][0]["cycle"] == 999
