"""MPa/positive-compression displays never rewrite raw source histories."""
import copy
import re
from pathlib import Path

import pytest

from itasca_personal import module_engine, native_3d_plot
from itasca_personal.native_plot_verification import build_expected_native_plot, parse_native_plot
from itasca_personal.plot_composition import PlotCompositionError
from itasca_personal.plot_style_contract import default_display_sign, default_display_unit, display_quantity_label
from tests.test_rocktesting3d_restore import source_fixture


def mpa_request():
    request, context = source_fixture()
    request["panels"][0]["curves"][0].update(mode="table", x_unit="1", y_unit="MPa",
        x_sign="compression_positive", y_sign="compression_positive")
    request["panels"][1]["curves"][0].update(x_sign="compression_positive")
    return request, context


def test_native_sign_reversals_and_table_conversion_preserve_raw_sources():
    request, context = mpa_request()
    original = copy.deepcopy(context)
    compiled = native_3d_plot.compile_composition(request, context, profile="rocktesting_3d_pb_ucs")
    assert context == original
    assert len(compiled["resources"]["creates_tables"]) == 1
    assert any("chart-table table 'two_s'" in c for c in compiled["commands"])
    assert any("history '3' reversed-x on reversed-y off" in c for c in compiled["commands"])
    stress = compiled["quantity_map"]["s"]
    assert stress["mode"] == "table" and stress["axes"][1]["source_unit"] == "Pa"
    assert stress["axes"][1]["scale"] == -1e-6 and stress["axes"][0]["scale"] == -1
    expected = build_expected_native_plot(request, context)
    assert expected["status"] == "ready" and expected["charts"][0]["kind"] == "chart-table"
    assert expected["charts"][1]["series"][0]["reversed_x"] == "on"
    assert expected["charts"][1]["series"][0]["reversed_y"] == "off"


def test_mpa_cannot_be_faked_as_a_native_dynamic_history():
    request, context = mpa_request()
    request["panels"][0]["curves"][0]["mode"] = "history"
    with pytest.raises(PlotCompositionError) as caught:
        native_3d_plot.compile_composition(request, context, profile="rocktesting_3d_pb_ucs")
    assert caught.value.code == "transform_requires_table_or_declared_history"
    request["panels"][0]["curves"][0].update(y_unit="Pa", x_sign="tension_positive", y_sign="tension_positive")
    commands = native_3d_plot.compile_composition(request, context, profile="rocktesting_3d_pb_ucs")["commands"]
    assert any("history '1' reversed-x off reversed-y off" in c for c in commands)


def test_table_readback_rejects_labels_without_numeric_conversion(tmp_path):
    request, context = mpa_request()
    table = "two_s"
    def export(rows):
        def command(text):
            path = Path(re.findall("'([^']+)'", text)[-1])
            path.write_text("\n".join(f"{x:.16e},{y:.16e}" for x,y in rows), encoding="utf-8")
        return type("ControlledNativeCSV", (), {"command": staticmethod(command)})()
    rawx = context["bindings"]["axial_strain"]["samples"]
    rawy = context["bindings"]["axial_stress"]["samples"]
    expected = [[-x[1], -y[1]*1e-6] for x,y in zip(rawx,rawy)]
    plan = {"run_dir": str(tmp_path), "plot_request": request}
    proof = module_engine._verify_composition_values(export(expected), plan, context["bindings"], {}, [table])
    assert proof[0]["verified"] and proof[0]["display_units"] == ["1", "MPa"]
    (tmp_path/(table+".csv")).unlink()
    with pytest.raises(ValueError, match="Native Table value differs"):
        module_engine._verify_composition_values(export([[x[1],y[1]] for x,y in zip(rawx,rawy)]), plan, context["bindings"], {}, [table])


def test_clear_labels_and_default_policy_have_no_dimensionless_unit_text():
    stress = dict(quantity="axial_stress", unit="Pa", sign="tension_positive")
    strain = dict(quantity="axial_strain", unit="1", sign="tension_positive")
    assert default_display_sign("axial_stress", stress) == "compression_positive"
    assert default_display_unit("axial_stress", stress) == "MPa"
    assert display_quantity_label("axial_stress", stress, "MPa") == "轴向应力（MPa）"
    assert display_quantity_label("axial_strain", strain, "1") == "轴向应变"
    assert default_display_unit("cracks", dict(quantity="bond_break_count",unit="count",sign="not_applicable")) == "count"


def test_native_table_binding_parser_uses_actual_table_name_and_flags():
    native = '''plot create
plot clear
plot item create chart-table active on ...
 table 'two_s' name "two_s" style line reversed-x off reversed-y off ...
 style-line width 2 style solid color 'blue' ...
 alias "" swap off ...
 axis-x log off label "轴向应变" ...
 axis-y log off label "轴向应力（MPa）" ...
 chart width 2 box off color 'black' position 4 80 size 92 13 ...
 legend active off series active true range off
'''
    chart = parse_native_plot(native, "pfc3d", "9.0")["charts"][0]
    assert chart["kind"] == "chart-table" and chart["series"] == [dict(table="two_s",reversed_x="off",reversed_y="off",swap="off")]
