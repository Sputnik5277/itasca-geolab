"""G6 full-chain Block 1->2->3->4->6->5 E2E wiring & poteto regression gates."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from mcp.server.fastmcp import FastMCP

from itasca_personal import errors as err_mod, incident as inc_mod, index as index_shim, patterns as pat_mod, server, task_context as tc_mod
from itasca_personal.closeout import closeout_service, CloseoutInput
from itasca_personal.closeout.writeback import emit_closeout_writeback
from itasca_personal.code import preflight_gate, rea151_linter
from itasca_personal.knowledge import doc900_overlay, fts_store
from itasca_personal.monitor import MonitorQuery, build_monitor_snapshot, classify_pb_event
from itasca_personal.plot import PlotRequest, figure_render, validate_plot_request


def _isolate_writeback_stores(tmp_path: Path, monkeypatch) -> None:
    big_idx = tmp_path / "unified_search_index.json"
    big_idx.write_bytes(b"{}" + b" " * 51_000_000)
    monkeypatch.setattr(index_shim, "INDEX_PATH", big_idx)
    monkeypatch.setattr(index_shim, "BASE_DIR", tmp_path)
    monkeypatch.setattr(index_shim, "RECORDS_DIR", tmp_path / "records")
    monkeypatch.setattr(err_mod, "ERRORS_DIR", tmp_path / "records" / "errors")
    monkeypatch.setattr(err_mod, "ERROR_LOG_PATH", tmp_path / "records" / "errors" / "error_log.jsonl")
    monkeypatch.setattr(pat_mod, "PATTERNS_DIR", tmp_path / "records" / "patterns")
    monkeypatch.setattr(pat_mod, "PATTERN_LOG_PATH", tmp_path / "records" / "patterns" / "pattern_log.jsonl")
    monkeypatch.setattr(inc_mod, "LEDGER_PATH", tmp_path / "evolution_ledger.jsonl")
    monkeypatch.setattr(fts_store, "DEFAULT_FTS_DB_PATH", tmp_path / "knowledge_fts.sqlite3")


def _make_valid_own_case(cdir: Path) -> Path:
    (cdir / "outputs" / "plots").mkdir(parents=True, exist_ok=True)
    (cdir / "evidence").mkdir(parents=True, exist_ok=True)
    (cdir / "outputs" / "results_summary.json").write_text(json.dumps({"ok": True}), encoding="utf-8")
    import struct, zlib
    def _mk_valid_png(w: int = 800, h: int = 600) -> bytes:
        def _c(t: bytes, d: bytes) -> bytes:
            x = t + d
            return struct.pack(">I", len(d)) + x + struct.pack(">I", zlib.crc32(x) & 0xFFFFFFFF)
        ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
        ra = b"\x00" + b"\x10\x30\x50" * w
        rb = b"\x00" + b"\xe0\x90\x20" * w
        return b"\x89PNG\r\n\x1a\n" + _c(b"IHDR", ihdr) + _c(b"IDAT", zlib.compress((ra + rb) * (h // 2))) + _c(b"IEND", b"")
    (cdir / "outputs" / "plots" / "fig1.png").write_bytes(_mk_valid_png())
    (cdir / "outputs" / "plots" / "fig1.p3prj").write_text("prj", encoding="utf-8")
    (cdir / "evidence" / "autoloop-closeout.json").write_text("{}", encoding="utf-8")
    return cdir


def _call_registered_closeout(case_id: str | None = None, case_dir: str | None = None) -> dict:
    mcp = FastMCP("g6-test")
    closeout_service.register(mcp)
    tool = asyncio.run(mcp.get_tool("itasca_case_closeout")) if hasattr(mcp, "get_tool") else None
    if tool is not None:
        return tool.fn(case_id=case_id, case_dir=case_dir)
    tools = {t.name: t for t in asyncio.run(mcp.list_tools())}
    assert "itasca_case_closeout" in tools
    # FastMCP tool manager fallback
    return asyncio.run(mcp.call_tool("itasca_case_closeout", {k: v for k, v in {"case_id": case_id, "case_dir": case_dir}.items() if v is not None}))


def test_g1_live_mcp_closeout_emits_bidirectional_writeback_isolated(tmp_path: Path, monkeypatch) -> None:
    # 1. Safety valve: unisolated pytest targeting live RECORDS_DIR must skip, never pollute live DB
    iso = emit_closeout_writeback(CloseoutInput(case_id="safety_probe"), verdict="PASS", summary_text="probe")
    assert iso and iso[0].status == "SKIPPED" and iso[0].substore == "isolated_test"

    # 2. Isolated tmp_path stores: live MCP tool must emit PASS_PATTERN & FAIL_ERROR + CANDIDATE
    _isolate_writeback_stores(tmp_path, monkeypatch)
    cdir = _make_valid_own_case(tmp_path / "own_pass_case")

    mcp = FastMCP("g6-test")
    closeout_service.register(mcp)
    fn = mcp._tool_manager._tools["itasca_case_closeout"].fn

    ok_res = fn(case_dir=str(cdir))
    assert ok_res["ok"] is True
    receipts_ok = ok_res["data"].get("writeback_receipts")
    assert isinstance(receipts_ok, list) and any(r["status"] == "PASS_PATTERN" for r in receipts_ok)
    assert any((tmp_path / "records" / "patterns").rglob("*.md"))

    bad_dir = tmp_path / "own_fail_case"
    bad_dir.mkdir(parents=True, exist_ok=True)
    fail_res = fn(case_dir=str(bad_dir))
    assert fail_res["ok"] is False
    receipts_fail = fail_res["data"].get("writeback_receipts")
    assert isinstance(receipts_fail, list)
    statuses = {r["status"] for r in receipts_fail}
    assert {"FAIL_ERROR", "CANDIDATE"}.issubset(statuses)
    assert any((tmp_path / "records" / "errors").rglob("*.md"))
    assert (tmp_path / "evolution_ledger.jsonl").is_file()


def test_g2_figure_render_enforces_slot_validator_at_second_zero(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(figure_render, "_check_product", lambda: "pfc3d")
    async def _forbid_engine(*_a, **_kw):
        raise AssertionError("engine must not be called when slot_validator fails")
    monkeypatch.setattr(figure_render, "_engine", _forbid_engine)

    out_png = str(tmp_path / "out.png")
    sav_p = tmp_path / "model.sav"
    sav_p.write_bytes(b"SAV")
    src = {"kind": "sav", "path": str(sav_p)}

    bad_cases = [
        {"slots": [{"kind": "bogus_slot"}]},
        {"slots": [{"kind": "ball"}], "dpi": 50},
        {"slots": [{"kind": "ball"}], "orphan_ball_cnt": 3},
        {"slots": [{"kind": "ball"}], "headless_udec": True, "raw_commands": "plot create 'x'"},
        {"slots": [{"kind": "chart_table", "entities": ["axial_stress"], "isrm_sign": "tension_positive"}]},
    ]
    for content in bad_cases:
        with pytest.raises(figure_render.FigureError) as ei:
            asyncio.run(figure_render.render("default", src, content, out_png))
        assert ei.value.code == "plot_slot_validation_failed"


def test_g3_fts5_seed_from_records_and_task_context_overlay(tmp_path: Path, monkeypatch) -> None:
    rdir = tmp_path / "records"
    (rdir / "errors").mkdir(parents=True)
    (rdir / "experiences").mkdir(parents=True)
    (rdir / "patterns" / "pfc").mkdir(parents=True)
    (rdir / "code_history" / "pfc" / "sess_demo").mkdir(parents=True)

    (rdir / "errors" / "e1.md").write_text("---\nid: error:e1\ntitle: wallzone error\nsoftware: flac3d\nversion: 9.0\n---\nwallzone fix", encoding="utf-8")
    (rdir / "experiences" / "x1.md").write_text("---\nid: experience:x1\ntitle: bond rotation note\nsoftware: pfc3d\nversion: 9.0\n---\nrotation", encoding="utf-8")
    (rdir / "patterns" / "pfc" / "p1.md").write_text("---\ntitle: triaxial pattern\n---\n## Model Setup\nwallzone servo", encoding="utf-8")
    (rdir / "code_history" / "pfc" / "sess_demo" / "history.json").write_text(
        json.dumps({"session": "sess_demo", "software": "pfc3d", "product_version": "9.0", "versions": [{"file": "v001.py", "label": "init", "notes": "wallzone"}]}),
        encoding="utf-8",
    )

    db_p = tmp_path / "knowledge_fts.sqlite3"
    r1 = fts_store.seed_from_records(records_dir=rdir, db_path=db_p)
    r2 = fts_store.seed_from_records(records_dir=rdir, db_path=db_p)
    assert r1["seeded_total"] == 4
    assert r1["db_count"] == 4
    assert r2["db_count"] == 4
    assert len(fts_store.search_fts("wallzone", db_path=db_p)) >= 1

    ov_dir = tmp_path / "ov_wallzone"
    ov_dir.mkdir(parents=True)
    (ov_dir / "wallzone_guide.md").write_text("wallzone servo boundary coupling in 9.0", encoding="utf-8")
    monkeypatch.setattr(doc900_overlay, "DEFAULT_OVERLAY_ROOTS", {"wad_wallzone": ov_dir})
    monkeypatch.setattr(fts_store, "DEFAULT_FTS_DB_PATH", db_p)

    ctx = tc_mod.task_context("wallzone", software="pfc3d", limit=1)
    assert "overlay_900_hits" in ctx
    assert 1 <= len(ctx["overlay_900_hits"]) <= 6
    assert ctx["fts5_count"] == 4


def test_g4_server_instructions_include_subagent_model_discipline() -> None:
    inst = server.mcp.instructions or ""
    assert "Subagent Model Discipline" in inst
    assert "Flash" in inst
    assert "inherit" in inst


def test_g5_preflight_blocks_seaborn_cv2_plotly_and_rea151_blocks_flac3d_missing_large_strain() -> None:
    for lib in ("import seaborn", "import cv2", "import plotly.express as px"):
        with pytest.raises(preflight_gate.WorkflowError):
            preflight_gate.preflight(code=f"{lib}\nx = 1\n", reserve_hops=False)

    bad_f3 = "model new\nzone create brick size 2 2 2\nmodel solve\n"
    viols = rea151_linter.find_rea151_violations(bad_f3, filename="bad_case.f3dat")
    assert any(v["rule"] == "V9_FLAC3D_MISSING_LARGE_STRAIN" and v["severity"] == "CRITICAL" for v in viols)

    good_f3 = "model new\nprogram threads 8\nmodel large-strain off\nzone create brick size 2 2 2\nmodel solve\n"
    assert rea151_linter.find_rea151_violations(good_f3, filename="good_case.f3dat") == []


def test_g6_block1_to_block6_to_block5_to_block1_closed_loop(tmp_path: Path, monkeypatch) -> None:
    _isolate_writeback_stores(tmp_path, monkeypatch)
    ov_dir = tmp_path / "ov"
    ov_dir.mkdir(parents=True)
    (ov_dir / "coupling.md").write_text("coupled punch indentation flac3d pfc3d 9.0", encoding="utf-8")
    monkeypatch.setattr(doc900_overlay, "DEFAULT_OVERLAY_ROOTS", {"flac3d_doc": ov_dir})

    # Block 1: task_context
    ctx = tc_mod.task_context("coupled punch", software="pfc3d", limit=1)
    assert isinstance(ctx.get("overlay_900_hits"), list)

    # Block 2: preflight + rea151
    assert rea151_linter.find_rea151_violations("model new\nprogram threads 8\nmodel large-strain on\nmodel solve\n", filename="ok.f3dat") == []

    # Block 3: plot validator
    assert validate_plot_request(PlotRequest(slot_kind="C", entities=["axial_stress"], dpi=150))["ok"] is True

    # Block 4: monitor pb_classifier + telemetry
    ev_t = classify_pb_event("linearpbond", [10, 1, 2.5e6, 0.012])
    assert ev_t["category"] == "tension"
    snap = build_monitor_snapshot(MonitorQuery(run_id="e2e-punch"), step=100, live_refresh=True, pb_events=[ev_t])
    assert snap.crack_summary["pb_bond_break_tension"] == 1

    # Block 6 -> Block 5: closeout writes verified pattern + updates isolated FTS5
    cdir = _make_valid_own_case(tmp_path / "e2e_punch_case")
    mcp = FastMCP("g6-loop")
    closeout_service.register(mcp)
    fn = mcp._tool_manager._tools["itasca_case_closeout"].fn
    res = fn(case_dir=str(cdir))
    assert res["ok"] is True
    assert any(r["status"] == "PASS_PATTERN" for r in res["data"]["writeback_receipts"])

    # Block 1 again: newly closed-out case is searchable in FTS5
    hits = fts_store.search_fts("e2e_punch_case", db_path=tmp_path / "knowledge_fts.sqlite3")
    assert len(hits) >= 1
