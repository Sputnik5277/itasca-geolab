"""Pack 4 regression tests: FTS5 dual-BM25 fusion, RSI dual-root + 6 new signatures, scripts/ feedback, UDEC gate, fail_fast split."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP

from itasca_personal.bricks.fts_adapter import collect_parity_brick_entries
from itasca_personal.code.case_feedback_ingestor import ingest_case_to_parity_feedback
from itasca_personal.code.console_fail_fast import run_console_fail_fast
from itasca_personal.code.failure_cluster_ledger import cluster_failures_from_texts
from itasca_personal.code.sav_extractor import run_console_fail_fast as reexported_fail_fast
from itasca_personal.code.self_harness_audit import _auto_discover_artifacts
from itasca_personal.gui import udec_tools


def test_pack4_u41_fts_adapter_registers_new_capabilities() -> None:
    entries = collect_parity_brick_entries()
    ids = {e["id"] for e in entries}
    for expected in ("MON-01-3D", "CAP-PFC-HYGIENE", "CAP-AE-R-MW", "CAP-THEORY-ORACLE", "CAP-WAVE-M1-IN-MEMORY"):
        assert expected in ids, f"Missing capability {expected} in FTS5 adapter"


def test_pack4_u42_modern_failure_signatures_and_dual_root_discovery(tmp_path: Path) -> None:
    sample = "\n".join([
        "CORRUPT_SAV_MODAL_KILLED: Data format error on restore (integer bytepack)",
        "CONSOLE_SYNTAX_ERROR_KILLED: *** Unknown command",
        "pfc3d> energy mechanical on",
        "PREFLIGHT_BLOCKED (foo.f3dat L3): FLAC3D_REFLECT_WITHOUT_MERGE",
        "AE_CLUSTERING_COLLAPSED: n_events=1",
        "Visual review gate blocked closeout in evidence/render-review.json",
    ])
    cl = cluster_failures_from_texts([sample])
    sigs = {c["signature"] for c in cl["clusters"]}
    for exp in (
        "CORRUPT_SAV_BYTEPACK",
        "CONSOLE_SYNTAX_STALL",
        "LF_CALL_SWALLOW",
        "PREFLIGHT_BLOCKED",
        "AE_CLUSTER_COLLAPSED",
        "CLOSEOUT_VISUAL_BLOCKED",
    ):
        assert exp in sigs, f"Missing modern failure signature {exp}: {sigs}"

    r1 = tmp_path / "own_cases"
    r2 = tmp_path / "work"
    (r1 / "V02" / "evidence").mkdir(parents=True)
    (r1 / "V02" / "outputs" / "trials").mkdir(parents=True)
    (r1 / "V02" / "evidence" / "timing-ledger.jsonl").write_text('{"duration_sec": 10}\n', encoding="utf-8")
    (r1 / "V02" / "outputs" / "trials" / "run.log").write_text("ok\n", encoding="utf-8")
    (r2 / "old_case" / "evidence").mkdir(parents=True)
    (r2 / "old_case" / "evidence" / "timing-ledger.jsonl").write_text('{"duration_sec": 5}\n', encoding="utf-8")
    logs, ledgers = _auto_discover_artifacts([r1, r2])
    assert len(ledgers) == 2 and len(logs) == 1


def test_pack4_u43_case_feedback_scans_scripts_subdir_and_filters_contracts(tmp_path: Path) -> None:
    cdir = tmp_path / "V99_Test"
    (cdir / "scripts").mkdir(parents=True)
    (cdir / "outputs" / "plots").mkdir(parents=True)
    (cdir / "evidence").mkdir(parents=True)
    (cdir / "outputs" / "results_summary.json").write_text(json.dumps({"case_id": "V99", "title": "T"}), encoding="utf-8")
    (cdir / "scripts" / "run_main.p3dat").write_text("model new\n", encoding="utf-8")
    (cdir / "scripts" / "plot_all.py").write_text(
        "from itasca_personal.plot.ae_3d_bubble_plot import render_ae_3d_bubble_cylinder\n"
        "from itasca_personal.monitor.contracts import x\n",
        encoding="utf-8",
    )
    (cdir / "outputs" / "wave_m1_analysis_summary.json").write_text(
        json.dumps({"monitor_modules_used": ["contracts", "ae_statistics"], "plot_modules_used": ["ae_diagnostics_plot"]}),
        encoding="utf-8",
    )
    fb_dir = tmp_path / "fb"
    res = ingest_case_to_parity_feedback(cdir, feedback_dir=fb_dir)
    assert res["ok"] is True
    card = json.loads(Path(res["card_path"]).read_text(encoding="utf-8"))
    assert "scripts/run_main.p3dat" in card["known_good_scripts"]
    assert "ae_3d_bubble_plot" in card["plot_modules_used"]
    assert "contracts" not in card["monitor_modules_used"]
    assert "ae_statistics" in card["monitor_modules_used"]


@pytest.mark.asyncio
async def test_pack4_u44_udec_batch_call_blocked_by_rea151() -> None:
    server = FastMCP("udec-gate-test")
    udec_tools.register(server)
    async with Client(server) as client:
        res = (await client.call_tool("itasca_udec_conpty", {
            "action": "batch_call",
            "commands": "program load module 'python'\nquit\n",
        })).structured_content
        assert res["ok"] is False
        assert "PREFLIGHT_BLOCKED" in str(res.get("error", ""))


def test_pack4_u45_sav_extractor_reexports_console_fail_fast() -> None:
    assert reexported_fail_fast is run_console_fail_fast


def test_pack4b_c1_fts_store_sets_busy_timeout_and_c2_search_surfaces_fts_warning(tmp_path: Path, monkeypatch) -> None:
    import sqlite3
    from itasca_personal.knowledge import fts_store, search as ks

    db = tmp_path / "t.sqlite3"
    conn = fts_store._connect(db)
    try:
        bt = conn.execute("PRAGMA busy_timeout;").fetchone()[0]
        assert int(bt) >= 5000
    finally:
        conn.close()

    def _boom(*args, **kwargs):
        raise sqlite3.DatabaseError("simulated corrupt fts5")

    monkeypatch.setattr(ks, "search_fts", _boom)
    monkeypatch.setattr(ks, "load_index", lambda: {"entries": []})
    res = ks.search("MON-01-3D", limit=3)
    assert res["summary"]["fts5_merged"] == 0
    assert "DatabaseError" in str(res["summary"]["fts5_warning"])
