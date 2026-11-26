"""Canonical dual-end static rule catalog mapping itasca-geolab rea151_linter <-> Mac inspect_simulation_script (#1-#61)."""
from __future__ import annotations

from typing import Any

# Canonical catalog: every rule emitted by rea151_linter.py with its Mac inspect_simulation_script alias (if any).
RULE_CATALOG: tuple[dict[str, Any], ...] = (
    {"rule": "REA_FLAC_ZONEARRAY_WORK_ELASTIC_SHEAR", "mac_alias": "REA_FLAC_ZONEARRAY_WORK_ELASTIC_SHEAR", "severity": "CRITICAL", "category": "rea151"},
    {"rule": "REA_FLAC_ZONEARRAY_WORK_PLASTIC_SHEAR", "mac_alias": "REA_FLAC_ZONEARRAY_WORK_PLASTIC_SHEAR", "severity": "CRITICAL", "category": "rea151"},
    {"rule": "REA_PFC3D_ARRAY_ROTATION_GHOST", "mac_alias": "REA_PFC3D_ARRAY_ROTATION_GHOST", "severity": "CRITICAL", "category": "rea151"},
    {"rule": "REA_PFC3D_CFDARRAY_GROUP_GHOST", "mac_alias": "REA_PFC3D_CFDARRAY_GROUP_GHOST", "severity": "CRITICAL", "category": "rea151"},
    {"rule": "REA_PFC_BONDBREAK_SLOT_UNSAFE", "mac_alias": "REA_PFC_BONDBREAK_SLOT_UNSAFE", "severity": "CRITICAL", "category": "rea151"},
    {"rule": "REA_3DEC_SUBCONTACTARRAY_STATE_GHOST", "mac_alias": "REA_3DEC_SUBCONTACTARRAY_STATE_GHOST", "severity": "CRITICAL", "category": "rea151"},
    {"rule": "REA_UDEC_PYTHON_MODULE_CRASH", "mac_alias": "REA_UDEC_PYTHON_MODULE_CRASH", "severity": "CRITICAL", "category": "rea151"},
    {"rule": "REA_UDEC_HEADLESS_PLOT", "mac_alias": "REA_UDEC_HEADLESS_PLOT", "severity": "CRITICAL", "category": "rea151"},
    {"rule": "V9_BIOT_MODULUS_DEPRECATED", "mac_alias": "V9_BIOT_MODULUS_DEPRECATED", "severity": "CRITICAL", "category": "v9_migration"},
    {"rule": "V9_SLAVE_DEPRECATED", "mac_alias": "V9_SLAVE_DEPRECATED", "severity": "CRITICAL", "category": "v9_migration"},
    {"rule": "V9_PYTHON_TIME_CLOCK", "mac_alias": "V9_PYTHON_TIME_CLOCK", "severity": "CRITICAL", "category": "v9_migration"},
    {"rule": "V9_FLAC3D_MISSING_LARGE_STRAIN", "mac_alias": "V9_FLAC3D_MISSING_LARGE_STRAIN", "severity": "CRITICAL", "category": "v9_migration"},
    {"rule": "PERF_HISTORY_INTERVAL_ONE", "mac_alias": "PERF_HISTORY_INTERVAL_ONE", "severity": "WARNING", "category": "performance"},
    {"rule": "PERF_PYTHON_LOOP_OBJECT_LIST", "mac_alias": "PERF_PYTHON_LOOP_OBJECT_LIST", "severity": "WARNING", "category": "performance"},
    {"rule": "PERF_MISSING_PROGRAM_THREADS", "mac_alias": "PERF_MISSING_PROGRAM_THREADS", "severity": "WARNING", "category": "performance"},
    {"rule": "PERF_HALT_BALL_LOOP_EXTRA", "mac_alias": "PERF_HALT_BALL_LOOP_EXTRA", "severity": "CRITICAL", "category": "performance"},
    {"rule": "PERF_INNER_LOOP_MODEL_CLEAN", "mac_alias": "PERF_INNER_LOOP_MODEL_CLEAN", "severity": "CRITICAL", "category": "performance"},
    {"rule": "PFC9_HEAVY_LOW_THREADS", "mac_alias": "PERF_HEAVY_LOW_THREADS", "severity": "CRITICAL", "category": "batch4b"},
    {"rule": "PFC9_PROGRAM_CALL_PY_FOLLOWED_BY_CMD", "mac_alias": "PFC9_PROGRAM_CALL_PY_NEXT_LINE", "severity": "CRITICAL", "category": "batch4b"},
    {"rule": "PFC9_DUPLICATE_WALL_ID", "mac_alias": "PFC9_DUPLICATE_WALL_ID", "severity": "CRITICAL", "category": "batch4b"},
    {"rule": "PFC9_INLINE_GEN_NO_BASE_SAV", "mac_alias": "PFC9_INLINE_GEN_NO_BASE_SAV", "severity": "CRITICAL", "category": "batch4b"},
    {"rule": "PFC9_MULTI_SAV_RESTORE_LOOP", "mac_alias": "PFC9_MULTI_SAV_RESTORE_LOOP", "severity": "CRITICAL", "category": "batch4b"},
    {"rule": "PFC9_PLOT_ACTIVE_TRUE", "mac_alias": "PFC9_PLOT_ACTIVE_TRUE", "severity": "CRITICAL", "category": "pfc9_syntax"},
    {"rule": "PFC9_BALL_NONE_GROUP_COLOR_HINT", "mac_alias": "PFC9_GROUP_COLOR_NONE_VS_DEFAULT", "severity": "WARNING", "category": "batch4b"},
    {"rule": "PLOT_TAB_TOO_FEW_POINTS", "mac_alias": "PLOT_TAB_TOO_FEW_POINTS", "severity": "CRITICAL", "category": "visual"},
    {"rule": "PFC9_WALL_SERVO_NO_VMAX", "mac_alias": "PFC9_WALL_SERVO_NO_VMAX", "severity": "CRITICAL", "category": "batch4b"},
    {"rule": "PFC9_SHELL_TIMESTEP_AUTO", "mac_alias": "PFC9_DKT_CST_TIMESTEP_AUTO", "severity": "CRITICAL", "category": "batch4b"},
    {"rule": "PFC9_SOLVE_AND_FORCE_FULL_CYCLES", "mac_alias": "PFC9_SOLVE_AND_FORCE_FULL_CYCLES", "severity": "CRITICAL", "category": "batch4b"},
    {"rule": "PFC9_CHART_HISTORY_MISSING_TITLE", "mac_alias": "PFC9_CHART_HISTORY_MISSING_TITLE_ACTIVE", "severity": "CRITICAL", "category": "batch4b"},
    {"rule": "PFC9_FISH_MATH_MOD", "mac_alias": "PFC9_FISH_MATH_MOD", "severity": "CRITICAL", "category": "pfc9_syntax"},
    {"rule": "PFC9_FISH_CONTACTMAP_LIST_SIZE", "mac_alias": "PFC9_FISH_CONTACTMAP_LIST_SIZE", "severity": "CRITICAL", "category": "pfc9_syntax"},
    {"rule": "PFC9_PB_BOND_SYNTAX", "mac_alias": "PFC9_PB_BOND_SYNTAX", "severity": "CRITICAL", "category": "pfc9_syntax"},
    {"rule": "PFC9_CALLBACK_NEG1", "mac_alias": "PFC9_CALLBACK_NEG1", "severity": "CRITICAL", "category": "pfc9_syntax"},
    {"rule": "C34_CALLBACK_MISUSE", "mac_alias": "C34_CALLBACK_MISUSE", "severity": "CRITICAL", "category": "physics_safety"},
    {"rule": "SIGN_CONVENTION_OMISSION", "mac_alias": "SIGN_CONVENTION_OMISSION", "severity": "WARNING", "category": "physics_safety"},
    {"rule": "PFC9_MISSING_ENERGY_MECHANICAL_ON", "mac_alias": "PFC9_MISSING_ENERGY_MECHANICAL_ON", "severity": "CRITICAL", "category": "batch4b"},
    {"rule": "PFC9_LOADHALT_SINGLE_THRESHOLD", "mac_alias": "PFC9_LOADHALT_SINGLE_THRESHOLD", "severity": "WARNING", "category": "batch4b"},
    {"rule": "PYSIDE_GUI_CRASH", "mac_alias": "PYSIDE_GUI_CRASH", "severity": "CRITICAL", "category": "gui_safety"},
    {"rule": "SOLVE_WITHOUT_HALT", "mac_alias": "SOLVE_WITHOUT_HALT", "severity": "WARNING", "category": "physics_safety"},
    {"rule": "TABLE_CHUNKING_PERF", "mac_alias": "TABLE_CHUNKING_PERF", "severity": "WARNING", "category": "performance"},
    {"rule": "V9_PIP_INSTALL_ITASCA", "mac_alias": "V9_PIP_INSTALL_ITASCA", "severity": "WARNING", "category": "v9_migration"},
    {"rule": "AE_FAKE_RANDOM_DATA", "mac_alias": "AE_FAKE_RANDOM_DATA", "severity": "CRITICAL", "category": "physics_safety"},
    {"rule": "PFC9_EMBEDDED_PY_MODEL_RESET", "mac_alias": "PFC9_EMBEDDED_PY_MODEL_RESET", "severity": "CRITICAL", "category": "pfc9_syntax"},
    {"rule": "PFC9_BARE_PYTHON_RESET_STATE", "mac_alias": "PFC9_BARE_PYTHON_RESET_STATE", "severity": "CRITICAL", "category": "v9_migration"},
    {"rule": "PFC9_INVALID_PLOT_KEYWORD", "mac_alias": "PFC9_INVALID_PLOT_KEYWORD", "severity": "CRITICAL", "category": "pfc9_syntax"},
    {"rule": "FLAC3D_REFLECT_WITHOUT_MERGE", "mac_alias": "FLAC3D_REFLECT_WITHOUT_MERGE", "severity": "CRITICAL", "category": "physics_safety"},
    {"rule": "FLAC3D_RANGE_COMPOUND_NOT", "mac_alias": "FLAC3D_RANGE_COMPOUND_NOT", "severity": "WARNING", "category": "physics_safety"},
    {"rule": "PFC9_PROGRAM_CALL_LF_SWALLOW", "mac_alias": "PFC9_PROGRAM_CALL_LF_SWALLOW", "severity": "WARNING", "category": "pfc9_syntax"},
    {"rule": "PFC9_PREPROCESS_MISSING_ORPHAN_CLEAN", "mac_alias": "PFC9_PREPROCESS_MISSING_ORPHAN_CLEAN", "severity": "WARNING", "category": "physics_safety"},
    {"rule": "PFC9_MISSING_DETERMINISTIC_ON", "mac_alias": "PFC9_MISSING_DETERMINISTIC_ON", "severity": "WARNING", "category": "physics_safety"},
    {"rule": "PERF_EK_EEB_NEAR_ZERO_DENOM", "mac_alias": "PERF_EK_EEB_NEAR_ZERO_DENOM", "severity": "WARNING", "category": "physics_safety"},
    {"rule": "PFC9_WALL_DELETE_NO_WALLS", "mac_alias": "PFC9_WALL_DELETE_NO_WALLS", "severity": "CRITICAL", "category": "pfc9_syntax"},
    {"rule": "PFC9_RANGE_BARE_AXIS", "mac_alias": "PFC9_RANGE_BARE_AXIS", "severity": "CRITICAL", "category": "pfc9_syntax"},
    {"rule": "PFC9_MISSING_MODEL_RANDOM", "mac_alias": "PFC9_MISSING_MODEL_RANDOM", "severity": "WARNING", "category": "physics_safety"},
    {"rule": "PFC9_PLOT_VIEW_ORTHOGRAPHIC_EXTRA", "mac_alias": "PFC9_PLOT_VIEW_ORTHOGRAPHIC_EXTRA", "severity": "CRITICAL", "category": "pfc9_syntax"},
    {"rule": "PFC9_RESTORE_CHART_HISTORY_EMPTY", "mac_alias": "PFC9_RESTORE_CHART_HISTORY_EMPTY", "severity": "WARNING", "category": "visual"},
    {"rule": "PFC9_FREEZE_THAW_LIN_MODE_ONE", "mac_alias": "PFC9_FREEZE_THAW_LIN_MODE_ONE", "severity": "WARNING", "category": "physics_safety"},
    {"rule": "FLAC3D_CYLINDER_LEFTHANDED", "mac_alias": "FLAC3D_CYLINDER_LEFTHANDED", "severity": "CRITICAL", "category": "flac3d"},
    {"rule": "FLAC3D_ZONE_STATE_BITMASK_SWAP", "mac_alias": "FLAC3D_ZONE_STATE_BITMASK_SWAP", "severity": "CRITICAL", "category": "flac3d"},
    {"rule": "FLAC3D_ZONEARRAY_GHOST_API", "mac_alias": "FLAC3D_ZONEARRAY_GHOST_API", "severity": "CRITICAL", "category": "flac3d"},
    {"rule": "ITASCA_PYTHON_EXEC_SEMICOLON", "mac_alias": "ITASCA_PYTHON_EXEC_SEMICOLON", "severity": "CRITICAL", "category": "cli_syntax"},
    {"rule": "FLAC3D_PYTHON_RESET_STATE_SCOPE", "mac_alias": "FLAC3D_PYTHON_RESET_STATE_SCOPE", "severity": "CRITICAL", "category": "flac3d"},
    {"rule": "FLAC3D_ENERGY_WITHOUT_ACTIVE", "mac_alias": "FLAC3D_ENERGY_WITHOUT_ACTIVE", "severity": "CRITICAL", "category": "flac3d"},
)


def export_rule_catalog() -> dict[str, Any]:
    """Return structured rule catalog and bidirectional alias maps for dual-end parity checks."""
    lu_to_mac = {r["rule"]: r["mac_alias"] for r in RULE_CATALOG if r["mac_alias"]}
    mac_to_lu = {r["mac_alias"]: r["rule"] for r in RULE_CATALOG if r["mac_alias"]}
    return {
        "schema_version": "1.0",
        "rule_count": len(RULE_CATALOG),
        "rules": list(RULE_CATALOG),
        "lu_to_mac_aliases": lu_to_mac,
        "mac_to_lu_aliases": mac_to_lu,
    }
