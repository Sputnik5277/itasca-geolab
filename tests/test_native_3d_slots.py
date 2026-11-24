"""Parameterized native overlay layouts; synthetic exports are structure tests only."""
import copy
import math
import re
from pathlib import Path

import pytest

from itasca_personal.native_3d_plot import DEFAULT_STYLE, compile_composition
from itasca_personal.native_plot_layout import panel_regions
from itasca_personal.native_plot_verification import build_expected_native_plot, verify_native_plot

PROFILE = "rocktesting_3d_pb_ucs"
SOURCE = "plot create\nplot clear\nplot view projection perspective eye (1,2,3)\nplot item create ball map axis xyz scale (1,1,1)\nplot item create fracture map axis xyz scale (1,1,1)\n"
MEASURED_CHART = "plot item create chart-history" + (Path(__file__).parent / "fixtures/native_plot/it26-softbonded.p3dat").read_text(encoding="utf-8-sig").split("plot item create chart-history", 1)[1]


def fixture(count=2):
    bindings = {}
    for key, hist, unit, sign, values in (
        ("axial_stress", "1", "Pa", "tension_positive", [-10e6, -20e6]),
        ("axial_strain", "2", "1", "tension_positive", [-.01, -.02]),
        ("bond_break_count", "3", "count", "not_applicable", [0, 2]),
    ):
        bindings[key] = dict(history_name=hist, quantity=key, component="zz", object="wall", source="source:"+key,
                             stage="ucs", unit=unit, sign=sign, registered=True,
                             source_details={"registration_name": hist}, samples=[[10,values[0]], [20,values[1]]])
    context = dict(product="pfc3d", dimension="3d", version="9.0", stage="ucs", bindings=bindings,
                   source_native=SOURCE, reviewed_source_native=SOURCE, native_source_profile=PROFILE,
                   source_plot=dict(name="system", available=True),
                   assembly=dict(dimension="3d", camera={"eye": [1,2,3]}, source_item_count=3))
    request = dict(schema_version=2, plot_name="slots", model=dict(items=["native_system"]),
                   style=copy.deepcopy(DEFAULT_STYLE), canvas_size=[2000,1400],
                   layout=dict(kind="native_3d_slots", model_projection="preserve_source", preset="band_grid"),
                   panels=[dict(id="p"+str(i), curves=[dict(id="c"+str(i), x="axial_strain",
                           y="axial_stress" if i%2 == 0 else "bond_break_count", label="Stress" if i%2 == 0 else "Count")])
                           for i in range(count)])
    return request, context


def compile(request, context):
    return compile_composition(request, context, profile=PROFILE)


@pytest.mark.parametrize("count", [1,2,3,5,7,10])
def test_variable_chart_count_and_row_presets(count):
    request, context = fixture(count)
    result = compile(request, context)
    assert len(result["panels"]) == count
    assert len([c for c in result["commands"] if "item create chart-history" in c]) == count
    assert result["model_transform"] == "unchanged_native_xyz_camera_and_geometry_maps"
    assert "not_isolated_or_relocated" in result["layout_support"]["model_viewport"]
    request["layout"]["preset"] = "model-with-bottom-row"
    assert all(p["allocated_percent"][1] == 3 for p in compile(request, context)["panels"])


def test_two_bottom_alias_and_explicit_mapping_order():
    request, context = fixture()
    request["layout"]["preset"] = "1-top-2-bottom"
    result = compile(request, context)
    assert [p["allocated_percent"] for p in result["panels"]] == [[4,3,45,19],[51,3,45,19]]
    request["layout"].pop("preset")
    request["layout"]["slots"] = [{"panel_id":"p1", "rect":[.55,.78,.4,.19]}, {"panel_id":"p0", "rect":[.05,.03,.4,.17]}]
    assert [p["allocated_percent"] for p in compile(request, context)["panels"]] == [[5,80,40,17],[55,3,40,19]]


@pytest.mark.parametrize("rect", [[-1,0,.2,.2], [0,0,1.1,.2], [0,0,0,.2], [0,0,math.nan,.2], [True,0,.2,.2], [0,0,.001,.2], [0,0,.3,.04]])
def test_invalid_rect_rejected(rect):
    with pytest.raises(ValueError):
        panel_regions(dict(kind="native_3d_slots", model_projection="preserve_source", slots=[dict(panel_id="p",rect=rect)]), ["p"])


@pytest.mark.parametrize("kind", ["model", "chart"])
def test_overlap_requires_explicit_inset_opt_in(kind):
    layout = dict(kind="native_3d_slots", model_projection="preserve_source", slots=[dict(panel_id="a",rect=[.1,.3,.3,.3])])
    ids = ["a"]
    if kind == "chart":
        layout["slots"] = [dict(panel_id="a",rect=[.1,.01,.3,.2]), dict(panel_id="b",rect=[.2,.01,.3,.2])]
        ids.append("b")
    with pytest.raises(ValueError): panel_regions(layout, ids)
    layout["allow_inset"] = True
    assert len(panel_regions(layout, ids)) == len(ids)


def test_slot_mapping_duplicates_unknown_and_missing_rejected():
    request, _ = fixture()
    layout = request["layout"]
    layout.pop("preset")
    for slots in ([dict(panel_id="p0",rect=[0,0,.4,.2])],
                  [dict(panel_id="p0",rect=[0,0,.4,.2])]*2,
                  [dict(panel_id="p0",rect=[0,0,.4,.2]),dict(panel_id="foreign",rect=[.5,0,.4,.2])]):
        layout["slots"] = slots
        with pytest.raises(ValueError): panel_regions(layout,["p0","p1"])


def test_changing_quantities_changes_physics_not_slots_and_step_is_legal():
    request, context = fixture(3)
    before = compile(request, context)
    request["panels"][0]["curves"][0].update(x="step", y="axial_strain")
    after = compile(request, context)
    assert [p["native_percent"] for p in before["panels"]] == [p["native_percent"] for p in after["panels"]]
    assert any("item create chart-history" in cmd and "history '2'" in cmd and " vs " not in cmd for cmd in after["commands"])
    assert after["panels"][0]["y_label"] != before["panels"][0]["y_label"]
    assert after["quantity_map"]["c0"]["axes"][1]["source_sign"] == "tension_positive"
    assert after["quantity_map"]["c0"]["axes"][1]["scale"] == -1


@pytest.mark.parametrize("bad", ["mixed_y", "shared_x", "shared_sign", "conflicting_range", "invalid_range", "foreign", "unregistered", "registration", "sample_alignment"])
def test_semantic_restrictions_not_weakened(bad):
    request, context = fixture()
    request["layout"]["shared_x_range"] = [0,.02]
    if bad == "mixed_y": request["panels"][0]["curves"].append(dict(id="extra",x="axial_strain",y="bond_break_count"))
    if bad == "shared_x": request["panels"][1]["curves"][0]["x"] = "step"
    if bad == "shared_sign": request["panels"][1]["curves"][0]["x_sign"] = "tension_positive"
    if bad == "conflicting_range": request["panels"][0]["axes"] = dict(x_range=[0,.03])
    if bad == "invalid_range": request["layout"]["shared_x_range"] = [0,0]
    if bad == "foreign": request["panels"][0]["curves"][0]["y"] = "unbound"
    if bad == "unregistered": context["bindings"]["axial_stress"]["registered"] = False
    if bad == "registration": context["bindings"]["axial_stress"]["source_details"]["registration_name"] = "99"
    if bad == "sample_alignment": context["bindings"]["axial_stress"]["samples"][0][0] = 11
    with pytest.raises(ValueError): compile(request, context)


def test_canvas_font_and_line_width_used_and_no_engine_transform():
    request, context = fixture()
    request["style"].update(font_size=18,line_width=3,font_family="Arial")
    result = compile(request, context)
    assert result["canvas_size"] == [2000,1400]
    assert any("labels active true size 18 family 'Arial'" in c for c in result["commands"])
    assert any("style-line width 3" in c for c in result["commands"])
    assert not any("plot view" in c or " map " in c for c in result["commands"])


def test_table_uses_paired_converted_values_not_y_history_steps():
    request, context = fixture(1)
    request["panels"][0]["curves"][0].update(mode="table", x_unit="%", y_unit="MPa")
    result = compile(request, context)
    inserts = [c for c in result["commands"] if c.startswith("table ")]
    assert len(inserts) == 1
    points = [[float(v) for v in pair] for pair in re.findall(r"\(([^,]+),([^\)]+)\)", inserts[0])]
    assert points == [[1,10], [2,20]]
    assert not any("copy history" in c or "scale-y" in c for c in result["commands"])


def native_chart(history, label, rect, reverse_y):
    text = MEASURED_CHART.replace("'s_zz'", "'"+history+"'").replace('"s_zz"','"'+history+'"').replace("'e_zz'", "'2'")
    text = text.replace("10 MPa 围压：轴向应力", label).replace("reversed-x off", "reversed-x on")
    if reverse_y: text = text.replace("reversed-y off", "reversed-y on")
    return text.replace("position 4 76 size 66 16", "position "+rect).replace("axis-x log off minimum automatic maximum automatic", "axis-x log off minimum 0 maximum 0.02")


def test_actual_export_range_rect_model_and_sign_checked_independently():
    request, context = fixture()
    request["layout"].update(preset="1-top-2-bottom", shared_x_range=[0,.02])
    native = SOURCE + native_chart("1","Stress","4 3 size 45 15",True) + native_chart("3","Count","51 3 size 45 15",False)
    assert verify_native_plot(request,context,native)["status"] == "passed"
    for old,new,key in (("maximum 0.02","maximum automatic","x_range"), ("maximum 0.02","maximum 0.021","x_range"),
                        ("position 51 3","position 52 3","chart_rectangle"), ("scale (1,1,1)","scale (2,1,1)","native_model_and_camera"),
                        ("reversed-y on","reversed-y off","reversed_y")):
        report = verify_native_plot(request,context,native.replace(old,new,1))
        assert report["status"] == "failed"
        assert any(c["check_id"] == key and c["status"] == "failed" for c in report["checks"])
    # Changing the request without corresponding actual evidence must fail.
    request["panels"][1]["axes"] = {"x_range":[0,.03]}
    assert build_expected_native_plot(request, context)["status"] == "unknown"


@pytest.mark.parametrize("key,unit", [("axial_stress","count"),("bond_break_count","MPa")])
def test_false_quantity_units_rejected(key, unit):
    request, context = fixture(1)
    request["panels"][0]["curves"][0].update(y=key,y_unit=unit)
    with pytest.raises(ValueError): compile(request,context)


def test_local_x_range_independent_of_other_panel_automatic_range():
    request, context = fixture()
    request["panels"][0]["axes"] = {"x_range":[0,.02]}
    result = compile(request,context)
    assert result["panels"][0]["x_range"] == [0,.02]
    assert result["panels"][1]["x_range"] is None
    assert sum("axis-x minimum" in c for c in result["commands"]) == 1


def test_shared_x_native_precision_rounding_does_not_mask_material_drift():
    request, context = fixture()
    request["layout"].update(preset="1-top-2-bottom",shared_x_range=[0,.020000000000001])
    native = SOURCE + native_chart("1","Stress","4 3 size 45 15",True) + native_chart("3","Count","51 3 size 45 15",False)
    assert verify_native_plot(request,context,native)["status"] == "passed"
    assert verify_native_plot(request,context,native.replace("maximum 0.02", "maximum 0.0201",1))["status"] == "failed"



def test_count_cannot_be_relabelled_as_compression_positive():
    request, context = fixture(1)
    request["panels"][0]["curves"][0].update(y="bond_break_count",y_sign="compression_positive")
    with pytest.raises(ValueError): compile(request,context)



def test_2d_default_alias_legacy_quantity_is_preserved():
    import json
    packet = json.loads((Path(__file__).parent / "fixtures/native_plot/it20-input.json").read_text(encoding="utf-8"))
    request, context = packet["request"], packet["context"]
    for panel in request["panels"]:
        for curve in panel["curves"]:
            curve.pop("label", None)
    expected = build_expected_native_plot(request, context)
    assert expected["status"] == "ready"
    for panel, chart in zip(request["panels"], expected["charts"]):
        assert [s["alias"] for s in chart["series"]] == [context["bindings"][c["y"]]["quantity"] for c in panel["curves"]]
