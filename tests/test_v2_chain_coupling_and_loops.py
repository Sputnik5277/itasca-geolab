"""Tests for Wave H: Loop-4 auto RSI trigger, Loop-3 controlled auto write-back, and M1-M7 chain coupling."""
from __future__ import annotations

from pathlib import Path
import threading

from geolab_v2.chain_coupling_guard import evaluate_m1_m7_chain_coupling, should_auto_write_back
from geolab_v2.rsi_live_hook import record_live_failure_to_cluster_ledger


def test_loop4_rsi_live_hook_triggers_promoter_when_enabled(tmp_path: Path, monkeypatch) -> None:
    called = threading.Event()

    def _fake_run_cycle(*, runtime_dir=None, **kwargs):
        called.set()
        return {"ok": True}

    import geolab_v2.rsi_promoter as rp
    monkeypatch.setattr(rp, "run_cycle", _fake_run_cycle)
    res = record_live_failure_to_cluster_ledger(
        tmp_path,
        job_id="j_loop4",
        case_id="CMP_FORMAL_CASE_X",
        product="pfc3d",
        error_text="*** Python error: 'FISH variable not found.'",
        trigger_rsi_async=True,
    )
    assert res["recorded"] is True
    assert called.wait(timeout=3.0) is True


def test_loop3_auto_write_back_policy_protects_tests_and_explicit_false() -> None:
    assert should_auto_write_back(case_id="CMP_V03a_Zhu2025_v5", mode="full", accepted=True, write_back=False, auto_write_back_on_full_accept=True) is False
    assert should_auto_write_back(case_id="SMOKE_TEST_1", mode="full", accepted=True, write_back=None, auto_write_back_on_full_accept=True) is False
    assert should_auto_write_back(case_id="CMP_V03a_Zhu2025_v5", mode="full", accepted=False, write_back=None, auto_write_back_on_full_accept=True) is False
    assert should_auto_write_back(case_id="CMP_V03a_Zhu2025_v5", mode="full", accepted=True, write_back=None, auto_write_back_on_full_accept=True) is True


def test_m1_m7_chain_coupling_evaluates_all_7_modules(tmp_path: Path) -> None:
    (tmp_path / "run_contract.json").write_text('{"ok": true}', encoding="utf-8")
    (tmp_path / "outputs" / "theory").mkdir(parents=True)
    (tmp_path / "outputs" / "theory" / "theory_spec.json").write_text('{"ok": true}', encoding="utf-8")
    (tmp_path / "outputs" / "code").mkdir(parents=True)
    (tmp_path / "outputs" / "code" / "run.p3dat").write_text("model new\n", encoding="utf-8")
    (tmp_path / "evidence").mkdir(parents=True)
    (tmp_path / "evidence" / "timing-ledger.jsonl").write_text('{"span": "s1"}\n', encoding="utf-8")
    (tmp_path / "outputs" / "plot_execution_receipt.json").write_text('{"ok": true}', encoding="utf-8")
    (tmp_path / "evidence" / "auditor_verdict.json").write_text('{"ok": true}', encoding="utf-8")
    (tmp_path / "evidence" / "autoloop-closeout.json").write_text('{"ok": true}', encoding="utf-8")

    rep = evaluate_m1_m7_chain_coupling(tmp_path)
    assert rep["modules_total"] == 7 and rep["modules_linked"] == 7 and rep["all_linked"] is True


def test_m1_m7_chain_coupling_rejects_empty_json_shell_files(tmp_path: Path) -> None:
    (tmp_path / "run_contract.json").write_text("{}", encoding="utf-8")
    (tmp_path / "outputs").mkdir()
    (tmp_path / "evidence").mkdir()
    (tmp_path / "evidence" / "auditor_verdict.json").write_text("", encoding="utf-8")
    rep = evaluate_m1_m7_chain_coupling(tmp_path)
    assert rep["all_linked"] is False and rep["modules_linked"] == 0
