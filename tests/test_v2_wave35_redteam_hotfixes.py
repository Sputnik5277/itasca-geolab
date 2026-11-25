"""Wave 3.5 Red-Team Hotfixes Regression Tests (Monitor Recursion, Replay Template, Ledger CaseId, Linter Quotes & Continuations)."""
from __future__ import annotations

from pathlib import Path

from geolab_v2.admission import AdmissionPipeline
from geolab_v2.case_bridge import REPLAY_SCRIPT_TEMPLATE
from geolab_v2.catalog_port import get_catalog_domain
from geolab_v2.drivers import DriverJobSpec, DriverOutcome
from geolab_v2.supervisor import OutOfProcessSupervisor
from itasca_geolab import monitor
from itasca_geolab.code.rea151_linter import find_rea151_violations


class _FailDriver:
    def run(self, spec: DriverJobSpec, work_dir: Path, dump_dir: Path, on_event, on_pid) -> DriverOutcome:
        work_dir.mkdir(parents=True, exist_ok=True)
        return DriverOutcome(status="FAILED", exit_code=1, error={"code": "SOLVER_ERROR", "message": "boom"})


class _CrashDriver:
    def run(self, spec: DriverJobSpec, work_dir: Path, dump_dir: Path, on_event, on_pid) -> DriverOutcome:
        raise RuntimeError("unexpected driver crash")


def test_wave35_monitor_no_recursion_and_postprocess_catalog_has_4_recipes() -> None:
    """monitor.postprocess_presets must not recurse, and catalog/postprocess returns real POST_PROCESS_RECIPES."""
    pp = monitor.postprocess_presets
    assert hasattr(pp, "POST_PROCESS_RECIPES")
    cat = get_catalog_domain("postprocess")
    assert cat["ok"] is True
    assert cat["catalog_warning"] is None
    assert len(cat["study_presets"]) >= 4


def test_wave35_replay_script_template_valid_syntax_and_placeholders() -> None:
    """REPLAY_SCRIPT_TEMPLATE uses 'plot create', 'program call', '{png_str}', '{prj_str}' and passes Admission."""
    pipe = AdmissionPipeline()
    for prod in ("pfc3d", "flac3d"):
        tpl = REPLAY_SCRIPT_TEMPLATE[prod]
        assert "plot create 'v2_pub'" in tpl
        assert "plot 'v2_pub' create" not in tpl
        assert "model restore" not in tpl
        assert "{png_str}" in tpl and "{prj_str}" in tpl
        res = pipe.evaluate(product=prod, script_text=tpl, operation="render", language="python", sav_origin="replay_script")
        assert res.admitted is True, (prod, [v.__dict__ for v in res.violations])


def test_wave35_ledger_case_id_exact_and_failed_crashed_timing_no_ghost_dirs(tmp_path: Path) -> None:
    """case_id exact match finds FAILED/CRASHED jobs, prevents '_' wildcard collision, and skips non-existent ghost case dirs."""
    rt = tmp_path / "rt"
    cases_root = tmp_path / "cases"
    existing_case = cases_root / "V02_A"
    existing_case.mkdir(parents=True)
    g_idx = tmp_path / "timing-runs-index.jsonl"

    sup = OutOfProcessSupervisor(rt, enforce_dual_host_lock=False)
    sup.drivers["ConsoleBatchDriver"] = _FailDriver()
    r1 = sup.submit_job(
        product="pfc3d", script_text="model new\n", operation="solve", language="dat",
        trace_id="trc-fail-1", extra={"case_id": "V02_A", "cases_root": str(cases_root), "global_index_path": str(g_idx)},
    )
    j1 = sup.wait_job(r1["job_id"], timeout=10.0)
    assert j1["status"] == "FAILED"
    assert (existing_case / "evidence" / "timing-ledger.jsonl").is_file()

    # Non-existent case_id must NOT create a ghost directory in cases_root
    sup.drivers["ConsoleBatchDriver"] = _CrashDriver()
    r2 = sup.submit_job(
        product="pfc3d", script_text="model new\n", operation="solve", language="dat",
        trace_id="trc-crash-2", extra={"case_id": "V02XA_Ghost", "cases_root": str(cases_root), "global_index_path": str(g_idx)},
    )
    j2 = sup.wait_job(r2["job_id"], timeout=10.0)
    assert j2["status"] == "CRASHED"
    assert not (cases_root / "V02XA_Ghost").exists()
    assert (rt / "timing-ledger.jsonl").is_file()

    # Wildcard '_' in 'V02_A' must NOT match 'V02XA_Ghost'
    found_a = sup.list_jobs(case_id="V02_A")
    assert [x["job_id"] for x in found_a["jobs"]] == [r1["job_id"]]
    found_b = sup.list_jobs(case_id="V02XA_Ghost")
    assert [x["job_id"] for x in found_b["jobs"]] == [r2["job_id"]]


def test_wave35_python_triple_quote_command_quotes_continuation_and_capability_comments() -> None:
    """Triple-quoted itasca.command does not blank script; command(...) violations caught; FISH strings & comments pass."""
    # 1. Multiline itasca.command(\"\"\"...\"\"\") + subsequent wall delete must NOT be swallowed
    py_script = (
        'import itasca\n'
        'itasca.command("""\n'
        'model new\n'
        '""")\n'
        'itasca.command("wall servo force 0 0 -100 activate on")\n'
        'itasca.command("plot \'p\' view projection orthographic")\n'
        'itasca.command("wall delete range id 1")\n'
    )
    v_py = find_rea151_violations(py_script, filename="ch5_test.py")
    rules_py = {v["rule"] for v in v_py}
    assert "PFC9_WALL_SERVO_NO_VMAX" in rules_py
    assert "PFC9_INVALID_PLOT_KEYWORD" in rules_py
    assert "PFC9_WALL_DELETE_NO_WALLS" in rules_py

    # 2. .p3dat continuation wall delete ...\n range id 1 must catch CRITICAL
    dat_cont = "; c1\n; c2\nwall delete ...\n  range id 1\n"
    v_cont = find_rea151_violations(dat_cont, filename="cont.p3dat")
    assert any(v["rule"] == "PFC9_WALL_DELETE_NO_WALLS" and v["severity"] == "CRITICAL" for v in v_cont)

    # 3. Capability rules ignore ; comments and non-command FISH strings
    pipe = AdmissionPipeline()
    safe_f3 = "; fallback ball-zone note\nmodel new\nprogram threads 8\nmodel large-strain on\nmodel solve\n"
    res_f3 = pipe.evaluate(product="flac3d", script_text=safe_f3, operation="solve", language="dat")
    assert res_f3.admitted is True, [v.__dict__ for v in res_f3.violations]
    safe_fish = "fish define f\n  local msg = 'plot view projection orthographic'\n  local s2 = 'range z 0 1'\nend\n"
    res_fish = pipe.evaluate(product="pfc3d", script_text=safe_fish, operation="solve", language="dat")
    assert res_fish.admitted is True, [v.__dict__ for v in res_fish.violations]
