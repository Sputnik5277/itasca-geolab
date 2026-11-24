"""One source-bound SoftBonded restore stage and its native PFC3D rendering."""

from __future__ import annotations

import copy
import io
import os
import re
import uuid
from pathlib import Path


def validate_restore_proof(result, admission, script, submitted, terminal, instance, task_id):
    """Bind engine boundaries to the independently admitted source and own task."""
    window = terminal.get("data") or {}
    submitted_data = submitted.get("data") or {}
    actual_instance = terminal.get("bridge_instance") or {}
    progress = result.get("progress") or []
    generation = admission.get("checkpoint_generation")
    source = admission.get("checkpoint_source")
    entry = admission.get("entry_script")
    restored = [r for r in progress if r.get("stage") == "model_restore.enter"]

    def same_path(left, right):
        return bool(left and right) and Path(left).resolve() == Path(right).resolve()

    if (
        not generation
        or not source
        or not entry
        or not task_id
        or submitted_data.get("task_id") != task_id
        or window.get("task_id") != task_id
        or terminal.get("status") != "completed"
        or actual_instance.get("instance_id") != instance.get("instance_id")
        or not instance.get("instance_id")
        or actual_instance.get("pid", instance.get("pid")) != instance.get("pid")
        or result.get("engine_pid") != instance.get("pid")
        or result.get("run_id") != admission.get("run_id")
        or result.get("stage_id") != admission.get("stage_id")
        or result.get("phase") != "restore_import"
        or result.get("code_stage") != "restore_import"
        or result.get("state") != "completed"
        or result.get("validated_import") is not True
        or result.get("checkpoint_generation") != generation
        or result.get("checkpoint_sha256") != generation
        or not same_path(script, entry)
        or not same_path(window.get("entry_script"), entry)
        or not same_path(result.get("checkpoint"), source)
        or len(restored) != 1
        or restored[0].get("generation") != generation
        or not same_path(restored[0].get("source"), source)
        or not progress
        or not all(
            window.get("start_time", float("inf")) <= r.get("utc_epoch", -1) <= window.get("end_time", -1)
            for r in progress
        )
    ):
        raise ValueError("Restore proof differs from own task/instance/entry/stage/source/generation/window")
    return {
        "plan_id": admission["plan_id"],
        "run_id": admission["run_id"],
        "task_id": task_id,
        "instance_id": instance["instance_id"],
        "engine_pid": instance["pid"],
        "generation": generation,
        "source": str(Path(source).resolve()),
        "entry_script": str(Path(entry).resolve()),
        "start_time": window["start_time"],
        "end_time": window["end_time"],
    }


def merge_groups(plan, groups):
    from .softbonded_adapter import validate_state

    expected = [{"softbonded.stress." + axis, "softbonded.strain." + axis} for axis in ("xx", "yy", "zz")]
    if len(groups) != 3 or [set(g.get("histories", {})) for g in groups] != expected:
        raise ValueError("Need the three exact XX/YY/ZZ pair groups")
    variable = {"histories", "quantity_ids", "observed_points", "registration_evidence"}
    identity = {k: v for k, v in groups[0].items() if k not in variable}
    if any({k: v for k, v in g.items() if k not in variable} != identity for g in groups[1:]):
        raise ValueError("Read groups disagree in instance/cycle/domain/reference identity")
    merged = copy.deepcopy(groups[0])
    merged["histories"] = {key: value for group in groups for key, value in group["histories"].items()}
    merged["quantity_ids"] = list(merged["histories"])
    merged["observed_points"] = sum(g["observed_points"] for g in groups)
    merged["group_receipts"] = [
        {
            "quantity_ids": g["quantity_ids"],
            "observed_points": g["observed_points"],
            "engine_pid": g["engine_pid"],
            "cycle": g["cycle"],
            "registration_evidence": g.get("registration_evidence"),
        }
        for g in groups
    ]
    validate_state(merged, plan)
    return merged


def state(engine, plan, require_nonempty=True):
    if plan.get("adapter") == "rocktesting3d":
        from .rocktesting_adapter import state as read_rocktesting
        return read_rocktesting(engine, plan, require_nonempty=require_nonempty)
    from .softbonded_adapter import state as read_group

    groups = [
        read_group(engine, plan, ["softbonded.stress." + a, "softbonded.strain." + a]) for a in ("xx", "yy", "zz")
    ]
    return merge_groups(plan, groups)


def validate_reuse(current, checkpoint, pid, instance_id=None):
    """Fail closed on current-state reuse; this guard never restores a model."""
    from .rocktesting_adapter import checkpoint_proof
    proof = checkpoint_proof(checkpoint)
    if (not proof.get("instance_id") or pid != proof.get("engine_pid")
            or (instance_id is not None and instance_id != proof["instance_id"])
            or current != checkpoint.get("after")):
        raise ValueError("Current state/instance differs from the certified checkpoint; no restore fallback")


def build_plan(*, checkpoint_path, source_branch, work_dir, _adapter_id="softbonded", _loading_source_plan=None):
    from . import module_engine as engine
    from . import module_manifest as manifest
    from . import softbonded_adapter as adapter
    from .official_plots import decode_project_plots

    rock = _adapter_id == "rocktesting3d"
    if rock:
        from . import rocktesting_adapter as adapter
    elif _adapter_id != "softbonded":
        raise manifest.ModuleError("unsupported_branch", "Unknown final checkpoint adapter")
    if source_branch != (adapter.BRANCH if rock else "triax-p10000"):
        raise manifest.ModuleError("unsupported_branch", "Only the reviewed SoftBonded final branch is supported")
    checkpoint = manifest._clean_path(checkpoint_path, "source_checkpoint")
    root = manifest._clean_path(work_dir, "work_dir")
    if not checkpoint.is_file() or checkpoint.suffix.lower() != ".sav":
        raise manifest.ModuleError("import_source_missing", "A real existing SoftBonded SAV is required")
    loading_receipt = None
    if _loading_source_plan is not None:
        if not rock:
            raise manifest.ModuleError("unsupported_branch", "Only the 3D RockTesting loading source supports this migration")
        loading_receipt = adapter.validate_loading_checkpoint(checkpoint, _loading_source_plan)
    elif rock:
        adapter.validate_checkpoint(checkpoint)
    document = adapter.sources()
    official = Path(document["official_root"])
    if root == checkpoint.parent or root == official or official in root.parents:
        raise manifest.ModuleError("protected_output", "Use an isolated module output directory")
    original_project = official / ("rock_testing.prj" if rock else "SoftBonded.prj")
    decoded = decode_project_plots(str(original_project))
    system = next(p for p in decoded["plots"] if p["name"] == "system" and not p.get("error"))
    if not system.get("view") or not system.get("items"):
        raise manifest.ModuleError("source_plot_missing", "Native 3D system camera/items are required")
    run_id = uuid.uuid4().hex[:24]
    run = root / (("module-rocktesting3d-" if rock else "module-softbonded-") + run_id)
    run.mkdir(parents=True, exist_ok=False)
    import shutil

    dependencies = [checkpoint, original_project, Path(adapter.__file__), adapter.SOURCES]
    for file in official.iterdir():
        if file.is_file() and file.suffix.lower() in {".dat", ".fis", ".p3fis", ".prj"}:
            copied = run / file.name
            shutil.copyfile(file, copied)
            dependencies.extend((file, copied))
    bindings = adapter.monitor_bindings(source_branch)
    profile = document["profiles"][source_branch]
    assembly = {
        "dimension": "3d",
        "identity": {"official_name": "system"},
        "camera": system["view"],
        "source_item_count": system["items"],
        "native_item_kinds": system["item_kinds"],
    }
    plan = {
        "schema_version": 1,
        "adapter": _adapter_id,
        "code_stage": "restore_import",
        "origin": "imported_checkpoint",
        "plan_id": run_id,
        "run_id": run_id,
        "run_dir": str(run),
        "plan_path": str(run / "plan.json"),
        "source_root": str(manifest.CHECKOUT / "src"),
        "product": "pfc3d",
        "stage_id": profile["stage"],
        "source_branch": source_branch,
        "selection": ({"case_id": "rocktesting", "dimension": "3d", "material": "parallel_bonded", "test": "ucs"} if rock else
                      {"case_id": "softbonded", "dimension": "3d", "material": "soft_bonded", "test": "triax-p10000"}),
        "start_mode": "import",
        "completion_policy": "restore_import_only",
        "cycle_limit": 0,
        "checkpoint_path": str(checkpoint),
        "import_checkpoint_sha256": manifest.digest(checkpoint),
        "baseline": str(checkpoint),
        "official_project": str(run / original_project.name),
        "monitor_bindings": bindings,
        "assembly": assembly,
        "plot_request": {
            "schema_version": 2,
            "plot_name": "softbonded_" + run_id,
            "model": {"items": ["native_system"]},
            "panels": [
                {
                    "id": "axial",
                    "curves": [
                        {"id": "zz", "x": "softbonded.strain.zz", "y": "softbonded.stress.zz", "mode": "history"}
                    ],
                }
            ],
        },
        "plot_context": {
            "product": "pfc3d",
            "dimension": "3d",
            "version": "9.0",
            "assembly": assembly,
            "assembly_source": str(original_project) + "#system",
            "source_plot": {"name": "system", "available": True, "source": str(original_project)},
        },
        "solve_script": "",
        "restore_import_script": str(run / "module-restore-import.py"),
        "render_script": str(run / "module-render.py"),
        "evidence_status": "planned",
        "result_kind": "existing_final_checkpoint_restore",
        "history_point_budget": 50000,
    }
    if rock:
        plan["plot_context"]["native_source_profile"] = adapter.PROFILE
        plan["plot_request"] = {"schema_version": 2, "model": {"items": ["native_system"]},
            "panels": [{"id": "stress", "curves": [{"id": "stress", "x": "axial_strain", "y": "axial_stress", "mode": "history"}]}]}
    if loading_receipt is not None:
        plan.update(loading_trial_restore=True, loading_origin_plan=_loading_source_plan["plan_id"],
                    loading_origin_state=loading_receipt["after"], loading_origin_proof=loading_receipt["tracked_execution_proof"],
                    loading_origin_ledger=loading_receipt["loading_ledger"],
                    result_kind="completed_loading_checkpoint_restore")
        dependencies.extend((Path(_loading_source_plan["plan_path"]), manifest.completed_receipt_path(_loading_source_plan)))
    engine._write(run / "source-system.json", system)
    engine._write(Path(plan["plan_path"]), plan)
    for phase in ("restore_import", "render"):
        Path(plan[phase + "_script"]).write_text(manifest.generated_entry(plan, phase), encoding="utf-8")
    for name in (
        "module_manifest",
        "module_runtime",
        "module_engine",
        "gui_job",
        "gui_plot",
        "module_capabilities",
        "semantic_selection",
        "softbonded_runtime",
        "softbonded_plot",
        "native_3d_plot",
        "rocktesting_adapter",
        "native_plot_layout",
        "plot_composition",
        "native_plot_verification",
        "plot_style_contract",
        "workflow_recovery",
    ):
        dependencies.append(Path(__file__).with_name(name + ".py"))
    manifest.REGISTRY.mkdir(parents=True, exist_ok=True)
    engine._write(
        manifest.REGISTRY / (run_id + ".json"),
        {
            "plan_path": plan["plan_path"],
            "plan_sha256": manifest.digest(Path(plan["plan_path"])),
            "pins": {str(p.resolve()): manifest.digest(p) for p in dependencies},
        },
    )
    return plan


def _registry(engine, root, bindings):
    from itasca_mcp_bridge.utils.command_log import capture_engine_console

    sink = io.StringIO()
    with capture_engine_console(sink, str(root / "history-registry")):
        engine.command("history list")
    output = sink.getvalue()
    (root / "history-list.txt").write_text(output, encoding="utf-8")
    labels = dict(re.findall(r"(?m)^\s*\d+\s+(\w+)\s+(\w+)(?:\(\))?\s+\(FISH\)", output))
    for bound in bindings.values():
        name = bound["history_name"]
        if labels.get(name) != bound.get("source_details", {}).get("fish", name):
            raise ValueError("Native registry does not bind the declared function: " + name)
    return {"labels": labels, "source": str(root / "history-list.txt")}


def execute(plan, phase, variant_path=None):
    import itasca as it

    from . import gui_plot
    from . import module_engine as engine
    from . import module_manifest as manifest
    from .workflow_recovery import safe_recovery, stage_recovery

    if phase not in {"restore_import", "render"} or (phase == "render" and not variant_path):
        raise ValueError("SoftBonded supports only tracked restore/import and explicit composition render")
    variant = manifest.read_json(Path(variant_path)) if variant_path else None
    if variant and variant.get("request_id"):
        # Resolve validated effective repair metadata, not only the frozen file.
        _, variant = manifest.load_composition(plan["plan_id"], variant["request_id"])
    directory = Path(variant["directory"] if variant else plan["run_dir"])
    if plan.get("code_stage") in {"loading_stop", "adopt_current"}:
        _, certified = manifest.completed_checkpoint(plan)
        plan = {**plan, "import_checkpoint_sha256": certified["checkpoint_sha256"]}
    receipt_path = directory / ("render-receipt.json" if variant else "import-receipt.json")
    receipt = {
        "run_id": plan["run_id"],
        "stage_id": plan["stage_id"],
        "source_branch": plan["source_branch"],
        "phase": phase,
        "state": "running",
        "engine_pid": os.getpid(),
        "request_id": variant.get("request_id") if variant else None,
        "preset_id": None,
        "checkpoint_generation": plan["import_checkpoint_sha256"],
        "solve_or_cycle_submitted": False,
        "initialization_performed": False,
        "code_stage": "restore_import" if variant is None else "render",
    }

    def mark(stage, **details):
        engine._progress(receipt_path, receipt, stage, **details)

    old_cwd = os.getcwd()
    try:
        os.chdir(directory)
        mark("python_reset_policy.enter")
        it.command("python-reset-state false")
        if variant is None:
            mark("project_restore.enter", source=plan["official_project"])
            it.command("project restore " + engine._quote(plan["official_project"]))
            gui_plot.present_engine_plot(it, "MCP Live Model", "ball", require_model=False)
            mark("project_restore.done")
            mark("model_restore.enter", source=plan["checkpoint_path"], generation=plan["import_checkpoint_sha256"])
            it.command("model restore " + engine._quote(plan["checkpoint_path"]))
            mark("model_restore.done")
            if plan.get("adapter") == "rocktesting3d":
                it.command("plot 'system' item modify 1 axis-y label '轴向应力 σzz（Pa，压正显示）'")
                it.command("plot 'system' item modify 1 axis-x label '轴向应变 εzz（压正显示）'")
            shown = gui_plot.present_engine_plot(it, "system", "ball", require_model=True)
            mark("restored_model.presented")
        else:
            _, base = manifest.completed_checkpoint(plan)
            from .rocktesting_adapter import checkpoint_proof
            if os.getpid() != checkpoint_proof(base)["engine_pid"]:
                raise ValueError("Current engine differs from the certified instance; no restore fallback")
            receipt.update(model_restore_submitted=False, project_restore_submitted=False)
            mark("reuse_current.enter", generation=base["checkpoint_sha256"])
        if engine._digest(plan["checkpoint_path"]) != plan["import_checkpoint_sha256"]:
            raise ValueError("Bound source SAV generation changed")
        mark("registry.enter")
        receipt["native_history_registry"] = _registry(it, directory, plan["monitor_bindings"])
        mark("registry.done")
        mark("read_groups.enter")
        current = state(it, plan)
        if plan.get("loading_trial_restore") and plan.get("code_stage") != "adopt_current":
            from .rocktesting_adapter import validate_loading_migration
            receipt["source_checkpoint_migration"] = validate_loading_migration(current, plan["loading_origin_state"])
            receipt["source_checkpoint_migration"].update(source_plan_id=plan["loading_origin_plan"],
                source_task_proof=plan["loading_origin_proof"], solve_or_cycle_submitted=False,
                initialization_performed=False)
        receipt["group_receipts"] = current["group_receipts"]
        mark("read_groups.done", cycle=current["cycle"])
        if variant is None:
            if plan.get("adapter") == "rocktesting3d":
                baseline_path = directory / "authenticated-source-system.p3dat"
                it.command("plot 'system' export datafile filename " + engine._quote(baseline_path))
                receipt["source_plot_baseline"] = {"path": str(baseline_path), "sha256": engine._digest(baseline_path)}
            receipt.update(
                after=current,
                checkpoint=plan["checkpoint_path"],
                checkpoint_sha256=plan["import_checkpoint_sha256"],
                validated_import=True,
                origin="existing_checkpoint",
                live_plot={"presentation": shown},
            )
        else:
            validate_reuse(current, base, os.getpid())
            mark("reuse_current.verified", cycle=current["cycle"])
            source_native_path = directory / "source-system.p3dat"
            it.command("plot 'system' export datafile filename " + engine._quote(source_native_path))
            baseline = variant.get("source_plot_baseline") or (base.get("source_plot_baseline") if plan.get("adapter") == "rocktesting3d" else None)
            reviewed_source_native = None
            if variant["request"].get("layout", {}).get("kind") in {"native_3d_bands", "native_3d_slots"}:
                if not baseline and variant.get("single_repair"):
                    scope_path = Path(variant["single_repair"]["authorization_ref"])
                    baseline = manifest.read_json(scope_path).get("source_plot_baseline")
                if not baseline or engine._digest(baseline["path"]) != baseline["sha256"]:
                    raise ValueError("Authenticated source Plot baseline is missing or changed")
                reviewed_source_native = Path(baseline["path"]).read_text(encoding="utf-8-sig")
            context = {
                **plan["plot_context"],
                "stage": plan["stage_id"],
                "run_id": plan["run_id"],
                "cycle": current["cycle"],
                "bindings": {k: current["histories"][k] for k in variant["capabilities"]},
                "source_native": source_native_path.read_text(encoding="utf-8-sig"),
                "reviewed_source_native": reviewed_source_native,
            }
            from .native_3d_plot import compile_composition

            request = variant["request"]
            table_names = [request["plot_name"] + "_" + key for key in variant["requirements"]["table_curve_ids"]]
            if table_names and not variant.get("allow_table_write"):
                raise ValueError("Converted Table snapshots require the registered render-only capability")
            for table_name in table_names:
                if not engine._table_absent(it, table_name, directory):
                    raise ValueError("Refusing to overwrite an existing Table snapshot")
            context["existing_table_names"] = []
            engine._write(directory / "render-plot-input.json", {"request": request, "context": context})
            compiled = compile_composition(request, context, profile=("rocktesting_3d_pb_ucs" if plan.get("adapter") == "rocktesting3d" else "softbonded"))
            engine._write(directory / "render-plot-compiled.json", compiled)
            mark("composition.enter")
            for command in compiled["commands"]:
                it.command(command)
            numeric_plan = {**plan, "run_dir": str(directory), "plot_request": request}
            receipt["table_numeric_verification"] = engine._verify_composition_values(
                it, numeric_plan, context["bindings"], compiled, table_names)
            presented = gui_plot.present_engine_plot(it, request["plot_name"], "ball", require_model=True)
            image, native = directory / "composition.png", directory / "composition.p3dat"
            width, height = request.get("canvas_size", [2400, 1600])
            it.command(
                f"plot {engine._quote(request['plot_name'])} export bitmap filename {engine._quote(image)} size {width} {height}"
            )
            it.command(f"plot {engine._quote(request['plot_name'])} export datafile filename {engine._quote(native)}")
            if not all(p.is_file() and p.stat().st_size for p in (image, native)):
                raise ValueError("Native 3D exports are missing")
            after = state(it, plan)
            if current != after:
                raise ValueError("Physical state changed during current-state rendering")
            receipt.update(
                before=current,
                after=after,
                state_unchanged=True,
                exports=[str(image), str(native)],
                composition={
                    "input": str(directory / "render-plot-input.json"),
                    "compiled": str(directory / "render-plot-compiled.json"),
                    "presentation": presented,
                },
            )
            render_plan = {
                **plan,
                "run_dir": str(directory),
                "plot_request": request,
                "render_request_id": variant["request_id"],
                "render_preset_id": None,
            }
            receipt["artifact_verification"] = engine._verify_render_artifact(
                render_plan, receipt["composition"], native, base
            )
        receipt["state"] = "completed"
        receipt["recovery"] = safe_recovery(
            stage_recovery,
            receipt,
            identity={
                "plan_id": plan["plan_id"],
                "request_id": receipt["request_id"],
                "generation": plan["import_checkpoint_sha256"],
            },
            receipt_ref=str(receipt_path),
        )
        mark("completed")
        print("MODULE_RESULT " + str(receipt_path))
    except Exception as exc:
        receipt.update(state="failed", error=str(exc))
        engine._write(receipt_path, receipt)
        raise
    finally:
        os.chdir(old_cwd)
