"""P1-2 regression tests: LPT plan, SHA256 fingerprint resume, isolated per-.sav extract & UNKNOWN semantics."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from itasca_personal.code.console_batch import (
    build_isolated_extract_script,
    classify_extract_outcome,
    compute_script_fingerprint,
    extract_sav_isolated,
    reconcile_log_and_his_peaks,
    run_console_batch_action,
    should_skip_completed,
)
from itasca_personal.code.rea151_linter import find_rea151_violations


def test_sha256_resume_guard_rejects_modified_script(tmp_path: Path) -> None:
    scr = tmp_path / "branch_a.p3dat"
    scr.write_text("model new\nmodel cycle 10\n", encoding="utf-8")
    sha1 = compute_script_fingerprint(scr)
    prev = {"script": str(scr), "status": "SUCCEEDED", "rc": 0, "script_sha256": sha1}
    assert should_skip_completed(prev, sha1) is True

    # Edit script -> hash changes -> MUST NOT skip!
    scr.write_text("model new\nmodel cycle 20\n", encoding="utf-8")
    sha2 = compute_script_fingerprint(scr)
    assert should_skip_completed(prev, sha2) is False
    # Failed/UNKNOWN previous run -> MUST NOT skip!
    assert should_skip_completed({"status": "UNKNOWN", "rc": 124, "script_sha256": sha2}, sha2) is False


def test_isolated_extract_script_passes_rea151_and_detects_corrupt_and_timeout(tmp_path: Path) -> None:
    sav_ok = tmp_path / "intact_25.sav"
    sav_bad = tmp_path / "deg0_t12.sav"
    sav_hang = tmp_path / "deg0_t50.sav"
    for p in (sav_ok, sav_bad, sav_hang):
        p.write_bytes(b"SAV")

    # Verify generated extract script obeys Batch 4B #34 (zero commands after program call *.py)
    helper_py = tmp_path / "helper.py"
    helper_py.write_text("print('ok')\n", encoding="utf-8")
    py_script = build_isolated_extract_script(sav_ok, helper_py_path=helper_py)
    crit = [v for v in find_rea151_violations(py_script, filename="extract.p3dat") if v["severity"] == "CRITICAL"]
    assert not crit, f"Unexpected critical lint violation: {crit}"

    def _fake_runner(cmd: list[str], timeout_s: int):
        scr_path = Path(cmd[2])
        if "intact_25" in scr_path.name:
            return 0, "EXTRACT_ENERGY_JSON=2.1611,1.0671,0.312,0.00126,0.52\n", "", False
        if "deg0_t12" in scr_path.name:
            return 1, "*** Unable to read integer bytepack while restoring sav\n", "", False
        return 124, "", "", True

    out_dir = tmp_path / "extract_out"
    res = extract_sav_isolated([sav_ok, sav_bad, sav_hang], out_dir, runner=_fake_runner)
    assert res["state"] == "UNKNOWN"
    assert res["succeeded"] == 1
    assert res["corrupt_sav"] == 1
    assert res["unknown"] == 1
    by_name = {Path(it["sav_path"]).name: it for it in res["items"]}
    assert by_name["intact_25.sav"]["status"] == "SUCCEEDED"
    assert abs(by_name["intact_25.sav"]["energies"]["boundary_work"] - 2.1611) < 1e-6
    assert by_name["deg0_t12.sav"]["status"] == "CORRUPT_SAV"
    assert by_name["deg0_t50.sav"]["status"] == "UNKNOWN"
    assert (out_dir / "extract_sav_summary.json").is_file()


def test_reconcile_log_vs_his_peaks_and_mcp_plan_action(tmp_path: Path) -> None:
    rec = reconcile_log_and_his_peaks(log_peak=13.424, his_peak=12.942)
    assert rec["preferred_source"] == "log_frame"
    assert rec["preferred_peak"] == 13.424
    assert rec["his_vs_log_delta_pct"] == -3.591

    heavy = tmp_path / "deg0_t50.p3dat"
    heavy.write_text("model new\nball distribute\nmodel solve cycles 80000\n", encoding="utf-8")
    light = tmp_path / "deg45_25.p3dat"
    light.write_text("model restore 'base.sav'\nmodel solve cycles 15000\n", encoding="utf-8")

    plan = run_console_batch_action(action="plan", scripts=[str(light), str(heavy)])
    assert plan["ok"] is True
    assert plan["schema_version"] == "2.0"
    assert plan["execution_id"] is not None
    # Heavy script MUST be scheduled in Wave 1 with threads >= 4
    w1 = plan["data"]["waves"][0]
    assert any("deg0_t50" in s["path"] for s in w1["scripts"])
    assert w1["threads"] >= 4

    import itasca_personal.server as srv
    tool_names = [t.name for t in asyncio.run(srv.mcp.list_tools())]
    assert "itasca_console_batch" in tool_names
