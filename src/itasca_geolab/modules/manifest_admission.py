"""Module plan builder, official recipe planning & admission gates sliced from module_manifest.py."""
from __future__ import annotations

import copy
import hashlib
import importlib
import json
import re
import shutil
import sys
import uuid
from pathlib import Path

from . import module_manifest as _mm


def _build_official_recipe_plan(case_id: str, dimension: str = "3d", work_dir: Path | str = "", **kwargs) -> dict:
    from ..case_workflow import catalog

    if case_id not in _mm.OFFICIAL_RECIPE_CASES:
        raise _mm.ModuleError("unsupported_branch", f"Unknown official recipe case: {case_id}")
    root = _mm._clean_path(str(work_dir), "work_dir")
    if any(root == Path(s["work"]).resolve() or Path(s["work"]).resolve() in root.parents for s in catalog().values()):
        raise _mm.ModuleError("protected_output", "Module runs cannot write inside an official case work directory")
    if str(_mm.CHECKOUT) not in sys.path:
        sys.path.insert(0, str(_mm.CHECKOUT))
    recipe_module_name = f"itasca_geolab.recipes.{case_id}"
    mod = importlib.import_module(recipe_module_name)
    if not any(hasattr(mod, attr) for attr in ("figures", "RECIPE", "recipe_for")):
        raise _mm.ModuleError("recipe_entrypoint_missing", f"{recipe_module_name} missing figures/RECIPE/recipe_for")
    run_id = uuid.uuid4().hex[:24]
    root.mkdir(parents=True, exist_ok=True)
    directory = root / f"module-run-{run_id}"
    directory.mkdir(parents=True, exist_ok=True)
    pfc2d_cases = {"brazilian", "rocktesting", "sleevedtriaxial", "fragmentation", "bondedassembly", "granulometry"}
    product = "pfc2d" if case_id in pfc2d_cases and dimension == "2d" else "pfc3d"
    plan = {
        "schema_version": 1,
        "plan_id": run_id,
        "run_id": run_id,
        "case_id": case_id,
        "adapter": "official_recipe",
        "recipe_module": recipe_module_name,
        "work_dir": str(root),
        "run_dir": str(directory),
        "plan_path": str(root / "plan.json"),
        "source_root": str(_mm.CHECKOUT / "src"),
        "product": product,
        "dimension": dimension,
        "stage_id": f"{case_id}_official_recipe",
        "selection": {
            "case_id": case_id,
            "dimension": dimension,
            "material": kwargs.get("material", "parallel_bonded"),
            "test": kwargs.get("test", "ucs"),
        },
        "start_mode": kwargs.get("start_mode", "baseline"),
        "completion_policy": kwargs.get("completion_policy", "fixed_cycles"),
        "cycle_limit": int(kwargs.get("cycle_limit", 200)),
        "monitor_bindings": {},
        "plot_request": {},
        "assembly": {"identity": case_id},
        "plot_context": {"assembly_source": recipe_module_name},
        "solve_script": str(directory / "module-solve.py"),
        "render_script": str(directory / "module-render.py"),
        "checkpoint_path": str(directory / "checkpoint.sav"),
        "evidence_status": "planned",
        "result_kind": "official_recipe_plan",
        "origin": "official_recipe",
    }
    _mm.module_engine._write(root / "plan.json", plan)
    _mm.module_engine._write(directory / "plan.json", plan)
    _mm.REGISTRY.mkdir(parents=True, exist_ok=True)
    _mm.module_engine._write(
        _mm.REGISTRY / f"{run_id}.json",
        {"plan_path": plan["plan_path"], "plan_sha256": _mm.digest(Path(plan["plan_path"])), "pins": {}},
    )
    return plan


def build_plan(*, case_id: str, dimension: str, material: str, test: str, start_mode: str,
               work_dir: str, baseline: str | None = None, checkpoint: str | None = None,
               cycle_limit: int = 200, completion_policy: str = "fixed_cycles",
               monitors: list[str] | None = None, plot: dict | None = None, preset_id: str | None = None) -> dict:
    from ..case_workflow import catalog

    branch_key = (case_id, dimension, material, test)
    if branch_key == ("rocktesting", "3d", "parallel_bonded", "ucs"):
        from ..rocktesting_adapter import build_loading_plan
        return build_loading_plan(start_mode=start_mode, work_dir=work_dir, baseline=baseline, checkpoint=checkpoint,
            cycle_limit=cycle_limit, completion_policy=completion_policy, monitors=monitors, plot=plot, preset_id=preset_id)
    if preset_id:
        from ..plot_composition import build_plot_preset

        if plot is not None:
            raise _mm.ModuleError("ambiguous_plot_request", "Use a named preset or an explicit plot request")
        plot = build_plot_preset(preset_id, "module_pending_plan")
        if "live" not in plot["preset"]["applicable_phases"] or plot["preset"]["requires_table_write"]:
            raise _mm.ModuleError("preset_phase_unsupported", "This preset is render-only; it cannot initialize a solve/live Plot")
    if branch_key not in _mm.BRANCHES:
        if case_id in _mm.OFFICIAL_RECIPE_CASES and case_id != "rocktesting":
            return _build_official_recipe_plan(
                case_id=case_id,
                dimension=dimension,
                work_dir=work_dir,
                material=material,
                test=test,
                start_mode=start_mode,
                cycle_limit=cycle_limit,
                completion_policy=completion_policy,
            )
        raise _mm.ModuleError("unsupported_branch", "No executable adapter for " + "/".join(branch_key))
    if completion_policy != "fixed_cycles":
        raise _mm.ModuleError("unsupported_completion_policy", "This adapter implements finite cycles only; no implicit official halt")
    if isinstance(cycle_limit, bool) or not isinstance(cycle_limit, int) or not 1 <= cycle_limit <= 100000:
        raise _mm.ModuleError("invalid_cycle_limit", "cycle_limit must be an integer in 1..100000")
    if start_mode not in {"baseline", "resume"} or (start_mode == "baseline" and checkpoint) or (start_mode == "resume" and baseline):
        raise _mm.ModuleError("invalid_start_mode", "Use baseline with a material SAV, or resume with a registered checkpoint")
    branch = _mm.BRANCHES[branch_key]
    official = catalog()[branch["case_id"]]
    source = Path(official["work"])
    root = _mm._clean_path(work_dir, "work_dir")
    if any(root == Path(s["work"]).resolve() or Path(s["work"]).resolve() in root.parents for s in catalog().values()):
        raise _mm.ModuleError("protected_output", "Module runs cannot write inside an official case work directory")
    document, assembly = _mm.consume(case_id, dimension)
    entry = document["entries"][dimension]
    if entry["product"] != "pfc2d":
        raise _mm.ModuleError("product_mismatch", "The executable adapter is PFC2D only")
    files = {f["file"]: f for f in entry["dat_files"]}
    for stage, selected in (("stage_3_bonding", branch["material_file"]), ("stage_4_loading", branch["test_file"])):
        if selected not in entry["code_stages"][stage]["file"] or selected not in files:
            raise _mm.ModuleError("branch_source_missing", "Descriptor does not select the registered branch source: " + selected)
    dependencies = [_mm.MODULES / case_id / "modules.json", _mm.CONSUMER, _mm.SCHEMA]
    for name in [branch["material_file"], branch["test_file"], branch["project_name"]] + branch["helpers"]:
        path = source / name
        if name not in files or _mm.digest(path) != files[name]["sha256"]:
            raise _mm.ModuleError("official_source_changed", "Official source differs from descriptor: " + str(path))
        dependencies.append(path)
    stage_id = material + "_" + test
    selected_monitors = list(_mm.QUANTITIES) if monitors is None else monitors
    if not selected_monitors or len(set(selected_monitors)) != len(selected_monitors):
        raise _mm.ModuleError("invalid_monitors", "Monitor selection must be non-empty and unique")
    bindings = {}
    for key in selected_monitors:
        if key not in _mm.QUANTITIES:
            raise _mm.ModuleError("unsupported_monitor", "No source binding for " + key)
        card_key, output_key, history, fish, unit, sign, obj, component = _mm.QUANTITIES[key]
        card = entry["monitors"].get(card_key, {})
        if card.get("outputs", {}).get(output_key) != fish:
            raise _mm.ModuleError("monitor_source_changed", "Monitor descriptor no longer declares " + key)
        expected_file = "fracture.p2fis" if key == "bond_break_count" else "ss_wall.fis"
        declared_unit = card.get("units", {}).get(output_key, card.get("units", {}).get(fish))
        if card.get("source_file") != expected_file or {"dimensionless": "1"}.get(declared_unit, declared_unit) != unit:
            raise _mm.ModuleError("monitor_source_changed", "Monitor source/unit differs from the reviewed official binding: " + key)
        bindings[key] = {"history_name": history, "quantity": key, "component": component, "unit": unit,
                         "sign": sign, "object": obj, "stage": stage_id,
                         "source": str(source / card["source_file"]) + ":" + fish,
                         "source_details": {
                             "descriptor": str(_mm.MODULES / case_id / "modules.json"),
                             "pointer": "/entries/" + dimension + "/monitors/" + card_key,
                             "file": str(source / card["source_file"]), "fish": fish,
                             "definition": card["quantity"], "references": card["sources"]}}
    # Execution validation retains all three official histories; the request must declare its monitors explicitly.
    if set(bindings) != set(_mm.QUANTITIES):
        raise _mm.ModuleError("unsupported_monitor_selection", "The first UCS adapter requires stress, strain and bond_break_count")
    resume_state = None
    parent = None
    if start_mode == "resume":
        parent = _mm.load_plan(checkpoint or "", for_checkpoint=True)
        if any(parent["selection"][k] != v for k, v in zip(("case_id", "dimension", "material", "test"), branch_key)):
            raise _mm.ModuleError("checkpoint_mismatch", "Checkpoint branch differs from the requested branch")
        receipt = _mm.read_json(Path(parent["run_dir"]) / "solve-receipt.json")
        if receipt.get("state") == "completed" and receipt.get("initialized"):
            sav = Path(parent["checkpoint_path"])
        else:
            raise _mm.ModuleError("checkpoint_incomplete", "Resume needs a completed initialized checkpoint; failed task snapshots are preserved but not treated as completed")
        if _mm.digest(sav) != receipt["checkpoint_sha256"]:
            raise _mm.ModuleError("checkpoint_changed", "Checkpoint differs from its completed receipt")
        resume_state = receipt["after"]
    else:
        sav = _mm._clean_path(baseline or str(source / branch["baseline_name"]), "baseline")
        expected = official["pinned"].get(str(sav)) or next((v for k, v in official["pinned"].items() if Path(k).resolve() == sav), None)
        if sav != (source / branch["baseline_name"]).resolve() or not expected or _mm.digest(sav) != expected:
            raise _mm.ModuleError("unbound_baseline", "Baseline must be the registered unchanged 2D PB material SAV")
    from ..monitor_backend import HISTORY_READ_MAX_POINTS

    existing_points = sum(len(v["samples"]) for v in resume_state["histories"].values()) if resume_state else 0
    projected_points = existing_points + len(bindings) * (cycle_limit + 1)
    if projected_points > HISTORY_READ_MAX_POINTS:
        raise _mm.ModuleError("history_budget_exceeded", f"Projected cumulative samples {projected_points} exceed the monitor budget {HISTORY_READ_MAX_POINTS}; reduce cycle_limit")
    dependencies.append(sav)
    source_text = (source / branch["test_file"]).read_text(encoding="utf-8-sig")
    if source_text.count("model cycle 1000") != 1:
        raise _mm.ModuleError("initialization_boundary_changed", "Official UCS initialization boundary is ambiguous")
    initialization = source_text.split("model cycle 1000", 1)[0]
    # This is a source slice, never an invented reimplementation of the official loading initialization.
    if any(s not in initialization for s in ("[setup_wall]", "[track_init]", "fish history name '3' crack_num")):
        raise _mm.ModuleError("initialization_source_changed", "Official source no longer matches the reviewed adapter")
    run_id = uuid.uuid4().hex[:24]
    directory = root / ("module-run-" + run_id)
    directory.mkdir(parents=True, exist_ok=False)
    for name in branch["helpers"]:
        copied = directory / name
        shutil.copyfile(source / name, copied)
        dependencies.append(copied)
    request = _mm.default_plot(run_id) if plot is None else dict(plot)
    request["plot_name"] = "module_" + run_id  # Caller cannot overwrite an official or previous Plot.
    for curve in request.get("curves", []):
        if any(curve.get(axis) not in set(bindings) | {"step"} for axis in ("x", "y")):
            raise _mm.ModuleError("missing_quantity", "Plot curve requests a quantity outside the selected monitor binding")
        if curve.get("mode", "history") != "history":
            raise _mm.ModuleError("unsupported_plot_resource", "First runtime admission supports raw history Plot commands only")
    plan = {"schema_version": 1, "plan_id": run_id, "run_id": run_id, "case_id": case_id,
            "adapter": "official_recipe", "recipe_module": f"itasca_geolab.recipes.{case_id}",
            "work_dir": str(root), "run_dir": str(directory),
            "plan_path": str(directory / "plan.json"), "source_root": str(_mm.CHECKOUT / "src"),
            "product": "pfc2d", "stage_id": stage_id, "selection": dict(zip(("case_id", "dimension", "material", "test"), branch_key)),
            "start_mode": start_mode, "completion_policy": completion_policy, "cycle_limit": cycle_limit,
            "history_point_budget": HISTORY_READ_MAX_POINTS, "projected_history_points": projected_points,
            "baseline": str(sav), "resume_state": resume_state, "parent_plan_id": checkpoint,
            "resume_has_samples": bool(resume_state and all(v["samples"] for v in resume_state["histories"].values())),
            "parent_implementation_drift": parent.get("checkpoint_import_implementation_drift", []) if parent else [],
            "initialization_commands": initialization, "official_project": str(source / branch["project_name"]),
            "checkpoint_path": str(directory / "loading.sav"), "monitor_bindings": bindings,
            "plot_request": request, "assembly": assembly,
            "plot_context": {"product": "pfc2d", "dimension": "2d", "version": "9.0", "assembly": assembly,
                             "assembly_source": str(_mm.MODULES / case_id / "modules.json") + "#/entries/" + dimension + "/plots/" + branch["plot_key"],
                             "source_plot": {"name": assembly["identity"]["official_name"], "available": True,
                                             "source": str(source / branch["project_name"])},
                             "objects": {"ball": {"family": "ball", "stage": stage_id, "available": True,
                                                       "source": str(source / branch["material_file"])},
                                         "fracture": {"family": "fracture", "stage": stage_id, "available": True,
                                                    "source": str(source / "fracture.p2fis")}}},
            "solve_script": str(directory / "module-solve.py"), "render_script": str(directory / "module-render.py"),
            "evidence_status": "planned", "result_kind": "finite_cycle_runtime_validation"}
    _mm.module_engine._write(Path(plan["plan_path"]), plan)
    _mm.module_engine._write(root / "plan.json", plan)
    for phase in ("solve", "render"):
        Path(plan[phase + "_script"]).write_text(_mm.generated_entry(plan, phase), encoding="utf-8")
    dependencies += [Path(__file__), Path(_mm.module_engine.__file__), Path(__file__).resolve().parents[1].joinpath("module_runtime.py"),
                     Path(__file__).resolve().parents[1].joinpath("gui_plot.py"),
                     Path(__file__).resolve().parents[1].joinpath("plot_composition.py"),
                     Path(__file__).resolve().parents[1].joinpath("native_plot_verification.py"), Path(__file__).resolve().parents[1].joinpath("plot_style_contract.py"), Path(__file__).resolve().parents[1].joinpath("semantic_selection.py"), Path(__file__).resolve().parents[1].joinpath("workflow_recovery.py")]
    pins = {str(p.resolve()): _mm.digest(p) for p in dependencies}
    _mm.REGISTRY.mkdir(parents=True, exist_ok=True)
    _mm.module_engine._write(_mm.REGISTRY / (run_id + ".json"), {"plan_path": plan["plan_path"],
                          "plan_sha256": _mm.digest(Path(plan["plan_path"])), "pins": pins})
    return plan


def admission(path: Path | None, text: str, *, reserve_hops: bool) -> dict | None:
    """Recognize only server-registered generated entries. Never fall through as generic code."""
    marker = re.search(r"(?m)^# itasca-module-plan:([a-f0-9]{24})\r?$", text)
    module_like = marker or "itasca_geolab.module_engine" in text or "itasca_personal.module_engine" in text or (path and path.name in {"module-solve.py", "module-render.py"})
    if not module_like:
        return None
    if path is None or marker is None:
        raise _mm.ModuleError("unregistered_module_entry", "Submit the registered module entry_script")
    variant_marker = re.search(r"(?m)^# itasca-module-render:([a-z0-9_]+)\r?$", text)
    composition_marker = re.search(r"(?m)^# itasca-module-composition:([a-f0-9]{24})\r?$", text)
    variant = None
    if composition_marker:
        plan, variant = _mm.load_composition(marker.group(1), composition_marker.group(1))
    elif variant_marker:
        plan, variant = _mm.load_render_variant(marker.group(1), variant_marker.group(1))
    else:
        plan = _mm.load_plan(marker.group(1))
    from ..case_workflow import _check_product, reserve

    _check_product("module:" + plan["plan_id"], plan)
    if variant:
        phase = "render" if path.resolve() == Path(variant["entry_script"]).resolve() else None
    else:
        phase = next((p for p in ("solve", "render", "restore_import") if plan.get(p + "_script") and path.resolve() == Path(plan[p + "_script"]).resolve()), None)
    if phase is None:
        raise _mm.ModuleError("entry_mismatch", "Entry path differs from its registered module plan")
    if phase == "restore_import":
        if plan.get("adapter") not in {"softbonded", "rocktesting3d"} or plan.get("code_stage") != "restore_import" or text.replace("\r\n", "\n") != _mm.generated_entry(plan, phase).replace("\r\n", "\n"):
            raise _mm.ModuleError("entry_mismatch", "Restore stage must be the exact registered SoftBonded entry")
    if phase in {"solve", "restore_import"} and plan.get("active_binding_id"):
        raise _mm.ModuleError("render_binding_scope", "Reviewed implementation binding is render-only; a new solve requires a new plan")
    result = {"kind": "module", "phase": "module_" + phase, "module_phase": phase,
              "plan_id": plan["plan_id"], "run_id": plan["run_id"], "product": plan["product"],
              "start_mode": plan["start_mode"],
              "resume_requires_fresh_instance": phase == "solve" and plan["start_mode"] == "resume" and plan.get("code_stage") != "loading_stop",
              "receipt_path": str(Path(plan["run_dir"]) / ("import-receipt.json" if phase == "restore_import" else phase + "-receipt.json"))}
    if plan.get("code_stage") in {"loading_stop", "bond_break_window"}:
        result.update(code_stage=plan["code_stage"], entry_script=str(path.resolve()), stage_id=plan["stage_id"], checkpoint_target=plan["checkpoint_path"],
                      resume_same_instance=plan.get("resume_proof") if phase == "solve" and plan["start_mode"] == "resume" else None,
                      resume_native_attached=(phase == "solve" and plan["start_mode"] == "resume"
                          and plan.get("code_stage") == "loading_stop"
                          and plan.get("collector_kind") == "native_fish_fracture_payload_v1"))
    if phase == "restore_import":
        result.update(checkpoint_generation=plan["import_checkpoint_sha256"], checkpoint_source=plan["checkpoint_path"],
                      entry_script=plan["restore_import_script"], stage_id=plan["stage_id"])
    if variant:
        result.update(preset_id=variant["preset_id"], receipt_path=variant["receipt_path"],
                      evidence_kind=variant["requirements"]["evidence_kind"] if variant.get("request_id") else variant["request"]["preset"]["evidence_kind"])
        if variant.get("request_id"):
            result["request_id"] = variant["request_id"]
    if phase == "render":
        receipt = _mm.read_json(_mm.completed_receipt_path(plan))
        sav = Path(plan["checkpoint_path"])
        if receipt.get("state") != "completed" or _mm.digest(sav) != receipt.get("checkpoint_sha256"):
            raise _mm.ModuleError("checkpoint_incomplete", "Render needs this plan's completed unchanged checkpoint")
        # Stable identity: changing run/Plot names cannot reset a snapshot's rendering budget.
        selection = plan["selection"]
        case = "module:" + ":".join(selection[k] for k in ("case_id", "dimension", "material", "test"))
        figure = variant["ttl_figure"] if variant and variant.get("request_id") else "monitor-composition"
        repair_budget = variant.get("single_repair") if variant else None
        if repair_budget and repair_budget.get("budget_mode") == "remaining_normal_attempt":
            repair_budget = None
        entry_retry = (variant.get("single_repair") or {}).get("entry_retry") if variant else None
        if entry_retry:
            result["reservations"] = reuse_entry_failure_reservation(entry_retry, consume=reserve_hops)
        else:
            result["reservations"] = reserve(case, [(figure, _mm.digest(sav))], consume=reserve_hops,
                                              single_repair=repair_budget)
    return result


def authorize_render_entry_retry(plan_id,request_id,*,authorization_ref,failed_job_receipt,failed_task_id):
    """One retry of an unentered render, reusing its already-consumed hop2."""
    plan=_mm.load_plan(plan_id,for_checkpoint=True)
    path=_mm._composition_path(plan_id,request_id);config=_mm.read_json(path)
    repair_path=path.with_suffix(".repair.json");repair=_mm.read_json(repair_path)
    retry_path=path.with_suffix(".entry-retry.json")
    if retry_path.exists(): raise _mm.ModuleError("entry_retry_exists","This repair already has its one entry-failure retry")
    if not Path(authorization_ref).is_file(): raise _mm.ModuleError("entry_retry_authorization","Need explicit entry-failure recovery authorization")
    job=_mm.read_json(Path(failed_job_receipt));admitted=job.get("case_workflow",{})
    status=job.get("steps",{}).get("status",{})
    stage=Path(config["receipt_path"]);old_stage=Path(repair["archive"])/"render-receipt.json"
    expected="Remaining normal attempt requires the same case and explicit completed-render review"
    reservations=admitted.get("reservations",[])
    if (job.get("state")!="failed" or job.get("result_completed") or job.get("task_id")!=failed_task_id
            or status.get("status")!="failed" or expected not in status.get("message","")
            or admitted.get("plan_id")!=plan_id or admitted.get("request_id")!=request_id
            or Path(admitted.get("entry_script","")).resolve()!=Path(config["entry_script"]).resolve()
            or repair.get("budget_mode")!="remaining_normal_attempt" or repair.get("extra_attempts")!=0
            or _mm.digest(stage)!=_mm.digest(old_stage) or len(reservations)!=1 or reservations[0].get("hop")!=2
            or reservations[0].get("figure")!=config["ttl_figure"]
            or reservations[0].get("generation")!=config["checkpoint_sha256"]
            or _mm.digest(Path(plan["checkpoint_path"]))!=config["checkpoint_sha256"]):
        raise _mm.ModuleError("entry_retry_unproven","Need exact unentered compatibility failure, unchanged stage and already-reserved hop2")
    archive=Path(config["directory"])/("entry-failed-"+failed_task_id);archive.mkdir(exist_ok=False)
    archived=archive/"job-run.json";shutil.copyfile(failed_job_receipt,archived)
    shutil.copyfile(stage,archive/"unchanged-render-receipt.json")
    binding=dict(plan_id=plan_id,request_id=request_id,variant_sha256=_mm.digest(path),repair_sha256=_mm.digest(repair_path),
        generation=config["checkpoint_sha256"],authorization_ref=authorization_ref,archived_job=str(archived),
        archived_job_sha256=_mm.digest(archived),source_stage=str(stage),source_stage_sha256=_mm.digest(stage),
        source_task_id=failed_task_id,reservations=reservations,case=repair["case"],
        pins={name:_mm.digest(Path(name)) for name in config["pins"]},used_path=str(retry_path.with_suffix(".used.json")),
        budget_effect="reuse_already_reserved_hop2_once_no_refund_no_extra_hop")
    _mm.module_engine._write(retry_path,binding)
    return binding


def reuse_entry_failure_reservation(retry,*,consume):
    """Keep the ledger at hop2; durable local consumption prevents another use."""
    import sqlite3
    from .. import case_workflow
    used=Path(retry["used_path"])
    if used.exists(): raise _mm.ModuleError("entry_retry_consumed","The single entry-failure retry was already submitted")
    if _mm.digest(Path(retry["source_stage"]))!=retry["source_stage_sha256"]:
        raise _mm.ModuleError("entry_retry_stage_changed","Render stage changed before this entry-failure retry")
    reservation=retry["reservations"][0]
    with sqlite3.connect(str(case_workflow.STATE), timeout=15.0) as db:
        db.execute("PRAGMA busy_timeout=5000;")
        row=db.execute("SELECT hops FROM attempts WHERE case_id=? AND figure=? AND generation=?",
            (retry["case"],reservation["figure"],reservation["generation"])).fetchone()
    if row is None or row[0]!=2: raise _mm.ModuleError("entry_retry_budget_changed","The original hop2 ledger must remain unchanged")
    if consume:
        with used.open("x",encoding="utf-8") as stream:
            json.dump(dict(source_task_id=retry["source_task_id"],reservation=reservation,submitted_once=True),stream)
    return [{**reservation,"reused_after_unentered_task":retry["source_task_id"]}]
