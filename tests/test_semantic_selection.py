"""IT23 selection semantics through real catalog and compiler; no GUI calls."""

import copy
import hashlib
import json

import pytest

from itasca_personal import granular_adapter
from itasca_personal import module_capabilities as caps
from itasca_personal import module_manifest as manifest
from itasca_personal import semantic_selection as semantic
from itasca_personal.plot_composition import compile_composition, composition_requirements


def granular_plan(branch):
    return {
        "plan_id": "a" * 24,
        "run_id": "a" * 24,
        "adapter": "granular",
        "product": "pfc2d",
        "source_branch": branch,
        "stage_id": "granular_" + branch,
        "selection": {"case_id": "granular", "dimension": "2d", "material": "stored_specimen", "test": branch},
        "monitor_bindings": granular_adapter.monitor_bindings(branch),
    }


def stress_pair():
    return {
        "schema_version": 2,
        "plot_name": "semantic_stress_pair",
        "model": {"items": ["ball"]},
        "panels": [
            {
                "id": "stress",
                "axes": {"x_label": "轴向应变", "y_label": "应力 (Pa)"},
                "curves": [
                    {"id": "xx", "x": "granular.strain.yy", "y": "granular.wall.stress_xx"},
                    {"id": "yy", "x": "granular.strain.yy", "y": "granular.wall.stress_yy"},
                ],
            }
        ],
    }


def compiler_context(plan):
    # Compiler-only two-point fixture, not a PFC observation or scientific run.
    bindings = copy.deepcopy(plan["monitor_bindings"])
    for index, bound in enumerate(bindings.values()):
        bound["samples"] = [[10, -0.001 * (index + 1)], [20, -0.002 * (index + 1)]]
    return {
        "product": "pfc2d",
        "version": "9.00.184",
        "stage": plan["stage_id"],
        "run_id": plan["run_id"],
        "cycle": 20,
        "bindings": bindings,
        "assembly": {
            "dimension": "2d",
            "identity": {"official_name": "Floaters"},
            "camera": {"dimension": "2d", "ViewExtent": [0, 1]},
            "items": [
                {
                    "identity": {"index": 1, "family": "ball", "render_family": "spheres"},
                    "mode": "ball",
                    "settings": {},
                    "display": {},
                    "map": {},
                }
            ],
        },
        "assembly_source": "source-reviewed compiler-only fixture",
        "source_plot": {"name": "Floaters", "source": "official Granular.prj", "available": True},
        "objects": {"ball": {"available": True, "stage": plan["stage_id"], "source": "fixture"}},
        "model_bounds": [0, 0, 1, 1],
    }


@pytest.fixture
def rt_plan(monkeypatch, tmp_path):
    monkeypatch.setattr(manifest, "REGISTRY", tmp_path / "registry")
    return manifest.build_plan(
        case_id="rocktesting",
        dimension="2d",
        material="parallel_bonded",
        test="ucs",
        start_mode="baseline",
        work_dir=str(tmp_path / "runs"),
        cycle_limit=20,
    )


def frozen_variant(plan, request, selected):
    normalized = copy.deepcopy(request)
    normalized.pop("plot_name", None)
    frozen = {
        "selection": plan["selection"],
        "request": normalized,
        "bindings": {
            key: {
                field: cap[field]
                for field in (
                    "case_id",
                    "dimension",
                    "unit",
                    "sign",
                    "object",
                    "component",
                    "sampling_kind",
                    "provider",
                    "source",
                )
            }
            for key, cap in selected.items()
        },
    }
    identity = hashlib.sha256(
        json.dumps(frozen, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()[:24]
    return {
        "plan_id": plan["plan_id"],
        "request_id": identity,
        "preset_id": None,
        "checkpoint_sha256": "b" * 64,
        "request": request,
        "capabilities": selected,
        "requirements": composition_requirements(request),
        "semantic": frozen,
    }


@pytest.mark.parametrize(
    "branch,xx,yy,formula,expression",
    [
        ("biaxial", "51", "52", "initial_length", "(wlx-lx0)/lx0"),
        ("load_unload", "52", "51", "mean_length", "2*(wlx-lx0)/(wlx+lx0)"),
    ],
)
def test_actual_profiles_bind_swapped_ids_and_reference_formula(branch, xx, yy, formula, expression):
    plan = granular_plan(branch)
    selected = caps.select(plan, ["granular.strain.xx", "granular.strain.yy"])
    explained = semantic.explain_selection(plan, selected)
    rows = {row["id"]: row for row in explained["quantities"]}
    assert explained["selection_valid"]
    assert rows["granular.strain.xx"]["history_name"] == xx
    assert rows["granular.strain.yy"]["history_name"] == yy
    reference = rows["granular.strain.xx"]["reference_state"]
    assert reference["definition"] == formula and reference["formula"] == expression
    assert reference["status"] == "source_defined_not_measured"
    assert explained["identity"]["request_id"] is None
    assert "value" not in rows["granular.strain.xx"]


@pytest.mark.parametrize("branch,x_history", [("biaxial", "52"), ("load_unload", "51")])
def test_double_stress_same_panel_enters_original_compiler(branch, x_history):
    plan, spec = granular_plan(branch), stress_pair()
    before = copy.deepcopy((plan, spec))
    resolved = semantic.resolve_request(plan, spec)
    compiled = compile_composition(resolved["spec"], compiler_context(plan))
    commands = [cmd for cmd in compiled["commands"] if "item create chart-history" in cmd]
    assert len(commands) == 1
    assert "'41'" in commands[0] and "'42'" in commands[0] and " vs '" + x_history + "'" in commands[0]
    assert resolved["requirements"]["curve_count"] == 2
    assert resolved["next_action"]["arguments"] == {"action": "render", "plan_id": plan["plan_id"], "composition": spec}
    assert resolved["next_action"]["auto_execute"] is False
    assert (plan, spec) == before
    assert all(row["unit"] == "Pa" for row in resolved["explanation"]["quantities"] if "stress" in row["id"])


@pytest.mark.parametrize("mode", ["history", "table"])
def test_rt_snapshot_request_is_rejected_without_invented_history(rt_plan, mode):
    spec = {"plot_name": "wrong", "curves": [{"id": "disp", "x": "step", "y": "rt.wall.top.disp_y", "mode": mode}]}
    resolved = semantic.resolve_request(rt_plan, spec)
    assert resolved["spec"] is None and resolved["next_action"] is None
    explanation = resolved["explanation"]
    assert not explanation["selection_valid"]
    unmet = explanation["unmet"][0]
    assert unmet["code"] == "snapshot_not_history"
    assert unmet["next_actions"][0]["arguments"] == {
        "action": "observe",
        "plan_id": rt_plan["plan_id"],
        "quantity_ids": ["rt.wall.top.disp_y"],
    }
    row = explanation["quantities"][0]
    assert row["history_name"] is None and "samples" not in row
    assert row["unit"] == "m" and row["sign"] == "global_y_positive"
    assert row["object_definition"] == {"family": "wall", "id": 1}
    assert row["reference_state"]["status"] == "unknown"


def test_rt_snapshot_annotation_on_real_history_is_legal(rt_plan):
    spec = {
        "schema_version": 2,
        "plot_name": "stress_and_current_displacement",
        "panels": [
            {
                "id": "stress",
                "curves": [{"id": "stress", "x": "step", "y": "axial_stress"}],
                "snapshot_text": [{"quantity": "rt.wall.top.disp_y", "label": "顶墙当前位移"}],
            }
        ],
    }
    resolved = semantic.resolve_request(rt_plan, spec)
    assert resolved["explanation"]["selection_valid"]
    assert resolved["spec"] == spec
    row = next(row for row in resolved["explanation"]["quantities"] if row["id"] == "rt.wall.top.disp_y")
    assert row["roles"] == ["snapshot_text"] and row["sampling_kind"] == "snapshot"


@pytest.mark.parametrize("mutation", ["request_id", "plan_id", "capabilities", "request", "selection", "generation"])
def test_frozen_identity_rejects_cross_request_and_branch(mutation):
    plan, request = granular_plan("biaxial"), stress_pair()
    selected = caps.select(plan, composition_requirements(request)["quantity_ids"])
    variant = frozen_variant(plan, request, selected)
    assert (
        semantic.explain_selection(plan, selected, variant=variant)["identity"]["request_id"] == variant["request_id"]
    )
    changed = copy.deepcopy(variant)
    if mutation in {"request_id", "plan_id"}:
        changed[mutation] = "c" * 24
    elif mutation == "capabilities":
        changed["capabilities"]["granular.strain.yy"]["provider"]["name"] = "51"
    elif mutation == "request":
        changed["request"]["panels"][0]["curves"][0]["y"] = "granular.strain.xx"
    elif mutation == "selection":
        changed["semantic"]["selection"]["test"] = "load_unload"
    else:
        plan["import_checkpoint_sha256"] = "d" * 64
    with pytest.raises(caps.CapabilityError) as exc:
        semantic.explain_selection(plan, selected, request=request, variant=changed)
    assert exc.value.code == "semantic_identity_mismatch"


@pytest.mark.parametrize("mutation", ["stage", "provider", "source", "branch"])
def test_actual_binding_mismatch_does_not_silently_reselect(mutation):
    plan = granular_plan("biaxial")
    selected = caps.select(plan, ["granular.strain.yy"])
    if mutation == "stage":
        selected["granular.strain.yy"]["stage"] = "wrong"
    elif mutation == "provider":
        selected["granular.strain.yy"]["provider"]["name"] = "51"
    elif mutation == "source":
        selected["granular.strain.yy"]["source"]["file"] = "foreign.dat"
    else:
        plan["source_branch"] = "load_unload"
    result = semantic.explain_selection(plan, selected)
    assert not result["selection_valid"] and result["unmet"][0]["code"] == "binding_source_mismatch"


def test_history_status_projects_frozen_plan_without_catalog(monkeypatch):
    plan = granular_plan("load_unload")
    monkeypatch.setattr(semantic, "select", lambda *args: pytest.fail("Historical explanation must not select"))
    result = semantic.explain_plan(plan, scope="historical_frozen_plan")
    assert result["selection_valid"]
    row = next(row for row in result["quantities"] if row["id"] == "granular.strain.yy")
    assert row["history_name"] == "51" and row["availability"]["status"] == "declared_in_frozen_plan"
    assert result["identity"]["checkpoint_generation"] is None
    json.dumps(result)


def test_missing_quantity_retains_catalog_rejection(rt_plan):
    result = semantic.resolve_request(rt_plan, {"curves": [{"id": "missing", "x": "step", "y": "invented"}]})
    assert result["spec"] is None
    assert len(result["explanation"]["unmet"]) == 1
    assert result["explanation"]["unmet"][0]["code"] == "quantity_not_registered"
