"""Property tests for historical bugs + formal state-machine invariant & counterexample verification."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import random
import tempfile

import pytest


# ==================================================================
# A. Historical Bug Property Tests (rea151 83 rules, CRLF, NaN, paths)
# ==================================================================

def test_rule_catalog_83_rules_well_formed() -> None:
    from itasca_geolab.code.rule_catalog import RULE_CATALOG

    assert len(RULE_CATALOG) >= 83
    names = [r["rule"] for r in RULE_CATALOG]
    assert len(names) == len(set(names)), "Duplicate rule IDs in RULE_CATALOG"
    for r in RULE_CATALOG:
        assert r["severity"] in ("CRITICAL", "WARNING")
        assert r.get("mac_alias")


@pytest.mark.parametrize("width", list(range(0, 25)) + list(range(51, 85)))
def test_property_pfc9_legend_width_out_of_bounds_always_blocked(width: int) -> None:
    from itasca_geolab.code.rea151_linter import find_rea151_violations

    script = f"import itasca as it\nit.command(\"plot 'v2_pub' legend active true placement left size {width},40\")\n"
    vs = find_rea151_violations(script, filename="prop_bad_size.py")
    assert any(v["rule"] == "PFC9_PLOT_LEGEND_SIZE_RANGE" and v["severity"] == "CRITICAL" for v in vs)


@pytest.mark.parametrize("width", [25, 26, 30, 38, 45, 50])
def test_property_pfc9_legend_width_in_bounds_never_false_positives(width: int) -> None:
    from itasca_geolab.code.rea151_linter import find_rea151_violations

    script = f"import itasca as it\nit.command(\"plot 'v2_pub' legend active true placement left size {width},40\")\n"
    vs = find_rea151_violations(script, filename="prop_ok_size.py")
    assert not any(v["rule"] == "PFC9_PLOT_LEGEND_SIZE_RANGE" for v in vs)


@pytest.mark.parametrize(
    "pair",
    [
        "outline active off title active false",
        "title active false legend active false",
        "outline active off title-job active false",
        "title-job active false legend active false",
        "outline active off title active false title-job active false legend active false",
    ],
)
def test_property_pfc9_chained_plot_subcommands_always_blocked(pair: str) -> None:
    from itasca_geolab.code.rea151_linter import find_rea151_violations

    script = f"import itasca as it\nit.command(\"plot 'v2_pub' {pair}\")\n"
    vs = find_rea151_violations(script, filename="prop_chain.py")
    assert any(v["rule"] == "PFC9_PLOT_CHAINED_SUBCOMMANDS" and v["severity"] == "CRITICAL" for v in vs)


@pytest.mark.parametrize("eol,expect_hit", [("\n", True), ("\r\n", False)])
def test_property_program_call_lf_swallow_invariant(eol: str, expect_hit: bool) -> None:
    from itasca_geolab.code.rea151_linter import find_rea151_violations

    script = f"program call 'helper.p3fis'{eol}model cycle 10{eol}"
    vs = find_rea151_violations(script, filename="prop_eol.p3dat")
    hit = any(v["rule"] == "PFC9_PROGRAM_CALL_LF_SWALLOW" for v in vs)
    assert hit is expect_hit


@pytest.mark.parametrize("bad_cid", ["../escape", "a/b", "a\\b", "case.", "case..", "V01.", "CON.", "CON", "  "])
def test_property_case_id_traversal_and_trailing_dot_rejected(bad_cid: str) -> None:
    from geolab_v2.case_bridge import validate_case_id

    with pytest.raises(ValueError):
        validate_case_id(bad_cid)


@pytest.mark.parametrize("bad_val", [float("nan"), float("inf"), float("-inf")])
@pytest.mark.parametrize("metric", ["ek_eb", "orphan_balls", "coord_number", "damage_initial"])
def test_property_non_finite_physics_locks_always_rejected(metric: str, bad_val: float, tmp_path: Path) -> None:
    from geolab_v2.contract_guard import canonical_contract_sha256, enforce_closeout_gate8

    cdir = tmp_path / "CASE_NAN"
    (cdir / "outputs").mkdir(parents=True)
    doc = {
        "schema_version": "run_contract.v1",
        "case_id": "CASE_NAN",
        "required_subcases": ["dry"],
        "budget": {"max_submits": 6, "max_wall_minutes": 45.0, "no_progress_patience": 2},
        "guardrails": {"metrics": {}},
    }
    doc["contract_sha256"] = canonical_contract_sha256(doc)
    (cdir / "run_contract.json").write_text(json.dumps(doc), encoding="utf-8")
    (cdir / "outputs" / "results_summary.json").write_text(
        json.dumps({"subcases": {"dry": {"status": "PASS"}}, "metrics": {metric: bad_val}}, allow_nan=True),
        encoding="utf-8",
    )
    out = enforce_closeout_gate8(case_id="CASE_NAN", closeout_result={"accepted": True}, cases_root=tmp_path)
    assert out["accepted"] is False
    assert any(v["rule_id"] == "CONTRACT_GUARDRAIL_REGRESSION" for v in out["gate8_contract_check"]["violations"])


# ==================================================================
# B. Formal State-Machine Invariants & Counterexample Search
# ==================================================================

def test_invariant_ledger_fence_monotonicity_idempotency_and_terminal_absorption(tmp_path: Path) -> None:
    from geolab_v2.ledger import DurableLedger, TERMINAL_STATES

    db = tmp_path / "wf.sqlite3"
    led = DurableLedger(db)

    # 1. Idempotency key deduplication invariant
    j1 = led.create_job(product="pfc3d", driver="NoopDriver", operation="solve", case_id="C1", admission={"admitted": True}, idempotency_key="idem-1")[0]
    j2 = led.create_job(product="pfc3d", driver="NoopDriver", operation="solve", case_id="C1", admission={"admitted": True}, idempotency_key="idem-1")[0]
    assert j1 == j2

    # 2. Lease fence token strict monotonicity & stale fence rejection
    ft1 = led.acquire_lease(j1, owner="w1", ttl_seconds=0.01)
    assert ft1 is not None and ft1 >= 1
    assert led.renew_lease(j1, owner="w1", fence_token=ft1, ttl_seconds=0.01) is True
    assert led.renew_lease(j1, owner="w1", fence_token=ft1 + 99, ttl_seconds=10.0) is False

    # After lease expires, new owner gets strictly greater fence token
    import time
    time.sleep(0.03)
    ft2 = led.acquire_lease(j1, owner="w2", ttl_seconds=30.0)
    assert ft2 is not None and ft2 > ft1
    assert led.renew_lease(j1, owner="w1", fence_token=ft1, ttl_seconds=30.0) is False

    # 3. Terminal state absorption invariant (hunting counterexample!)
    for term in sorted(TERMINAL_STATES):
        jid = led.create_job(product="pfc3d", driver="NoopDriver", operation="solve", case_id="C2", admission={"admitted": True})[0]
        ft = led.acquire_lease(jid, owner="w1", ttl_seconds=30.0)
        assert ft is not None
        assert led.transition(jid, status="RUNNING", fence_token=ft) is True
        assert led.transition(jid, status=term, fence_token=ft) is True
        # Counterexample probe: attempting to resurrect terminal job back to RUNNING MUST fail!
        resurrected = led.transition(jid, status="RUNNING", fence_token=ft)
        assert resurrected is False, f"COUNTEREXAMPLE FOUND: ledger allowed {term} -> RUNNING!"
        assert led.get_job(jid)["status"] == term


def test_invariant_cas_idempotency_bitflip_detection_and_gc_safety(tmp_path: Path) -> None:
    from geolab_v2.cas import ContentAddressableStore

    cas = ContentAddressableStore(tmp_path / "cas")
    rng = random.Random(20261130)
    kept: set[str] = set()
    blobs = []
    for i in range(25):
        payload = rng.randbytes(64 + i * 7)
        src1 = tmp_path / f"in_{i}_a.bin"
        src2 = tmp_path / f"in_{i}_b.bin"
        src1.write_bytes(payload)
        src2.write_bytes(payload)
        b1 = cas.put_file(src1, kind="artifact")
        b2 = cas.put_file(src2, kind="artifact")
        assert b1.sha256 == b2.sha256 and b1.path == b2.path
        assert cas.verify(b1.sha256, ".bin") is True
        blobs.append(b1)
        if i % 2 == 0:
            kept.add(b1.sha256)

    removed = cas.gc_unreferenced(kept)
    assert removed == 12
    for b in blobs:
        if b.sha256 in kept:
            assert cas.verify(b.sha256, ".bin") is True
        else:
            with pytest.raises(FileNotFoundError):
                cas.get_path(b.sha256, ".bin")

    # Bitflip integrity invariant on a surviving blob
    victim = next(b for b in blobs if b.sha256 in kept)
    raw = bytearray(victim.path.read_bytes())
    raw[len(raw) // 2] ^= 0x01
    victim.path.chmod(0o666)
    victim.path.write_bytes(bytes(raw))
    assert cas.verify(victim.sha256, ".bin") is False


def test_invariant_dual_host_lock_mutual_exclusion_and_cross_host_guard(tmp_path: Path) -> None:
    from itasca_geolab.code.dual_host_lock import (
        DualHostLockConflict,
        acquire_owner_lock,
        release_owner_lock,
    )

    lp = tmp_path / "active_owner.lock"
    def _try_acq(idx: int) -> str | None:
        host = f"host-{idx}"
        try:
            acquire_owner_lock(host=host, scope=f"cases/C_{idx}", ttl_sec=60, lock_path=lp)
            return host
        except DualHostLockConflict:
            return None

    with ThreadPoolExecutor(max_workers=8) as ex:
        winners = [w for w in ex.map(_try_acq, range(8)) if w is not None]
    assert len(winners) == 1, f"Mutual exclusion violated: winners={winners}"
    owner = winners[0]
    other = "host-intruder"
    with pytest.raises(DualHostLockConflict):
        release_owner_lock(host=other, lock_path=lp, force=False)
    release_owner_lock(host=owner, lock_path=lp)


def test_invariant_contract_guard_budget_monotonicity_and_enrolled_deletion_failclosed(tmp_path: Path) -> None:
    from geolab_v2.contract_guard import (
        canonical_contract_sha256,
        check_submit_contract,
        enforce_closeout_gate8,
        record_submit_usage,
    )

    cdir = tmp_path / "CASE_INV"
    (cdir / "outputs").mkdir(parents=True)
    doc = {
        "schema_version": "run_contract.v1",
        "case_id": "CASE_INV",
        "required_subcases": ["dry"],
        "budget": {"max_submits": 6, "max_wall_minutes": 45.0, "no_progress_patience": 2},
        "guardrails": {"metrics": {}},
    }
    doc["contract_sha256"] = canonical_contract_sha256(doc)
    cp = cdir / "run_contract.json"
    cp.write_text(json.dumps(doc), encoding="utf-8")
    (cdir / "outputs" / "results_summary.json").write_text(
        json.dumps({"subcases": {"dry": {"status": "PASS"}}, "metrics": {}}),
        encoding="utf-8",
    )

    # First check enrolls the case and passes
    assert check_submit_contract(case_id="CASE_INV", cases_root=tmp_path) == []
    prev_used = 0
    for improved in (False, True, False, False):
        st = record_submit_usage(case_id="CASE_INV", cases_root=tmp_path, improved=improved)
        assert st["submits_used"] == prev_used + 1
        prev_used = st["submits_used"]
    # Two consecutive non-improving submits -> BUDGET_CIRCUIT_BREAKER tripped!
    errs = check_submit_contract(case_id="CASE_INV", cases_root=tmp_path)
    assert any(e["rule_id"] == "BUDGET_CIRCUIT_BREAKER" for e in errs)

    # Deleting run_contract.json after enrollment MUST fail-closed (never silently downgrade to legacy no-op!)
    cp.unlink()
    out = enforce_closeout_gate8(case_id="CASE_INV", closeout_result={"accepted": True}, cases_root=tmp_path)
    assert out["accepted"] is False
    assert any(e["rule_id"] == "CONTRACT_BASELINE_TAMPERED" for e in out["gate8_contract_check"]["violations"])
