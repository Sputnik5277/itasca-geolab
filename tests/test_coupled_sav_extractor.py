"""Tests for FLAC3D-PFC coupled .sav extractor (coupled_m1 profile, evidence stubs & REA safety)."""
from __future__ import annotations

import json
from pathlib import Path

from itasca_personal.code.console_batch import run_console_batch_action
from itasca_personal.code.coupled_sav_extractor import (
    build_coupled_helper_script,
    upsert_render_review_entries,
)
from itasca_personal.code.sav_extractor import extract_sav_isolated


def test_coupled_helper_forbids_work_shear_and_writes_no_sav(tmp_path: Path) -> None:
    code = build_coupled_helper_script(tmp_path / "out")
    low = code.lower()
    assert "work_elastic_shear" not in low
    assert "work_plastic_shear" not in low
    assert "model save" not in low
    assert "model solve" not in low
    assert "struct.node.list" in low
    assert "wall.list" in low
    assert "coupled_manifest.json" in code


def test_extract_sav_coupled_m1_and_timing_ledger(tmp_path: Path) -> None:
    case_dir = tmp_path / "S05_Coupled"
    (case_dir / "evidence").mkdir(parents=True)
    sav = case_dir / "s05_100kpa.sav"
    sav.write_bytes(b"mock")
    out_dir = case_dir / "extracted"

    def _fake_runner(cmd: list[str], timeout_sec: int) -> tuple[int, str, str, bool]:
        stem_dir = out_dir / "s05_100kpa"
        stem_dir.mkdir(parents=True, exist_ok=True)
        mf = {
            "profile": "coupled_m1",
            "n_balls": 3482,
            "continuum": {"zone_count": 0, "shell_node_count": 312, "shell_element_count": 576},
            "n_walls": 3,
            "n_cracks": 420,
        }
        (stem_dir / "coupled_manifest.json").write_text(json.dumps(mf), encoding="utf-8")
        return 0, "EXTRACT_ENERGY_JSON=120.0,45.0,18.0,0.02,4.0\nCOUPLED_M1_EXPORT_OK\n", "", False

    res = extract_sav_isolated([sav], out_dir, extract_profile="coupled_m1", runner=_fake_runner)
    assert res["state"] == "SUCCEEDED"
    assert res["extract_profile"] == "coupled_m1"
    assert res["items"][0]["wave_m1_manifest"]["continuum"]["shell_element_count"] == 576

    ledger = case_dir / "evidence" / "timing-ledger.jsonl"
    assert ledger.is_file() and ledger.stat().st_size > 0
    rows = [json.loads(ln) for ln in ledger.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert any(r["phase"] == "post_extract" and r["status"] == "SUCCEEDED" for r in rows)

    env = run_console_batch_action(
        action="extract_sav",
        sav_paths=[str(sav)],
        out_dir=str(out_dir),
        extract_profile="coupled_m1",
        runner=_fake_runner,
    )
    assert env["ok"] is True
    assert env["data"]["extract_profile"] == "coupled_m1"


def test_upsert_render_review_entries_records_pending_stub(tmp_path: Path) -> None:
    case_dir = tmp_path / "S06_Punch"
    png = case_dir / "outputs" / "plots" / "s06_3cloud.png"
    png.parent.mkdir(parents=True)
    png.write_bytes(b"\x89PNG\r\n\x1a\nMOCKPNG")
    rv = upsert_render_review_entries(case_dir, [png], preset="coupled_3cloud")
    assert rv.is_file()
    doc = json.loads(rv.read_text(encoding="utf-8"))
    rec = doc["user_figures"]["s06_3cloud.png"]
    assert rec["status"] == "PENDING_NATIVE_READ_FILE"
    assert rec["required_tool"] == "read_file"
    assert rec["size_bytes"] == len(b"\x89PNG\r\n\x1a\nMOCKPNG")
