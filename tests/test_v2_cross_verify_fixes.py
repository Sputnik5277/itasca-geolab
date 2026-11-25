from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, get_args, get_type_hints

import pytest

from geolab_v2.admission import AdmissionPipeline
from geolab_v2.capabilities import CapabilityRegistry
from geolab_v2.case_bridge import run_v2_case_closeout
from geolab_v2.mcp_server import build_v2_server
from geolab_v2.supervisor import OutOfProcessSupervisor


def test_dual_host_lock_actually_blocks_conflict(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from itasca_geolab.code import dual_host_lock

    def _boom(host: str = "simulation-v2", **kwargs: Any) -> None:
        raise dual_host_lock.DualHostLockConflict("locked by another host")

    monkeypatch.setattr(dual_host_lock, "assert_host_lock_available", _boom)
    sup = OutOfProcessSupervisor(runtime_dir=tmp_path / "rt", enforce_dual_host_lock=True)
    res = sup.submit_job(
        product="pfc2d",
        script_text="model new\nprogram quit\n",
        operation="solve",
        language="dat",
    )
    assert res["admitted"] is False
    assert "ADMISSION_REJECTED" in str(res.get("error", {}).get("code", ""))


def test_flac3d_extension_mapping_allows_legal_solve_and_catches_missing_large_strain() -> None:
    adm = AdmissionPipeline(CapabilityRegistry())

    legal_flac = "program threads 8\nmodel new\nmodel large-strain on\nzone create brick size 2 2 2\nmodel solve\n"
    res_ok = adm.evaluate(product="flac3d", script_text=legal_flac, operation="solve", language="dat")
    rules_ok = [v.rule_id for v in res_ok.violations]
    assert not any("UNBOUNDED" in r or "SOLVE_WITHOUT_HALT" in r for r in rules_ok), f"Unexpected unbounded solve block on FLAC3D: {rules_ok}"

    missing_ls = "program threads 8\nmodel new\nzone create brick size 2 2 2\nmodel solve\n"
    res_bad = adm.evaluate(product="flac3d", script_text=missing_ls, operation="solve", language="dat")
    rules_bad = [v.rule_id for v in res_bad.violations]
    assert any("LARGE_STRAIN" in r.upper() for r in rules_bad), f"Expected FLAC3D missing large-strain rule, got: {rules_bad}"


def test_replay_script_missing_code_rejected_at_admission(tmp_path: Path) -> None:
    import asyncio

    sup = OutOfProcessSupervisor(runtime_dir=tmp_path / "rt", enforce_dual_host_lock=False)
    mcp = build_v2_server(sup)
    render_tool = asyncio.run(mcp.get_tool("itasca_render"))
    res = render_tool.fn(
        product="flac3d",
        sav_origin="replay_script",
        custom_python_code="   \n",
    )
    assert res["admitted"] is False
    assert any(v["rule_id"] == "REPLAY_SCRIPT_MISSING_CODE" for v in res.get("admission", {}).get("violations", []))


def test_python_ast_guard_rejects_syntax_error_and_crlf_inline_no_false_positive() -> None:
    adm = AdmissionPipeline(CapabilityRegistry())
    res_syn = adm.evaluate(
        product="pfc3d",
        script_text="def broken(:\n    pass\n",
        operation="render",
        language="python",
        sav_origin="replay_script",
    )
    assert res_syn.admitted is False
    assert any(v.rule_id == "PYTHON_SYNTAX_ERROR" for v in res_syn.violations)

    crlf_script = "program threads 8\r\nmodel new\r\nprogram call 'sub.p3dat'\r\nmodel solve ratio-average 1e-5\r\n"
    res_crlf = adm.evaluate(product="pfc3d", script_text=crlf_script, operation="solve", language="dat")
    assert not any(v.rule_id == "PFC9_PROGRAM_CALL_LF_SWALLOW" for v in res_crlf.violations)


def test_mcp_render_enforces_admission_and_verify_accepts_replay_script(tmp_path: Path) -> None:
    sup = OutOfProcessSupervisor(runtime_dir=tmp_path / "rt", enforce_dual_host_lock=False)
    mcp = build_v2_server(sup)

    import asyncio

    render_fn = asyncio.run(mcp.get_tool("itasca_render")).fn
    verify_fn = asyncio.run(mcp.get_tool("itasca_verify")).fn

    hints = get_type_hints(verify_fn)
    assert "replay_script" in get_args(hints["sav_origin"]), f"verify sav_origin missing replay_script: {hints['sav_origin']}"

    res = render_fn(
        product="flac3d",
        sav_origin="replay_script",
        custom_python_code="import matplotlib.pyplot as plt\nplt.plot([1, 2])\n",
    )
    assert res["admitted"] is False
    viol_ids = [v["rule_id"] for v in res.get("admission", {}).get("violations", [])]
    assert "FORBIDDEN_PLOT_LIBRARY" in viol_ids


def test_closeout_infers_product_from_v2_manifest_when_summary_lacks_product(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cdir = tmp_path / "V04_Test_Case"
    (cdir / "outputs").mkdir(parents=True)
    (cdir / "evidence").mkdir(parents=True)
    (cdir / "outputs" / "results_summary.json").write_text(
        json.dumps({"case_id": "V04_Test_Case", "status": "PASS", "metrics": {"we_m": 12.4}}),
        encoding="utf-8",
    )
    (cdir / "outputs" / "v2_manifest.json").write_text(
        json.dumps({"schema": "geolab.v2_case_manifest@1.0", "case_id": "V04_Test_Case", "runs": [{"job_id": "j1", "product": "flac3d"}]}),
        encoding="utf-8",
    )
    (cdir / "evidence" / "autoloop-closeout.json").write_text(json.dumps({"status": "PASS"}), encoding="utf-8")

    captured: dict[str, Any] = {}
    import itasca_geolab.closeout.assertions as ca
    import itasca_geolab.closeout.writeback as cw

    monkeypatch.setattr(ca, "_validate_results_summary", lambda p: json.loads(p.read_text(encoding="utf-8")))
    monkeypatch.setattr(ca, "_collect_summary_blockers", lambda d: [])

    from types import SimpleNamespace

    def _fake_emit(inp: Any, **kwargs: Any) -> list[Any]:
        captured["product"] = inp.product
        return [SimpleNamespace(substore="none", status="SKIPPED")]

    monkeypatch.setattr(cw, "emit_closeout_writeback", _fake_emit)

    out = run_v2_case_closeout(
        "V04_Test_Case",
        mode="headless_numeric",
        write_back=False,
        cases_root=tmp_path,
    )
    assert out["accepted"] is True
    assert captured["product"] == "flac3d"
