"""Reviewed existing PFC3D PB/UCS checkpoint: observations only, no initialization."""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
from pathlib import Path

ROOT = Path("D:/CodexSidecars/work/pfc-rocktesting3d-official-20261108")
CHECKPOINT = ROOT / "work/parallel_ucs.sav"
GENERATION = "46ab34b3e337ce3871e9ffc15cadcb848ff1606ff466d2e2497e4e26fc10cd59"
DESCRIPTOR = Path("D:/CodexSidecars/work/pfc-modular/modules/rocktesting/modules.json")
OFFICIAL = Path("D:/Program Files/Itasca/ItascaSoftware900/exe64/DataFiles3D/Rock Testing (PFC2D-PFC3D) (rock_testing.prj)")
SOURCES = DESCRIPTOR
BRANCH = "parallel_ucs"
PROFILE = "rocktesting_3d_pb_ucs"


def sources():
    return {"official_root": str(OFFICIAL), "profiles": {BRANCH: {"stage": "parallel_bonded_ucs"}}}


def validate_checkpoint(checkpoint):
    from .module_manifest import ModuleError, digest

    if checkpoint.resolve() != CHECKPOINT.resolve() or digest(checkpoint) != GENERATION:
        raise ModuleError("checkpoint_source_mismatch", "Only the reviewed existing 3D PB UCS final SAV is admitted")
    from .module_manifest import consume

    document, _ = consume("rocktesting", "3d")
    for entry in document["entries"]["3d"]["dat_files"]:
        if entry["file"] in {"ucs.dat", "ss_wall.fis", "fracture.fis", "rock_testing.prj", "parallel_bonded.dat"}:
            if digest(OFFICIAL / entry["file"]) != entry["sha256"]:
                raise ModuleError("official_source_changed", "Reviewed official source differs: " + entry["file"])


def monitor_bindings(branch=BRANCH):
    if branch != BRANCH:
        raise ValueError("Only the reviewed 3D parallel_ucs completion is supported")
    document = json.loads(DESCRIPTOR.read_text(encoding="utf-8-sig"))
    specs = [
        ("axial_stress", "1", "axial_stress_wall", "card_stress_strain_wall", "stress_pa", "Pa", "tension_positive", "wall", "zz"),
        ("axial_strain", "2", "axial_strain_wall", "card_stress_strain_wall", "strain", "1", "tension_positive", "wall", "zz"),
        ("bond_break_count", "3", "crack_num", "card_ae_fracture", "total_cracks", "count", "not_applicable", "bond_break", "scalar"),
    ]
    result = {}
    registration = (OFFICIAL / "ucs.dat").read_text(encoding="utf-8-sig")
    for key, name, symbol, card_id, output, unit, sign, obj, component in specs:
        card = document["entries"]["3d"]["monitors"][card_id]
        if card["outputs"][output] != symbol or f"fish history name '{name}' {symbol}" not in registration:
            raise ValueError("Reviewed quantity/history registration differs")
        details = {"descriptor": str(DESCRIPTOR), "pointer": "/entries/3d/monitors/" + card_id,
                   "file": str(OFFICIAL / card["source_file"]), "fish": symbol,
                   "registration_file": str(OFFICIAL / "ucs.dat"), "registration_name": name,
                   "physical_lines": card["physical_lines"], "branch": branch,
                   "reference_state": {"height_symbol": "sample_height", "area_symbol": "cross_sectional_area",
                                       "reset_on_restore": False}}
        result[key] = {"history_name": name, "quantity": key, "component": component, "unit": unit,
                       "sign": sign, "object": obj, "stage": "parallel_bonded_ucs", "sampling_kind": "history",
                       "source": details["file"] + ":" + symbol, "source_details": details}
    return result


def quantity_label(key, binding):
    from .pb_event_provider import LABELS
    if key in LABELS:
        return LABELS[key]
    labels = {
        "axial_stress": "轴向应力 σzz（Pa，压正拉负）",
        "axial_strain": "轴向应变 εzz（压正拉负）",
        "bond_break_count": "累计断键次数（次）"
    }
    return labels.get(key, key)


def identity(engine, plan=None):
    if plan and (plan.get('code_stage') == 'loading_stop' or plan.get('loading_trial_restore')):
        return loading_identity(engine, plan)
    if int(engine.dim()) != 3:
        raise ValueError("Rock Testing final checkpoint needs a 3D engine")
    cycle = int(engine.cycle())
    balls, walls = list(engine.ball.list()), list(engine.wall.list())
    if sorted(w.id() for w in walls) != [1, 2] or len(balls) != 9582:
        raise ValueError("Need the reviewed PB UCS balls and top/bottom walls 1/2")
    globals_ = {name: float(engine.fish.get(name)) for name in
                ("sample_height", "cross_sectional_area", "crack_num", "peak_stress", "vertical_direction")}
    if (cycle != 42887 or globals_["vertical_direction"] != 3
            or globals_["sample_height"] != 0.08
            or not math.isclose(globals_["cross_sectional_area"], 0.0014286615654471502, rel_tol=1e-12)
            or globals_["crack_num"] != 9318):
        raise ValueError("Current state/reference differs from the reviewed 3D PB UCS completion")
    particles = sorted([[b.id(), *list(b.pos()), float(b.radius()), *list(b.vel())] for b in balls])
    wall_state = sorted([[w.id(), *list(w.pos()), *list(w.disp()), *list(w.force_contact())] for w in walls])
    if int(engine.cycle()) != cycle:
        raise ValueError("Model advanced during identity observation")
    return {"cycle": cycle, "engine_pid": os.getpid(), "dimension": "3d", "ball_count": len(balls),
            "wall_ids": [1, 2], "walls": wall_state, "globals": globals_,
            "particle_state_sha256": hashlib.sha256(json.dumps(particles, separators=(",", ":")).encode()).hexdigest()}


def state(engine, plan, require_nonempty=True):
    if plan.get('code_stage') == 'loading_stop' or plan.get('loading_trial_restore'):
        return loading_state(engine, plan, require_nonempty=require_nonempty)
    bindings = monitor_bindings(plan["source_branch"])
    if (plan.get("adapter") != "rocktesting3d" or plan.get("monitor_bindings") != bindings
            or plan.get("selection") != {"case_id": "rocktesting", "dimension": "3d", "material": "parallel_bonded", "test": "ucs"}):
        raise ValueError("Plan does not bind the reviewed 3D PB UCS stage")
    before = identity(engine)
    histories, steps, total = {}, None, 0
    for key, binding in bindings.items():
        raw = engine.history.get(binding["history_name"])
        if not 1 <= len(raw) <= 50000:
            raise ValueError("Required original history is missing/empty or exceeds its bound")
        rows = [[float(v) for v in row] for row in raw]
        if any(len(row) != 2 or any(not math.isfinite(v) for v in row) for row in rows):
            raise ValueError("Invalid complete history samples")
        current_steps = [row[0] for row in rows]
        if (current_steps[0] < 0 or current_steps[-1] > before["cycle"]
                or any(b <= a for a, b in zip(current_steps, current_steps[1:]))
                or (steps is not None and current_steps != steps)):
            raise ValueError("Original histories have invalid/mismatching sample coordinates")
        steps = current_steps
        total += len(rows)
        if total > 50000:
            raise ValueError("Complete three-history read exceeds its aggregate bound")
        histories[key] = {**copy.deepcopy(binding), "registered": True, "samples": rows}
    if before != identity(engine):
        raise ValueError("Model changed during read-only history observation")
    return {**before, "histories": histories, "quantity_ids": list(histories), "observed_points": total,
            "group_receipts": [{"quantity_ids": list(histories), "observed_points": total}],
            "cycle_before": before["cycle"], "cycle_after": before["cycle"]}


def build_plan(*, checkpoint_path, work_dir, completed_loading_plan=None):
    from .softbonded_runtime import build_plan as build_existing_final_plan

    source_plan = None
    if completed_loading_plan is not None:
        from .module_manifest import load_plan
        source_plan = load_plan(completed_loading_plan, for_checkpoint=True)
        validate_loading_checkpoint(Path(checkpoint_path), source_plan)

    return build_existing_final_plan(checkpoint_path=checkpoint_path, source_branch=BRANCH,
                                    work_dir=work_dir, _adapter_id="rocktesting3d", _loading_source_plan=source_plan)


# Source-bound loading uses the same adapter identity, not the IT28 fixed final state.
BASELINE = ROOT / "work/parallel_bonded.sav"
BASELINE_GENERATION = "6f033f0b80ce7732447933c1719b5e89f49cdec6b13d006241c31917012601a2"
STAGE_CYCLE_LIMIT = 60000
HISTORY_INTERVAL = 10
WARMUP_CYCLES = 1000


def checkpoint_proof(receipt):
    return receipt.get("tracked_execution_proof") or receipt.get("tracked_restore_proof") or receipt.get("current_adoption_proof") or {}


def historical_adoption_source(plan_id):
    """Read provenance for a *new* adoption; never make an old entry executable.

    A descriptor or implementation may have evolved. Official inputs, saved
    generations and the registered plan must still match their original pins.
    The exact current binding is independently compared before registration.
    """
    import re
    from . import module_manifest as manifest

    if not re.fullmatch(r"[a-f0-9]{24}", plan_id):
        raise manifest.ModuleError("unknown_plan", "Invalid adoption source plan")
    record_path = manifest.REGISTRY / (plan_id + ".json")
    record = manifest.read_json(record_path)
    plan_path = Path(record["plan_path"])
    if manifest.digest(plan_path) != record["plan_sha256"]:
        raise manifest.ModuleError("plan_changed", "Historical source plan changed")
    plan = manifest.read_json(plan_path)
    if (plan.get("plan_id") != plan_id or plan.get("adapter") != "rocktesting3d"
            or not (plan.get("code_stage") == "loading_stop" or plan.get("loading_trial_restore"))):
        raise manifest.ModuleError("adoption_source_unsupported", "Adoption requires a certified 3D PB/UCS loading source")
    drift, dependencies = [], [record_path, plan_path]
    implementation_root = Path(__file__).resolve().parent
    for name, expected in record["pins"].items():
        path = Path(name)
        actual = manifest.digest(path) if path.is_file() else None
        evolved = (path.resolve().parent == implementation_root and path.suffix == ".py") or path.resolve() == DESCRIPTOR.resolve()
        if actual != expected:
            if not evolved:
                raise manifest.ModuleError("source_changed", "Historical official source/data changed: " + name)
            drift.append({"path": str(path), "historical_sha256": expected, "current_sha256": actual})
        if not evolved:
            dependencies.append(path)
    _, receipt = manifest.completed_checkpoint(plan)
    if not checkpoint_proof(receipt).get("instance_id") or plan["monitor_bindings"] != monitor_bindings():
        raise manifest.ModuleError("adoption_binding_changed", "Current source bindings differ from historical complete state")
    baseline = receipt.get("source_plot_baseline") or {}
    if not baseline.get("path") or manifest.digest(Path(baseline["path"])) != baseline.get("sha256"):
        raise manifest.ModuleError("source_plot_baseline_missing", "Historical authenticated source model is required")
    dependencies.extend((manifest.completed_receipt_path(plan), Path(baseline["path"])))
    return plan, receipt, drift, dependencies


def build_adoption_plan(*, source_plan_id, work_dir, nonce, authorization_ref):
    """Freeze a fresh current-state measurement, with its own future SAV target."""
    import re
    import uuid
    from . import module_manifest as manifest
    from .module_engine import _write

    if not isinstance(nonce, str) or not re.fullmatch(r"[a-f0-9]{32}", nonce):
        raise manifest.ModuleError("invalid_adoption_nonce", "Use a fresh caller-selected 32-hex adoption_nonce")
    auth = manifest._clean_path(authorization_ref, "provenance_ref")
    if not auth.is_file():
        raise manifest.ModuleError("adoption_scope_missing", "Adoption requires an existing explicit scope reference")
    original, receipt, drift, dependencies = historical_adoption_source(source_plan_id)
    root = manifest._clean_path(work_dir, "work_dir")
    if (root == OFFICIAL or OFFICIAL in root.parents or root == Path(original["run_dir"])
            or root == Path(original["checkpoint_path"]).parent):
        raise manifest.ModuleError("protected_output", "Use an isolated adoption output directory")
    key = uuid.uuid4().hex[:24]
    run = root / ("module-current-" + key)
    run.mkdir(parents=True, exist_ok=False)
    plan = copy.deepcopy(original)
    plan.pop("active_binding_id", None)
    plan.pop("active_binding_authorization_ref", None)
    plan.update(plan_id=key, run_id=key, run_dir=str(run), plan_path=str(run / "plan.json"),
        source_root=str(manifest.CHECKOUT / "src"), code_stage="adopt_current", origin="imported_checkpoint",
        start_mode="adopt_current", completion_policy="current_state_adoption_only", cycle_limit=0,
        solve_script="", restore_import_script="", render_script=str(run / "module-render.py"),
        checkpoint_path=str(run / "current.sav"), import_checkpoint_sha256=None,
        adoption_nonce=nonce, adoption_source_plan=source_plan_id, adoption_source_state=receipt["after"],
        adoption_source_proof=checkpoint_proof(receipt), adoption_source_generation=receipt["checkpoint_sha256"],
        adoption_source_baseline=receipt["source_plot_baseline"], adoption_historical_drift=drift,
        adoption_authorization_ref=str(auth), evidence_status="awaiting_current_measurement",
        result_kind="certified_current_state_adoption", monitor_bindings=monitor_bindings())
    # Keep the loading observer (including complete particles/references/history)
    # while prohibiting the initialization/solve stage in this new plan.
    plan["loading_trial_restore"] = True
    _write(Path(plan["plan_path"]), plan)
    Path(plan["render_script"]).write_text(manifest.generated_entry(plan, "render"), encoding="utf-8")
    dependencies.extend([auth, DESCRIPTOR])
    dependencies.extend(Path(__file__).with_name(name + ".py") for name in (
        "module_manifest", "module_runtime", "module_engine", "gui_job", "gui_plot", "module_capabilities",
        "semantic_selection", "softbonded_runtime", "softbonded_plot", "rocktesting_adapter", "native_3d_plot",
        "native_plot_layout", "plot_composition", "native_plot_verification", "plot_style_contract", "workflow_recovery"))
    manifest.REGISTRY.mkdir(parents=True, exist_ok=True)
    _write(manifest.REGISTRY / (key + ".json"), {"plan_path": plan["plan_path"],
        "plan_sha256": manifest.digest(Path(plan["plan_path"])),
        "pins": {str(p.resolve()): manifest.digest(p) for p in dependencies}})
    return plan


def observe_current_adoption(engine, plan):
    """Read, compare and save current memory; no restore/initialization/cycling."""
    from . import module_manifest as manifest
    from .module_engine import _quote, _write
    from .native_plot_verification import validated_source_model
    from .softbonded_runtime import _registry

    root = Path(plan["run_dir"])
    target = Path(plan["checkpoint_path"])
    pending = root / "adoption-observation.json"
    if plan.get("code_stage") != "adopt_current" or target.exists() or pending.exists():
        raise ValueError("Adoption cannot overwrite a SAV or repeat an existing measurement")
    baseline = plan["adoption_source_baseline"]
    if manifest.digest(Path(baseline["path"])) != baseline["sha256"]:
        raise ValueError("Authenticated historical native source changed")
    registry = _registry(engine, root, plan["monitor_bindings"])
    before = state(engine, plan)
    migration = validate_loading_migration(before, plan["adoption_source_state"])
    native = root / "authenticated-source-system.p3dat"
    engine.command("plot 'system' export datafile filename " + _quote(native))
    signature = validated_source_model({"source_native": native.read_text(encoding="utf-8-sig"),
        "reviewed_source_native": Path(baseline["path"]).read_text(encoding="utf-8-sig")})
    engine.command("model save " + _quote(target))
    after = state(engine, plan)
    if before != after or not target.is_file() or target.stat().st_size == 0:
        raise ValueError("Current save changed physical state or produced no SAV")
    observed = dict(state="observed", phase="adopt_current", code_stage="adopt_current",
        run_id=plan["run_id"], plan_id=plan["plan_id"], stage_id=plan["stage_id"], source_branch=plan["source_branch"],
        adoption_nonce=plan["adoption_nonce"], engine_pid=os.getpid(), before=before, after=after,
        state_unchanged=True, source_checkpoint_migration=migration, native_history_registry=registry,
        checkpoint=str(target), checkpoint_sha256=manifest.digest(target),
        source_plot_baseline={"path": str(native), "sha256": manifest.digest(native)},
        source_model_signature=signature, solve_or_cycle_submitted=False, initialization_performed=False,
        model_restore_submitted=False, project_restore_submitted=False)
    _write(pending, observed)
    return {"observation_ref": str(pending), "adoption_nonce": plan["adoption_nonce"],
        "observation_sha256": manifest.digest(pending), "plan_id": plan["plan_id"]}


def certify_current_adoption(plan, marker, instance):
    """Bind the synchronous observation to the actual gui_job bridge response."""
    from . import module_manifest as manifest
    from .module_engine import _write
    from .native_plot_verification import validated_source_model

    pending = Path(plan["run_dir"]) / "adoption-observation.json"
    if (marker.get("plan_id") != plan["plan_id"] or marker.get("adoption_nonce") != plan["adoption_nonce"]
            or marker.get("observation_ref") != str(pending) or marker.get("observation_sha256") != manifest.digest(pending)
            or not instance.get("instance_id") or not isinstance(instance.get("pid"), int) or instance["pid"] <= 0):
        raise ValueError("Adoption response/nonce/bridge identity mismatch")
    result = manifest.read_json(pending)
    if (result.get("state") != "observed" or result.get("plan_id") != plan["plan_id"]
            or result.get("adoption_nonce") != plan["adoption_nonce"] or result.get("engine_pid") != instance["pid"]
            or result.get("after", {}).get("engine_pid") != instance["pid"] or result.get("before") != result.get("after")
            or result.get("checkpoint") != plan["checkpoint_path"]
            or result.get("checkpoint_sha256") != manifest.digest(Path(plan["checkpoint_path"]))):
        raise ValueError("Current observation differs from this call's instance/state/SAV")
    validate_loading_migration(result["after"], plan["adoption_source_state"])
    baseline = result.get("source_plot_baseline") or {}
    source = plan["adoption_source_baseline"]
    if (not baseline.get("path") or manifest.digest(Path(baseline["path"])) != baseline.get("sha256")
            or manifest.digest(Path(source["path"])) != source["sha256"]
            or validated_source_model({"source_native": Path(baseline["path"]).read_text(encoding="utf-8-sig"),
                "reviewed_source_native": Path(source["path"]).read_text(encoding="utf-8-sig")}) != result.get("source_model_signature")):
        raise ValueError("Current native source model/camera differs from historical proof")
    result.update(state="completed", validated_import=True, current_adoption_proof={
        "plan_id": plan["plan_id"], "run_id": plan["run_id"], "phase": "adopt_current",
        "adoption_nonce": plan["adoption_nonce"], "instance_id": instance["instance_id"], "engine_pid": instance["pid"],
        "generation": result["checkpoint_sha256"], "source": str(Path(plan["checkpoint_path"]).resolve()),
        "observation_ref": str(pending), "observation_sha256": marker["observation_sha256"],
        "basis": "synchronous_gui_job_execute_code_response; not a tracked restore or solve"})
    _write(manifest.completed_receipt_path(plan), result)
    return result


def validate_loading_checkpoint(checkpoint, source_plan):
    from .module_manifest import ModuleError, completed_checkpoint, digest

    if source_plan.get("adapter") != "rocktesting3d" or source_plan.get("code_stage") != "loading_stop":
        raise ModuleError("checkpoint_mismatch", "Loading restore requires its original registered solve plan")
    _, receipt = completed_checkpoint(source_plan)
    if (Path(checkpoint).resolve() != Path(source_plan["checkpoint_path"]).resolve()
            or digest(Path(checkpoint)) != receipt["checkpoint_sha256"]):
        raise ModuleError("checkpoint_source_mismatch", "Loading restore cannot change the original plan's saved generation")
    return receipt


def validate_loading_migration(current, source_state):
    """The sole permitted state migration is the process identifier."""
    current_physical = {key: value for key, value in current.items() if key != "engine_pid"}
    source_physical = {key: value for key, value in source_state.items() if key != "engine_pid"}
    if current_physical != source_physical:
        raise ValueError("Restored loading checkpoint changed physical/reference/peak/history state")
    return {"source_engine_pid": source_state["engine_pid"], "restored_engine_pid": current["engine_pid"],
            "permitted_state_differences": ["engine_pid"], "all_other_fields_equal": True}


def loading_identity(engine, plan, *, initialized=True):
    if int(engine.dim()) != 3:
        raise ValueError("Loading requires PFC3D")
    cycle = int(engine.cycle())
    balls, walls = list(engine.ball.list()), list(engine.wall.list())
    valid_count = (1 <= len(balls) <= 9587) if initialized else len(balls) == 9587
    if not valid_count or sorted(w.id() for w in walls) != [1, 2]:
        raise ValueError("Need the source PB specimen and Z walls 1/2")
    top, bottom = engine.wall.find(1), engine.wall.find(2)
    if top.pos()[2] <= bottom.pos()[2]:
        raise ValueError("Top/bottom Z order changed")
    models = {}
    for contact in engine.contact.list():
        model = contact.model()
        models[model] = models.get(model, 0) + 1
    if not models.get("linearpbond"):
        raise ValueError("No parallel-bond material contacts")
    particles = sorted([[b.id(), *list(b.pos()), float(b.radius()), *list(b.vel()), *list(b.disp())] for b in balls])
    wall_state = sorted([[w.id(), *list(w.pos()), *list(w.disp()), *list(w.force_contact()), *list(w.vel())] for w in walls])
    globals_ = {}
    if initialized:
        for name in ("sample_height", "cross_sectional_area", "crack_num", "peak_stress", "peak_fraction", "vertical_direction", "it29_halt_seen"):
            globals_[name] = float(engine.fish.get(name))
        if (globals_["vertical_direction"] != 3 or globals_["sample_height"] != 0.08
                or not math.isclose(globals_["cross_sectional_area"], 0.0014286615654471502, rel_tol=1e-12)
                or globals_["peak_fraction"] != 0.7 or globals_["peak_stress"] < 0):
            raise ValueError("Loading reference/axis/peak contract differs")
        if list(top.vel()) != [0.0, 0.0, -0.15] or list(bottom.vel()) != [0.0, 0.0, 0.15]:
            raise ValueError("Loading velocities differ from the official Z-wall source")
    if int(engine.cycle()) != cycle:
        raise ValueError("Model advanced while inspecting loading identity")
    return {"cycle": cycle, "engine_pid": os.getpid(), "dimension": "3d", "ball_count": len(balls),
            "ball_ids": sorted(b.id() for b in balls),
            "wall_ids": [1, 2], "walls": wall_state, "globals": globals_, "contact_models": models,
            "particle_state_sha256": hashlib.sha256(json.dumps(particles, separators=(",", ":")).encode()).hexdigest()}


def loading_state(engine, plan, require_nonempty=True):
    from .module_engine import _samples

    from . import pb_event_provider as pb
    expected = monitor_bindings()
    if plan.get("event_window"):
        expected.update(pb.bindings(plan))
    if plan.get("monitor_bindings") != expected or plan.get("selection") != {
            "case_id": "rocktesting", "dimension": "3d", "material": "parallel_bonded", "test": "ucs"}:
        raise ValueError("Loading plan is not bound to the official three wall/crack histories")
    before = loading_identity(engine, plan)
    histories = _samples(engine, plan, require_nonempty=require_nonempty)
    steps = None
    for history in histories.values():
        current = [row[0] for row in history["samples"]]
        if ((current and (current[0] < 0 or current[-1] > before["cycle"]))
                or (steps is not None and steps != current)):
            raise ValueError("Loading histories disagree in sampling coordinates")
        steps = current
    total = sum(len(h["samples"]) for h in histories.values())
    if total > plan["history_point_budget"] or before != loading_identity(engine, plan):
        raise ValueError("Loading observation exceeded bounds or changed state")
    event_state = {}
    if plan.get("event_window"):
        raw = engine.fish.get(pb.PACKET)
        if raw:
            packet = pb.read_closed(engine, plan)
            if plan.get("collector_kind") == pb.NATIVE_KIND:
                pb.validate_ucs_payload(packet)
            counts = packet["counts"]
            if before["globals"]["crack_num"] != counts[pb.KEYS[0]]:
                raise ValueError("Official terminal crack_num differs from PB callback total")
            dfn_counts = {d.name(): int(d.fracture_count()) for d in engine.dfn.list()}
            if (dfn_counts.get("crack_tension", 0) != counts[pb.KEYS[1]]
                    or dfn_counts.get("crack_shear", 0) != counts[pb.KEYS[2]]
                    or dfn_counts.get("crack", 0) != counts[pb.KEYS[3]]
                    or sum(dfn_counts.values()) != counts[pb.KEYS[0]]):
                raise ValueError("PB callback categories and actual DFN geometry counts disagree")
            for index, row in enumerate(histories["bond_break_count"]["samples"]):
                sample = [histories[key]["samples"][index][1] for key in pb.KEYS]
                if (row[1] != sample[0] or sample[0] != sum(sample[1:])
                        or any(v < 0 or int(v) != v for v in sample)):
                    raise ValueError("Official and classified PB history counts disagree")
            for key in pb.KEYS:
                rows = histories[key]["samples"]
                if any(b[1] < a[1] for a,b in zip(rows, rows[1:])):
                    raise ValueError("Cumulative PB history regressed")
                if rows and (rows[-1][1] > counts[key] or (rows[-1][0] == before["cycle"] and rows[-1][1] != counts[key])):
                    raise ValueError("PB sampled and terminal counts disagree")
            event_state = {"event_window": {k: v for k,v in packet.items() if k not in {"events", "rejected_events"}},
                           "history_last_cycle": steps[-1] if steps else None,
                           "terminal_counts_cycle": packet["end_cycle"], "dfn_counts": dfn_counts}
        elif require_nonempty:
            raise ValueError("PB event window must be closed before observation")
    return {**before, **event_state, "histories": histories, "quantity_ids": list(histories), "observed_points": total,
            "group_receipts": [{"quantity_ids": list(histories), "observed_points": total}],
            "cycle_before": before["cycle"], "cycle_after": before["cycle"]}


def build_loading_plan(*, start_mode, work_dir, baseline=None, checkpoint=None, cycle_limit=200,
                       completion_policy="official_postpeak", monitors=None, plot=None, preset_id=None, interrupted_boundary_ref=None):
    import shutil
    import uuid

    from . import module_manifest as manifest
    from .module_engine import _write
    from .official_plots import decode_project_plots

    error = manifest.ModuleError
    if completion_policy != "official_postpeak" or plot is not None or preset_id:
        raise error("unsupported_loading_policy", "3D loading requires official_postpeak and the shared native source Plot")
    if (start_mode not in {"baseline", "resume"} or (start_mode == "baseline" and checkpoint)
            or (start_mode == "resume" and baseline)):
        raise error("invalid_start_mode", "Choose the registered PB baseline or a certified loading checkpoint")
    if isinstance(cycle_limit, bool) or not isinstance(cycle_limit, int) or not 1 <= cycle_limit <= STAGE_CYCLE_LIMIT:
        raise error("invalid_cycle_limit", "Loading segment must fit the 60000-cycle stage ceiling")
    bindings = monitor_bindings()
    from . import pb_event_provider as pb
    if monitors is not None and set(monitors) not in (set(bindings), set(bindings) | set(pb.KEYS)):
        raise error("unsupported_monitor_selection", "Loading requires all three official histories")
    document, _ = manifest.consume("rocktesting", "3d")
    entry = document["entries"]["3d"]
    files = {f["file"]: f for f in entry["dat_files"]}
    dependencies = [DESCRIPTOR, manifest.CONSUMER, manifest.SCHEMA]
    for name in ("parallel_bonded.dat", "ucs.dat", "ss_wall.fis", "fracture.fis", "rock_testing.prj"):
        path = OFFICIAL / name
        if name not in files or manifest.digest(path) != files[name]["sha256"]:
            raise error("official_source_changed", "3D loading source changed: " + name)
        dependencies.append(path)
    for stage, name in (("stage_3_bonding", "parallel_bonded.dat"), ("stage_4_loading", "ucs.dat"), ("stage_5_termination", "ucs.dat")):
        if name not in entry["code_stages"][stage]["file"]:
            raise error("branch_source_missing", "Descriptor does not bind the loading/stopping source")
    root = manifest._clean_path(work_dir, "work_dir")
    if root in (ROOT, OFFICIAL) or ROOT in root.parents or OFFICIAL in root.parents:
        raise error("protected_output", "Use an isolated loading output directory")
    parent, resume_state, ledger, proof = None, None, None, None
    if start_mode == "baseline":
        sav = manifest._clean_path(baseline or str(BASELINE), "baseline")
        catalog = manifest.read_json(Path(__file__).with_name("case_entrypoints.json"))["rocktesting3d"]
        expected = next((v for k, v in catalog["pinned"].items() if Path(k).resolve() == sav), None)
        if sav != BASELINE.resolve() or expected != BASELINE_GENERATION or manifest.digest(sav) != expected:
            raise error("unbound_baseline", "Only the registered unchanged intact 3D PB baseline is admitted")
        dependencies.append(Path(__file__).with_name("case_entrypoints.json"))
    else:
        parent = manifest.load_plan(checkpoint or "", for_checkpoint=True)
        if parent.get("adapter") != "rocktesting3d" or parent.get("code_stage") != "loading_stop":
            raise error("checkpoint_mismatch", "Resume requires a registered 3D loading stage, not an IT28 final import")
        if parent.get("collector_kind") != pb.NATIVE_KIND or not parent.get("event_window"):
            raise error("pb_window_resume_unsupported", "Only certified native FISH windows support same-instance continuation")
        if interrupted_boundary_ref:
            receipt, interrupted = interrupted_boundary_source(parent, interrupted_boundary_ref)
            dependencies.extend(Path(value) for value in interrupted["pinned_files"])
        else:
            _, receipt = manifest.completed_checkpoint(parent)
            interrupted = None
        if receipt.get("stop_reason") not in {"cycle_budget_exhausted", "clock_budget_exhausted", "interrupted_boundary"}:
            raise error("checkpoint_not_resumable", "Native continuation requires an orderly budget boundary")
        ledger = receipt["loading_ledger"]
        proof = checkpoint_proof(receipt)
        sav, resume_state = Path(receipt["checkpoint"] if interrupted else parent["checkpoint_path"]), receipt["after"]
        if (not proof.get("instance_id") or not isinstance(proof.get("engine_pid"), int)
                or not 0 <= ledger["warmup_completed"] <= WARMUP_CYCLES
                or resume_state.get("event_window", {}).get("state") != "closed"
                or resume_state["event_window"].get("collector_kind") != pb.NATIVE_KIND):
            raise error("checkpoint_incomplete", "Native continuation lacks certified instance/closed-window/initialization state")
        if ledger["elapsed_seconds"] >= 3600:
            raise error("stage_clock_exhausted", "Native trial has consumed its cumulative 3600-second budget")
        artifact = receipt.get("event_artifact") or {}
        if not artifact.get("path") or manifest.digest(Path(artifact["path"])) != artifact.get("sha256"):
            raise error("native_payload_artifact_changed", "Continuation requires the complete certified prior payload artifact")
        dependencies.extend((Path(parent["plan_path"]), manifest.completed_receipt_path(parent), Path(artifact["path"])))
    cumulative = ledger["cumulative_cycles"] if ledger else 0
    if cumulative + cycle_limit > STAGE_CYCLE_LIMIT:
        raise error("stage_budget_exceeded", "Resume cannot exceed this trial's cumulative 60000-cycle ceiling")
    existing = sum(len(h["samples"]) for h in resume_state["histories"].values()) if resume_state else 0
    projected = existing + 7 * (math.ceil(cycle_limit / HISTORY_INTERVAL) + 2)
    if projected > 50000:
        raise error("history_budget_exceeded", "Projected histories exceed the shared bounded observer")
    text = (OFFICIAL / "ucs.dat").read_text(encoding="utf-8-sig")
    if text.count("model cycle 1000") != 1:
        raise error("initialization_boundary_changed", "Official UCS warmup boundary changed")
    initialization = text.split("model cycle 1000", 1)[0]
    if any(s not in initialization for s in ("[setup_wall]", "[track_init]", "wall attribute velocity-z -0.15 range id 1", "fish history name '3' crack_num")):
        raise error("initialization_source_changed", "Official 3D loading initialization changed")
    run_id = uuid.uuid4().hex[:24]
    run = root / ("module-rocktesting3d-load-" + run_id)
    run.mkdir(parents=True, exist_ok=False)
    for original in OFFICIAL.iterdir():
        if original.is_file() and original.suffix.lower() in {".dat", ".fis", ".prj"}:
            copied = run / original.name
            shutil.copyfile(original, copied)
            dependencies.extend((original, copied))
    # Correct the PB-specific callback contract only in this execution copy.
    fracture = run / "fracture.fis"
    fracture_text = fracture.read_text(encoding="utf-8-sig")
    if fracture_text.count("local mode       = entries(3)") != 1 or fracture_text.count("global zmin = domain.min.z()") != 2:
        raise error("pb_fracture_patch_source_changed", "Reviewed PB callback correction anchors changed")
    fracture_text = fracture_text.replace("local mode       = entries(3)", "local mode       = entries(2)")
    anchor = "global zmin = domain.min.z()"
    last = fracture_text.rfind(anchor)
    fracture_text = fracture_text[:last] + fracture_text[last:].replace(anchor, "global zmax = domain.max.z()", 1)
    fracture_text = pb.native_fracture_source(fracture_text)
    fracture.write_text(fracture_text, encoding="utf-8")
    original_project = OFFICIAL / "rock_testing.prj"
    system = next(p for p in decode_project_plots(str(original_project))["plots"] if p["name"] == "system" and not p.get("error"))
    assembly = {"dimension": "3d", "identity": {"official_name": "system"}, "camera": system["view"],
                "source_item_count": system["items"], "native_item_kinds": system["item_kinds"]}
    plan = {"schema_version": 1, "adapter": "rocktesting3d", "code_stage": "loading_stop", "origin": "new_loading_trial",
        "plan_id": run_id, "run_id": run_id, "run_dir": str(run), "plan_path": str(run / "plan.json"),
        "source_root": str(manifest.CHECKOUT / "src"), "product": "pfc3d", "stage_id": "parallel_bonded_ucs",
        "source_branch": BRANCH, "selection": {"case_id": "rocktesting", "dimension": "3d", "material": "parallel_bonded", "test": "ucs"},
        "start_mode": start_mode, "completion_policy": completion_policy, "cycle_limit": cycle_limit,
        "stage_cycle_limit": STAGE_CYCLE_LIMIT, "stage_clock_seconds": 3600 if parent else 600, "history_interval": HISTORY_INTERVAL,
        "history_point_budget": 50000, "projected_history_points": projected, "baseline": str(sav),
        "baseline_sha256": manifest.digest(sav), "checkpoint_path": str(run / "loading.sav"),
        "parent_plan_id": checkpoint, "resume_state": resume_state, "resume_ledger": ledger, "resume_proof": proof,
        "initialization_commands": initialization, "official_project": str(run / "rock_testing.prj"),
        "monitor_bindings": bindings, "assembly": assembly,
        "plot_context": {"product": "pfc3d", "dimension": "3d", "version": "9.0", "assembly": assembly,
            "assembly_source": str(original_project) + "#system", "native_source_profile": PROFILE,
            "source_plot": {"name": "system", "available": True, "source": str(original_project)}},
        "plot_request": {"schema_version": 2, "model": {"items": ["native_system"]},
            "panels": [{"id": "stress", "curves": [{"id": "stress", "x": "axial_strain", "y": "axial_stress", "mode": "history"}]}]},
        "solve_script": str(run / "module-solve.py"), "render_script": str(run / "module-render.py"),
        "evidence_status": "planned", "result_kind": "bounded_3d_official_loading"}
    plan["collector_kind"] = pb.NATIVE_KIND
    plan["display_update_interval"] = 1000
    plan["display_update_restore_interval"] = 100
    plan["event_window"] = {"window_id": "pb_" + run_id, "plan_id": run_id, "run_id": run_id,
                            "stage_id": plan["stage_id"], "callback_schema": 1, "collector_kind": pb.NATIVE_KIND}
    if parent:
        if interrupted:
            plan["interrupted_boundary"] = interrupted
            plan["four_event_boundary"] = interrupted["four_event_boundary"]
        plan["event_window"] = copy.deepcopy(parent["event_window"])
        plan["resume_event_artifact"] = copy.deepcopy(receipt["event_artifact"])
        plan["window_continuation"] = {"origin_plan_id": plan["event_window"]["plan_id"],
            "source_plan_id": parent["plan_id"], "original_start_cycle": resume_state["event_window"]["start_cycle"],
            "same_instance_only": True, "preserve_all_payload_and_history_prefixes": True}
    plan["event_budget"] = parent["event_budget"] if parent else pb.LOADING_EVENT_LIMIT
    plan["event_budget_basis"] = "Explicit 200000-event ceiling; initial PB contacts must fit; overflow fails the trial"
    plan["event_artifact"] = str(run / "pb-events.json")
    plan["pb_fracture_corrections"] = {"source": str(OFFICIAL / "fracture.fis"), "execution_copy": str(fracture),
        "changes": ["add_crack mode entries(3) -> entries(2)", "second zmin=domain.min.z() -> zmax=domain.max.z()", "native FISH counters and contemporaneous payload properties on each new fracture"]}
    plan["monitor_bindings"].update(pb.bindings(plan))
    _write(run / "source-system.json", system)
    _write(Path(plan["plan_path"]), plan)
    for phase in ("solve", "render"):
        Path(plan[phase + "_script"]).write_text(manifest.generated_entry(plan, phase), encoding="utf-8")
    dependencies.append(sav)
    for name in ("module_manifest", "module_runtime", "module_engine", "gui_job", "gui_plot", "module_capabilities", "semantic_selection", "softbonded_runtime", "softbonded_plot", "native_3d_plot", "rocktesting_adapter", "native_plot_layout", "plot_composition", "native_plot_verification", "plot_style_contract", "workflow_recovery", "pb_event_provider"):
        dependencies.append(Path(__file__).with_name(name + ".py"))
    manifest.REGISTRY.mkdir(parents=True, exist_ok=True)
    _write(manifest.REGISTRY / (run_id + ".json"), {"plan_path": plan["plan_path"],
        "plan_sha256": manifest.digest(Path(plan["plan_path"])), "pins": {str(p.resolve()): manifest.digest(p) for p in dependencies}})
    return plan


def validate_execution_proof(result, admission, script, submitted, terminal, instance, task_id):
    from .module_manifest import digest

    window = terminal.get("data") or {}
    observed_instance = terminal.get("bridge_instance") or {}
    progress = result.get("progress") or []
    if (admission.get("code_stage") != "loading_stop" or not task_id
            or submitted.get("data", {}).get("task_id") != task_id or window.get("task_id") != task_id
            or terminal.get("status") != "completed" or not instance.get("instance_id")
            or observed_instance.get("instance_id") != instance["instance_id"]
            or result.get("engine_pid") != instance["pid"] or result.get("run_id") != admission["run_id"]
            or result.get("phase") != "solve" or result.get("state") != "completed"
            or result.get("stage_id") != admission.get("stage_id") or result.get("initialized") is not True
            or str(Path(result["checkpoint"]).resolve()) != str(Path(admission["checkpoint_target"]).resolve())
            or str(Path(script).resolve()) != str(Path(window.get("entry_script", "")).resolve())
            or str(Path(script).resolve()) != str(Path(admission["entry_script"]).resolve())
            or result.get("checkpoint_sha256") != digest(Path(result["checkpoint"]))
            or not progress or not all(window.get("start_time", float("inf")) <= p.get("utc_epoch", -1) <= window.get("end_time", -1) for p in progress)):
        raise ValueError("Loading checkpoint lacks this exact task/window/instance/entry/generation proof")
    return {"plan_id": admission["plan_id"], "run_id": admission["run_id"], "task_id": task_id,
            "instance_id": instance["instance_id"], "engine_pid": instance["pid"], "phase": "solve",
            "generation": result["checkpoint_sha256"], "source": str(Path(result["checkpoint"]).resolve()),
            "entry_script": str(Path(script).resolve()), "start_time": window["start_time"], "end_time": window["end_time"]}


def inspect_loading_baseline(engine, plan):
    """Snapshot the registered intact baseline before initialization or cycling."""
    from . import pb_event_provider as pb
    distribution = {}
    for contact in engine.contact.list():
        if contact.model() == "linearpbond":
            value = str(int(contact.prop("pb_state")))
            distribution[value] = distribution.get(value, 0) + 1
    if distribution.get("3", 0) <= 0 or distribution.get("1", 0) or distribution.get("2", 0):
        raise ValueError("Registered PB baseline contains failed bonds or no intact bonds")
    try:
        token = engine.fish.get(pb.TOKEN)
    except ValueError as exc:
        if "variable not found" not in str(exc).lower():
            raise
        token = None
    if token not in (None, 0, "") or engine.dfn.fracture.count() != 0:
        raise ValueError("Intact baseline already contains a PB event window or fracture geometry")
    if any(any(float(v) != 0 for v in wall.vel()) for wall in engine.wall.list()):
        raise ValueError("Registered intact baseline walls are already moving")
    # Python SDK has no domain namespace; snapshot FISH intrinsic values without cycling.
    names = ["domain.min.x", "domain.max.x", "domain.min.y", "domain.max.y", "domain.min.z", "domain.max.z"]
    engine.command("\n".join("[global pb_baseline_domain_" + str(i) + " = " + name + "()]" for i,name in enumerate(names)))
    bounds = [float(engine.fish.get("pb_baseline_domain_" + str(i))) for i in range(6)]
    if bounds != [-.05, .05, -.05, .05, -.1, .1]:
        raise ValueError("Registered intact baseline domain differs from official make_sample")
    histories = {}
    for name in ("1", "2", "3"):
        try:
            histories[name] = {"status": "registered", "points": len(engine.history.get(name))}
        except ValueError as exc:
            histories[name] = {"status": "unregistered", "reason": str(exc)}
    return {"pb_contact_count": sum(distribution.values()), "pb_state_counts": distribution,
            "intact_bond_count": distribution.get("3", 0), "failed_state_count": 0,
            "domain_extent": bounds, "fracture_count": 0, "existing_window_token": token,
            "history_samples_before_initialization": histories,
            "walls_stationary": True, "performed_before_initialization_or_loading": True}


def interrupted_boundary_source(parent, reference):
    """Explicitly authorize one tracked finish of a saved, interrupted native trial."""
    from . import module_manifest as m, pb_event_provider as pb
    root=Path(parent["run_dir"])
    failed_path=root/"solve-receipt.json"; dispatch_path=root/"dispatch.json"
    failed=m.read_json(failed_path);dispatch=m.read_json(dispatch_path)
    response=dispatch["phases"]["solve"]["response"]["data"]
    job_path=Path(response["directory"])/"run.json";job=m.read_json(job_path)
    terminal=job["steps"]["status"]; submitted=job["steps"]["submit"]["data"]
    ref=m._clean_path(reference,"provenance_ref");paused=m.read_json(ref);sav=Path(paused["saved_model"])
    events_path=root/"pb-events.json";packet=m.read_json(events_path)
    proof=parent["resume_proof"]
    if (parent.get("collector_kind")!=pb.NATIVE_KIND or failed.get("state")!="failed"
            or "interrupted" not in failed.get("error","").lower() or terminal.get("status")!="interrupted"
            or terminal.get("data",{}).get("task_id")!=job.get("task_id")
            or submitted.get("task_id")!=job.get("task_id")
            or terminal.get("bridge_instance",{}).get("pid")!=proof["engine_pid"]
            or terminal.get("bridge_instance",{}).get("instance_id")!=proof["instance_id"]
            or packet.get("state")!="closed" or packet.get("end_cycle")!=paused["cycle"]
            or packet.get("engine_pid")!=proof["engine_pid"]
            or packet.get("window_id")!=parent["event_window"]["window_id"]):
        raise m.ModuleError("interrupted_boundary_unproven","Need matching interrupted task, saved boundary and complete native payload")
    prior=parent["resume_state"]
    delta=packet["end_cycle"]-prior["cycle"]
    if not 0<=delta<=parent["cycle_limit"]: raise m.ModuleError("interrupted_cycle_budget","Boundary outside tracked segment")
    ledger=copy.deepcopy(parent["resume_ledger"])
    ledger["cumulative_cycles"]+=delta
    ledger["elapsed_seconds"]+=float(terminal["data"]["elapsed_time"])
    artifact={"path":str(events_path),"sha256":m.digest(events_path)}
    boundary={"window_id":packet["window_id"],"cycle":packet["end_cycle"],
        "previous_max_fracture_id":max((event["fracture_id"] for event in packet["events"]),default=0),"previous_event_count":len(packet["events"])}
    details={"task_id":job["task_id"],"cycle":packet["end_cycle"],"source_plan_id":parent["plan_id"],
        "packet_artifact":artifact,"four_event_boundary":boundary,
        "pinned_files":[str(ref),str(sav),str(failed_path),str(dispatch_path),str(job_path),str(events_path)]}
    receipt={"stop_reason":"interrupted_boundary","loading_ledger":ledger,"after":prior,"event_artifact":artifact,
        "tracked_execution_proof":proof,"checkpoint":str(sav)}
    return receipt,details


def adopt_interrupted_current(engine,plan):
    """Verify current memory; repair only compact bookkeeping, never restore or cycle."""
    from . import module_manifest as m, pb_event_provider as pb
    boundary=plan["interrupted_boundary"];source=boundary["packet_artifact"]
    packet=m.read_json(Path(source["path"]))
    if (os.getpid()!=plan["resume_proof"]["engine_pid"] or int(engine.cycle())!=boundary["cycle"]
            or engine.fish.get("pb_window_active")!=0 or engine.fish.get(pb.TOKEN)!=plan["event_window"]["window_id"]
            or m.digest(Path(source["path"]))!=source["sha256"]):
        raise ValueError("Interrupted boundary current identity/closed flag changed")
    observed=pb.native_events(engine,plan,packet)
    if observed!=packet["events"] or {key:engine.fish.get(key) for key in pb.KEYS}!=packet["counts"]:
        raise ValueError("Interrupted boundary native payload/counters changed")
    compact={key:value for key,value in packet.items() if key not in {"events","rejected_events"}}
    compact.update(collector_kind=pb.NATIVE_KIND,event_count=len(observed))
    engine.fish.set(pb.PACKET,json.dumps(compact,ensure_ascii=False,allow_nan=False,sort_keys=True))
    current=loading_state(engine,plan)
    prior=plan["resume_state"]
    if (not set(current["ball_ids"]).issubset(prior["ball_ids"])
            or current["globals"]["peak_stress"]<prior["globals"]["peak_stress"]):
        raise ValueError("Interrupted boundary changed material set or peak memory")
    for key in ("sample_height","cross_sectional_area","vertical_direction","peak_fraction"):
        if current["globals"][key]!=prior["globals"][key]: raise ValueError("Interrupted reference changed")
    for key,history in prior["histories"].items():
        if current["histories"][key]["samples"][:len(history["samples"])]!=history["samples"]:
            raise ValueError("Interrupted history prefix changed")
    return current


def build_finalize_current_plan(*,source_plan_id,work_dir):
    """Register a tracked postsolve close/read/save task; it cannot cycle."""
    import uuid
    from . import module_manifest as m, module_engine as e
    source=m.load_plan(source_plan_id,for_checkpoint=True)
    failed_path=Path(source["run_dir"])/"solve-receipt.json"
    failed=m.read_json(failed_path)
    saved=failed.get("unverified_physical_boundary") or {}
    stages={item["stage"] for item in failed.get("progress",[])}
    if (source.get("collector_kind")!="native_fish_fracture_payload_v1"
            or failed.get("state")!="failed" or "official_halt.returned" not in stages
            or "physical_boundary_save.done" not in stages or not saved.get("path")
            or m.digest(Path(saved["path"]))!=saved.get("sha256")):
        raise m.ModuleError("postsolve_boundary_unproven","Need returned official halt and unchanged saved physical boundary")
    observed_path=Path(source["run_dir"])/"terminal-readback.json"
    observed=m.read_json(observed_path)
    dispatch=m.read_json(Path(source["run_dir"])/"dispatch.json")
    job_path=Path(dispatch["phases"]["solve"]["response"]["data"]["directory"])/"run.json"
    source_job=m.read_json(job_path)
    if observed.get("pid")!=source["resume_proof"]["engine_pid"] or observed.get("official_halt")!=1:
        raise m.ModuleError("postsolve_observation_mismatch","Need same-engine terminal cycle/count observation")
    root=m._clean_path(work_dir,"work_dir")
    key=uuid.uuid4().hex[:24];run=root/("module-postsolve-"+key);run.mkdir(parents=True,exist_ok=False)
    plan=copy.deepcopy(source)
    plan.pop("interrupted_boundary",None)
    plan.update(plan_id=key,run_id=key,run_dir=str(run),plan_path=str(run/"plan.json"),
        source_root=str(m.CHECKOUT/"src"),solve_script=str(run/"module-solve.py"),render_script=str(run/"module-render.py"),
        checkpoint_path=str(run/"loading.sav"),event_artifact=str(run/"pb-events.json"),cycle_limit=0,
        postsolve_only=True,postsolve_source_plan=source_plan_id,postsolve_source_receipt=str(failed_path),
        postsolve_physical_boundary=saved,postsolve_source_progress=failed["progress"],postsolve_expected=observed,
        postsolve_source_task_id=source_job["task_id"],evidence_status="planned",
        result_kind="postsolve_close_read_save_no_cycle")
    e._write(Path(plan["plan_path"]),plan)
    for phase in ("solve","render"):
        Path(plan[phase+"_script"]).write_text(m.generated_entry(plan,phase),encoding="utf-8")
    dependencies=[Path(source["plan_path"]),failed_path,Path(saved["path"]),Path(plan["resume_event_artifact"]["path"]),observed_path,job_path]
    dependencies.extend(Path(__file__).with_name(name+".py") for name in (
        "module_manifest","module_engine","module_runtime","gui_job","gui_plot","pb_event_provider","rocktesting_adapter",
        "softbonded_runtime","native_3d_plot","native_plot_layout","native_plot_verification","plot_composition",
        "plot_style_contract","semantic_selection","module_capabilities","workflow_recovery"))
    m.REGISTRY.mkdir(parents=True,exist_ok=True)
    e._write(m.REGISTRY/(key+".json"),dict(plan_path=plan["plan_path"],plan_sha256=m.digest(Path(plan["plan_path"])),
        pins={str(path.resolve()):m.digest(path) for path in dependencies}))
    return plan


def finalize_current(engine,plan,receipt,mark):
    """Close/read/save an already-returned solve, preserving current physics."""
    from . import pb_event_provider as pb, module_engine as e, module_manifest as m
    from .gui_plot import present_engine_plot
    if (not plan.get("postsolve_only") or os.getpid()!=plan["resume_proof"]["engine_pid"]
            or engine.fish.get("pb_window_active")!=0 or engine.fish.get(pb.TOKEN)!=plan["event_window"]["window_id"]):
        raise ValueError("Postsolve task requires the same frozen native window")
    start=int(engine.cycle())
    expected=plan["postsolve_expected"]
    if start!=expected["cycle"] or {key:engine.fish.get(key) for key in pb.KEYS}!=expected["counts"]:
        raise ValueError("Postsolve terminal cycle/counters changed")
    prior=m.read_json(Path(plan["resume_event_artifact"]["path"]))
    window=pb.NativeFishWindow(engine,plan["event_window"],event_budget=plan["event_budget"])
    window.start_cycle=prior["start_cycle"];window.last_cycle=start;window.active=True;window.installed=True
    window.resume_events=prior["events"];window.four_boundary=plan["four_event_boundary"]
    mark("postsolve_close.enter",cycle=start)
    packet=window.close("postsolve_only_finalization",progress=mark)
    pb.validate_ucs_payload(packet)
    e._write(Path(plan["event_artifact"]),packet)
    after=loading_state(engine,plan)
    top,bottom=engine.wall.find(1),engine.wall.find(2)
    stress=.5*(-float(top.force_contact()[2])+float(bottom.force_contact()[2]))/after["globals"]["cross_sectional_area"]
    peak=after["globals"]["peak_stress"]
    if after["globals"]["it29_halt_seen"]!=1 or not (peak>0 and abs(stress)<.7*peak):
        raise ValueError("Already-returned solve does not meet the official 70-percent postcondition")
    ledger=copy.deepcopy(plan["resume_ledger"])
    ledger["cumulative_cycles"]+=start-plan["four_event_boundary"]["cycle"]
    progress=plan["postsolve_source_progress"]
    entered=next(item["monotonic"] for item in progress if item["stage"]=="loading.enter")
    returned=next(item["monotonic"] for item in progress if item["stage"]=="official_halt.returned")
    ledger["elapsed_seconds"]+=returned-entered
    engine.command("model update-interval 100")
    engine.command("model save "+e._quote(plan["checkpoint_path"]))
    native=Path(plan["run_dir"])/"authenticated-source-system.p3dat"
    engine.command("plot 'system' export datafile filename "+e._quote(native))
    if loading_state(engine,plan)!=after or int(engine.cycle())!=start:
        raise ValueError("Postsolve save changed physics/history")
    receipt.update(initialized=True,before=after,after=after,cycle_delta=0,loading_ledger=ledger,
        stop_reason="official_postpeak_stop",official_halt_latched=True,current_stress_pa=stress,peak_stress_pa=peak,
        checkpoint=plan["checkpoint_path"],checkpoint_sha256=m.digest(Path(plan["checkpoint_path"])),
        event_artifact=dict(path=plan["event_artifact"],sha256=m.digest(Path(plan["event_artifact"])),events=len(packet["events"]),counts=packet["counts"]),
        source_plot_baseline=dict(path=str(native),sha256=m.digest(native)),solve_or_cycle_submitted=False,
        model_restore_submitted=False,initialization_performed=False,postsolve_only=True,
        physical_loading_source_plan=plan["postsolve_source_plan"],
        physical_loading_provenance=dict(plan_id=plan["postsolve_source_plan"],task_id=plan["postsolve_source_task_id"],
            source_receipt=plan["postsolve_source_receipt"],loading_seconds=returned-entered,
            physical_cycles=start-plan["four_event_boundary"]["cycle"]),
        postprocessing_task_does_not_own_physical_cycles=True,result_kind="official_ucs_postpeak_completion",
        live_plot={"presentation":present_engine_plot(engine,"system","ball",require_model=True)})
    mark("postsolve_close.saved",cycle=start)
