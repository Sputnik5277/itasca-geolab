"""Adoption fixtures are controlled mocks, never native GUI/solve evidence."""

import asyncio
import copy
import json
import os
import re
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP

from itasca_personal import module_engine, module_manifest as manifest, module_runtime
from itasca_personal import rocktesting_adapter as adapter, softbonded_runtime
from tests.test_rocktesting3d_restore import source_fixture


@pytest.fixture
def source(tmp_path, monkeypatch):
    registry = tmp_path / "registry"
    registry.mkdir()
    monkeypatch.setattr(manifest, "REGISTRY", registry)
    root = tmp_path / "old"
    root.mkdir()
    sav = root / "loading.sav"
    sav.write_bytes(b"fake historical checkpoint")
    native = root / "system.p3dat"
    _, context = source_fixture()
    context["assembly"]["identity"] = {"official_name": "system"}
    native.write_text(context["source_native"], encoding="utf-8")
    official = root / "official.dat"
    official.write_text("unchanged official physical source", encoding="utf-8")
    key = "c" * 24
    plan = dict(adapter="rocktesting3d", code_stage="loading_stop", plan_id=key, run_id=key,
        run_dir=str(root), checkpoint_path=str(sav), plan_path=str(root / "plan.json"),
        selection=dict(case_id="rocktesting", dimension="3d", material="parallel_bonded", test="ucs"),
        source_branch=adapter.BRANCH, product="pfc3d", stage_id="parallel_bonded_ucs",
        monitor_bindings=adapter.monitor_bindings(), assembly=context["assembly"], plot_context=context,
        plot_request=dict(schema_version=2, model=dict(items=["native_system"])),
        history_point_budget=50000, solve_script="old-solve", render_script="old-render",
        start_mode="baseline", cycle_limit=100, completion_policy="official_postpeak",
        result_kind="fixture", evidence_status="completed")
    plan["plot_context"]["assembly_source"] = str(native)
    state = dict(engine_pid=101, cycle=42906, particle_state_sha256="complete-particle-hash",
        globals=dict(peak_stress=20.0), histories=context["bindings"])
    generation = manifest.digest(sav)
    receipt = dict(state="completed", initialized=True, phase="solve", run_id=key,
        checkpoint_sha256=generation, engine_pid=101, after=state,
        source_plot_baseline=dict(path=str(native), sha256=manifest.digest(native)),
        tracked_execution_proof=dict(plan_id=key, run_id=key, phase="solve", task_id="real-fixture-task",
            instance_id="source-fixture-instance", engine_pid=101, generation=generation, source=str(sav.resolve())))
    module_engine._write(Path(plan["plan_path"]), plan)
    module_engine._write(root / "solve-receipt.json", receipt)
    # Descriptor and implementation drift are historical evidence, never an
    # excuse to rewrite the old registration or execute the old entry.
    module_engine._write(registry / (key + ".json"), dict(plan_path=plan["plan_path"],
        plan_sha256=manifest.digest(Path(plan["plan_path"])), pins={
            str(official): manifest.digest(official), str(sav): generation,
            str(adapter.DESCRIPTOR): "historical descriptor version",
            str(Path(adapter.__file__)): "historical implementation version"}))
    auth = tmp_path / "stage-contract.md"
    auth.write_text("explicit current-state adoption scope", encoding="utf-8")
    return plan, receipt, auth, official


def new_plan(source, tmp_path):
    old, _, auth, _ = source
    return adapter.build_adoption_plan(source_plan_id=old["plan_id"], work_dir=str(tmp_path / "new"),
        nonce="a" * 32, authorization_ref=str(auth))


def observe_fixture(plan, source, monkeypatch, *, native=None, mutate=None):
    current = copy.deepcopy(source[1]["after"])
    current["engine_pid"] = os.getpid()
    if mutate:
        mutate(current)
    monkeypatch.setattr(adapter, "state", lambda *a, **k: copy.deepcopy(current))
    monkeypatch.setattr(softbonded_runtime, "_registry", lambda *a: {"labels": "controlled fixture"})
    commands = []

    class Engine:
        def command(self, command):
            commands.append(command)
            if command.startswith("model save "):
                Path(plan["checkpoint_path"]).write_bytes(b"new fake saved current memory")
            elif "export datafile" in command:
                (Path(plan["run_dir"]) / "authenticated-source-system.p3dat").write_text(
                    native or Path(source[1]["source_plot_baseline"]["path"]).read_text(encoding="utf-8"), encoding="utf-8")

    marker = adapter.observe_current_adoption(Engine(), plan)
    return marker, commands


def test_new_plan_preserves_historical_registration_and_refuses_old_render(source, tmp_path):
    old = source[0]
    record = manifest.REGISTRY / (old["plan_id"] + ".json")
    before = record.read_bytes()
    with pytest.raises(manifest.ModuleError, match="source/helper changed"):
        manifest.load_plan(old["plan_id"])
    plan = new_plan(source, tmp_path)
    assert record.read_bytes() == before
    assert len(plan["adoption_historical_drift"]) == 2
    assert plan["cycle_limit"] == 0 and not plan["solve_script"] and not plan["restore_import_script"]
    assert manifest.load_plan(plan["plan_id"])["code_stage"] == "adopt_current"
    pins = manifest.read_json(manifest.REGISTRY / (plan["plan_id"] + ".json"))["pins"]
    assert str(record.resolve()) in pins
    assert str(Path(old["run_dir"]) / "solve-receipt.json") in pins
    assert pins[str(adapter.DESCRIPTOR.resolve())] == manifest.digest(adapter.DESCRIPTOR)


def test_official_pin_or_missing_source_proof_is_fatal(source, tmp_path):
    source[3].write_text("changed physics", encoding="utf-8")
    with pytest.raises(manifest.ModuleError, match="official source/data"):
        new_plan(source, tmp_path)


@pytest.mark.parametrize("bad", ["nonce", "pid", "history", "baseline", "generation"])
def test_adoption_rejects_foreign_response_or_state(source, tmp_path, monkeypatch, bad):
    plan = new_plan(source, tmp_path)
    marker, _ = observe_fixture(plan, source, monkeypatch)
    instance = dict(instance_id="current-fixture-instance", pid=os.getpid())
    if bad == "nonce":
        marker["adoption_nonce"] = "b" * 32
    elif bad == "pid":
        instance["pid"] += 1
    elif bad == "history":
        observed = Path(marker["observation_ref"])
        result = manifest.read_json(observed)
        result["after"]["histories"]["axial_stress"]["samples"][0][1] += 1
        result["before"] = copy.deepcopy(result["after"])
        module_engine._write(observed, result)
        marker["observation_sha256"] = manifest.digest(observed)
    elif bad == "baseline":
        (Path(plan["run_dir"]) / "authenticated-source-system.p3dat").write_text("foreign model", encoding="utf-8")
    else:
        Path(plan["checkpoint_path"]).write_bytes(b"foreign generation")
    with pytest.raises(ValueError):
        adapter.certify_current_adoption(plan, marker, instance)
    assert not manifest.completed_receipt_path(plan).exists()


@pytest.mark.parametrize("bad", ["cycle", "history", "camera"])
def test_state_or_source_model_mismatch_prevents_save(source, tmp_path, monkeypatch, bad):
    plan = new_plan(source, tmp_path)
    mutate = (lambda s: s.update(cycle=s["cycle"] + 1)) if bad == "cycle" else None
    if bad == "history":
        mutate = lambda s: s["histories"]["axial_stress"]["samples"].append([30.0, -3.0])
    native = "plot view eye (2,2,3)\nplot item create ball\n" if bad == "camera" else None
    with pytest.raises(ValueError):
        observe_fixture(plan, source, monkeypatch, native=native, mutate=mutate)
    assert not Path(plan["checkpoint_path"]).exists()


@pytest.mark.asyncio
async def test_normal_runtime_adoption_then_composition_is_current_bound(source, tmp_path, monkeypatch):
    instance = dict(instance_id="current-fixture-instance", pid=os.getpid())
    calls = []

    async def call(_server, name, arguments):
        calls.append((name, arguments))
        assert name == "itasca_gui_job" and arguments["action"] == "execute_code"
        key = re.search(r"load_plan\('([a-f0-9]{24})'\)", arguments["code"]).group(1)
        plan = manifest.load_plan(key)
        marker, commands = observe_fixture(plan, source, monkeypatch)
        assert all(not any(token in command.lower() for token in ("restore", "model new", "cycle", "solve")) for command in commands)
        return dict(ok=True, data=dict(job_id="fixture-job", bridge_instance=instance,
            execution=dict(output="MODULE_ADOPTION " + json.dumps(marker))))

    monkeypatch.setattr(module_runtime, "_call", call)
    server = FastMCP("controlled adoption")
    module_runtime.register(server, asyncio.Lock())
    async with Client(server) as client:
        result = (await client.call_tool("itasca_module_runtime", dict(action="adopt_current",
            checkpoint=source[0]["plan_id"], work_dir=str(tmp_path / "normal"), job_id="fixture-job",
            adoption_nonce="a" * 32, provenance_ref=str(source[2])))).structured_content
    assert result["ok"], result
    plan = manifest.load_plan(result["data"]["plan_id"])
    _, receipt = manifest.completed_checkpoint(plan)
    assert adapter.checkpoint_proof(receipt)["instance_id"] == instance["instance_id"]
    softbonded_runtime.validate_reuse(receipt["after"], receipt, instance["pid"], instance["instance_id"])
    request, _ = source_fixture()
    request["layout"] = dict(kind="native_3d_slots", model_projection="preserve_source",
        slots=[dict(panel_id="stress", rect=[.05, .75, .4, .2]), dict(panel_id="cracks", rect=[.55, .75, .4, .2])])
    _, composition = manifest.register_composition(plan["plan_id"], request)
    assert [s["panel_id"] for s in composition["request"]["layout"]["slots"]] == ["panel_1", "panel_2"]
    manifest.load_composition(plan["plan_id"], composition["request_id"])
    assert len(calls) == 1
    pending = Path(plan["run_dir"]) / "adoption-observation.json"
    pending.write_text("{}", encoding="utf-8")
    with pytest.raises(manifest.ModuleError, match="adoption proof"):
        manifest.completed_checkpoint(plan)
