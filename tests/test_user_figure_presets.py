"""Regression tests for Plot module preset upgrades (Poteto red-to-green gate)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from PIL import Image

from itasca_personal import user_figure as uf


def test_multi_curve_left_right_preserves_horizontal_offset_on_custom_view() -> None:
    """Custom oblique view in left_right must not wipe out the left-viewport center offset."""
    content = {
        "preset": "multi_curve",
        "layout": "left_right",
        "left_slots": [{"kind": "ball", "color_by": "displacement"}],
        "charts": [{"series": [{"table": "t1", "tab_path": "dummy.tab", "name": "s1"}]}],
        "view": {"projection": "perspective", "magnification": 1.0, "center": [0.0, 0.0, 0.0], "eye": [0.16, -0.22, 0.14], "roll": 0.0},
    }
    expanded = uf._expand_preset(content)
    v = expanded["view"]
    assert v["center"][0] >= 0.06
    assert abs((v["eye"][0] - v["center"][0]) - 0.16) < 1e-6


def test_multi_curve_grid_arrangement_2x3() -> None:
    """chart_arrangement='grid' must produce 6 non-overlapping 2x3 chart rects."""
    content = {
        "preset": "multi_curve",
        "layout": "top_bottom",
        "chart_arrangement": "grid",
        "top_slots": [{"kind": "ball", "color_by": "displacement"}],
        "charts": [
            {"series": [{"table": f"t{i}", "tab_path": f"d{i}.tab", "name": f"s{i}"}]}
            for i in range(6)
        ],
    }
    expanded = uf._expand_preset(content)
    charts = [s for s in expanded["slots"] if s["kind"] == "chart_table"]
    assert len(charts) == 6
    xs = sorted({round(c["position"][0], 2) for c in charts})
    ys = sorted({round(c["position"][1], 2) for c in charts})
    assert len(xs) == 3
    assert len(ys) == 2


def test_multi_curve_auto_y_range_headroom(tmp_path: Path) -> None:
    """Charts without explicit y_range should get ~5% top headroom from .tab data."""
    tab = tmp_path / "sample.tab"
    tab.write_text("stress vs strain\n3 0.0\n0.0 0.0\n0.5 50.0\n1.0 100.0\n", encoding="utf-8")
    content = {
        "preset": "multi_curve",
        "layout": "left_right",
        "left_slots": [{"kind": "ball", "color_by": "none"}],
        "charts": [{"series": [{"table": "s", "tab_path": str(tab), "name": "s"}]}],
    }
    expanded = uf._expand_preset(content)
    ch = [s for s in expanded["slots"] if s["kind"] == "chart_table"][0]
    assert ch["y_range"] is not None
    assert ch["y_range"][1] >= 104.5


@pytest.mark.asyncio
async def test_panel_grid_preset_stitches_panels_and_preserves_provenance(tmp_path: Path) -> None:
    """panel_grid must render each panel .sav via user_figure and stitch a 2400x1600 composite PNG."""
    savs = []
    for n in (0, 10, 20):
        p = tmp_path / f"ft{n}.sav"
        p.write_bytes(b"sav")
        savs.append({"sav": str(p), "label": f"N={n}"})

    async def fake_render(style_id, model_source, content, output_path, size=None):
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        w, h = size or [800, 1000]
        Image.new("RGB", (w, h), (255, 255, 255)).save(out)
        return {"output_path": str(out), "image": {"width": w, "height": h, "bytes": out.stat().st_size, "sha256": "abc"}}

    out_png = tmp_path / "grid.png"
    with patch.object(uf, "render", new=AsyncMock(side_effect=fake_render)):
        res = await uf.render_panel_grid(
            style_id="default",
            content={
                "preset": "panel_grid",
                "title": "N=0..20 Test",
                "panels": savs,
                "views": ["front", "top"],
                "slots_template": [{"kind": "ball", "color_by": "group"}],
            },
            output_path=str(out_png),
            size=[2400, 1600],
        )

    assert out_png.exists()
    with Image.open(out_png) as im:
        assert im.size == (2400, 1600)
    assert len(res["panel_sources"]) == 3


def test_xray_cracks_defaults_enforce_high_transparency_pale_balls() -> None:
    """High-transparency pale ball defaults must be exposed on user_figure for crack visibility."""
    d = uf.XRAY_CRACK_BALL_DEFAULTS
    assert d["transparency"] >= 85
    assert d["group_colors"]["Default=rock"] == "wheat"
    assert d["group_colors"]["Default=water"] == "lightgray"


def test_colocated_ball_and_fracture_auto_enforces_xray_transparency() -> None:
    """Co-located ball + fracture without explicit transparency must auto-default to 86 (X-ray crack visibility)."""
    spec = uf._check_slots({
        "slots": [
            {"kind": "ball", "color_by": "group"},
            {"kind": "fracture", "color_by": "group"},
        ]
    }, "pfc3d")
    ball_slot = [s for s in spec["slots"] if s["kind"] == "ball"][0]
    assert ball_slot["transparency"] == 86
