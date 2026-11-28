"""Regression tests for REA 151 static linter wired into case_workflow.preflight."""
from __future__ import annotations

import pytest

from itasca_personal import case_workflow
from itasca_personal.rea151_linter import check_rea151_gate, find_rea151_violations


def _as_py_command(raw: str) -> str:
    return 'import itasca\nitasca.command("""\n' + raw + '""")\n'


@pytest.mark.parametrize(
    ("code", "rule_id"),
    [
        ("import itasca\nx = itasca.zonearray.work_elastic_shear()\n", "REA_FLAC_ZONEARRAY_WORK_ELASTIC_SHEAR"),
        ("import itasca\nx = itasca.zonearray.work_plastic_shear()\n", "REA_FLAC_ZONEARRAY_WORK_PLASTIC_SHEAR"),
        ("import itasca\nr = itasca.ballarray.rotation()\n", "REA_PFC3D_ARRAY_ROTATION_GHOST"),
        ("import itasca\ng = itasca.cfdarray.in_group('water')\n", "REA_PFC3D_CFDARRAY_GROUP_GHOST"),
        (
            _as_py_command("contact cmat default model linearcbond\nfish define cb(arr)\n  local e = entries(4)\nend\nfish callback add @cb event bond_break\n"),
            "REA_PFC_BONDBREAK_SLOT_UNSAFE",
        ),
        ("import itasca\ns = itasca.block.subcontactarray.state()\n", "REA_3DEC_SUBCONTACTARRAY_STATE_GHOST"),
        (_as_py_command("program load module 'python'\n"), "REA_UDEC_PYTHON_MODULE_CRASH"),
        (_as_py_command("; udec700\nplot create 'live'\n"), "REA_UDEC_HEADLESS_PLOT"),
    ],
)
def test_preflight_blocks_rea151_critical_violations(code: str, rule_id: str) -> None:
    with pytest.raises(case_workflow.WorkflowError, match=rule_id):
        case_workflow.preflight(code=code, reserve_hops=False)


def test_generic_bond_break_warns_without_raising() -> None:
    raw = "fish define cb(arr)\n  local e = entries(4)\nend\nfish callback add @cb event bond_break\n"
    violations = find_rea151_violations(raw)
    assert any(v["rule"] == "REA_PFC_BONDBREAK_SLOT_UNSAFE" and v["severity"] == "WARNING" for v in violations)
    case_workflow.preflight(code=_as_py_command(raw), reserve_hops=False)


@pytest.mark.parametrize(
    ("filename", "code"),
    [
        ("safe_zone.py", "import itasca\nv = [z.work_elastic_total() + z.work_plastic_total() for z in itasca.zone.list()]\n"),
        ("safe_pfc3d.py", "import itasca\ne = itasca.ballarray.euler()\n"),
        ("safe_pfc2d.py", "# pfc2d dim=2\nimport itasca\nr = itasca.ballarray.rotation()\n"),
        (
            "safe_linearpbond.py",
            _as_py_command("contact cmat default model linearpbond\ncontact method deformability emod 1e9 kratio 2.0\nfish define cb(arr)\n  local e = entries(4)\nend\nfish callback add @cb event bond_break\n"),
        ),
        ("safe_udec.py", _as_py_command("; udec700\nmodel solve ratio-average 1e-5\nmodel save 'ok.sav'\n")),
        ("safe_comment.py", "# itasca.zonearray.work_elastic_shear()\n# program load module 'python'\nx = 1\n"),
    ],
)
def test_preflight_allows_safe_and_commented_scripts(filename: str, code: str) -> None:
    assert find_rea151_violations(code, filename=filename) == []
    case_workflow.preflight(code=code, reserve_hops=False)


@pytest.mark.parametrize(
    ("filename", "code", "rule_id"),
    [
        ("v9_biot.f3dat", "zone gridpoint initialize biot-modulus 2e9\n", "V9_BIOT_MODULUS_DEPRECATED"),
        ("v9_slave.f3dat", "model mechanical slave on\n", "V9_SLAVE_DEPRECATED"),
        ("v9_clock.py", "import time\nt0 = time.clock()\n", "V9_PYTHON_TIME_CLOCK"),
    ],
)
def test_preflight_blocks_v9_degradations(filename: str, code: str, rule_id: str) -> None:
    violations = find_rea151_violations(code, filename=filename)
    assert any(v["rule"] == rule_id and v["severity"] == "CRITICAL" for v in violations)
    with pytest.raises(case_workflow.WorkflowError, match=rule_id):
        case_workflow.preflight(code=code, reserve_hops=False)


def test_preflight_allows_v9_modern_syntax() -> None:
    modern = "zone gridpoint initialize biot 2e9\nmodel mechanical follower on\n"
    assert find_rea151_violations(modern, filename="ok.f3dat") == []
    modern_py = "import time\nt0 = time.perf_counter()\n"
    assert find_rea151_violations(modern_py, filename="ok.py") == []


def test_perf_efficiency_rules_warn_without_blocking() -> None:
    # 1. PERF_HISTORY_INTERVAL_ONE (quasi-static warns, dynamic exempts)
    qs = "program threads 16\nhistory interval 1\nmodel solve ratio-average 1e-5\n"
    v_qs = find_rea151_violations(qs, filename="qs.p3dat")
    assert any(v["rule"] == "PERF_HISTORY_INTERVAL_ONE" and v["severity"] == "WARNING" for v in v_qs)

    dyn = "program threads 16\nmodel configure dynamic\nhistory interval 1\nmodel solve time 1.0\n"
    v_dyn = find_rea151_violations(dyn, filename="dyn.f3dat")
    assert not any(v["rule"] == "PERF_HISTORY_INTERVAL_ONE" for v in v_dyn)

    # 2. PERF_PYTHON_LOOP_OBJECT_LIST
    slow_py = "import itasca as it\nfor z in it.zone.list():\n    v = z.vol()\n"
    v_py = find_rea151_violations(slow_py, filename="loop.py")
    assert any(v["rule"] == "PERF_PYTHON_LOOP_OBJECT_LIST" and v["severity"] == "WARNING" for v in v_py)

    # 3. PERF_MISSING_PROGRAM_THREADS (does NOT raise CRITICAL)
    no_th = "model new\nmodel solve ratio-average 1e-5\n"
    v_nt = find_rea151_violations(no_th, filename="nt.p3dat")
    assert any(v["rule"] == "PERF_MISSING_PROGRAM_THREADS" and v["severity"] == "WARNING" for v in v_nt)
    check_rea151_gate(no_th, filename="nt.p3dat", error_cls=case_workflow.WorkflowError)
def test_rule74_perf_contact_list_in_step_loop_red_to_green() -> None:
    bad_step = (
        "import itasca as it\n"
        "for step in range(280):\n"
        "    it.command('model cycle 50')\n"
        "    for c in it.contact.list('ball-ball'):\n"
        "        _ = c.prop('pb_state')\n"
    )
    v_bad = find_rea151_violations(bad_step, filename="load.py")
    assert any(v["rule"] == "PERF_CONTACT_LIST_IN_STEP_LOOP" and v["severity"] == "WARNING" for v in v_bad)

    bad_str_bypass = (
        "import itasca as it\n"
        "note = '# intentional_per_step_contact_scan'\n"
        "for step in range(280):\n"
        "    it.command(f'model cycle {step}')\n"
        "    cs = it.contact.list()\n"
    )
    v_byp = find_rea151_violations(bad_str_bypass, filename="load_byp.py")
    assert any(v["rule"] == "PERF_CONTACT_LIST_IN_STEP_LOOP" for v in v_byp)

    good_outside = "import itasca as it\nfor c in it.contact.list('ball-ball'):\n    pass\n"
    assert not any(v["rule"] == "PERF_CONTACT_LIST_IN_STEP_LOOP" for v in find_rea151_violations(good_outside, filename="init.py"))

    good_cadence = (
        "import itasca as it\n"
        "for step in range(280):\n"
        "    it.command('model cycle 50')\n"
        "    if step % 10 == 0:\n"
        "        for c in it.contact.list('ball-ball'):\n"
        "            pass\n"
    )
    assert not any(v["rule"] == "PERF_CONTACT_LIST_IN_STEP_LOOP" for v in find_rea151_violations(good_cadence, filename="cad.py"))

    good_stages = (
        "import itasca as it\n"
        "for stage in (1, 2, 3):\n"
        "    it.command('model solve ratio-average 1e-5')\n"
        "    cs = it.contact.list('ball-ball')\n"
    )
    assert not any(v["rule"] == "PERF_CONTACT_LIST_IN_STEP_LOOP" for v in find_rea151_violations(good_stages, filename="stg.py"))

    good_exempt = (
        "import itasca as it\n"
        "for step in range(280):  # intentional_per_step_contact_scan\n"
        "    it.command('model cycle 50')\n"
        "    cs = it.contact.list('ball-ball')\n"
    )
    assert not any(v["rule"] == "PERF_CONTACT_LIST_IN_STEP_LOOP" for v in find_rea151_violations(good_exempt, filename="ex.py"))
