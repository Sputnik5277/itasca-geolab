import copy
from types import SimpleNamespace

import pytest

from itasca_personal import module_capabilities as caps, module_manifest as manifest


@pytest.fixture
def source_plan(monkeypatch, tmp_path):
    monkeypatch.setattr(manifest, "REGISTRY", tmp_path / "registry")
    return manifest.build_plan(case_id="rocktesting", dimension="2d", material="parallel_bonded", test="ucs",
                               start_mode="baseline", work_dir=str(tmp_path / "runs"), cycle_limit=20)


def test_descriptor_outputs_and_source_only_family_are_discoverable(source_plan):
    catalog = caps.discover(plan=source_plan)
    assert {"rocktesting", "granular"} <= {row["case_id"] for row in catalog["families"]}
    granular = caps.discover(plan=source_plan, case_id="granular", dimension="2d")
    assert granular["capabilities"]
    assert all(row["availability"]["status"] == "not_applicable" for row in granular["capabilities"])
    assert caps.select(source_plan, ["axial_stress"])["axial_stress"]["provider"] == {"kind": "history", "name": "1"}


def test_snapshot_is_single_getter_without_history_or_commands(source_plan):
    wall = SimpleNamespace(disp_y=lambda: -5e-6)
    engine = SimpleNamespace(cycle=lambda: 4467, wall=SimpleNamespace(find=lambda ident: wall))
    selected = caps.select(source_plan, ["rt.wall.top.disp_y"])
    observed = caps.observe(engine, selected["rt.wall.top.disp_y"])
    assert observed["ok"] and observed["value"] == -5e-6 and observed["cycle"] == 4467
    assert observed["binding"]["sign"] == "global_y_positive"
    assert not ({"history_name", "samples"} & set(observed["binding"]))
    missing = caps.observe(SimpleNamespace(cycle=lambda: 4467, wall=SimpleNamespace(find=lambda _: None)), selected["rt.wall.top.disp_y"])
    assert not missing["ok"] and missing["availability"]["status"] == "missing_object"


@pytest.mark.parametrize("mutation", ["stage", "pointer", "file", "descriptor"])
def test_same_fish_symbol_from_wrong_source_is_not_a_registered_history(source_plan, mutation):
    plan = copy.deepcopy(source_plan)
    binding = plan["monitor_bindings"]["axial_stress"]
    if mutation == "stage":
        binding["stage"] = "another_stage"
    else:
        binding["source_details"][mutation] = "another_source"
    with pytest.raises(caps.CapabilityError) as exc:
        caps.select(plan, ["axial_stress"])
    assert exc.value.code == "binding_source_mismatch"


@pytest.mark.parametrize("quantity,code", [("invented", "quantity_not_registered"),
    ("granular.wall.stress_yy", "not_applicable"), ("peak_stress", "not_tracked"), ("gage_strain", "not_applicable")])
def test_unavailable_quantities_are_structured(source_plan, quantity, code):
    with pytest.raises(caps.CapabilityError) as exc:
        caps.select(source_plan, [quantity])
    assert exc.value.code == code


def test_same_family_wrong_test_cannot_use_ucs_wall_snapshot(source_plan):
    plan = copy.deepcopy(source_plan)
    plan["selection"]["test"] = "direct_tension"
    plan["stage_id"] = "parallel_bonded_direct_tension"
    with pytest.raises(caps.CapabilityError) as exc:
        caps.select(plan, ["rt.wall.top.disp_y"])
    assert exc.value.code == "not_applicable"
