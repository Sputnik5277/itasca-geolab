"""Red-to-green verification suite for Batch 4B closeout upgrades on lu/main."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from itasca_personal import gui_plot, user_figure as uf
from itasca_personal.code.rea151_linter import find_rea151_violations


def _load_batch_runner():
    mod_path = Path(__file__).resolve().parents[1] / "scripts" / "run_pfc9_console_batch.py"
    spec = importlib.util.spec_from_file_location("run_pfc9_console_batch", mod_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_inspect_script():
    mod_path = Path("C:/Users/win/.gemini/config/skills/cross-verify/scripts/inspect_simulation_script.py")
    spec = importlib.util.spec_from_file_location("inspect_simulation_script", mod_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_preset_3cloud_wheat_dynamic_dz_and_stripped_fractures(tmp_path: Path) -> None:
    stress_tab = uf.write_itasca_tab(tmp_path / "stress.tab", [(0.0, 0.0), (0.16, 6.74)], "Disp_mm", "UTS_MPa")
    crack_tab = uf.write_itasca_tab(tmp_path / "crack.tab", [(0.0, 0.0), (0.16, 9595.0)], "Disp_mm", "Cracks")

    expanded = uf._expand_preset({
        "preset": "3cloud",
        "specimen_height": 0.0505,
        "dz": 0.02,  # too small -> must clamp to >= 1.25 * 0.0505 = 0.063125
        "middle_mode": "wheat",
        "stress_tab": str(stress_tab),
        "crack_tabs": {"total": str(crack_tab)},
        "group_colors": {
            "Default=tension": "magenta",
            "Default=shear": "orangered",
            "Default=face_cleat": "gray",
            "Default=butt_cleat": "black",
        },
    })
    slots = expanded["slots"]
    b_top, b_mid, frac = slots[0], slots[1], slots[2]
    assert b_top["translate"][2] >= 1.25 * 0.0505 - 1e-6
    assert b_mid["translate"] == [0.0, 0.0, 0.0]
    assert b_mid["color_by"] == "group"
    assert b_mid["group_colors"].get("None") == "wheat"
    assert b_mid["transparency"] == 88
    assert frac["kind"] == "fracture"
    assert frac["translate"][2] <= -(1.25 * 0.0505 - 1e-6)
    assert frac["group_colors"]["Default=tension"] == "magenta"

    charts = [s for s in slots if s["kind"] == "chart_table"]
    assert len(charts) == 2
    assert charts[0]["y_range"][1] >= 6.74 * 1.10 - 0.05

    live_cmds = "\n".join(gui_plot.build_live_3cloud_commands(
        specimen_height=0.0505,
        dz=0.02,
        wheat_middle=True,
        crack_group_colors={"Default=tension": "magenta", "Default=shear": "orangered"},
    ))
    assert "0.063125" in live_cmds
    assert "label 'None' active on color 'wheat'" in live_cmds
    assert "transparency 88" in live_cmds
    assert "color 'magenta'" in live_cmds


def test_tab_too_few_points_blocked_runtime_and_linter(tmp_path: Path) -> None:
    one_pt = uf.write_itasca_tab(tmp_path / "one.tab", [(0.0, 0.0)], "X", "Y")
    zero_pt = uf.write_itasca_tab(tmp_path / "zero.tab", [], "X", "Y")
    for bad in (one_pt, zero_pt):
        with pytest.raises(uf.FigureError, match=">= 2"):
            uf._check_slots({
                "slots": [
                    {"kind": "ball", "color_by": "displacement"},
                    {"kind": "chart_table", "series": [{"table": "T1", "tab_path": str(bad)}]},
                ]
            }, "pfc3d")

    bad_py = "from itasca_personal.user_figure import write_itasca_tab\nwrite_itasca_tab('a.tab', [(0.0, 0.0)])\n"
    v = find_rea151_violations(bad_py, filename="bad_tab.py")
    assert any(x["rule"] == "PLOT_TAB_TOO_FEW_POINTS" and x["severity"] == "CRITICAL" for x in v)


def test_console_batch_lpt_wave1_dynamic_threads_and_heavy_guard(tmp_path: Path) -> None:
    batch = _load_batch_runner()
    light = tmp_path / "light.p3dat"
    light.write_text("model restore 'base.sav'\nmodel solve cycles 5000\n", encoding="utf-8")
    heavy1 = tmp_path / "heavy_t50.p3dat"
    heavy1.write_text("ball distribute porosity 0.18\nmodel solve fish-halt h cycles 120000\n", encoding="utf-8")
    heavy2 = tmp_path / "heavy_t12.p3dat"
    heavy2.write_text("ball distribute porosity 0.18\nmodel solve fish-halt h cycles 80000\n", encoding="utf-8")

    waves = batch.schedule_lpt_waves([light, heavy1, heavy2], workers=6, max_total_threads=16, heavy_timeout_sec=3600)
    assert len(waves) >= 2
    wave1_names = [item["script"].name for item in waves[0]["items"]]
    assert "light.p3dat" not in wave1_names
    assert set(wave1_names) == {"heavy_t50.p3dat", "heavy_t12.p3dat"}
    assert waves[0]["threads"] == max(2, 16 // len(waves[0]["items"]))  # 8t for 2 heavy jobs!
    assert waves[0]["threads"] > 2
    assert waves[0]["timeout_sec"] >= 3600


def test_rea151_and_inspect_batch4b_closeout_rules(tmp_path: Path) -> None:
    inspect_mod = _load_inspect_script()

    # #32 Heavy low-threads lock
    heavy_2t = "program threads 2\nball distribute porosity 0.18\nmodel solve fish-halt h cycles 60000\n"
    v32 = find_rea151_violations(heavy_2t, filename="heavy_2t.p3dat")
    assert any(v["rule"] == "PFC9_HEAVY_LOW_THREADS" and v["severity"] == "CRITICAL" for v in v32)

    # Rule #9 active true fix: item create active true fails, sub-property title/legend active true passes!
    bad_plot = "program threads 8\nplot 'P' item create ball active true\n"
    good_plot = (
        "program threads 8\n"
        "plot 'P' item create chart-history active on title active true text 'UTS' "
        "labels active true marks active true grid active on legend active true\n"
    )
    bad_p = tmp_path / "bad_plot.p3dat"
    good_p = tmp_path / "good_plot.p3dat"
    bad_p.write_text(bad_plot, encoding="utf-8")
    good_p.write_text(good_plot, encoding="utf-8")
    assert any(v["rule"] == "PFC9_PLOT_ACTIVE_TRUE" for v in find_rea151_violations(bad_plot, filename="bad_plot.p3dat"))
    assert not any(v["rule"] == "PFC9_PLOT_ACTIVE_TRUE" for v in find_rea151_violations(good_plot, filename="good_plot.p3dat"))
    assert any(v["rule"] == "PFC9_PLOT_ACTIVE_TRUE" for v in inspect_mod.inspect_script(str(bad_p))["violations"])
    assert not any(v["rule"] == "PFC9_PLOT_ACTIVE_TRUE" for v in inspect_mod.inspect_script(str(good_p))["violations"])

    # #33 Ball group color "Default" without "None" warning
    ball_def = "program threads 8\nplot 'P' item create ball active on color-by text-attribute 'group' Any label 'Default' active on color 'wheat'\n"
    assert any(v["rule"] == "PFC9_BALL_NONE_GROUP_COLOR_HINT" and v["severity"] == "WARNING" for v in find_rea151_violations(ball_def, filename="ball_def.p3dat"))

    # #34 program call '*.py' followed by command in .p3dat
    call_py_bad = "program threads 8\nprogram call 'helper.py'\nmodel restore 'x.sav'\n"
    call_py_ok = "program threads 8\nprogram call 'helper.py'\n"
    assert any(v["rule"] == "PFC9_PROGRAM_CALL_PY_FOLLOWED_BY_CMD" and v["severity"] == "CRITICAL" for v in find_rea151_violations(call_py_bad, filename="c.p3dat"))
    assert not any(v["rule"] == "PFC9_PROGRAM_CALL_PY_FOLLOWED_BY_CMD" for v in find_rea151_violations(call_py_ok, filename="c.p3dat"))

    # Duplicate wall generate id
    dup_wall = "program threads 8\nwall generate id 5 polygon (0,0,0) (1,0,0) (0,1,0)\nwall generate id 5 polygon (1,0,0) (1,1,0) (0,1,0)\n"
    ok_wall = "program threads 8\nwall generate id 5 polygon (0,0,0) (1,0,0) (0,1,0)\nwall addfacet id 5 vertex (1,0,0) vertex (1,1,0) vertex (0,1,0)\n"
    assert any(v["rule"] == "PFC9_DUPLICATE_WALL_ID" and v["severity"] == "CRITICAL" for v in find_rea151_violations(dup_wall, filename="w.p3dat"))
    assert not any(v["rule"] == "PFC9_DUPLICATE_WALL_ID" for v in find_rea151_violations(ok_wall, filename="w.p3dat"))

    # Multi-SAV loop restore in Python & direct-gen without base SAV
    loop_restore_py = "import itasca as it\nfor p in ['a.sav', 'b.sav']:\n    it.command(f\"model restore '{p}'\")\n"
    assert any(v["rule"] == "PFC9_MULTI_SAV_RESTORE_LOOP" and v["severity"] == "CRITICAL" for v in find_rea151_violations(loop_restore_py, filename="multi.py"))

    inline_no_sav = "program threads 8\nball distribute porosity 0.18\nmodel solve cycles 40000\n"
    inline_with_sav = "program threads 8\nball distribute porosity 0.18\nmodel solve ratio-average 1e-3 cycles 4000\nmodel save 'base.sav'\nmodel solve fish-halt h cycles 40000\n"
    assert any(v["rule"] == "PFC9_INLINE_GEN_NO_BASE_SAV" and v["severity"] == "CRITICAL" for v in find_rea151_violations(inline_no_sav, filename="nobase.p3dat"))
    assert not any(v["rule"] == "PFC9_INLINE_GEN_NO_BASE_SAV" for v in find_rea151_violations(inline_with_sav, filename="withbase.p3dat"))


@pytest.mark.asyncio
async def test_panel_grid_unified_colorbar_locks_cell_range(tmp_path: Path) -> None:
    from unittest.mock import AsyncMock, patch
    from PIL import Image

    savs = []
    for lbl in ("A", "B"):
        p = tmp_path / f"{lbl}.sav"
        p.write_bytes(b"sav")
        savs.append({"sav": str(p), "label": lbl})
    captured_contents: list[dict] = []

    async def fake_render(style_id, model_source, content, output_path, size=None):
        captured_contents.append(content)
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        w, h = size or [800, 800]
        Image.new("RGB", (w, h), (220, 220, 220)).save(out)
        return {"output_path": str(out), "image": {"width": w, "height": h, "bytes": out.stat().st_size, "sha256": "ok"}}

    out_png = tmp_path / "unified_grid.png"
    with patch.object(uf, "render", new=AsyncMock(side_effect=fake_render)):
        await uf.render_panel_grid(
            style_id="paper",
            content={
                "preset": "panel_grid",
                "title": "Unified Scale Test",
                "colorbar": {"title": "Szz (MPa, 压正拉负)", "min": 0.0, "max": 80.0, "fmt": "float", "precision": 1},
                "panels": savs,
                "views": ["szz", "crack"],
                "view_overrides": {
                    "szz": {"projection": "perspective", "magnification": 1.0, "center": [0, 0, 0], "eye": [0, -0.2, 0], "roll": 0},
                    "crack": {"projection": "perspective", "magnification": 1.0, "center": [0, 0, 0], "eye": [0, -0.2, 0], "roll": 0},
                },
                "slots_per_view": {
                    "szz": [{"kind": "ball", "color_by": "axial_stress", "legend_active": False}],
                    "crack": [{"kind": "fracture", "color_by": "group", "legend_active": False}],
                },
            },
            output_path=str(out_png),
            size=[2400, 1600],
        )
    assert out_png.is_file()
    row0_slots = [c["slots"][0] for c in captured_contents[:2]]
    assert all(s["color_min"] == 0.0 and s["color_max"] == 80.0 for s in row0_slots)

