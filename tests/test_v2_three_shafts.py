"""Regression tests for the 3 integration shafts (case_bridge, Block 3 preset, Block 6 closeout)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from geolab_v2.case_bridge import (
    build_v2_preset_render_code,
    mirror_job_outputs_to_case,
    run_v2_case_closeout,
    validate_case_id,
)
from itasca_geolab.closeout.assertions import _validate_results_summary
from itasca_geolab.closeout.contracts import CloseoutInput
from itasca_geolab.closeout.writeback import emit_closeout_writeback


def test_validate_case_id_blocks_traversal_and_underscore() -> None:
    assert validate_case_id("S03_DK04") == "S03_DK04"
    for bad in ("../escape", "_hidden", "a/b", "a\\b", ""):
        with pytest.raises(ValueError):
            validate_case_id(bad)


def test_shaft1_mirror_and_manifest_provenance(tmp_path: Path) -> None:
    wd = tmp_path / "job1"
    wd.mkdir()
    sav = wd / "final.sav"
    png = wd / "fig1.png"
    prj = wd / "fig1.p2prj"
    sav.write_bytes(b"SAVDATA")
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
    prj.write_text("<project/>", encoding="utf-8")
    (wd / "results_summary.json").write_text('{"peak_stress_mpa": 10.0, "crack_total": 5}', encoding="utf-8")

    res = mirror_job_outputs_to_case(
        case_id="Case_Alpha",
        job_id="j001",
        product="pfc2d",
        operation="render",
        produced_files={"sav": sav, "png": png, "prj": prj},
        cas_hashes={"sav": "a" * 64, "png": "b" * 64},
        work_dir=wd,
        cases_root=tmp_path / "cases",
    )
    cdir = Path(res["case_dir"])
    assert (cdir / "outputs" / "sim" / "final.sav").is_file()
    assert (cdir / "outputs" / "plots" / "fig1.png").is_file()
    assert (cdir / "outputs" / "plots" / "fig1.p2prj").is_file()
    assert (cdir / "outputs" / "results_summary.json").is_file()
    manifest = json.loads((cdir / "outputs" / "v2_manifest.json").read_text(encoding="utf-8"))
    assert manifest["runs"][-1]["job_id"] == "j001"
    assert manifest["runs"][-1]["cas_hashes"]["png"] == "b" * 64


def test_shaft2_preset_codegen_uses_tnr_and_zero_upstream_bridge() -> None:
    code = build_v2_preset_render_code(
        "pfc2d", "rock_mode_b", "C:/tmp/a.sav", "C:/tmp/a.png", "Test Title", prj_str="C:/tmp/a.p2prj"
    )
    assert "Times New Roman" in code
    assert "itasca_mcp" not in code
    assert "project save 'C:/tmp/a.p2prj'" in code
    assert "export bitmap filename 'C:/tmp/a.png' size 2400 1600" in code


def test_shaft3_continuum_summary_and_smoke_writeback_block(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Continuum FLAC3D summary without crack_total must NOT be rejected
    s_p = tmp_path / "results_summary.json"
    s_p.write_text(json.dumps({"product": "flac3d", "max_disp_mm": 12.4}), encoding="utf-8")
    parsed = _validate_results_summary(s_p)
    assert parsed["max_disp_mm"] == 12.4

    # Smoke/E2E case_id must ALWAYS be blocked from live writeback even outside pytest (:19080 daemon)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    receipts = emit_closeout_writeback(
        CloseoutInput(case_id="E2E_Golden_Smoke", case_dir=str(tmp_path), product="pfc2d", write_back=True),
        verdict="PASS",
        summary_text="smoke",
    )
    assert receipts[0].status == "SKIPPED"


def test_solo_vs_concurrent_thread_budget_and_replay_admission() -> None:
    from geolab_v2.admission import AdmissionPipeline
    from geolab_v2.capabilities import CapabilityRegistry

    reg = CapabilityRegistry()
    assert reg.recommend_threads("pfc3d", concurrent_workers=1) == 16
    assert reg.recommend_threads("pfc3d", concurrent_workers=3) == 8
    assert reg.recommend_threads("pfc3d", concurrent_workers=4) == 6

    adm = AdmissionPipeline(reg)
    # 3D console .sav handoff stays blocked, while replay_script is admitted
    r_block = adm.evaluate(product="pfc3d", script_text="", operation="render", language="python", sav_origin="console")
    assert r_block.admitted is False
    r_replay = adm.evaluate(product="pfc3d", script_text="", operation="render", language="python", sav_origin="replay_script")
    assert r_replay.admitted is True


def test_concurrent_manifest_atomic_write_zero_loss(tmp_path: Path) -> None:
    import threading

    errs: list[Exception] = []
    def _worker(i: int) -> None:
        try:
            wd = tmp_path / f"job_{i}"
            wd.mkdir(parents=True, exist_ok=True)
            sav = wd / f"branch_{i}.sav"
            sav.write_bytes(f"SAV-{i}".encode())
            mirror_job_outputs_to_case(
                case_id="V03a_Concurrent_Test",
                job_id=f"j_{i}",
                product="pfc3d",
                operation="solve",
                produced_files={"sav": sav},
                cas_hashes={"sav": f"{i:064x}"},
                work_dir=wd,
                cases_root=tmp_path / "cases",
            )
        except Exception as exc:
            errs.append(exc)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errs
    manifest = json.loads((tmp_path / "cases" / "V03a_Concurrent_Test" / "outputs" / "v2_manifest.json").read_text("utf-8"))
    jids = {r["job_id"] for r in manifest["runs"]}
    assert jids == {f"j_{i}" for i in range(8)}


def test_headless_numeric_closeout_passes_without_png_while_full_blocks(tmp_path: Path) -> None:
    cdir = tmp_path / "cases" / "V03b_Headless_Check"
    (cdir / "outputs").mkdir(parents=True)
    (cdir / "evidence").mkdir(parents=True)
    (cdir / "outputs" / "results_summary.json").write_text(
        json.dumps({"peak_stress_mpa": 1.2, "crack_total": 37858, "energy_partition_final_J": {"boundary_work": 0.46, "strain_energy": 0.12}}),
        encoding="utf-8",
    )
    (cdir / "evidence" / "autoloop-closeout.json").write_text('{"status": "PASS"}', encoding="utf-8")

    r_full = run_v2_case_closeout("V03b_Headless_Check", mode="full", write_back=False, cases_root=tmp_path / "cases")
    assert r_full["accepted"] is False

    r_headless = run_v2_case_closeout("V03b_Headless_Check", mode="headless_numeric", write_back=False, cases_root=tmp_path / "cases")
    assert r_headless["accepted"] is True
    assert r_headless["closeout"]["mode"] == "headless_numeric"


def test_sidecar_custom_python_code_preserves_dict_literals() -> None:
    txt = (Path(__file__).resolve().parents[1] / "src" / "geolab_v2" / "drivers" / "gui_render_sidecar.py").read_text("utf-8")
    assert '.format(sav_str=' not in txt
    assert '.replace("{png_str}", png_str)' in txt
