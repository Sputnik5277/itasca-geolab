"""Red->Green property tests for Universal Track A/B Case Strategy Router & Backbone (Track B)."""
from __future__ import annotations

import pytest


@pytest.mark.parametrize(
    "engine,loading_mode,lithology,expected_sb,expected_matrix",
    [
        ("pfc3d", "bts", "siliceous sandstone", "SB-GEN-TWOPHASE-SPEC-01", "linearpbond"),
        ("pfc3d", "bts", "anisotropic coal with cleats", "SB-GEN-CLEAT-DFN-01", "flatjoint"),
        ("pfc3d", "triaxial", "sandstone triaxial", "SB-BC-FLEX-MEMBRANE-DKT-01", "linearpbond"),
        ("flac3d", "ucs", "seepage water-weakened coal pillar", "SB-BC-FLAC3D-SS-FALLBACK-01", "strain-softening"),
    ],
)
def test_case_strategy_router_universal_track_a_and_track_b(
    engine: str, loading_mode: str, lithology: str, expected_sb: str, expected_matrix: str
):
    from itasca_geolab.code.case_strategy_router import route_case_strategy

    res = route_case_strategy(
        engine=engine,
        loading_mode=loading_mode,
        params={"rock_type": lithology, "ucs_mpa": 65.0, "bts_mpa": 6.8 if "coal" not in lithology else 3.2},
    )
    assert res["schema_version"] == "case_strategy_plan.v1"
    assert "track_a" in res and "track_b" in res
    assert res["track_a"]["mode"] == "faithful_paper"
    assert res["track_b"]["mode"] == "physics_enhanced"
    assert expected_sb in (res["track_b"]["sim_bricks"] + res["track_a"]["sim_bricks"])
    assert res["track_b"]["matrix_model"] == expected_matrix or res["track_a"]["matrix_model"] == expected_matrix


def test_sandstone_bts_track_b_includes_pads_multigrid_alpha_e_and_070_to_030_checkpoint():
    from itasca_geolab.code.case_strategy_router import route_case_strategy

    res = route_case_strategy(
        engine="pfc3d",
        loading_mode="bts",
        params={"rock_type": "siliceous sandstone", "water_states": ["Dry", "Natural", "Saturated"]},
    )
    tb = res["track_b"]
    assert tb["loading_strips"]["enabled"] is True
    assert tb["mesh_schedule"]["coarse_balls"] <= 10000
    assert tb["mesh_schedule"]["fine_balls"] >= 29000
    assert tb["post_peak"]["checkpoint_ratio"] == pytest.approx(0.70)
    assert tb["post_peak"]["continue_to_ratio"] == pytest.approx(0.30)
    assert tb["water_weakening"]["alpha_e"] > 0.0


def test_slot_compiler_emits_two_stage_070_checkpoint_and_030_residual_passing_rea151():
    from itasca_geolab.code.slot_compiler import compile_five_slot_script

    res = compile_five_slot_script(
        engine="pfc3d",
        loading_mode="bts",
        params={
            "rock_type": "sandstone",
            "strategy_track": "track_b",
            "post_peak_checkpoint_ratio": 0.70,
            "post_peak_residual_ratio": 0.30,
            "alpha_e": 0.20,
            "water_damage_factor": 0.25,
            "use_loading_strips": True,
        },
        case_id="TEST_BTS_TRACK_B",
    )
    assert res["ok"] is True
    assert res["assembly_manifest"]["gate_verification"]["passed"] is True
    assert res["assembly_manifest"].get("strategy_plan", {}).get("selected_track") == "track_b"
    txt = res["script_text"]
    assert "0.70" in txt or "0.7" in txt
    assert "0.30" in txt or "0.3" in txt
    assert "model save" in txt.lower()
