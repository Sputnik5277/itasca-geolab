"""Compiler evidence only: no GUI, bridge, engine, model writes or exports."""

import ast
import copy
import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from itasca_personal.plot_composition import (  # noqa: E402
    PlotCompositionError,
    build_plot_preset,
    compile_composition,
    compile_plot,
    composition_requirements,
    curve_stack_layout,
    list_plot_presets,
)


@pytest.fixture
def inputs():
    stage = "parallel_ucs"
    quantities = {}
    for key, history, unit, sign, values in (
        ("axial_stress", "1", "Pa", "tension_positive", [-1e6, -2e6, -3e6]),
        ("axial_strain", "2", "1", "tension_positive", [-0.001, -0.002, -0.003]),
        ("bond_break_count", "3", "count", "not_applicable", [0, 0, 0]),
    ):
        quantities[key] = {
            "history_name": history,
            "quantity": key,
            "component": "axial" if history != "3" else "not_applicable",
            "unit": unit,
            "sign": sign,
            "stage": stage,
            "object": "walls" if history != "3" else "fracture_system",
            "source": "official ucs.dat history " + history,
            "samples": [[step, value] for step, value in zip([10, 20, 30], values)],
        }
    request = {
        "plot_name": "run_pb_ucs_monitor",
        "curves": [
            {"id": "stress_strain", "x": "axial_strain", "y": "axial_stress", "label": "轴向应力—应变"},
            {"id": "stress_step", "x": "step", "y": "axial_stress"},
            {"id": "break_step", "x": "step", "y": "bond_break_count"},
        ],
        "model": {"items": ["ball", "fracture"]},
    }
    # This is the consumer assembly shape, rather than the descriptor item shape.
    ball = {
        "identity": {"index": 1, "family": "ball", "render_family": "spheres", "official_keyword": "Ball Plot"},
        "mode": "ball",
        "settings": {"color": {"value": "group"}},
        "map": {"translate": {"x": 0, "y": 0}, "rotate": {"z": 0}, "scale": {"x": 1, "y": 1}},
        "transparency": {"stored_value": 70, "enabled": False},
        "display": {"PIActive": True},
        "residual": {"active": True},
    }
    context = {
        "product": "pfc2d",
        "version": "9.00.184",
        "stage": stage,
        "run_id": "run_test",
        "cycle": 30,
        "bindings": quantities,
        "assembly": {
            "dimension": "2d",
            "identity": {"official_name": "the system"},
            "camera": {"dimension": "2d", "ViewExtent": [0, 1]},
            "items": [ball],
        },
        "assembly_source": "modules/rocktesting/modules.json#/entries/2d/plots/system_plot",
        "source_plot": {"name": "the system", "source": "reviewed official rock_testing.prj", "available": True},
        "objects": {
            f: {
                "available": True,
                "stage": stage,
                "source": "official " + f + " system",
                "count": 0 if f == "fracture" else 3602,
            }
            for f in ("ball", "fracture")
        },
        "model_bounds": [-0.025, -0.05, 0.025, 0.05],
        "existing_plot_names": ["the system"],
        "existing_table_names": [],
    }
    return request, context


def fails(code, request, context):
    with pytest.raises(PlotCompositionError) as exc:
        compile_composition(request, context)
    assert exc.value.code == code
    return exc.value


def test_raw_native_triplet_copies_actual_module_plot(inputs):
    request, context = inputs
    before = copy.deepcopy(inputs)
    result = compile_composition(request, context)
    assert compile_plot is compile_composition
    assert inputs == before
    assert result["commands"][0] == "plot 'the system' copy 'run_pb_ucs_monitor'"
    assert sum("item create chart-history" in cmd for cmd in result["commands"]) == 3
    assert "history '1'" in next(cmd for cmd in result["commands"] if "item create chart-history" in cmd)
    assert " vs '2'" in next(cmd for cmd in result["commands"] if "item create chart-history" in cmd)
    assert sum("item create fracture" in cmd for cmd in result["commands"]) == 1
    assert not any("item create ball" in cmd for cmd in result["commands"])
    assert all(cmd.startswith("plot ") for cmd in result["commands"])
    assert result["source_consumption"]["inherited_items"][0]["settings"]["color"]["value"] == "group"
    assert result["source_consumption"]["inherited_items"][0]["transparency"] == {"stored_value": 70, "enabled": False}
    assert [c["item_index"] for c in result["curve_bindings"]] == [3, 4, 5]
    assert result["quantity_map"][2]["point_count"] == 3  # legal zero fracture count
    assert result["requirements"]["plot_only"]
    assert result["requirements"]["valid_result_figure"]
    assert result["evidence"]["engine"] == "unverified"
    json.dumps(result)


def test_named_presets_reuse_same_saved_bindings_for_distinct_compositions(inputs):
    _, context = inputs
    before = copy.deepcopy(context)
    raw_request = build_plot_preset("stress_cracks_raw", "raw_reuse")
    snapshot_request = build_plot_preset("stress_strain_mpa_snapshot", "mpa_reuse")
    raw = compile_composition(raw_request, context)
    snapshot = compile_composition(snapshot_request, context)
    assert context == before
    assert len(raw["curve_bindings"]) == 2
    assert len(snapshot["curve_bindings"]) == 1
    assert raw["requirements"]["plot_only"]
    assert raw["requirements"]["dynamic_raw_histories"]
    assert not snapshot["requirements"]["plot_only"]
    assert not snapshot["requirements"]["dynamic_raw_histories"]
    assert snapshot["requirements"]["snapshot_cycle"] == raw["cycle"] == context["cycle"]
    assert snapshot["curve_bindings"][0]["points"] == [[0.001, 1.0], [0.002, 2.0], [0.003, 3.0]]
    assert snapshot["quantity_map"][0]["axes"][1]["scale"] == -1e-6
    assert snapshot["quantity_map"][0]["axes"][1]["source_unit"] == "Pa"
    assert snapshot["quantity_map"][0]["axes"][1]["unit"] == "MPa"
    assert all(
        not any(word in c for word in ("model cycle", "model solve", "model restore", "model save"))
        for output in (raw, snapshot)
        for c in output["commands"]
    )


def free_spec():
    return {
        "schema_version": 2,
        "plot_name": "free_composition",
        "panels": [
            {
                "id": "stress",
                "title": "轴向压缩应力",
                "curves": [
                    {
                        "id": "stress_step",
                        "x": "step",
                        "y": "axial_stress",
                        "mode": "table",
                        "y_unit": "MPa",
                        "y_sign": "compression_positive",
                    }
                ],
                "snapshot_text": [
                    {"quantity": "rt.wall.top.disp_y", "label": "上墙Y位移", "unit": "mm", "sign": "global_y_positive"}
                ],
            },
            {
                "id": "strain",
                "title": "轴向应变",
                "curves": [{"id": "strain_step", "x": "step", "y": "axial_strain", "mode": "history"}],
            },
        ],
        "style": {"font_size": 10},
        "model": {"items": ["ball", "fracture"]},
    }


def add_displacement(context, legacy=False):
    binding = {
        "sampling_kind": "snapshot",
        "value": -0.00012,
        "cycle": 30,
        "quantity": "top_platen_displacement",
        "component": "y",
        "object": "wall:1",
        "source": "official ss_wall.fis wall1; Wall.disp_y()",
        "unit": "m",
        "sign": "global_y_positive",
        "stage": context["stage"],
    }
    if legacy:
        binding["samples"] = [[binding.pop("cycle"), binding.pop("value")]]
        binding["history_name"] = "snapshot_placeholder_never_a_history"
    context["bindings"]["rt.wall.top.disp_y"] = binding


@pytest.mark.parametrize("legacy", [False, True])
def test_free_panels_render_snapshot_text_without_fake_history(inputs, legacy):
    _, context = inputs
    add_displacement(context, legacy)
    before = copy.deepcopy(context)
    spec = free_spec()
    required = composition_requirements(spec)
    assert required["history_quantity_ids"] == ["axial_strain", "axial_stress"]
    assert required["snapshot_quantity_ids"] == ["rt.wall.top.disp_y"]
    assert required["table_curve_ids"] == ["stress_step"]
    assert required["applicable_phases"] == ["render"]
    assert [c["id"] for c in required["curves"]] == ["stress_step", "strain_step"]
    result = compile_composition(spec, context)
    assert context == before
    assert len(result["layout"]["panels"]) == len(result["curve_bindings"]) == 2
    snapshot = result["snapshot_values"][0]
    assert snapshot["value"] == pytest.approx(-0.12)
    assert snapshot["unit"] == "mm" and snapshot["scale"] == 1000
    assert snapshot["history_name"] is None and snapshot["cycle"] == 30
    assert snapshot in result["quantity_map"]
    assert any("上墙Y位移=-0.12 mm (cycle 30)" in cmd for cmd in result["commands"])
    assert not any("snapshot_placeholder" in cmd or "history 'rt.wall" in cmd for cmd in result["commands"])
    assert result["curve_bindings"][0]["points"] == [[10, 1], [20, 2], [30, 3]]
    assert result["requirements"]["snapshot_cycle"] == 30
    assert result["layout"]["panels"][0]["typography"]["title_size"] <= 10


def test_two_raw_histories_share_one_native_chart_and_a_real_statistic_panel(inputs):
    import re

    _, context = inputs
    second = copy.deepcopy(context["bindings"]["axial_stress"])
    second.update(history_name="4", quantity="bottom_axial_stress", object="bottom_wall")
    second["samples"] = [[10, -0.9e6], [20, -1.9e6], [30, -2.9e6]]
    context["bindings"]["bottom_axial_stress"] = second
    spec = {
        "schema_version": 2,
        "plot_name": "native_shared_chart",
        "panels": [
            {
                "id": "compare",
                "title": "轴向应力对比",
                "axes": {"y_label": "轴向应力"},
                "curves": [
                    {"id": "top", "x": "step", "y": "axial_stress", "label": "上"},
                    {"id": "bottom", "x": "step", "y": "bottom_axial_stress", "label": "下"},
                ],
            },
            {"id": "cracks", "curves": [{"id": "count", "x": "step", "y": "bond_break_count"}]},
        ],
    }
    result = compile_composition(spec, context)
    creates = [c for c in result["commands"] if "item create chart-history" in c]
    assert len(creates) == 2
    assert "history '1' reversed-x off reversed-y on alias '上'" in creates[0]
    assert "history '4' reversed-x off reversed-y on alias '下'" in creates[0]
    assert "color 'blue'" in creates[0] and "color 'red'" in creates[0]
    assert result["curve_bindings"][0]["item_index"] == result["curve_bindings"][1]["item_index"]
    assert result["curve_bindings"][2]["item_index"] != result["curve_bindings"][0]["item_index"]
    assert any("axis-y label '轴向应力 (Pa)'" in cmd for cmd in result["commands"])
    # Native "item modify N history NAME" appends a series. Counts below must
    # match the declared two-series comparison plus one statistic, with no
    # invisible/default-alias duplicate covering the intended curve colors.
    assert re.findall(r"\bhistory '([^']+)'", "\n".join(result["commands"])) == ["1", "4", "3"]
    assert not any("item modify" in cmd and " history " in cmd for cmd in result["commands"])


def test_raw_series_styling_is_declared_once_at_creation(inputs):
    import re

    request, context = inputs
    request["style"] = {"line_width": 3}
    result = compile_composition(request, context)
    creates = [c for c in result["commands"] if "item create chart-history" in c]
    assert len(creates) == 3
    assert re.findall(r"\bhistory '([^']+)'", "\n".join(result["commands"])) == ["1", "1", "3"]
    assert all("style-line width 3" in cmd and "alias '" in cmd for cmd in creates)
    assert not any("item modify" in cmd and " history " in cmd for cmd in result["commands"])


@pytest.mark.parametrize("bad_quantity", ["axial_strain", "bond_break_count"])
def test_shared_panel_rejects_incompatible_y_dimensions(inputs, bad_quantity):
    _, context = inputs
    spec = {
        "schema_version": 2,
        "plot_name": "mixed",
        "panels": [
            {
                "id": "mixed",
                "axes": {"y_label": "mixed"},
                "curves": [
                    {"id": "stress", "x": "step", "y": "axial_stress"},
                    {"id": "bad", "x": "step", "y": bad_quantity},
                ],
            }
        ],
    }
    fails("incompatible_panel_axes", spec, context)


def test_snapshot_cannot_enter_a_history_even_with_legacy_single_sample(inputs):
    _, context = inputs
    add_displacement(context, legacy=True)
    request = {"plot_name": "no_fake", "curves": [{"id": "fake", "x": "step", "y": "rt.wall.top.disp_y"}]}
    fails("snapshot_is_not_history", request, context)


def test_snapshot_stale_cycle_missing_binding_and_wrong_sign_are_rejected(inputs):
    _, context = inputs
    spec = free_spec()
    fails("missing_quantity", spec, context)
    add_displacement(context)
    context["bindings"]["rt.wall.top.disp_y"]["cycle"] = 29
    fails("snapshot_cycle_mismatch", spec, context)
    context["bindings"]["rt.wall.top.disp_y"]["cycle"] = 30
    spec["panels"][0]["snapshot_text"][0]["sign"] = "compression_positive"
    fails("incompatible_sign", spec, context)


def test_free_schema_rejects_ambiguous_or_empty_chart_frames(inputs):
    _, context = inputs
    spec = free_spec()
    spec["curves"] = []
    fails("ambiguous_composition", spec, context)
    spec.pop("curves")
    spec["panels"][0]["curves"] = []
    fails("invalid_panel", spec, context)


def test_model_layer_selection_only_removes_inherited_geometry_on_clone(inputs):
    request, context = inputs
    request["model"] = {"items": ["fracture"]}
    result = compile_composition(request, context)
    assert "plot 'run_pb_ucs_monitor' item delete 1" in result["commands"]
    assert result["source_consumption"]["removed_model_source_indices"] == [1]
    assert result["source_consumption"]["inherited_items"] == []
    assert all("'the system' item delete" not in c for c in result["commands"])


def test_granular_wall_and_ball_inherit_in_official_source_order(inputs):
    request, context = inputs
    ball = context["assembly"]["items"][0]
    ball["identity"]["index"] = 2
    wall = {
        "identity": {"index": 1, "family": "wall", "official_keyword": "Wall Plot"},
        "mode": "wall",
        "map": copy.deepcopy(ball["map"]),
        "settings": {"color": {"value": "inherited_official"}},
        "display": {"WallOn": True},
    }
    context["assembly"]["items"] = [wall, ball]
    context["assembly"]["identity"]["official_name"] = "Floaters"
    context["source_plot"].update(name="Floaters", source="official Granular.prj")
    context["objects"]["wall"] = {"available": True, "stage": context["stage"], "source": "official four-wall specimen"}
    request["model"]["items"] = ["ball", "wall"]
    result = compile_composition(request, context)
    assert result["commands"][0] == "plot 'Floaters' copy 'run_pb_ucs_monitor'"
    assert [i["mode"] for i in result["source_consumption"]["inherited_items"]] == ["wall", "ball"]
    assert result["source_consumption"]["removed_model_source_indices"] == []
    assert result["curve_bindings"][0]["item_index"] == 3
    assert not any("item create wall" in c or "item delete" in c for c in result["commands"])


def test_granular_wall_requires_real_inherited_layer_and_current_object(inputs):
    request, context = inputs
    request["model"]["items"] = ["ball", "wall"]
    fails("missing_object", request, context)
    context["objects"]["wall"] = {"available": True, "stage": context["stage"], "source": "official wall system"}
    fails("unsupported_assembly_family", request, context)


def test_preset_discovery_and_returned_requests_do_not_share_mutable_state():
    presets = {p["preset_id"]: p for p in list_plot_presets()}
    assert presets["stress_cracks_raw"]["required_quantities"] == ["axial_strain", "axial_stress", "bond_break_count"]
    assert presets["stress_strain_mpa_snapshot"]["requires_table_write"]
    assert presets["stress_strain_mpa_snapshot"]["evidence_kind"] == "converted_history_snapshot"
    assert presets["stress_strain_mpa_snapshot"]["applicable_phases"] == ["render"]
    assert presets["stress_cracks_raw"]["evidence_kind"] == "raw_history_dynamic"
    assert presets["stress_cracks_raw"]["applicable_phases"] == ["live", "render"]
    request = build_plot_preset("stress_cracks_raw", "one")
    request["curves"][0]["y"] = "modified_quantity"
    request["style"]["font_size"] = 70
    second = build_plot_preset("stress_cracks_raw", "two")
    assert second["curves"][0]["y"] == "axial_stress"
    assert second["style"]["font_size"] == 10
    assert second["preset"] == presets["stress_cracks_raw"]
    with pytest.raises(PlotCompositionError) as exc:
        build_plot_preset("missing_preset", "target")
    assert exc.value.code == "unknown_preset"


def test_preset_missing_quantity_is_not_filled_or_silently_dropped(inputs):
    _, context = inputs
    context["bindings"].pop("bond_break_count")
    fails("missing_quantity", build_plot_preset("stress_cracks_raw", "missing_count"), context)
    result = compile_composition(build_plot_preset("stress_strain_mpa_snapshot", "has_stress_strain"), context)
    assert result["quantity_map"][0]["point_count"] == 3


@pytest.mark.parametrize("side", ["left", "right"])
@pytest.mark.parametrize("n", range(1, 11))
def test_one_to_ten_panels_are_bounded_and_disjoint(n, side):
    layout = curve_stack_layout([f"curve_{i}" for i in range(n)], side=side)
    rects = [p["rect"] for p in layout["panels"]] + [layout["model_region"]]
    for x, y, w, h in rects:
        assert w > 0 and h > 0 and 0 <= x < x + w <= 1 and 0 <= y < y + h <= 1
    for i, a in enumerate(rects):
        for b in rects[i + 1 :]:
            overlap = min(a[0] + a[2], b[0] + b[2]) > max(a[0], b[0]) and min(a[1] + a[3], b[1] + b[3]) > max(
                a[1], b[1]
            )
            assert not overlap
    for panel in layout["panels"]:
        x, y, w, h = panel["native_percent"]
        assert all(type(v) is int and 0 <= v <= 100 for v in (x, y, w, h))
        assert x + w <= 100 and y + h <= 100 and w > 0 and h > 0
        assert panel["rect"] == pytest.approx([x / 100, (100 - y - h) / 100, w / 100, h / 100])


def test_measured_pfc2d_triplet_uses_integer_percent_tokens_and_font_sizes(inputs):
    request, context = inputs
    result = compile_composition(request, context)
    charts = [cmd for cmd in result["commands"] if " chart position " in cmd]
    expected = [(4, 67, 46, 29), (4, 36, 46, 28), (4, 4, 46, 29)]
    assert len(charts) == 3
    for cmd, actual, panel in zip(charts, expected, result["layout"]["panels"]):
        suffix = cmd.split(" chart position ")[1]
        x, y, _, w, h = suffix.split()
        assert all(token.isdecimal() for token in (x, y, w, h))
        assert tuple(map(int, (x, y, w, h))) == actual
        assert panel["native_percent"] == list(actual)
    for cmd in result["commands"]:
        if any(part in cmd for part in (" title active ", " labels active ", " marks active ")):
            assert cmd.split(" size ")[1].split()[0].isdecimal()
    assert result["layout"]["panels"][0]["rect"] == [0.04, 0.04, 0.46, 0.29]
    assert any("marks active true size 7 " in cmd for cmd in result["commands"])
    assert any("style-line width 2" in cmd for cmd in result["commands"])


def test_fractional_font_size_is_quantized_before_command_emission(inputs):
    request, context = inputs
    request["curves"] = request["curves"][:1]
    request["style"] = {"font_size": 16.6}
    commands = compile_composition(request, context)["commands"]
    assert any("labels active true size 17 " in cmd for cmd in commands)
    assert any("marks active true size 14 " in cmd for cmd in commands)


def test_measured_triplet_caps_fonts_without_changing_data_units_or_label_text(inputs):
    request, context = inputs
    original = compile_composition(request, context)
    assert [p["typography"]["axis_label_size"] for p in original["layout"]["panels"]] == [8, 8, 8]
    assert [p["typography"]["tick_label_size"] for p in original["layout"]["panels"]] == [7, 7, 7]
    for panel in original["layout"]["panels"]:
        assert panel["typography"]["requested_font_size"] == 16
        assert panel["typography"]["title_size"] == 8
        assert panel["typography"]["font_size_cap"] <= panel["native_percent"][3] * 0.30
    assert any("axis-y label '累计断键次数'" in cmd for cmd in original["commands"])
    assert any("axis-y label '轴向应力 (Pa)'" in cmd for cmd in original["commands"])
    assert all(" labels active true size 8 " in cmd for cmd in original["commands"] if " labels active " in cmd)
    request["style"] = {"font_size": 6}
    small = compile_composition(request, context)
    assert small["quantity_map"] == original["quantity_map"]
    assert small["curve_bindings"] == original["curve_bindings"]
    assert small["view_extent"] == original["view_extent"]
    assert [p["rect"] for p in small["layout"]["panels"]] == [p["rect"] for p in original["layout"]["panels"]]
    assert [p["typography"]["axis_label_size"] for p in small["layout"]["panels"]] == [6, 6, 6]


def test_integer_grid_collapse_is_rejected_instead_of_emitting_empty_panels():
    with pytest.raises(PlotCompositionError) as exc:
        curve_stack_layout([str(i) for i in range(10)], gap=0.099, margin=0.054)
    assert exc.value.code == "invalid_layout"


def test_equal_scale_extent_places_bounds_inside_model_region(inputs):
    request, context = inputs
    result = compile_composition(request, context)
    x0, y0, x1, y1 = result["view_extent"]
    assert (x1 - x0) / (y1 - y0) == pytest.approx(1.5)
    rx, ry, rw, rh = result["layout"]["model_region"]
    bx0, by0, bx1, by1 = context["model_bounds"]
    assert rx < (bx0 - x0) / (x1 - x0) < (bx1 - x0) / (x1 - x0) < rx + rw
    assert ry < (y1 - by1) / (y1 - y0) < (y1 - by0) / (y1 - y0) < ry + rh


def test_independent_step_curves_can_have_different_sampling(inputs):
    request, context = inputs
    context["bindings"]["bond_break_count"]["samples"] = [[12, 0], [27, 0]]
    result = compile_composition(request, context)
    assert [q["point_count"] for q in result["quantity_map"]] == [3, 3, 2]


def test_each_cross_history_curve_requires_exact_sample_step_alignment(inputs):
    request, context = inputs
    context["bindings"]["axial_strain"]["samples"][1][0] = 21
    fails("sample_alignment", request, context)


def test_no_zip_truncation(inputs):
    request, context = inputs
    context["bindings"]["axial_strain"]["samples"].pop()
    fails("sample_alignment", request, context)


def test_actual_pa_to_mpa_and_sign_transform(inputs):
    request, context = inputs
    request["curves"] = [
        {
            "id": "compression",
            "x": "axial_strain",
            "y": "axial_stress",
            "mode": "table",
            "x_sign": "compression_positive",
            "y_sign": "compression_positive",
            "y_unit": "MPa",
        }
    ]
    result = compile_composition(request, context)
    assert result["curve_bindings"][0]["points"] == [[0.001, 1.0], [0.002, 2.0], [0.003, 3.0]]
    mapping = result["quantity_map"][0]["axes"]
    assert [m["scale"] for m in mapping] == [-1.0, -1e-6]
    assert mapping[1]["source_unit"] == "Pa" and mapping[1]["unit"] == "MPa"
    assert result["requirements"]["table_write_capability"]
    assert result["requirements"]["snapshot_cycle"] == 30
    table_cmd = next(c for c in result["commands"] if c.startswith("table "))
    numbers = re_parse_table_pairs(table_cmd)
    assert numbers == [(0.001, 1.0), (0.002, 2.0), (0.003, 3.0)]
    assert any("轴向应力 (MPa)" in c for c in result["commands"])


def re_parse_table_pairs(command):
    import re

    return [(float(x), float(y)) for x, y in re.findall(r"\(([^,]+),([^\)]+)\)", command)]


def test_decreasing_table_x_reverses_whole_pairs(inputs):
    request, context = inputs
    request["curves"] = [{"id": "pa", "x": "axial_strain", "y": "axial_stress", "mode": "table",
                          "x_sign": "tension_positive", "y_sign": "tension_positive"}]
    result = compile_composition(request, context)
    assert result["curve_bindings"][0]["points"] == [[-0.003, -3e6], [-0.002, -2e6], [-0.001, -1e6]]
    assert result["quantity_map"][0]["sample_order"] == "reversed_for_monotone_table"


@pytest.mark.parametrize("values", [[-0.001, -0.001, -0.003], [-0.001, -0.003, -0.002]])
def test_table_does_not_silently_sort_or_drop_repeated_x(inputs, values):
    request, context = inputs
    request["curves"] = [{"id": "table", "x": "axial_strain", "y": "axial_stress", "mode": "table"}]
    context["bindings"]["axial_strain"]["samples"] = [[s, v] for s, v in zip([10, 20, 30], values)]
    fails("table_x_order_unsupported", request, context)


def test_mpa_title_without_numerical_conversion_is_rejected(inputs):
    request, context = inputs
    request["curves"][0]["y_unit"] = "MPa"
    fails("transform_requires_table_or_declared_history", request, context)


def test_initialization_is_registered_raw_binding_only(inputs):
    request, context = inputs
    for binding in context["bindings"].values():
        binding["samples"] = []
    context.update(
        phase="initialized",
        registered_histories=["1", "2", "3"],
        history_registration_source="engine registration read",
    )
    result = compile_composition(request, context)
    assert result["requirements"]["initialization_only"]
    assert not result["requirements"]["valid_result_figure"]
    assert all(q["data_status"] == "registered_no_samples" for q in result["quantity_map"])
    context["registered_histories"].remove("3")
    fails("unverified_history_registration", request, context)


def test_initialization_does_not_allow_empty_table(inputs):
    request, context = inputs
    context.update(
        phase="initialized",
        registered_histories=["1", "2", "3"],
        history_registration_source="engine registration read",
    )
    context["bindings"]["axial_stress"]["samples"] = []
    request["curves"] = [{"id": "table", "x": "step", "y": "axial_stress", "mode": "table"}]
    fails("empty_or_oversize_history", request, context)


def test_render_empty_history_is_never_success(inputs):
    request, context = inputs
    context["bindings"]["bond_break_count"]["samples"] = []
    fails("empty_or_oversize_history", request, context)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), True])
def test_nonfinite_or_bool_samples_are_not_plotted(inputs, value):
    request, context = inputs
    context["bindings"]["axial_stress"]["samples"][0][1] = value
    fails("invalid_number", request, context)


@pytest.mark.parametrize("field", ["component", "source", "object"])
def test_missing_physical_binding_is_rejected(inputs, field):
    request, context = inputs
    context["bindings"]["axial_stress"].pop(field)
    fails("invalid_text", request, context)


def test_stage_or_quantity_mismatch(inputs):
    request, context = inputs
    context["bindings"]["axial_stress"]["stage"] = "other_stage"
    fails("stage_mismatch", request, context)
    context["bindings"].pop("axial_stress")
    fails("missing_quantity", request, context)


@pytest.mark.parametrize("field,value", [("plot_name", "bad'; model cycle 1"), ("plot_name", "x\nmodel new")])
def test_command_injection_is_rejected(inputs, field, value):
    request, context = inputs
    request[field] = value
    fails("invalid_text", request, context)


def test_resource_conflict_never_deletes_user_plot_or_table(inputs):
    request, context = inputs
    context["existing_plot_names"].append(request["plot_name"])
    fails("resource_conflict", request, context)
    context["existing_plot_names"].pop()
    request["curves"] = [{"id": "stress", "x": "step", "y": "axial_stress", "mode": "table"}]
    context["existing_table_names"] = [request["plot_name"] + "_stress"]
    fails("resource_conflict", request, context)


def test_existing_source_charts_are_removed_by_source_index_on_clone_only(inputs):
    request, context = inputs
    ball = context["assembly"]["items"][0]

    def history(index):
        return {
            "identity": {"index": index, "family": "history"},
            "mode": "history",
            "map": {"status": "not_applicable"},
            "settings": {},
        }

    ball["identity"]["index"] = 2
    context["assembly"]["items"] = [history(1), ball, history(3)]
    result = compile_composition(request, context)
    deletions = [c for c in result["commands"] if "item delete" in c]
    assert deletions == ["plot 'run_pb_ucs_monitor' item delete 3", "plot 'run_pb_ucs_monitor' item delete 1"]
    assert result["source_consumption"]["removed_chart_source_indices"] == [3, 1]
    assert all("'the system' item" not in c for c in result["commands"])


def test_source_and_assembly_actually_affect_commands_or_rejection(inputs):
    request, context = inputs
    context["assembly"]["identity"]["official_name"] = "new official name"
    fails("missing_source_plot", request, context)
    context["source_plot"]["name"] = "new official name"
    assert compile_composition(request, context)["commands"][0] == "plot 'new official name' copy 'run_pb_ucs_monitor'"
    context["assembly"]["items"][0]["map"]["translate"]["x"] = 0.1
    fails("unsupported_assembly_setting", request, context)


def test_unavailable_system_differs_from_zero_objects(inputs):
    request, context = inputs
    context["objects"]["fracture"]["available"] = False
    fails("missing_object", request, context)


@pytest.mark.parametrize("product", ["pfc3d", "flac3d"])
def test_unimplemented_product_is_explicit(inputs, product):
    request, context = inputs
    context["product"] = product
    fails("unsupported_softbonded_plot" if product == "pfc3d" else "unsupported_product", request, context)


def test_unimplemented_velocity_is_explicit(inputs):
    request, context = inputs
    request["model"]["items"].append("velocity")
    fails("unsupported_model_layout", request, context)


def test_explicit_model_region_cannot_be_silently_ignored(inputs):
    request, context = inputs
    request["model"]["region"] = [0, 0, 1, 1]
    fails("unsupported_model_layout", request, context)


def test_metadata_allows_real_source_text_without_entering_commands(inputs):
    request, context = inputs
    provenance = "official ucs.dat; /entries/2d/monitors[0] (user's source)"
    context["bindings"]["axial_stress"]["source"] = provenance
    result = compile_composition(request, context)
    assert result["quantity_map"][0]["axes"][1]["source"] == provenance
    assert all(provenance not in command for command in result["commands"])
    current = result["commands"].index("plot 'run_pb_ucs_monitor' current")
    assert result["commands"][current + 1].startswith("plot view extent ")
    assert not any("' view extent" in command for command in result["commands"])


def test_embedded_python36_syntax():
    source = REPO / "src/itasca_personal/plot_composition.py"
    ast.parse(source.read_text(encoding="utf-8"), feature_version=(3, 6))


def test_real_consumer_assembly_and_interface_example_if_available():
    sidecars = REPO.parents[1]
    consumer_path = sidecars / "work/pfc-modular/outputs/revision-20261113/tools/consume_modules.py"
    modules_path = sidecars / "work/pfc-modular/modules/rocktesting/modules.json"
    example_path = sidecars / "work/itasca-module-runtime-20261113/plot-interface-example.json"
    if not all(p.is_file() for p in (consumer_path, modules_path, example_path)):
        pytest.skip("Local official module corpus is not installed")
    spec = importlib.util.spec_from_file_location("real_plot_consumer_test", consumer_path)
    consumer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(consumer)
    data = json.loads(modules_path.read_text(encoding="utf-8"))
    assemblies = consumer.assemble(data)
    actual_2d = next(a for a in assemblies if a["dimension"] == "2d")
    example = json.loads(example_path.read_text(encoding="utf-8"))
    assert example["example_only"]
    example["context"]["assembly"] = actual_2d
    compiled = compile_composition(example["request"], example["context"])
    assert compiled["source_consumption"]["inherited_items"] == actual_2d["items"]
    assert compiled["commands"][0].startswith("plot 'the system' copy ")
    example["context"]["assembly"] = next(a for a in assemblies if a["dimension"] == "3d")
    fails("invalid_assembly", example["request"], example["context"])
