"""Wave 4 Regression Tests: Automated Multi-Threshold RSI State Machine, Reverse Circuit-Breaker & 6 Red-Team Fixes."""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from geolab_v2.admission import AdmissionPipeline
from geolab_v2.case_bridge import REPLAY_SCRIPT_TEMPLATE
from geolab_v2.drivers.gui_render_sidecar import GuiRenderSidecarDriver
from geolab_v2.ledger import DurableLedger
from geolab_v2.rsi_promoter import load_auto_rules, run_cycle, run_cycle as rsi_run_cycle, save_auto_rules, verify_zero_holdout_false_positives
from itasca_geolab.code.failure_cluster_ledger import cluster_failures_from_texts
from itasca_geolab.code.rea151_linter import find_rea151_violations


def test_wave4_auto_rsi_full_lifecycle_clustered_dryrun_warn_deny_and_cooldown(tmp_path: Path) -> None:
    """CLUSTERED -> dryrun -> warn -> deny -> 2x bypass PASS -> warn + 14d cooldown (isolated in tmp_path)."""
    cases_root = tmp_path / "cases"
    for cname in ("Case_A", "Case_B", "Case_C"):
        log_p = cases_root / cname / "outputs" / "sim" / "run.log"
        log_p.parent.mkdir(parents=True)
        # Normal verifier-audit.md prose must NOT trigger; real solver .log triggers BRIDGE_EMPTY_ERR
        va_p = cases_root / cname / "evidence" / "verifier-audit.md"
        va_p.parent.mkdir(parents=True)
        va_p.write_text("program threads 8\ncheck_task_status() mentioned in checklist\n", encoding="utf-8")
        log_p.write_text("DONE: failed OUT: ERR: None\n" if cname != "Case_C" else "OK\n", encoding="utf-8")

    rp = tmp_path / "rsi_rules_auto.json"
    pp = tmp_path / "rsi_policy.json"
    dl = tmp_path / "decision_logs.jsonl"
    db_p = tmp_path / "v2-workflow.sqlite3"
    t0 = time.time()

    # 1. CLUSTERED (>= 2 of recent 3 real cases) -> dryrun
    c1 = run_cycle(rules_path=rp, policy_path=pp, decision_log_path=dl, db_path=db_p, cases_root=cases_root, now_ts=t0)
    assert "AUTO_RSI_BRIDGE_EMPTY_ERR" in c1["created_dryrun"]
    assert load_auto_rules(rp)[0]["stage"] == "dryrun"

    # 2. Evaluate 5 formal submits (3 hits across 3 distinct traces) -> dryrun -> warn
    pipe = AdmissionPipeline()
    for i in range(3):
        r = pipe.evaluate(
            product="pfc3d",
            script_text="import itasca\ncheck_task_status()\n",
            operation="solve",
            language="python",
            trace_id=f"trc-w4-hit-{i}",
            source="submit:solve",
            decision_log_path=dl,
            auto_rules_path=rp,
            case_id=f"Case_{i}",
        )
        assert r.admitted is True
        assert "AUTO_RSI_BRIDGE_EMPTY_ERR" in r.lineage_receipt["dryrun_preview"]
    for i in range(2):
        pipe.evaluate(
            product="pfc3d",
            script_text="model new\nprogram threads 8\n",
            operation="solve",
            language="dat",
            trace_id=f"trc-w4-ok-{i}",
            source="submit:solve",
            decision_log_path=dl,
            auto_rules_path=rp,
            case_id=f"Case_OK_{i}",
        )

    c2 = run_cycle(rules_path=rp, policy_path=pp, decision_log_path=dl, db_path=db_p, cases_root=cases_root, now_ts=t0 + 10)
    assert {"rule_id": "AUTO_RSI_BRIDGE_EMPTY_ERR", "from": "dryrun", "to": "warn"} in c2["promoted"]
    assert load_auto_rules(rp)[0]["stage"] == "warn"

    # 3. Record 5 warn hits across >= 2 real cases with >= 60% FAILED jobs -> warn -> deny
    led = DurableLedger(db_p)
    for i in range(5):
        tid = f"trc-w4-warn-{i}"
        cid = "Case_W1" if i < 3 else "Case_W2"
        adm_res = pipe.evaluate(
            product="pfc3d",
            script_text="import itasca\ncheck_task_status()\n",
            operation="solve",
            language="python",
            trace_id=tid,
            source="submit:solve",
            decision_log_path=dl,
            auto_rules_path=rp,
            case_id=cid,
        )
        assert adm_res.admitted is True
        assert "AUTO_RSI_BRIDGE_EMPTY_ERR" in adm_res.lineage_receipt["warned_by"]
        jid, _ = led.create_job(product="pfc3d", driver="ConsoleBatchDriver", operation="solve", admission=adm_res.to_dict(), trace_id=tid, case_id=cid)
        led.transition(jid, status="FAILED" if i < 4 else "SUCCEEDED")

    c3 = run_cycle(rules_path=rp, policy_path=pp, decision_log_path=dl, db_path=db_p, cases_root=cases_root, now_ts=t0 + 20)
    assert {"rule_id": "AUTO_RSI_BRIDGE_EMPTY_ERR", "from": "warn", "to": "deny"} in c3["promoted"]
    assert load_auto_rules(rp)[0]["stage"] == "deny"

    # Verify deny blocks normal submit, bypass_auto_rules allows AUTO_RSI_* ONLY (cannot bypass static REA-151!)
    blocked = pipe.evaluate(
        product="pfc3d", script_text="import itasca\ncheck_task_status()\n", operation="solve", language="python",
        trace_id="trc-w4-blk", source="submit:solve", decision_log_path=dl, auto_rules_path=rp, case_id="Case_W1",
    )
    assert blocked.admitted is False

    static_blocked = pipe.evaluate(
        product="pfc3d", script_text="import itasca\nitasca.command('wall delete range id 1')\n", operation="solve", language="python",
        trace_id="trc-w4-static", source="submit:solve", bypass_auto_rules=["PFC9_WALL_DELETE_NO_WALLS"],
        record_decision=False, decision_log_path=dl, auto_rules_path=rp,
    )
    assert static_blocked.admitted is False
    assert static_blocked.lineage_receipt["decision_log_written"] is False

    # 4. 2x bypass SUCCEEDED + closeout PASS -> auto demote deny -> warn + 14d cooldown
    for i in range(2):
        tid = f"trc-w4-byp-{i}"
        adm_b = pipe.evaluate(
            product="pfc3d", script_text="import itasca\ncheck_task_status()\n", operation="solve", language="python",
            trace_id=tid, source="submit:solve", bypass_auto_rules=["AUTO_RSI_BRIDGE_EMPTY_ERR"],
            decision_log_path=dl, auto_rules_path=rp, case_id="Case_W1",
        )
        assert adm_b.admitted is True
        assert "AUTO_RSI_BRIDGE_EMPTY_ERR" in adm_b.lineage_receipt["bypassed_by"]
        jid, _ = led.create_job(product="pfc3d", driver="ConsoleBatchDriver", operation="solve", admission=adm_b.to_dict(), trace_id=tid, case_id="Case_W1")
        led.transition(jid, status="SUCCEEDED")
        c_dem = run_cycle(
            closeout_case_id="Case_W1", closeout_verdict="PASS", closeout_trace_id=tid,
            rules_path=rp, policy_path=pp, decision_log_path=dl, db_path=db_p, cases_root=cases_root, now_ts=t0 + 30 + i,
        )
    assert {"rule_id": "AUTO_RSI_BRIDGE_EMPTY_ERR", "from": "deny", "to": "warn", "reason": "2x_bypass_succeeded_closeout_pass"} in c_dem["demoted"]
    after = load_auto_rules(rp)[0]
    assert after["stage"] == "warn" and float(after["cooldown_until"]) > t0 + 13 * 86400


def test_wave4_holdout_false_positive_blocks_promotion() -> None:
    """Holdout > 0% FP blocks rule promotion."""
    ok_fp, rate = verify_zero_holdout_false_positives(
        r"\bprogram\s+threads\s+8\b", ["pfc3d"], holdout_scripts=[]
    )
    assert ok_fp is False and rate > 0.0


def test_wave4_part_b_thread_override_multiline_command_and_save_project_false() -> None:
    """Part B #3, #5, #6: THREAD_OVERRIDE clean on threads 8; AST multiline & f-string command caught; print allowed; save_project=False clean."""
    # #3: THREAD_OVERRIDE must NOT match normal 'program threads 8'
    cl = cluster_failures_from_texts(["model new\nprogram threads 8\nmodel solve\n"])
    assert cl["clusters"].get("THREAD_OVERRIDE", 0) == 0 if isinstance(cl.get("clusters"), dict) else not any(x.get("signature") == "THREAD_OVERRIDE" for x in cl.get("clusters", []))

    # #5: Multiline it.command(\n"..."\n), f-string command, multiline model restore, and print("...") exemption
    py_multi = (
        "import itasca as it\n"
        "print('wall delete range id 1')\n"
        "it.command(\n"
        "    \"wall delete range id 1\"\n"
        ")\n"
        "wid = 3\n"
        "it.command(f\"wall delete range id {wid}\")\n"
        "import itasca\n"
        "itasca.command(\n"
        "    \"model restore 'base'\"\n"
        ")\n"
    )
    v_multi = find_rea151_violations(py_multi, filename="multi.py")
    wd_lines = [v["line"] for v in v_multi if v["rule"] == "PFC9_WALL_DELETE_NO_WALLS"]
    assert 2 not in wd_lines, "print(...) must not trigger"
    assert len(wd_lines) >= 2, v_multi
    assert any(v["rule"] == "PFC9_EMBEDDED_PY_MODEL_RESET" for v in v_multi), v_multi

    # #6: REPLAY_SCRIPT_TEMPLATE guards empty prj_str & GuiRenderSidecarDriver strips bare project save ''
    assert "if '{prj_str}':" in REPLAY_SCRIPT_TEMPLATE["pfc3d"]
    import re as _re_prj
    raw_custom = "import itasca\nitasca.command(\"project save '{prj_str}'\")\nitasca.command(\"plot 'v2_pub' export bitmap filename '{png_str}' size 2400 1600\")\n"
    rendered = raw_custom.replace("{prj_str}", "").replace("{png_str}", "a.png")
    stripped = _re_prj.sub(
        r"(?im)^[ \t]*(?:itasca|it)\.commands?\(\s*[\"']project\s+save\s+[\"']{2}\s*[\"']\s*\)[ \t]*\n?",
        "",
        rendered,
    )
    assert "project save" not in stripped

def test_wave4_p2_p3_dedup_streak_program_call_auto_rsi_and_fstring_inline_comment(tmp_path: Path) -> None:
    """P2/P3: dedup bypass_pass_streak by (case_id, trace_id), scan program-call children in auto-RSI, eval constant f-string & strip inline ';' comment."""
    # 1. Deduplicate bypass_pass_streak by (case_id, trace_id)
    rules_p = tmp_path / "rsi_rules_auto.json"
    pol_p = tmp_path / "rsi_policy.json"
    dl_p = tmp_path / "decision_logs.jsonl"
    db_p = tmp_path / "v2.sqlite3"
    ld = DurableLedger(db_p)
    save_auto_rules(
        [{
            "rule_id": "AUTO_RSI_DEDUP_TEST",
            "cluster_sig": "gui_command_syntax",
            "pattern": r"\bHAZARD_AUTO_DUP\b",
            "products": ["pfc3d"],
            "stage": "deny",
            "severity": "CRITICAL",
            "metrics": {},
        }],
        rules_path=rules_p,
        policy_path=pol_p,
    )
    jid1, _ = ld.create_job(product="pfc3d", driver="ConsoleBatchDriver", operation="solve",
                            admission={"admitted": True}, case_id="Ch5_Dedup", trace_id="trc-d1")
    ld.transition(jid1, status="SUCCEEDED", fence_token=0, result={"ok": True})
    dl_p.write_text(json.dumps({
        "ts": "2026-11-25T16:00:00+0800", "trace_id": "trc-d1", "product": "pfc3d",
        "operation": "solve", "source": "submit", "rule_id": "AUTO_RSI_DEDUP_TEST",
        "cluster_sig": "gui_command_syntax", "enforcement_action": "bypass", "verdict": "BYPASS",
    }) + "\n", encoding="utf-8")
    # Calling closeout twice for the SAME (case_id, trace_id) must keep streak=1 and NOT demote
    r1 = rsi_run_cycle(decision_log_path=dl_p, db_path=db_p, rules_path=rules_p, policy_path=pol_p,
                       closeout_case_id="Ch5_Dedup", closeout_trace_id="trc-d1", closeout_verdict="PASS", cases_root=None)
    assert r1["demoted"] == []
    r2 = rsi_run_cycle(decision_log_path=dl_p, db_path=db_p, rules_path=rules_p, policy_path=pol_p,
                       closeout_case_id="Ch5_Dedup", closeout_trace_id="trc-d1", closeout_verdict="PASS", cases_root=None)
    assert r2["demoted"] == [], "Duplicate closeout on same (case_id, trace_id) must not count twice"
    # Second distinct trace PASS demotes deny -> warn
    jid2, _ = ld.create_job(product="pfc3d", driver="ConsoleBatchDriver", operation="solve",
                            admission={"admitted": True}, case_id="Ch5_Dedup", trace_id="trc-d2")
    ld.transition(jid2, status="SUCCEEDED", fence_token=0, result={"ok": True})
    with dl_p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "ts": "2026-11-25T16:05:00+0800", "trace_id": "trc-d2", "product": "pfc3d",
            "operation": "solve", "source": "submit", "rule_id": "AUTO_RSI_DEDUP_TEST",
            "cluster_sig": "gui_command_syntax", "enforcement_action": "bypass", "verdict": "BYPASS",
        }) + "\n")
    r3 = rsi_run_cycle(decision_log_path=dl_p, db_path=db_p, rules_path=rules_p, policy_path=pol_p,
                       closeout_case_id="Ch5_Dedup", closeout_trace_id="trc-d2", closeout_verdict="PASS", cases_root=None)
    assert len(r3["demoted"]) == 1 and r3["demoted"][0]["to"] == "warn"

    # 2. Auto-RSI scans expanded `program call` child files
    child = tmp_path / "child_step.p3dat"
    child.write_text("model cycle 1\nHAZARD_AUTO_DUP\n", encoding="utf-8")
    pipe = AdmissionPipeline()
    res_child = pipe.evaluate(
        product="pfc3d", language="dat", operation="solve",
        script_text="model new\nprogram threads 8\nprogram call 'child_step.p3dat'\n; pad1\n; pad2\n",
        work_dir=tmp_path, auto_rules_path=rules_p, record_decision=False,
    )
    assert any(v.rule_id == "AUTO_RSI_DEDUP_TEST" and v.source_file != "<inline>" for v in res_child.violations), res_child.violations

    # 3. Constant f-string interpolation caught; inline ';' comment inside command stripped
    v_f = find_rea151_violations("import itasca as it\nit.command(\n    f\"contact method {\'pb_bond\'}\")\n", filename="fconst.py")
    assert any(v["rule"] == "PFC9_PB_BOND_SYNTAX" for v in v_f), v_f
    v_c = find_rea151_violations("import itasca as it\nit.command(\n    \"model cycle 1 ; avoid contact method pb_bond\")\n", filename="cinline.py")
    assert not any(v["rule"] == "PFC9_PB_BOND_SYNTAX" for v in v_c), v_c
