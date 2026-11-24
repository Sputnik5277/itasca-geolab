"""Contract tests for PlotBackend and MonitorBackend across all product plugins."""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

# Ensure repo root and src/ are on sys.path for plugins and itasca_personal imports
REPO_ROOT = Path(__file__).resolve().parent.parent
SRC = REPO_ROOT / "src" / "itasca_personal"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from itasca_personal.monitor_backend import HistorySpec, MonitorBackend
from itasca_personal.plot_backend import PlotBackend
from plugins import flac3d, pfc2d, pfc3d


class MockEngine:
    """Mock engine to record command invocations."""

    def __init__(self):
        self.commands = []

    def command(self, cmd: str):
        self.commands.append(cmd)


@pytest.mark.parametrize("backend", [pfc3d.PFC3D(), pfc2d.PFC2D(), flac3d.FLAC3D()])
def test_backend_is_product_agnostic(backend):
    """Every backend instance implements both protocols with non-empty name and integer ports."""
    assert isinstance(backend, PlotBackend)
    assert isinstance(backend, MonitorBackend)
    assert isinstance(backend.name, str) and len(backend.name) > 0
    assert isinstance(backend.ports, tuple)
    assert len(backend.ports) >= 1
    assert all(isinstance(p, int) for p in backend.ports)


@pytest.mark.parametrize("backend", [pfc3d.PFC3D(), pfc2d.PFC2D(), flac3d.FLAC3D()])
def test_item_keywords_shape(backend):
    """item_keywords returns dict[str, set[str]]."""
    keywords = backend.item_keywords()
    assert isinstance(keywords, dict)
    for k, v in keywords.items():
        assert isinstance(k, str)
        assert isinstance(v, set)
        assert all(isinstance(item, str) for item in v)


@pytest.mark.parametrize("backend", [pfc3d.PFC3D(), pfc2d.PFC2D(), flac3d.FLAC3D()])
def test_color_channels_shape(backend):
    """color_channels returns dict[str, str]."""
    channels = backend.color_channels()
    assert isinstance(channels, dict)
    for k, v in channels.items():
        assert isinstance(k, str)
        assert isinstance(v, str)


@pytest.mark.parametrize("backend", [pfc3d.PFC3D(), pfc2d.PFC2D(), flac3d.FLAC3D()])
def test_copy_source_returns_str_or_none(backend):
    """copy_source returns str or None and never raises on unknown roles."""
    assert backend.copy_source("unknown_arbitrary_role_xyz") is None
    res = backend.copy_source("system")
    assert res is None or isinstance(res, str)


@pytest.mark.parametrize("backend", [pfc3d.PFC3D(), pfc2d.PFC2D(), flac3d.FLAC3D()])
def test_legend_spec_is_subset_of_known(backend):
    """legend_spec returns set[str]."""
    spec = backend.legend_spec("structure-cable")
    assert isinstance(spec, set)
    assert all(isinstance(opt, str) for opt in spec)


@pytest.mark.parametrize("backend", [pfc3d.PFC3D(), pfc2d.PFC2D(), flac3d.FLAC3D()])
def test_monitor_contract(backend, tmp_path):
    """Monitor backend declares specs, constructs stop criteria, and exports CSV."""
    specs = [
        HistorySpec(name="test_stress", quantity="stress", unit="Pa", source="gauge_1"),
        HistorySpec(name="test_disp", quantity="displacement", unit="m", source="wall_top"),
    ]
    ids = backend.declare(None, specs)
    assert isinstance(ids, list)
    assert len(ids) == len(specs)

    data = backend.read(None, ids)
    assert isinstance(data, dict)
    assert set(data.keys()) == set(ids)

    crit = backend.stop_criterion("cycle_limit", cycles=500)
    assert isinstance(crit, str) and len(crit) > 0

    csv_path = tmp_path / f"monitor_{backend.name}.csv"
    backend.export_csv({ids[0]: [1.0, 2.0], ids[1]: [0.1, 0.2]}, str(csv_path), {"case": "dummy"})
    assert csv_path.exists()
    assert csv_path.with_suffix(".json").exists()


def test_builtin_plot_assembly_methods():
    """Verify built-in high-level methods for canvas preparation and YaHei title injection."""
    engine = MockEngine()
    backend = pfc2d.PFC2D()

    # 1. Canvas prep
    backend.prepare_canvas(engine, target="view1", source_role="system")
    assert any("background 'white'" in cmd for cmd in engine.commands)
    assert any("placement right" in cmd for cmd in engine.commands)

    # 2. Legend title with YaHei font
    backend.apply_legend_title(engine, "view1", item_index=1, title="测试标题", size=40)
    assert any("family 'Microsoft YaHei' size 40" in cmd for cmd in engine.commands)

    # 3. Fracture overlay
    idx = backend.add_fracture_overlay(engine, "view1", color_by="dfn name", title="裂纹层")
    assert idx == 2
    assert any("item create fracture" in cmd for cmd in engine.commands)

    # 4. History chart composition
    backend.compose_history_chart(
        engine, "chart_view", hist_x="2", hist_y="1", label_x="位移 (m)", label_y="荷载 (N)", reversed_x=True
    )
    assert any("item modify 1 active off" in cmd for cmd in engine.commands)
    assert any("reversed-x on" in cmd for cmd in engine.commands)


def test_kernel_files_have_no_product_names():
    """内核不该认识任何产品名。"""
    for f in ("plot_backend.py", "monitor_backend.py"):
        text = (SRC / f).read_text(encoding="utf-8")
        assert not re.search(r"pfc3d|pfc2d|flac3d|3dec", text, re.I), f"{f} contains product name!"
