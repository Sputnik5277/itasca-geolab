"""Wave 3 /reframe + /cross-verify convergence & observability invariants (B6, B7)."""
from __future__ import annotations

import json
import warnings
from pathlib import Path

from itasca_personal import server as personal_server
from itasca_personal.code import case_feedback_ingestor, dual_host_lock, workflow_runner
from itasca_personal.gui.job_state import Job


def test_b6_server_instructions_progressive_disclosure_budget() -> None:
    """mcp.instructions must stay <= 16,000 chars while retaining contract reference & core tokens."""
    instr = personal_server.mcp.instructions or ""
    assert len(instr) <= 16000, f"mcp.instructions bloated to {len(instr)} chars (limit 16,000)"
    assert "module_runtime_contract" in instr
    for token in ("softbonded", "Six-Module Architecture (lu/main):", "sim-verifier", "itasca_console_batch"):
        assert token in instr


def test_b6_module_runtime_contract_preserved_losslessly() -> None:
    """Extracted IT-19/23 module runtime contract must live in module_runtime_contract.py without data loss."""
    from itasca_personal import module_runtime_contract as mrc

    text = mrc.MODULE_RUNTIME_CONTRACT
    assert len(text) >= 7000
    for token in ("triax-p10000", "IT23 semantic_selection", "stress_strain_mpa_snapshot", "import_checkpoint"):
        assert token in text


def test_b6_task_context_golden_path_includes_lock_and_bricks(tmp_path: Path, monkeypatch) -> None:
    """itasca_personal_task_context must fuse dual_host_lock status and parity_bricks_top3 in one call."""
    import asyncio
    from fastmcp import FastMCP
    from itasca_personal import tools as personal_tools

    lock_file = tmp_path / "active_owner.lock"
    dual_host_lock.acquire_owner_lock(host="simulation", scope="cases/V99", ttl_sec=600, lock_path=lock_file)
    monkeypatch.setenv("ITASCA_DUAL_HOST_LOCK_PATH", str(lock_file))

    mcp = FastMCP("wave3-test")
    personal_tools.register(mcp)
    tool_map = {t.name: t.fn for t in asyncio.run(mcp.list_tools())}
    res = tool_map["itasca_personal_task_context"](
        query="brazilian triaxial",
        software="pfc3d",
        product_version=None,
        dimension=None,
        limit=2,
        include_udec=False,
        backend="auto",
    )
    assert res.get("ok") is True
    data = res["data"]
    assert "dual_host_lock" in data
    assert data["dual_host_lock"]["locked"] is True
    assert data["dual_host_lock"]["owner"] == "simulation"
    assert "parity_bricks_top3" in data
    assert isinstance(data["parity_bricks_top3"], list)
    assert len(data["parity_bricks_top3"]) <= 3


def test_b7_job_view_exposes_sav_disk_diagnostics_and_small_sav_warning(tmp_path: Path) -> None:
    """Job.view() (gui_job status) must expose latest_sav bytes and flag <256KB empty/collapsed SAVs (S-03 P6)."""
    small_sav = tmp_path / "ftc_bonded.sav"
    small_sav.write_bytes(b"ITASCA" + b"0" * 123_000)  # ~123 KB collapsed SAV like S-03 P6

    job = Job(
        id="j_obs",
        url="http://127.0.0.1:9012",
        route={"product": "pfc3d", "port": 9012, "started": True, "instance": {"pid": 1, "instance_id": "x"}},
        directory=tmp_path,
    )
    view = job.view()
    assert "disk_diagnostics" in view
    diag = view["disk_diagnostics"]
    assert diag["sav_count"] == 1
    assert diag["latest_sav"]["bytes"] == small_sav.stat().st_size
    assert diag["small_sav_warning"] is True


def test_b7_feedback_ingestor_tracks_corrupt_timing_lines_and_gate_event_warns(tmp_path: Path, monkeypatch) -> None:
    """Corrupt timing-ledger lines must be counted (not silently dropped); record_gate_event DB failures must warn."""
    cdir = tmp_path / "V99_Test"
    (cdir / "outputs").mkdir(parents=True)
    (cdir / "evidence").mkdir(parents=True)
    (cdir / "outputs" / "results_summary.json").write_text(json.dumps({"title": "V99"}), encoding="utf-8")
    (cdir / "evidence" / "autoloop-closeout.json").write_text(json.dumps({"verdict": "PASS"}), encoding="utf-8")
    (cdir / "evidence" / "timing-ledger.jsonl").write_text(
        '{"duration_sec": 12.5}\n{BAD_JSON_LINE\n{"duration_ms": 2500}\n',
        encoding="utf-8",
    )

    out = case_feedback_ingestor.ingest_case_to_parity_feedback(cdir, feedback_dir=tmp_path / "fb")
    card = json.loads(Path(out["card_path"]).read_text(encoding="utf-8"))
    assert card.get("timing_ledger_parse_errors") == 1

    # Force sqlite connect failure in record_gate_event -> must emit RuntimeWarning instead of silent pass
    def _boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(workflow_runner.sqlite3, "connect", _boom)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        workflow_runner.record_gate_event("test_evt", "R1", "detail", case_id="c1")
    assert any(issubclass(w.category, RuntimeWarning) for w in caught), "record_gate_event silently swallowed DB error"
