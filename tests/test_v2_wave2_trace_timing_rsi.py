"""Regression tests for Wave 2: trace_id foreign key, normalized timing_ledger, 3-state RSI, decision_logs & lineage_receipt."""
from __future__ import annotations

import json
from pathlib import Path

from geolab_v2.admission import AdmissionPipeline
from geolab_v2.capabilities import CapabilityRegistry
from geolab_v2.case_bridge import mirror_job_outputs_to_case, run_v2_case_closeout
from geolab_v2.drivers import DriverJobSpec, DriverOutcome
from geolab_v2.knowledge_port import KnowledgePort
from geolab_v2.ledger import DurableLedger
from geolab_v2.supervisor import OutOfProcessSupervisor
from itasca_geolab import incident as inc_mod
from itasca_geolab.code.rea151_linter import find_rea151_violations


class _MockSolveDriver:
    def run(self, spec: DriverJobSpec, work_dir: Path, dump_dir: Path, on_event, on_pid) -> DriverOutcome:
        work_dir.mkdir(parents=True, exist_ok=True)
        sav = work_dir / (spec.expected_sav_name or "out.sav")
        sav.write_bytes(b"FAKE_SAV_V2")
        (work_dir / "results_summary.json").write_text(
            json.dumps({"case_id": spec.extra.get("case_id", "T_W2"), "product": spec.product, "peak_stress_mpa": 12.3}),
            encoding="utf-8",
        )
        return DriverOutcome(status="SUCCEEDED", exit_code=0, produced_files={"sav": sav}, result={"ok": True})


def test_wave2_trace_id_across_4_ledgers_and_timing_normalized(tmp_path: Path, monkeypatch) -> None:
    """trace_id flows across SQLite jobs/events, timing-ledger.jsonl, decision_logs.jsonl, evolution_ledger, and v2_manifest."""
    rt = tmp_path / "rt"
    cases_root = tmp_path / "cases"
    g_idx = tmp_path / "timing-runs-index.jsonl"
    sup = OutOfProcessSupervisor(rt, enforce_dual_host_lock=False)
    sup.drivers["ConsoleBatchDriver"] = _MockSolveDriver()

    tid = "trc-wave2test01"
    res = sup.submit_job(
        product="pfc3d",
        script_text="model new\nmodel solve\n",
        operation="solve",
        language="dat",
        trace_id=tid,
        extra={"case_id": "W2_Trace_Case", "batch_size": 3, "cases_root": str(cases_root), "global_index_path": str(g_idx)},
    )
    assert res["admitted"] is True
    assert res["trace_id"] == tid
    assert res["threads_assigned"] == 8
    assert res["lineage_receipt"]["trace_id"] == tid

    job = sup.wait_job(res["job_id"], timeout=10.0)
    assert job["status"] == "SUCCEEDED"
    assert job["trace_id"] == tid
    assert job["threads_assigned"] == 8
    events = sup.ledger.get_events_since(res["job_id"], last_seq=0)
    assert events and all(e["trace_id"] == tid for e in events)

    # Check timing-ledger.jsonl & global index
    tl_p = cases_root / "W2_Trace_Case" / "evidence" / "timing-ledger.jsonl"
    assert tl_p.is_file()
    span = json.loads(tl_p.read_text(encoding="utf-8").splitlines()[-1])
    assert span["trace_id"] == tid
    assert span["source_tool"] == "geolab_v2"
    assert span["threads"] == 8
    assert "normalized_core_sec" in span["breakdown"]
    assert g_idx.is_file()
    idx_row = json.loads(g_idx.read_text(encoding="utf-8").splitlines()[-1])
    assert idx_row["trace_id"] == tid and idx_row["threads"] == 8

    # Check v2_manifest.json
    mf = json.loads((cases_root / "W2_Trace_Case" / "outputs" / "v2_manifest.json").read_text(encoding="utf-8"))
    assert mf["runs"][-1]["trace_id"] == tid
    assert mf["runs"][-1]["threads_assigned"] == 8

    # Check evolution_ledger trace_id
    evo = tmp_path / "evolution_ledger.jsonl"
    inc = inc_mod.record_incident(
        case_id="W2_Trace_Case", trigger_type="probe", problem="p", machine_action="CANDIDATE", trace_id=tid, path=evo
    )
    assert inc["trace_id"] == tid


def test_wave2_false_positives_fixed_fish_string_and_bare_wall_delete() -> None:
    """FISH string #55 and S16 bare 'wall delete' pass cleanly; real bad commands still trigger CRITICAL."""
    good_fish = "fish define dbg\n  local msg = 'plot view projection orthographic'\nend\n"
    v_good_fish = find_rea151_violations(good_fish, filename="dbg.p3dat")
    assert not any(v["rule"] == "PFC9_PLOT_VIEW_ORTHOGRAPHIC_EXTRA" for v in v_good_fish)

    bad_plot = "plot 'v1' view projection orthographic\n"
    v_bad_plot = find_rea151_violations(bad_plot, filename="bad.p3dat")
    assert any(v["rule"] == "PFC9_PLOT_VIEW_ORTHOGRAPHIC_EXTRA" and v["severity"] == "CRITICAL" for v in v_bad_plot)

    good_wd = "; header1\n; header2\nwall delete\nwall delete walls range id 1\n"
    v_good_wd = find_rea151_violations(good_wd, filename="s16.p3dat")
    assert not any(v["rule"] == "PFC9_WALL_DELETE_NO_WALLS" for v in v_good_wd)

    bad_wd = "; header1\n; header2\nwall delete range id 1\n"
    v_bad_wd = find_rea151_violations(bad_wd, filename="bad_wd.p3dat")
    assert any(v["rule"] == "PFC9_WALL_DELETE_NO_WALLS" and v["severity"] == "CRITICAL" for v in v_bad_wd)


def test_wave2_rsi_three_state_dryrun_warn_deny_and_decision_logs(tmp_path: Path) -> None:
    """dryrun -> warn -> deny writes structured decision_logs.jsonl without blocking dryrun/warn."""
    dlog = tmp_path / "decision_logs.jsonl"
    pipe = AdmissionPipeline()
    bad_script = "plot 'v1' view projection orthographic\n"

    r_dry = pipe.evaluate(
        product="pfc3d", script_text=bad_script, operation="solve", language="dat",
        trace_id="trc-dry1", enforcement_policy={"PFC9_PLOT_VIEW_ORTHOGRAPHIC_EXTRA": "dryrun", "PFC9_INVALID_PLOT_KEYWORD": "dryrun"},
        decision_log_path=dlog, source="verify",
    )
    assert r_dry.admitted is True
    assert "PFC9_PLOT_VIEW_ORTHOGRAPHIC_EXTRA" in r_dry.lineage_receipt["dryrun_preview"]

    r_warn = pipe.evaluate(
        product="pfc3d", script_text=bad_script, operation="solve", language="dat",
        trace_id="trc-warn1", enforcement_policy={"PFC9_PLOT_VIEW_ORTHOGRAPHIC_EXTRA": "warn", "PFC9_INVALID_PLOT_KEYWORD": "warn"},
        decision_log_path=dlog, source="verify",
    )
    assert r_warn.admitted is True
    assert "PFC9_PLOT_VIEW_ORTHOGRAPHIC_EXTRA" in r_warn.lineage_receipt["warned_by"]

    r_deny = pipe.evaluate(
        product="pfc3d", script_text=bad_script, operation="solve", language="dat",
        trace_id="trc-deny1", enforcement_policy={"PFC9_PLOT_VIEW_ORTHOGRAPHIC_EXTRA": "deny", "PFC9_INVALID_PLOT_KEYWORD": "deny"},
        decision_log_path=dlog, source="submit",
    )
    assert r_deny.admitted is False
    assert "PFC9_PLOT_VIEW_ORTHOGRAPHIC_EXTRA" in r_deny.lineage_receipt["intercepted_by"]

    rows = [json.loads(x) for x in dlog.read_text(encoding="utf-8").splitlines() if x.strip()]
    verdicts = {(r["trace_id"], r["rule_id"]): r["verdict"] for r in rows}
    assert verdicts[("trc-dry1", "PFC9_PLOT_VIEW_ORTHOGRAPHIC_EXTRA")] == "DRYRUN"
    assert verdicts[("trc-warn1", "PFC9_PLOT_VIEW_ORTHOGRAPHIC_EXTRA")] == "WARN"
    assert verdicts[("trc-deny1", "PFC9_PLOT_VIEW_ORTHOGRAPHIC_EXTRA")] == "DENY"


def test_wave2_lineage_receipt_in_knowledge_and_closeout(tmp_path: Path) -> None:
    """KnowledgePort.query and run_v2_case_closeout emit structured lineage_receipt."""
    kp = KnowledgePort(CapabilityRegistry())
    kq = kp.query("pfc3d", product="pfc3d", limit=3)
    assert "lineage_receipt" in kq
    assert "hydrated_from" in kq["lineage_receipt"]

    cdir = tmp_path / "cases" / "W2_Close_Case"
    (cdir / "outputs").mkdir(parents=True)
    (cdir / "evidence").mkdir(parents=True)
    (cdir / "outputs" / "results_summary.json").write_text(
        json.dumps({"case_id": "W2_Close_Case", "product": "pfc3d", "status": "PASS", "peak_stress_mpa": 10.5, "crack_total": 42, "metrics": {"peak_stress_mpa": 10.5}, "bts_rel_err_pct": 1.1}),
        encoding="utf-8",
    )
    (cdir / "evidence" / "autoloop-closeout.json").write_text(json.dumps({"accepted": True}), encoding="utf-8")
    res = run_v2_case_closeout(
        "W2_Close_Case", mode="headless_numeric", write_back=False, trace_id="trc-close99", cases_root=tmp_path / "cases"
    )
    assert res["accepted"] is True
    assert res["trace_id"] == "trc-close99"
    assert res["lineage_receipt"]["trace_id"] == "trc-close99"
