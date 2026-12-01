"""Automatic PFC3D constitutive matrix (Flat-Joint vs LinearPBond) and Smooth-Joint S3 routing."""
from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

_BRITTLE_MATRIX_KW = re.compile(
    r"(?:flat[\s_-]?joint|\bfjm\b|\bcoal\b|granite|brittle|煤|花岗岩|脆性|高脆)",
    re.IGNORECASE,
)
_COAL_CLEAT_KW = re.compile(r"(?:\bcoal\b|\bcleat\b|煤|割理)", re.IGNORECASE)
_BEDDING_KW = re.compile(r"(?:\bbedding\b|\bshale\b|\blayered\b|\bdip\b|层理|页岩|倾角)", re.IGNORECASE)
_FLAW_KW = re.compile(r"(?:\bflaw\b|pre[\s_-]?existing\s*(?:crack|flaw)|\bjoint\b|裂隙|节理|预制)", re.IGNORECASE)
_INTACT_KW = re.compile(r"(?:\bintact\b|\bhomogeneous\b|完整|均质)", re.IGNORECASE)

_META_KEYS = (
    "rock_type", "lithology", "rock_name", "weak_plane_type",
    "defect_type", "material", "constitutive_hint", "specimen_type",
)


def _extract_float(sources: Sequence[Mapping[str, Any]], keys: tuple[str, ...]) -> float | None:
    for src in sources:
        for k in keys:
            v = src.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and float(v) > 0:
                return float(v)
    return None


def _collect_meta_text(sources: Sequence[Mapping[str, Any]]) -> str:
    parts: list[str] = []
    for src in sources:
        for k in _META_KEYS:
            v = src.get(k)
            if isinstance(v, str) and v.strip():
                parts.append(v.strip())
    return " ".join(parts)


def select_pfc_constitutive_and_s3(
    *,
    engine: str,
    loading_mode: str,
    params: Mapping[str, Any] | None = None,
    theory_spec: Mapping[str, Any] | None = None,
    handoff: Mapping[str, Any] | None = None,
    explicit_s3_plugins: Sequence[str] = (),
    constitutive_model: str | None = None,
    auto_route: bool = True,
) -> dict[str, Any]:
    """Select PFC3D matrix constitutive model (Flat-Joint N_al=3 vs LinearPBond) & Smooth-Joint S3 plugins."""
    eng = (engine or "").strip().lower()
    explicit_list = [str(p).strip() for p in explicit_s3_plugins if str(p).strip()]
    if not eng.startswith("pfc") or not auto_route:
        chosen = (constitutive_model or ("linearpbond" if eng.startswith("pfc") else "mohr")).strip().lower()
        return {
            "matrix_model": chosen,
            "fj_nal": 3 if chosen == "flatjoint" else None,
            "auto_s3_plugins": [],
            "merged_s3_plugins": explicit_list,
            "ucs_bts_ratio": None,
            "reasons": ["auto_route_disabled_or_non_pfc"],
        }

    p_map = dict(params or {})
    ts_map = dict(theory_spec or {})
    ho_map = dict(handoff or {})
    sources: tuple[Mapping[str, Any], ...] = (p_map, ts_map, ho_map)
    meta_text = _collect_meta_text(sources)

    ucs_val = _extract_float(sources, ("ucs_mpa", "sigma_c_mpa", "ucs"))
    bts_val = _extract_float(sources, ("bts_mpa", "sigma_t_mpa", "bts", "target_sigma_t_mpa"))
    ratio = _extract_float(sources, ("ucs_bts_ratio",))
    if ratio is None and ucs_val is not None and bts_val is not None and bts_val > 0:
        ratio = round(ucs_val / bts_val, 4)

    fast_smoke = bool(p_map.get("fast_smoke") or str(p_map.get("track") or "").lower() == "fast_smoke")
    reasons: list[str] = []

    if constitutive_model:
        matrix_model = str(constitutive_model).strip().lower()
        reasons.append(f"explicit_constitutive_model={matrix_model}")
    elif p_map.get("constitutive_model"):
        matrix_model = str(p_map["constitutive_model"]).strip().lower()
        reasons.append(f"params_constitutive_model={matrix_model}")
    elif fast_smoke:
        matrix_model = "linearpbond"
        reasons.append("fast_smoke_track->linearpbond")
    elif ratio is not None and ratio > 7.0:
        matrix_model = "flatjoint"
        reasons.append(f"ucs_bts_ratio={ratio}>7.0->flatjoint(N_al=3)")
    elif ratio is not None and ratio <= 6.0 and not _BRITTLE_MATRIX_KW.search(meta_text):
        matrix_model = "linearpbond"
        reasons.append(f"ucs_bts_ratio={ratio}<=6.0->linearpbond")
    elif _BRITTLE_MATRIX_KW.search(meta_text):
        matrix_model = "flatjoint"
        reasons.append(f"brittle_or_coal_keyword->flatjoint(N_al=3)")
    else:
        matrix_model = "linearpbond"
        reasons.append("default_matrix->linearpbond")

    auto_s3: list[str] = []
    if _COAL_CLEAT_KW.search(meta_text):
        auto_s3.append("plugin_coal_cleat_dfn")
        reasons.append("weak_plane:coal/cleat->plugin_coal_cleat_dfn")
    elif _BEDDING_KW.search(meta_text):
        # coal_cleat already defines bedding_dfn; skip plugin_bedding_dip when coal_cleat is active
        if "plugin_coal_cleat_dfn" not in explicit_list:
            auto_s3.append("plugin_bedding_dip")
            reasons.append("weak_plane:bedding/shale/dip->plugin_bedding_dip")

    if _FLAW_KW.search(meta_text):
        auto_s3.append("plugin_prefab_flaw")
        reasons.append("weak_plane:flaw/joint->plugin_prefab_flaw")

    if not auto_s3 and _INTACT_KW.search(meta_text):
        reasons.append("homogeneous_intact_rock->no_smoothjoint_plugin")

    merged: list[str] = []
    for pid in [*explicit_list, *auto_s3]:
        if pid not in merged:
            merged.append(pid)
    if "plugin_coal_cleat_dfn" in merged and "plugin_bedding_dip" in merged:
        # Guard against bedding_dfn collision if auto-injected alongside explicit coal cleat
        if "plugin_bedding_dip" not in explicit_list:
            merged.remove("plugin_bedding_dip")

    return {
        "matrix_model": matrix_model,
        "fj_nal": int(p_map.get("fj_nal", 3)) if matrix_model == "flatjoint" else None,
        "auto_s3_plugins": auto_s3,
        "merged_s3_plugins": merged,
        "ucs_bts_ratio": ratio,
        "reasons": reasons,
    }
