"""Wave 1 RDM Asset Tests: BS1 (PPC promotion), BS2 (PID resolver), BS3 (env_fingerprint & REA151 #54)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from itasca_geolab.bricks.pid_resolver import (
    audit_hardcoded_paths,
    is_pid,
    make_pid,
    path_to_pid,
    resolve_pid,
)
from itasca_geolab.bricks.promoter import promote_calibration_to_ppc
from itasca_geolab.bricks.tools import run_parity_bricks_action
from itasca_geolab.code.env_fingerprint import (
    collect_env_fingerprint,
    extract_script_determinism,
    stamp_manifest_with_env,
)
from itasca_geolab.code.rea151_linter import find_rea151_violations


def _make_sample_pb(tmp_path: Path) -> Path:
    pb = tmp_path / "parity-bricks"
    (pb / "papers").mkdir(parents=True)
    ppc = {
        "schema_version": "1.0",
        "kind": "paper_parity_card",
        "paper_id": "PPC-TEST-01",
        "title": "Synthetic Test Paper",
        "evidence_status": "literature_only",
        "parameters": {
            "grade_A_verbatim": [],
            "grade_B_morphological": [],
            "grade_C_missing_calibrate": [
                {
                    "slot": "pb_ten_scale",
                    "physical_bounds": [0.15, 0.60],
                    "status": "uncalibrated",
                },
                {
                    "slot": "shell_emod",
                    "physical_bounds": [1.0e6, 5.0e7],
                    "status": "uncalibrated",
                },
            ],
        },
    }
    (pb / "papers" / "PPC-TEST-01.json").write_text(json.dumps(ppc, indent=2), encoding="utf-8")
    return pb


def test_bs2_pid_roundtrip_and_audit(tmp_path: Path) -> None:
    reg = {
        "roots": {
            "repo:itasca-geolab": str(tmp_path / "itasca-geolab"),
            "templates": str(tmp_path / "own-library" / "templates"),
            "cases": str(tmp_path / "own-library" / "cases"),
            "parity_bricks": str(tmp_path / "own-library" / "parity-bricks"),
            "work": str(tmp_path / "work"),
        }
    }
    pid = path_to_pid(r"own-library/templates/template_pfc9_servo_triaxial.p3dat")
    assert pid == "urn:itasca:tpl:template_pfc9_servo_triaxial.p3dat"
    assert is_pid(pid)
    assert resolve_pid(pid, registry=reg) == tmp_path / "own-library" / "templates" / "template_pfc9_servo_triaxial.p3dat"

    work_pid = path_to_pid(r"D:\CodexSidecars\work\dk06_s01_20261122")
    assert work_pid == "urn:itasca:work:dk06_s01_20261122"
    assert make_pid("ppc", "PPC-2025-Song-DK06") == "urn:itasca:ppc:PPC-2025-Song-DK06"

    dirty = tmp_path / "dirty.json"
    dirty.write_text(json.dumps({"ref": r"D:\CodexSidecars\work\foo"}), encoding="utf-8")
    hits = audit_hardcoded_paths(tmp_path)
    assert len(hits) == 1 and hits[0]["file"] == "dirty.json"


def test_bs3_env_fingerprint_and_rule54(tmp_path: Path) -> None:
    bad_script = "model new\nprogram threads 16\nmodel deterministic on\nball distribute porosity 0.35\n"
    rules_bad = {v["rule"] for v in find_rea151_violations(bad_script, filename="gen.p3dat")}
    assert "PFC9_MISSING_MODEL_RANDOM" in rules_bad

    good_script = "model new\nprogram threads 16\nmodel deterministic on\nmodel random 10001\nball distribute porosity 0.35\n"
    rules_good = {v["rule"] for v in find_rea151_violations(good_script, filename="gen.p3dat")}
    assert "PFC9_MISSING_MODEL_RANDOM" not in rules_good

    det = extract_script_determinism(good_script)
    assert det == {"rng_seed": 10001, "deterministic_mode": "on", "declared_threads": 16}

    ef = collect_env_fingerprint(script_text=good_script, effective_threads=8, solver_product="pfc3d")
    assert ef["schema_version"] == "1.0"
    assert ef["rng_seed"] == 10001
    assert ef["effective_threads"] == 8
    assert ef["geolab_git_sha"] != ""
    assert len(ef["fingerprint_sha256"]) == 16

    mf = tmp_path / "wave_m1_manifest.json"
    mf.write_text(json.dumps({"n_balls": 12000}), encoding="utf-8")
    stamped = stamp_manifest_with_env(mf, ef)
    assert stamped["rng_seed"] == 10001
    assert stamped["effective_threads"] == 8
    assert stamped["schema_version"] == "1.0"


def test_bs1_promote_calibration_gates_and_readback(tmp_path: Path) -> None:
    pb = _make_sample_pb(tmp_path)

    # 1. Non-PASS verdict must be rejected
    rej_v = promote_calibration_to_ppc(
        "PPC-TEST-01",
        {"pb_ten_scale": 0.25},
        case_ref="cases/C1",
        verdict="FAIL",
        parity_bricks_root=pb,
        sync_fts=False,
    )
    assert rej_v["ok"] is False and rej_v["status"] == "REJECTED_VERDICT"

    # 2. Out-of-physical-bounds value must be rejected
    rej_b = promote_calibration_to_ppc(
        "PPC-TEST-01",
        {"pb_ten_scale": 9.99},
        case_ref="cases/C1",
        verdict="PASS",
        parity_bricks_root=pb,
        sync_fts=False,
    )
    assert rej_b["ok"] is False and rej_b["status"] == "REJECTED_BOUNDS_OR_SCHEMA"

    # 3. Valid PASS promotion updates both slots & evidence_status + writes structured receipt
    ok_res = promote_calibration_to_ppc(
        "PPC-TEST-01",
        {"pb_ten_scale": 0.2683, "shell_emod": 1.0e6},
        case_ref=r"D:\CodexSidecars\work\dk06_s01_20261122",
        verdict="PASS",
        holdout_tested=True,
        notes="test promotion",
        parity_bricks_root=pb,
        sync_fts=False,
    )
    assert ok_res["ok"] is True
    assert ok_res["status"] == "PASS_PPC_PROMOTED"
    assert ok_res["remaining_uncalibrated_slots"] == []

    doc = json.loads((pb / "papers" / "PPC-TEST-01.json").read_text(encoding="utf-8"))
    assert doc["evidence_status"] == "verified_on_case"
    c_map = {x["slot"]: x for x in doc["parameters"]["grade_C_missing_calibrate"]}
    assert c_map["pb_ten_scale"]["status"] == "calibrated"
    assert c_map["pb_ten_scale"]["calibrated_value"] == pytest.approx(0.2683)
    assert c_map["pb_ten_scale"]["calibration_receipt"]["case_pid"] == "urn:itasca:work:dk06_s01_20261122"
    assert c_map["pb_ten_scale"]["calibration_receipt"]["holdout_tested"] is True

    # 4. Tool facade action='promote_calibration' works end-to-end
    tool_res = run_parity_bricks_action(
        action="promote_calibration",
        paper_id="PPC-TEST-01",
        calibrated_slots={"pb_ten_scale": 0.30},
        case_ref="own-library/cases/S05",
        verdict="PASS",
        parity_bricks_root=str(pb),
    )
    assert tool_res["ok"] is True


def test_bs1_pytest_live_isolation_guard() -> None:
    """Under pytest without ITASCA_ALLOW_PYTEST_LIVE_WRITEBACK=1, live parity-bricks must never be mutated."""
    res = promote_calibration_to_ppc(
        "PPC-2025-Song-DK06",
        {"pb_ten_scale": 0.2683},
        case_ref="cases/test",
        verdict="PASS",
        sync_fts=False,
    )
    assert res["ok"] is False and res["status"] == "SKIPPED_PYTEST_ISOLATION"


def test_bs3_sav_extractor_stamps_real_git_sha(tmp_path: Path) -> None:
    """Generated embedded extraction scripts must expand geolab_git_sha & schema_version (no raw braces)."""
    from itasca_geolab.code.sav_extractor import build_wave_m1_in_memory_flush_script
    from itasca_geolab.code.coupled_sav_extractor import build_coupled_helper_script

    s1 = build_wave_m1_in_memory_flush_script(tmp_path / "m1")
    s2 = build_coupled_helper_script(tmp_path / "c1")
    for script in (s1, s2):
        assert '"schema_version": "1.0"' in script
        assert '"geolab_git_sha": "' in script
        assert "get_geolab_git_sha()" not in script
