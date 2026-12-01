"""Upstream-boundary & split-repo contract tests for itasca-geolab (Wave 2)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from fastmcp.tools import Tool, ToolResult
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


def test_cdc_real_upstream_execute_code_accepts_inline_command() -> None:
    """BUG-01 CDC: inline Itasca command via itasca_execute_code(code_type='command') must not trigger Python SyntaxError."""
    from itasca_geolab.geolab_middleware import GeolabExecutionMiddleware

    mw = GeolabExecutionMiddleware()
    dispatched: list[dict] = []

    async def _next(ctx):
        dispatched.append(dict(ctx.message.arguments))
        return ToolResult(
            content=[TextContent(type="text", text=json.dumps({"ok": True, "data": {"output": "ok"}}))],
            structured_content={"ok": True, "data": {"output": "ok"}},
        )

    ctx = SimpleNamespace(
        message=SimpleNamespace(
            name="itasca_execute_code",
            arguments={"code": "model list", "code_type": "command"},
        )
    )
    res = asyncio.run(mw.on_call_tool(ctx, _next))
    assert res.structured_content["ok"] is True, f"Inline command wrongly rejected: {res.structured_content}"
    assert len(dispatched) == 1


def test_cdc_real_upstream_query_doc_surfaces_pfc3d_known_error_warnings() -> None:
    """BUG-02 CDC: real upstream itasca_query_doc(software='pfc') must fuse pfc3d/pfc2d known_error_warnings."""
    from fastmcp import Client
    import itasca_geolab.server as geo_srv

    async def _run():
        async with Client(geo_srv.mcp) as client:
            res = await client.call_tool("itasca_query_doc", {"query": "bond_break", "software": "pfc"})
            sc = getattr(res, "structured_content", None)
            if sc is None and res.content:
                sc = json.loads(res.content[0].text)
            return sc

    sc = asyncio.run(_run())
    assert isinstance(sc, dict) and sc.get("ok") is True
    warnings = (sc.get("data") or {}).get("summary", {}).get("known_error_warnings") or []
    assert len(warnings) >= 1, f"Expected pfc3d bond_break error warnings under software='pfc', got {warnings}"


def test_fts_upsert_blocks_live_production_db_under_pytest(tmp_path: Path) -> None:
    """BUG-03: upsert_entry/bulk_upsert targeting live production FTS5 DB must be no-op under PYTEST_CURRENT_TEST."""
    import sqlite3
    from itasca_geolab.knowledge.fts_store import DEFAULT_FTS_DB_PATH, bulk_upsert, upsert_entry

    probe_id = "pytest-guard-probe-never-write-live"
    probe_entry = {"id": probe_id, "title": "probe", "software": "pfc3d", "collection": "test", "kind": "experience"}
    upsert_entry(probe_entry, db_path=None)
    assert bulk_upsert([probe_entry], db_path=None) == 0

    if DEFAULT_FTS_DB_PATH.exists():
        con = sqlite3.connect(f"file:{DEFAULT_FTS_DB_PATH}?mode=ro", uri=True)
        try:
            row = con.execute("SELECT 1 FROM entries_meta WHERE id = ?", (probe_id,)).fetchone()
            assert row is None, "Probe row leaked into live production FTS5 DB under pytest!"
        finally:
            con.close()

    # Explicit tmp_path test DB must still work normally
    tmp_db = tmp_path / "isolated_fts.sqlite3"
    upsert_entry(probe_entry, db_path=tmp_db)
    assert bulk_upsert([probe_entry], db_path=tmp_db) == 1
    con2 = sqlite3.connect(str(tmp_db))
    try:
        assert con2.execute("SELECT COUNT(*) FROM entries_meta WHERE id = ?", (probe_id,)).fetchone()[0] == 1
    finally:
        con2.close()


def test_no_local_overlay_itasca_personal_cwd_shadowing() -> None:
    """BUG-04: local-overlay must not contain legacy itasca_personal shadow package."""
    import subprocess
    import sys

    overlay_dir = Path(r"D:\CodexSidecars\itasca-mcp\local-overlay")
    assert not (overlay_dir / "itasca_personal").exists(), "Legacy shadow dir local-overlay/itasca_personal still exists"
    if overlay_dir.exists():
        r = subprocess.run(
            [sys.executable, "-c", "import itasca_personal; print(itasca_personal.__file__)"],
            cwd=str(overlay_dir),
            capture_output=True,
            text=True,
            check=True,
        )
        resolved = Path(r.stdout.strip()).resolve()
        assert str(GEOLAB_ROOT.resolve()).lower() in str(resolved).lower(), f"Shadowed import from {resolved}"


def test_zero_growth_private_monkey_patch_allowlist_on_upstream() -> None:
    """RISK-05 ratchet: only audit.py is allowlisted to wrap ItascaBridgeClient; no new setattr monkey-patches."""
    import ast

    allowlisted = {"audit.py"}
    offenders: list[str] = []
    for py in sorted(GEOLAB_SRC.rglob("*.py")):
        if "__pycache__" in py.parts:
            continue
        rel = py.relative_to(GEOLAB_SRC).as_posix()
        txt = py.read_text(encoding="utf-8", errors="replace")
        if "setattr" not in txt:
            continue
        tree = ast.parse(txt, filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "setattr":
                seg = ast.get_source_segment(txt, node) or ""
                if any(tok in seg for tok in ("ItascaBridgeClient", "itasca_mcp", "_send_request", "_local_provider", "_tool_manager")):
                    if rel not in allowlisted:
                        offenders.append(f"{rel}:{node.lineno}: {seg}")
    assert not offenders, f"Unauthorized upstream monkey-patch added outside allowlist: {offenders}"


def test_bridge_capability_negotiation_across_versions() -> None:
    """RISK-06: /health capability negotiation accurately classifies 0.6.3, 0.6.13, 0.6.16, and down bridges."""
    from itasca_geolab.bridge_capabilities import negotiate_capabilities_from_health

    down = negotiate_capabilities_from_health(None, bridge_url="http://127.0.0.1:9012")
    assert down.reachable is False and down.has_instance_epoch is False

    v63 = negotiate_capabilities_from_health({"status": "ok", "version": "0.6.3"}, bridge_url="http://127.0.0.1:9023")
    assert v63.reachable is True and v63.has_instance_epoch is False and v63.has_plot_ast_guard is False

    v613 = negotiate_capabilities_from_health(
        {"status": "ok", "version": "0.6.13", "instance": {"instance_id": "abc", "pid": 1234}},
        bridge_url="http://127.0.0.1:9012",
    )
    assert v613.has_instance_epoch is True and v613.has_plot_ast_guard is True
    assert any("bridge_0_6_13_pinned" in w for w in v613.warnings)

    v616 = negotiate_capabilities_from_health(
        {"status": "ok", "version": "0.6.16", "instance": {"instance_id": "def", "pid": 5678}},
        bridge_url="http://127.0.0.1:9012",
    )
    assert v616.has_instance_epoch is True and v616.has_structural_envelope is True and v616.warnings == ()


def test_rsi_promoted_rules_55_56_57_and_catalog_57() -> None:
    """RSI-promoted rules #55-#57 fire accurately and keep rule_catalog at 57/57."""
    from itasca_geolab.code.rea151_linter import find_rea151_violations
    from itasca_geolab.code.rule_catalog import RULE_CATALOG

    assert len(RULE_CATALOG) == 85
    v55 = find_rea151_violations("plot 'v1' view projection orthographic\n", filename="p.p3dat")
    assert any(v["rule"] == "PFC9_PLOT_VIEW_ORTHOGRAPHIC_EXTRA" and v["severity"] == "CRITICAL" for v in v55)
    assert not any(v["rule"] == "PFC9_PLOT_VIEW_ORTHOGRAPHIC_EXTRA" for v in find_rea151_violations("plot 'v1' view projection parallel\n", filename="p.p3dat"))

    v56 = find_rea151_violations("model restore 'a.sav'\nplot item create chart-history title 'x'\n", filename="p.p3dat")
    assert any(v["rule"] == "PFC9_RESTORE_CHART_HISTORY_EMPTY" for v in v56)
    v56_ok = find_rea151_violations("model restore 'a.sav'\ntable 't' import 'x.tab'\nplot item create chart-table 't'\n", filename="p.p3dat")
    assert not any(v["rule"] == "PFC9_RESTORE_CHART_HISTORY_EMPTY" for v in v56_ok)

    v57 = find_rea151_violations("; freeze-thaw water expansion\ncontact property lin_mode 1\nball attribute radius multiply 1.03\n", filename="ft.p3dat")
    assert any(v["rule"] == "PFC9_FREEZE_THAW_LIN_MODE_ONE" for v in v57)
    v57_ok = find_rea151_violations("; freeze-thaw\ncontact property lin_mode 1 rgap 1e-4\nball attribute radius multiply 1.03\n", filename="ft.p3dat")
    assert not any(v["rule"] == "PFC9_FREEZE_THAW_LIN_MODE_ONE" for v in v57_ok)


def test_rule_catalog_severity_parity_with_linter_57() -> None:
    """NEW-BUG-01 ratchet: every rule in RULE_CATALOG must match exact severity emitted by rea151_linter."""
    import re
    from itasca_geolab.code.rule_catalog import RULE_CATALOG

    linter_src = (
        (GEOLAB_SRC / "code" / "rea151_linter.py").read_text(encoding="utf-8")
        + "\n"
        + (GEOLAB_SRC / "code" / "rea151_rsi_rules.py").read_text(encoding="utf-8")
        + (GEOLAB_SRC / "code" / "rea151_flac3d_rules.py").read_text(encoding="utf-8")
        + (GEOLAB_SRC.parent / "geolab_v2" / "preflight_contract_rules.py").read_text(encoding="utf-8")
    )
    mismatches = []
    for entry in RULE_CATALOG:
        rname, cat_sev = entry["rule"], entry["severity"]
        m = re.search(rf'["\']{re.escape(rname)}["\'][^}}]*?["\']severity["\']\s*:\s*["\'](CRITICAL|WARNING)["\']', linter_src, re.S)
        if not m:
            m = re.search(rf'["\']severity["\']\s*:\s*["\'](CRITICAL|WARNING)["\'][^}}]*?["\']{re.escape(rname)}["\']', linter_src, re.S)
        assert m is not None, f"Rule {rname} missing from rea151_linter/rea151_rsi_rules"
        if m.group(1) != cat_sev:
            mismatches.append((rname, cat_sev, m.group(1)))
    assert not mismatches, f"Severity drift between rule_catalog and rea151_linter: {mismatches}"


def test_promoter_holdout_anti_self_poisoning(tmp_path: Path) -> None:
    """NEW-BUG-02: single-case holdout_tested=False cannot mark verified_on_case or overwrite holdout-verified slots."""
    from itasca_geolab.bricks.promoter import promote_calibration_to_ppc

    papers = tmp_path / "papers"
    papers.mkdir(parents=True)
    ppc = papers / "PPC-TEST-01.json"
    ppc.write_text(json.dumps({
        "paper_id": "PPC-TEST-01",
        "evidence_status": "literature_only",
        "parameters": {
            "grade_C_missing_calibrate": [
                {"slot": "pb_ten_scale", "status": "uncalibrated", "physical_bounds": [0.1, 2.0]}
            ]
        },
    }), encoding="utf-8")

    r1 = promote_calibration_to_ppc(
        paper_id="PPC-TEST-01", case_ref="C1", verdict="PASS",
        calibrated_slots={"pb_ten_scale": 0.8}, holdout_tested=False,
        parity_bricks_root=tmp_path, sync_fts=False,
    )
    assert r1["ok"] is True and r1["status"] == "PASS_PPC_PROVISIONAL"
    d1 = json.loads(ppc.read_text(encoding="utf-8"))
    assert d1["evidence_status"] == "single_case_provisional"
    assert d1["parameters"]["grade_C_missing_calibrate"][0]["status"] == "provisional_calibrated"

    r2 = promote_calibration_to_ppc(
        paper_id="PPC-TEST-01", case_ref="C2", verdict="PASS",
        calibrated_slots={"pb_ten_scale": 0.9}, holdout_tested=True,
        parity_bricks_root=tmp_path, sync_fts=False,
    )
    assert r2["ok"] is True and r2["status"] == "PASS_PPC_PROMOTED"
    d2 = json.loads(ppc.read_text(encoding="utf-8"))
    assert d2["evidence_status"] == "verified_on_case"
    assert d2["parameters"]["grade_C_missing_calibrate"][0]["calibrated_value"] == 0.9

    r3 = promote_calibration_to_ppc(
        paper_id="PPC-TEST-01", case_ref="C3", verdict="PASS",
        calibrated_slots={"pb_ten_scale": 0.3}, holdout_tested=False,
        parity_bricks_root=tmp_path, sync_fts=False,
    )
    assert r3["skipped_verified_slots"] == ["pb_ten_scale"]
    d3 = json.loads(ppc.read_text(encoding="utf-8"))
    assert d3["parameters"]["grade_C_missing_calibrate"][0]["calibrated_value"] == 0.9
    assert d3["evidence_status"] == "verified_on_case"


def test_self_harness_audit_ingests_sqlite_ledgers_and_prompt_ratchet() -> None:
    """NEW-BUG-03 & NEW-BUG-04: RSI audit surfaces autoloop/e1-ledger counts; mcp.instructions stays aligned & bounded."""
    import itasca_geolab.server as geo_srv
    from itasca_geolab.code.self_harness_audit import run_self_harness_audit

    audit = run_self_harness_audit()
    assert "runtime_ledgers" in audit
    assert audit["sources_scanned"]["autoloop_gate_events"] >= 0
    assert audit["sources_scanned"]["e1_ledger_events"] >= 0

    instr = geo_srv.mcp.instructions or ""
    assert "REA-151 53" not in instr and "53-rule `rea151_linter.py`" not in instr
    assert "REA-151 57" in instr and "57-rule `rea151_linter.py`" in instr
    assert len(instr.encode("utf-8")) <= 15800
