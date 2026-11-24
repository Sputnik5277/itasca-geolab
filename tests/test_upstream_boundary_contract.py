"""Upstream-boundary & split-repo contract tests for itasca-geolab (Wave 2)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from fastmcp.tools.tool import Tool, ToolResult
from mcp.types import TextContent

import itasca_mcp

GEOLAB_ROOT = Path(__file__).resolve().parents[1]
GEOLAB_SRC = GEOLAB_ROOT / "src" / "itasca_geolab"
UPSTREAM_SRC = Path(itasca_mcp.__file__).resolve().parent


def test_zero_vendored_upstream_and_zero_reverse_imports() -> None:
    assert not (GEOLAB_ROOT / "src" / "itasca_mcp").exists(), "itasca-geolab must not vendor src/itasca_mcp"
    offenders = []
    for py in sorted(UPSTREAM_SRC.rglob("*.py")):
        txt = py.read_text(encoding="utf-8", errors="replace")
        if "itasca_personal" in txt or "itasca_geolab" in txt:
            offenders.append(str(py.relative_to(UPSTREAM_SRC)))
    assert not offenders, f"Upstream itasca_mcp must not import geolab/personal: {offenders}"


def test_cv12_itasca_personal_compat_shim_aliases_itasca_geolab() -> None:
    import itasca_geolab
    import itasca_personal
    import itasca_geolab.server as geo_srv
    import itasca_personal.server as pers_srv
    import itasca_geolab.contracts as geo_c
    import itasca_personal.contracts as pers_c

    assert pers_srv.mcp is geo_srv.mcp
    assert pers_c is geo_c
    assert getattr(itasca_personal, "__version__") == getattr(itasca_geolab, "__version__")


def test_zero_private_api_coupling_in_gui_plot_and_doc_loader() -> None:
    gp = (GEOLAB_SRC / "gui" / "gui_plot.py").read_text(encoding="utf-8")
    dl = (GEOLAB_SRC / "knowledge" / "doc_loader.py").read_text(encoding="utf-8")
    assert "_get_registrar" not in gp and "reg._widgets" not in gp
    assert "from itasca_mcp.tools.docs.commands import _command_prefix" not in dl
    assert "from itasca_mcp.tools.docs._common import resolve_doc_version" not in dl


def test_cv08_upstream_tools_receive_annotations_via_public_middleware() -> None:
    from itasca_geolab.geolab_middleware import UPSTREAM_TOOL_ANNOTATIONS, GeolabExecutionMiddleware

    mw = GeolabExecutionMiddleware()
    dummy_tools = [
        Tool(name=name, description="bare upstream tool", parameters={"type": "object", "properties": {}})
        for name in UPSTREAM_TOOL_ANNOTATIONS
    ]

    async def _next(_ctx):
        return dummy_tools

    out = asyncio.run(mw.on_list_tools(SimpleNamespace(), _next))
    by_name = {t.name: t for t in out}
    for name in UPSTREAM_TOOL_ANNOTATIONS:
        assert by_name[name].annotations is not None, f"Missing ToolAnnotations on {name}"
    assert "Script-writing rules:" in (by_name["itasca_execute_code"].description or "")


def test_cv09_cv11_external_corpus_resolves_fish_manuals_and_structure_plot_items() -> None:
    from itasca_geolab.corpus import CORPUS_RESOURCES_DIR
    from itasca_geolab.knowledge.doc_loader import _local_fish_manual, _resolve_pointer

    ptr = _local_fish_manual("flac", "flac3d/zone/doc/manual/zone_manual/fish_zone.area.html#function:zone.area")
    assert ptr is not None and ptr.startswith("_common/fish_docs/manual/fish_zone.area.html")
    resolved = _resolve_pointer(ptr)
    assert resolved is not None and resolved.is_file()
    for name in ("structure-beam.json", "structure-cable.json", "structure-hybrid.json"):
        assert (CORPUS_RESOURCES_DIR / "pfc" / "references" / "plot-items" / name).is_file()


def test_cv10_middleware_stamps_canonical_code_on_upstream_error_envelope() -> None:
    from itasca_geolab.geolab_middleware import GeolabExecutionMiddleware

    mw = GeolabExecutionMiddleware()
    bare_err = {"ok": False, "error": {"code": "bridge_unavailable", "message": "down"}}

    async def _next(_ctx):
        return ToolResult(
            content=[TextContent(type="text", text=json.dumps(bare_err))],
            structured_content=dict(bare_err),
        )

    ctx = SimpleNamespace(message=SimpleNamespace(name="itasca_list_tasks", arguments={}))
    res = asyncio.run(mw.on_call_tool(ctx, _next))
    assert res.structured_content["error"]["details"]["canonical_code"] == "itasca_bridge_unavailable"


def test_dep3_patch_queues_present_and_well_formed() -> None:
    for subdir, expected in [("itasca-mcp", 4), ("itasca-mcp-bridge", 5)]:
        pdir = GEOLAB_ROOT / "patches" / subdir
        series = [l.strip() for l in (pdir / "series").read_text(encoding="utf-8").splitlines() if l.strip()]
        assert len(series) == expected, f"{subdir}: expected {expected} patches, got {len(series)}"
        for fname in series:
            txt = (pdir / fname).read_text(encoding="utf-8")
            assert "Origin:" in txt and "diff --git " in txt
