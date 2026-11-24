"""Tests for decoding official plots out of an Itasca project file.

The behaviours pinned here are the ones that actually bit during the audit:

* both ``Plots`` and ``HiddenPlots`` must be read, because three cases keep their
  only official plot in ``Plots``;
* bare ``inf`` / ``-inf`` / ``nan`` must not crash the parse;
* a truncated buffer must be reported per plot, not abort the whole project;
* chart items must expose the series count and the axis captions.
"""
import json

import pytest

from itasca_personal import official_plots


def _plot_page(items, title=""):
    return {
        "PlotPage": {
            "ID": 1,
            "Name": "p",
            "PlotItems": [{"Name": "item", "Item": item} for item in items],
            "Title": {"Text": title},
        }
    }


def _chart(series=1, alias_x="% Strain", alias_y="Stress (Pa)", fixed=True):
    return {
        "Chart": {
            "Series": [{"ID": str(i)} for i in range(series)],
            "XAxis": {"Alias": alias_x,
                      "MinAuto": not fixed, "MaxAuto": not fixed},
            "YAxis": {"Alias": alias_y,
                      "MinAuto": not fixed, "MaxAuto": not fixed},
        }
    }


def _ball():
    return {"Spheres": {"Active": True}}


def test_parse_relaxed_accepts_bare_infinities():
    text = '{"Minimum" : inf , "Maximum" : -inf , "Zero" : nan}'
    parsed = official_plots.parse_relaxed(text)
    assert parsed["Minimum"] == 1e308
    assert parsed["Maximum"] == -1e308
    assert parsed["Zero"] == 0.0


def test_parse_relaxed_closes_a_truncated_buffer():
    text = '{"PlotPage" : {"PlotItems" : [ {"Item" : {"Active" : true} } ]'
    parsed = official_plots.parse_relaxed(text)
    assert parsed["PlotPage"]["PlotItems"][0]["Item"]["Active"] is True


def test_describe_item_reports_chart_axes_and_fixed_limits():
    described = official_plots.describe_item(_chart(series=5, fixed=True))
    assert described["family"] == "chart"
    assert described["series"] == 5
    assert described["axis_x"] == "% Strain"
    assert described["axis_y"] == "Stress (Pa)"
    assert described["axis_x_fixed"] == [True, True]


def test_describe_item_recognises_ball_and_geometry():
    assert official_plots.describe_item(_ball())["family"] == "ball"
    geometry = {"AttrComboName": "x", "Contour": []}
    assert official_plots.describe_item(geometry)["family"] == "geometry"


def test_decode_plot_reports_an_error_without_raising():
    summary = official_plots.decode_plot("broken", [123, 34, 58, 93])
    assert summary["name"] == "broken"
    assert "error" in summary
    assert "items" not in summary


def test_decode_project_reads_both_buckets(tmp_path):
    project = {
        "GuiModuleList": [
            {
                "Name": "Plot",
                "Entry": {
                    "Plots": [
                        {"Name": "visible_system",
                         "Buf": list(json.dumps(_plot_page([_ball()])).encode())},
                    ],
                    "HiddenPlots": [
                        {"Name": "hidden_chart",
                         "Buf": list(json.dumps(_plot_page([_chart(series=3)])).encode())},
                    ],
                },
            }
        ]
    }
    path = tmp_path / "case.prj"
    path.write_text(json.dumps(project), encoding="utf-8")

    decoded = official_plots.decode_project_plots(str(path))
    assert decoded["plot_count"] == 2
    buckets = {plot["name"]: plot["bucket"] for plot in decoded["plots"]}
    assert buckets == {"visible_system": "Plots", "hidden_chart": "HiddenPlots"}
    chart = next(p for p in decoded["plots"] if p["name"] == "hidden_chart")
    assert chart["item_kinds"][0]["series"] == 3


def test_decode_project_keeps_going_when_one_buffer_is_broken(tmp_path):
    project = {
        "GuiModuleList": [
            {
                "Name": "Plot",
                "Entry": {
                    "HiddenPlots": [
                        {"Name": "broken", "Buf": [123, 34, 58, 93]},
                        {"Name": "good",
                         "Buf": list(json.dumps(_plot_page([_ball()])).encode())},
                    ],
                },
            }
        ]
    }
    path = tmp_path / "case.prj"
    path.write_text(json.dumps(project), encoding="utf-8")

    decoded = official_plots.decode_project_plots(str(path))
    names = [plot["name"] for plot in decoded["plots"]]
    assert names == ["broken", "good"]
    assert "error" in decoded["plots"][0]
    assert decoded["plots"][1]["items"] == 1


def test_decode_project_rejects_a_missing_file():
    with pytest.raises(official_plots.PlotDecodeError):
        official_plots.decode_project_plots("D:/does-not-exist.prj")


def test_decode_project_reads_an_inline_plot_without_a_buffer(tmp_path):
    """Projects that show a plot store it expanded, not as a serialised buffer."""
    inline_plot = {
        "Name": "the_system",
        "ID": 1,
        "View": {"Perspective": True,
                 "EyePosition": {"x": 0.0, "y": -67.5, "z": 15.7},
                 "ViewCenter": {"x": 0.0, "y": 0.0, "z": 15.7},
                 "Up": {"x": 0.0, "y": 0.0, "z": 1.0},
                 "Magnification": 1.0},
        "Properties": {"Active": True},
        "PlotItems": [{"Name": "i1", "Item": _ball()},
                      {"Name": "i2", "Item": {"Contact": {"Active": True}}}],
    }
    project = {
        "GuiModuleList": [
            {"Name": "Plot", "Entry": {"Plots": [inline_plot], "HiddenPlots": []}},
        ]
    }
    path = tmp_path / "inline.prj"
    path.write_text(json.dumps(project), encoding="utf-8")

    decoded = official_plots.decode_project_plots(str(path))
    assert decoded["plot_count"] == 1
    plot = decoded["plots"][0]
    assert plot["name"] == "the_system"
    assert plot["bucket"] == "Plots"
    assert plot["items"] == 2
    assert [kind["family"] for kind in plot["item_kinds"]] == ["ball", "contact"]
    assert plot["view"]["eye"] == {"x": 0.0, "y": -67.5, "z": 15.7}


def test_a_signed_buffer_decodes_instead_of_being_refused(tmp_path):
    """Some projects store the page as signed bytes; ``bytes()`` refuses that outright.

    Measured on 7 of 60 PFC projects under work/ (2026-11-11): each affected page
    carried 36 values below zero - every one a UTF-8 lead byte such as -26 = 0xE6 -
    and the ValueError aborted the whole project, so the two healthy pages in the
    same file were lost too. The value modulo 256 is the original byte.
    """
    # ensure_ascii=False: the escaping would flatten every Chinese byte into ASCII
    # escapes, and it is exactly those raw UTF-8 lead bytes that go negative.
    page = json.dumps(_plot_page([_ball()], title="楔形体 z 位移 (m)"), ensure_ascii=False).encode()
    signed = [byte if byte < 128 else byte - 256 for byte in page]
    assert any(value < 0 for value in signed), "the fixture must actually be signed"

    project = {
        "GuiModuleList": [
            {"Name": "Plot",
             "Entry": {"HiddenPlots": [{"Name": "signed", "Buf": signed}]}}
        ]
    }
    path = tmp_path / "signed.prj"
    path.write_text(json.dumps(project), encoding="utf-8")

    decoded = official_plots.decode_project_plots(str(path))
    assert decoded["plot_count"] == 1
    plot = decoded["plots"][0]
    assert "error" not in plot
    assert plot["items"] == 1
    assert plot["item_kinds"][0]["family"] == "ball"


def test_a_healthy_project_decodes_identically_after_the_signed_path_exists(tmp_path):
    """The unsigned path must not be routed through the modulo branch."""
    project = {
        "GuiModuleList": [
            {"Name": "Plot",
             "Entry": {"HiddenPlots": [
                 {"Name": "good", "Buf": list(json.dumps(_plot_page([_chart(series=2)])).encode())},
             ]}}
        ]
    }
    path = tmp_path / "unsigned.prj"
    path.write_text(json.dumps(project), encoding="utf-8")
    plot = official_plots.decode_project_plots(str(path))["plots"][0]
    assert plot["item_kinds"][0]["family"] == "chart"
    assert plot["item_kinds"][0]["series"] == 2


def test_describe_item_recognises_extended_families():
    assert official_plots.describe_item({"Axes": {"Active": True}})["family"] == "axes"
    assert official_plots.describe_item({"AttContour": {}, "NullFacesOnly": True})["family"] == "zone"
    assert official_plots.describe_item({"Vectors": {}})["family"] == "vector"
    assert official_plots.describe_item({"Numbers": {}, "Markers": {}})["family"] == "markers"
    assert official_plots.describe_item({"PolyOn": True, "Nodes2": True})["family"] == "block"
