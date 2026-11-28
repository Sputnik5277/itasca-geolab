"""S1xS2 chained-coupling regression suite for immutable geolab_v2 code archiving."""
from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any, Callable

import pytest

from geolab_v2.case_bridge import mirror_job_outputs_to_case
from geolab_v2.code_archive import archive_job_script_to_case, write_render_script
from geolab_v2.drivers import DriverJobSpec, DriverOutcome
from geolab_v2.capabilities import CapabilityRegistry
from geolab_v2.drivers.gui_render_sidecar import GuiRenderSidecarDriver
from geolab_v2.supervisor import OutOfProcessSupervisor
from itasca_geolab.closeout.bronze_silver import classify_case_scripts


class _StubSolveDriver:
    driver_name = "ConsoleBatchDriver"
    supported_products = ("pfc3d", "pfc2d", "flac3d", "flac2d", "3dec")

    def __init__(self, *, succeed: bool = True) -> None:
        self.succeed = succeed

    def run(
        self,
        spec: DriverJobSpec,
        work_dir: Path,
        dump_dir: Path,
        on_event: Callable[[str, dict[str, Any]], None],
        on_pid: Callable[[int, Any], None],
    ) -> DriverOutcome:
        work_dir.mkdir(parents=True, exist_ok=True)
        ext = ".py" if spec.language == "python" else ".dat"
        sp = work_dir / f"job_{spec.job_id}{ext}"
        sp.write_text(spec.script_text, encoding="utf-8")
        sha = hashlib.sha256(sp.read_bytes()).hexdigest()
        log_p = work_dir / f"{spec.job_id}.console.log"
        log_p.write_text("ok" if self.succeed else "error", encoding="utf-8")
        return DriverOutcome(
            status="SUCCEEDED" if self.succeed else "FAILED",
            worker_pid=12345,
            exit_code=0 if self.succeed else 1,
            log_path=log_p,
            result={"script_path": str(sp), "script_sha256": sha},
            error=None if self.succeed else {"code": "ENGINE_SCRIPT_ERROR", "message": "boom"},
        )


def test_solve_archives_executed_and_raw_scripts_into_case_runs(tmp_path: Path) -> None:
    rt = tmp_path / "rt"
    cases_root = tmp_path / "cases"
    sup = OutOfProcessSupervisor(rt, enforce_dual_host_lock=False)
    sup.drivers["ConsoleBatchDriver"] = _StubSolveDriver(succeed=True)

    raw_code = "model new\nmodel title 'code-archive-test'\n"
    sub = sup.submit_job(
        product="pfc3d",
        script_text=raw_code,
        operation="solve",
        language="dat",
        trace_id="trc-archive-1",
        extra={"case_id": "CMP_Archive_Ok", "cases_root": str(cases_root)},
    )
    assert sub["admitted"] is True
    job = sup.wait_job(sub["job_id"], timeout=10.0)
    assert job["status"] == "SUCCEEDED"

    cdir = cases_root / "CMP_Archive_Ok"
    runs_dir = cdir / "outputs" / "code" / "runs"
    archived = list(runs_dir.glob(f"*_{sub['job_id']}_solve_succeeded.dat"))
    assert len(archived) == 1
    assert "model title 'code-archive-test'" in archived[0].read_text(encoding="utf-8")

    # Mutated thread injection should also preserve pre-mutation .raw.dat
    raw_archived = list(runs_dir.glob(f"*_{sub['job_id']}_solve_succeeded.raw.dat"))
    if sub.get("mutations_applied"):
        assert len(raw_archived) == 1
        assert raw_archived[0].read_text(encoding="utf-8") == raw_code

    # Verify index.jsonl & v2_manifest.json parity
    idx_lines = [json.loads(x) for x in (runs_dir / "index.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    assert len(idx_lines) == 1
    assert idx_lines[0]["job_id"] == sub["job_id"]
    assert idx_lines[0]["script_sha256"] == hashlib.sha256(archived[0].read_bytes()).hexdigest()

    mf = json.loads((cdir / "outputs" / "v2_manifest.json").read_text(encoding="utf-8"))
    assert mf["code_index_path"] == "outputs/code/runs/index.jsonl"
    assert mf["runs"][-1]["script_rel_path"] == idx_lines[0]["script_rel_path"]
    assert mf["runs"][-1]["script_sha256"] == idx_lines[0]["script_sha256"]
    assert mf["runs"][-1]["mirrored"]["script"] == str(archived[0])


def test_failed_and_rejected_scripts_persist_without_creating_ghost_dirs(tmp_path: Path) -> None:
    rt = tmp_path / "rt"
    cases_root = tmp_path / "cases"
    existing = cases_root / "CMP_Existing"
    existing.mkdir(parents=True)

    sup = OutOfProcessSupervisor(rt, enforce_dual_host_lock=False)
    sup.drivers["ConsoleBatchDriver"] = _StubSolveDriver(succeed=False)

    # 1) Failed job on existing case -> script archived into outputs/code/runs/
    r_fail_exist = sup.submit_job(
        product="pfc3d",
        script_text="model new\n",
        operation="solve",
        language="dat",
        trace_id="trc-fail-exist",
        extra={"case_id": "CMP_Existing", "cases_root": str(cases_root)},
    )
    j1 = sup.wait_job(r_fail_exist["job_id"], timeout=10.0)
    assert j1["status"] == "FAILED"
    assert list((existing / "outputs" / "code" / "runs").glob(f"*_{r_fail_exist['job_id']}_solve_failed.dat"))

    # 2) Failed job on non-existent case -> job dir keeps script, NO ghost case dir created
    r_fail_ghost = sup.submit_job(
        product="pfc3d",
        script_text="model new\n",
        operation="solve",
        language="dat",
        trace_id="trc-fail-ghost",
        extra={"case_id": "CMP_Ghost_Fail", "cases_root": str(cases_root)},
    )
    j2 = sup.wait_job(r_fail_ghost["job_id"], timeout=10.0)
    assert j2["status"] == "FAILED"
    assert not (cases_root / "CMP_Ghost_Fail").exists()
    assert (rt / "jobs" / r_fail_ghost["job_id"] / f"job_{r_fail_ghost['job_id']}.dat").is_file()

    # 3) Admission-rejected job -> rejected_<job_id>.* persisted in jobs dir; archived only for existing case, never ghost
    bad_dat = "model new\npython\nprint(1)\nend_python\n"
    r_rej_ghost = sup.submit_job(
        product="pfc2d",
        script_text=bad_dat,
        operation="solve",
        language="dat",
        trace_id="trc-rej-ghost",
        extra={"case_id": "CMP_Ghost_Rej", "cases_root": str(cases_root)},
    )
    assert r_rej_ghost["admitted"] is False
    rej_p = Path(r_rej_ghost["rejected_script_path"])
    assert rej_p.is_file()
    assert rej_p.read_text(encoding="utf-8") == bad_dat
    assert not (cases_root / "CMP_Ghost_Rej").exists()

    r_rej_exist = sup.submit_job(
        product="pfc2d",
        script_text=bad_dat,
        operation="solve",
        language="dat",
        trace_id="trc-rej-exist",
        extra={"case_id": "CMP_Existing", "cases_root": str(cases_root)},
    )
    assert r_rej_exist["admitted"] is False
    assert list((existing / "outputs" / "code" / "runs").glob(f"*_{r_rej_exist['job_id']}_solve_rejected.dat"))


def test_render_script_persisted_before_execute_code_even_on_crash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Prove render_<job_id>.py is written BEFORE acl.execute_code() so crashes still preserve the exact render code."""
    wd = tmp_path / "job_r1"
    dump_dir = tmp_path / "dumps"
    dump_dir.mkdir(parents=True)
    observed: dict[str, Any] = {}

    class _BoomAcl:
        def execute_code(self, code: str, timeout: float = 45.0) -> dict[str, Any]:
            # Must ALREADY exist on disk before execute_code returns/fails
            expected = wd / "render_r1.py"
            observed["existed_before_exec"] = expected.is_file()
            observed["disk_content"] = expected.read_text(encoding="utf-8") if expected.is_file() else ""
            return {"ok": False, "error": "simulated_opengl_crash"}

    class _DummyJob:
        def peak_memory_bytes(self) -> int:
            return 1024 * 1024
        def terminate_and_drain(self, timeout_s: float = 0) -> None:
            pass
        def close(self) -> None:
            pass

    class _DummyProc:
        pid = 42424
        def close_handles(self) -> None:
            pass

    drv = GuiRenderSidecarDriver(CapabilityRegistry(), keep_warm=False)
    monkeypatch.setattr(
        drv,
        "_spawn_sidecar",
        lambda product, work_dir, on_event: (_DummyJob(), _DummyProc(), _BoomAcl(), 1, 999, 51234),
    )
    spec = DriverJobSpec(
        job_id="r1",
        product="pfc3d",
        operation="render",
        script_text="",
        language="python",
        output_png_name="fig_test.png",
        extra={"custom_python_code": "import itasca as it\nprint('{png_str}')\n"},
    )
    out = drv.run(spec, wd, dump_dir, lambda *_: None, lambda *_: None)
    assert out.status == "FAILED"
    assert observed["existed_before_exec"] is True
    assert "fig_test.png" in observed["disk_content"]
    assert out.result["script_path"] == str(wd / "render_r1.py")
    assert out.result["script_sha256"] == hashlib.sha256((wd / "render_r1.py").read_bytes()).hexdigest()

    # And mirror_job_outputs_to_case picks up render_r1.py even when mirror_files=False (failed render on existing case)
    cdir = tmp_path / "cases" / "CMP_Render_Audit"
    cdir.mkdir(parents=True)
    mir = mirror_job_outputs_to_case(
        case_id="CMP_Render_Audit",
        job_id="r1",
        product="pfc3d",
        operation="render",
        produced_files={},
        cas_hashes={},
        work_dir=wd,
        cases_root=tmp_path / "cases",
        status="FAILED",
        mirror_files=False,
    )
    assert Path(mir["code_archive"]["script_path"]).is_file()
    assert "fig_test.png" in Path(mir["code_archive"]["script_path"]).read_text(encoding="utf-8")


def test_over_50_runs_never_truncated_in_index_and_concurrent_safe(tmp_path: Path) -> None:
    cases_root = tmp_path / "cases"
    errors: list[Exception] = []

    def _worker(i: int) -> None:
        try:
            wd = tmp_path / f"wd_{i}"
            wd.mkdir(parents=True, exist_ok=True)
            (wd / f"job_j{i:03d}.py").write_text(f"# run {i}\nprint({i})\n", encoding="utf-8")
            mirror_job_outputs_to_case(
                case_id="CMP_ManyRuns",
                job_id=f"j{i:03d}",
                product="flac3d",
                operation="solve",
                produced_files={},
                cas_hashes={},
                work_dir=wd,
                cases_root=cases_root,
                status="SUCCEEDED",
                mirror_files=True,
            )
        except Exception as exc:
            errors.append(exc)

    # First 48 sequentially, then 12 concurrently -> 60 total (> legacy 50 cap)
    for i in range(48):
        _worker(i)
    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(48, 60)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors

    cdir = cases_root / "CMP_ManyRuns"
    idx_lines = [json.loads(x) for x in (cdir / "outputs" / "code" / "runs" / "index.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    assert len(idx_lines) == 60
    assert len({r["job_id"] for r in idx_lines}) == 60

    mf = json.loads((cdir / "outputs" / "v2_manifest.json").read_text(encoding="utf-8"))
    assert len(mf["runs"]) == 60  # expanded from 50 -> 500


def test_outputs_code_runs_does_not_pollute_bronze_silver_classification(tmp_path: Path) -> None:
    cdir = tmp_path / "CMP_BS_Clean"
    (cdir / "scripts").mkdir(parents=True)
    (cdir / "scripts" / "main_solver.py").write_text("print('win')\n", encoding="utf-8")
    wd = tmp_path / "wd_bs"
    wd.mkdir()
    sp, _ = write_render_script(wd, "r99", "print('render')\n")
    archive_job_script_to_case(
        cdir, job_id="r99", product="pfc3d", operation="render", status="FAILED", script_src=sp
    )
    cls = classify_case_scripts(cdir)
    assert cls["silver_scripts"] == ["scripts/main_solver.py"]
    assert cls["bronze_scripts"] == []


def test_idempotent_rearchive_preserves_raw_script_without_raw_raw_corruption(tmp_path: Path) -> None:
    """Red-team regression: re-archiving the same mutated job must never overwrite .raw.<ext> or create .raw.raw.<ext>."""
    cdir = tmp_path / "CMP_ReArchive"
    cdir.mkdir(parents=True)
    wd = tmp_path / "wd_re"
    wd.mkdir()
    exec_p = wd / "job_j1.dat"
    raw_p = wd / "raw_j1.dat"
    exec_p.write_text("program threads 16\nmodel new\n", encoding="utf-8")
    raw_p.write_text("model new\n", encoding="utf-8")

    first = archive_job_script_to_case(
        cdir, job_id="j1", product="pfc3d", operation="solve", status="SUCCEEDED",
        script_src=exec_p, raw_script_src=raw_p,
    )
    second = archive_job_script_to_case(
        cdir, job_id="j1", product="pfc3d", operation="solve", status="SUCCEEDED",
        script_src=exec_p, raw_script_src=raw_p,
    )
    assert first["script_rel_path"] == second["script_rel_path"]
    assert first["raw_script_rel_path"] == second["raw_script_rel_path"]
    assert not second["script_rel_path"].endswith(".raw.dat")
    assert not (second["raw_script_rel_path"] or "").endswith(".raw.raw.dat")
    assert (cdir / first["raw_script_rel_path"]).read_text(encoding="utf-8") == "model new\n"
    assert (cdir / first["script_rel_path"]).read_text(encoding="utf-8") == "program threads 16\nmodel new\n"
