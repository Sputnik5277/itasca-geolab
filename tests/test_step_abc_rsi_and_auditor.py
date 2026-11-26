"""Tests for Step C: live RSI failure cluster hook, auditor_verdict.v1 veto, and soft-failure backflow."""
from __future__ import annotations

import json
from pathlib import Path


def test_rsi_live_hook_skips_non_formal_and_records_formal(tmp_path: Path) -> None:
    from geolab_v2.rsi_live_hook import record_live_failure_to_cluster_ledger

    skip1 = record_live_failure_to_cluster_ledger(
        tmp_path, job_id="j1", case_id="CMP_V02_Ding2026_v2", product="pfc3d", error_text="err1"
    )
    assert not skip1["recorded"]
    assert skip1["skipped_reason"] == "non_formal_case_id"

    skip2 = record_live_failure_to_cluster_ledger(
        tmp_path, job_id="j2", case_id="SMOKE_TEST", product="flac3d", error_text="err2"
    )
    assert not skip2["recorded"]

    ok = record_live_failure_to_cluster_ledger(
        tmp_path, job_id="j3", case_id="V05_Formal_Case", product="pfc3d", error_text="*** Syntax error\nline 10"
    )
    assert ok["recorded"]
    lp = tmp_path / "failure_cluster_ledger.jsonl"
    assert lp.is_file()
    row = json.loads(lp.read_text(encoding="utf-8").strip())
    assert row["case_id"] == "V05_Formal_Case"
    assert row["headline"] == "*** Syntax error"


def test_auditor_verdict_v1_one_vote_veto_and_pass(tmp_path: Path) -> None:
    from geolab_v2.rsi_live_hook import evaluate_auditor_verdict

    ev = tmp_path / "evidence"
    ev.mkdir(parents=True)
    # 1. Veto on BLOCKING_FAIL + bypassed_mcp + p0 not cleared
    (ev / "auditor_verdict.json").write_text(
        json.dumps({
            "schema_version": "auditor_verdict.v1",
            "case_id": "V05_Test",
            "verdict": "BLOCKING_FAIL",
            "bypassed_mcp": True,
            "ocr_4node_checked": False,
            "p0_falsification_cleared": False,
            "blocking_reasons": ["missing Fig. 14"],
        }),
        encoding="utf-8",
    )
    res_bad = evaluate_auditor_verdict(tmp_path)
    assert res_bad["checked"] and res_bad["vetoed"]
    assert any("BLOCKING_FAIL" in r for r in res_bad["reasons"])
    assert any("bypassed_mcp" in r for r in res_bad["reasons"])
    assert any("p0_falsification_not_cleared" in r for r in res_bad["reasons"])

    # 2. PASS when all fields clean
    (ev / "auditor_verdict.json").write_text(
        json.dumps({
            "schema_version": "auditor_verdict.v1",
            "case_id": "V05_Test",
            "verdict": "PASS",
            "bypassed_mcp": False,
            "ocr_4node_checked": True,
            "p0_falsification_cleared": True,
            "blocking_reasons": [],
        }),
        encoding="utf-8",
    )
    res_ok = evaluate_auditor_verdict(tmp_path)
    assert res_ok["checked"] and not res_ok["vetoed"]
    assert res_ok["reasons"] == []


def test_closeout_enforces_auditor_verdict_veto_and_backflow(tmp_path: Path, monkeypatch) -> None:
    import geolab_v2.case_bridge as cb
    import geolab_v2.rsi_live_hook as rlh

    case_dir = tmp_path / "cases" / "V09_Formal_AuditTest"
    ev = case_dir / "evidence"
    ev.mkdir(parents=True)
    (case_dir / "outputs").mkdir(parents=True)
    (case_dir / "outputs" / "results_summary.json").write_text(
        json.dumps({"case_id": "V09_Formal_AuditTest", "product": "pfc3d", "status": "ok", "peak_stress_mpa": 42.5, "crack_total": 1200, "youngs_modulus_gpa": 12.1}),
        encoding="utf-8",
    )
    (ev / "verifier-audit.md").write_text("# Verifier Audit\nPASS\n", encoding="utf-8")
    (ev / "autoloop-closeout.json").write_text(json.dumps({"accepted": True, "status": "PASS"}), encoding="utf-8")
    plots_dir = case_dir / "outputs" / "plots"
    plots_dir.mkdir(parents=True, exist_ok=True)
    import struct
    import zlib

    def _chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    w, h = 800, 600
    # Gradient RGB rows (>5 KB compressed) to satisfy visual sanity gate without matplotlib
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        for x in range(w):
            raw.extend(((x * 3 + y) % 256, (x + y * 5) % 256, ((x ^ y) * 7) % 256))
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(bytes(raw), level=1))
        + _chunk(b"IEND", b"")
    )
    (plots_dir / "fig01_stress_strain.png").write_bytes(png_bytes)
    (plots_dir / "fig01_stress_strain.p3prj").write_text("project_stub\n", encoding="utf-8")
    (ev / "auditor_verdict.json").write_text(
        json.dumps({
            "schema_version": "auditor_verdict.v1",
            "case_id": "V09_Formal_AuditTest",
            "verdict": "BLOCKING_FAIL",
            "bypassed_mcp": False,
            "ocr_4node_checked": True,
            "p0_falsification_cleared": False,
            "blocking_reasons": ["P0 check not cleared"],
        }),
        encoding="utf-8",
    )
    rt = tmp_path / "runtime"
    rt.mkdir(parents=True)

    orig_record = rlh.record_live_failure_to_cluster_ledger
    recorded_calls = []

    def _spy_record(runtime_dir, **kwargs):
        res = orig_record(rt, **kwargs)
        recorded_calls.append(res)
        return res

    monkeypatch.setattr(rlh, "record_live_failure_to_cluster_ledger", _spy_record)

    out = cb.run_v2_case_closeout(
        "V09_Formal_AuditTest",
        cases_root=tmp_path / "cases",
        mode="headless_numeric",
        write_back=False,
        require_render_review=False,
        db_path=tmp_path / "wf.sqlite3",
    )
    vdoc = out.get("verdict_doc") or out.get("closeout") or out
    assert out.get("verdict", "FAIL" if not vdoc.get("accepted") else "PASS") == "FAIL"
    assert out.get("accepted") is False
    assert vdoc.get("accepted") is False
    aud = vdoc.get("auditor_verdict_check") or out.get("auditor_verdict_check") or {}
    assert aud.get("vetoed") is True
    assert any("BLOCKING_FAIL" in r for r in aud.get("reasons", []))
    assert any(c.get("recorded") for c in recorded_calls)
    lp = rt / "failure_cluster_ledger.jsonl"
    assert lp.is_file()
    rows = [json.loads(line) for line in lp.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert any(r["case_id"] == "V09_Formal_AuditTest" and r["source"] == "closeout_soft_failure" for r in rows)


def test_promote_calibration_to_ppc_is_wired_in_writeback() -> None:
    import inspect
    from itasca_geolab.closeout import writeback

    src = inspect.getsource(writeback.emit_closeout_writeback)
    assert "promote_calibration_to_ppc" in src


def test_four_tier_error_ssot_and_dry_benchmark_calibration() -> None:
    from itasca_geolab.closeout.assertions import (
        AUDITOR_VERDICT_STATES,
        ERROR_TIER_THRESHOLDS,
        PAPER_DISCREPANCY_EVIDENCE_FIELDS,
        PHYSICS_SELF_CONSISTENCY_LOCKS,
    )
    from itasca_geolab.code.calibrate_3pass import evaluate_calibration_window, get_dry_benchmark_tolerance

    assert ERROR_TIER_THRESHOLDS["tier1_analytical_vv_pct"] == 2.0
    assert ERROR_TIER_THRESHOLDS["tier2_dry_benchmark_flac_pct"] == 3.0
    assert ERROR_TIER_THRESHOLDS["tier2_dry_benchmark_pfc_pct"] == 5.0
    assert ERROR_TIER_THRESHOLDS["tier3_extrapolation_target_pct"] == 10.0
    assert ERROR_TIER_THRESHOLDS["tier3_extrapolation_hard_max_pct"] == 15.0
    assert ERROR_TIER_THRESHOLDS["tier4_micro_features_pct"] == 15.0
    assert PHYSICS_SELF_CONSISTENCY_LOCKS["coord_number_min"] == 9.0
    assert PHYSICS_SELF_CONSISTENCY_LOCKS["ek_eb_max"] == 0.01
    assert PHYSICS_SELF_CONSISTENCY_LOCKS["damage_initial"] == 1.0
    assert set(AUDITOR_VERDICT_STATES) == {"PASS", "PASS_WITH_PAPER_DISCREPANCY", "BLOCKING_FAIL"}
    assert set(PAPER_DISCREPANCY_EVIDENCE_FIELDS) == {
        "ocr_source_coords",
        "numeric_counterproof",
        "figure_jpg_check",
    }

    assert get_dry_benchmark_tolerance("flac3d") == 0.03
    assert get_dry_benchmark_tolerance("pfc3d") == 0.05
    # 4% error fails FLAC3D Tier-2 (<=3%) but passes PFC3D Tier-2 (<=5%)
    v_flac = evaluate_calibration_window(10.4, 104.0, 10.0, 100.0, mode="dry_benchmark", engine="flac3d")
    v_pfc = evaluate_calibration_window(10.4, 104.0, 10.0, 100.0, mode="dry_benchmark", engine="pfc3d")
    assert v_flac["passed"] is False
    assert v_pfc["passed"] is True


def test_pass_with_paper_discrepancy_two_locks_veto_and_accept(tmp_path: Path, monkeypatch) -> None:
    import geolab_v2.case_bridge as cb
    import geolab_v2.rsi_live_hook as rlh

    case_dir = tmp_path / "cases" / "V10_PaperDiscCase"
    ev = case_dir / "evidence"
    ev.mkdir(parents=True)
    (case_dir / "outputs").mkdir(parents=True)
    (case_dir / "outputs" / "results_summary.json").write_text(
        json.dumps({"case_id": "V10_PaperDiscCase", "product": "flac3d", "peak_stress_mpa": 65.0}),
        encoding="utf-8",
    )
    (ev / "autoloop-closeout.json").write_text(json.dumps({"accepted": True, "status": "PASS"}), encoding="utf-8")
    rt = tmp_path / "runtime"
    rt.mkdir(parents=True)
    orig_record = rlh.record_live_failure_to_cluster_ledger
    monkeypatch.setattr(rlh, "record_live_failure_to_cluster_ledger", lambda _rd, **kw: orig_record(rt, **kw))

    # Case 1: PASS_WITH_PAPER_DISCREPANCY without disc_confirmed / 3 evidence fields -> auto-downgraded to BLOCKING_FAIL
    (ev / "auditor_verdict.json").write_text(
        json.dumps({
            "schema_version": "auditor_verdict.v1",
            "case_id": "V10_PaperDiscCase",
            "verdict": "PASS_WITH_PAPER_DISCREPANCY",
            "disc_confirmed": False,
            "bypassed_mcp": False,
            "ocr_4node_checked": True,
            "p0_falsification_cleared": True,
            "blocking_reasons": [],
        }),
        encoding="utf-8",
    )
    out_bad = cb.run_v2_case_closeout(
        "V10_PaperDiscCase",
        cases_root=tmp_path / "cases",
        mode="headless_numeric",
        write_back=False,
        require_render_review=False,
        db_path=tmp_path / "wf.sqlite3",
    )
    assert out_bad["accepted"] is False
    assert out_bad["closeout"]["effective_auditor_verdict"] == "BLOCKING_FAIL"
    assert out_bad["closeout"]["auditor_verdict_check"]["downgraded_from_paper_discrepancy"] is True

    # Case 2: PASS_WITH_PAPER_DISCREPANCY with disc_confirmed=True + all 3 ironclad evidence fields -> PASS
    (ev / "auditor_verdict.json").write_text(
        json.dumps({
            "schema_version": "auditor_verdict.v1",
            "case_id": "V10_PaperDiscCase",
            "verdict": "PASS_WITH_PAPER_DISCREPANCY",
            "disc_confirmed": True,
            "ocr_source_coords": "Ding2026 Table 3 p.8 row 4",
            "numeric_counterproof": "analytical check yields 64.8 MPa vs paper typo 84.8 MPa",
            "figure_jpg_check": "Fig. 9 JPG visual peak aligns with 65.0 MPa",
            "bypassed_mcp": False,
            "ocr_4node_checked": True,
            "p0_falsification_cleared": True,
            "blocking_reasons": [],
        }),
        encoding="utf-8",
    )
    out_ok = cb.run_v2_case_closeout(
        "V10_PaperDiscCase",
        cases_root=tmp_path / "cases",
        mode="headless_numeric",
        write_back=False,
        require_render_review=False,
        db_path=tmp_path / "wf.sqlite3",
    )
    assert out_ok["accepted"] is True
    assert out_ok["closeout"]["effective_auditor_verdict"] == "PASS_WITH_PAPER_DISCREPANCY"
    assert out_ok["closeout"]["paper_discrepancy_certified"] is True


def test_non_formal_suffixes_and_3case_rsi_promoter_cycle(tmp_path: Path) -> None:
    from geolab_v2.rsi_live_hook import is_non_formal_case_id, record_live_failure_to_cluster_ledger
    from geolab_v2.rsi_promoter import run_cycle

    for bad_cid in ("v2_reconcile_test", "demo_case", "sandbox_run", "V99_IsoCheck", "case_tmp"):
        assert is_non_formal_case_id(bad_cid), f"expected non-formal: {bad_cid}"
    assert not is_non_formal_case_id("V11_Formal_Rock")

    # Record 3 distinct formal cases with same recurring error headline into isolated runtime_dir
    for idx, cid in enumerate(("V11_Formal_A", "V12_Formal_B", "V13_Formal_C"), 1):
        res = record_live_failure_to_cluster_ledger(
            tmp_path,
            job_id=f"job-{idx}",
            case_id=cid,
            product="pfc3d",
            error_text="*** Bad keyword 'pb_deform' in contact model",
            source="supervisor_job",
            trigger_rsi_async=False,
        )
        assert res["recorded"] is True

    lp = tmp_path / "failure_cluster_ledger.jsonl"
    rows = [json.loads(ln) for ln in lp.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(rows) == 3
    assert len({r["case_id"] for r in rows}) == 3
    assert len({r["headline"] for r in rows}) == 1

    # Verify rsi_promoter.run_cycle executes cleanly against isolated db & cases_root
    cyc = run_cycle(
        closeout_case_id="V13_Formal_C",
        closeout_verdict="FAIL",
        closeout_trace_id="trc-3case-rsi",
        db_path=tmp_path / "wf.sqlite3",
        cases_root=tmp_path / "cases",
        parity_bricks_root=tmp_path / "bricks",
    )
    assert isinstance(cyc, dict)


def test_rsi_hook_callsites_do_not_swallow_exceptions_silently() -> None:
    import ast

    sup_src = Path("src/geolab_v2/supervisor.py").read_text(encoding="utf-8")
    tree = ast.parse(sup_src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Try):
            seg = ast.get_source_segment(sup_src, node) or ""
            if "record_live_failure_to_cluster_ledger" in seg:
                for h in node.handlers:
                    assert not (len(h.body) == 1 and isinstance(h.body[0], ast.Pass)), (
                        "RSI live hook callsite must log exceptions rather than bare except: pass"
                    )
