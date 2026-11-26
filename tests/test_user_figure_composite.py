"""Tests for AST plot library guard and declarative Lego slot user figures."""

from __future__ import annotations

import importlib.util
import json
import struct
import sys
import zlib
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP

from itasca_personal import user_figure as uf

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
RUNTIME_SCRIPT = REPO_ROOT.parent / "runtime" / "candidates" / "bridge-0.6.13" / "itasca_mcp_bridge" / "execution" / "script.py"
UPSTREAM_SCRIPT = REPO_ROOT / "itasca-mcp-bridge" / "src" / "itasca_mcp_bridge" / "execution" / "script.py"


def _load_script_module(path: Path, name: str):
    bridge_pkg_root = path.parents[2]
    for k in list(sys.modules):
        if k == "itasca_mcp_bridge" or k.startswith("itasca_mcp_bridge."):
            sys.modules.pop(k, None)
    sys.path.insert(0, str(bridge_pkg_root))
    try:
        return importlib.import_module("itasca_mcp_bridge.execution.script")
    finally:
        if sys.path and sys.path[0] == str(bridge_pkg_root):
            sys.path.pop(0)


def _png_bytes(width: int, height: int) -> bytes:
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"\x00" + b"\xff\x00\x00" * (width * height)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


@pytest.mark.parametrize("script_path", [RUNTIME_SCRIPT, UPSTREAM_SCRIPT])
@pytest.mark.parametrize(
    "snippet",
    [
        "import matplotlib.pyplot as plt",
        "from matplotlib import figure",
        "import seaborn as sns",
        "from PIL import Image",
        "import PIL.Image",
        "import cv2",
    ],
)
def test_ast_guard_blocks_external_plot_libs(script_path: Path, snippet: str):
    mod = _load_script_module(script_path, f"bridge_script_{script_path.parent.parent.parent.name}")
    with pytest.raises(PermissionError) as exc:
        mod.preflight_plot_ast_guard(snippet)
    assert "[FORBIDDEN_PLOT_LIBRARY]" in str(exc.value)


@pytest.mark.parametrize("script_path", [RUNTIME_SCRIPT, UPSTREAM_SCRIPT])
def test_ast_guard_allows_itasca_native_python(script_path: Path):
    mod = _load_script_module(script_path, f"bridge_script_ok_{script_path.parent.parent.parent.name}")
    mod.preflight_plot_ast_guard("import itasca\nitasca.command(\"plot 'V' export bitmap filename 'a.png' size 2400 1600\")\n")


def test_script_runner_blocks_matplotlib_before_executor(tmp_path: Path):
    mod = _load_script_module(RUNTIME_SCRIPT, "bridge_runner")
    bad = tmp_path / "bad_plot.py"
    bad.write_text("import matplotlib.pyplot as plt\nplt.plot([1, 2])\n", encoding="utf-8")
    runner = mod.ScriptRunner(main_executor=None, task_manager=None)
    res = runner.run(str(bad), "test", "abc123")
    assert res["status"] == "error"
    assert "[FORBIDDEN_PLOT_LIBRARY]" in res["message"]


def test_write_itasca_tab_roundtrip(tmp_path: Path):
    tab = uf.write_itasca_tab(tmp_path / "curve.tab", [(0.0, 0.0), (0.5, 110.2)], "Axial_Strain_Pct", "Axial_Stress_MPa")
    lines = tab.read_text(encoding="ascii").splitlines()
    assert lines[0] == "Axial_Strain_Pct Axial_Stress_MPa"
    assert lines[1] == "2 0.0"
    assert lines[2].startswith("0 ") and "110.2" in lines[3]


async def test_lego_slots_render_keeps_arbitrary_composition(monkeypatch, tmp_path: Path):
    bak_dir = tmp_path / "bak"
    bak_dir.mkdir()
    sav = tmp_path / "rock.sav"
    sav.write_bytes(b"SAV")
    tab = uf.write_itasca_tab(tmp_path / "ss.tab", [(0.0, 0.0), (0.48, 110.19)], "Strain", "Stress")
    out_png = tmp_path / "sandstone_mode_b.png"

    captured_code: list[str] = []
    state = {"balls": 7557, "walls": 2, "clumps": 0, "contacts": 38279, "cycle": 28796, "ball_sha256": "b", "wall_sha256": "w"}

    async def fake_idle():
        return None

    async def fake_engine(code: str):
        captured_code.append(code)
        ns = {}
        exec(compile(code.split("import hashlib")[0], "<hdr>", "exec"), ns)
        export_cmd = ns["CMDS"][-1]
        staged = Path(export_cmd.split("filename '")[1].split("' size ")[0])
        staged.write_bytes(_png_bytes(2400, 1600))
        return {
            "ok": True,
            "stage": "draw",
            "pre": state,
            "loaded": state,
            "after": state,
            "counts": {"ball": 7557, "wall": 2, "clump": 0, "contact": 38279},
            "backup": {"path": str(bak_dir / "b.sav"), "made": True, "size": 100, "removed": True},
            "replace": {"attempted": True, "replaced": True},
            "restore": {"attempted": False, "restored": False, "verified": False},
        }

    from itasca_personal import gui_job
    monkeypatch.setenv(uf.BACKUP_DIR_ENV, str(bak_dir))
    monkeypatch.setattr(uf, "_own_product", lambda: "pfc3d")
    monkeypatch.setattr(uf, "_protected_dirs", lambda: [])
    monkeypatch.setattr(gui_job, "_require_idle", fake_idle)
    monkeypatch.setattr(uf, "_engine", fake_engine)

    mcp = FastMCP("test")
    uf.register(mcp)
    async with Client(mcp) as client:
        res = await client.call_tool(
            "itasca_user_figure",
            {
                "action": "render",
                "style_id": "paper",
                "model_source": {"kind": "sav", "path": str(sav)},
                "content": {
                    "plot_name": "S09_SANDSTONE_MODE_B",
                    "keep_plot": True,
                    "view": {"projection": "perspective", "magnification": 1.0, "center": [0.045, 0.0, 0.0], "eye": [0.045, -0.22, 0.0], "roll": 0},
                    "slots": [
                        {"kind": "ball", "color_by": "displacement", "transparency": 65, "legend_title": "Displacement (m)"},
                        {"kind": "fracture", "color_by": "group", "group_colors": {"tension": "red", "shear": "blue"}, "legend_title": "Cracks"},
                        {
                            "kind": "chart_table",
                            "series": [{"table": "SS_Curve", "tab_path": str(tab), "name": "Sandstone", "alias": "Sandstone (110.19 MPa)", "color": "blue"}],
                            "position": [52, 6],
                            "size": [46, 88],
                            "x_label": "Axial Strain (%)",
                            "y_label": "Axial Stress (MPa)",
                            "title": "UCS Curve",
                        },
                    ],
                },
                "output_path": str(out_png),
                "size": [2400, 1600],
            },
        )
    payload = json.loads(res.content[0].text)
    assert payload["ok"], payload
    assert out_png.is_file() and payload["data"]["image"]["width"] == 2400 and payload["data"]["image"]["height"] == 1600
    assert "DELETE_PLOT = False" in captured_code[0]
    cmds = payload["data"]["commands_issued"]
    assert any("item create fracture" in c and 'label "tension" active on color \'red\'' in c for c in cmds)
    assert any("item create chart-table" in c and "position 52 6 size 46 88" in c for c in cmds)
    assert any(c.startswith("table 'SS_Curve' import ") for c in cmds)


def test_lego_slots_reject_injection_and_bad_rect(tmp_path: Path):
    tab = uf.write_itasca_tab(tmp_path / "ok.tab", [(0.0, 0.0), (1.0, 1.0)])
    with pytest.raises(uf.FigureError):
        uf._check_slots(
            {
                "slots": [
                    {
                        "kind": "chart_table",
                        "series": [{"table": "T1", "tab_path": str(tab), "name": "bad';cmd", "color": "blue"}],
                        "position": [150, 4],
                        "size": [40, 40],
                    }
                ]
            },
            "pfc3d",
        )


def test_legend_size_clamping_and_rock_mode_b_preset(tmp_path: Path):
    ss = uf.write_itasca_tab(tmp_path / "ss.tab", [(0.0, 0.0), (0.5, 110.2)])
    ct = uf.write_itasca_tab(tmp_path / "ct.tab", [(0.0, 0.0), (0.5, 11772.0)])
    expanded = uf._expand_preset({
        "preset": "rock_mode_b",
        "rock_label": "砂岩",
        "table_prefix": "Sandstone",
        "stress_tab": str(ss),
        "crack_tabs": {"total": str(ct), "title": "砂岩张剪裂纹"},
        "legend_width": 12,
        "legend_height": 95,
        "plot_legend": True,
    })
    spec = uf._check_slots(expanded, "pfc3d")
    assert spec["legend_width"] == 25 and spec["legend_height"] == 80
    cmds = uf.build_lego_commands(uf.STYLES["paper"], "P1", spec, "C:/out.png", (2400, 1600))
    assert any("size 25,80" in c for c in cmds)
    assert any("translate (-0.032,0.0,0.0)" in c for c in cmds)
    assert any("translate (0.032,0.0,0.0)" in c for c in cmds)
    assert any("轴向压应力 (MPa)" in c for c in cmds)


async def test_chronos_timings_passed_through_after_engine(monkeypatch, tmp_path: Path):
    bak_dir = tmp_path / "bak"
    bak_dir.mkdir()
    sav = tmp_path / "rock.sav"
    sav.write_bytes(b"SAV")
    ss = uf.write_itasca_tab(tmp_path / "ss.tab", [(0.0, 0.0), (0.5, 110.2)])
    out_png = tmp_path / "sandstone.png"
    state = {"balls": 7557, "walls": 2, "clumps": 0, "contacts": 38279, "cycle": 28796, "ball_sha256": "b", "wall_sha256": "w"}

    async def fake_idle():
        return None

    async def fake_engine(code: str):
        ns = {}
        exec(compile(code.split("import hashlib")[0], "<hdr>", "exec"), ns)
        staged = Path(ns["CMDS"][-1].split("filename '")[1].split("' size ")[0])
        staged.write_bytes(_png_bytes(2400, 1600))
        return {
            "ok": True,
            "stage": "draw",
            "restore_ms": 182.45,
            "draw_ms": 421.15,
            "pre": state,
            "loaded": state,
            "after": state,
            "counts": {"ball": 7557, "wall": 2, "clump": 0, "contact": 38279},
            "backup": {"path": str(bak_dir / "b.sav"), "made": True, "size": 100, "removed": True},
            "replace": {"attempted": True, "replaced": True},
            "restore": {"attempted": False, "restored": False, "verified": False},
        }

    from itasca_personal import gui_job
    monkeypatch.setenv(uf.BACKUP_DIR_ENV, str(bak_dir))
    monkeypatch.setattr(uf, "_own_product", lambda: "pfc3d")
    monkeypatch.setattr(uf, "_protected_dirs", lambda: [])
    monkeypatch.setattr(gui_job, "_require_idle", fake_idle)
    monkeypatch.setattr(uf, "_engine", fake_engine)

    res = await uf.render(
        "paper",
        {"kind": "sav", "path": str(sav)},
        {"preset": "rock_mode_b", "rock_label": "砂岩", "stress_tab": str(ss)},
        str(out_png),
        [2400, 1600],
    )
    for key in ("restore_ms", "draw_ms", "total_engine_ms", "preflight_ms", "engine_call_ms", "verify_ms", "wrapper_ms", "total_tool_ms"):
        assert isinstance(res["timings"][key], (int, float))
    assert res["timings"]["restore_ms"] == 182.45
    assert res["timings"]["draw_ms"] == 421.15
    assert res["timings"]["total_engine_ms"] == 603.6
    assert res["timings"]["total_tool_ms"] >= res["timings"]["wrapper_ms"] >= 0.0


def test_contact_pb_state_and_multi_curve_preset(tmp_path: Path):
    t1 = uf.write_itasca_tab(tmp_path / "c1.tab", [(0.0, 0.0), (0.5, 55.0)])
    t2 = uf.write_itasca_tab(tmp_path / "c2.tab", [(0.0, 0.0), (0.5, 110.2)])
    expanded = uf._expand_preset({
        "preset": "multi_curve",
        "left_slots": [
            {"kind": "contact", "color_by": "pb_state", "translate": [-0.032, 0.0, 0.0], "legend_title": "胶结四态"},
            {"kind": "fracture", "color_by": "group", "group_colors": {"Default=tension": "red", "Default=shear": "blue"}, "translate": [0.032, 0.0, 0.0]},
        ],
        "charts": [{
            "series": [
                {"table": "S1", "tab_path": str(t1), "name": "0.5x", "alias": "0.5x", "color": "green"},
                {"table": "S2", "tab_path": str(t2), "name": "1.0x", "alias": "1.0x", "color": "blue"},
            ],
            "title": "多曲线对比",
        }],
    })
    spec = uf._check_slots(expanded, "pfc3d")
    cmds = uf.build_lego_commands(uf.STYLES["paper"], "MC1", spec, "C:/out.png", (2400, 1600))
    assert any('numeric-property "pb_state"' in c for c in cmds)
    assert any("position 52 6 size 46 88" in c for c in cmds)
    assert any("table 'S1' import" in c for c in cmds) and any("table 'S2' import" in c for c in cmds)


def test_multi_curve_forbids_bare_charts_without_3d_slots(tmp_path: Path):
    t1 = uf.write_itasca_tab(tmp_path / "c1.tab", [(0.0, 0.0), (0.5, 55.0)])
    with pytest.raises(uf.FigureError, match="bare curve-only figures are forbidden"):
        uf._expand_preset({
            "preset": "multi_curve",
            "charts": [{"series": [{"table": "S1", "tab_path": str(t1), "color": "blue"}]}],
        })
    with pytest.raises(uf.FigureError, match="bare curve-only figures are forbidden"):
        uf._check_slots({
            "slots": [{
                "kind": "chart_table",
                "series": [{"table": "S1", "tab_path": str(t1), "color": "blue"}],
            }]
        }, "pfc3d")


def test_multi_curve_left_right_three_charts_and_legend_placement(tmp_path: Path):
    tabs = [uf.write_itasca_tab(tmp_path / f"t{i}.tab", [(0.0, 0.0), (1.0, float(i + 1))]) for i in range(3)]
    expanded = uf._expand_preset({
        "preset": "multi_curve",
        "layout": "left_right",
        "legend_placement": "right",
        "left_slots": [
            {"kind": "ball", "color_by": "displacement", "translate": [-0.028, 0.0, 0.0]},
            {"kind": "fracture", "color_by": "group", "translate": [0.028, 0.0, 0.0]},
        ],
        "charts": [
            {"series": [{"table": f"T{i}", "tab_path": str(tabs[i]), "color": "blue"}], "title": f"C{i}"}
            for i in range(3)
        ],
    })
    spec = uf._check_slots(expanded, "pfc3d")
    charts = [s for s in spec["slots"] if s["kind"] == "chart_table"]
    assert len(charts) == 3
    assert charts[0]["position"][1] > charts[1]["position"][1] > charts[2]["position"][1] >= 4.0
    assert all(c["size"][0] == 46.0 and c["size"][1] == pytest.approx(28.33, abs=0.02) for c in charts)
    cmds = uf.build_lego_commands(uf.STYLES["paper"], "MC3", spec, "C:/out.png", (2400, 1600))
    assert any("placement right size 25,45" in c for c in cmds)

    with pytest.raises(uf.FigureError, match="legend_placement"):
        uf._check_slots({**expanded, "legend_placement": "top"}, "pfc3d")


def test_multi_curve_top_bottom_dz_and_four_charts(tmp_path: Path):
    tabs = [uf.write_itasca_tab(tmp_path / f"tb{i}.tab", [(0.0, 0.0), (1.0, float(i + 1))]) for i in range(4)]
    expanded = uf._expand_preset({
        "preset": "multi_curve",
        "layout": "top_bottom",
        "chart_arrangement": "row",
        "top_slots": [
            {"kind": "ball", "color_by": "displacement", "translate": [-0.028, 0.0, 0.055]},
            {"kind": "fracture", "color_by": "group"},
        ],
        "charts": [
            {"series": [{"table": f"TB{i}", "tab_path": str(tabs[i]), "color": "red"}], "title": f"R{i}"}
            for i in range(4)
        ],
    })
    spec = uf._check_slots(expanded, "pfc3d")
    cmds = uf.build_lego_commands(uf.STYLES["paper"], "TB4", spec, "C:/out.png", (2400, 1600))
    assert any("translate (-0.028,0.0,0.055)" in c for c in cmds)
    assert any("translate (0.032,0.0,0.045)" in c for c in cmds)
    charts = [s for s in spec["slots"] if s["kind"] == "chart_table"]
    assert len(charts) == 4
    xs = [c["position"][0] for c in charts]
    assert xs == sorted(xs) and xs[0] == 4.0 and xs[-1] + charts[-1]["size"][0] <= 96.5

    stacked = uf._expand_preset({
        "preset": "multi_curve",
        "layout": "top_bottom",
        "chart_arrangement": "stack",
        "top_slots": [{"kind": "ball", "color_by": "displacement"}],
        "charts": [{"series": [{"table": f"TS{i}", "tab_path": str(tabs[i]), "color": "blue"}]} for i in range(3)],
    })
    s_charts = [s for s in uf._check_slots(stacked, "pfc3d")["slots"] if s["kind"] == "chart_table"]
    assert len(s_charts) == 3
    assert s_charts[0]["position"][1] > s_charts[1]["position"][1] > s_charts[2]["position"][1] >= 4.0


def test_fracture_age_and_age_norm_color_by(tmp_path: Path):
    tab = uf.write_itasca_tab(tmp_path / "nuc.tab", [(0.0, 0.0), (1.0, 100.0)])
    for cb in ("age", "age_norm"):
        expanded = uf._expand_preset({
            "preset": "multi_curve",
            "left_slots": [{"kind": "fracture", "color_by": cb, "legend_title": f"Crack ({cb})"}],
            "charts": [{"series": [{"table": "Nuc", "tab_path": str(tab), "color": "blue"}]}],
        })
        spec = uf._check_slots(expanded, "pfc3d")
        cmds = uf.build_lego_commands(uf.STYLES["paper"], "AGE1", spec, "C:/out.png", (2400, 1600))
        assert any(f'color-by numeric-property "{cb}"' in c and "ramp blue-cyan-white-yellow-red" in c for c in cmds)


def test_ball_group_color_by_with_and_without_group_colors(tmp_path: Path):
    tab = uf.write_itasca_tab(tmp_path / "layer.tab", [(0.0, 0.0), (1.0, 50.0)])

    # 1. Single-plot COLOR_BY
    cmds_single = uf.build_commands(
        uf.STYLES["paper"],
        "BG_SINGLE",
        [{"family": "ball", "color_by": "group"}],
        "Layered",
        None,
        "C:/single.png",
        (1600, 1000),
    )
    assert any('color-by text-attribute "group" Any' in c for c in cmds_single)

    # 2. LEGO multi_curve with auto named colors
    expanded_auto = uf._expand_preset({
        "preset": "multi_curve",
        "left_slots": [{"kind": "ball", "color_by": "group", "legend_title": "Bedding Groups"}],
        "charts": [{"series": [{"table": "L0", "tab_path": str(tab), "color": "blue"}]}],
    })
    spec_auto = uf._check_slots(expanded_auto, "pfc3d")
    cmds_auto = uf.build_lego_commands(uf.STYLES["paper"], "BG_AUTO", spec_auto, "C:/auto.png", (2400, 1600))
    ball_cmd_auto = next(c for c in cmds_auto if "item create ball active on" in c)
    assert 'color-by text-attribute "group" Any color-options named maximum-names 1000000 name-controls true' in ball_cmd_auto
    assert not ball_cmd_auto.endswith("name-controls true")  # legend clause follows color-options

    # 3. LEGO multi_curve with explicit group_colors mapping
    expanded_map = uf._expand_preset({
        "preset": "multi_curve",
        "left_slots": [{
            "kind": "ball",
            "color_by": "group",
            "group_colors": {"01_layer": "red", "02_layer": "blue"},
        }],
        "charts": [{"series": [{"table": "L1", "tab_path": str(tab), "color": "blue"}]}],
    })
    spec_map = uf._check_slots(expanded_map, "pfc3d")
    cmds_map = uf.build_lego_commands(uf.STYLES["paper"], "BG_MAP", spec_map, "C:/map.png", (2400, 1600))
    ball_cmd_map = next(c for c in cmds_map if "item create ball active on" in c)
    assert "colors global off clear" in ball_cmd_map
    assert 'label "01_layer" active on color \'red\'' in ball_cmd_map
    assert 'label "02_layer" active on color \'blue\'' in ball_cmd_map


def test_ball_axial_stress_color_by(tmp_path: Path):
    tab = uf.write_itasca_tab(tmp_path / "stress.tab", [(0.0, 0.0), (1.0, 100.0)])
    expanded = uf._expand_preset({
        "preset": "multi_curve",
        "left_slots": [{"kind": "ball", "color_by": "axial_stress", "translate": [0.0, 0.0, 0.0], "legend_title": "Axial Stress (MPa)"}],
        "charts": [{"series": [{"table": "S", "tab_path": str(tab), "color": "red"}]}],
    })
    spec = uf._check_slots(expanded, "pfc3d")
    cmds = uf.build_lego_commands(uf.STYLES["paper"], "AXIAL_STRESS", spec, "C:/stress.png", (2400, 1600))
    ball_cmd = next(c for c in cmds if "item create ball active on" in c)
    assert 'color-by numeric-attribute "extra" 1' in ball_cmd
    assert "ramp blue-white-red" in ball_cmd
