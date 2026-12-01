"""Universal Case-Adaptive Track A (Faithful Paper) vs Track B (Physics-Enhanced) Strategy Router (<=320L)."""
from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from .constitutive_router import select_pfc_constitutive_and_s3

_SANDSTONE_KW = re.compile(r"(?:sandstone|siliceous|quartz|砂岩|硅质)", re.I)
_COAL_KW = re.compile(r"(?:coal|cleat|煤|割理)", re.I)
_SEEPAGE_PILLAR_KW = re.compile(r"(?:seepage|pillar|fluid|hydro|darcy|water[\s_-]?resist|煤柱|渗流|隔水|流固)", re.I)
_FREEZE_KW = re.compile(r"(?:freeze|thaw|frost|冻融)", re.I)
_WATER_KW = re.compile(r"(?:water|sat|wet|immersion|imbibition|moisture|含水|饱水|浸水)", re.I)


def _gather_text(params: Mapping[str, Any], theory_spec: Mapping[str, Any], handoff: Mapping[str, Any]) -> str:
    parts: list[str] = []
    for src in (params, theory_spec, handoff):
        for k in (
            "rock_type", "lithology", "rock_name", "material", "specimen_type",
            "defect_type", "weak_plane_type", "study_preset", "title", "case_id",
        ):
            v = src.get(k)
            if isinstance(v, str) and v.strip():
                parts.append(v.strip())
    return " ".join(parts)


def route_case_strategy(
    *,
    engine: str,
    loading_mode: str,
    params: Mapping[str, Any] | None = None,
    theory_spec: Mapping[str, Any] | None = None,
    handoff: Mapping[str, Any] | None = None,
    explicit_s3_plugins: Sequence[str] = (),
    constitutive_model: str | None = None,
) -> dict[str, Any]:
    """Build universal Track A (faithful to paper) & Track B (physics-enhanced beyond paper) strategy plan."""
    eng = (engine or "pfc3d").strip().lower()
    mode = (loading_mode or "ucs").strip().lower()
    if mode == "brazilian":
        mode = "bts"
    p_map = dict(params or {})
    ts_map = dict(theory_spec or {})
    ho_map = dict(handoff or {})
    text = _gather_text(p_map, ts_map, ho_map)

    is_coal = bool(_COAL_KW.search(text))
    is_sandstone = bool(_SANDSTONE_KW.search(text)) or (not is_coal and "granite" not in text.lower())
    is_seepage = bool(_SEEPAGE_PILLAR_KW.search(text)) or mode in ("seepage", "pillar", "seepage_pillar")
    is_freeze = bool(_FREEZE_KW.search(text))
    has_water = bool(_WATER_KW.search(text)) or bool(p_map.get("water_states")) or float(p_map.get("water_damage_factor", 0.0) or 0.0) > 0

    base_route = select_pfc_constitutive_and_s3(
        engine=eng,
        loading_mode=mode,
        params=p_map,
        theory_spec=ts_map,
        handoff=ho_map,
        explicit_s3_plugins=explicit_s3_plugins,
        constitutive_model=constitutive_model,
        auto_route=True,
    )

    tb_ids: list[str] = ["TB-DMG-ENERGY-BUDGET-01"]
    sb_a: list[str] = ["SB-MON-ENERGY-01", "SB-MON-FRAC-V3-01", "SB-PLT-WHEAT-PURPLE-01"]
    sb_b: list[str] = ["SB-MON-ENERGY-01", "SB-MON-FRAC-V3-01", "SB-PLT-WHEAT-PURPLE-01"]
    reasons: list[str] = list(base_route.get("reasons") or [])

    if mode == "bts":
        tb_ids.append("TB-DMG-HONDROS-BTS-01")
    if has_water:
        tb_ids.append("TB-WCM-SAT-DAMAGE-01")
        sb_a.append("SB-CON-WDPB-FISH-01")
        sb_b.append("SB-CON-WDPB-FISH-01")
    if is_freeze:
        tb_ids.append("TB-THM-CONSTRAINED-FREEZE-01")
        sb_a.extend(["SB-GEN-TWOPHASE-SPEC-01", "SB-DRV-FREEZE-THAW-01"])
        sb_b.extend(["SB-GEN-TWOPHASE-SPEC-01", "SB-DRV-FREEZE-THAW-01"])

    matrix_a = str(base_route["matrix_model"])
    matrix_b = matrix_a
    s3_b = list(base_route.get("merged_s3_plugins") or [])

    loading_strips_b = {"enabled": False, "wall_count": 2, "platen_fric": 0.0, "lateral_servo": False}
    mesh_b = {"coarse_balls": 8600, "fine_balls": 29500, "coarse_r_min": 0.0014, "fine_r_min": 0.00095, "workflow": "coarse_calibrate_then_fine_verify"}
    water_b = {"alpha_e": 0.0, "emod_weakening_enabled": False}
    post_peak_a = {"checkpoint_ratio": 0.70, "continue_to_ratio": 0.70, "save_at_checkpoint": False}
    post_peak_b = {"checkpoint_ratio": 0.70, "continue_to_ratio": 0.30, "save_at_checkpoint": True}

    if eng.startswith("flac") or is_seepage:
        matrix_a = "mohr-coulomb" if not is_seepage else "strain-softening"
        matrix_b = "strain-softening"
        tb_ids.extend(["TB-WCM-VARSTIFF-HYDRO-COUPLE-01", "TB-XSC-PILLAR-EQUIV-WIDTH-01"])
        sb_a.append("SB-BC-FLAC3D-SS-FALLBACK-01")
        sb_b.extend(["SB-BC-FLAC3D-SS-FALLBACK-01", "SB-DRV-HYDRO-WEAKEN-COUPLE-01"])
        if "pillar" in text.lower() or "coupled" in text.lower():
            sb_b.append("SB-BC-FLAC-PFC-EMBEDDED-PILLAR-01")
        reasons.append("seepage_or_flac_pillar->strain-softening+hydro_weakening")
    elif mode in ("triaxial", "true_triaxial"):
        if not is_coal and not constitutive_model and not p_map.get("constitutive_model"):
            matrix_a = "linearpbond"
        tb_ids.append("TB-BND-FLEX-CONFINEMENT-01")
        sb_a.append("SB-BC-FLEX-MEMBRANE-DKT-01")
        sb_b.append("SB-BC-FLEX-MEMBRANE-DKT-01")
        if is_coal:
            matrix_b = "flatjoint"
            tb_ids.append("TB-ANI-CLEAT-WEAKPLANE-01")
            sb_b.extend(["SB-GEN-CLEAT-DFN-01", "SB-CON-SMOOTHJOINT-01"])
        reasons.append("triaxial->SB-BC-FLEX-MEMBRANE-DKT-01_flexible_membrane")
    elif is_coal:
        matrix_a = "flatjoint"
        matrix_b = "flatjoint"
        tb_ids.append("TB-ANI-CLEAT-WEAKPLANE-01")
        sb_a.extend(["SB-GEN-CLEAT-DFN-01", "SB-CON-SMOOTHJOINT-01"])
        sb_b.extend(["SB-GEN-CLEAT-DFN-01", "SB-CON-SMOOTHJOINT-01"])
        if mode == "bts":
            loading_strips_b = {"enabled": True, "wall_count": 4, "platen_fric": 0.15, "lateral_servo": True}
        if has_water:
            water_b = {"alpha_e": 0.25, "emod_weakening_enabled": True}
        reasons.append("coal_cleat->FlatJoint(N_al=3)+SB-GEN-CLEAT-DFN-01+SB-CON-SMOOTHJOINT-01")
    elif mode == "bts" and is_sandstone:
        if not constitutive_model and not p_map.get("constitutive_model"):
            matrix_a = "linearpbond"
        sb_a.append("SB-GEN-TWOPHASE-SPEC-01")
        sb_b.append("SB-GEN-TWOPHASE-SPEC-01")
        loading_strips_b = {"enabled": True, "wall_count": 4, "platen_fric": 0.15, "lateral_servo": True}
        water_b = {"alpha_e": float(p_map.get("alpha_e", 0.22) or 0.22), "emod_weakening_enabled": True}
        reasons.append("sandstone_bts->TrackA_linearpbond_vs_TrackB_4wall_strips+coarse_8.6k_to_fine_29.5k+alpha_e+0.70_save_continue_0.30")
    else:
        if has_water:
            water_b = {"alpha_e": float(p_map.get("alpha_e", 0.20) or 0.20), "emod_weakening_enabled": True}
            sb_b.append("SB-GEN-TWOPHASE-SPEC-01")

    def _uniq(seq: list[str]) -> list[str]:
        out: list[str] = []
        for x in seq:
            if x not in out:
                out.append(x)
        return out

    selected_track = str(p_map.get("strategy_track") or "track_a").strip().lower()
    if selected_track not in ("track_a", "track_b"):
        selected_track = "track_a"

    return {
        "schema_version": "case_strategy_plan.v1",
        "engine": eng,
        "loading_mode": mode,
        "selected_track": selected_track,
        "lithology_profile": {
            "raw_text": text,
            "is_coal": is_coal,
            "is_sandstone": is_sandstone,
            "is_seepage_pillar": is_seepage,
            "has_water": has_water,
        },
        "theory_bricks": _uniq(tb_ids),
        "track_a": {
            "mode": "faithful_paper",
            "matrix_model": matrix_a,
            "fj_nal": 3 if matrix_a == "flatjoint" else None,
            "sim_bricks": _uniq(sb_a),
            "s3_plugins": list(base_route.get("merged_s3_plugins") or []),
            "loading_strips": {"enabled": False, "wall_count": 2, "platen_fric": 0.0, "lateral_servo": False},
            "post_peak": post_peak_a,
            "water_weakening": {"alpha_e": 0.0, "emod_weakening_enabled": False},
        },
        "track_b": {
            "mode": "physics_enhanced",
            "matrix_model": matrix_b,
            "fj_nal": 3 if matrix_b == "flatjoint" else None,
            "sim_bricks": _uniq(sb_b),
            "s3_plugins": _uniq(s3_b),
            "loading_strips": loading_strips_b,
            "mesh_schedule": mesh_b,
            "post_peak": post_peak_b,
            "water_weakening": water_b,
            "aliases": {"triaxial_membrane": "SB-BC-TRIAX-MEMBRANE-DKT-01 -> SB-BC-FLEX-MEMBRANE-DKT-01"},
        },
        "reasons": reasons,
    }
