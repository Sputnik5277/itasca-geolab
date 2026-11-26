"""End-to-end acceptance suite for Itasca-GeoLab v2 Bi-Level Reflexive Loop & Main-Line Dark-Mine fixes."""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import shutil
import sqlite3
from pathlib import Path
from unittest.mock import patch

import pytest

from geolab_v2.admission import AdmissionPipeline
from geolab_v2.capabilities import CapabilityRegistry
from geolab_v2.case_bridge import run_v2_case_closeout
from geolab_v2.knowledge_port import KnowledgePort
from geolab_v2.ledger import DurableLedger
from geolab_v2.lineage_events import emit_lineage_event, extract_intake_used_ids, read_case_lineage_events
from geolab_v2.mcp_server import V2_INSTRUCTIONS, build_v2_server
from geolab_v2.supervisor import OutOfProcessSupervisor
from itasca_geolab import errors, incident, patterns
from itasca_geolab.bricks.fts_adapter import collect_parity_brick_entries
from itasca_geolab.closeout import writeback as wb_mod
from itasca_geolab.closeout.contrastive_distiller import validate_gold_promotion_guard
from itasca_geolab.knowledge import fts_store

LIVE_CASES_ROOT = Path(r"D:\CodexSidecars\itasca-mcp\own-library\cases")
LIVE_DB_PATH = Path(r"D:\CodexSidecars\itasca-geolab\runtime\v2-supervisor\v2-workflow.sqlite3")
LIVE_PB_ROOT = Path(r"D:\CodexSidecars\itasca-mcp\own-library\parity-bricks")


def _isolate_records(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(patterns, "PATTERNS_DIR", tmp_path / "records" / "patterns")
    monkeypatch.setattr(patterns, "PATTERN_LOG_PATH", tmp_path / "records" / "patterns" / "pattern_log.jsonl")
    monkeypatch.setattr(errors, "ERRORS_DIR", tmp_path / "records" / "errors")
    monkeypatch.setattr(errors, "ERROR_LOG_PATH", tmp_path / "records" / "errors" / "error_log.jsonl")
    monkeypatch.setattr(incident, "LEDGER_PATH", tmp_path / "evolution_ledger.jsonl")


def _copy_light_case(src: Path, dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for f in src.glob("*"):
        if f.is_file() and f.suffix.lower() in (".py", ".p3dat", ".f3dat", ".p3fis", ".fis", ".json"):
            shutil.copy2(f, dst / f.name)
    if (src / "scripts").is_dir():
        shutil.copytree(src / "scripts", dst / "scripts", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    if (src / "evidence").is_dir():
        shutil.copytree(src / "evidence", dst / "evidence")
    if (src / "outputs").is_dir():
        (dst / "outputs").mkdir(parents=True, exist_ok=True)
        for f in (src / "outputs").glob("*.json"):
            if f.is_file():
                shutil.copy2(f, dst / "outputs" / f.name)
        if (src / "outputs" / "plots").is_dir():
            (dst / "outputs" / "plots").mkdir(parents=True, exist_ok=True)
            for p in (src / "outputs" / "plots").iterdir():
                if p.is_file() and p.suffix.lower() in (".png", ".p2prj", ".p3prj", ".f3prj", ".3dprj", ".udprj"):
                    shutil.copy2(p, dst / "outputs" / "plots" / p.name)
        if (src / "outputs" / "sim").is_dir():
            (dst / "outputs" / "sim").mkdir(parents=True, exist_ok=True)
            for p in (src / "outputs" / "sim").glob("*.json"):
                if p.stat().st_size < 512_000:
                    shutil.copy2(p, dst / "outputs" / "sim" / p.name)


def test_real_4_cases_sandbox_replay_7modules_errata_and_idempotency(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if not (LIVE_CASES_ROOT / "V04_Shi2024_SciRep_WaterPillar").is_dir():
        pytest.skip("Historical V02-V04 corpus not present in this environment")
    _isolate_records(tmp_path, monkeypatch)

    cases_dst = tmp_path / "cases"
    pb_dst = tmp_path / "parity-bricks"
    for sub in ("cases_feedback", "falsifications", "papers", "sim", "theory", "compositions", "schemas"):
        s_in = LIVE_PB_ROOT / sub
        if s_in.is_dir():
            (pb_dst / sub).mkdir(parents=True, exist_ok=True)
            for f in s_in.glob("*.json"):
                shutil.copy2(f, pb_dst / sub / f.name)

    db_dst = tmp_path / "runtime" / "v2-workflow.sqlite3"
    db_dst.parent.mkdir(parents=True, exist_ok=True)
    if LIVE_DB_PATH.is_file():
        con_src = sqlite3.connect(f"file:{LIVE_DB_PATH.as_posix()}?mode=ro", uri=True, timeout=5.0)
        con_src.execute("PRAGMA busy_timeout=5000")
        con_dst = sqlite3.connect(str(db_dst), timeout=5.0)
        con_dst.execute("PRAGMA busy_timeout=5000")
        con_src.backup(con_dst)
        con_dst.close()
        con_src.close()

    fts_db = tmp_path / "fts" / "sandbox_fts.sqlite3"
    fts_store.ensure_schema(db_path=fts_db)
    fts_store.bulk_upsert(collect_parity_brick_entries(parity_bricks_root=pb_dst), db_path=fts_db)

    monkeypatch.setattr(wb_mod, "DEFAULT_FEEDBACK_DIR", pb_dst / "cases_feedback")
    monkeypatch.setattr(wb_mod, "DEFAULT_FTS_DB_PATH", fts_db)

    target_cases = [
        "V02_Ding2026_JRMGE_Imbibition",
        "V03a_Zhu2025_Water_BTS",
        "V03b_Han2022_Coal_Water_BTS",
        "V04_Shi2024_SciRep_WaterPillar",
    ]
    for cid in target_cases:
        _copy_light_case(LIVE_CASES_ROOT / cid, cases_dst / cid)
        mode = "headless_numeric" if cid in ("V03b_Han2022_Coal_Water_BTS", "V04_Shi2024_SciRep_WaterPillar") else "full"
        res = run_v2_case_closeout(
            cid,
            mode=mode,
            write_back=True,
            require_render_review=False,
            cases_root=cases_dst,
            db_path=db_dst,
            parity_bricks_root=pb_dst,
            fts_db_path=fts_db,
        )
        assert res["accepted"] is True, f"{cid} closeout failed: {res}"
        co = json.loads((cases_dst / cid / "evidence" / "autoloop-closeout.json").read_text(encoding="utf-8"))
        rcpts = co.get("writeback_receipts") or []
        mods = {r.get("module_id") for r in rcpts}
        assert {"M1", "M2", "M3", "M4", "M5", "M6", "M7"}.issubset(mods), f"{cid} missing module receipts: {mods}"
        for r in rcpts:
            assert r.get("target_pool")
            assert r.get("tier")
            assert r.get("sha256") or r.get("skip_reason"), f"Receipt missing both sha256 & skip_reason: {r}"

    # Verify CFC cards: no coupling_mode == "unknown", zero _cal4..7 in known_good_scripts
    for cid in target_cases:
        slug = cid.replace("-", "").upper()
        cfc = json.loads((pb_dst / "cases_feedback" / f"CFC-{slug}.json").read_text(encoding="utf-8"))
        assert cfc["coupling_mode"] != "unknown", f"{cid} coupling_mode is unknown"
        assert not any(re.search(r"_cal\d+\.py$", s, re.I) for s in cfc["known_good_scripts"])

    # Verify V04 Bronze scripts remain at original paths (3A) & V04 errata/contrast counts
    assert (cases_dst / "V04_Shi2024_SciRep_WaterPillar" / "scripts" / "solve_Wet_36m_cal4.py").is_file()
    v04_errata = list((pb_dst / "errata").glob("ERRATA-V04-*.json"))
    v04_contrast = list((pb_dst / "contrast").glob("CONTRAST-V04-*.json"))
    assert len(v04_errata) >= 4
    assert len(v04_contrast) >= 1
    assert not list((pb_dst / "theory").glob("ERRATA-*.json"))

    # Verify leave-one-out KnowledgePort.query() hits ERRATA-V04-DISC-03 in Top-3 with zero Bronze CFC hits
    orig_search = fts_store.search_fts

    def _sbx_stats(db_path=None):
        con = sqlite3.connect(f"file:{fts_db.as_posix()}?mode=ro", uri=True, timeout=5.0)
        con.execute("PRAGMA busy_timeout=5000")
        cnt = con.execute("SELECT count(*) FROM entries_meta").fetchone()[0]
        con.close()
        return {"exists": True, "count": cnt, "path": str(fts_db)}

    def _sbx_search(query, **kw):
        kw["db_path"] = fts_db
        return orig_search(query, **kw)

    kport = KnowledgePort(CapabilityRegistry())
    with patch.object(fts_store, "stats", side_effect=_sbx_stats), patch.object(fts_store, "search_fts", side_effect=_sbx_search):
        qres = kport.query("Shi 2024 Kozeny-Carman 煤柱渗透率", product="flac3d", limit=8)
        top3_ids = [h["id"] for h in qres["fts_hits"][:3]]
        assert "ERRATA-V04-DISC-03" in top3_ids, f"Expected ERRATA-V04-DISC-03 in Top-3, got {top3_ids}"
        doc = fts_store.get_entry_by_id("ERRATA-V04-DISC-03", db_path=fts_db)
        assert doc and doc.get("forbidden_nominal_formula") and doc.get("corrected_formula")
        for h in qres["fts_hits"]:
            if h.get("kind") == "case_feedback":
                cdoc = fts_store.get_entry_by_id(h["id"], db_path=fts_db) or {}
                assert not any("_cal" in s for s in (cdoc.get("known_good_scripts") or []))

    # Verify 2x closeout idempotency on V04 (0 net diff across pools)
    def _pool_hashes() -> dict[str, str]:
        out: dict[str, str] = {}
        for sub in ("presets", "errata", "contrast", "monitor_priors", "cases_feedback"):
            d = pb_dst / sub
            if d.is_dir():
                for f in sorted(d.glob("*.json")):
                    out[f"{sub}/{f.name}"] = hashlib.sha256(f.read_bytes()).hexdigest()
        return out

    snap1 = _pool_hashes()
    res2 = run_v2_case_closeout(
        "V04_Shi2024_SciRep_WaterPillar",
        mode="headless_numeric",
        write_back=True,
        cases_root=cases_dst,
        db_path=db_dst,
        parity_bricks_root=pb_dst,
        fts_db_path=fts_db,
    )
    assert res2["accepted"] is True
    snap2 = _pool_hashes()
    assert snap1 == snap2, f"Non-idempotent pool diff: {set(snap1.items()) ^ set(snap2.items())}"


def test_bidirectional_prov_intake_to_reflux_and_redlight_anti_poisoning(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _isolate_records(tmp_path, monkeypatch)
    cases_root = tmp_path / "cases"
    cdir = cases_root / "V_PROV_01"
    (cdir / "outputs" / "plots").mkdir(parents=True)
    (cdir / "evidence").mkdir(parents=True)
    (cdir / "scripts").mkdir(parents=True)
    (cdir / "scripts" / "solve_main.py").write_text("print('ok')\n", encoding="utf-8")
    (cdir / "outputs" / "results_summary.json").write_text(
        json.dumps({"case_id": "V_PROV_01", "product": "flac3d", "coupling_mode": "flac3d_biot_darcy", "max_disp_mm": 4.2}),
        encoding="utf-8",
    )
    (cdir / "evidence" / "autoloop-closeout.json").write_text(json.dumps({"accepted": True}), encoding="utf-8")

    db_p = tmp_path / "rt" / "v2-workflow.sqlite3"
    led = DurableLedger(db_p)
    pb_root = tmp_path / "pb"
    fts_db = tmp_path / "fts.sqlite3"
    fts_store.ensure_schema(db_path=fts_db)
    monkeypatch.setattr(wb_mod, "DEFAULT_FEEDBACK_DIR", pb_root / "cases_feedback")
    monkeypatch.setattr(wb_mod, "DEFAULT_FTS_DB_PATH", fts_db)

    tid = "trc-prov-e2e-01"
    emit_lineage_event(
        event_type="INTAKE_HYDRATED",
        payload={"fts_ids": ["ERRATA-V04-DISC-03"], "capability_rule_ids": ["REA151_LARGE_STRAIN"]},
        trace_id=tid, case_id="V_PROV_01", case_dir=cdir, ledger=led,
    )
    emit_lineage_event(
        event_type="VERIFY_GATE_HIT",
        payload={"admitted": True, "warned_by": []},
        trace_id=tid, case_id="V_PROV_01", case_dir=cdir, ledger=led,
    )
    res = run_v2_case_closeout(
        "V_PROV_01", mode="headless_numeric", write_back=True, trace_id=tid,
        cases_root=cases_root, db_path=db_p, parity_bricks_root=pb_root, fts_db_path=fts_db,
    )
    assert res["accepted"] is True
    crate = json.loads((cdir / "ro-crate-metadata.json").read_text(encoding="utf-8"))
    ds = next(n for n in crate["@graph"] if n.get("@id") == "./")
    used_ids = {x["@id"] for x in ds.get("prov:used", [])}
    derived_ids = {x["@id"] for x in ds.get("prov:wasDerivedFrom", [])}
    assert "ERRATA-V04-DISC-03" in used_ids
    assert "CFC-V_PROV_01" in derived_ids
    evs = read_case_lineage_events(cdir, db_path=db_p, trace_ids=[tid])
    assert {"INTAKE_HYDRATED", "VERIFY_GATE_HIT", "CLOSEOUT_CONSOLIDATED"}.issubset({e["event_type"] for e in evs})
    assert "ERRATA-V04-DISC-03" in extract_intake_used_ids(evs)

    # Red-light anti-poisoning mutations MUST be hard-rejected
    ok_bad_formula, v1 = validate_gold_promotion_guard({
        "kind": "literature_errata",
        "forbidden_nominal_formula": "phi = phi0 * (K0 / K)^(1/3)",
        "corrected_formula": "",
    })
    assert ok_bad_formula is False and "UNCORRECTED_NOMINAL_FORMULA_WITHOUT_CORRECTION" in v1

    ok_bad_bronze, v2 = validate_gold_promotion_guard({
        "known_good_scripts": ["scripts/solve_Wet_36m_cal4.py"],
    })
    assert ok_bad_bronze is False and any("BRONZE_DRAFT_IN_KNOWN_GOOD_SCRIPTS" in x for x in v2)


def test_mainline_dark_mines_rsi_db_path_headless_gate_incident_guard_and_6tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _isolate_records(tmp_path, monkeypatch)

    # 1. Dark-Mine #3: corrupt or unaccepted autoloop-closeout.json rejected in headless_numeric
    cases_root = tmp_path / "cases"
    cdir = cases_root / "V_BAD_CLOSEOUT"
    (cdir / "outputs").mkdir(parents=True)
    (cdir / "evidence").mkdir(parents=True)
    (cdir / "outputs" / "results_summary.json").write_text(json.dumps({"product": "flac3d", "max_disp_mm": 1.0}), encoding="utf-8")
    (cdir / "evidence" / "autoloop-closeout.json").write_text("{corrupt json", encoding="utf-8")
    r_bad1 = run_v2_case_closeout("V_BAD_CLOSEOUT", mode="headless_numeric", write_back=False, cases_root=cases_root)
    assert r_bad1["accepted"] is False

    (cdir / "evidence" / "autoloop-closeout.json").write_text(json.dumps({"accepted": False, "status": "FAIL"}), encoding="utf-8")
    r_bad2 = run_v2_case_closeout("V_BAD_CLOSEOUT", mode="headless_numeric", write_back=False, cases_root=cases_root)
    assert r_bad2["accepted"] is False

    # 2. Dark-Mine #1: run_v2_case_closeout passes db_path to run_cycle so FAILED jobs advance warn -> deny
    from geolab_v2 import rsi_promoter as rp_mod
    c_ok = cases_root / "Case_RSI_4"
    (c_ok / "outputs").mkdir(parents=True)
    (c_ok / "evidence").mkdir(parents=True)
    (c_ok / "outputs" / "results_summary.json").write_text(json.dumps({"product": "flac3d", "max_disp_mm": 2.0}), encoding="utf-8")
    (c_ok / "evidence" / "autoloop-closeout.json").write_text(json.dumps({"accepted": True}), encoding="utf-8")

    db_p = tmp_path / "rt" / "v2-workflow.sqlite3"
    led = DurableLedger(db_p)
    rules_p = tmp_path / "rt" / "rsi_rules_auto.json"
    pol_p = tmp_path / "rt" / "rsi_policy.json"
    dl_p = tmp_path / "rt" / "decision_logs.jsonl"
    pb_root = tmp_path / "pb"
    fts_db = tmp_path / "fts.sqlite3"
    fts_store.ensure_schema(db_path=fts_db)
    monkeypatch.setattr(wb_mod, "DEFAULT_FEEDBACK_DIR", pb_root / "cases_feedback")
    monkeypatch.setattr(wb_mod, "DEFAULT_FTS_DB_PATH", fts_db)

    rp_mod.save_auto_rules(
        [{"rule_id": "AUTO_RSI_BRIDGE_EMPTY_ERR", "cluster_sig": "BRIDGE_EMPTY_ERR", "pattern": r"\bcheck_task_status\s*\(", "products": ["pfc3d", "flac3d"], "stage": "warn", "metrics": {}}],
        rules_path=rules_p, policy_path=pol_p,
    )
    pipe = AdmissionPipeline(CapabilityRegistry())
    for i in range(5):
        tid = f"trc-dm1-{i}"
        cid = f"Case_RSI_{i}"
        adm = pipe.evaluate(product="flac3d", script_text="check_task_status()\n", trace_id=tid, source="submit:solve", decision_log_path=dl_p, auto_rules_path=rules_p, case_id=cid)
        jid, _ = led.create_job(product="flac3d", driver="ConsoleBatchDriver", operation="solve", admission=adm.to_dict(), trace_id=tid, case_id=cid)
        led.transition(jid, status="FAILED" if i < 4 else "SUCCEEDED")

    orig_run_cycle = rp_mod.run_cycle
    monkeypatch.setattr(
        rp_mod,
        "run_cycle",
        lambda **kw: orig_run_cycle(**{**kw, "rules_path": rules_p, "policy_path": pol_p, "decision_log_path": dl_p}),
    )
    res_rsi = run_v2_case_closeout(
        "Case_RSI_4", mode="headless_numeric", write_back=True, trace_id="trc-dm1-4",
        cases_root=cases_root, db_path=db_p, parity_bricks_root=pb_root, fts_db_path=fts_db,
    )
    assert res_rsi["accepted"] is True
    active = res_rsi["lineage_receipt"]["rsi_cycle"]["active_auto_rules"]
    assert active[0]["stage"] == "deny" and active[0]["admission_state"] == "PROMOTED"

    # 3. Dark-Mine #7: calling incident.record_incident without monkeypatching LEDGER_PATH must NOT mutate live src ledger
    live_ledger = Path(incident.__file__).resolve().parent / "evolution_ledger.jsonl"
    before_bytes = live_ledger.read_bytes() if live_ledger.is_file() else b""
    monkeypatch.setattr(incident, "LEDGER_PATH", live_ledger)
    incident.record_incident(case_id="pytest_guard_probe", trigger_type="test", problem="must not touch src", machine_action="CANDIDATE")
    after_bytes = live_ledger.read_bytes() if live_ledger.is_file() else b""
    assert before_bytes == after_bytes

    # 4. Strict 6-tool contract & <= 2 KB instructions
    sup = OutOfProcessSupervisor(tmp_path / "sup_rt", enforce_dual_host_lock=False)
    mcp = build_v2_server(sup)
    assert len(asyncio.run(mcp.list_tools())) == 7
    assert len(V2_INSTRUCTIONS.encode("utf-8")) <= 2048
def test_write_back_false_early_block_and_legacy_monkeypatch_zero_live_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Constraint 1 + leak fix: write_back=False skips all global pools; legacy DEFAULT_FEEDBACK_DIR monkeypatch isolates pb_root."""
    from itasca_geolab.closeout.contracts import CloseoutInput

    _isolate_records(tmp_path, monkeypatch)
    cdir = tmp_path / "cases" / "V_WB_FALSE"
    (cdir / "outputs" / "plots").mkdir(parents=True)
    (cdir / "evidence").mkdir(parents=True)
    (cdir / "scripts").mkdir(parents=True)
    (cdir / "outputs" / "results_summary.json").write_text(
        json.dumps({"case_id": "V_WB_FALSE", "product": "flac3d", "study_preset": "novel_preset_x", "max_disp_mm": 1.0}),
        encoding="utf-8",
    )
    (cdir / "outputs" / "paper_extraction.json").write_text(
        json.dumps({
            "paper_id": "PPC-WB-FALSE",
            "dual_track_discrepancies": [{"id": "DISC-01", "nominal_in_paper": "bad", "physically_corrected": "good", "reason": "test"}],
        }),
        encoding="utf-8",
    )
    (cdir / "evidence" / "autoloop-closeout.json").write_text(json.dumps({"accepted": True}), encoding="utf-8")

    pb_root = tmp_path / "pb_wb_false"
    fts_db = tmp_path / "fts_wb_false.sqlite3"
    fts_store.ensure_schema(db_path=fts_db)
    monkeypatch.setattr(wb_mod, "DEFAULT_FEEDBACK_DIR", pb_root / "cases_feedback")
    monkeypatch.setattr(wb_mod, "DEFAULT_FTS_DB_PATH", fts_db)

    for v in ("PASS", "FAIL"):
        rcpts = wb_mod.emit_closeout_writeback(
            CloseoutInput(case_id="V_WB_FALSE", case_dir=str(cdir), product="flac3d", write_back=False),
            verdict=v,
            summary_text="disabled writeback",
            parity_bricks_root=pb_root,
            fts_db_path=fts_db,
        )
        assert len(rcpts) == 1
        assert rcpts[0].status == "SKIPPED" and rcpts[0].skip_reason == "write_back_disabled"
    for sub in ("presets", "errata", "contrast", "monitor_priors", "cases_feedback"):
        assert not (pb_root / sub).exists() or not list((pb_root / sub).glob("*.json"))
    assert fts_store.stats(db_path=fts_db)["count"] == 0

    # Legacy monkeypatch (WITHOUT passing parity_bricks_root) must isolate monitor_priors inside tmp_path, NEVER live!
    cdir_leg = tmp_path / "cases" / "H30_LEG_ISO"
    (cdir_leg / "outputs").mkdir(parents=True)
    (cdir_leg / "evidence").mkdir(parents=True)
    (cdir_leg / "outputs" / "results_summary.json").write_text(json.dumps({"case_id": "H30_LEG_ISO", "product": "pfc3d", "peak_stress_mpa": 5.0, "crack_total": 10}), encoding="utf-8")
    (cdir_leg / "evidence" / "autoloop-closeout.json").write_text(json.dumps({"accepted": True}), encoding="utf-8")

    leg_rcpts = wb_mod.emit_closeout_writeback(
        CloseoutInput(case_id="H30_LEG_ISO", case_dir=str(cdir_leg), product="pfc3d", write_back=True),
        verdict="PASS",
        summary_text="legacy monkeypatch isolation",
    )
    assert any(r.module_id == "M4" and (pb_root / "monitor_priors" / "PRIOR-H30.json").is_file() for r in leg_rcpts)
    assert not (LIVE_PB_ROOT / "monitor_priors" / "PRIOR-H30.json").exists()
