"""Tests for Wave H + HIGH Red-Team P0-1/P0-2 hardening."""
from __future__ import annotations

import json
from pathlib import Path
import threading

from geolab_v2.chain_coupling_guard import evaluate_m1_m7_chain_coupling, should_auto_write_back
from geolab_v2.contract_guard import _validate_contract_integrity
from geolab_v2.rsi_live_hook import record_live_failure_to_cluster_ledger


def test_loop4_rsi_live_hook_triggers_promoter_when_enabled(tmp_path: Path, monkeypatch) -> None:
    called = threading.Event()
    def _fake_run_cycle(*, runtime_dir=None, **kwargs):
        called.set()
        return {"ok": True}
    import geolab_v2.rsi_promoter as rp
    monkeypatch.setattr(rp, "run_cycle", _fake_run_cycle)
    res = record_live_failure_to_cluster_ledger(
        tmp_path, job_id="j_loop4", case_id="CMP_FORMAL_CASE_X", product="pfc3d",
        error_text="*** Python error: 'FISH variable not found.'", trigger_rsi_async=True,
    )
    assert res["recorded"] is True and called.wait(timeout=3.0) is True


def test_loop3_auto_write_back_policy_protects_tests_and_explicit_false() -> None:
    assert should_auto_write_back(case_id="CMP_V03a_Zhu2025_v5", mode="full", accepted=True, write_back=False, auto_write_back_on_full_accept=True) is False
    assert should_auto_write_back(case_id="SMOKE_TEST_1", mode="full", accepted=True, write_back=None, auto_write_back_on_full_accept=True) is False
    assert should_auto_write_back(case_id="CMP_V03a_Zhu2025_v5", mode="full", accepted=False, write_back=None, auto_write_back_on_full_accept=True) is False
    assert should_auto_write_back(case_id="CMP_V03a_Zhu2025_v5", mode="full", accepted=True, write_back=None, auto_write_back_on_full_accept=True) is True


def test_p0_1_deleting_contract_sha256_is_blocked(tmp_path: Path) -> None:
    cp = tmp_path / "run_contract.json"
    cp.write_text(json.dumps({
        "schema_version": "run_contract.v1",
        "case_id": "T1",
        "required_subcases": ["Dry"],
        "guardrails": {},
        "budget": {"max_submits": 999},
    }), encoding="utf-8")
    _doc, viols = _validate_contract_integrity(cp, tmp_path)
    assert any(v["rule_id"] == "CONTRACT_BASELINE_TAMPERED" for v in viols)


def test_p0_2_chain_coupling_rejects_fake_json_and_m2_cross_alias(tmp_path: Path) -> None:
    # 11-byte {"fake":1} in all 7 slots must NOT pass!
    (tmp_path / "run_contract.json").write_text('{"fake":1}\n', encoding="utf-8")
    (tmp_path / "outputs" / "theory").mkdir(parents=True)
    (tmp_path / "outputs" / "theory" / "theory_spec.json").write_text('{"fake":1}\n', encoding="utf-8")
    (tmp_path / "outputs" / "code").mkdir(parents=True)
    (tmp_path / "evidence").mkdir(parents=True)
    (tmp_path / "evidence" / "timing-ledger.jsonl").write_text('{"fake":1}\n', encoding="utf-8")
    (tmp_path / "outputs" / "plot_execution_receipt.json").write_text('{"fake":1}\n', encoding="utf-8")
    (tmp_path / "evidence" / "auditor_verdict.json").write_text('{"verdict":"BLOCKING_FAIL"}', encoding="utf-8")
    (tmp_path / "evidence" / "autoloop-closeout.json").write_text('{"accepted":false}', encoding="utf-8")
    rep = evaluate_m1_m7_chain_coupling(tmp_path)
    assert rep["all_linked"] is False and rep["modules_linked"] == 0

    # Valid semantic artifacts pass 7/7
    (tmp_path / "run_contract.json").write_text(json.dumps({"schema_version": "run_contract.v1", "contract_sha256": "a" * 64}), encoding="utf-8")
    (tmp_path / "outputs" / "theory" / "theory_spec.json").write_text(json.dumps({"theory_id": "TH-1"}), encoding="utf-8")
    (tmp_path / "outputs" / "code" / "run.p3dat").write_text("model new\nmodel cycle 10\n", encoding="utf-8")
    (tmp_path / "evidence" / "timing-ledger.jsonl").write_text('{"span":"s1","elapsed":1.0}\n', encoding="utf-8")
    (tmp_path / "outputs" / "plot_execution_receipt.json").write_text(json.dumps({"ok": True, "figures": []}), encoding="utf-8")
    (tmp_path / "evidence" / "auditor_verdict.json").write_text(json.dumps({"verdict": "PASS"}), encoding="utf-8")
    (tmp_path / "evidence" / "autoloop-closeout.json").write_text(json.dumps({"accepted": True}), encoding="utf-8")
    rep_ok = evaluate_m1_m7_chain_coupling(tmp_path)
    assert rep_ok["all_linked"] is True and rep_ok["modules_linked"] == 7
