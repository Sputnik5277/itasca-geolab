"""Source and read-only SoftBonded contracts; fixtures are not PFC observations."""

import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from itasca_personal import softbonded_adapter as adapter


class HistoryRows(list):
    def __bool__(self):
        raise ValueError("Like engine arrays, history rows have no scalar truth value")


@pytest.fixture
def plan():
    return {
        "adapter": "softbonded",
        "product": "pfc3d",
        "source_branch": "triax-p10000",
        "stage_id": "softbonded_triax_p10000_final",
        "plan_id": "a" * 24,
        "run_id": "a" * 24,
        "selection": {"case_id": "softbonded", "dimension": "3d", "test": "triax-p10000"},
        "monitor_bindings": adapter.monitor_bindings("triax-p10000"),
    }


@pytest.fixture
def engine():
    values = {
        "tag": "A10_G0_E50_KR25_S0_C1_P10000_SR1",
        "pc": -1e7,
        "strain_rate": 1.0,
        "Lx0": 0.025,
        "Ly0": 0.025,
        "Lz0": 0.05,
        "servo_do_z": False,
        "servo_ts_xx": -1e7,
        "servo_ts_yy": -1e7,
        "servo_ts_zz": -1e7,
        "servo_zrate": -1.0,
        "emax": 0.015,
        "peak_frac": 0.8,
        "s_zz_min": -9e7,
        "s_xx": -1e7,
        "s_yy": -1e7,
        "s_zz": -8.2e7,
    }
    histories = {
        "s_xx": HistoryRows([[10, -1e7], [20, -1e7]]),
        "s_yy": HistoryRows([[10, -1e7], [20, -1e7]]),
        "s_zz": HistoryRows([[10, -1.1e7], [20, -8.2e7]]),
        "e_xx": HistoryRows([[10, 0.0], [20, 0.0]]),
        "e_yy": HistoryRows([[10, 0.0], [20, 0.0]]),
        "e_zz": HistoryRows([[10, -0.001], [20, -0.01]]),
    }
    ball = SimpleNamespace(pos_x=lambda: 0, pos_y=lambda: 0, pos_z=lambda: 0, radius=lambda: 0.001)
    measure = SimpleNamespace(id=lambda: 1, radius=lambda: 0.03)
    reads = []

    def get_history(name):
        reads.append(name)
        return histories[name]

    result = SimpleNamespace(
        cycle=lambda: 20,
        dim=lambda: 3,
        domain_min=lambda: (0, 0, 0),
        domain_max=lambda: (0.025, 0.025, 0.0495),
        domain_condition=lambda axis: "periodic",
        ball=SimpleNamespace(list=lambda: [ball]),
        wall=SimpleNamespace(list=lambda: []),
        measure=SimpleNamespace(find=lambda ident: measure if ident == 1 else None),
        fish=SimpleNamespace(get=lambda name: values[name]),
        history=SimpleNamespace(get=get_history),
    )
    result.values, result.histories, result.reads = values, histories, reads
    return result


def pair(axis):
    return ["softbonded.stress." + axis, "softbonded.strain." + axis]


def test_real_official_names_volume_correction_and_post_confinement_reference(plan):
    bindings = plan["monitor_bindings"]
    assert {value["history_name"] for value in bindings.values()} == {"s_xx", "s_yy", "s_zz", "e_xx", "e_yy", "e_zz"}
    stress = bindings["softbonded.stress.zz"]
    assert stress["unit"] == "Pa" and stress["sign"] == "tension_positive"
    assert stress["object"] == "periodic_domain_volume_average_stress"
    assert stress["source_details"]["volume_correction"] == "measurement_sphere_volume / periodic_domain_volume"
    strain = bindings["softbonded.strain.zz"]
    assert strain["source_details"]["formula"] == "(Lz-Lz0)/Lz0"
    assert strain["source_details"]["reference_state"]["definition"] == "post_confinement_domain_lengths"
    assert all(value["sampling_kind"] == "history" for value in bindings.values())


def test_catalog_is_declared_until_read_and_rejects_wrong_binding(plan):
    assert all(row["availability"]["status"] == "not_applicable" for row in adapter.catalog())
    assert all(row["availability"]["status"] == "probe_required" for row in adapter.catalog(plan))
    plan["monitor_bindings"]["softbonded.strain.zz"]["history_name"] = "e_xx"
    row = next(row for row in adapter.catalog(plan) if row["id"] == "softbonded.strain.zz")
    assert row["availability"]["status"] == "binding_source_mismatch"


def test_catalog_does_not_treat_another_adapters_branch_as_softbonded():
    foreign = {"adapter": "granular", "source_branch": "biaxial", "product": "pfc2d"}
    rows = adapter.catalog(foreign)
    assert len(rows) == 6 and all(row["availability"]["status"] == "not_applicable" for row in rows)


@pytest.mark.parametrize(
    "condition,accepted", [("Periodic", True), ("periodic", True), ("Destroy", False), (None, False)]
)
def test_real_sdk_periodic_case_preserves_raw_and_rejects_nonperiodic(engine, condition, accepted):
    engine.domain_condition = lambda axis: condition
    if accepted:
        observed = adapter.identity(engine)
        assert observed["domain_conditions"] == dict.fromkeys(("x", "y", "z"), "periodic")
        assert observed["domain_conditions_raw"] == dict.fromkeys(("x", "y", "z"), condition)
    else:
        with pytest.raises(adapter.SoftBondedError) as exc:
            adapter.identity(engine)
        assert exc.value.code == "model_identity_mismatch"


@pytest.mark.parametrize("axis", ["xx", "yy", "zz"])
def test_explicit_pair_reads_real_names_and_preserves_identity(engine, plan, axis):
    result = adapter.state(engine, plan, pair(axis))
    assert set(result["histories"]) == set(pair(axis))
    assert engine.reads == ["s_" + axis, "e_" + axis]
    assert result["cycle_before"] == result["cycle_after"] == 20
    assert result["extent_evidence"] == "independent_SDK_domain_min_max"
    assert result["globals"]["pc"] == -1e7 and result["observed_points"] == 4
    assert result["registration_evidence"]["observed_names"] == engine.reads
    assert result["registration_evidence"]["function_binding"] == "source_declared_requires_host_registry_inspection"
    json.dumps(result)


@pytest.mark.parametrize(
    "field,value,code",
    [
        ("tag", "A10_other_branch", "branch_identity_mismatch"),
        ("pc", -1e6, "branch_identity_mismatch"),
        ("strain_rate", 0.1, "branch_identity_mismatch"),
        ("Lz0", 0.0, "invalid_reference_state"),
        ("Lz0", 0.06, "invalid_reference_state"),
    ],
)
def test_wrong_actual_branch_and_reference_are_rejected(engine, plan, field, value, code):
    engine.values[field] = value
    with pytest.raises(adapter.SoftBondedError) as exc:
        adapter.state(engine, plan, pair("zz"))
    assert exc.value.code == code


@pytest.mark.parametrize(
    "mutation,code",
    [
        ("missing", "history_unregistered_or_empty"),
        ("empty", "history_unregistered_or_empty"),
        ("steps", "sample_alignment"),
        ("duplicate", "invalid_history"),
        ("future", "invalid_history"),
        ("nan", "invalid_value"),
    ],
)
def test_history_absence_and_actual_steps_are_checked(engine, plan, mutation, code):
    if mutation == "missing":
        del engine.histories["e_zz"]
    elif mutation == "empty":
        engine.histories["e_zz"] = HistoryRows()
    elif mutation == "steps":
        engine.histories["e_zz"][0][0] = 9
    elif mutation == "duplicate":
        engine.histories["e_zz"][1][0] = 10
    elif mutation == "future":
        engine.histories["e_zz"][1][0] = 21
    else:
        engine.histories["e_zz"][0][1] = float("nan")
    with pytest.raises(adapter.SoftBondedError) as exc:
        adapter.state(engine, plan, pair("zz"))
    assert exc.value.code == code


def test_no_default_six_history_read_or_budget_expansion(engine, plan):
    with pytest.raises(adapter.SoftBondedError) as exc:
        adapter.state(engine, plan, list(plan["monitor_bindings"]))
    assert exc.value.code == "invalid_quantities" and not engine.reads
    with pytest.raises(adapter.SoftBondedError) as exc:
        adapter.state(engine, plan, pair("zz"), max_total_points=50001)
    assert exc.value.code == "history_budget_exceeded" and not engine.reads
    with pytest.raises(adapter.SoftBondedError) as exc:
        adapter.state(engine, plan, pair("zz"), max_total_points=3)
    assert exc.value.code == "history_budget_exceeded"


def test_projection_validation_checks_source_units_without_new_engine_reads(engine, plan):
    original = adapter.state(engine, plan, pair("xx"))
    changed = copy.deepcopy(original)
    changed["histories"]["softbonded.stress.xx"]["unit"] = "MPa"
    engine.reads.clear()
    with pytest.raises(adapter.SoftBondedError) as exc:
        adapter.validate_state(changed, plan)
    assert exc.value.code == "binding_source_mismatch" and not engine.reads


def test_same_cycle_concurrent_domain_change_is_detected(engine, plan):
    calls = []

    def maximum():
        calls.append(1)
        return (0.025, 0.025, 0.0495 if len(calls) == 1 else 0.0494)

    engine.domain_max = maximum
    with pytest.raises(adapter.SoftBondedError) as exc:
        adapter.state(engine, plan, pair("xx"))
    assert exc.value.code == "model_changed"


def test_source_registration_change_fails_before_catalog(monkeypatch, tmp_path):
    document = adapter.sources()
    original = Path(document["official_root"])
    for name in ("doall_A10.dat", "servo.fis", "triax.dat", "make_brick.dat"):
        content = (original / name).read_text(encoding="utf-8-sig")
        if name == "triax.dat":
            content = content.replace("fish history name 'e_zz' e_zz", "fish history name 'e_zz' e_xx")
        (tmp_path / name).write_text(content, encoding="utf-8")
    document["official_root"] = str(tmp_path)
    path = tmp_path / "sources.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    monkeypatch.setattr(adapter, "SOURCES", path)
    with pytest.raises(adapter.SoftBondedError) as exc:
        adapter.monitor_bindings()
    assert exc.value.code == "source_changed"
