"""IT29 loading stage regressions; fixtures are not engine/runtime evidence."""

import asyncio
import copy
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastmcp import Client, FastMCP

from itasca_personal import module_engine, module_manifest, module_runtime
from itasca_personal import rocktesting_adapter as adapter


@pytest.mark.parametrize("latched,delta,elapsed,expected", [
    (True, 500, 601, "official_postpeak_stop"),
    (False, 500, 2, "cycle_budget_exhausted"),
    (False, 400, 601, "clock_budget_exhausted"),
    (False, 400, 2, "interrupted"),
])
def test_execution_latch_and_budgets_are_distinct(latched, delta, elapsed, expected):
    assert module_engine._loading_stop_reason(halt_seen=latched, cycle_delta=delta, cycle_limit=500,
        elapsed=elapsed, clock_remaining=600) == expected


def test_registered_3d_plan_has_source_slice_cumulative_budget_and_no_dispatch(tmp_path, monkeypatch):
    monkeypatch.setattr(module_manifest, "REGISTRY", tmp_path / "registry")
    plan = module_manifest.build_plan(case_id="rocktesting", dimension="3d", material="parallel_bonded",
        test="ucs", start_mode="baseline", work_dir=str(tmp_path / "run"), cycle_limit=500,
        completion_policy="official_postpeak")
    assert plan["code_stage"] == "loading_stop" and plan["stage_cycle_limit"] == 60000
    assert plan["history_interval"] == 10
    assert "[setup_wall]" in plan["initialization_commands"] and "[track_init]" in plan["initialization_commands"]
    assert "model cycle 1000" not in plan["initialization_commands"]
    assert plan["baseline_sha256"] == adapter.BASELINE_GENERATION
    assert module_manifest.load_plan(plan["plan_id"])["plan_id"] == plan["plan_id"]
    entry = Path(plan["solve_script"]).read_text(encoding="utf-8")
    assert "importlib.reload(module_manifest)" in entry
    assert not (Path(plan["run_dir"]) / "dispatch.json").exists()


@pytest.mark.parametrize("change,code", [
    ({"cycle_limit": 60001}, "invalid_cycle_limit"),
    ({"baseline": str(adapter.CHECKPOINT)}, "unbound_baseline"),
    ({"completion_policy": "fixed_cycles"}, "unsupported_loading_policy"),
    ({"start_mode": "resume", "checkpoint": "x"}, "unknown_plan"),
])
def test_loading_admission_rejects_bad_budget_source_or_resume(tmp_path, monkeypatch, change, code):
    monkeypatch.setattr(module_manifest, "REGISTRY", tmp_path / "registry")
    args = dict(start_mode="baseline", work_dir=str(tmp_path / "run"), cycle_limit=500,
                completion_policy="official_postpeak")
    args.update(change)
    with pytest.raises(module_manifest.ModuleError) as caught:
        adapter.build_loading_plan(**args)
    assert caught.value.code == code


@pytest.mark.asyncio
async def test_normal_tool_exposes_loading_without_gui_calls(tmp_path, monkeypatch):
    monkeypatch.setattr(module_manifest, "REGISTRY", tmp_path / "registry")
    server = FastMCP("IT29 plan")
    module_runtime.register(server, asyncio.Lock())
    async with Client(server) as client:
        response = (await client.call_tool("itasca_module_runtime", dict(action="plan", case_id="rocktesting",
            dimension="3d", code_stage="loading_stop", completion_policy="official_postpeak", cycle_limit=500,
            work_dir=str(tmp_path / "runs")))).structured_content
    assert response["ok"] and response["data"]["code_stage"] == "loading_stop"
    assert response["data"]["recovery"]["dispatch"]["state"] == "not_dispatched"


class LoadingEngine:
    def __init__(self):
        self.steps = 3000
        self.commands = []
        self.values = dict(sample_height=.08, cross_sectional_area=.0014286615654471502,
                           vertical_direction=3, crack_num=0, peak_stress=0., peak_fraction=.7, it29_halt_seen=0)
        self.stress = -1.
        self.fish = SimpleNamespace(get=self.values.__getitem__)
        self.wall = SimpleNamespace(find=lambda i: SimpleNamespace(force_contact=lambda: (0, 0, (1 if i == 1 else -1) * abs(self.stress) * self.values["cross_sectional_area"])))

    def cycle(self):
        return self.steps

    def command(self, text):
        self.commands.append(text)
        if text.startswith("model cycle "):
            self.steps += int(text.split()[-1])
        elif text.startswith("model solve "):
            self.steps += 30
            self.values.update(peak_stress=100., it29_halt_seen=1)
            self.stress = -60.
        elif text.startswith("model save ") or "export datafile filename" in text:
            Path(re.findall("'([^']+)'", text)[-1]).write_bytes(b"fixture boundary")

    def state(self):
        histories = {key: dict(binding, registered=True, samples=[[float(step), -float(step)] for step in range(3010, self.steps + 1, 10)])
                     for key, binding in adapter.monitor_bindings().items()}
        return dict(cycle=self.steps, globals=copy.deepcopy(self.values), histories=histories,
                    observed_points=sum(len(h["samples"]) for h in histories.values()))


def test_500_step_checkpoint_then_resume_finishes_only_remaining_warmup(tmp_path, monkeypatch):
    from itasca_personal import gui_plot, softbonded_runtime

    engine = LoadingEngine()
    monkeypatch.setattr(module_engine, "_state", lambda it, plan, **kw: it.state())
    monkeypatch.setattr(adapter, "loading_identity", lambda *a, **kw: {"fixture": True})
    monkeypatch.setattr(module_engine, "_loading_callback_registry", lambda *a: {"fixture": True})
    monkeypatch.setattr(softbonded_runtime, "_registry", lambda *a: {"fixture": True})
    monkeypatch.setattr(gui_plot, "present_engine_plot", lambda *a, **kw: {"name": "system"})
    first = dict(run_dir=str(tmp_path), plan_id="a"*24, start_mode="baseline", initialization_commands="official_source_slice",
        history_interval=10, monitor_bindings=adapter.monitor_bindings(), cycle_limit=500, history_point_budget=50000,
        checkpoint_path=str(tmp_path / "first.sav"), stage_clock_seconds=600)
    receipt = {}
    module_engine._solve_rock_loading(engine, first, receipt, lambda *a, **kw: None)
    assert receipt["loading_ledger"]["warmup_completed"] == 500
    assert receipt["loading_ledger"]["cumulative_cycles"] == 500
    assert receipt["stop_reason"] == "cycle_budget_exhausted"
    assert not any(c.startswith("model solve") for c in engine.commands)
    resume = dict(first, start_mode="resume", plan_id="b"*24, cycle_limit=59500,
        checkpoint_path=str(tmp_path / "second.sav"), resume_state=receipt["after"], resume_ledger=receipt["loading_ledger"])
    result = {}
    module_engine._solve_rock_loading(engine, resume, result, lambda *a, **kw: None)
    assert result["loading_ledger"]["warmup_completed"] == 1000
    assert result["loading_ledger"]["cumulative_cycles"] == 1030
    assert result["stop_reason"] == "official_postpeak_stop"
    assert result["initialization_performed"] is False
    assert engine.commands.count("official_source_slice") == 1
    assert engine.commands.count("model cycle 500") == 2
    assert any(c.startswith("model solve cycles 59000 clock ") and c.endswith("fish-halt it29_loadhalt") for c in engine.commands)
    assert not any("[loadhalt_wall]" in c for c in engine.commands)
    assert result["after"]["histories"]["axial_stress"]["samples"][:50] == receipt["after"]["histories"]["axial_stress"]["samples"]


def test_it28_fixed_completion_remains_separate_from_loading_identity(monkeypatch):
    called = []
    monkeypatch.setattr(adapter, "loading_identity", lambda engine, plan: called.append(plan) or {"dynamic": True})
    assert adapter.identity(None, {"code_stage": "loading_stop"}) == {"dynamic": True}
    assert called == [{"code_stage": "loading_stop"}]
    with pytest.raises(AttributeError):
        adapter.identity(None, {"code_stage": "restore_import"})


def test_intact_loading_count_differs_from_final_and_official_loss_is_allowed():
    values = dict(sample_height=.08, cross_sectional_area=.0014286615654471502, vertical_direction=3,
                  crack_num=0, peak_stress=0., peak_fraction=.7, it29_halt_seen=0)
    ball = SimpleNamespace(id=lambda: 1, pos=lambda: (0., 0., 0.), radius=lambda: .001,
                           vel=lambda: (0., 0., 0.), disp=lambda: (0., 0., 0.))
    walls = [SimpleNamespace(id=lambda i=i: i, pos=lambda i=i: (0., 0., .04 if i == 1 else -.04),
        disp=lambda: (0., 0., 0.), force_contact=lambda: (0., 0., 0.),
        vel=lambda i=i: (0., 0., -.15 if i == 1 else .15)) for i in (1, 2)]
    count = [9587]
    engine = SimpleNamespace(dim=lambda: 3, cycle=lambda: 3603, ball=SimpleNamespace(list=lambda: [ball]*count[0]),
        wall=SimpleNamespace(list=lambda: walls, find=lambda i: walls[i-1]),
        contact=SimpleNamespace(list=lambda: [SimpleNamespace(model=lambda: "linearpbond")]),
        fish=SimpleNamespace(get=values.__getitem__))
    assert adapter.loading_identity(engine, {}, initialized=False)["ball_count"] == 9587
    count[0] = 9582
    assert adapter.loading_identity(engine, {})["ball_count"] == 9582
    with pytest.raises(ValueError):
        adapter.loading_identity(engine, {}, initialized=False)
    values["sample_height"] = .07
    with pytest.raises(ValueError):
        adapter.loading_identity(engine, {})


def test_sub_interval_budget_preserves_a_valid_empty_history_boundary(tmp_path, monkeypatch):
    from itasca_personal import gui_plot, softbonded_runtime

    engine = LoadingEngine()
    monkeypatch.setattr(module_engine, "_state", lambda it, plan, **kw: it.state())
    monkeypatch.setattr(adapter, "loading_identity", lambda *a, **kw: {})
    monkeypatch.setattr(module_engine, "_loading_callback_registry", lambda *a: {})
    monkeypatch.setattr(softbonded_runtime, "_registry", lambda *a: {})
    monkeypatch.setattr(gui_plot, "present_engine_plot", lambda *a, **kw: {"name": "system"})
    plan = dict(run_dir=str(tmp_path), plan_id="c"*24, start_mode="baseline", initialization_commands="source",
        history_interval=10, monitor_bindings=adapter.monitor_bindings(), cycle_limit=1, history_point_budget=50000,
        checkpoint_path=str(tmp_path / "one-step.sav"), stage_clock_seconds=600)
    receipt = {}
    module_engine._solve_rock_loading(engine, plan, receipt, lambda *a, **kw: None)
    assert receipt["stop_reason"] == "cycle_budget_exhausted"
    assert receipt["after"]["observed_points"] == 0
    assert Path(plan["checkpoint_path"]).is_file()
    assert receipt["loading_ledger"]["warmup_completed"] == 1
    seen_flags = []
    def observe(it, plan, **kwargs):
        seen_flags.append(kwargs.get("require_nonempty", True))
        if kwargs.get("require_nonempty", True) and not it.state()["observed_points"]:
            raise ValueError("empty history")
        return it.state()
    monkeypatch.setattr(module_engine, "_state", observe)
    resumed = dict(plan, start_mode="resume", resume_state=receipt["after"],
        resume_ledger=receipt["loading_ledger"], checkpoint_path=str(tmp_path / "two-step.sav"))
    second = {}
    module_engine._solve_rock_loading(engine, resumed, second, lambda *a, **kw: None)
    assert second["loading_ledger"]["warmup_completed"] == 2
    assert all(flag is False for flag in seen_flags)
