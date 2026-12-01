"""Exhaustive 83/83 behavioral positive + negative property matrix for RULE_CATALOG.

Every single one of the 83 rules in RULE_CATALOG is paired with a real minimal
violating snippet and verified empirically via find_rea151_violations().
"""
from __future__ import annotations

import pytest

from itasca_geolab.code.rea151_linter import find_rea151_violations
from itasca_geolab.code.rule_catalog import RULE_CATALOG

# (rule_id, filename, bad_script, test_comment_masking)
ALL_83_CASES: list[tuple[str, str, str, bool]] = [
    ("REA_FLAC_ZONEARRAY_WORK_ELASTIC_SHEAR", "a.f3fis", "x = zonearray.work_elastic_shear(z)\n", True),
    ("REA_FLAC_ZONEARRAY_WORK_PLASTIC_SHEAR", "a.f3fis", "x = zonearray.work_plastic_shear(z)\n", True),
    ("REA_PFC3D_ARRAY_ROTATION_GHOST", "a.p3fis", "x = ballarray.rotation(b)\n", True),
    ("REA_PFC3D_CFDARRAY_GROUP_GHOST", "a.p3fis", "x = cfdarray.in_group(c, 'g')\n", True),
    ("REA_PFC_BONDBREAK_SLOT_UNSAFE", "a.p3dat", "contact cmat default model linearpbond\ncontact cmat default model linearcbond\nbond_break\n[x = entries(4)]\n", True),
    ("REA_3DEC_SUBCONTACTARRAY_STATE_GHOST", "a.3dfis", "x = subcontactarray.state(s)\n", True),
    ("REA_UDEC_PYTHON_MODULE_CRASH", "a.uddat", "program load module 'python'\n", True),
    ("REA_UDEC_HEADLESS_PLOT", "udec_run.udat", "block create brick 0 1 0 1\nplot create 'v'\n", True),
    ("V9_BIOT_MODULUS_DEPRECATED", "a.f3dat", "zone gridpoint initialize biot-modulus 1e9\n", True),
    ("V9_SLAVE_DEPRECATED", "a.f3dat", "model mechanical slave on\n", True),
    ("V9_PYTHON_TIME_CLOCK", "a.py", "t = time.clock()\n", False),
    ("V9_FLAC3D_MISSING_LARGE_STRAIN", "a.f3dat", "model new\nzone create brick size 2 2 2\nmodel solve\n", False),
    ("PERF_HISTORY_INTERVAL_ONE", "a.p3dat", "history interval 1\nmodel solve\n", True),
    ("PERF_PYTHON_LOOP_OBJECT_LIST", "a.py", "for b in it.ball.list():\n    pass\n", False),
    ("PERF_MISSING_PROGRAM_THREADS", "a.p3dat", "model new\nmodel solve\n", False),
    ("PERF_HALT_BALL_LOOP_EXTRA", "a.p3dat", "fish define my_halt\n  loop foreach local b ball.list\n    ball.extra(b, 1) = 0\n  endloop\nend\nmodel solve fish-halt @my_halt\n", True),
    ("PERF_INNER_LOOP_MODEL_CLEAN", "a.p3dat", "fish define f\n  loop local ii (1, 5)\n    loop local jj (1, 5)\n      command\n        model clean\n      endcommand\n    endloop\n  endloop\nend\n", True),
    ("PFC9_HEAVY_LOW_THREADS", "a.p3dat", "program threads 2\nball distribute number 20000\nmodel solve cycles 25000\n", True),
    ("PFC9_PROGRAM_CALL_PY_FOLLOWED_BY_CMD", "a.p3dat", "program call 'prep.py'\nmodel solve\n", True),
    ("PFC9_DUPLICATE_WALL_ID", "a.p3dat", "wall generate id 1 plane\nwall generate id 1 plane\n", True),
    ("PFC9_INLINE_GEN_NO_BASE_SAV", "a.p3dat", "ball distribute porosity 0.3\nmodel solve cycles 25000\n", False),
    ("PFC9_MULTI_SAV_RESTORE_LOOP", "a.p3dat", "model restore 'a.sav'\nmodel restore 'b.sav'\nmodel restore 'c.sav'\n", True),
    ("PFC9_PLOT_ACTIVE_TRUE", "a.p3dat", "plot 'v' item create ball active true\n", True),
    ("PFC9_BALL_NONE_GROUP_COLOR_HINT", "a.p3dat", "plot 'v' item create ball text-attribute 'group' label 'Default'\n", False),
    ("PLOT_TAB_TOO_FEW_POINTS", "a.py", "write_itasca_tab('t.tab', [(0.0, 0.0)])\n", False),
    ("PFC9_WALL_SERVO_NO_VMAX", "a.p3dat", "wall servo force 0 0 -1e4 activate true\n", True),
    ("PFC9_SHELL_TIMESTEP_AUTO", "a.f3dat", "structure shell create by-face\nstructure shell cmodel assign elastic-dkt\nmodel mechanical timestep automatic\n", False),
    ("PFC9_SOLVE_AND_FORCE_FULL_CYCLES", "a.p3dat", "model solve ratio-average 1e-5 and cycles 5000\n", False),
    ("PFC9_CHART_HISTORY_MISSING_TITLE", "a.p3dat", "plot 'v' item create chart-history history 'h1'\n", True),
    ("PFC9_FISH_MATH_MOD", "a.p3dat", "[x = math.mod(10, 3)]\n", True),
    ("PFC9_FISH_CONTACTMAP_LIST_SIZE", "a.p3dat", "[n = list.size(ball.contactmap(b))]\n", True),
    ("PFC9_PB_BOND_SYNTAX", "a.p3dat", "contact method pb_bond\n", True),
    ("PFC9_CALLBACK_NEG1", "a.p3dat", "fish callback add @cb -1\n", True),
    ("C34_CALLBACK_MISUSE", "a.p3dat", "[x = entries(3)]\n", True),
    ("SIGN_CONVENTION_OMISSION", "a.p3dat", "plot 'v' export bitmap\n[sig_ax = wall.force.contact.z(w)]\n", False),
    ("PFC9_MISSING_ENERGY_MECHANICAL_ON", "a.p3dat", "[e = mech.energy('energy-kinetic')]\n", True),
    ("PFC9_LOADHALT_SINGLE_THRESHOLD", "a.p3dat", "fish define load_halt\n  if stress < 0.7 * peak\n    load_halt = 1\n  endif\nend\nmodel solve fish-halt @load_halt\n", False),
    ("PYSIDE_GUI_CRASH", "a.py", "onShowPlot()\nw.show()\n", False),
    ("SOLVE_WITHOUT_HALT", "a.p3dat", "model solve\n", True),
    ("TABLE_CHUNKING_PERF", "a.p3dat", "loop local i (1, 10)\n  command\n    table 't' add @i @i\n  endcommand\nendloop\n", False),
    ("V9_PIP_INSTALL_ITASCA", "a.py", "pip install itasca\n", False),
    ("AE_FAKE_RANDOM_DATA", "a.py", "import random\nkind = 'ae_events'\nx = random.uniform(-1, 1)\n", False),
    ("PFC9_EMBEDDED_PY_MODEL_RESET", "a.py", "import itasca as it\nit.command('model new')\n", False),
    ("PFC9_INVALID_PLOT_KEYWORD", "a.p3dat", "plot 'v' view projection orthographic\n", True),
    ("PFC9_PLOT_CHAINED_SUBCOMMANDS", "a.p3dat", "plot 'v' outline active off title 'x'\n", True),
    ("PFC9_PLOT_LEGEND_SIZE_RANGE", "a.p3dat", "plot 'v' legend size 22,40\n", True),
    ("FLAC3D_REFLECT_WITHOUT_MERGE", "a.f3dat", "zone reflect dip 90 dd 0 origin 0 0 0\nmodel solve\n", True),
    ("FLAC3D_RANGE_COMPOUND_NOT", "a.f3dat", "zone cmodel assign elastic range position-x 0 1 position-y 0 1 not\n", True),
    ("PFC9_PROGRAM_CALL_LF_SWALLOW", "a.p3dat", "program call 'sub.p3dat'\nmodel solve\n", False),
    ("PFC9_PREPROCESS_MISSING_ORPHAN_CLEAN", "a.p3dat", "ball distribute porosity 0.3\nmodel solve\n", False),
    ("PFC9_MISSING_DETERMINISTIC_ON", "a.p3dat", "ball distribute porosity 0.3\n", False),
    ("PERF_EK_EEB_NEAR_ZERO_DENOM", "a.py", "if stress > 0.05 * peak:\n    r = ek_v[i] / eb_v[i]\n", False),
    ("PFC9_WALL_DELETE_NO_WALLS", "a.p3dat", "wall delete range id 1\n", True),
    ("PFC9_RANGE_BARE_AXIS", "a.p3dat", "ball delete range x 0 1\n", True),
    ("PFC9_MISSING_MODEL_RANDOM", "a.p3dat", "model new\nball distribute porosity 0.3\n", False),
    ("PFC9_PLOT_VIEW_ORTHOGRAPHIC_EXTRA", "a.p3dat", "plot 'v' view projection orthographic\n", True),
    ("PFC9_RESTORE_CHART_HISTORY_EMPTY", "a.p3dat", "model restore 'a.sav'\nplot 'v' item create chart-history\n", True),
    ("PFC9_FREEZE_THAW_LIN_MODE_ONE", "a.p3dat", "ball.radius = ball.radius * 1.09\ncontact property lin_mode 1\n", False),
    ("FLAC3D_CYLINDER_LEFTHANDED", "a.f3dat", "zone create cylinder point 0 (0,0,0) point 1 (0,1,0) point 2 (1,0,0) point 3 (0,0,1)\n", True),
    ("FLAC3D_ZONE_STATE_BITMASK_SWAP", "a.py", "st = za.state()\nn_shear = st & 3\n", False),
    ("FLAC3D_ZONEARRAY_GHOST_API", "a.py", "import itasca as it\nv = it.zonearray.vol()\n", False),
    ("ITASCA_PYTHON_EXEC_SEMICOLON", "a.f3dat", "python exec 'a=1; b=2'\n", True),
    ("FLAC3D_PYTHON_RESET_STATE_SCOPE", "a.f3dat", "model python-reset-state false\n", True),
    ("FLAC3D_ENERGY_WITHOUT_ACTIVE", "a.f3dat", "history mechanical energy-total\n", False),
    ("FLAC3D_INVALID_ENERGY_HISTORY", "a.f3dat", "history mechanical energy-elastic\n", True),
    ("PFC9_BALL_CREATE_KWARGS", "a.py", "it.ball.create(radius=0.01)\n", False),
    ("ITASCA_BARE_PYTHON_BLOCK_IN_DAT", "a.p3dat", "python\nx = 1\nend_python\n", True),
    ("FLAC3D_PLOT_INVALID_ZONE_SYNTAX", "a.f3dat", "plot 'v' item create zone cut plane\n", True),
    ("FLAC3D_DP_MISSING_TENSION", "a.f3dat", "zone cmodel assign drucker-prager\nzone property cohesion 1e6\n", False),
    ("ITASCA_FISH_SET_LARGE_ARRAY", "a.py", "it.fish.set('arr', list(range(100)))\n", False),
    ("PFC9_STATIC_BALLARRAY_INDEX", "a.py", "p = it.ballarray[0]\n", False),
    ("PFC9_PLOT_BARE_DEFAULT", "a.p3dat", "plot 'default' item create ball\n", True),
    ("FLAC3D_CYLINDER_ASPECT_RATIO_UNBALANCED", "a.f3dat", "zone create cylinder point 0 (0,0,0) point 1 (1,0,0) point 2 (0,0,1) point 3 (0,1,0) size 2 2 40\n", True),
    ("FLAC3D_SHORT_RELAXATION_CUTOFF", "a.f3dat", "model solve ratio-average 1e-5 or cycles 500\n", False),
    ("PFC9_PB_STRENGTH_ONLY_NO_STIFFNESS", "a.py", "import itasca as it\nfor c in it.contact.list('ball-ball'):\n    c.set_prop('pb_ten', 1e6)\n    c.set_prop('pb_coh', 2e6)\n", False),
    ("PERF_CONTACT_LIST_IN_STEP_LOOP", "a.py", "for i in range(100):\n    it.command('model cycle 10')\n    for c in it.contact.list():\n        pass\n", False),
    ("PFC9_ENERGY_BOUNDARY_WITHOUT_DISSIPATION", "a.p3dat", "model energy mechanical on\n[eb = mech.energy('energy-boundary')]\n", False),
    ("REA_PFC9_FILE_WRITE_LIST_STR", "a.p3dat", "[file.write(f, list('abc'))]\n", True),
    ("REA_PFC9_FISH_BEFORE_MODEL_NEW", "a.p3dat", "fish define my_fn\n  my_fn = 1\nend\nmodel new\nmodel solve fish-halt @my_fn\n", False),
    ("REA_PFC9_DUP_LOCAL_IN_FISH", "a.p3dat", "fish define f\n  local x = 1\n  local x = 2\nend\n", True),
    ("REA_PFC3D_PLATEN_FZ_SAME_SIGN_SUM", "a.p3dat", "[fz = wall.force.contact.z(w1) + wall.force.contact.z(w2)]\n", True),
    ("FLAC3D_CYLINDER_QUARTER_NO_REFLECT_NEGATIVE_RANGE", "a.f3dat", "zone create cylinder point 0 (0,0,0) point 1 (1,0,0) point 2 (0,0,1) point 3 (0,1,0)\nzone delete range position-x -0.05 0\n", True),
    ("PFC9_FRACTURE_LIST_CRASH", "a.py", "import itasca as it\nxs = it.fracture.list()\n", False),
    ("PFC9_EXPECTED_SAV_MISMATCH", "run.p3dat", "; @expected_sav: final.p3sav\nmodel new\nmodel save 'other.p3sav'\n", False),
    ("PFC9_PY_FISH_GET_UNDECLARED", "run.p3dat", "model new\npython exec(\"x = it.fish.get('undeclared_var')\")\n", False),
]


def test_catalog_matches_all_83_exhaustive_cases() -> None:
    """Exhaustive case table must cover 100% of the 83 RULE_CATALOG entries with zero drift."""
    catalog_ids = [e["rule"] for e in RULE_CATALOG]
    case_ids = [c[0] for c in ALL_83_CASES]
    assert len(catalog_ids) == 85
    assert set(case_ids) == set(catalog_ids), (
        f"missing={set(catalog_ids) - set(case_ids)}, extra={set(case_ids) - set(catalog_ids)}"
    )


@pytest.mark.parametrize("rule_id,filename,bad_script,_mask", ALL_83_CASES)
def test_exhaustive_83_rea151_positive_trigger(rule_id: str, filename: str, bad_script: str, _mask: bool) -> None:
    """Every single one of the 83 rea151 rules must empirically fire on its minimal violating script."""
    hits = {v["rule"] for v in find_rea151_violations(bad_script, filename=filename)}
    assert rule_id in hits, f"{rule_id} failed to trigger on {filename}: got {sorted(hits)}"


@pytest.mark.parametrize("rule_id,filename,bad_script,test_mask", [c for c in ALL_83_CASES if c[3]])
def test_exhaustive_rea151_comment_mask_zero_false_positive(
    rule_id: str, filename: str, bad_script: str, test_mask: bool
) -> None:
    """Commented-out Itasca ';' lines must never trigger single-line violation rules."""
    commented = "\n".join(f"; {ln}" for ln in bad_script.splitlines()) + "\n"
    hits = {v["rule"] for v in find_rea151_violations(commented, filename=filename)}
    assert rule_id not in hits, f"{rule_id} false-positived inside Itasca comment: {commented!r}"
