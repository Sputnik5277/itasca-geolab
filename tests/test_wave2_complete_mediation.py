"""Wave 2 /reframe + /cross-verify Complete Mediation invariants (B2 dual_host_lock, B3 bricks/gate)."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from itasca_personal.bricks import gate as bricks_gate
from itasca_personal.code import console_batch, dual_host_lock, preflight_gate, workflow_runner


def test_b2_assert_host_lock_available_blocks_other_host_via_env(tmp_path: Path, monkeypatch) -> None:
    """When another host holds an active lock, assert_host_lock_available must fail-closed."""
    lock_file = tmp_path / "active_owner.lock"
    dual_host_lock.acquire_owner_lock(host="mac-mini", scope="maintenance", ttl_sec=600, lock_path=lock_file)
    monkeypatch.setenv("ITASCA_DUAL_HOST_LOCK_PATH", str(lock_file))
    monkeypatch.setenv("ITASCA_HOST_ID", "simulation")

    with pytest.raises(dual_host_lock.DualHostLockConflict):
        dual_host_lock.assert_host_lock_available(scope="test_run")


def test_b2_guard_execution_rejects_when_other_host_holds_lock(tmp_path: Path, monkeypatch) -> None:
    """Upstream itasca_execute_code/task wrapper guard_execution must reject when foreign host holds lock."""
    lock_file = tmp_path / "active_owner.lock"
    dual_host_lock.acquire_owner_lock(host="mac-mini", scope="upstream", ttl_sec=600, lock_path=lock_file)
    monkeypatch.setenv("ITASCA_DUAL_HOST_LOCK_PATH", str(lock_file))
    monkeypatch.setenv("ITASCA_HOST_ID", "simulation")

    called = {"n": 0}

    @workflow_runner.guard_execution
    async def dummy_execute(code: str = "x = 1") -> dict:
        called["n"] += 1
        return {"ok": True}

    res = asyncio.run(dummy_execute(code="x = 1"))
    assert called["n"] == 0, "Wrapped execution should NEVER dispatch while another host holds lock"
    assert res.get("ok") is False
    assert "lock" in str(res).lower()


def test_b2_console_batch_blocks_when_other_host_holds_lock(tmp_path: Path, monkeypatch) -> None:
    """console_batch.run_batch must fail-closed before launching any worker when foreign host holds lock."""
    lock_file = tmp_path / "active_owner.lock"
    dual_host_lock.acquire_owner_lock(host="mac-mini", scope="upstream", ttl_sec=600, lock_path=lock_file)
    monkeypatch.setenv("ITASCA_DUAL_HOST_LOCK_PATH", str(lock_file))
    monkeypatch.setenv("ITASCA_HOST_ID", "simulation")

    fake_exe = tmp_path / "pfc3d900_console.exe"
    fake_exe.write_bytes(b"MZ")
    scr = tmp_path / "s.p3dat"
    scr.write_bytes(b"program threads 8\r\nmodel new\r\n")

    with pytest.raises(dual_host_lock.DualHostLockConflict):
        console_batch.run_batch([str(scr)], console_exe=str(fake_exe), trials_dir=tmp_path / "trials")


def test_b2_all_six_mediation_entrypoints_reference_lock_guard() -> None:
    """Static AST/source invariant: all 6 write/exec mediation chokepoints invoke assert_host_lock_available."""
    src_root = Path(dual_host_lock.__file__).resolve().parents[1]
    for rel in (
        "code/pfc_script_hygiene.py",
        "code/workflow_runner.py",
        "gui/gui_job.py",
        "gui/udec_tools.py",
        "closeout/closeout_service.py",
        "tools.py",
    ):
        text = (src_root / rel).read_text(encoding="utf-8")
        assert "assert_host_lock_available" in text, f"{rel} missing assert_host_lock_available chokepoint"


def test_b3_preflight_enforces_bricks_gate_before_registered_case_early_return(tmp_path: Path, monkeypatch) -> None:
    """Registered case_entrypoints scripts declaring @bricks: must NOT bypass bricks/gate via early return."""
    case_dir = tmp_path / "case_x"
    case_dir.mkdir()
    solve_py = case_dir / "solve_case.py"
    solve_py.write_text(
        "# ; @bricks: SB-NONEXISTENT-999\n; @bricks: SB-NONEXISTENT-999\nx = 1\n",
        encoding="utf-8",
    )
    fake_entries = {
        "case_x": {
            "solve": str(solve_py),
            "render": str(case_dir / "render_case.py"),
            "work": str(case_dir / "work"),
            "product": "pfc3d",
            "pinned": {},
            "figures": [],
        }
    }
    from itasca_personal import case_workflow
    monkeypatch.setattr(preflight_gate, "catalog", lambda: fake_entries)
    monkeypatch.setattr(case_workflow, "catalog", lambda: fake_entries)
    monkeypatch.setattr(preflight_gate, "_check_product", lambda c, s: None)

    with pytest.raises(preflight_gate.WorkflowError, match="UNKNOWN_SIM_BRICK|ParityBrickGate"):
        preflight_gate.preflight(entry_script=str(solve_py), reserve_hops=False)


def test_b3_undeclared_production_case_script_emits_explicit_warning_and_supports_strict(
    tmp_path: Path, monkeypatch
) -> None:
    """Production script under own-library/cases/ omitting @bricks/@papers must warn (not silently skip) and block under strict env."""
    fake_case_script = tmp_path / "own-library" / "cases" / "V99_Test" / "run_ucs.p3dat"
    fake_case_script.parent.mkdir(parents=True)
    text = "program threads 8\r\nmodel new\r\nmodel solve ratio-average 1e-5\r\n"
    fake_case_script.write_bytes(text.encode("utf-8"))

    # Default mode: explicit structured warning
    warn = bricks_gate.audit_undeclared_production_script(text, path=fake_case_script)
    assert warn is not None
    assert warn["code"] == "UNDECLARED_PARITY_BRICKS"

    # Non-production / tmp script outside own-library/cases/: None (zero test intrusion)
    non_prod = tmp_path / "scratch.p3dat"
    assert bricks_gate.audit_undeclared_production_script(text, path=non_prod) is None

    # Strict env mode: raises ParityBrickGateError
    monkeypatch.setenv("ITASCA_REQUIRE_BRICKS_DECLARATION", "1")
    with pytest.raises(bricks_gate.ParityBrickGateError, match="UNDECLARED_PARITY_BRICKS"):
        bricks_gate.audit_undeclared_production_script(text, path=fake_case_script)
