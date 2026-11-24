import json
from pathlib import Path

import pytest

from itasca_personal import case_workflow
from itasca_personal import module_manifest as manifest


@pytest.fixture
def module_plan(monkeypatch, tmp_path):
    monkeypatch.setattr(manifest, "REGISTRY", tmp_path / "registry")
    monkeypatch.setenv("ITASCA_MCP_BRIDGE_URL", "http://127.0.0.1:9014")
    monkeypatch.setattr(case_workflow, "STATE", tmp_path / "ttl.sqlite3")
    return manifest.build_plan(case_id="rocktesting", dimension="2d", material="parallel_bonded", test="ucs",
                               start_mode="baseline", work_dir=str(tmp_path / "runs"), cycle_limit=20)


def test_real_descriptor_consumer_is_load_bearing(module_plan):
    p = module_plan
    assert p["assembly"]["identity"]["official_name"] == "the system"
    assert [i["mode"] for i in p["assembly"]["items"]] == ["ball"]
    assert p["assembly"]["items"][0]["settings"]["color"]["value"] == "group"
    assert p["monitor_bindings"]["axial_stress"]["history_name"] == "1"
    assert "压正拉负" in p["monitor_bindings"]["axial_stress"]["source_details"]["definition"]
    assert "model cycle 1000" not in p["initialization_commands"]
    assert "model solve" not in p["initialization_commands"]
    assert "[track_init]" in p["initialization_commands"]
    assert manifest.load_plan(p["plan_id"])["selection"]["material"] == "parallel_bonded"


def test_modified_descriptor_does_not_run_a_fixed_demo(module_plan, monkeypatch, tmp_path):
    source = manifest.read_json(manifest.MODULES / "rocktesting/modules.json")
    source["entries"]["2d"]["code_stages"]["stage_4_loading"]["file"] = ["tension.dat"]
    altered = tmp_path / "altered"
    (altered / "rocktesting").mkdir(parents=True)
    (altered / "rocktesting/modules.json").write_text(json.dumps(source), encoding="utf-8")
    monkeypatch.setattr(manifest, "MODULES", altered)
    with pytest.raises(manifest.ModuleError, match="Descriptor does not select"):
        manifest.build_plan(case_id="rocktesting", dimension="2d", material="parallel_bonded", test="ucs",
                            start_mode="baseline", work_dir=str(tmp_path / "other"))


@pytest.mark.parametrize("dimension,material,test", [("3d", "parallel_bonded", "ucs"), ("2d", "flat_joint", "ucs"), ("2d", "parallel_bonded", "triaxial")])
def test_unsupported_branch_is_explicit(tmp_path, dimension, material, test):
    with pytest.raises(manifest.ModuleError) as exc:
        manifest.build_plan(case_id="rocktesting", dimension=dimension, material=material, test=test,
                            start_mode="baseline", work_dir=str(tmp_path))
    assert exc.value.code in {"unsupported_branch", "unsupported_loading_policy"}


def test_entry_and_plan_drift_fail_before_dispatch(module_plan):
    p = module_plan
    entry = Path(p["solve_script"])
    original = entry.read_text(encoding="utf-8")
    entry.write_text(original + "print('drift')\n", encoding="utf-8")
    with pytest.raises(manifest.ModuleError, match="Generated entry changed"):
        case_workflow.preflight(entry_script=str(entry))
    entry.write_text(original, encoding="utf-8")
    plan_path = Path(p["plan_path"])
    altered = manifest.read_json(plan_path)
    altered["cycle_limit"] = 999
    plan_path.write_text(json.dumps(altered), encoding="utf-8")
    with pytest.raises(manifest.ModuleError, match="Registered plan changed"):
        case_workflow.preflight(entry_script=str(entry))


def test_unregistered_module_cannot_fall_through_generic_preflight(tmp_path):
    fake = tmp_path / "module-solve.py"
    fake.write_text("from itasca_personal.module_engine import execute\n", encoding="utf-8")
    with pytest.raises(manifest.ModuleError, match="registered module"):
        case_workflow.preflight(entry_script=str(fake))
    with pytest.raises(manifest.ModuleError):
        case_workflow.preflight(code=fake.read_text(encoding="utf-8"))


def test_product_mismatch_precedes_bridge(module_plan, monkeypatch):
    monkeypatch.setenv("ITASCA_MCP_BRIDGE_URL", "http://127.0.0.1:9012")
    with pytest.raises(case_workflow.WorkflowError, match="drives pfc3d"):
        case_workflow.preflight(entry_script=module_plan["solve_script"])


def test_module_render_budget_reserved_only_at_dispatch(module_plan):
    p = module_plan
    sav = Path(p["checkpoint_path"])
    sav.write_bytes(b"same-completed-generation")
    receipt = {"state": "completed", "checkpoint_sha256": manifest.digest(sav)}
    (Path(p["run_dir"]) / "solve-receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    for _ in range(3):
        preview = case_workflow.preflight(entry_script=p["render_script"], reserve_hops=False)
        assert preview["kind"] == "module" and preview["reservations"][0]["hop"] == 1
    assert case_workflow.preflight(entry_script=p["render_script"])["reservations"][0]["hop"] == 1
    assert case_workflow.preflight(entry_script=p["render_script"])["reservations"][0]["hop"] == 2
    with pytest.raises(case_workflow.WorkflowError, match="TTL=2"):
        case_workflow.preflight(entry_script=p["render_script"])


def test_protected_outputs_and_unbound_baselines_rejected(tmp_path):
    args = dict(case_id="rocktesting", dimension="2d", material="parallel_bonded", test="ucs", start_mode="baseline")
    official = case_workflow.catalog()["rocktesting"]
    with pytest.raises(manifest.ModuleError, match="official case work"):
        manifest.build_plan(**args, work_dir=str(Path(official["work"]) / "new-name"))
    with pytest.raises(manifest.ModuleError, match="registered unchanged"):
        manifest.build_plan(**args, work_dir=str(tmp_path), baseline=str(tmp_path / "parallel_bonded.sav"))


def test_cycle_budget_refuses_an_unreadable_result_before_run_directory(tmp_path):
    with pytest.raises(manifest.ModuleError) as exc:
        manifest.build_plan(case_id="rocktesting", dimension="2d", material="parallel_bonded", test="ucs",
                            start_mode="baseline", work_dir=str(tmp_path / "runs"), cycle_limit=100000)
    assert exc.value.code == "history_budget_exceeded"
    assert not (tmp_path / "runs").exists()


def test_reviewed_binding_preserves_original_pins_and_spent_ttl(module_plan, monkeypatch):
    p = module_plan
    sav = Path(p["checkpoint_path"])
    sav.write_bytes(b"unchanged-physical-generation")
    root = Path(p["run_dir"])
    (root / "solve-receipt.json").write_text(json.dumps({"state": "completed", "checkpoint_sha256": manifest.digest(sav)}), encoding="utf-8")
    (root / "composition.png").write_bytes(b"previous-native-image")
    assert case_workflow.preflight(entry_script=p["render_script"])["reservations"][0]["hop"] == 1
    original_record = (manifest.REGISTRY / (p["plan_id"] + ".json")).read_bytes()
    original_digest = manifest.digest
    monkeypatch.setattr(manifest, "digest", lambda path: "a" * 64 if Path(path).name == "plot_composition.py" else original_digest(path))
    with pytest.raises(manifest.ModuleError, match="source/helper changed"):
        manifest.load_plan(p["plan_id"])
    binding = manifest.bind_reviewed_implementation(p["plan_id"], "contract test explicit Plot correction review")
    assert (manifest.REGISTRY / (p["plan_id"] + ".json")).read_bytes() == original_record
    assert (Path(binding["archive"]) / "composition.png").read_bytes() == b"previous-native-image"
    assert manifest.load_plan(p["plan_id"])["active_binding_id"] == binding["binding_id"]
    with pytest.raises(manifest.ModuleError) as exc:
        case_workflow.preflight(entry_script=p["solve_script"])
    assert exc.value.code == "render_binding_scope"
    assert case_workflow.preflight(entry_script=p["render_script"])["reservations"][0]["hop"] == 2
    with pytest.raises(case_workflow.WorkflowError, match="TTL=2"):
        case_workflow.preflight(entry_script=p["render_script"])
