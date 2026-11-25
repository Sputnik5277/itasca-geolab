"""Regression tests for Wave 1 Control-Plane & Anti-Pollution fixes."""
from __future__ import annotations

import builtins
import json
import subprocess
import sys
from pathlib import Path

import pytest

from geolab_v2.admission import AdmissionPipeline
from geolab_v2.case_bridge import run_v2_case_closeout


def test_bare_import_failure_cluster_and_rea151_without_itasca_mcp() -> None:
    """Importing failure_cluster_ledger and rea151_linter must not require itasca_mcp on sys.path."""
    src_dir = Path(__file__).resolve().parents[1] / "src"
    probe = (
        f"import sys; sys.path = [p for p in sys.path if 'itasca-mcp' not in p.lower()]; "
        f"sys.path.insert(0, {str(src_dir)!r}); "
        "from itasca_geolab.code.failure_cluster_ledger import FAILURE_SIGNATURES; "
        "from itasca_geolab.code.rea151_linter import find_rea151_violations; "
        "import itasca_geolab.contracts as c; "
        "assert len(FAILURE_SIGNATURES) >= 13; "
        "assert c.MAX_RESPONSE_CHARS == 8000; "
        "print('OK', len(FAILURE_SIGNATURES))"
    )
    proc = subprocess.run([sys.executable, "-S", "-c", probe], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"Bare import failed: {proc.stderr}"
    assert "OK " in proc.stdout


def test_admission_fails_closed_when_rea151_linter_missing(monkeypatch) -> None:
    """If rea151_linter raises ImportError, AdmissionPipeline must reject with LINTER_UNAVAILABLE."""
    real_import = builtins.__import__

    def _blocked_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "itasca_geolab.code.rea151_linter" or (
            name == "rea151_linter" and level == 0
        ):
            raise ImportError("simulated missing linter")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", _blocked_import)
    pipe = AdmissionPipeline()
    res = pipe.evaluate(product="pfc3d", script_text="model new\nprogram threads 8\n", operation="solve", language="dat")
    assert res.admitted is False
    assert any(v.rule_id == "LINTER_UNAVAILABLE" and v.severity == "CRITICAL" for v in res.violations)


def test_case_bridge_closeout_failure_still_emits_fail_writeback(tmp_path: Path, monkeypatch) -> None:
    """run_v2_case_closeout must invoke emit_closeout_writeback(..., verdict='FAIL') on validation failure."""
    cdir = tmp_path / "V99_Fake_Fail"
    (cdir / "outputs").mkdir(parents=True)
    (cdir / "outputs" / "results_summary.json").write_text(
        json.dumps({"case_id": "V99_Fake_Fail", "product": "pfc3d"}),
        encoding="utf-8",
    )

    called: list[tuple[str, bool]] = []
    from itasca_geolab.closeout import writeback as wb_mod
    from itasca_geolab.closeout.contracts import WritebackReceipt

    def _fake_wb(req, *, verdict, summary_text, assertions=None):
        called.append((verdict, bool(req.write_back)))
        return [WritebackReceipt(substore="errors", status="MOCK_FAIL_RECORDED")]

    monkeypatch.setattr(wb_mod, "emit_closeout_writeback", _fake_wb)
    # Missing evidence/autoloop-closeout.json triggers headless_numeric failure
    res = run_v2_case_closeout(
        "V99_Fake_Fail",
        mode="headless_numeric",
        write_back=True,
        cases_root=tmp_path,
    )
    assert res["accepted"] is False
    assert called == [("FAIL", True)]
    assert res["writeback_receipts"][0]["status"] == "MOCK_FAIL_RECORDED"


def test_pytest_live_store_write_guards_block_unisolated_writes() -> None:
    """patterns.save_pattern, errors.record_error, and indexer.record_experience must block live writes under pytest."""
    from itasca_geolab import errors as err_mod, patterns as pat_mod
    from itasca_geolab.knowledge import indexer as idx_mod

    with pytest.raises(RuntimeError, match="Blocked unisolated pytest write"):
        pat_mod.save_pattern(
            name="blocked_probe_pattern",
            software="pfc3d",
            sim_type="probe",
            material="coal",
            model_setup="s",
            contact_models="c",
            loading_conditions="l",
        )
    with pytest.raises(RuntimeError, match="Blocked unisolated pytest write"):
        err_mod.record_error(title="blocked_probe_err", error_message="boom")
    with pytest.raises(RuntimeError, match="Blocked unisolated pytest write"):
        idx_mod.record_experience(title="blocked_probe_exp", content="body")
