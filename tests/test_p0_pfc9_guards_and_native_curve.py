"""Red->green tests for P0-1 (rea151 #43-#45 PFC9 syntax/session guards) & P0-2 (native PFC3D GUI chart-table curve builder)."""
from __future__ import annotations

from pathlib import Path

from itasca_personal.code.rea151_linter import find_rea151_violations


def test_p0_1_blocks_embedded_python_model_new_and_restore() -> None:
    bad_py = "import itasca as it\nit.command(\"model restore 'foo.sav'\")\n"
    rules = {v["rule"] for v in find_rea151_violations(bad_py, filename="export.py")}
    assert "PFC9_EMBEDDED_PY_MODEL_RESET" in rules

    bad_py2 = "import itasca as it\nit.command('model new')\n"
    rules2 = {v["rule"] for v in find_rea151_violations(bad_py2, filename="export.py")}
    assert "PFC9_EMBEDDED_PY_MODEL_RESET" in rules2


def test_p0_1_blocks_bare_python_reset_state_and_invalid_plot_keywords() -> None:
    # Real Itasca 9.00.184 rejects 'program/model python-reset-state' and accepts bare 'python-reset-state false'.
    bad_dat = "program python-reset-state false\nmodel restore 'a.sav'\n"
    rules = {v["rule"] for v in find_rea151_violations(bad_dat, filename="run.p3dat")}
    assert "FLAC3D_PYTHON_RESET_STATE_SCOPE" in rules

    good_dat = "python-reset-state false\nmodel restore 'a.sav'\n"
    assert "FLAC3D_PYTHON_RESET_STATE_SCOPE" not in {v["rule"] for v in find_rea151_violations(good_dat, filename="run.p3dat")}

    bad_plot = "plot 'P1' view projection orthographic\nplot 'P1' legend copyright active false\n"
    prules = {v["rule"] for v in find_rea151_violations(bad_plot, filename="plot.p3dat")}
    assert "PFC9_INVALID_PLOT_KEYWORD" in prules


def test_p0_2_native_gui_curve_commands_pass_rea151_linter(tmp_path: Path) -> None:
    from itasca_personal.plot.native_gui_curve import (
        build_native_gui_curve_commands,
        write_native_gui_curve_bundle,
    )

    tab = tmp_path / "cyclic.tab"
    tab.write_text("Table\n3 0\n0.0 0.0\n0.25 18.0\n0.50 29.8\n", encoding="utf-8")
    cmds = build_native_gui_curve_commands(
        plot_name="Fig13_Curve",
        series=[{"table": "F13_SAT", "tab_path": str(tab), "name": "Saturated 6-Level Cyclic", "color": "black", "width": 3}],
        x_label="Axial Strain (%)",
        y_label="Axial Stress (MPa)",
        title="Yu 2026 Fig. 13 Native PFC3D Curve",
        out_png=tmp_path / "fig13_curve.png",
    )
    joined = "\n".join(cmds)
    assert "item create chart-table" in joined
    assert "title active true" in joined
    assert "export bitmap" in joined
    crit = [v for v in find_rea151_violations(joined, filename="curve.p3dat") if v["severity"] == "CRITICAL"]
    assert not crit, crit

    dat_p, py_p = write_native_gui_curve_bundle(
        work_dir=tmp_path,
        stem="fig13_curve",
        plot_name="Fig13_Curve",
        series=[{"table": "F13_SAT", "tab_path": str(tab), "name": "Saturated", "color": "black"}],
        x_label="Axial Strain (%)",
        y_label="Axial Stress (MPa)",
        title="Fig. 13 Native Curve",
        out_png=tmp_path / "fig13_curve.png",
    )
    assert dat_p.is_file() and py_p.is_file()
    py_crit = [v for v in find_rea151_violations(py_p.read_text(encoding="utf-8"), filename=py_p.name) if v["severity"] == "CRITICAL"]
    assert not py_crit, py_crit


def test_native_gui_curve_normalizes_history_export_tab_to_pfc9_table_format(tmp_path: Path) -> None:
    from itasca_personal.plot.native_gui_curve import (
        _is_official_itasca_table_lines,
        _scan_tab_max,
        write_native_gui_curve_bundle,
    )
    hist_tab = tmp_path / "hist.tab"
    hist_tab.write_text(
        "   strain_pct f13_stress\n------------- -------------\n 0.10 10.0\n 0.50 27.5\n",
        encoding="utf-8",
    )
    dat_p, py_p = write_native_gui_curve_bundle(
        work_dir=tmp_path,
        stem="cyc",
        plot_name="CycPlot",
        series=[{"table": "cyc_tbl", "tab_path": str(hist_tab), "name": "Cyclic"}],
        x_label="Strain (%)",
        y_label="Stress (MPa)",
        title="Cyclic",
        out_png=tmp_path / "out.png",
    )
    norm_tab = tmp_path / "cyc_s0_pfc9.tab"
    assert norm_tab.is_file()
    norm_lines = [ln for ln in norm_tab.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert _is_official_itasca_table_lines(norm_lines)
    assert norm_lines[0] == "cyc_tbl cyc_tbl"
    assert norm_lines[1] == "2 0.0"
    assert _scan_tab_max(norm_tab) == (0.5, 27.5)
    assert norm_tab.as_posix() in py_p.read_text(encoding="utf-8")
    assert dat_p.is_file()


def test_native_gui_curve_multi_series_legend_style_norm_and_cyclic_split(tmp_path: Path) -> None:
    from itasca_personal.plot.native_gui_curve import (
        build_native_gui_curve_commands,
        normalize_pfc9_line_style,
        split_cyclic_stages,
        write_itasca_table_file,
    )
    assert normalize_pfc9_line_style("dashed") == "dash"
    assert normalize_pfc9_line_style("dotted") == "dot"
    assert normalize_pfc9_line_style("solid") == "solid"

    # Synthetic 2-stage cyclic curve: 0->10->5->15->5->20
    cyc = [(0.0, 0.0), (0.1, 10.0), (0.08, 5.0), (0.2, 15.0), (0.09, 5.0), (0.3, 20.0)]
    segs = split_cyclic_stages(cyc, [10.0, 15.0], unload_floor=5.05)
    assert len(segs) == 3
    assert segs[0][-1] == (0.08, 5.0)
    assert segs[1][-1] == (0.09, 5.0)
    assert segs[2][-1] == (0.3, 20.0)

    t1 = write_itasca_table_file(tmp_path / "s1.tab", segs[0], table_name="S1")
    t2 = write_itasca_table_file(tmp_path / "s2.tab", segs[1], table_name="S2")
    cmds = build_native_gui_curve_commands(
        plot_name="MultiCyc",
        series=[
            {"table": "S1", "tab_path": str(t1), "name": "L1", "style": "dashed"},
            {"table": "S2", "tab_path": str(t2), "name": "L2", "style": "dotted"},
        ],
        x_label="Strain (%)",
        y_label="Stress (MPa)",
        title="Multi",
        out_png=tmp_path / "m.png",
        x_max=0.6,
        show_legend=True,
    )
    joined = "\n".join(cmds)
    assert "legend active true placement right size 26,42" in joined
    assert "style dash" in joined and "style dot" in joined
    assert "dashed" not in joined and "dotted" not in joined
    assert "maximum 0.6000" in joined


def test_tpl01_log_saturation_scale_and_custom_ticks(tmp_path: Path) -> None:
    from PIL import Image
    from itasca_personal.plot.paper_archetypes import log_saturation_scale, render_tpl01_time_series_grid
    assert log_saturation_scale(0.0, 2.93) == 0.0
    assert abs(log_saturation_scale(2.93, 2.93) - 1.0) < 1e-9
    assert 0.50 < log_saturation_scale(2.82, 2.93) < 0.70

    p1 = tmp_path / "a.png"
    Image.new("RGB", (60, 100), (30, 80, 200)).save(p1)
    out = tmp_path / "grid.png"
    res = render_tpl01_time_series_grid(
        cells=[{"path": str(p1), "label": "1 h"}],
        out_png=out,
        nrows=1,
        ncols=1,
        shared_cbar={
            "vmin": 0.0, "vmax": 1.0,
            "ticks": [0.0, log_saturation_scale(2.82, 2.93), 1.0],
            "ticklabels": ["0.00%", "2.82%", "2.93%"],
            "label": "w (%)",
        },
    )
    assert res["ok"] is True and out.is_file()
