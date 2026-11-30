"""Regression and adversarial zero-bypass tests for GeoLab v2 run_contract.v1, budget guard, and Gate 8."""
from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path

import pytest
from fastmcp import Client

from geolab_v2 import case_bridge
from geolab_v2.admission import AdmissionPipeline
from geolab_v2.contract_guard import (
    canonical_contract_sha256,
    enforce_closeout_gate8,
    record_submit_usage,
    snapshot_best_verified,
)
from geolab_v2.drivers import DriverOutcome
from geolab_v2.mcp_server import build_v2_server
from geolab_v2.supervisor import OutOfProcessSupervisor
from itasca_geolab.closeout.assertions import (
    ERROR_TIER_THRESHOLDS,
    PHYSICS_SELF_CONSISTENCY_LOCKS,
)


def _sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _make_contract_case(
    cases_root: Path,
    case_id: str = "SMOKE_Contract_E2E",
    *,
    max_submits: int = 6,
    no_progress_patience: int = 2,
) -> tuple[Path, dict]:
    cdir = cases_root / case_id
    (cdir / "outputs" / "plots").mkdir(parents=True, exist_ok=True)
    (cdir / "evidence").mkdir(parents=True, exist_ok=True)
    (cdir / "scripts").mkdir(parents=True, exist_ok=True)

    base_sav = cdir / "outputs" / "base_specimen.p3sav"
    base_sav.write_bytes(b"FROZEN_BASE_SPECIMEN")
    target_json = cdir / "outputs" / "paper_targets.json"
    target_json.write_text(json.dumps({"ucs_mpa": 50.0}), encoding="utf-8")

    summary_p = cdir / "outputs" / "results_summary.json"
    summary_p.write_text(
        json.dumps({
            "case_id": case_id,
            "product": "pfc3d",
            "peak_stress_mpa": 50.0,
            "crack_total": 120,
            "subcases": {"dry_baseline": {"status": "PASS"}, "wet_01": {"status": "PASS"}},
            "metrics": {"ucs_mpa": 49.5, "ek_eb": 0.003, "orphan_balls": 0, "coord_number": 9.4},
        }),
        encoding="utf-8",
    )
    (cdir / "scripts" / "main.p3dat").write_text("model new\nprogram threads 4\nmodel solve ratio-average 1e-5 or cycles 100\n", encoding="utf-8")
    (cdir / "evidence" / "autoloop-closeout.json").write_text(
        json.dumps({"accepted": True, "mode": "headless_numeric"}),
        encoding="utf-8",
    )
    snapshot_best_verified(cdir)

    contract = {
        "schema_version": "run_contract.v1",
        "case_id": case_id,
        "mode": "compare",
        "engine": "pfc3d",
        "frozen_baseline": {
            "baseline_path": "outputs/base_specimen.p3sav",
            "baseline_sha256": _sha256(base_sav),
            "target_path": "outputs/paper_targets.json",
            "target_sha256": _sha256(target_json),
            "frozen_hashes": {},
        },
        "required_subcases": ["dry_baseline", "wet_01"],
        "guardrails": {
            "metrics": {"ucs_mpa": {"baseline": 50.0, "max_regression_pct": 5.0, "direction": "abs"}},
        },
        "budget": {
            "max_submits": max_submits,
            "max_wall_minutes": 45.0,
            "no_progress_patience": no_progress_patience,
            "circuit_breaker_code": "BUDGET_CIRCUIT_BREAKER",
        },
        "rollback": {"snapshot_dir": "outputs/snapshots/best_verified/", "restore_on_failure": True},
        "gate8_closeout": {"require_contract_pass": True, "zero_bypass": True},
    }
    contract["contract_sha256"] = canonical_contract_sha256(contract)
    (cdir / "run_contract.json").write_text(json.dumps(contract, indent=2), encoding="utf-8")
    return cdir, contract


class _FastNoopDriver:
    def run(self, spec, job_dir: Path, heartbeat_cb=None, pid_cb=None):
        return DriverOutcome(exit_code=0, stdout_tail="ok", stderr_tail="", produced_files={})


@pytest.mark.asyncio
async def test_e2e_pipeline_submit_budget_and_gate8_closeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Real AdmissionPipeline + FastMCP itasca_submit + itasca_artifact(closeout) integration without mocking contract_guard."""
    cases_root = tmp_path / "cases"
    monkeypatch.setattr(case_bridge, "DEFAULT_CASES_ROOT", cases_root)
    cdir, _ = _make_contract_case(cases_root, "SMOKE_E2E_Contract", max_submits=6, no_progress_patience=2)

    sup = OutOfProcessSupervisor(runtime_dir=tmp_path / "rt", enforce_dual_host_lock=False)
    sup.drivers["ConsoleBatchDriver"] = _FastNoopDriver()
    try:
        mcp = build_v2_server(sup)
        async with Client(mcp) as client:
            tools = await client.list_tools()
            assert len(tools) == 7

            # Submit #1 succeeds and records budget=1
            res1 = json.loads((await client.call_tool("itasca_submit", {
                "product": "pfc3d",
                "case_id": "SMOKE_E2E_Contract",
                "script_text": "model new\nmodel solve ratio-average 1e-5 or cycles 100\n",
                "trace_id": "trc-e2e-1",
            })).content[0].text)
            assert res1["admitted"] is True
            budget1 = json.loads((cdir / "outputs" / "contract_budget.json").read_text(encoding="utf-8"))
            assert budget1["submits_used"] == 1

            # Closeout #1 with full compliant workload passes Gate 8
            co1 = json.loads((await client.call_tool("itasca_artifact", {
                "action": "closeout",
                "case_id": "SMOKE_E2E_Contract",
                "mode": "headless_numeric",
                "write_back": False,
                "trace_id": "trc-e2e-1",
            })).content[0].text)
            assert co1["accepted"] is True, co1
            assert co1["gate8_contract_check"]["status"] == "PASS"

            # Simulate 2 consecutive non-improving submits -> BUDGET_CIRCUIT_BREAKER trips & restores snapshot
            record_submit_usage(case_id="SMOKE_E2E_Contract", improved=False)
            record_submit_usage(case_id="SMOKE_E2E_Contract", improved=False)
            (cdir / "outputs" / "results_summary.json").write_text('{"corrupted": true}', encoding="utf-8")

            res_blocked = json.loads((await client.call_tool("itasca_submit", {
                "product": "pfc3d",
                "case_id": "SMOKE_E2E_Contract",
                "script_text": "model new\nmodel solve ratio-average 1e-5 or cycles 100\n",
                "trace_id": "trc-e2e-2",
                "bypass_auto_rules": ["BUDGET_CIRCUIT_BREAKER"],
            })).content[0].text)
            assert res_blocked["admitted"] is False
            assert "BUDGET_CIRCUIT_BREAKER" in res_blocked["lineage_receipt"]["intercepted_by"]
            restored_sum = json.loads((cdir / "outputs" / "results_summary.json").read_text(encoding="utf-8"))
            assert restored_sum["peak_stress_mpa"] == 50.0

            # Closeout fails Gate 8 when circuit breaker tripped
            co_blocked = json.loads((await client.call_tool("itasca_artifact", {
                "action": "closeout",
                "case_id": "SMOKE_E2E_Contract",
                "mode": "headless_numeric",
                "write_back": False,
                "trace_id": "trc-e2e-2",
            })).content[0].text)
            assert co_blocked["accepted"] is False
            assert co_blocked["gate8_contract_check"]["status"] == "FAIL"
    finally:
        sup.shutdown()


def test_four_adversarial_bypasses_blocked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify 0 unblocked bypasses across all 4 adversarial attack vectors + zero policy downgrade."""
    cases_root = tmp_path / "cases"
    monkeypatch.setattr(case_bridge, "DEFAULT_CASES_ROOT", cases_root)
    adm = AdmissionPipeline()

    # 1. Modified baseline SHA-256 + attempted bypass_auto_rules & enforcement_policy downgrade
    cdir1, _ = _make_contract_case(cases_root, "SMOKE_Adv_Tamper")
    (cdir1 / "outputs" / "base_specimen.p3sav").write_bytes(b"TAMPERED_BYTES")
    r1 = adm.evaluate(
        product="pfc3d",
        script_text="model new\nmodel solve ratio-average 1e-5 or cycles 100\n",
        case_id="SMOKE_Adv_Tamper",
        bypass_auto_rules=["CONTRACT_BASELINE_TAMPERED"],
        enforcement_policy={"CONTRACT_BASELINE_TAMPERED": "warn"},
        record_decision=False,
    )
    assert r1.admitted is False
    assert "CONTRACT_BASELINE_TAMPERED" in r1.lineage_receipt["intercepted_by"]

    # 2. Omitted workload subcase blocked at Gate 8 closeout
    cdir2, _ = _make_contract_case(cases_root, "SMOKE_Adv_Subcase")
    (cdir2 / "outputs" / "results_summary.json").write_text(
        json.dumps({"case_id": "SMOKE_Adv_Subcase", "product": "pfc3d", "peak_stress_mpa": 50.0, "crack_total": 100, "subcases": {"dry_baseline": {"status": "PASS"}}, "metrics": {"ucs_mpa": 50.0}}),
        encoding="utf-8",
    )
    co2 = enforce_closeout_gate8(case_id="SMOKE_Adv_Subcase", closeout_result={"accepted": True})
    assert co2["accepted"] is False
    assert co2["gate8_contract_check"]["violations"][0]["rule_id"] == "CONTRACT_SUBCASE_OMITTED"

    # 3. Guardrail regression blocked at Gate 8 closeout
    cdir3, _ = _make_contract_case(cases_root, "SMOKE_Adv_Guardrail")
    (cdir3 / "outputs" / "results_summary.json").write_text(
        json.dumps({"subcases": {"dry_baseline": {"status": "PASS"}, "wet_01": {"status": "PASS"}}, "metrics": {"ucs_mpa": 35.0, "ek_eb": 0.05}}),
        encoding="utf-8",
    )
    co3 = enforce_closeout_gate8(case_id="SMOKE_Adv_Guardrail", closeout_result={"accepted": True})
    assert co3["accepted"] is False
    assert co3["gate8_contract_check"]["violations"][0]["rule_id"] == "CONTRACT_GUARDRAIL_REGRESSION"

    # 4. Over-budget submit blocked
    cdir4, _ = _make_contract_case(cases_root, "SMOKE_Adv_Budget", max_submits=2)
    (cdir4 / "outputs" / "contract_budget.json").write_text(json.dumps({"submits_used": 2, "wall_minutes": 5.0}), encoding="utf-8")
    r4 = adm.evaluate(
        product="pfc3d",
        script_text="model new\nmodel solve ratio-average 1e-5 or cycles 100\n",
        case_id="SMOKE_Adv_Budget",
        record_decision=False,
    )
    assert r4.admitted is False
    assert "CONTRACT_BUDGET_EXCEEDED" in r4.lineage_receipt["intercepted_by"]


def test_backward_compat_module_budget_and_preserved_locks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """V01-V04/S02-S17 without run_contract.json remain unaffected; contract_guard <=250L; SSOT thresholds unchanged."""
    assert Path(tempfile.gettempdir()).exists()
    cg_path = Path(__file__).resolve().parents[1] / "src" / "geolab_v2" / "contract_guard.py"
    assert len(cg_path.read_text(encoding="utf-8").splitlines()) <= 250

    cases_root = tmp_path / "cases"
    monkeypatch.setattr(case_bridge, "DEFAULT_CASES_ROOT", cases_root)
    (cases_root / "V01_Yu2026_FVMDEM_UCS").mkdir(parents=True)
    res = enforce_closeout_gate8(case_id="V01_Yu2026_FVMDEM_UCS", closeout_result={"accepted": True})
    assert res == {"accepted": True}
    assert ERROR_TIER_THRESHOLDS["tier1_analytical_vv_pct"] == 2.0
    assert ERROR_TIER_THRESHOLDS["tier2_dry_benchmark_flac_pct"] == 3.0
    assert ERROR_TIER_THRESHOLDS["tier2_dry_benchmark_pfc_pct"] == 5.0
    assert ERROR_TIER_THRESHOLDS["tier3_extrapolation_target_pct"] == 10.0
    assert ERROR_TIER_THRESHOLDS["tier3_extrapolation_hard_max_pct"] == 15.0
    assert PHYSICS_SELF_CONSISTENCY_LOCKS["ek_eb_max"] == 0.01
    assert PHYSICS_SELF_CONSISTENCY_LOCKS["orphan_balls_max"] == 0
    assert PHYSICS_SELF_CONSISTENCY_LOCKS["coord_number_min"] == 9.0
    assert PHYSICS_SELF_CONSISTENCY_LOCKS["damage_initial"] == 1.0


def test_enrolled_contract_deletion_nan_and_pre_writeback_veto(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Deleting run_contract.json on enrolled case fails closed; NaN rejected; Gate 8 vetoes before write_back."""
    cases_root = tmp_path / "cases"
    monkeypatch.setattr(case_bridge, "DEFAULT_CASES_ROOT", cases_root)
    cdir, _ = _make_contract_case(cases_root, "SMOKE_Enrolled_Delete")
    adm = AdmissionPipeline()
    assert adm.evaluate(product="pfc3d", script_text="model new\nmodel solve ratio-average 1e-5 or cycles 100\n", case_id="SMOKE_Enrolled_Delete", record_decision=False).admitted is True

    # Delete run_contract.json -> enrolled flag blocks silent revert to legacy mode
    (cdir / "run_contract.json").unlink()
    r_del = adm.evaluate(product="pfc3d", script_text="model new\nmodel solve ratio-average 1e-5 or cycles 100\n", case_id="SMOKE_Enrolled_Delete", record_decision=False)
    assert r_del.admitted is False
    assert "CONTRACT_BASELINE_TAMPERED" in r_del.lineage_receipt["intercepted_by"]
    co_del = enforce_closeout_gate8(case_id="SMOKE_Enrolled_Delete", closeout_result={"accepted": True})
    assert co_del["accepted"] is False

    # NaN guardrail rejected
    cdir_nan, _ = _make_contract_case(cases_root, "SMOKE_NaN_Guard")
    (cdir_nan / "outputs" / "results_summary.json").write_text(
        json.dumps({"subcases": {"dry_baseline": {"status": "PASS"}, "wet_01": {"status": "PASS"}}, "metrics": {"ucs_mpa": float("nan")}}),
        encoding="utf-8",
    )
    co_nan = enforce_closeout_gate8(case_id="SMOKE_NaN_Guard", closeout_result={"accepted": True})
    assert co_nan["accepted"] is False
