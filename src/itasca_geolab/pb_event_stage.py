"""Admitted fixed PB fixtures consume the shared event-window provider."""
from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path

from . import pb_event_provider as provider

PROFILE = "pb_event_probe_3d"


def build_plan(*, test, work_dir, cycle_limit, **options):
    from . import module_manifest as m, module_engine as e
    if test not in {"tension", "shear"} or isinstance(cycle_limit, bool) or not 1 <= cycle_limit <= 200:
        raise m.ModuleError("invalid_pb_probe", "Choose a fixed tension/shear fixture and 1..200 cycles")
    if any(options.get(k) for k in ("baseline", "checkpoint", "monitors", "plot", "preset_id")) or options.get("start_mode", "baseline") != "baseline":
        raise m.ModuleError("invalid_pb_probe", "Fixed PB probes cannot consume arbitrary SAV/code, resume or custom initialization")
    root = m._clean_path(work_dir, "work_dir")
    if str(root).lower().startswith((str(provider.OFFICIAL).split("/doc/")[0].lower(), str(m.CHECKOUT).lower())):
        raise m.ModuleError("protected_output", "PB probe outputs must be isolated")
    run_id = uuid.uuid4().hex[:24]
    directory = root / ("module-pb-events-" + test + "-" + run_id)
    directory.mkdir(parents=True, exist_ok=False)
    plan = {"schema_version": 1, "plan_id": run_id, "run_id": run_id, "adapter": "pb_event_probe",
        "code_stage": "bond_break_window", "stage_id": "pb_event_window_" + test, "source_branch": test,
        "selection": {"case_id": "rocktesting", "dimension": "3d", "material": "parallel_bonded", "test": test},
        "assembly": {"identity": {"fixture": "fixed_two_ball_parallel_bond_v1"}},
        "plot_context": {"assembly_source": str(Path(__file__)) + "#_fixture"},
        "product": "pfc3d", "start_mode": "baseline", "completion_policy": "first_bond_break",
        "run_dir": str(directory), "plan_path": str(directory / "plan.json"), "source_root": str(m.CHECKOUT / "src"),
        "cycle_limit": cycle_limit, "window_cycle_limit": cycle_limit - 1,
        "stage_clock_seconds": 30, "history_point_budget": 804, "event_budget": 16,
        "history_interval": 1, "checkpoint_path": str(directory / "pb-event-window.sav"),
        "event_window": {"window_id": uuid.uuid4().hex, "plan_id": run_id, "run_id": run_id,
                         "stage_id": "pb_event_window_" + test, "callback_schema": 1},
        "solve_script": str(directory / "module-solve.py"), "render_script": str(directory / "module-render.py"),
        "plot_request": {"schema_version": 2, "model": {"items": ["native_system"]},
          "layout": {"kind": "native_3d_bands", "columns": 1, "model_projection": "preserve_source"},
          "panels": [{"id": "pb_total", "axes": {"x_label": "计算步", "y_label": "本窗口断键总数"},
             "curves": [{"id": "total", "x": "step", "y": provider.KEYS[0], "mode": "history", "label": provider.LABELS[provider.KEYS[0]]}]},
             {"id": "pb_modes", "axes": {"x_label": "计算步", "y_label": "本窗口分类断键数"},
             "curves": [{"id": k, "x": "step", "y": k, "mode": "history", "label": provider.LABELS[k]} for k in provider.KEYS[1:]]}]},
        "evidence_status": "planned", "result_kind": "controlled_pb_event_contract_validation"}
    plan["monitor_bindings"] = provider.bindings(plan)
    e._write(Path(plan["plan_path"]), plan)
    for phase in ("solve", "render"):
        Path(plan[phase + "_script"]).write_text(m.generated_entry(plan, phase), encoding="utf-8")
    paths = [Path(__file__), Path(provider.__file__), Path(provider.OFFICIAL)]
    paths.extend(Path(__file__).with_name(name + ".py") for name in ("module_manifest", "module_engine", "module_runtime", "module_capabilities", "gui_job", "gui_plot", "native_3d_plot", "native_plot_layout", "native_plot_verification", "plot_composition", "plot_style_contract", "semantic_selection", "workflow_recovery"))
    m.REGISTRY.mkdir(parents=True, exist_ok=True)
    e._write(m.REGISTRY / (run_id + ".json"), {"plan_path": plan["plan_path"], "plan_sha256": m.digest(Path(plan["plan_path"])),
             "pins": {str(p.resolve()): m.digest(p) for p in paths}})
    return plan


def state(engine, plan, require_nonempty=True):
    from .module_engine import _samples
    before = int(engine.cycle())
    packet = provider.read_closed(engine, plan)
    balls = sorted([[b.id(), *list(b.pos()), *list(b.vel()), float(b.radius())] for b in engine.ball.list()])
    if len(balls) != 2 or [b[0] for b in balls] != [1, 2] or list(engine.wall.list()):
        raise ValueError("PB fixed fixture identity differs")
    histories = _samples(engine, plan, require_nonempty=require_nonempty)
    if sum(len(h["samples"]) for h in histories.values()) > plan["history_point_budget"]:
        raise ValueError("PB history budget exceeded")
    for key, binding in histories.items():
        if binding["samples"] and binding["samples"][-1][1] != packet["counts"][key]:
            raise ValueError("PB history final count differs from the captured callback")
    if int(engine.cycle()) != before:
        raise ValueError("PB model advanced during observation")
    return {"cycle": before, "engine_pid": os.getpid(), "dimension": "3d", "balls": balls, "ball_count": 2,
            "walls": [], "event_window": packet, "histories": histories, "quantity_ids": list(histories),
            "observed_points": sum(len(h["samples"]) for h in histories.values()), "cycle_before": before, "cycle_after": before}


def validate_execution_proof(result, admission, script, submitted, terminal, instance, task_id):
    from .module_manifest import digest
    window = terminal.get("data") or {}
    observed = terminal.get("bridge_instance") or {}
    progress = result.get("progress") or []
    if (result.get("state") != "completed" or result.get("phase") != "solve" or result.get("initialized") is not True
        or result.get("run_id") != admission["run_id"] or result.get("stage_id") != admission["stage_id"]
        or not instance.get("instance_id") or observed.get("instance_id") != instance["instance_id"]
        or result.get("engine_pid") != instance["pid"] or window.get("task_id") != task_id
        or submitted.get("data", {}).get("task_id") != task_id or terminal.get("status") != "completed"
        or Path(script).resolve() != Path(window.get("entry_script", "")).resolve()
        or Path(script).resolve() != Path(admission["entry_script"]).resolve()
        or Path(result["checkpoint"]).resolve() != Path(admission["checkpoint_target"]).resolve()
        or digest(Path(result["checkpoint"])) != result["checkpoint_sha256"] or not progress
        or not all(window["start_time"] <= p["utc_epoch"] <= window["end_time"] for p in progress)):
        raise ValueError("PB probe lacks this exact task/window/instance/checkpoint proof")
    return {"plan_id": admission["plan_id"], "run_id": admission["run_id"], "task_id": task_id,
            "instance_id": instance["instance_id"], "engine_pid": instance["pid"], "phase": "solve",
            "generation": result["checkpoint_sha256"], "source": str(Path(result["checkpoint"]).resolve()),
            "entry_script": str(Path(script).resolve()), "start_time": window["start_time"], "end_time": window["end_time"]}


def _fixture(test):
    strength = "pb_ten 1000 pb_coh 1e9" if test == "tension" else "pb_ten 1e9 pb_coh 1000"
    velocity = "velocity-x 1" if test == "tension" else "velocity-y 1"
    return ("model new\nmodel large-strain on\nmodel domain extent -5 5\n"
        "contact cmat default model linearpbond property kn 1e6 ks 1e6 fric 0\n"
        "ball create id 1 radius 0.5 position -0.5 0 0\nball create id 2 radius 0.5 position 0.5 0 0\n"
        "ball attribute density 1000 damp 0\nball fix velocity spin\nmodel mechanical timestep fix 1e-4\n"
        "model cycle 1\ncontact method pb_deformability emod 1e6 kratio 1\n"
        "contact property " + strength + " pb_fa 0 pb_mcf 0\ncontact method bond gap 0.01\n"
        "ball attribute " + velocity + " range id 2\nhistory interval 1")


def execute(plan, phase, variant_path=None):
    import itasca as it
    from . import module_engine as e, gui_plot, module_manifest as m
    from .native_3d_plot import compile_composition
    root = Path(plan["run_dir"])
    variant = m.read_json(Path(variant_path)) if variant_path else None
    directory = Path(variant["directory"]) if variant else root
    receipt_path = directory / (phase + "-receipt.json")
    receipt = {"run_id": plan["run_id"], "stage_id": plan["stage_id"], "source_branch": plan["source_branch"],
               "phase": phase, "state": "running", "engine_pid": os.getpid(), "request_id": variant.get("request_id") if variant else None,
               "preset_id": None, "result_kind": plan["result_kind"]}
    def mark(stage, **details):
        e._progress(receipt_path, receipt, stage, **details)
    old = os.getcwd()
    collector = None
    try:
        os.chdir(directory)
        mark("stage.enter")
        it.command("python-reset-state false")
        if phase == "solve":
            mark("fixture.initialize")
            it.command(_fixture(plan["selection"]["test"]))
            if len(list(it.contact.list())) != 1 or next(iter(it.contact.list())).model() != "linearpbond":
                raise ValueError("Fixture did not create exactly one actual PB contact")
            try:
                it.command("plot 'system' current")
            except Exception as exc:
                if "failed to find plot" not in str(exc).lower():
                    raise
                it.command("plot create 'system'\nplot 'system' current")
            it.command("plot 'system' clear\nplot 'system' item create ball\nplot 'system' item create axes screen 10 10\nplot view reset")
            shown = gui_plot.present_engine_plot(it, "system", "ball", require_model=True)
            collector = provider.Window(it, plan["event_window"], event_budget=plan["event_budget"]).install()
            for key, binding in plan["monitor_bindings"].items():
                it.command("fish history name '" + binding["history_name"] + "' " + key)
            baseline = root / "authenticated-source-system.p3dat"
            it.command("plot 'system' export datafile filename " + e._quote(baseline))
            start = int(it.cycle())
            clock = time.monotonic()
            mark("window.cycles.enter", cycle=start)
            stop = "cycle_budget_exhausted"
            for _ in range(plan.get("window_cycle_limit", plan["cycle_limit"] - 1)):
                if time.monotonic() - clock >= plan["stage_clock_seconds"]:
                    stop = "clock_budget_exhausted"
                    break
                it.command("model cycle 1")
                collector.check_continuity()
                if collector.counts[provider.KEYS[0]]:
                    stop = "first_bond_break"
                    break
            packet = collector.close(stop)
            mark("window.closed", counts=packet["counts"], stop_reason=stop)
            expected = "tension" if plan["selection"]["test"] == "tension" else "shear"
            if (stop != "first_bond_break" or packet["counts"][provider.KEYS[0]] != 1
                    or packet["events"][0]["category"] != expected
                    or packet["events"][0].get("pb_state_at_callback") != (1 if expected == "tension" else 2)):
                raise ValueError("Controlled PB probe did not capture the expected real event and pb_state")
            after = state(it, plan)
            it.command("model save " + e._quote(plan["checkpoint_path"]))
            receipt.update(initialized=True, after=after, checkpoint=plan["checkpoint_path"],
                checkpoint_sha256=e._digest(plan["checkpoint_path"]), cycle_delta=int(it.cycle())-start,
                preparation_cycles=1, stop_reason=stop, elapsed_seconds=time.monotonic()-clock,
                source_plot_baseline={"path": str(baseline), "sha256": e._digest(baseline)}, live_plot={"presentation": shown})
        elif phase == "render":
            if not variant:
                raise ValueError("PB windows require an explicit registered shared composition")
            _, solved = m.completed_checkpoint(plan)
            current = state(it, plan)
            if current != solved["after"] or os.getpid() != solved["tracked_execution_proof"]["engine_pid"]:
                raise ValueError("PB render requires the same certified closed window; no restore fallback")
            source = directory / "source-system.p3dat"
            it.command("plot 'system' export datafile filename " + e._quote(source))
            baseline = solved["source_plot_baseline"]
            if e._digest(baseline["path"]) != baseline["sha256"]:
                raise ValueError("PB source Plot baseline changed")
            context = {"product": "pfc3d", "dimension": "3d", "version": "9.0", "stage": plan["stage_id"],
                "run_id": plan["run_id"], "cycle": current["cycle"], "native_source_profile": PROFILE,
                "assembly": {"dimension": "3d", "camera": {"source": "fixed_fixture_extent"}, "source_item_count": 2,
                             "native_item_kinds": [{"family": "ball"}, {"family": "unknown", "payload_keys": ["Axes"]}]},
                "source_plot": {"name": "system", "available": True, "source": str(baseline["path"])},
                "source_native": source.read_text(encoding="utf-8-sig"),
                "reviewed_source_native": Path(baseline["path"]).read_text(encoding="utf-8-sig"),
                "bindings": {k: current["histories"][k] for k in variant["capabilities"]}}
            request = variant["request"]
            e._write(directory / "render-plot-input.json", {"request": request, "context": context})
            compiled = compile_composition(request, context, profile=PROFILE)
            if compiled["resources"]["creates_tables"]:
                raise ValueError("PB fixture supports raw count histories only")
            e._write(directory / "render-plot-compiled.json", compiled)
            for command in compiled["commands"]:
                it.command(command)
            shown = gui_plot.present_engine_plot(it, request["plot_name"], "ball", require_model=True)
            image, native = directory / "composition.png", directory / "composition.p3dat"
            it.command("plot '" + request["plot_name"] + "' export bitmap filename " + e._quote(image) + " size 2400 1600")
            it.command("plot '" + request["plot_name"] + "' export datafile filename " + e._quote(native))
            after = state(it, plan)
            if current != after:
                raise ValueError("PB closed-window state changed during shared render")
            receipt.update(before=current, after=after, state_unchanged=True, exports=[str(image), str(native)],
                checkpoint_generation=solved["checkpoint_sha256"], composition={"input": str(directory / "render-plot-input.json"),
                "compiled": str(directory / "render-plot-compiled.json"), "presentation": shown})
            receipt["artifact_verification"] = e._verify_render_artifact({**plan, "run_dir": str(directory), "plot_request": request,
                "render_request_id": variant["request_id"], "render_preset_id": None}, receipt["composition"], native, solved)
        else:
            raise ValueError("Unsupported PB fixture phase")
        receipt["state"] = "completed"
        mark("completed")
        print("MODULE_RESULT " + str(receipt_path))
    except Exception as exc:
        if collector is not None and collector.active:
            collector.close("failed")
        receipt.update(state="failed", error=str(exc))
        e._write(receipt_path, receipt)
        raise
    finally:
        os.chdir(old)
