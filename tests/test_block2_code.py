"""Regression tests for Block 2 (itasca_personal.code)."""
from __future__ import annotations

from itasca_personal import case_workflow, rea151_linter
from itasca_personal.code import (
    PreflightInput,
    PreflightVerdict,
    RunHandle,
    run_preflight_checks,
    runtime_facade,
    udec,
)


def test_run_preflight_checks_blocks_rea151_v9_and_ast_hazards() -> None:
    bad_v9 = run_preflight_checks(
        PreflightInput(script="zone gridpoint initialize biot-modulus 2e9\n", filename="a.f3dat")
    )
    assert isinstance(bad_v9, PreflightVerdict)
    assert bad_v9.ok is False
    assert any(b["rule"] == "V9_BIOT_MODULUS_DEPRECATED" for b in bad_v9.blockers)

    bad_wall = run_preflight_checks(
        PreflightInput(script='import itasca\nitasca.command("wall delete range x -1 1")\n', filename="b.py")
    )
    assert bad_wall.ok is False

    bad_loop = run_preflight_checks(
        PreflightInput(script='import itasca\nfor i in range(3):\n    itasca.command("model cycle 10")\n', filename="c.py")
    )
    assert bad_loop.ok is False


def test_run_preflight_checks_allows_modern_90_script() -> None:
    script = (
        "import itasca\n"
        'itasca.command("""\n'
        "zone gridpoint initialize biot 2e9\n"
        "model mechanical follower on\n"
        '""")\n'
    )
    ok = run_preflight_checks(
        PreflightInput(
            script=script,
            filename="ok.py",
            product="flac3d",
            version="9.0",
        )
    )
    assert ok.ok is True
    assert ok.blockers == []


def test_run_handle_and_shims_and_facades() -> None:
    rh = RunHandle(run_id="r1", product="flac3d", transport="console", port=9011)
    assert rh.to_dict()["transport"] == "console"
    assert hasattr(case_workflow, "preflight")
    assert hasattr(rea151_linter, "find_rea151_violations")
    assert hasattr(udec.udec_conpty, "run_udec_batch_call")
    assert hasattr(runtime_facade.gui_job, "register")


def test_block2_wires_inject_program_threads_and_16t_inflection() -> None:
    assert case_workflow.recommend_threads("solo") == 16
    assert case_workflow.recommend_threads("batch") == 8
    verdict = run_preflight_checks(
        PreflightInput(script="model new\nmodel solve ratio-average 1e-5\n", filename="s.p3dat")
    )
    assert verdict.ok is True
    assert verdict.details.get("recommended_threads") == 16
    preview = verdict.details.get("threads_injected_preview", "")
    assert preview.splitlines()[0] == "program threads 16"
    assert any(w["rule"] == "PERF_MISSING_PROGRAM_THREADS" for w in verdict.warnings)
