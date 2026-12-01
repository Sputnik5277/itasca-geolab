"""Red->Green property & state-machine tests for True 100x RSI closed loop (Track A)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest


def test_cmp_benchmark_cases_not_skipped_while_smoke_and_test_still_skipped(tmp_path: Path):
    from geolab_v2.rsi_live_hook import is_non_formal_case_id, record_live_failure_to_cluster_ledger
    from geolab_v2.rsi_promoter import _is_test_token

    for formal_cmp in ("CMP_V03a_Zhu2025_v4", "CMP_V01_Yu2026_v3", "CMP-V03b-Han2022"):
        assert not is_non_formal_case_id(formal_cmp), f"{formal_cmp} must be formal for RSI"
        assert not _is_test_token(formal_cmp), f"{formal_cmp} must not be filtered as test token"

    for junk in ("smoke_bts_v1", "test_case_01", "pytest_run", "tmp_scratch", "demo_case", "v99_probe"):
        assert is_non_formal_case_id(junk), f"{junk} must remain non-formal"

    rec = record_live_failure_to_cluster_ledger(
        tmp_path,
        job_id="job_zhu_01",
        case_id="CMP_V03a_Zhu2025_v4",
        product="pfc3d",
        error_text="GUI_RENDER_SKIPPED_OR_FAILED: missing output_cas_sha for PUB-01",
        source="plot_render_bridge",
        force_allow_test=False,
    )
    assert rec["recorded"] is True
    assert (tmp_path / "failure_cluster_ledger.jsonl").is_file()


def test_rsi_signal_extract_captures_five_structured_failure_classes(tmp_path: Path):
    from geolab_v2.rsi_signal_extract import (
        classify_failure_signals,
        detect_postpeak_brittle_snap,
        extract_rich_error_from_log,
    )

    log_p = tmp_path / "solver.log"
    log_p.write_text("line1\n*** Unknown command 'bogus_cmd' at line 42\nProcess failed\n", encoding="utf-8")
    rich = extract_rich_error_from_log("FAILED", log_p)
    assert "Unknown command" in rich and rich.strip() != "FAILED"

    snap = detect_postpeak_brittle_snap(u_peak=1.0, u_end=1.02)
    assert snap["is_brittle_snap"] is True
    assert snap["signal_code"] == "POSTPEAK_BRITTLE_SNAP"

    ok_post = detect_postpeak_brittle_snap(u_peak=1.0, u_end=1.25)
    assert ok_post["is_brittle_snap"] is False

    sigs = classify_failure_signals(
        "GUI_RENDER_SKIPPED_OR_FAILED | POSTPEAK_BRITTLE_SNAP | AE_M0_CLAMPED_ZERO | CRACK_METRIC_DIVERGENCE"
    )
    for expected in (
        "GUI_RENDER_SKIPPED_OR_FAILED",
        "POSTPEAK_BRITTLE_SNAP",
        "AE_M0_CLAMPED_ZERO",
        "CRACK_METRIC_DIVERGENCE",
    ):
        assert expected in sigs


def test_rsi_promoter_advances_deterministic_clusters_and_knowledge_port_recalls(tmp_path: Path):
    from geolab_v2.knowledge_port import KnowledgePort
    from geolab_v2.rsi_live_hook import record_live_failure_to_cluster_ledger
    from geolab_v2.rsi_promoter import run_cycle

    for idx, cid in enumerate(("CMP_V03a_Zhu2025_v4", "CMP_V03b_Han2022_v3", "V03a_Zhu2025_Water_BTS")):
        record_live_failure_to_cluster_ledger(
            tmp_path,
            job_id=f"j_{idx}",
            case_id=cid,
            product="pfc3d",
            error_text="AE_M0_CLAMPED_ZERO: max M0=0.0 due to 1e-4 clamp",
            source="plot_audit",
            force_allow_test=True,
        )

    res = run_cycle(runtime_dir=tmp_path, cases_root=tmp_path / "cases", holdout_scripts=[])
    assert res["saved"] is True
    rules_doc = json.loads((tmp_path / "rsi_rules_auto.json").read_text(encoding="utf-8"))
    sigs = {r.get("cluster_sig") for r in rules_doc.get("rules") or []}
    assert "AE_M0_CLAMPED_ZERO" in sigs
    # Must not be stuck permanently in held when >=2 real cases reproduced it
    ae_rule = next(r for r in rules_doc["rules"] if r.get("cluster_sig") == "AE_M0_CLAMPED_ZERO")
    assert ae_rule["stage"] in ("dryrun", "warn", "deny")

    kp = KnowledgePort(runtime_dir=tmp_path)
    out = kp.query("AE M0 clamped", product="pfc3d", limit=5)
    assert len(out.get("rsi_warnings") or []) >= 1
    assert len(out.get("failure_cluster_hits") or []) >= 1
    assert out["lineage_receipt"]["hydrated_from"].get("rsi_rule_ids")
