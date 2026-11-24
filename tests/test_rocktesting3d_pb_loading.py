"""PB UCS lifecycle contracts; deterministic fixtures are not live GUI evidence."""
import copy
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from itasca_personal import module_manifest as m, pb_event_provider as pb
from itasca_personal import rocktesting_adapter as rock
from itasca_personal import native_3d_plot as native
from itasca_personal.native_plot_verification import (
    apply_presentation_signature, build_expected_native_plot, canonical_model_signature,
)
from itasca_personal.semantic_selection import resolve_request

IDENTITY = {"window_id":"window", "plan_id":"plan", "run_id":"run", "stage_id":"stage", "callback_schema":1}
class Engine:
    def __init__(self):
        self.values = {}
        self.fish = SimpleNamespace(get=self.values.get, set=self.values.__setitem__)
        self.callbacks = []
    def cycle(self): return 10
    def command(self, text):
        self.values.update({pb.TOKEN:"window", pb.PACKET:"", **dict.fromkeys(pb.KEYS,0)})
    def set_callback(self, *args): self.callbacks.append(args)
    def remove_callback(self, *args): self.callbacks.remove(args)
class Contact:
    def model(self): return "linearpbond"
    def id(self): return 1
    def prop(self, name): return 1



def test_loading_window_budget_is_explicit_and_probe_default_stays_sixteen():
    engine = Engine()
    collector = pb.Window(engine, IDENTITY, event_budget=30).install()
    for i in range(25):
        collector.capture(Contact(), 1 if i % 2 else 2, 1e7, .02)
    packet = collector.close("loading_boundary")
    assert pb.read_closed(engine, {"event_window": IDENTITY, "event_budget": 30}) == packet
    with pytest.raises(ValueError, match="budget"):
        pb.read_closed(engine, {"event_window": IDENTITY})
    assert pb.Window(Engine(), IDENTITY).event_budget == 16
    with pytest.raises(ValueError, match="budget"):
        pb.Window(Engine(), IDENTITY, event_budget=200001)


def request():
    return dict(schema_version=2, model=dict(items=["native_system"], presentation=dict(
        ball_transparency=75, fracture_color="Magenta", wall_transparency=85,
        align_fractures=True, center_model_x=0)),
        panels=[dict(id="stress", curves=[dict(id="s", x="axial_strain", y="axial_stress",
            mode="table", y_unit="MPa", x_sign="compression_positive", y_sign="compression_positive")]),
            dict(id="damage", curves=[dict(id="t", x="axial_strain", y=pb.KEYS[1], mode="history"),
                                       dict(id="sh", x="axial_strain", y=pb.KEYS[2], mode="history")])],
        layout=dict(kind="native_3d_slots", model_projection="preserve_source", preset="model-with-bottom-row",
                    shared_x_range=[0, .03]), style=copy.deepcopy(native.DEFAULT_STYLE), plot_name="pb_ucs")


def test_registered_loading_plan_collects_seven_histories_and_patches_only_execution_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "REGISTRY", tmp_path / "registry")
    original = (rock.OFFICIAL / "fracture.fis").read_bytes()
    plan = rock.build_loading_plan(start_mode="baseline", work_dir=str(tmp_path), cycle_limit=60000)
    assert plan["event_budget"] == 200000
    assert plan["projected_history_points"] == 42014 < plan["history_point_budget"]
    assert set(plan["monitor_bindings"]) == set(rock.monitor_bindings()) | set(pb.KEYS)
    assert m.load_plan(plan["plan_id"]) == plan
    assert (rock.OFFICIAL / "fracture.fis").read_bytes() == original
    patched = (Path(plan["run_dir"]) / "fracture.fis").read_text(encoding="utf-8")
    assert "mode = entries(2)" in patched and patched.count("global zmin = domain.min.z()") == 1
    assert plan["collector_kind"] == pb.NATIVE_KIND and "fracture.prop(fnew,'mode_raw') = mode" in patched
    assert "global zmax = domain.max.z()" in patched
    entry = Path(plan["solve_script"]).read_text(encoding="utf-8")
    for name in ("pb_event_provider", "rocktesting_adapter", "module_engine", "native_plot_verification", "native_3d_plot", "softbonded_runtime"):
        assert "importlib.reload(" + name + ")" in entry
    assert resolve_request(plan, request())["spec"] is not None
    registry = m.read_json(m.REGISTRY / (plan["plan_id"] + ".json"))
    assert str(Path(pb.__file__).resolve()) in registry["pins"]
    # Python-based windows remain ineligible for native continuation.
    plan["collector_kind"] = "python_event"
    monkeypatch.setattr(m, "load_plan", lambda *a, **k: plan)
    monkeypatch.setattr(m, "completed_checkpoint", lambda *a: (None, dict(
        loading_ledger={}, stop_reason="cycle_budget_exhausted")))
    with pytest.raises(m.ModuleError) as caught:
        rock.build_loading_plan(start_mode="resume", checkpoint=plan["plan_id"], work_dir=str(tmp_path))
    assert caught.value.code == "pb_window_resume_unsupported"


def native_context(plan):
    source = '''plot create
plot clear
plot view projection perspective magnification 1 center (0.038508933,-.001,-.009) eye (0.038508933,-.23,-.003) roll 0
plot item create ball shape ball map axis xyz rotate (0,0,0) translate (0,0,0) scale (1,1,1) transparency 0
plot item create fracture shape fracture color-by text-attribute 'dfn name' color-options named maximum-names 30 name-controls true colors global off clear label 'crack_tension' active on color 'seagreen' label 'crack_shear' active on color 'red' label 'crack' active on color 'pink' map axis xyz rotate (0,0,0) translate (0.1,0,0) scale (1,1,1) transparency 0
'''
    bindings = {k: dict(b, registered=True, samples=[[10, 0], [20, 1]]) for k,b in plan["monitor_bindings"].items()}
    bindings["axial_stress"]["samples"] = [[10, -1e6], [20, -2e6]]
    bindings["axial_strain"]["samples"] = [[10, -.01], [20, -.02]]
    return dict(product="pfc3d", dimension="3d", version="9.0", stage=plan["stage_id"],
        bindings=bindings, native_source_profile=rock.PROFILE, source_native=source, reviewed_source_native=source,
        source_plot=dict(name="system", available=True), assembly=dict(dimension="3d", camera={"source":True}, source_item_count=3))


def test_mpa_table_two_dynamic_pb_series_and_declared_model_presentation(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "REGISTRY", tmp_path / "registry")
    plan = rock.build_loading_plan(start_mode="baseline", work_dir=str(tmp_path), cycle_limit=60000)
    context = native_context(plan)
    spec = request()
    compiled = native.compile_composition(spec, context, profile=rock.PROFILE)
    commands = compiled["commands"]
    assert any("item modify 1 transparency 75" in c for c in commands)
    assert any("item create wall transparency 85" in c for c in commands)
    assert any("item modify 2 map axis xyz rotate (0,0,0) translate (0,0,0) scale (1,1,1)" in c for c in commands)
    assert any("view center (0,-.001,-.009) eye (0,-.23,-.003)" in c for c in commands)
    assert any("color 'magenta'" in command for command in commands)
    assert not any("color 'Magenta'" in command for command in commands)
    assert len(compiled["resources"]["creates_tables"]) == 1
    damage = next(c for c in commands if "item create chart-history" in c)
    assert "history 'pb_window_2' reversed-x on reversed-y off" in damage
    assert "history 'pb_window_3' reversed-x on reversed-y off" in damage
    assert damage.index("color 'blue'") < damage.index("color 'red'")
    assert compiled["panels"][0]["item_index"] == 4 and compiled["panels"][1]["item_index"] == 5
    expected = build_expected_native_plot(spec, context)
    assert expected["status"] == "ready", expected
    assert expected["charts"][0]["kind"] == "chart-table"
    assert expected["charts"][1]["vs"] == "2"
    signature = expected["model_signature"]
    assert signature["view"][signature["view"].index("center")+1].startswith("(0,")
    ball, fracture = signature["items"]
    assert fracture[fracture.index("map"):fracture.index("map")+9] == ball[ball.index("map"):ball.index("map")+9]
    assert fracture.count("magenta") == 3
    # Source camera and coordinates remain immutable inputs to the independent expectations.
    assert canonical_model_signature(context["source_native"]) != signature
    spec["model"]["presentation"]["wall_transparency"] = 101
    with pytest.raises(ValueError, match="Transparency"):
        native.compile_composition(spec, context, profile=rock.PROFILE)

def test_history_registration_failure_closes_and_persists_installed_collector(tmp_path, monkeypatch):
    from itasca_personal import module_engine
    engine = Engine()
    engine.contact = SimpleNamespace(list=lambda: [Contact()])
    original = engine.command
    def command(text):
        if "fish history name 'pb_window_3'" in text:
            raise ValueError("fixture history registration failure")
        if text.startswith("[global " + pb.TOKEN):
            original(text)
    engine.command = command
    monkeypatch.setattr(rock, "loading_identity", lambda *a, **k: {})
    monkeypatch.setattr(rock, "inspect_loading_baseline", lambda *a, **k: {})
    monkeypatch.setattr(module_engine, "_loading_callback_registry", lambda *a, **k: {})
    plan = dict(run_dir=str(tmp_path), plan_id="plan", stage_id="stage", start_mode="baseline",
        initialization_commands="source", history_interval=10, event_window=IDENTITY, event_budget=30,
        event_artifact=str(tmp_path / "pb-events.json"))
    plan["monitor_bindings"] = pb.bindings(plan)
    with pytest.raises(ValueError, match="registration failure"):
        module_engine._solve_rock_loading(engine, plan, {}, lambda *a, **k: None)
    assert not engine.callbacks
    artifact = json.loads(Path(plan["event_artifact"]).read_text(encoding="utf-8"))
    assert artifact["close_reason"] == "failed_before_loading_boundary"
    assert artifact["counts"] == dict.fromkeys(pb.KEYS, 0)


@pytest.mark.parametrize("failure", ["command", "callback"])
def test_partial_install_failure_is_invalidated_and_callback_removed(failure):
    engine = Engine()
    if failure == "command":
        original = engine.command
        def command(text):
            original(text)
            raise ValueError("fixture partially initialized globals")
        engine.command = command
    else:
        def set_callback(*args):
            engine.callbacks.append(args)
            raise ValueError("fixture partially registered callback")
        engine.set_callback = set_callback
    collector = pb.Window(engine, IDENTITY)
    with pytest.raises(ValueError, match="fixture"):
        collector.install()
    assert not engine.callbacks and not collector.active
    assert collector.failure_packet["state"] == "invalidated"
    assert json.loads(engine.fish.get(pb.PACKET))["close_reason"] == "installation_failed"
    with pytest.raises(ValueError):
        pb.read_closed(engine, {"event_window": IDENTITY})


def test_official_callback_audit_precedes_python_event_install_and_is_not_repeated(tmp_path, monkeypatch):
    from itasca_personal import module_engine, softbonded_runtime
    trace = []
    engine = Engine()
    engine.contact = SimpleNamespace(list=lambda: [Contact()])
    engine.command = lambda text: trace.append("history" if text.startswith("fish history") else "command")
    monkeypatch.setattr(rock, "loading_identity", lambda *a, **k: {})
    monkeypatch.setattr(rock, "inspect_loading_baseline", lambda *a, **k: {})
    def registry(*args):
        trace.append("native_callback_audit")
        return {"add_crack_registration_count": 1}
    monkeypatch.setattr(module_engine, "_loading_callback_registry", registry)
    class Collector:
        active = False
        start_cycle = 10
        def __init__(self, *a, **k): pass
        def install(self):
            trace.append("python_event_install")
            self.active = True
        def close(self, reason):
            trace.append("collector_close")
            self.active = False
            return {"state":"closed", "close_reason":reason}
    monkeypatch.setattr(pb, "Window", Collector)
    def state(*a, **k):
        trace.append("initial_state")
        return {"cycle":10, "observed_points":0}
    monkeypatch.setattr(module_engine, "_state", state)
    def histories(*a, **k):
        raise ValueError("fixture stops after initial state")
    monkeypatch.setattr(softbonded_runtime, "_registry", histories)
    plan = dict(run_dir=str(tmp_path), plan_id="plan", stage_id="stage", start_mode="baseline",
        initialization_commands="source", history_interval=10, event_window=IDENTITY, event_budget=30,
        event_artifact=str(tmp_path / "pb-events.json"))
    plan["monitor_bindings"] = pb.bindings(plan)
    with pytest.raises(ValueError, match="stops after initial state"):
        module_engine._solve_rock_loading(engine, plan, {}, lambda name, **k: trace.append(name))
    assert trace.count("native_callback_audit") == 1
    expected = ["callback_registry.enter", "native_callback_audit", "callback_registry.done",
        "collector.install.enter", "python_event_install", "collector.install.done",
        "history_registration.done", "initial_state", "initial_state.done", "history_registry.enter", "collector_close"]
    assert [entry for entry in trace if entry in expected] == expected
    assert trace.count("history") == 4
    assert trace.index("collector.install.done") < trace.index("history") < trace.index("history_registration.done")


def native_fixture(length=4, mode=1, mode_type=1):
    engine = Engine()
    items = []
    engine.dfn = SimpleNamespace(fracture=SimpleNamespace(list=lambda: items, count=lambda: len(items)))
    # No Python bond_break registration/removal is permitted on this route.
    engine.set_callback = lambda *a: pytest.fail("native collector registered Python callback")
    engine.remove_callback = lambda *a: pytest.fail("native collector removed Python callback")
    def command(text):
        engine.values.update({pb.TOKEN:"window", pb.PACKET:"", **dict.fromkeys(pb.KEYS,0),
            "pb_window_error":"", "pb_window_event_budget":30, "pb_window_active":1})
    engine.command = command
    identity = {**IDENTITY, "collector_kind":pb.NATIVE_KIND}
    collector = pb.NativeFishWindow(engine, identity, event_budget=30).install()
    collector.four_boundary = None  # This fixture models the existing schema-1 prefix.
    values = dict(window="window", schema=1, index=1, cycle=10, contact_id=42, payload_length=length,
        mode_type=mode_type, mode_present=length>=2, mode_raw=mode, strength_present=length>=3,
        strength_raw=1000., energy_present=length>=4, energy_raw=.02, state=mode, model="linearpbond")
    props = {"itasca_pb_"+key:value for key,value in values.items()}
    props.update(mode_raw=mode, failure_strength=values["strength_raw"], bond_energy=values["energy_raw"], step=values["cycle"])
    fracture = SimpleNamespace(props=lambda: props, id=lambda: 101, dfn=lambda: pytest.fail("classification read a DFN name"))
    return engine, collector, identity, items, fracture, props


@pytest.mark.parametrize("length,mode,mode_type,category", [(4,1,1,"tension"),(4,2,1,"shear"),(4,3,1,"unknown"),(4,1.,2,"unknown"),(1,0,1,"unknown"),(2,1,1,"tension"),(3,2,1,"shear")])
def test_native_fish_payload_roundtrip_compact_packet_and_missing_diagnostics(length, mode, mode_type, category):
    engine, collector, identity, items, fracture, props = native_fixture(length,mode,mode_type)
    items.append(fracture)
    engine.values.update({pb.KEYS[0]:1, "pb_bond_break_"+category:1})
    packet = collector.close("loading_boundary")
    assert packet["events"][0]["category"] == category
    assert packet["events"][0]["payload_length"] == length
    if length < 3:
        assert packet["events"][0]["failure_strength_pa"]["status"] == "missing_or_invalid"
    if length < 4:
        assert packet["events"][0]["bond_strain_energy_j"]["status"] == "missing_or_invalid"
    compact = json.loads(engine.fish.get(pb.PACKET))
    assert "events" not in compact and compact["event_count"] == 1
    plan = dict(event_window=identity,event_budget=30,collector_kind=pb.NATIVE_KIND)
    assert pb.read_closed(engine,plan) == packet
    assert engine.fish.get("pb_window_active") == 0


def test_native_zero_window_has_no_fabricated_events_and_rejects_restored_window():
    engine, collector, identity, items, fracture, props = native_fixture()
    packet = collector.close("zero_window")
    assert packet["events"] == [] and packet["counts"] == dict.fromkeys(pb.KEYS,0)
    assert pb.read_closed(engine,dict(event_window=identity,event_budget=30,collector_kind=pb.NATIVE_KIND)) == packet
    with pytest.raises(ValueError, match="fresh baseline"):
        pb.NativeFishWindow(engine,identity).install()


@pytest.mark.parametrize("corruption", ["missing", "window", "index", "count", "classification"])
def test_native_corrupt_payload_fails_closed_without_reading_dfn_labels(corruption):
    engine, collector, identity, items, fracture, props = native_fixture()
    items.append(fracture)
    engine.values.update({pb.KEYS[0]:1, pb.KEYS[1]:1})
    if corruption == "missing": del props["itasca_pb_strength_raw"]
    elif corruption == "window": props["itasca_pb_window"] = "older_window"
    elif corruption == "index": props["itasca_pb_index"] = 2
    elif corruption == "count": engine.values.update({pb.KEYS[0]:0, pb.KEYS[1]:0})
    else: engine.values.update({pb.KEYS[1]:0,pb.KEYS[2]:1})
    with pytest.raises(ValueError): collector.close("bad_window")
    assert collector.failure_packet["state"] == "invalidated" and not collector.active
    with pytest.raises(ValueError):
        pb.read_closed(engine,dict(event_window=identity,event_budget=30,collector_kind=pb.NATIVE_KIND))


def test_native_fish_source_schema_and_existing_geometry_logic_are_preserved():
    source = (rock.OFFICIAL/"fracture.fis").read_text(encoding="utf-8-sig").replace("entries(3)","entries(2)",1)
    generated = pb.native_fracture_source(source)
    assert "if type(entries) # 5 then" in generated
    assert "array.size(entries,1)" in generated
    assert generated.index("if payload_length >= 4 then") < generated.index("native_energy = entries(4)")
    assert "if type(mode) = 1 then" in generated and "else if mode = 2 then" in generated
    assert "if payload_length # 4 then" in generated
    assert generated.index("if payload_length # 4 then") < generated.index("native_strength = entries(3)")
    assert generated.count("fracture.prop(fnew,")==5
    for key in ("mode_raw","failure_strength","bond_energy","step","age"):
        assert "fracture.prop(fnew,'"+key+"')" in generated
    assert "fracture.prop(fnew,'itasca_pb_" not in generated
    for original_geometry in ("frac_pos   = contact.pos(contact)", "math.dip.from.normal(norm)",
        "math.ddir.from.normal(norm)", "fracture.create(dfn,arg)", "fragment compute", "fracture.pos(frac) = pos"):
        assert original_geometry in generated
    assert "set_callback" not in generated and "remove_callback" not in generated


def test_native_raw_boundary_is_saved_before_payload_postprocessing_failure(tmp_path, monkeypatch):
    import re
    from itasca_personal import module_engine, softbonded_runtime, gui_plot
    trace = []
    step = [10]
    engine = SimpleNamespace(cycle=lambda: step[0], contact=SimpleNamespace(list=lambda:[Contact()]))
    def command(text):
        if text.startswith("model update-interval "): trace.append(text)
        if text.startswith("model cycle "): step[0] += int(text.split()[-1])
        if text.startswith("model save "):
            path=Path(re.findall("'([^']+)'",text)[-1]);path.write_bytes(b"physical boundary fixture")
            trace.append(path.name)
    engine.command = command
    monkeypatch.setattr(rock,"loading_identity",lambda *a,**k:{})
    monkeypatch.setattr(rock,"inspect_loading_baseline",lambda *a,**k:{})
    monkeypatch.setattr(module_engine,"_loading_callback_registry",lambda *a,**k:{"add_crack_registration_count":1})
    monkeypatch.setattr(module_engine,"_state",lambda *a,**k:{"cycle":step[0],"observed_points":0})
    monkeypatch.setattr(softbonded_runtime,"_registry",lambda *a,**k:{})
    monkeypatch.setattr(gui_plot,"present_engine_plot",lambda *a,**k:{"name":"system"})
    class NativeCollector:
        active=False
        start_cycle=10
        def __init__(self,*a,**k):pass
        def install(self): self.active=True
        def freeze(self): trace.append("native_frozen")
        def close(self,*a,**k):
            trace.append("payload_read")
            self.active=False
            assert (tmp_path/"loading-boundary-unverified.sav").is_file()
            raise ValueError("fixture payload postprocessing failed")
    monkeypatch.setattr(pb,"NativeFishWindow",NativeCollector)
    plan=dict(run_dir=str(tmp_path),plan_id="plan",stage_id="stage",start_mode="baseline",
        initialization_commands="source",history_interval=10,event_window=IDENTITY,event_budget=30,
        event_artifact=str(tmp_path/"pb-events.json"),collector_kind=pb.NATIVE_KIND,cycle_limit=1,
        stage_clock_seconds=600,history_point_budget=50000,checkpoint_path=str(tmp_path/"loading.sav"),display_update_interval=1000)
    plan["monitor_bindings"]=pb.bindings(plan)
    receipt={}
    with pytest.raises(ValueError,match="postprocessing failed"):
        module_engine._solve_rock_loading(engine,plan,receipt,lambda *a,**k:None)
    assert trace.index("native_frozen") < trace.index("loading-boundary-unverified.sav") < trace.index("payload_read")
    assert receipt["unverified_physical_boundary"]["classification_verified"] is False
    assert receipt["unverified_physical_boundary"]["not_final_checkpoint"] is True
    assert not (tmp_path/"loading.sav").exists()

    assert "model update-interval 1000" in trace and trace[-1]=="model update-interval 100"
    assert receipt["display_update_policy"]["restored"] is True


@pytest.mark.parametrize("field,value", [("mode_type",3),("mode_type",9),("schema",True),("schema",1.0)])
def test_native_metadata_type_corruption_cannot_masquerade_as_valid_mode_or_schema(field,value):
    engine,collector,identity,items,fracture,props=native_fixture()
    props["itasca_pb_"+field]=value
    items.append(fracture)
    engine.values.update({pb.KEYS[0]:1,pb.KEYS[1]:1})
    with pytest.raises(ValueError): collector.close("corrupt_type")
    assert collector.failure_packet["state"] == "invalidated"


def test_native_unrecognized_type_preserves_raw_diagnostic_and_is_unknown():
    engine,collector,identity,items,fracture,props=native_fixture(mode=1,mode_type=99)
    items.append(fracture)
    engine.values.update({pb.KEYS[0]:1,pb.KEYS[3]:1})
    packet=collector.close("unknown_type")
    assert packet["events"][0]["category"] == "unknown"
    assert packet["events"][0]["mode_raw"] == {"native_type":99,"raw":1}
    assert pb.read_closed(engine,dict(event_window=identity,event_budget=30,collector_kind=pb.NATIVE_KIND)) == packet


@pytest.mark.parametrize("length,mode,expected", [(4,1,True),(4,2,True),(3,1,False),(2,2,False),(4,3,False)])
def test_ucs_completion_requires_zero_unknown_and_complete_native_fields(length,mode,expected):
    engine,collector,identity,items,fracture,props=native_fixture(length,mode)
    items.append(fracture)
    category="tension" if mode==1 else "shear" if mode==2 else "unknown"
    engine.values.update({pb.KEYS[0]:1,"pb_bond_break_"+category:1})
    packet=collector.close("diagnostic_window")
    if expected: pb.validate_ucs_payload(packet)
    else:
        with pytest.raises(ValueError,match="UCS native PB completion"):
            pb.validate_ucs_payload(packet)


def test_native_readable_payload_aliases_are_persistent_and_verified():
    engine,collector,identity,items,fracture,props=native_fixture()
    items.append(fracture)
    engine.values.update({pb.KEYS[0]:1,pb.KEYS[1]:1})
    props["step"]=99
    with pytest.raises(ValueError,match="alias_mismatch"):
        collector.close("corrupt_alias")
    source=(rock.OFFICIAL/"fracture.fis").read_text(encoding="utf-8-sig").replace("entries(3)","entries(2)",1)
    generated=pb.native_fracture_source(source)
    for alias in ("mode_raw","failure_strength","bond_energy","step"):
        assert "fracture.prop(fnew,'"+alias+"')" in generated



def test_native_same_window_continuation_preserves_payload_origin_counters_and_prefix(tmp_path):
    import hashlib
    engine,original,identity,items,fracture,props=native_fixture()
    items.append(fracture)
    engine.values.update({pb.KEYS[0]:1,pb.KEYS[1]:1})
    first=original.close("clock_budget_exhausted")
    artifact=tmp_path/"prior-pb-events.json"
    artifact.write_text(json.dumps(first),encoding="utf-8")
    plan=dict(start_mode="resume",collector_kind=pb.NATIVE_KIND,event_window=identity,event_budget=30,
        resume_proof={"engine_pid":os.getpid()},resume_event_artifact={"path":str(artifact),"sha256":hashlib.sha256(artifact.read_bytes()).hexdigest()})
    continuation=pb.NativeFishWindow(engine,identity,event_budget=30).reopen(plan)
    assert continuation.start_cycle==first["start_cycle"]==10
    assert engine.fish.get(pb.KEYS[0])==1 and engine.fish.get("pb_window_active")==1
    assert engine.fish.get(pb.PACKET)==""
    second_props=copy.deepcopy(props)
    second_props.update(itasca_pb_index=2,itasca_pb_cycle=20,step=20,itasca_pb_mode_raw=2,mode_raw=2,itasca_pb_state=2)
    items.append(SimpleNamespace(props=lambda:second_props,id=lambda:102))
    engine.cycle=lambda:20
    engine.values.update({pb.KEYS[0]:2,pb.KEYS[2]:1})
    after=continuation.close("official_postpeak_stop")
    assert after["events"][:1]==first["events"]
    assert [event["event_index"] for event in after["events"]]==[1,None]
    assert after["events"][1]["payload_schema"]==2
    assert after["start_cycle"]==10 and after["end_cycle"]==20
    assert after["window_id"]==first["window_id"]
    assert pb.read_closed(engine,plan)==after


@pytest.mark.parametrize("corruption",["pid","payload","prefix"])
def test_native_continuation_rejects_identity_or_payload_prefix_drift(tmp_path,corruption):
    import hashlib
    engine,original,identity,items,fracture,props=native_fixture()
    items.append(fracture)
    engine.values.update({pb.KEYS[0]:1,pb.KEYS[1]:1})
    first=original.close("clock_budget_exhausted")
    artifact=tmp_path/"prior.json";artifact.write_text(json.dumps(first),encoding="utf-8")
    plan=dict(start_mode="resume",collector_kind=pb.NATIVE_KIND,event_window=identity,event_budget=30,
        resume_proof={"engine_pid":os.getpid()},resume_event_artifact={"path":str(artifact),"sha256":hashlib.sha256(artifact.read_bytes()).hexdigest()})
    if corruption=="pid": plan["resume_proof"]["engine_pid"]=-1
    if corruption=="payload": props.update(itasca_pb_strength_raw=1234.,failure_strength=1234.)
    continuation=pb.NativeFishWindow(engine,identity,event_budget=30)
    if corruption!="prefix":
        with pytest.raises(ValueError): continuation.reopen(plan)
    else:
        continuation.reopen(plan)
        props.update(itasca_pb_strength_raw=1234.,failure_strength=1234.)
        with pytest.raises(ValueError,match="payload prefix"):
            continuation.close("later_boundary")

def test_native_resume_plan_binds_original_window_and_only_remaining_stage_budget(tmp_path,monkeypatch):
    actual_load_plan=m.load_plan
    parent_dir=tmp_path/"parent";parent_dir.mkdir()
    artifact=parent_dir/"pb-events.json";artifact.write_text("{}",encoding="utf-8")
    sav=parent_dir/"loading.sav";sav.write_bytes(b"certified fixture SAV")
    parent=dict(adapter="rocktesting3d",code_stage="loading_stop",collector_kind=pb.NATIVE_KIND,
        event_window={**IDENTITY,"collector_kind":pb.NATIVE_KIND},event_budget=200000,plan_id="a"*24,
        plan_path=str(parent_dir/"plan.json"),run_dir=str(parent_dir),checkpoint_path=str(sav))
    Path(parent["plan_path"]).write_text(json.dumps(parent),encoding="utf-8")
    receipt=dict(stop_reason="clock_budget_exhausted",loading_ledger=dict(cumulative_cycles=38888,
        warmup_completed=1000,elapsed_seconds=614.,trial_plan_id=parent["plan_id"]),
        tracked_execution_proof=dict(instance_id="certified-instance",engine_pid=20168),
        after=dict(event_window=dict(state="closed",collector_kind=pb.NATIVE_KIND,start_cycle=3603),
            histories={key:{"samples":[[42490,1]]} for key in list(rock.monitor_bindings())+list(pb.KEYS)}),
        event_artifact=dict(path=str(artifact),sha256=m.digest(artifact)))
    m.completed_receipt_path(parent).write_text(json.dumps(receipt),encoding="utf-8")
    monkeypatch.setattr(m,"REGISTRY",tmp_path/"registry")
    monkeypatch.setattr(m,"load_plan",lambda *a,**k:copy.deepcopy(parent))
    monkeypatch.setattr(m,"completed_checkpoint",lambda *a,**k:(None,copy.deepcopy(receipt)))
    continued=rock.build_loading_plan(start_mode="resume",checkpoint=parent["plan_id"],work_dir=str(tmp_path/"continuations"),cycle_limit=21112)
    assert continued["event_window"]==parent["event_window"]
    assert continued["resume_state"]==receipt["after"] and continued["resume_proof"]==receipt["tracked_execution_proof"]
    assert continued["stage_clock_seconds"]==3600 and continued["stage_cycle_limit"]==60000
    assert continued["display_update_interval"]==1000 and continued["display_update_restore_interval"]==100
    assert continued["resume_ledger"]["cumulative_cycles"]+continued["cycle_limit"]==60000
    assert continued["baseline"]==str(sav) and continued["resume_event_artifact"]==receipt["event_artifact"]
    with pytest.raises(m.ModuleError) as caught:
        rock.build_loading_plan(start_mode="resume",checkpoint=parent["plan_id"],work_dir=str(tmp_path/"too-many"),cycle_limit=21113)
    assert caught.value.code=="stage_budget_exceeded"

    monkeypatch.setattr(m,"load_plan",actual_load_plan)
    monkeypatch.setenv("ITASCA_MCP_BRIDGE_URL","http://127.0.0.1:9012")
    script=Path(continued["solve_script"])
    admission=m.admission(script,script.read_text(encoding="utf-8"),reserve_hops=False)
    assert admission["resume_native_attached"] is True
    assert admission["resume_same_instance"]==receipt["tracked_execution_proof"]
    assert admission["resume_requires_fresh_instance"] is False



def test_four_mixed_events_retain_legacy_prefix_without_fabricating_metadata(tmp_path):
    import hashlib
    engine,original,identity,items,fracture,props=native_fixture()
    items.append(fracture)
    engine.values.update({pb.KEYS[0]:1,pb.KEYS[1]:1})
    first=original.close("clock_budget_exhausted")
    artifact=tmp_path/"prior.json";artifact.write_text(json.dumps(first),encoding="utf-8")
    boundary=dict(window_id=identity["window_id"],cycle=10,previous_max_fracture_id=101,previous_event_count=1)
    plan=dict(start_mode="resume",collector_kind=pb.NATIVE_KIND,event_window=identity,event_budget=30,
        resume_proof={"engine_pid":os.getpid()},four_event_boundary=boundary,
        resume_event_artifact=dict(path=str(artifact),sha256=hashlib.sha256(artifact.read_bytes()).hexdigest()))
    continuation=pb.NativeFishWindow(engine,identity,event_budget=30).reopen(plan)
    minimal=dict(age=1.,mode_raw=2,failure_strength=2000.,bond_energy=.03,step=20)
    items.append(SimpleNamespace(props=lambda:minimal,id=lambda:102))
    engine.cycle=lambda:20;engine.values.update({pb.KEYS[0]:2,pb.KEYS[2]:1})
    final=continuation.close("official_postpeak_stop")
    assert final["events"][:1]==first["events"]
    event=final["events"][1]
    assert event["payload_schema"]==2 and event["category"]=="shear"
    for key in ("contact_id","event_index","payload_length","native_mode_type","pb_state_at_callback"):
        assert event[key] is None
    pb.validate_ucs_payload(final)
    assert pb.read_closed(engine,plan)==final


@pytest.mark.parametrize("corruption",["missing","old_id","cycle","partial_metadata"])
def test_four_payload_requires_complete_fields_and_certified_continuation_range(corruption):
    minimal=dict(age=1.,mode_raw=1,failure_strength=2000.,bond_energy=.03,step=20)
    fid=102
    if corruption=="missing": del minimal["bond_energy"]
    if corruption=="old_id": fid=101
    if corruption=="cycle": minimal["step"]=9
    if corruption=="partial_metadata":
        minimal["itasca_pb_schema"]=1
        fid=101
    engine=SimpleNamespace(dfn=SimpleNamespace(fracture=SimpleNamespace(list=lambda:[SimpleNamespace(props=lambda:minimal,id=lambda:fid)])))
    plan=dict(event_window=IDENTITY,event_budget=30,four_event_boundary=dict(window_id="window",cycle=10,previous_max_fracture_id=101,previous_event_count=1))
    with pytest.raises(ValueError): pb.native_events(engine,plan,dict(event_count=1,end_cycle=20))



def test_four_mixed_reader_accepts_global_registered_legacy_keys_with_zero_defaults(tmp_path):
    import hashlib
    engine,original,identity,items,fracture,props=native_fixture()
    items.append(fracture);engine.values.update({pb.KEYS[0]:1,pb.KEYS[1]:1})
    first=original.close("old_boundary")
    artifact=tmp_path/"old.json";artifact.write_text(json.dumps(first),encoding="utf-8")
    boundary=dict(window_id="window",cycle=10,previous_max_fracture_id=101,previous_event_count=1)
    plan=dict(start_mode="resume",collector_kind=pb.NATIVE_KIND,event_window=identity,event_budget=30,four_event_boundary=boundary,
        resume_proof={"engine_pid":os.getpid()},resume_event_artifact=dict(path=str(artifact),sha256=hashlib.sha256(artifact.read_bytes()).hexdigest()))
    continuation=pb.NativeFishWindow(engine,identity,event_budget=30).reopen(plan)
    # PFC props() supplies all registered old names even when this fracture
    # received only four new raw fields. Legacy values are defaults, not data.
    four={"itasca_pb_"+field:0 for field in pb.NATIVE_FIELDS}
    four.update(age=1.,mode_raw=2,failure_strength=4000.,bond_energy=.006,step=20)
    items.append(SimpleNamespace(props=lambda:four,id=lambda:102))
    engine.cycle=lambda:20;engine.values.update({pb.KEYS[0]:2,pb.KEYS[2]:1})
    packet=continuation.close("already_solved_boundary")
    assert packet["events"][:1]==first["events"]
    event=packet["events"][1]
    assert event["payload_schema"]==2 and event["category"]=="shear"
    assert event["bond_strain_energy_j"]["raw"]==.006 and event["contact_id"] is None
    assert pb.read_closed(engine,plan)==packet


@pytest.mark.parametrize("schema,window",[(1,"wrong_window"),(True,"window"),(1.,"window"),(1,0)])
def test_invalid_legacy_marker_cannot_fall_back_to_four(schema,window):
    props={"itasca_pb_"+field:0 for field in pb.NATIVE_FIELDS}
    props.update(itasca_pb_schema=schema,itasca_pb_window=window,mode_raw=1,failure_strength=10.,bond_energy=.1,step=20)
    engine=SimpleNamespace(dfn=SimpleNamespace(fracture=SimpleNamespace(list=lambda:[SimpleNamespace(props=lambda:props,id=lambda:101)])))
    plan=dict(event_window=IDENTITY,event_budget=30,four_event_boundary=dict(window_id="window",cycle=10,previous_max_fracture_id=101,previous_event_count=1))
    with pytest.raises(ValueError,match="identity_mismatch"):
        pb.native_events(engine,plan,dict(event_count=1,end_cycle=20))



def test_four_creation_range_overrides_inherited_nonzero_legacy_metadata():
    inherited={"itasca_pb_"+field:0 for field in pb.NATIVE_FIELDS}
    inherited.update(itasca_pb_schema=1,itasca_pb_window="window",itasca_pb_index=377,
        itasca_pb_cycle=28081,itasca_pb_contact_id=180550,itasca_pb_energy_raw=.005036897,
        mode_raw=1,failure_strength=1234.,bond_energy=.006153671,step=42771,age=1.)
    engine=SimpleNamespace(dfn=SimpleNamespace(fracture=SimpleNamespace(list=lambda:[SimpleNamespace(props=lambda:inherited,id=lambda:6941)])))
    plan=dict(event_window=IDENTITY,event_budget=200000,four_event_boundary=dict(window_id="window",cycle=42770,
        previous_max_fracture_id=6940,previous_event_count=6940))
    event=pb.native_events(engine,plan,dict(event_count=1,end_cycle=42888))[0]
    assert event["payload_schema"]==2 and event["cycle"]==42771
    assert event["contact_id"] is None and event["event_index"] is None
    assert event["bond_strain_energy_j"]["raw"]==.006153671



def test_postsolve_finalizer_has_no_physical_advance_or_restore_commands():
    import ast,inspect
    tree=ast.parse(inspect.getsource(rock.finalize_current))
    command_literals=[]
    for node in ast.walk(tree):
        if isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute) and node.func.attr=="command":
            command_literals.extend(n.value for arg in node.args for n in ast.walk(arg) if isinstance(n,ast.Constant) and isinstance(n.value,str))
    assert command_literals
    assert not any("model cycle" in text or "model solve" in text or "model restore" in text or "project restore" in text for text in command_literals)
    assert any("model save" in text for text in command_literals)
