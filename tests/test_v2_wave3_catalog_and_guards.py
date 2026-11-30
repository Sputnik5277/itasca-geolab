"""Regression tests for Wave 3: quote-safe INVALID_PLOT_KEYWORD, catalog resources, strict preset, job filters & warnings."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from geolab_v2.admission import AdmissionPipeline
from geolab_v2.capabilities import CapabilityRegistry
from geolab_v2.case_bridge import build_v2_preset_render_code, validate_v2_preset
from geolab_v2.catalog_port import get_catalog_domain
from geolab_v2.knowledge_port import KnowledgePort
from geolab_v2.mcp_server import V2_INSTRUCTIONS, build_v2_server
from geolab_v2.supervisor import OutOfProcessSupervisor


def test_wave3_fish_string_literal_clears_both_55_and_invalid_plot_keyword() -> None:
    """local msg = 'plot view projection orthographic' must admit cleanly; real invalid plot still blocks."""
    pipe = AdmissionPipeline()
    ok_res = pipe.evaluate(
        product="pfc3d",
        script_text="fish define dbg\n  local msg = 'plot view projection orthographic'\nend\n",
        operation="solve",
        language="dat",
    )
    assert ok_res.admitted is True, [v.__dict__ for v in ok_res.violations]
    assert not any(v.rule_id in ("PFC9_INVALID_PLOT_KEYWORD", "PFC9_PLOT_VIEW_ORTHOGRAPHIC_EXTRA") for v in ok_res.violations)

    bad_res = pipe.evaluate(
        product="pfc3d",
        script_text="plot 'v1' view projection orthographic\n",
        operation="solve",
        language="dat",
    )
    assert bad_res.admitted is False
    assert any(v.rule_id == "PFC9_INVALID_PLOT_KEYWORD" for v in bad_res.violations)


def test_wave3_catalog_domains_and_mcp_server_contract(tmp_path: Path) -> None:
    """Verify 7 tools preserved, V2_INSTRUCTIONS <= 2048B, and itasca://catalog/{domain} exposes 7-module L0/L1."""
    assert len(V2_INSTRUCTIONS.encode("utf-8")) <= 2048
    assert "itasca://catalog/{domain}" in V2_INSTRUCTIONS
    assert "itasca_geolab.plot" in V2_INSTRUCTIONS

    for dom in ("theory", "monitor", "postprocess", "plot"):
        cat = get_catalog_domain(dom)
        assert cat["ok"] is True
        assert cat["domain"] == dom
    bad = get_catalog_domain("bogus")
    assert bad["ok"] is False and "valid_domains" in bad

    sup = OutOfProcessSupervisor(tmp_path / "rt", enforce_dual_host_lock=False)
    mcp = build_v2_server(sup)

    async def _check():
        tools = await mcp.list_tools()
        assert len(tools) == 7
        res_list = await mcp.read_resource("itasca://catalog/plot")
        items = getattr(res_list, "contents", res_list)
        doc = json.loads(items[0].content)
        assert doc["domain"] == "plot" and "flac_stress" in doc["v2_render_presets"]["flac3d"]

    asyncio.run(_check())


def test_wave3_strict_preset_validation_and_flac3d_presets() -> None:
    """Unknown preset raises ValueError with valid list; FLAC3D stress/plastic/pore_pressure presets emit valid commands."""
    with pytest.raises(ValueError, match="Unknown preset 'bogus_preset'.*Valid presets"):
        validate_v2_preset("pfc3d", "bogus_preset")

    for pr, kw in (
        ("flac_stress", "contour stress quantity zz"),
        ("flac_plastic", "label state"),
        ("flac_pore_pressure", "contour pore-pressure"),
    ):
        code = build_v2_preset_render_code("flac3d", pr, "a.sav", "a.png", "T")
        assert kw in code


def test_wave3_job_list_filters_artifact_exts_and_error_warning(tmp_path: Path, monkeypatch) -> None:
    """itasca_job(list) filters by trace_id/case_id; itasca_artifact accepts .json/.csv/.tab; KnowledgePort surfaces error_warning."""
    sup = OutOfProcessSupervisor(tmp_path / "rt", enforce_dual_host_lock=False)
    adm = sup.admission.evaluate(product="pfc3d", script_text="model new\n", operation="solve", language="dat", trace_id="trc-w3-a")
    j1, _ = sup.ledger.create_job(product="pfc3d", driver=adm.driver, operation="solve", admission=adm.to_dict(), idempotency_key="V04_Alpha_1", trace_id="trc-w3-a")
    j2, _ = sup.ledger.create_job(product="flac3d", driver=adm.driver, operation="solve", admission=adm.to_dict(), idempotency_key="Ch5_Beta_2", trace_id="trc-w3-b")
    by_tr = sup.list_jobs(trace_id="trc-w3-b")
    assert [x["job_id"] for x in by_tr["jobs"]] == [j2]
    by_cid = sup.list_jobs(case_id="V04_Alpha")
    assert [x["job_id"] for x in by_cid["jobs"]] == [j1]

    # Verify artifact .json/.csv/.tab + render invalid preset via MCP server
    mcp = build_v2_server(sup)
    json_f = tmp_path / "summary.json"
    json_f.write_text("{}", encoding="utf-8")
    blob = sup.cas.put_file(json_f, kind="summary")
    sup.ledger.register_blob(blob.sha256, blob.kind, blob.ext, blob.size_bytes, str(blob.path))

    async def _call():
        tools = {t.name: t.fn for t in await mcp.list_tools()}
        art = tools["itasca_artifact"](action="verify", sha256=blob.sha256, ext=".json")
        assert art["verified"] is True
        bad_ren = tools["itasca_render"](product="pfc3d", sav_cas_sha256=blob.sha256, preset="unknown_xyz")
        assert bad_ren["admitted"] is False and "Valid presets" in bad_ren["error"]["message"]

    asyncio.run(_call())

    # KnowledgePort surfaces error_warning instead of silent pass
    import itasca_geolab
    import itasca_geolab.errors  # ensure submodule is bound independent of test order
    monkeypatch.setattr(itasca_geolab, "errors", None)
    kq = KnowledgePort(CapabilityRegistry()).query("bond", product="pfc3d", limit=2)
    assert kq["error_warning"] is not None and "personal_errors:" in kq["error_warning"]
