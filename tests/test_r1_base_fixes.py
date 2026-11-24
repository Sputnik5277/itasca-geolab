"""Regression tests for Batch R1 P0 base fixes (D-01, D-03, D-05)."""
from __future__ import annotations

import asyncio
import re
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock

from itasca_mcp.bridge.client import ItascaBridgeClient
from itasca_personal.code.batch_scheduler import _wrap_script_with_threads


def test_r1_1_wrapper_strips_hardcoded_program_threads_without_touching_source(tmp_path: Path) -> None:
    src = tmp_path / "02_run_ucs.p3dat"
    orig_text = "; sample\nprogram threads 8\nmodel new\nmodel cycle 10\n"
    src.write_text(orig_text, encoding="utf-8")

    run_dir = tmp_path / "run"
    run_dir.mkdir()
    wrapper = _wrap_script_with_threads(src, run_dir, threads=4)

    # Original source file must remain untouched
    assert src.read_text(encoding="utf-8") == orig_text

    # Wrapper must set scheduler threads=4 and call a sanitized isolated copy
    wrap_text = wrapper.read_text(encoding="utf-8")
    non_comment = [ln.strip() for ln in wrap_text.splitlines() if ln.strip() and not ln.lstrip().startswith(";")]
    assert non_comment[0] == "program threads 4"
    m = re.search(r"program\s+call\s+'([^']+)'", wrap_text)
    assert m is not None
    called_path = Path(m.group(1))
    assert called_path.resolve() != src.resolve(), "wrapper must call sanitized isolated copy, not raw src with hardcoded threads"
    sanitized = called_path.read_text(encoding="utf-8")
    active_thread_lines = [
        ln for ln in sanitized.splitlines()
        if not ln.lstrip().startswith(";") and re.search(r"\bprogram\s+threads\s+\d+\b", ln, re.I)
    ]
    assert active_thread_lines == [], f"hardcoded program threads leaked into batch copy: {active_thread_lines}"


def test_r1_3a_bridge_check_task_status_surfaces_nested_error_and_output() -> None:
    cli = ItascaBridgeClient("http://127.0.0.1:9012", 1.0, 5.0)
    cli._request = AsyncMock(return_value={
        "status": "failed",
        "message": "Script execution failed: export.py\nError: NameError: bad_var",
        "data": {"status": "failed", "error": "NameError: bad_var", "output": "line 1\nTraceback..."},
    })
    res = asyncio.run(cli.check_task_status("tid_123"))
    assert res.get("error") and "NameError: bad_var" in str(res["error"])
    assert res.get("output") and "Traceback" in str(res["output"])


def test_r1_3b_code_package_import_does_not_require_fastmcp() -> None:
    code = (
        "import sys; sys.modules['fastmcp'] = None; "
        "sys.path.insert(0, r'D:\\CodexSidecars\\itasca-mcp\\upstream\\src'); "
        "import itasca_personal.code as c; "
        "assert hasattr(c, 'rea151_linter'); print('OK_NO_FASTMCP')"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=15)
    assert r.returncode == 0, f"import failed without fastmcp: {r.stderr}"
    assert "OK_NO_FASTMCP" in r.stdout


def test_r1_4_low_stress_crosshair_and_high_ek_energy_budget_boundaries(tmp_path: Path) -> None:
    from itasca_personal.monitor.measure_crosshair import (
        compute_measure_principal_stresses,
        render_measure_crosshair_figure,
    )
    from itasca_personal.monitor.energy_budget import (
        compute_energy_budget,
        render_energy_budget_figure,
        summarize_energy_suite,
    )

    # 1. Low stress (0.016 MPa) must render without error and keep >0B PNG
    circles = [
        {"cx": 0.0, "cz": -1.5, "radius": 0.15, "sxx": -1.0e4, "szz": -1.6e4, "sxz": 0.1e4},
        {"cx": 0.4, "cz": -1.5, "radius": 0.15, "sxx": -0.8e4, "szz": -1.2e4, "sxz": 0.05e4},
    ]
    mc_res = compute_measure_principal_stresses(circles)
    out1 = tmp_path / "low_stress_crosshair.png"
    render_measure_crosshair_figure([{"label": "low_stress", "result": mc_res}], out1, title="Low Stress Test")
    assert out1.is_file() and out1.stat().st_size > 10000

    # 2. High dynamic kinetic energy ratio (510%) must render cleanly without error
    b0 = compute_energy_budget(w_boundary=7.16e6, e_strain=1.0e3, e_slip=4.8e6, e_kinetic=1.05e2, e_damp=2.3e6)
    b1 = compute_energy_budget(w_boundary=7.18e6, e_strain=1.0e3, e_slip=4.8e6, e_kinetic=5.10e3, e_damp=2.3e6)
    suite = summarize_energy_suite([{"label": "t=0.0s", **b0}, {"label": "t=0.62s", **b1}])
    out2 = tmp_path / "dynamic_energy.png"
    render_energy_budget_figure(suite, out2, title="Dynamic Landslide Energy")
    assert out2.is_file() and out2.stat().st_size > 10000
