"""Descriptor-selected, durable admission for registered module task adapters."""

from __future__ import annotations

import importlib
import importlib.util
import copy
import hashlib
import json
import re
import shutil
import sys
import uuid
import os
from pathlib import Path

from .. import module_engine

CHECKOUT = Path(__file__).resolve().parents[3]
SIDECAR = Path(os.environ.get("ITASCA_SIDECAR_ROOT", "D:/CodexSidecars/itasca-mcp"))
MODULES = Path(os.environ.get("ITASCA_WORK_ROOT", "D:/CodexSidecars/work")) / "pfc-modular/modules"
CONSUMER = MODULES.parent / "outputs/revision-20261113/tools/consume_modules.py"
SCHEMA = MODULES / "_schema/modules.schema.json"
REGISTRY = SIDECAR / "local-overlay/knowledge/records/module-runs"
BRANCHES = {("rocktesting", "2d", "parallel_bonded", "ucs"): {
    "case_id": "rocktesting", "material_file": "parallel_bonded.dat", "test_file": "ucs.dat",
    "baseline_name": "parallel_bonded.sav", "project_name": "rock_testing.prj",
    "plot_key": "system_plot", "helpers": ["ss_wall.fis", "fracture.p2fis"],
}}
OFFICIAL_RECIPE_CASES = {
    "tunnelbbm", "softbonded", "rocktesting", "rocktesting3d",
    "bondedassembly", "pullout", "brazilian", "buttress",
    "fragmentation", "granulometry", "restitution", "rockslide",
    "shearpull", "sleevedtriaxial", "slidingwedge", "arraystrength",
}
QUANTITIES = {
    "axial_stress": ("card_stress_strain_wall", "stress_pa", "1", "axial_stress_wall", "Pa", "tension_positive", "wall", "axial"),
    "axial_strain": ("card_stress_strain_wall", "strain", "2", "axial_strain_wall", "1", "tension_positive", "wall", "axial"),
    "bond_break_count": ("card_ae_fracture", "total_cracks", "3", "crack_num", "count", "not_applicable", "bond_break", "not_applicable"),
}


class ModuleError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(path: Path) -> str:
    return module_engine._digest(path)


def completed_receipt_path(plan):
    return Path(plan["run_dir"]) / ("import-receipt.json" if plan.get("origin") == "imported_checkpoint" else "solve-receipt.json")


def completed_checkpoint(plan):
    path = completed_receipt_path(plan)
    receipt = read_json(path)
    valid = receipt.get("validated_import") if plan.get("origin") == "imported_checkpoint" else receipt.get("initialized")
    if receipt.get("state") != "completed" or not valid or digest(Path(plan["checkpoint_path"])) != receipt.get("checkpoint_sha256"):
        raise ModuleError("checkpoint_incomplete", "Need the unchanged completed solve or validated import checkpoint")
    if plan.get("code_stage") == "adopt_current":
        proof = receipt.get("current_adoption_proof") or {}
        pending = Path(plan["run_dir"]) / "adoption-observation.json"
        observed = read_json(pending)
        if (receipt.get("run_id") != plan["run_id"] or receipt.get("phase") != "adopt_current"
                or proof.get("plan_id") != plan["plan_id"] or proof.get("run_id") != plan["run_id"]
                or proof.get("phase") != "adopt_current" or proof.get("adoption_nonce") != plan["adoption_nonce"]
                or not proof.get("instance_id") or proof.get("engine_pid") != receipt.get("engine_pid")
                or proof.get("generation") != receipt["checkpoint_sha256"]
                or proof.get("source") != str(Path(plan["checkpoint_path"]).resolve())
                or proof.get("observation_ref") != str(pending) or proof.get("observation_sha256") != digest(pending)
                or observed.get("after") != receipt.get("after") or observed.get("before") != receipt.get("after")
                or observed.get("engine_pid") != proof.get("engine_pid")
                or observed.get("adoption_nonce") != plan["adoption_nonce"]
                or observed.get("source_plot_baseline") != receipt.get("source_plot_baseline")
                or observed.get("checkpoint_sha256") != receipt["checkpoint_sha256"]):
            raise ModuleError("checkpoint_incomplete", "Need this call's current-state adoption proof and unchanged observation")
        from itasca_geolab.rocktesting_adapter import validate_loading_migration
        validate_loading_migration(receipt["after"], plan["adoption_source_state"])
    elif plan.get("code_stage") in {"loading_stop", "bond_break_window"}:
        proof = receipt.get("tracked_execution_proof") or {}
        if (receipt.get("run_id") != plan["run_id"] or receipt.get("phase") != "solve"
                or proof.get("plan_id") != plan["plan_id"] or proof.get("run_id") != plan["run_id"]
                or proof.get("phase") != "solve" or not proof.get("task_id") or not proof.get("instance_id")
                or proof.get("generation") != receipt.get("checkpoint_sha256")
                or proof.get("engine_pid") != receipt.get("engine_pid")
                or proof.get("source") != str(Path(plan["checkpoint_path"]).resolve())):
            raise ModuleError("checkpoint_incomplete", "Need this loading checkpoint's own tracked execution proof")
    elif plan.get("adapter") in {"softbonded", "rocktesting3d"}:
        proof = receipt.get("tracked_restore_proof") or {}
        if (receipt.get("run_id") != plan["run_id"] or receipt.get("phase") != "restore_import"
                or proof.get("plan_id") != plan["plan_id"] or not proof.get("task_id") or not proof.get("instance_id")
                or proof.get("generation") != plan["import_checkpoint_sha256"]
                or proof.get("engine_pid") != receipt.get("engine_pid")
                or proof.get("source") != str(Path(plan["checkpoint_path"]).resolve())):
            raise ModuleError("checkpoint_incomplete", "Need this plan's tracked restore proof")
    return path, receipt


def register_granular_import(*, checkpoint_path, source_branch, work_dir, assembly_path,
                             restore_receipt, inspection_ref, historical_provenance_ref):
    from itasca_geolab import granular_adapter

    checkpoint = _clean_path(checkpoint_path, "checkpoint_path")
    root = _clean_path(work_dir, "work_dir")
    official_root = Path(granular_adapter.sources()["official_root"]).resolve()
    if root == checkpoint.parent or official_root == root or official_root in root.parents:
        raise ModuleError("protected_output", "Import outputs must be isolated from the source SAV/official files")
    refs = {key: _clean_path(value, key) for key,value in {
        "assembly_path": assembly_path, "restore_receipt": restore_receipt, "inspection_ref": inspection_ref,
        "historical_provenance_ref": historical_provenance_ref}.items()}
    if not checkpoint.is_file() or checkpoint.suffix.lower() != ".sav" or any(not p.is_file() for p in refs.values()):
        raise ModuleError("import_source_missing", "Checkpoint and actual source/provenance references must exist")
    bindings = granular_adapter.monitor_bindings(source_branch)
    assembly = read_json(refs["assembly_path"])
    if assembly.get("identity", {}).get("official_name") != "Floaters" or [i["mode"] for i in assembly["items"]] != ["wall", "ball"]:
        raise ModuleError("invalid_assembly", "Granular import requires its reviewed official Floaters ball/wall assembly")
    run_id = uuid.uuid4().hex[:24]
    directory = root / ("module-import-" + run_id)
    directory.mkdir(parents=True, exist_ok=False)
    # PFC refuses a project whose working directory is under Program Files.
    # Keep the official project untouched and restore an exact isolated copy.
    project_copy = directory / "Granular.prj"
    shutil.copyfile(official_root / "Granular.prj", project_copy)
    project_inputs = []
    for original in sorted(official_root.iterdir()):
        if original.is_file() and original.suffix.lower() in {".dat", ".p2fis"}:
            copied = directory / original.name
            shutil.copyfile(original, copied)
            project_inputs.extend((original, copied))
    stage = granular_adapter.sources()["profiles"][source_branch]["stage"]
    plan = {"schema_version": 1, "adapter": "granular", "origin": "imported_checkpoint", "source_branch": source_branch,
        "plan_id": run_id, "run_id": run_id, "run_dir": str(directory), "plan_path": str(directory / "plan.json"),
        "source_root": str(CHECKOUT / "src"), "product": "pfc2d", "stage_id": stage,
        "selection": {"case_id": "granular", "dimension": "2d", "material": "stored_specimen", "test": source_branch},
        "start_mode": "import", "completion_policy": "import_existing_checkpoint", "cycle_limit": 0,
        "result_kind": "imported_existing_checkpoint", "evidence_status": "awaiting_import_observation",
        "solve_script": None, "render_script": None, "baseline": str(checkpoint), "checkpoint_path": str(checkpoint),
        "import_checkpoint_sha256": digest(checkpoint), "history_point_budget": 50000, "monitor_bindings": bindings,
        "official_project": str(project_copy), "official_project_origin": str(official_root / "Granular.prj"),
        "project_copy_sha256": digest(project_copy), "assembly": assembly,
        "plot_request": None, **{key:str(value) for key,value in refs.items()},
        "plot_context": {"product": "pfc2d", "dimension": "2d", "version": "9.0", "assembly": assembly,
            "assembly_source": str(refs["assembly_path"]),
            "source_plot": {"name": "Floaters", "available": True, "source": str(project_copy),
                            "official_origin": str(official_root / "Granular.prj")},
            "objects": {family: {"available": True, "stage": stage, "source": str(official_root / "MakeSpecimen.dat")}
                        for family in ("ball", "wall")}}}
    module_engine._write(Path(plan["plan_path"]), plan)
    dependencies = {checkpoint, project_copy, *refs.values(), official_root / "Granular.prj", granular_adapter.SOURCES,
                    Path(granular_adapter.__file__), Path(__file__), Path(module_engine.__file__),
                    Path(__file__).resolve().parents[1].joinpath("module_runtime.py"), Path(__file__).resolve().parents[1].joinpath("module_capabilities.py"),
                    Path(__file__).resolve().parents[1].joinpath("plot_composition.py"), Path(__file__).resolve().parents[1].joinpath("gui_plot.py"),
                    Path(__file__).resolve().parents[1].joinpath("native_plot_verification.py"), Path(__file__).resolve().parents[1].joinpath("plot_style_contract.py"), Path(__file__).resolve().parents[1].joinpath("semantic_selection.py"), Path(__file__).resolve().parents[1].joinpath("workflow_recovery.py")}
    label_ref = read_json(refs["inspection_ref"]).get("history_labels_ref")
    if not label_ref or not Path(label_ref).is_file():
        raise ModuleError("history_binding_unverified", "Import needs an actual native history-name/label observation")
    dependencies.add(Path(label_ref))
    dependencies.update(official_root / name for name in ("CompactSpecimen.dat", "BiaxialTest.dat", "LoadUnload.dat", "StressUtilities.p2fis", "MakeSpecimen.dat", "Doall.dat"))
    dependencies.update(project_inputs)
    REGISTRY.mkdir(parents=True, exist_ok=True)
    module_engine._write(REGISTRY / (run_id + ".json"), {"plan_path": plan["plan_path"], "plan_sha256": digest(Path(plan["plan_path"])),
        "pins": {str(p.resolve()): digest(p) for p in dependencies}})
    return plan


def _clean_path(value: str, label: str) -> Path:
    p = Path(value)
    if not p.is_absolute() or any(c in value for c in "'\"\r\n;"):
        raise ModuleError("invalid_path", label + " must be an absolute path without command delimiters")
    return p.resolve()


def consume(case_id: str, dimension: str) -> tuple[dict, dict]:
    from jsonschema import Draft202012Validator

    path = MODULES / case_id / "modules.json"
    document = read_json(path)
    spec = importlib.util.spec_from_file_location("_reviewed_module_consumer", CONSUMER)
    if spec is None or spec.loader is None:
        raise ModuleError("consumer_unavailable", "The reviewed consumer could not be loaded")
    consumer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(consumer)
    issues = consumer.preflight(document, Draft202012Validator(read_json(SCHEMA)))
    if issues:
        raise ModuleError("descriptor_invalid", json.dumps(issues[:8], ensure_ascii=False))
    branch = BRANCHES.get((case_id, dimension, "parallel_bonded", "ucs"))
    if branch is None:
        if (case_id, dimension) != ("rocktesting", "3d"):
            raise ModuleError("unsupported_branch", "No reviewed assembly for this selection")
        branch = {"plot_key": "system_plot"}
    matches = [a for a in consumer.assemble(document)
               if a["dimension"] == dimension and a["plot_key"] == branch["plot_key"]]
    if len(matches) != 1:
        raise ModuleError("assembly_missing", "Selected source Plot must resolve to exactly one consumer assembly")
    return document, matches[0]


def default_plot(run_id: str) -> dict:
    curves = [
        {"id": "stress_strain", "x": "axial_strain", "y": "axial_stress", "mode": "history",
         "x_unit": "1", "y_unit": "Pa", "x_sign": "compression_positive", "y_sign": "compression_positive", "label": "轴向应力应变（压正拉负）"},
        {"id": "stress_step", "x": "step", "y": "axial_stress", "mode": "history",
         "x_unit": "step", "y_unit": "Pa", "x_sign": "not_applicable", "y_sign": "compression_positive", "label": "轴向应力（Pa，压正拉负）"},
        {"id": "cracks_step", "x": "step", "y": "bond_break_count", "mode": "history",
         "x_unit": "step", "y_unit": "count", "x_sign": "not_applicable", "y_sign": "not_applicable", "label": "累计断键次数"},
    ]
    return {"schema_version": 1, "plot_name": "module_" + run_id, "curves": curves,
            "model": {"items": ["ball", "fracture"]}, "canvas_size": [2400, 1600],
            "layout": {"kind": "curve_stack", "side": "left", "curve_fraction": 0.46, "gap": 0.03, "margin": 0.04},
            "style": {"background": "white", "font_family": "Microsoft YaHei", "font_size": 16, "line_width": 2, "legend": "per_curve"}}


def load_plan(plan_id: str, *, for_checkpoint: bool = False) -> dict:
    if not re.fullmatch(r"[a-f0-9]{24}", plan_id):
        raise ModuleError("unknown_plan", "Invalid module plan identifier")
    record_path = REGISTRY / (plan_id + ".json")
    if not record_path.is_file():
        raise ModuleError("unknown_plan", "No registered module plan: " + plan_id)
    record = read_json(record_path)
    plan_path = Path(record["plan_path"])
    if digest(plan_path) != record["plan_sha256"]:
        raise ModuleError("plan_changed", "Registered plan changed: " + str(plan_path))
    plan = read_json(plan_path)
    if plan.get("plan_id") != plan_id:
        raise ModuleError("plan_changed", "Plan identity differs from its registry record")
    implementation_drift = []
    implementation_files = {Path(__file__).resolve(), Path(module_engine.__file__).resolve(),
                            Path(__file__).resolve().parents[1].joinpath("module_runtime.py").resolve(),
                            Path(__file__).resolve().parents[1].joinpath("gui_plot.py").resolve(),
                            Path(__file__).resolve().parents[1].joinpath("plot_composition.py").resolve(),
                            Path(__file__).resolve().parents[1].joinpath("module_capabilities.py").resolve(),
                             Path(__file__).resolve().parents[1].joinpath("granular_adapter.py").resolve(),
                             Path(__file__).resolve().parents[1].joinpath("native_plot_verification.py").resolve(),
                             Path(__file__).resolve().parents[1].joinpath("plot_style_contract.py").resolve(), Path(__file__).resolve().parents[1].joinpath("semantic_selection.py").resolve(), Path(__file__).resolve().parents[1].joinpath("workflow_recovery.py").resolve()}
    implementation_files.update(Path(__file__).resolve().parents[1].joinpath(name + ".py").resolve()
        for name in ("softbonded_runtime", "softbonded_plot", "softbonded_adapter", "rocktesting_adapter", "native_3d_plot", "native_plot_layout", "gui_job"))
    implementation_files.update(Path(__file__).resolve().parents[1].joinpath(name + ".py").resolve() for name in ("pb_event_provider", "pb_event_stage"))
    effective_pins = dict(record["pins"])
    bindings_path = REGISTRY / (plan_id + ".implementation-bindings.jsonl")
    if bindings_path.is_file():
        binding = json.loads(bindings_path.read_text(encoding="utf-8").splitlines()[-1])
        if binding["plan_sha256"] != record["plan_sha256"] or not binding.get("authorization_ref"):
            raise ModuleError("invalid_implementation_binding", "Reviewed binding does not identify the unchanged plan")
        if any(Path(name).resolve() not in implementation_files or name not in record["pins"] for name in binding["pins"]):
            raise ModuleError("invalid_implementation_binding", "Implementation binding cannot alter official source/data pins")
        if digest(Path(plan["checkpoint_path"])) != binding["checkpoint_sha256"]:
            raise ModuleError("checkpoint_changed", "Reviewed render binding cannot change the SAV generation")
        effective_pins.update(binding["pins"])
        plan["active_binding_id"] = binding["binding_id"]
        plan["active_binding_authorization_ref"] = binding["authorization_ref"]
    for name, expected in effective_pins.items():
        if not Path(name).is_file() or digest(Path(name)) != expected:
            if for_checkpoint and Path(name).resolve() in implementation_files:
                implementation_drift.append(name)
                continue
            raise ModuleError("source_changed", "Bound module source/helper changed: " + name)
    for phase in (() if for_checkpoint or plan.get("origin") == "imported_checkpoint" else ("solve", "render")):
        entry = Path(plan[phase + "_script"])
        expected = generated_entry(plan, phase)
        if entry.read_text(encoding="utf-8") != expected:
            raise ModuleError("entry_changed", "Generated entry changed: " + str(entry))
    if for_checkpoint:
        plan["checkpoint_import_implementation_drift"] = implementation_drift
    return plan


def bind_reviewed_implementation(plan_id: str, authorization_ref: str) -> dict:
    """Explicit local review operation: retain original pins, snapshot and spent TTL.

    This does not authorize solving, create a new figure identity, or refund an
    attempt. The human/orchestrator supplies the review reference; it is retained
    as a declaration, not falsely reported as an automatically verified approval.
    """
    if not isinstance(authorization_ref, str) or not authorization_ref.strip():
        raise ModuleError("review_reference_required", "An explicit review reference is required")
    plan = load_plan(plan_id, for_checkpoint=True)
    if plan.get("adapter") in {"softbonded", "rocktesting3d"}:
        _, receipt = completed_checkpoint(plan)
    else:
        receipt = read_json(Path(plan["run_dir"]) / "solve-receipt.json")
    if receipt.get("state") != "completed" or digest(Path(plan["checkpoint_path"])) != receipt["checkpoint_sha256"]:
        raise ModuleError("checkpoint_incomplete", "Reviewed binding needs the original completed unchanged checkpoint")
    record = read_json(REGISTRY / (plan_id + ".json"))
    allowed = {Path(__file__).resolve(), Path(module_engine.__file__).resolve(),
               Path(__file__).resolve().parents[1].joinpath("gui_plot.py").resolve(),
               Path(__file__).resolve().parents[1].joinpath("module_runtime.py").resolve(), Path(__file__).resolve().parents[1].joinpath("plot_composition.py").resolve(),
               Path(__file__).resolve().parents[1].joinpath("semantic_selection.py").resolve(), Path(__file__).resolve().parents[1].joinpath("workflow_recovery.py").resolve()}
    allowed.update(Path(__file__).resolve().parents[1].joinpath(name + ".py").resolve()
                   for name in ("softbonded_plot", "softbonded_runtime", "native_plot_verification"))
    pins = {name: digest(Path(name)) for name in record["pins"] if Path(name).resolve() in allowed}
    binding_id = uuid.uuid4().hex[:12]
    archive = Path(plan["run_dir"]) / "reviewed-implementation" / binding_id
    archive.mkdir(parents=True)
    for name in ("composition.png", "composition.p2dat", "render-receipt.json", "render-plot-input.json", "render-plot-compiled.json"):
        source = Path(plan["run_dir"]) / name
        if source.is_file():
            shutil.copyfile(source, archive / name)
    binding = {"binding_id": binding_id, "plan_sha256": record["plan_sha256"], "pins": pins,
               "checkpoint_sha256": receipt["checkpoint_sha256"], "archive": str(archive),
               "authorization_ref": authorization_ref, "authorization_ref_status": "declared_by_operator",
               "scope": "reviewed_plot_implementation_and_runtime_seams_only", "ttl_reset": False}
    with (REGISTRY / (plan_id + ".implementation-bindings.jsonl")).open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(binding, ensure_ascii=False) + "\n")
    return binding


def generated_entry(plan: dict, phase: str) -> str:
    text = "# itasca-module-plan:" + plan["plan_id"] + "\n" + module_engine.entry_text(
        plan["plan_path"], plan["source_root"], phase)
    if plan.get("adapter") == "rocktesting3d":
        text = text.replace("importlib.reload(module_engine)", _native_reload() + "importlib.reload(module_engine)")
    if plan.get("code_stage") == "loading_stop":
        text = text.replace("importlib.reload(module_engine)",
            "from itasca_geolab import module_manifest\nimportlib.reload(module_manifest)\nimportlib.reload(module_engine)")
    if plan.get("adapter") == "pb_event_probe":
        text = text.replace("importlib.reload(module_engine)", _pb_reload() + "importlib.reload(module_engine)")
    return text


def _pb_reload():
    return ("from itasca_geolab import pb_event_provider, pb_event_stage, native_3d_plot, module_manifest\n"
            "importlib.reload(pb_event_provider)\nimportlib.reload(pb_event_stage)\n"
            "importlib.reload(native_3d_plot)\nimportlib.reload(module_manifest)\n")


def _native_reload():
    return ("from itasca_geolab import rocktesting_adapter, native_plot_layout, native_3d_plot, softbonded_runtime, pb_event_provider\n"
            "importlib.reload(pb_event_provider)\n"
            "importlib.reload(rocktesting_adapter)\nimportlib.reload(native_plot_layout)\n"
            "importlib.reload(native_3d_plot)\nimportlib.reload(softbonded_runtime)\n")


def _variant_path(plan_id: str, preset_id: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{24}", plan_id):
        raise ModuleError("unknown_plan", "Invalid module plan identifier")
    if not re.fullmatch(r"[a-z0-9_]+", preset_id):
        raise ModuleError("unknown_preset", "Invalid native Plot preset identifier")
    return REGISTRY / (plan_id + ".render-" + preset_id + ".json")


def generated_variant_entry(plan: dict, variant: dict) -> str:
    return ("# itasca-module-plan:" + plan["plan_id"] + "\n"
            "# itasca-module-render:" + variant["preset_id"] + "\n"
            "import sys\n"
            f"sys.path.insert(0, {plan['source_root']!r})\n"
            "import importlib\n"
            "from itasca_geolab import module_engine, plot_composition, gui_plot, native_plot_verification, plot_style_contract\n"
            "importlib.reload(plot_style_contract)\n"
            "importlib.reload(native_plot_verification)\n"
            "importlib.reload(gui_plot)\n"
            "importlib.reload(plot_composition)\n"
            "importlib.reload(module_engine)\n"
            f"module_engine.execute({plan['plan_path']!r}, 'render', {variant['config_path']!r})\n")


# Re-export sliced submodules at bottom so module_manifest remains the single monkeypatch surface.
from itasca_geolab.modules.manifest_composition import (  # noqa: E402, F401
    _composition_entry,
    _composition_path,
    _composition_pins,
    authorize_render_variant_repair,
    composition_retry_key,
    composition_snapshot,
    load_composition,
    load_render_variant,
    register_composition,
    register_render_variant,
)
from itasca_geolab.modules.manifest_admission import (  # noqa: E402, F401
    _build_official_recipe_plan,
    admission,
    authorize_render_entry_retry,
    build_plan,
    reuse_entry_failure_reservation,
)
