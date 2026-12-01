"""Permanent invariant tests for Stage 3 cross-verify red-team fixes (B2, B3, B5, B6)."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

from fastmcp import Client

from geolab_v2 import rsi_promoter
from geolab_v2.case_bridge import run_v2_case_closeout
from geolab_v2.ledger import DurableLedger
from geolab_v2.mcp_server import build_v2_server
from geolab_v2.supervisor import OutOfProcessSupervisor
from itasca_geolab.bricks.theory_case_presets import build_v04_theory_workbench_inputs

V04_SRC = Path(r"D:\CodexSidecars\itasca-mcp\own-library\cases\V04_Shi2024_SciRep_WaterPillar")


def test_b2_write_back_false_emits_closeout_lineage_and_skipped_receipt_without_mutating_formal_or_fts(
    tmp_path: Path,
) -> None:
    cases_root = tmp_path / "cases"
    cdir = cases_root / "SMOKE_B2_Test"
    (cdir / "outputs").mkdir(parents=True)
    (cdir / "evidence").mkdir(parents=True)
    (cdir / "outputs" / "results_summary.json").write_text(
        json.dumps({
            "case_id": "SMOKE_B2_Test",
            "product": "flac3d",
            "version": "9.00.184",
            "status": "PASS",
            "max_rel_err_pct": 0.5,
            "peak_stress_mpa": 12.3,
            "max_disp_mm": 4.2,
            "zone_count": 64,
        }),
        encoding="utf-8",
    )
    (cdir / "evidence" / "autoloop-closeout.json").write_text(
        json.dumps({"accepted": True, "status": "PASS"}),
        encoding="utf-8",
    )
    db_p = tmp_path / "v2-workflow.sqlite3"
    DurableLedger(db_p)
    pb_root = tmp_path / "pb"
    fts_db = tmp_path / "fts.sqlite3"

    co = run_v2_case_closeout(
        "SMOKE_B2_Test",
        mode="headless_numeric",
        write_back=False,
        trace_id="trc-b2-smoke",
        cases_root=cases_root,
        db_path=db_p,
        parity_bricks_root=pb_root,
        fts_db_path=fts_db,
        roadmap_root=tmp_path / "roadmaps",
    )
    assert co["accepted"] is True
    le_p = cdir / "evidence" / "lineage-events.jsonl"
    assert le_p.is_file(), "B2: write_back=False must still emit CLOSEOUT_CONSOLIDATED to lineage-events.jsonl"
    evs = [json.loads(ln) for ln in le_p.read_text(encoding="utf-8").splitlines() if ln.strip()]
    co_evs = [e for e in evs if e.get("event_type") == "CLOSEOUT_CONSOLIDATED"]
    assert len(co_evs) == 1
    assert co_evs[0]["payload"].get("write_back") is False

    co_disk = json.loads((cdir / "evidence" / "autoloop-closeout.json").read_text(encoding="utf-8"))
    assert co_disk.get("closeout_trace_id") == "trc-b2-smoke"
    assert co_disk.get("write_back") is False
    rcpts = co_disk.get("writeback_receipts") or []
    assert len(rcpts) >= 1 and all(r.get("status") == "SKIPPED" for r in rcpts)
    assert not fts_db.exists()
    assert not pb_root.exists()

    # Protected formal case (V04_*) must remain 0-mutated on write_back=False
    prot_dir = cases_root / "V04_Protected_B2"
    (prot_dir / "outputs").mkdir(parents=True)
    (prot_dir / "evidence").mkdir(parents=True)
    (prot_dir / "outputs" / "results_summary.json").write_text(
        json.dumps({"case_id": "V04_Protected_B2", "product": "flac3d", "peak_stress_mpa": 9.1, "zone_count": 32}),
        encoding="utf-8",
    )
    orig_co = json.dumps({"accepted": True, "status": "PASS"})
    (prot_dir / "evidence" / "autoloop-closeout.json").write_text(orig_co, encoding="utf-8")
    co_prot = run_v2_case_closeout(
        "V04_Protected_B2",
        mode="headless_numeric",
        write_back=False,
        trace_id="trc-b2-prot",
        cases_root=cases_root,
        db_path=db_p,
        parity_bricks_root=pb_root,
        fts_db_path=fts_db,
        roadmap_root=tmp_path / "roadmaps",
    )
    assert co_prot["accepted"] is True
    assert not (prot_dir / "evidence" / "lineage-events.jsonl").exists()
    assert (prot_dir / "evidence" / "autoloop-closeout.json").read_text(encoding="utf-8") == orig_co


def test_b3_v04_preset_handoff_auto_assembles_without_manual_loading_mode(tmp_path: Path) -> None:
    cases_root = tmp_path / "cases"
    cid = "SMOKE_B3_AutoAssemble"
    cdir = cases_root / cid
    (cdir / "outputs").mkdir(parents=True)
    if (V04_SRC / "outputs" / "paper_extraction.json").is_file():
        (cdir / "outputs" / "paper_extraction.json").write_bytes(
            (V04_SRC / "outputs" / "paper_extraction.json").read_bytes()
        )
    spec, hoff = build_v04_theory_workbench_inputs(cdir)
    spec["case_id"] = cid
    hoff["case_id"] = cid
    assert hoff.get("engine") == "flac3d"
    assert hoff.get("loading_mode") == "triaxial"

    sup = OutOfProcessSupervisor(tmp_path / "rt", enforce_dual_host_lock=False)
    try:
        mcp = build_v2_server(sup)
        async def _run():
            async with Client(mcp) as client:
                r1 = await client.call_tool("itasca_pipeline", {
                    "stage": "theory",
                    "case_id": cid,
                    "trace_id": "trc-b3",
                    "write_outputs": True,
                    "params": {"cases_root": str(cases_root), "spec": spec, "handoff_spec": hoff, "write_back": False},
                })
                assert r1.structured_content["ok"] is True
                r2 = await client.call_tool("itasca_pipeline", {
                    "stage": "assemble",
                    "case_id": cid,
                    "trace_id": "trc-b3",
                    "write_outputs": True,
                    "params": {"cases_root": str(cases_root)},
                })
                return r2.structured_content
        res = asyncio.run(_run())
        assert res["ok"] is True, f"assemble failed without manual loading_mode: {res}"
        assert (cdir / "outputs" / "code" / "assembly_manifest.json").is_file()
        assert (cdir / "outputs" / "monitor" / "probe_manifest.json").is_file()
    finally:
        sup.shutdown()


def test_b5_rsi_demotion_no_14d_flapping_and_persists_admission_state(tmp_path: Path) -> None:
    rp = tmp_path / "rsi_rules_auto.json"
    pp = tmp_path / "rsi_policy.json"
    dl = tmp_path / "decision_logs.jsonl"
    db_p = tmp_path / "v2-workflow.sqlite3"
    led = DurableLedger(db_p)
    t0 = 1700000000.0
    iso = lambda ts: datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()

    rp.write_text(json.dumps({"schema_version": "1.0", "rules": [{
        "rule_id": "RSI_CANDIDATE_B5",
        "cluster_sig": "CONTRAST:B5",
        "pattern": "bad_cmd_b5",
        "products": ["flac3d"],
        "severity": "WARNING",
        "stage": "deny",
        "admission_state": "HELD",
        "created_at": t0,
        "updated_at": t0,
        "cooldown_until": None,
        "metrics": {},
    }]}), encoding="utf-8")

    for i in range(5):
        jid, _ = led.create_job(product="flac3d", driver="console", operation="solve", admission={"admitted": True}, trace_id=f"tr-b5f-{i}", case_id=f"V0{5 + (i % 2)}_B5")
        led.transition(jid, status="FAILED")
    for i in range(2):
        jid, _ = led.create_job(product="flac3d", driver="console", operation="solve", admission={"admitted": True}, trace_id=f"tr-b5p-{i}", case_id=f"V0{7 + i}_B5")
        led.transition(jid, status="SUCCEEDED")

    dlines = [json.dumps({"ts": iso(t0 + 10 + i), "source": "submit:solve", "rule_id": "RSI_CANDIDATE_B5", "verdict": "WARN", "trace_id": f"tr-b5f-{i}", "case_id": f"V0{5 + (i % 2)}_B5"}) for i in range(5)]
    dlines += [json.dumps({"ts": iso(t0 + 100 + i), "source": "submit:solve", "rule_id": "RSI_CANDIDATE_B5", "verdict": "BYPASS", "trace_id": f"tr-b5p-{i}", "case_id": f"V0{7 + i}_B5"}) for i in range(2)]
    dl.write_text("\n".join(dlines) + "\n", encoding="utf-8")

    rsi_promoter.run_cycle(closeout_case_id="V07_B5", closeout_verdict="PASS", closeout_trace_id="tr-b5p-0", rules_path=rp, policy_path=pp, decision_log_path=dl, db_path=db_p, now_ts=t0 + 200)
    r2 = rsi_promoter.run_cycle(closeout_case_id="V08_B5", closeout_verdict="PASS", closeout_trace_id="tr-b5p-1", rules_path=rp, policy_path=pp, decision_log_path=dl, db_path=db_p, now_ts=t0 + 300)
    assert len(r2["demoted"]) == 1 and r2["demoted"][0]["to"] == "warn"
    persisted_demoted = json.loads(rp.read_text(encoding="utf-8"))["rules"][0]
    assert persisted_demoted["admission_state"] == "DEMOTED"

    # After 14d cooldown expires with ZERO new hits, rule must NOT flap back to deny!
    r3 = rsi_promoter.run_cycle(rules_path=rp, policy_path=pp, decision_log_path=dl, db_path=db_p, now_ts=t0 + 300 + 14 * 86400 + 10)
    assert r3["promoted"] == [], f"B5 flapping detected: {r3['promoted']}"
    persisted_after = json.loads(rp.read_text(encoding="utf-8"))["rules"][0]
    assert persisted_after["stage"] == "warn"
    assert persisted_after["admission_state"] == "WATCH"


def test_b6_rsi_shared_trace_render_failure_does_not_overwrite_solve_success(tmp_path: Path) -> None:
    rp = tmp_path / "rsi_rules_auto.json"
    pp = tmp_path / "rsi_policy.json"
    dl = tmp_path / "decision_logs.jsonl"
    db_p = tmp_path / "v2-workflow.sqlite3"
    led = DurableLedger(db_p)
    t0 = 1700000000.0
    iso = lambda ts: datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()

    rp.write_text(json.dumps({"schema_version": "1.0", "rules": [{
        "rule_id": "AUTO_RSI_B6_TRACE",
        "cluster_sig": "B6_SIG",
        "pattern": "bad_cmd_b6",
        "products": ["flac3d"],
        "severity": "WARNING",
        "stage": "warn",
        "admission_state": "WATCH",
        "created_at": t0,
        "updated_at": t0,
        "cooldown_until": None,
        "metrics": {},
    }]}), encoding="utf-8")

    # 5 SUCCEEDED solve jobs + 5 FAILED render jobs sharing identical trace_ids
    dlines = []
    for i in range(5):
        tr = f"tr-shared-{i}"
        cid = f"V0{5 + (i % 2)}_B6"
        js, _ = led.create_job(product="flac3d", driver="console", operation="solve", admission={"admitted": True}, trace_id=tr, case_id=cid)
        led.transition(js, status="SUCCEEDED")
        jr, _ = led.create_job(product="flac3d", driver="gui", operation="render", admission={"admitted": True}, trace_id=tr, case_id=cid)
        led.transition(jr, status="FAILED")
        dlines.append(json.dumps({"ts": iso(t0 + 10 + i), "source": "submit:solve", "rule_id": "AUTO_RSI_B6_TRACE", "verdict": "WARN", "trace_id": tr, "case_id": cid}))
    dl.write_text("\n".join(dlines) + "\n", encoding="utf-8")

    res = rsi_promoter.run_cycle(rules_path=rp, policy_path=pp, decision_log_path=dl, db_path=db_p, now_ts=t0 + 100)
    assert res["promoted"] == [], f"B6: failed render poisoned solve rule promotion: {res['promoted']}"


def test_pf1_cmp_prefix_treated_as_non_formal_test_token() -> None:
    # Upgraded: CMP_* benchmark cases are now formal RSI sources; smoke/test/probe remain test tokens.
    assert rsi_promoter._is_test_token("CMP_V02_Ding2026_v2") is False
    assert rsi_promoter._is_test_token("CMP_V01_Yu2026_v2") is False
    assert rsi_promoter._is_test_token("SMOKE_V02_check") is True
    assert rsi_promoter._is_test_token("test_case_01") is True
    assert rsi_promoter._is_test_token("V05_NewPaper") is False
