"""Wave M1 sav_extractor & console_batch extract_profile='wave_m1' tests (Red -> Green)."""
from __future__ import annotations

import json
from pathlib import Path

from itasca_personal.code.console_batch import run_console_batch_action
from itasca_personal.code.sav_extractor import (
    build_isolated_extract_script,
    build_wave_m1_helper_script,
    extract_sav_isolated,
)


def test_wave_m1_helper_script_is_read_only_and_terminal_program_call(tmp_path: Path) -> None:
    sav = tmp_path / "sample.sav"
    sav.write_bytes(b"fake")
    helper = tmp_path / "helper_m1.py"
    helper.write_text(build_wave_m1_helper_script(tmp_path / "out_sample"), encoding="utf-8")
    p3dat = build_isolated_extract_script(sav, helper_py_path=helper)
    non_empty = [ln.strip() for ln in p3dat.splitlines() if ln.strip()]
    assert non_empty[0] == "model new"
    assert non_empty[1].startswith("model restore ")
    assert non_empty[-1].startswith("program call ")
    h_txt = helper.read_text(encoding="utf-8").lower()
    assert "model save" not in h_txt
    assert "model solve" not in h_txt


def test_extract_sav_isolated_wave_m1_profile_and_console_batch(tmp_path: Path) -> None:
    sav = tmp_path / "s09_failed.sav"
    sav.write_bytes(b"ok")
    out_dir = tmp_path / "work" / "extracted"

    def _fake_runner(cmd: list[str], timeout_sec: int) -> tuple[int, str, str, bool]:
        stem_dir = out_dir / "s09_failed"
        stem_dir.mkdir(parents=True, exist_ok=True)
        (stem_dir / "wave_m1_manifest.json").write_text(
            json.dumps({"n_contacts": 1200, "n_cracks": 340, "n_measures": 12}),
            encoding="utf-8",
        )
        return 0, 'print(f"EXTRACT_ENERGY_JSON={eb},{es},{eslip},{ek},{ed}")\nEXTRACT_ENERGY_JSON=100.0,55.0,20.0,0.1,5.0\nWAVE_M1_EXPORT_OK\n', "", False

    res = extract_sav_isolated(
        [sav],
        out_dir,
        extract_profile="wave_m1",
        runner=_fake_runner,
    )
    assert res["state"] == "SUCCEEDED"
    assert res["extract_profile"] == "wave_m1"
    assert res["items"][0]["wave_m1_manifest"]["n_contacts"] == 1200

    env = run_console_batch_action(
        action="extract_sav",
        sav_paths=[str(sav)],
        out_dir=str(out_dir),
        extract_profile="wave_m1",
        runner=_fake_runner,
    )
    assert env["ok"] is True
    assert env["data"]["extract_profile"] == "wave_m1"


def test_extract_sav_rejects_python_traceback_and_missing_manifest(tmp_path: Path) -> None:
    sav = tmp_path / "broken.sav"
    sav.write_bytes(b"ok")
    out_dir = tmp_path / "ext"

    def _tb_runner(cmd: list[str], timeout_sec: int) -> tuple[int, str, str, bool]:
        return 0, "Traceback (most recent call last):\nTypeError: boom\n", "", False

    res_tb = extract_sav_isolated([sav], out_dir, extract_profile="wave_m1", runner=_tb_runner)
    assert res_tb["state"] == "FAILED"
    assert res_tb["items"][0]["status"] == "FAILED"

    def _no_mf_runner(cmd: list[str], timeout_sec: int) -> tuple[int, str, str, bool]:
        return 0, "EXTRACT_ENERGY_JSON=1,2,3,0,0\n", "", False

    res_nomf = extract_sav_isolated([sav], out_dir / "nomf", extract_profile="wave_m1", runner=_no_mf_runner)
    assert res_nomf["state"] == "FAILED"
    assert res_nomf["items"][0]["status"] == "FAILED"
