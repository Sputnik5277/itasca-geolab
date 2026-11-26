"""Stage 1 red->green tests: itasca_pipeline (7th primitive) + B1/B2/B3 & RSI loop fixes."""
from __future__ import annotations

import asyncio
import concurrent.futures
import copy
import json
import threading
import time
from pathlib import Path

import httpx
import pytest
from fastmcp import Client

from geolab_v2 import case_bridge as cb_mod
from geolab_v2 import lineage_events as le_mod
from geolab_v2 import rsi_promoter as rp_mod
from geolab_v2.capabilities import CapabilityRegistry
from geolab_v2.drivers import DriverOutcome
from geolab_v2.ledger import DurableLedger
from geolab_v2.lineage_events import (
    CANONICAL_LINEAGE_EVENTS,
    emit_lineage_event,
    read_case_lineage_events,
)
from geolab_v2.mcp_server import V2_INSTRUCTIONS, build_v2_server
from geolab_v2.supervisor import OutOfProcessSupervisor
from itasca_geolab.bricks.theory_case_presets import build_v04_theory_workbench_inputs
from itasca_geolab.closeout import writeback as wb_mod
from itasca_geolab.core.paths import OWN_LIBRARY_ROOT
from itasca_geolab.knowledge import fts_store
from itasca_geolab.plot import roadmap_render as rm_mod

V04_SRC = OWN_LIBRARY_ROOT / "cases" / "V04_Shi2024_SciRep_WaterPillar"


def _make_minimal_closed_case(case_dir: Path, case_id: str, *, with_pe: bool = False) -> None:
    (case_dir / "outputs" / "plots").mkdir(parents=True, exist_ok=True)
    (case_dir / "evidence").mkdir(parents=True, exist_ok=True)
    (case_dir / "scripts").mkdir(parents=True, exist_ok=True)
    (case_dir / "outputs" / "results_summary.json").write_text(
        json.dumps({"case_id": case_id, "product": "flac3d", "study_preset": "v04_water_pillar", "max_disp_mm": 12.3}),
        encoding="utf-8",
    )
    (case_dir / "scripts" / "main.f3dat").write_text(
        "model new\nprogram threads 8\nmodel solve ratio-average 1e-5 or cycles 100\n",
        encoding="utf-8",
    )
    (case_dir / "evidence" / "autoloop-closeout.json").write_text(
        json.dumps({"accepted": True, "mode": "headless_numeric"}),
        encoding="utf-8",
    )
    if with_pe:
        pe = json.loads((V04_SRC / "outputs" / "paper_extraction.json").read_text(encoding="utf-8"))
        pe["case_id"] = case_id
        (case_dir / "outputs" / "paper_extraction.json").write_text(json.dumps(pe, ensure_ascii=False), encoding="utf-8")


def _contrast_v04_dry30(case_id: str = "V04_Shi2024_SciRep_WaterPillar") -> dict:
    return {
        "schema_version": "1.0",
        "kind": "contrast_brick",
        "contrast_id": f"CONTRAST-{case_id}-DRY30",
        "case_id": case_id,
        "software": "flac3d",
        "candidate_rsi_rule": {
            "rule_id": f"RSI_CANDIDATE_{case_id}_DRY30",
            "stage": "HELD",
            "products": ["flac3d"],
            "forbidden_cmds": [
                "model large-strain on",
                "model solve fluid cycles 200",
                "model solve fluid cycles 60",
                "zone fluid cmodel assign isotropic range group 'coal_pillar' slot 'mining'",
                "zone gridpoint initialize biot 4.0e9 range group 'coal_pillar' slot 'mining'",
            ],
            "recommended_cmds": ["model large-strain off", "model solve fluid cycles 220"],
        },
    }


def test_b1_closeout_default_parity_bricks_and_clean_backfill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert hasattr(cb_mod, "DEFAULT_PARITY_BRICKS_ROOT")
    pb_root = tmp_path / "pb"
    (pb_root / "contrast").mkdir(parents=True)
    (pb_root / "contrast" / "CONTRAST-V04-DRY_30M.json").write_text(
        json.dumps(_contrast_v04_dry30(), ensure_ascii=False), encoding="utf-8"
    )
    fts_db = tmp_path / "fts.sqlite3"
    fts_store.ensure_schema(db_path=fts_db)
    monkeypatch.setattr(wb_mod, "DEFAULT_FEEDBACK_DIR", pb_root / "cases_feedback")
    monkeypatch.setattr(wb_mod, "DEFAULT_FTS_DB_PATH", fts_db)
    monkeypatch.setattr(cb_mod, "DEFAULT_PARITY_BRICKS_ROOT", pb_root)

    rules_p = tmp_path / "rt" / "rsi_rules_auto.json"
    pol_p = tmp_path / "rt" / "rsi_policy.json"
    dl_p = tmp_path / "rt" / "decision_logs.jsonl"
    orig_run_cycle = rp_mod.run_cycle
    monkeypatch.setattr(
        rp_mod,
        "run_cycle",
        lambda **kw: orig_run_cycle(**{**kw, "rules_path": rules_p, "policy_path": pol_p, "decision_log_path": dl_p}),
    )

    cases_root = tmp_path / "cases"
    cases_root.mkdir()
    db_p = tmp_path / "rt" / "v2-workflow.sqlite3"
    led = DurableLedger(db_p)

    cid = "Case_B1_Backfill"
    # Emit early events BEFORE case_dir exists, on different traces + infrastructure noise
    emit_lineage_event(
        event_type="INTAKE_HYDRATED",
        payload={"fts_ids": ["FTS-EARLY-1"]},
        trace_id="trc-early",
        case_id=cid,
        ledger=led,
        cases_root=cases_root,
    )
    emit_lineage_event(
        event_type="VERIFY_GATE_HIT",
        payload={"admitted": True},
        trace_id="trc-mid",
        case_id=cid,
        ledger=led,
        cases_root=cases_root,
    )
    led.append_event("job-noise-1", "LEASE_ACQUIRED", {"case_id": cid, "owner": "w1"}, trace_id="trc-early")
    led.append_event("job-noise-1", "WORKER_PID_BOUND", {"case_id": cid, "pid": 1234}, trace_id="trc-mid")
    assert not (cases_root / cid).exists(), "No ghost dir may be created before closeout"

    cdir = cases_root / cid
    _make_minimal_closed_case(cdir, cid, with_pe=False)
    res = cb_mod.run_v2_case_closeout(
        cid,
        mode="headless_numeric",
        write_back=True,
        trace_id="trc-close",
        cases_root=cases_root,
        db_path=db_p,
        fts_db_path=fts_db,
        roadmap_root=tmp_path / "roadmaps",
    )
    assert res["accepted"] is True
    assert res["lineage_receipt"]["used_assets"] == ["FTS-EARLY-1"]

    ev_path = cdir / "evidence" / "lineage-events.jsonl"
    assert ev_path.is_file()
    lines = [json.loads(ln) for ln in ev_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    ev_types = [row["event_type"] for row in lines]
    assert "INTAKE_HYDRATED" in ev_types
    assert "VERIFY_GATE_HIT" in ev_types
    assert "LEASE_ACQUIRED" not in ev_types
    assert "WORKER_PID_BOUND" not in ev_types

    # Backfill twice -> 0 duplicate event_ids
    bf2 = le_mod.backfill_case_lineage_events(cdir, db_path=db_p, trace_ids=["trc-close"])
    assert bf2["backfilled_count"] == 0
    lines_after = [json.loads(ln) for ln in ev_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    ev_ids = [row["event_id"] for row in lines_after]
    assert len(ev_ids) == len(set(ev_ids))

    # Default parity_bricks_root picked up contrast rule
    rules = rp_mod.load_auto_rules(rules_p)
    assert any(r["rule_id"] == "RSI_CANDIDATE_V04_Shi2024_SciRep_WaterPillar_DRY30" for r in rules)


def test_b1_closeout_auto_roadmap_refresh_and_atomic_failure_safety(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not V04_SRC.is_dir():
        pytest.skip("V04 fixture absent")
    cases_root = tmp_path / "cases"
    cid = "Case_B1_Roadmap"
    cdir = cases_root / cid
    _make_minimal_closed_case(cdir, cid, with_pe=True)
    rm_root = tmp_path / "roadmaps"
    fts_db = tmp_path / "fts.sqlite3"
    fts_store.ensure_schema(db_path=fts_db)

    res1 = cb_mod.run_v2_case_closeout(
        cid,
        mode="headless_numeric",
        write_back=False,
        trace_id="trc-rm-1",
        cases_root=cases_root,
        db_path=tmp_path / "wf.sqlite3",
        fts_db_path=fts_db,
        roadmap_root=rm_root,
    )
    assert res1["accepted"] is True
    rm_info = res1.get("roadmap_refresh") or {}
    assert rm_info.get("ok") is True
    old_png = Path(rm_info["png_path"])
    assert old_png.is_file() and old_png.stat().st_size > 1000

    # Mutate PE title -> new IR hash, then inject render failure; old PNG MUST survive!
    pe_p = cdir / "outputs" / "paper_extraction.json"
    pe_doc = json.loads(pe_p.read_text(encoding="utf-8"))
    pe_doc["title"] = "Mutated Roadmap Title For Failure Safety"
    pe_p.write_text(json.dumps(pe_doc, ensure_ascii=False), encoding="utf-8")

    monkeypatch.setattr(rm_mod, "render_flow01_coupling_loop", lambda **kw: (_ for _ in ()).throw(RuntimeError("injected_render_boom")))
    monkeypatch.setattr(rm_mod, "render_flow02_calibration_loop", lambda **kw: (_ for _ in ()).throw(RuntimeError("injected_render_boom")))

    res2 = cb_mod.run_v2_case_closeout(
        cid,
        mode="headless_numeric",
        write_back=False,
        trace_id="trc-rm-2",
        cases_root=cases_root,
        db_path=tmp_path / "wf.sqlite3",
        fts_db_path=fts_db,
        roadmap_root=rm_root,
    )
    assert res2["accepted"] is True
    assert (res2.get("roadmap_refresh") or {}).get("ok") is False
    assert old_png.is_file() and old_png.stat().st_size > 1000, "Old good roadmap PNG must not be erased on failed refresh"


def test_b1_mcp_closeout_forwards_supervisor_db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    custom_rt = tmp_path / "custom_rt"
    sup = OutOfProcessSupervisor(custom_rt, enforce_dual_host_lock=False)
    try:
        cases_root = tmp_path / "cases"
        cid = "Case_CustomDB"
        cdir = cases_root / cid
        # Emit BEFORE case_dir exists so JSONL does not exist yet -> closeout MUST read sup.ledger.db_path!
        emit_lineage_event(
            event_type="INTAKE_HYDRATED",
            payload={"fts_ids": ["FTS-CUSTOM-SUP-DB"]},
            trace_id="trc-sup-early",
            case_id=cid,
            ledger=sup.ledger,
            cases_root=cases_root,
        )
        _make_minimal_closed_case(cdir, cid, with_pe=False)
        monkeypatch.setattr(cb_mod, "DEFAULT_CASES_ROOT", cases_root)
        mcp = build_v2_server(sup)

        async def _call():
            async with Client(mcp) as client:
                r = await client.call_tool(
                    "itasca_artifact",
                    {"action": "closeout", "case_id": cid, "mode": "headless_numeric", "write_back": False, "trace_id": "trc-sup-close"},
                )
                return r.structured_content

        out = asyncio.run(_call())
        assert out["accepted"] is True
        assert out["lineage_receipt"]["used_assets"] == ["FTS-CUSTOM-SUP-DB"]
    finally:
        sup.shutdown()


def test_b2_contrast_compilation_strategy_b_and_rejected_candidates(tmp_path: Path) -> None:
    pb_contrast = tmp_path / "pb" / "contrast"
    pb_contrast.mkdir(parents=True)
    (pb_contrast / "CONTRAST-V04-DRY_30M.json").write_text(
        json.dumps(_contrast_v04_dry30("V04_Shi2024_SciRep_WaterPillar")), encoding="utf-8"
    )
    wet_doc = {
        "schema_version": "1.0",
        "kind": "contrast_brick",
        "contrast_id": "CONTRAST-V04-WET_36M",
        "case_id": "V04_Shi2024_SciRep_WaterPillar",
        "software": "flac3d",
        "candidate_rsi_rule": {
            "rule_id": "RSI_CANDIDATE_V04_WET_36M",
            "stage": "HELD",
            "products": ["flac3d"],
            "forbidden_cmds": [
                "model large-strain on",
                "model solve fluid cycles 200",
                "zone fluid biot off",
                "zone fluid cmodel assign isotropic range group 'coal_pillar' slot 'mining'",
                "zone gridpoint fix velocity-x range position-z -0.01 0.01",
                "zone gridpoint initialize biot 4.0e9 range group 'coal_pillar' slot 'mining'",
                "zone gridpoint initialize fluid-modulus 0.0",
            ],
            "recommended_cmds": ["model large-strain off"],
        },
    }
    (pb_contrast / "CONTRAST-V04-WET_36M.json").write_text(json.dumps(wet_doc), encoding="utf-8")
    # Brick that hits holdout -> must appear in rejected_candidates
    bad_doc = {
        "schema_version": "1.0",
        "kind": "contrast_brick",
        "contrast_id": "CONTRAST-BAD-HOLDOUT",
        "case_id": "V09_BadHoldout",
        "software": "flac3d",
        "candidate_rsi_rule": {
            "rule_id": "RSI_CANDIDATE_BAD_HOLDOUT",
            "stage": "HELD",
            "products": ["flac3d"],
            "forbidden_cmds": ["zone create brick size 1 1 1"],
            "recommended_cmds": ["zone create cylinder"],
        },
    }
    (pb_contrast / "CONTRAST-BAD-HOLDOUT.json").write_text(json.dumps(bad_doc), encoding="utf-8")
    # Brick with only generic commands -> also tracked in rejected_candidates
    gen_doc = {
        "schema_version": "1.0",
        "kind": "contrast_brick",
        "contrast_id": "CONTRAST-ONLY-GENERIC",
        "case_id": "V10_GenericOnly",
        "software": "flac3d",
        "candidate_rsi_rule": {
            "rule_id": "RSI_CANDIDATE_GENERIC_ONLY",
            "stage": "HELD",
            "products": ["flac3d"],
            "forbidden_cmds": ["model large-strain on", "model solve fluid cycles 60"],
        },
    }
    (pb_contrast / "CONTRAST-ONLY-GENERIC.json").write_text(json.dumps(gen_doc), encoding="utf-8")

    holdouts = [
        ("flac3d", "dat", "model new\nzone create brick size 1 1 1\nzone gridpoint fix velocity-x range position-z -0.01 0.01\n"),
    ]
    rules_p = tmp_path / "rsi_rules_auto.json"
    pol_p = tmp_path / "rsi_policy.json"
    res = rp_mod.run_cycle(
        rules_path=rules_p,
        policy_path=pol_p,
        decision_log_path=tmp_path / "decisions.jsonl",
        db_path=tmp_path / "wf.sqlite3",
        cases_root=None,
        parity_bricks_root=tmp_path / "pb",
        holdout_scripts=holdouts,
    )
    rules = {r["rule_id"]: r for r in rp_mod.load_auto_rules(rules_p)}
    assert "RSI_CANDIDATE_V04_Shi2024_SciRep_WaterPillar_DRY30" in rules
    assert "RSI_CANDIDATE_V04_WET_36M" in rules
    r_dry = rules["RSI_CANDIDATE_V04_Shi2024_SciRep_WaterPillar_DRY30"]
    assert r_dry["stage"] == "held"
    assert "4\\.0e9" in r_dry["pattern"]
    assert "large\\-strain" not in r_dry["pattern"]
    assert "coal_pillar" not in r_dry["pattern"]

    rej = {item["rule_id"]: item for item in res.get("rejected_candidates", [])}
    assert "RSI_CANDIDATE_BAD_HOLDOUT" in rej and rej["RSI_CANDIDATE_BAD_HOLDOUT"]["reason"] == "holdout_false_positive"
    assert "RSI_CANDIDATE_GENERIC_ONLY" in rej and rej["RSI_CANDIDATE_GENERIC_ONLY"]["reason"] == "only_generic_or_case_specific_cmds"


def test_b2_held_dual_exit_policy_approval_preserved_and_two_case_auto_promotion(tmp_path: Path) -> None:
    pb_contrast = tmp_path / "pb" / "contrast"
    pb_contrast.mkdir(parents=True)
    # Two bricks from SAME case V04 -> must STAY held!
    (pb_contrast / "CONTRAST-V04-A.json").write_text(json.dumps(_contrast_v04_dry30("V04_WaterPillar")), encoding="utf-8")
    b2 = copy.deepcopy(_contrast_v04_dry30("V04_WaterPillar"))
    b2["contrast_id"] = "CONTRAST-V04-B"
    b2["candidate_rsi_rule"]["rule_id"] = "RSI_CANDIDATE_V04_B"
    (pb_contrast / "CONTRAST-V04-B.json").write_text(json.dumps(b2), encoding="utf-8")

    # Two bricks across TWO DISTINCT formal case_ids sharing same signature -> must auto-promote held -> dryrun!
    c1 = {
        "schema_version": "1.0", "kind": "contrast_brick", "contrast_id": "C-CROSS-1", "case_id": "V04_CaseA",
        "software": "flac3d",
        "candidate_rsi_rule": {
            "rule_id": "RSI_CANDIDATE_CROSS_1", "stage": "HELD", "products": ["flac3d"],
            "forbidden_cmds": ["zone gridpoint initialize fluid-modulus 0.0"],
        },
    }
    c2 = {
        "schema_version": "1.0", "kind": "contrast_brick", "contrast_id": "C-CROSS-2", "case_id": "V05_CaseB",
        "software": "flac3d",
        "candidate_rsi_rule": {
            "rule_id": "RSI_CANDIDATE_CROSS_2", "stage": "HELD", "products": ["flac3d"],
            "forbidden_cmds": ["zone gridpoint initialize fluid-modulus 0.0"],
        },
    }
    (pb_contrast / "CONTRAST-CROSS-1.json").write_text(json.dumps(c1), encoding="utf-8")
    (pb_contrast / "CONTRAST-CROSS-2.json").write_text(json.dumps(c2), encoding="utf-8")

    rules_p = tmp_path / "rsi_rules_auto.json"
    pol_p = tmp_path / "rsi_policy.json"
    res1 = rp_mod.run_cycle(
        rules_path=rules_p, policy_path=pol_p, decision_log_path=tmp_path / "dl.jsonl",
        db_path=tmp_path / "wf.sqlite3", cases_root=None, parity_bricks_root=tmp_path / "pb",
    )
    by_id1 = {r["rule_id"]: r for r in rp_mod.load_auto_rules(rules_p)}
    assert by_id1["RSI_CANDIDATE_V04_WaterPillar_DRY30"]["stage"] == "held"
    assert by_id1["RSI_CANDIDATE_V04_B"]["stage"] == "held"
    assert by_id1["RSI_CANDIDATE_CROSS_1"]["stage"] == "dryrun"
    assert by_id1["RSI_CANDIDATE_CROSS_2"]["stage"] == "dryrun"
    assert any(p.get("from") == "held" and p.get("to") == "dryrun" for p in res1["promoted"])

    # Track 1: human explicitly approves V04_B to warn via rsi_policy.json; re-running preserves approval!
    pol_doc = json.loads(pol_p.read_text(encoding="utf-8"))
    pol_doc["approved_held"] = {"RSI_CANDIDATE_V04_B": "warn"}
    pol_p.write_text(json.dumps(pol_doc, indent=2), encoding="utf-8")

    res2 = rp_mod.run_cycle(
        rules_path=rules_p, policy_path=pol_p, decision_log_path=tmp_path / "dl.jsonl",
        db_path=tmp_path / "wf.sqlite3", cases_root=None, parity_bricks_root=tmp_path / "pb",
    )
    by_id2 = {r["rule_id"]: r for r in rp_mod.load_auto_rules(rules_p)}
    assert by_id2["RSI_CANDIDATE_V04_B"]["stage"] == "warn"
    assert by_id2["RSI_CANDIDATE_V04_WaterPillar_DRY30"]["stage"] == "held"
    pol_after = json.loads(pol_p.read_text(encoding="utf-8"))
    assert pol_after.get("approved_held", {}).get("RSI_CANDIDATE_V04_B") == "warn"


def test_b2_admission_rejected_not_counted_as_solver_failure(tmp_path: Path) -> None:
    rules_p = tmp_path / "rsi_rules_auto.json"
    pol_p = tmp_path / "rsi_policy.json"
    dl_p = tmp_path / "decision_logs.jsonl"
    db_p = tmp_path / "wf.sqlite3"
    led = DurableLedger(db_p)
    rp_mod.save_auto_rules(
        [{
            "rule_id": "AUTO_RSI_BRIDGE_EMPTY_ERR",
            "cluster_sig": "BRIDGE_EMPTY_ERR",
            "pattern": r"\bcheck_task_status\s*\(",
            "products": ["flac3d"],
            "stage": "warn",
            "severity": "WARNING",
            "metrics": {},
        }],
        rules_path=rules_p,
        policy_path=pol_p,
    )
    rows = []
    for i in range(5):
        tid = f"trc-adm-{i}"
        cid = f"Formal_Case_{i % 2}"
        jid, _ = led.create_job(product="flac3d", driver="ConsoleBatchDriver", operation="solve", admission={"admitted": True}, trace_id=tid, case_id=cid)
        led.transition(jid, status="FAILED", error={"code": "ADMISSION_REJECTED", "message": "blocked by another rule"})
        rows.append(json.dumps({
            "ts": "2026-11-26T10:00:00+0800", "trace_id": tid, "case_id": cid,
            "source": "submit:solve", "rule_id": "AUTO_RSI_BRIDGE_EMPTY_ERR", "verdict": "WARN",
        }))
    dl_p.write_text("\n".join(rows) + "\n", encoding="utf-8")

    res = rp_mod.run_cycle(rules_path=rules_p, policy_path=pol_p, decision_log_path=dl_p, db_path=db_p, cases_root=None)
    assert res["promoted"] == []
    rules = rp_mod.load_auto_rules(rules_p)
    assert rules[0]["stage"] == "warn"
    assert rules[0]["metrics"]["fail_ratio"] == 0.0


def test_b3_forensic_triggered_dual_sink_idempotent_and_concurrent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sup = OutOfProcessSupervisor(tmp_path / "rt", enforce_dual_host_lock=False)
    try:
        cases_root = tmp_path / "cases"
        cid = "Case_Forensic"
        cdir = cases_root / cid
        cdir.mkdir(parents=True)
        monkeypatch.setattr(cb_mod, "DEFAULT_CASES_ROOT", cases_root)

        log_f = tmp_path / "fail.log"
        log_f.write_text("FATAL: Illegal geometry\n", encoding="utf-8")
        jid, _ = sup.ledger.create_job(
            product="flac3d", driver="ConsoleBatchDriver", operation="solve",
            admission={"admitted": True}, trace_id="trc-for-1", case_id=cid,
        )
        sup.ledger.transition(jid, status="FAILED", log_path=str(log_f), error={"code": "ENGINE_SCRIPT_ERROR", "message": "boom"})

        jid_ok, _ = sup.ledger.create_job(
            product="flac3d", driver="ConsoleBatchDriver", operation="solve",
            admission={"admitted": True}, trace_id="trc-ok-1", case_id=cid,
        )
        sup.ledger.transition(jid_ok, status="SUCCEEDED", log_path=str(log_f))

        mcp = build_v2_server(sup)
        tool_map = asyncio.run(mcp.list_tools())
        # Call via FastMCP client sequentially + concurrently
        async def _call_log(target_jid: str):
            async with Client(mcp) as client:
                r = await client.call_tool("itasca_job", {"action": "log", "job_id": target_jid})
                return r.structured_content

        assert "Illegal geometry" in asyncio.run(_call_log(jid))["log_tail"]
        assert "Illegal geometry" in asyncio.run(_call_log(jid_ok))["log_tail"]

        # Concurrent replays on FAILED job
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            list(ex.map(lambda _: asyncio.run(_call_log(jid)), range(4)))

        sql_evs = [e for e in sup.ledger.get_events_since(job_id=jid) if e["event_type"] == "FORENSIC_TRIGGERED"]
        assert len(sql_evs) == 1
        assert sql_evs[0]["payload"]["event_id"] == f"forensic:{jid}"

        sql_ok_evs = [e for e in sup.ledger.get_events_since(job_id=jid_ok) if e["event_type"] == "FORENSIC_TRIGGERED"]
        assert len(sql_ok_evs) == 0

        jsonl_p = cdir / "evidence" / "lineage-events.jsonl"
        assert jsonl_p.is_file()
        j_evs = [json.loads(ln) for ln in jsonl_p.read_text(encoding="utf-8").splitlines() if ln.strip()]
        f_evs = [e for e in j_evs if e["event_type"] == "FORENSIC_TRIGGERED"]
        assert len(f_evs) == 1
    finally:
        sup.shutdown()


def test_b3_render_completed_emitted_at_terminal_callback_not_enqueue(tmp_path: Path) -> None:
    assert "RENDER_COMPLETED" in CANONICAL_LINEAGE_EVENTS
    sup = OutOfProcessSupervisor(tmp_path / "rt", enforce_dual_host_lock=False)
    entered = threading.Event()
    release = threading.Event()

    class _BlockingRenderDriver:
        name = "GuiRenderSidecarDriver"
        def run(self, spec, work_dir, dump_dir, on_event, on_pid):
            Path(work_dir).mkdir(parents=True, exist_ok=True)
            entered.set()
            release.wait(timeout=5.0)
            out_png = Path(work_dir) / "render_2400x1600.png"
            out_png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 128)
            return DriverOutcome(
                status="SUCCEEDED",
                exit_code=0,
                produced_files={"png": out_png},
                result={"ok": True},
            )

    sup.drivers["GuiRenderSidecarDriver"] = _BlockingRenderDriver()
    try:
        sav_p = tmp_path / "dummy.sav"
        sav_p.write_bytes(b"SAV")
        sav_sha = sup.cas.put_file(sav_p, kind="sav").sha256
        sub = sup.submit_job(
            product="pfc2d",
            script_text="import itasca\n",
            operation="render",
            language="python",
            input_cas_sha=sav_sha,
            sav_origin="gui",
            output_png_name="render_2400x1600.png",
            plot_title="Test",
            trace_id="trc-rend-1",
        )
        assert sub["admitted"] is True
        jid = sub["job_id"]
        assert entered.wait(timeout=3.0)
        # Before terminal callback: ZERO RENDER_COMPLETED events
        pre = [e for e in sup.ledger.get_events_since(job_id=jid) if e["event_type"] == "RENDER_COMPLETED"]
        assert pre == []
        release.set()

        # Wait for terminal state
        for _ in range(50):
            st = sup.get_job(jid)
            if st and st["status"] in ("SUCCEEDED", "FAILED", "CRASHED"):
                break
            time.sleep(0.05)
        post = [e for e in sup.ledger.get_events_since(job_id=jid) if e["event_type"] == "RENDER_COMPLETED"]
        assert len(post) == 1
        assert post[0]["payload"]["status"] == "SUCCEEDED"
        assert post[0]["payload"]["operation"] == "render"
    finally:
        release.set()
        sup.shutdown()


def test_pipeline_stage_theory_materializes_and_write_outputs_false_no_mutation(tmp_path: Path) -> None:
    if not V04_SRC.is_dir():
        pytest.skip("V04 fixture absent")
    sup = OutOfProcessSupervisor(tmp_path / "rt", enforce_dual_host_lock=False)
    try:
        cases_root = tmp_path / "cases"
        new_cid = "Sandbox_Theory_01"
        prot_cid = "V04_Shi2024_SciRep_WaterPillar"
        (cases_root / prot_cid / "outputs").mkdir(parents=True)
        pe_bytes = (V04_SRC / "outputs" / "paper_extraction.json").read_bytes()
        (cases_root / prot_cid / "outputs" / "paper_extraction.json").write_bytes(pe_bytes)
        spec, hoff = build_v04_theory_workbench_inputs(cases_root / prot_cid)
        spec["case_id"] = new_cid
        hoff["case_id"] = new_cid

        mcp = build_v2_server(sup)
        async def _call(args):
            async with Client(mcp) as client:
                r = await client.call_tool("itasca_pipeline", args)
                return r.structured_content

        res = asyncio.run(_call({
            "stage": "theory",
            "case_id": new_cid,
            "trace_id": "trc-pipe-th",
            "write_outputs": True,
            "params": {"cases_root": str(cases_root), "spec": spec, "handoff_spec": hoff, "write_back": False},
        }))
        assert res["ok"] is True
        th_dir = cases_root / new_cid / "outputs" / "theory"
        assert (th_dir / "derivation_card.md").is_file()
        assert (th_dir / "theory_spec.json").is_file()
        assert (th_dir / "theory_to_sim_handoff.json").is_file()
        assert list((th_dir / "plots").glob("*.png"))

        # Preview on protected formal case with write_outputs=False -> ZERO files created inside prot_cid
        spec_p = copy.deepcopy(spec); spec_p["case_id"] = prot_cid
        hoff_p = copy.deepcopy(hoff); hoff_p["case_id"] = prot_cid
        res_prev = asyncio.run(_call({
            "stage": "theory",
            "case_id": prot_cid,
            "trace_id": "trc-pipe-prev",
            "write_outputs": False,
            "params": {"cases_root": str(cases_root), "spec": spec_p, "handoff_spec": hoff_p},
        }))
        assert res_prev["ok"] is True and res_prev["preview_only"] is True
        assert not (cases_root / prot_cid / "outputs" / "theory").exists()
    finally:
        sup.shutdown()


def test_pipeline_stage_assemble_and_plot_plan_and_roadmap(tmp_path: Path) -> None:
    if not V04_SRC.is_dir():
        pytest.skip("V04 fixture absent")
    sup = OutOfProcessSupervisor(tmp_path / "rt", enforce_dual_host_lock=False)
    try:
        cases_root = tmp_path / "cases"
        rm_root = tmp_path / "roadmaps"
        cid = "Sandbox_Pipe_Full"
        cdir = cases_root / cid
        (cdir / "outputs").mkdir(parents=True)
        (cdir / "outputs" / "paper_extraction.json").write_bytes(
            (V04_SRC / "outputs" / "paper_extraction.json").read_bytes()
        )
        mcp = build_v2_server(sup)

        async def _call(args):
            async with Client(mcp) as client:
                r = await client.call_tool("itasca_pipeline", args)
                return r.structured_content

        # 1. assemble
        res_asm = asyncio.run(_call({
            "stage": "assemble",
            "case_id": cid,
            "trace_id": "trc-asm",
            "write_outputs": True,
            "params": {"cases_root": str(cases_root), "engine": "flac3d", "loading_mode": "ucs"},
        }))
        assert res_asm["ok"] is True
        assert (cdir / "outputs" / "code" / "assembly_manifest.json").is_file()
        assert (cdir / "outputs" / "monitor" / "probe_manifest.json").is_file()
        assert list((cdir / "outputs" / "code").glob("*.f3dat"))

        # 2. plot_plan (auto-loads paper_extraction.json + probe_manifest.json)
        res_pp = asyncio.run(_call({
            "stage": "plot_plan",
            "case_id": cid,
            "trace_id": "trc-pp",
            "write_outputs": True,
            "params": {"cases_root": str(cases_root)},
        }))
        assert res_pp["ok"] is True
        assert (cdir / "outputs" / "plot_plan.json").is_file()

        # 3. roadmap (auto-loads paper_extraction.json -> roadmap_*.png)
        res_rm = asyncio.run(_call({
            "stage": "roadmap",
            "case_id": cid,
            "trace_id": "trc-rm",
            "write_outputs": True,
            "params": {"cases_root": str(cases_root), "roadmap_root": str(rm_root)},
        }))
        assert res_rm["ok"] is True
        assert Path(res_rm["png_path"]).is_file() and Path(res_rm["png_path"]).stat().st_size > 1000
    finally:
        sup.shutdown()


def test_pipeline_formal_case_protection_guard_and_missing_param_error_codes(tmp_path: Path) -> None:
    sup = OutOfProcessSupervisor(tmp_path / "rt", enforce_dual_host_lock=False)
    try:
        cases_root = tmp_path / "cases"
        # (a) V04 with closeout
        _make_minimal_closed_case(cases_root / "V04_Shi2024_SciRep_WaterPillar", "V04_Shi2024_SciRep_WaterPillar")
        # (b) S08 WITHOUT closeout files (empty dir!)
        (cases_root / "S08_PFC3D_Brazilian_Splitting").mkdir(parents=True)
        # (c) Custom dir with .case_lock
        lock_dir = cases_root / "Custom_Locked_Case"
        lock_dir.mkdir(parents=True)
        (lock_dir / ".case_lock").write_text("locked", encoding="utf-8")

        mcp = build_v2_server(sup)
        async def _call(args):
            async with Client(mcp) as client:
                r = await client.call_tool("itasca_pipeline", args)
                return r.structured_content

        for bad_cid in ("V04_Shi2024_SciRep_WaterPillar", "S08_PFC3D_Brazilian_Splitting", "Custom_Locked_Case"):
            out = asyncio.run(_call({
                "stage": "plot_plan",
                "case_id": bad_cid,
                "write_outputs": True,
                "params": {"cases_root": str(cases_root), "plot_mode": "original"},
            }))
            assert out["ok"] is False
            assert out["error"]["code"] == "ADMISSION_REJECTED"

        # Missing required inputs must return canonical error codes, never raw exceptions
        out_th = asyncio.run(_call({
            "stage": "theory",
            "case_id": "BrandNew_Missing_Inputs",
            "write_outputs": False,
            "params": {"cases_root": str(cases_root)},
        }))
        assert out_th["ok"] is False and out_th["error"]["code"] == "ADMISSION_REJECTED"

        out_rm = asyncio.run(_call({
            "stage": "roadmap",
            "case_id": "BrandNew_Missing_Inputs",
            "write_outputs": False,
            "params": {"cases_root": str(cases_root)},
        }))
        assert out_rm["ok"] is False and out_rm["error"]["code"] == "ADMISSION_REJECTED"
    finally:
        sup.shutdown()


def test_v2_seven_primitives_instructions_budget_and_health(tmp_path: Path) -> None:
    from scripts.v2_supervisor_service import create_app

    sup = OutOfProcessSupervisor(tmp_path / "rt", enforce_dual_host_lock=False)
    try:
        mcp = build_v2_server(sup)
        names = [t.name for t in asyncio.run(mcp.list_tools())]
        assert len(names) == 7
        assert "itasca_pipeline" in names
        assert len(V2_INSTRUCTIONS.encode("utf-8")) <= 2048
        for required_tok in ("itasca://catalog/{domain}", "itasca_geolab.plot", "itasca_pipeline", "HELD/WATCH/PROMOTED/DEMOTED", "code"):
            assert required_tok in V2_INSTRUCTIONS
    finally:
        sup.shutdown()

    app, sup2 = create_app(
        runtime_dir=tmp_path / "svc_rt",
        token_file=tmp_path / "svc_rt" / "tokens.json",
        capabilities_path=Path(r"D:\CodexSidecars\itasca-geolab\config\engine_capabilities.json"),
    )
    try:
        async def _health():
            async with app.app.lifespan(app.app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:19080") as client:
                    r = await client.get("/health")
                    return r.status_code, r.json()

        sc, body = asyncio.run(_health())
        assert sc == 200 and body["tools_count"] == 7
    finally:
        sup2.shutdown()
