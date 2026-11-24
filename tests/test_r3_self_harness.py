"""Regression tests for Batch R3 Self-Optimizing Harness Engine."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from itasca_personal.code.failure_cluster_ledger import cluster_failures_from_texts, evaluate_signal_quality_gate


def test_r3_failure_clustering_and_escalation() -> None:
    logs = [
        "DONE: failed OUT:  ERR: None\nDONE: failed OUT:  ERR: None",
        'Error invalid tool call: unknown tool: "call_mcp_tool"',
        "for _ in range(120):\n    await cli.check_task_status(tid)",
    ]
    res = cluster_failures_from_texts(logs)
    sigs = {c["signature"]: c for c in res["clusters"]}
    assert sigs["BRIDGE_EMPTY_ERR"]["count"] == 2
    assert sigs["BRIDGE_EMPTY_ERR"]["must_escalate_mechanical"] is True
    assert "LONG_SESSION_MCP_DRIFT" in sigs
    assert "POLL_LOOP_REGRESSION" in sigs


def test_r3_signal_quality_gate_blocks_workarounds_and_accepts_mechanical() -> None:
    bad = evaluate_signal_quality_gate("workaround in work dir: skip pytest and disable gate")
    assert bad["ok"] is False and bad["verdict"] == "REJECT_POLLUTION"

    good = evaluate_signal_quality_gate("Fix src/itasca_personal/code/batch_scheduler.py and add pytest regression gate")
    assert good["ok"] is True and good["verdict"] == "ACCEPT_FOR_HUMAN_REVIEW"


def test_r3_e2e_live_smoke_gate_offline_scores_100() -> None:
    up = Path(__file__).resolve().parents[1]
    r = subprocess.run([sys.executable, str(up / "scripts/e2e_live_smoke_gate.py"), "--offline", "--json"],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr
    j = json.loads(r.stdout)
    assert j["status"] == "PASS" and j["harness_score"] == 100


def test_r3_pipe3_case_feedback_ingestor_roundtrip(tmp_path: Path) -> None:
    from itasca_personal.code.case_feedback_ingestor import ingest_case_to_parity_feedback, search_case_feedback
    cdir = tmp_path / "S04_Fluid"
    (cdir / "outputs" / "plots").mkdir(parents=True)
    (cdir / "evidence").mkdir(parents=True)
    (cdir / "outputs" / "results_summary.json").write_text(
        json.dumps({"case_id": "S-04", "title": "Pipe-Domain Fluid Coupling", "coupling_mode": "pipe-domain", "peak_p_mpa": 12.5}),
        encoding="utf-8",
    )
    (cdir / "outputs" / "plots" / "s04_3c_2curve_main.png").write_bytes(b"PNG")
    fdir = tmp_path / "feedback"
    res = ingest_case_to_parity_feedback(cdir, feedback_dir=fdir)
    assert res["ok"] is True and res["indexed_total"] == 1
    hits = search_case_feedback("pipe-domain", feedback_dir=fdir)
    assert len(hits) == 1 and hits[0]["case_id"] == "S-04"


def test_r3_zero_false_positive_prompt_filter_and_custom_span(tmp_path: Path) -> None:
    from itasca_personal.code.coupled_sav_extractor import append_custom_solve_span

    # Prompt mentioning MainWindowHandle=0 must NOT count as JOB_REAP_GUI failure
    jsonl = "\n".join([
        json.dumps({"type": "USER_INPUT", "content": "Verify MainWindowHandle=0 and program threads 8"}),
        json.dumps({"type": "PLANNER_RESPONSE", "content": "Checked MainWindowHandle=0 ok"}),
        json.dumps({"type": "GENERIC", "content": "Command exited with code 0. MainWindowHandle=788542"}),
    ])
    res = cluster_failures_from_texts([jsonl])
    assert res["total_hits"] == 0, f"Prompt/normal prose leaked false positives: {res}"

    # Custom solver span appends cleanly to timing-ledger.jsonl
    tl = tmp_path / "timing-ledger.jsonl"
    rec = append_custom_solve_span(tl, case_id="S-14", branch_tag="cfd_step", duration_sec=42.5, threads=8)
    assert rec["duration_ms"] == 42500.0 and tl.is_file()
