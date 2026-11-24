import asyncio
import copy
import json
from types import SimpleNamespace

import pytest
from fastmcp import FastMCP

from itasca_personal import module_capabilities as caps, module_manifest as manifest, module_runtime
from itasca_personal import pb_event_provider as p, pb_event_stage as stage


class Fish:
    def __init__(self): self.values = {}
    def get(self, name): return self.values.get(name)
    def set(self, name, value): self.values[name] = value


class Engine:
    def __init__(self):
        self.fish, self.callbacks, self.step = Fish(), [], 10
    def cycle(self): return self.step
    def command(self, text):
        self.fish.set(p.TOKEN, "window")
        self.fish.set(p.PACKET, "")
        for key in p.KEYS: self.fish.set(key, 0)
    def set_callback(self, name, event): self.callbacks.append((name,event))
    def remove_callback(self, name, event): self.callbacks.remove((name,event))


class Contact:
    def __init__(self, model="linearpbond", state=1): self.name, self.state = model, state
    def model(self): return self.name
    def id(self): return 42
    def prop(self, name): return self.state


IDENTITY = {"window_id": "window", "plan_id": "plan", "run_id": "run", "stage_id": "stage", "callback_schema": 1}


@pytest.mark.parametrize("mode,strength,category", [(1,2,"tension"),(2,1,"shear"),(1,1000,"tension"),(2,1000,"shear"),(3,1,"unknown"),(None,2,"unknown"),(True,2,"unknown"),(1.0,2,"unknown")])
def test_model_specific_mode_is_second_entry(mode, strength, category):
    record = p.classify("linearpbond", [Contact(),mode,strength,0.5])
    assert record["category"] == category
    assert record["failure_strength_pa"]["raw"] == strength


def test_missing_and_nonfinite_fields_do_not_turn_into_zero():
    record = p.classify("linearpbond", [Contact()])
    assert record["category"] == "unknown"
    assert record["failure_strength_pa"] == {"raw": None, "status": "missing_or_invalid"}
    record = p.classify("linearpbond", [Contact(),1,float("nan"),float("inf")])
    assert record["failure_strength_pa"]["raw"] == {"nonfinite": "nan"}
    assert record["bond_strain_energy_j"]["status"] == "missing_or_invalid"
    json.dumps(record, allow_nan=False)


def test_window_zero_nonpb_unknown_close_and_duplicate_install():
    e = Engine()
    w = p.Window(e, IDENTITY).install()
    with pytest.raises(ValueError, match="already installed"): w.install()
    assert len(e.callbacks) == 1
    w.capture([Contact("flatjoint"),1,1000,1])
    assert sum(w.counts.values()) == 0 and w.rejected[0]["model"] == "flatjoint"
    w.capture([Contact(),7,1000,1])
    assert w.counts[p.KEYS[0]] == w.counts[p.KEYS[3]] == 1
    packet = w.close("budget")
    w.capture([Contact(),1,1000,1])
    assert not e.callbacks and packet["counts"][p.KEYS[0]] == 1
    with pytest.raises(ValueError): w.install()
    assert p.read_closed(e, {"event_window": IDENTITY})["pre_window_history"] == "unavailable"


def test_never_installed_and_restored_windows_cannot_be_zero_or_restarted():
    e = Engine()
    with pytest.raises(ValueError, match="historical_events_unavailable"): p.read_closed(e, {})
    w = p.Window(e, IDENTITY).install()
    packet = w.close("budget")
    assert packet["counts"] == dict.fromkeys(p.KEYS,0)
    with pytest.raises(ValueError, match="Existing/restored"): p.Window(e, IDENTITY).install()
    for key, value in (("window_id","other"),("run_id","other"),("stage_id","other")):
        wrong = {**IDENTITY,key:value}
        with pytest.raises(ValueError): p.read_closed(e,{"event_window":wrong})


def test_budget_and_live_token_guards():
    e = Engine()
    w = p.Window(e, IDENTITY, event_budget=1).install()
    w.capture(Contact(),1,1000,1)
    with pytest.raises(ValueError, match="budget"): w.capture(Contact(),2,1000,1)
    e.fish.set(p.TOKEN,"restored_other_model")
    with pytest.raises(ValueError, match="continuity changed"): w.capture(Contact(),1,1000,1)


def test_sdk_missing_fish_symbol_is_uninstalled_not_failed():
    e = Engine()
    original = e.fish.get
    def get(name):
        if name not in e.fish.values:
            raise ValueError("FISH variable not found.")
        return original(name)
    e.fish.get = get
    w = p.Window(e, IDENTITY).install()
    assert w.active


def test_same_token_restore_regresses_counters_or_cycle_fail_closed():
    e = Engine()
    w = p.Window(e, IDENTITY).install()
    w.capture(Contact(),1,1000,1)
    e.fish.set(p.KEYS[0], 0)
    e.fish.set(p.KEYS[1], 0)
    with pytest.raises(ValueError, match="continuity changed"): w.capture(Contact(),2,1000,1)
    packet = w.close("failed")
    assert packet["state"] == "invalidated"
    with pytest.raises(ValueError): p.read_closed(e,{"event_window":IDENTITY})
    e = Engine()
    w = p.Window(e, IDENTITY).install()
    e.step = 9
    with pytest.raises(ValueError, match="continuity changed"): w.capture(Contact(),1,1000,1)


def test_normal_plan_catalog_and_admission_are_source_bound(tmp_path, monkeypatch):
    monkeypatch.setenv("ITASCA_MCP_BRIDGE_URL", "http://127.0.0.1:9012")
    monkeypatch.setattr(manifest,"REGISTRY",tmp_path/"registry")
    plan = stage.build_plan(test="tension", work_dir=str(tmp_path), cycle_limit=200)
    assert plan["window_cycle_limit"] + 1 == plan["cycle_limit"] == 200
    assert module_runtime.plan_view(plan)["resume_with"] is None
    loaded = manifest.load_plan(plan["plan_id"])
    assert loaded == plan
    selected = caps.select(plan,list(p.KEYS))
    assert set(selected) == set(p.KEYS)
    assert all(c["source"]["event_window"] == plan["event_window"] for c in selected.values())
    from itasca_personal.semantic_selection import resolve_request
    request = {"schema_version":2,"panels":[{"id":"events","curves":[{"id":"t","x":"step","y":p.KEYS[1]}]}]}
    assert resolve_request(plan,request)["spec"] == request
    bad = copy.deepcopy(plan)
    bad["monitor_bindings"][p.KEYS[1]]["source_details"]["event_window"]["window_id"] = "wrong"
    assert resolve_request(bad,request)["spec"] is None
    from pathlib import Path
    admission = manifest.admission(Path(plan["solve_script"]),Path(plan["solve_script"]).read_text(),reserve_hops=False)
    assert admission["code_stage"] == "bond_break_window"
    assert admission["checkpoint_target"] == plan["checkpoint_path"]
    legacy = {"selection":{"case_id":"rocktesting","dimension":"3d"},"stage_id":"parallel_bonded_ucs","monitor_bindings":{}}
    with pytest.raises(caps.CapabilityError,match="No PB mode window"): caps.select(legacy,[p.KEYS[1]])


def test_normal_mcp_plan_contract(tmp_path, monkeypatch):
    monkeypatch.setattr(manifest,"REGISTRY",tmp_path/"registry")
    mcp=FastMCP("pb-probe-test")
    module_runtime.register(mcp,asyncio.Lock())
    async def call():
        tool=await mcp.get_tool("itasca_module_runtime")
        result=await tool.run({"action":"plan","case_id":"rocktesting","dimension":"3d","material":"parallel_bonded",
            "code_stage":"bond_break_window","test":"shear","work_dir":str(tmp_path),"cycle_limit":200})
        return result.structured_content
    result=asyncio.run(call())
    assert result["ok"], result
    assert result["data"]["selection"]["test"] == "shear"


def test_shared_native_pb_profile_supports_exact_two_bands(tmp_path, monkeypatch):
    from pathlib import Path
    from itasca_personal.native_3d_plot import compile_composition, DEFAULT_STYLE
    from itasca_personal.native_plot_verification import build_expected_native_plot
    monkeypatch.setattr(manifest,"REGISTRY",tmp_path/"registry")
    plan=stage.build_plan(test="tension",work_dir=str(tmp_path),cycle_limit=200)
    native=(Path(__file__).parent/"fixtures/pb_event_source.p3dat").read_text(encoding="utf-8-sig")
    bindings={k:{**b,"registered":True,"samples":[[2,0],[3,1 if k in p.KEYS[:2] else 0]]} for k,b in plan["monitor_bindings"].items()}
    context={"product":"pfc3d","dimension":"3d","version":"9.0","stage":plan["stage_id"],"run_id":plan["run_id"],"cycle":3,
        "native_source_profile":stage.PROFILE,"assembly":{"dimension":"3d","camera":{"source":"fixed"},"source_item_count":2,
            "native_item_kinds":[{"family":"ball"},{"family":"unknown","payload_keys":["Axes"]}]},
        "source_plot":{"name":"system","available":True},"source_native":native,"reviewed_source_native":native,"bindings":bindings}
    request={**plan["plot_request"],"plot_name":"pb_check","style":DEFAULT_STYLE}
    result=compile_composition(request,context,profile=stage.PROFILE)
    assert len(result["panels"]) == 2
    assert result["quantity_map"]["total"]["axes"][0]["history_name"] == "step"
    assert build_expected_native_plot(request,context)["status"] == "ready"


def test_normal_render_gate_has_no_dispatch_or_composition_side_effect(tmp_path, monkeypatch):
    from pathlib import Path
    monkeypatch.setattr(manifest,"REGISTRY",tmp_path/"registry")
    plan=stage.build_plan(test="shear",work_dir=str(tmp_path),cycle_limit=200)
    async def forbidden(*args,**kwargs):
        raise AssertionError("PB render gate must not call any GUI/engine handler")
    monkeypatch.setattr(module_runtime,"_call",forbidden)
    mcp=FastMCP("pb-render-gate")
    module_runtime.register(mcp,asyncio.Lock())
    async def call():
        tool=await mcp.get_tool("itasca_module_runtime")
        return (await tool.run({"action":"render","plan_id":plan["plan_id"],"composition":plan["plot_request"]})).structured_content
    result=asyncio.run(call())
    assert not result["ok"]
    assert result["error"]["code"] == "pb_event_plot_unavailable"
    assert result["error"]["details"]["dispatched"] is False
    assert not (Path(plan["run_dir"])/"dispatch.json").exists()
    assert not (Path(plan["run_dir"])/"compositions").exists()


@pytest.mark.parametrize("kwargs", [{"test":"ucs"},{"cycle_limit":201},{"checkpoint":"old"},{"start_mode":"resume"},{"baseline":"old.sav"}])
def test_probe_rejects_scope_expansion(tmp_path, monkeypatch, kwargs):
    monkeypatch.setattr(manifest,"REGISTRY",tmp_path/"registry")
    options=dict(test="tension",work_dir=str(tmp_path),cycle_limit=200)
    options.update(kwargs)
    with pytest.raises(manifest.ModuleError): stage.build_plan(**options)
