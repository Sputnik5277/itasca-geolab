"""Integration & Red->Green Regression Tests for Theory-Simulation Parity Bricks in lu/main."""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from itasca_personal.bricks import (
    BrickRepository,
    collect_parity_brick_entries,
    compose_check,
    emit_skeleton,
    sync_parity_bricks_to_fts,
    validate_repository,
)
from itasca_personal.code.preflight_gate import WorkflowError, preflight
from itasca_personal.config import OWN_LIBRARY_ROOT
from itasca_personal.knowledge.fts_store import search_fts

PARITY_ROOT = OWN_LIBRARY_ROOT / "parity-bricks"


def test_parity_bricks_repo_validates_all_schemas_and_math_checks() -> None:
    assert PARITY_ROOT.exists(), f"Missing SSOT dir: {PARITY_ROOT}"
    res = validate_repository(PARITY_ROOT)
    assert res["status"] == "PASS", f"Errors: {res['errors']}"
    assert res["counts"]["theory_bricks"] >= 10
    assert res["counts"]["sim_bricks"] >= 12
    assert res["counts"]["paper_cards"] >= 4
    assert res["counts"]["compositions"] >= 4
    assert res["counts"]["analytical_numeric_checks_passed"] >= 16


def test_preflight_gate_blocks_dk04_and_energy_and_dkt_antipatterns_red_to_green() -> None:
    # Red 1: DK.04 free-water 0.09*v0
    bad_ft = (
        "; @bricks: SB-DRV-FREEZE-THAW-01\n"
        "fish define calc_dv\n"
        "  local dv = 0.09 * v0\n"
        "  local ex = math.exp(-0.268 * detaT)\n"
        "end\n"
    )
    with pytest.raises(WorkflowError, match="FT-EXP-01|FT_FORBID_FREE_WATER_009"):
        preflight(code=bad_ft, reserve_hops=False, filename="bad_ft.p3fis")

    # Red 2: Missing model energy mechanical on
    bad_energy = "; @bricks: SB-MON-ENERGY-01\nmodel solve cycles 100\n"
    with pytest.raises(WorkflowError, match="MISSING_ENERGY_SWITCH"):
        preflight(code=bad_energy, reserve_hops=False, filename="bad_energy.p3dat")

    # Red 3: Song 2025 uncalibrated Grade-C params block production
    bad_grade_c = "; @papers: PPC-2026-Ding-SpatiotempImbibition\n; @run_mode: production\nmodel solve cycles 100\n"
    with pytest.raises(WorkflowError, match="BLOCKED_GRADE_C"):
        preflight(code=bad_grade_c, reserve_hops=False, filename="bad_song.p3dat")

    # Green: Stage-B flexible membrane script (restores Stage-A .sav, pure timestep scale -> passes both REA-151 & ParityBrickGate)
    good_stage_b = (
        "; @composition: COMP-M2-DAMAGED-FLEX-TRIAXIAL\n"
        "; @run_mode: production\n"
        "; @bricks: SB-MON-ENERGY-01, SB-MON-FRAC-V3-01, SB-BC-FLEX-MEMBRANE-DKT-01, SB-PLT-WHEAT-PURPLE-01\n"
        "; @papers: PPC-2024-DK04-FreezeThaw, PPC-2025-Song-DK06\n"
        "program threads 8\n"
        "model restore 'stage_a_damaged.sav'\n"
        "model energy mechanical on\n"
        f"program call '{(OWN_LIBRARY_ROOT / 'templates' / 'template_fracture_zero_intrusion_v3.p3fis').as_posix()}'\n"
        "@track_init\n"
        "model mechanical timestep scale\n"
        "structure shell import from-geometry 'membrane_cyl' element-type dkt-cst\n"
        "structure shell property isotropic (1e7, 0.3) thick 0.001 density 1200\n"
        "structure shell apply -4e6 range group 'middle'\n"
        "wall servo force (0,0,-100) velocity-max 0.01 range id 2\n"
        "@post_fracture_sync\n"
    )
    preflight(code=good_stage_b, reserve_hops=False, filename="good_m2_stage_b.p3dat")


def test_compose_check_catches_timestep_state_machine_conflict() -> None:
    repo = BrickRepository(PARITY_ROOT)
    comp = copy.deepcopy(repo.compositions["COMP-M2-DAMAGED-FLEX-TRIAXIAL"][1])
    comp["phase_plan"][3]["timestep_mode"] = "automatic"
    res = compose_check(comp, repo)
    assert res["exit_code"] == 1
    assert any(v["code"] == "TIMESTEP_MODE_VIOLATION" for v in res["violations"])


def test_fts5_sync_and_chinese_english_recall_in_isolated_db(tmp_path: Path) -> None:
    db = tmp_path / "test_knowledge_fts.sqlite3"
    n = sync_parity_bricks_to_fts(db_path=db, parity_bricks_root=PARITY_ROOT)
    assert n >= 26
    assert len(collect_parity_brick_entries(PARITY_ROOT)) == n

    for query, kind, expected_id in [
        ("受约束", "theory_brick", "TB-THM-CONSTRAINED-FREEZE-01"),
        ("柔性膜", "sim_brick", "SB-BC-FLEX-MEMBRANE-DKT-01"),
        ("pb_ten_scale", "paper_card", "PPC-2025-Song-DK06"),
        ("控制区", "theory_brick", "TB-WCM-THESIS-ZONESHIFT-42"),
        ("WDPB", "sim_brick", "SB-CON-WDPB-FISH-01"),
        ("嵌入耦合", "sim_brick", "SB-BC-FLAC-PFC-EMBEDDED-PILLAR-01"),
    ]:
        hits = search_fts(query, kind=kind, limit=5, db_path=db)
        assert expected_id in [h["id"] for h in hits], f"Missed {expected_id} for query={query}, got={hits}"
