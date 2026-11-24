"""IT28 bounded source/profile/admission regressions; fake data is not GUI evidence."""

import asyncio
import copy
from types import SimpleNamespace

import pytest
from fastmcp import Client, FastMCP

from itasca_personal import module_capabilities, module_manifest, module_runtime
from itasca_personal import native_3d_plot, rocktesting_adapter as adapter
from itasca_personal.native_plot_verification import build_expected_native_plot


def source_fixture():
    bindings = adapter.monitor_bindings()
    bindings = {k: dict(v, samples=[[10.0, -1.0], [20.0, -2.0]], registered=True) for k, v in bindings.items()}
    source = "plot view projection perspective eye (1,2,3)\nplot item create ball color-by fragment\nplot item create fracture map translate (0.1,0,0)\n"
    context = dict(product="pfc3d", dimension="3d", version="9.0", stage="parallel_bonded_ucs", run_id="a"*24,
                   cycle=42887, bindings=bindings, native_source_profile=adapter.PROFILE,
                   source_native=source, reviewed_source_native=source,
                   source_plot=dict(name="system", available=True),
                   assembly=dict(dimension="3d", camera={"eye": [1,2,3]}, source_item_count=3, native_item_kinds=[{}, {}, {}]))
    request = dict(schema_version=2, plot_name="two", model=dict(items=["native_system"]),
                   style=copy.deepcopy(native_3d_plot.DEFAULT_STYLE),
                   layout=dict(kind="native_3d_bands", columns=1, model_projection="preserve_source"),
                   panels=[dict(id="stress", curves=[dict(id="s", x="axial_strain", y="axial_stress", mode="history")]),
                           dict(id="cracks", curves=[dict(id="c", x="axial_strain", y="bond_break_count", mode="history")])])
    return request, context


def test_shared_native_without_axes_preserves_map_and_replaces_original_chart():
    request, context = source_fixture()
    result = native_3d_plot.compile_composition(request, context, profile=adapter.PROFILE)
    commands = result["commands"]
    assert "plot 'two' item delete 1" in commands
    assert [p["item_index"] for p in result["panels"]] == [3, 4]
    assert any("history '1'" in c and "vs '2'" in c for c in commands)
    assert any("history '3'" in c and "vs '2'" in c for c in commands)
    assert not any(c.startswith(("model ", "fish ", "program ", "history ")) for c in commands)
    assert build_expected_native_plot(request, context)["status"] == "ready"
    # The strict existing SoftBonded entry does not accept this different source.
    with pytest.raises(ValueError):
        native_3d_plot.compile_composition(request, context)


@pytest.mark.parametrize("bad", ["camera", "map", "foreign_quantity", "mixed_units", "axes", "profile"])
def test_source_or_quantity_drift_rejected(bad):
    request, context = source_fixture()
    if bad == "camera": context["source_native"] = context["source_native"].replace("(1,2,3)", "(2,2,3)")
    if bad == "map": context["source_native"] = context["source_native"].replace("(0.1,0,0)", "(0,0,0)")
    if bad == "foreign_quantity": request["panels"][0]["curves"][0]["y"] = "softbonded.stress.zz"
    if bad == "mixed_units": request["panels"][0]["curves"].append(dict(id="bad", x="axial_strain", y="bond_break_count"))
    if bad == "axes":
        context["source_native"] += "plot item create axes screen 10 10\n"
        context["reviewed_source_native"] = context["source_native"]
    if bad == "profile": context["native_source_profile"] = "other"
    with pytest.raises(ValueError):
        native_3d_plot.compile_composition(request, context, profile=adapter.PROFILE)


def fake_engine():
    values = dict(sample_height=0.08, cross_sectional_area=0.0014286615654471502, crack_num=9318,
                  peak_stress=101079302.2541464, vertical_direction=3)
    ball = SimpleNamespace(id=lambda: 1, pos=lambda: (0,0,0), radius=lambda: 0.001, vel=lambda: (0,0,0))
    walls = [SimpleNamespace(id=lambda i=i:i, pos=lambda:(0,0,0), disp=lambda:(0,0,0), force_contact=lambda:(0,0,0)) for i in (1,2)]
    engine = SimpleNamespace(dim=lambda:3, cycle=lambda:42887, ball=SimpleNamespace(list=lambda:[ball]*9582),
                             wall=SimpleNamespace(list=lambda:walls), fish=SimpleNamespace(get=values.__getitem__),
                             history=SimpleNamespace(get=lambda name:[[10, -1], [20, -2]]))
    return engine, values


def plan():
    return dict(adapter="rocktesting3d", source_branch=adapter.BRANCH, product="pfc3d", stage_id="parallel_bonded_ucs",
                selection=dict(case_id="rocktesting",dimension="3d",material="parallel_bonded",test="ucs"),
                monitor_bindings=adapter.monitor_bindings())


def test_catalog_observation_and_checkpoint_share_exact_source_reference():
    p=plan(); engine,_=fake_engine()
    state=adapter.state(engine,p)
    selected=module_capabilities.select(p,["axial_stress","axial_strain","bond_break_count"])
    for key, cap in selected.items():
        observed=module_capabilities.observe(engine,cap)
        assert observed["ok"] and observed["sampling_kind"] == "history"
        assert observed["binding"]["source_details"] == state["histories"][key]["source_details"]
        assert observed["binding"]["samples"] == state["histories"][key]["samples"]
    assert selected["axial_stress"]["component"] == "zz"


@pytest.mark.parametrize("bad", ["reference", "dimension", "empty", "misaligned", "plan"])
def test_current_state_and_original_histories_fail_closed(bad):
    p=plan(); engine,values=fake_engine()
    if bad=="reference": values["sample_height"] = 0.07
    if bad=="dimension": engine.dim=lambda:2
    if bad=="empty": engine.history.get=lambda name:[]
    if bad=="misaligned": engine.history.get=lambda name:[[11 if name=="2" else 10,-1],[20,-2]]
    if bad=="plan": p["monitor_bindings"]["axial_stress"]["component"]="yy"
    with pytest.raises(ValueError): adapter.state(engine,p)


@pytest.mark.parametrize("change", [dict(material="flatjoint"),dict(test="tension"),dict(start_mode="resume"),dict(code_stage=None)])
@pytest.mark.asyncio
async def test_normal_consumer_rejects_unapproved_stage_before_dispatch(tmp_path,change):
    server=FastMCP("IT28-rejections")
    module_runtime.register(server,asyncio.Lock())
    args=dict(action="plan",case_id="rocktesting",dimension="3d",material="parallel_bonded",test="ucs",
              code_stage="restore_import",source_checkpoint=str(adapter.CHECKPOINT),work_dir=str(tmp_path))
    args.update(change)
    async with Client(server) as client:
        result=(await client.call_tool("itasca_module_runtime",args)).structured_content
    assert not result["ok"] and result["error"]["code"]=="restore_contract_required"
    assert result["error"]["details"]["recovery"]["dispatch"]["state"]=="not_dispatched"
    assert list(tmp_path.iterdir())==[]


def test_checkpoint_path_is_fixed_not_arbitrary_sav(tmp_path):
    wrong=tmp_path/'other.sav'; wrong.write_bytes(b'not-reviewed')
    with pytest.raises(module_manifest.ModuleError,match="reviewed existing"):
        adapter.validate_checkpoint(wrong)
