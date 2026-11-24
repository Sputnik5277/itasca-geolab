"""IT26 shared seams. Controlled fixtures do not establish native GUI success."""

import copy
from pathlib import Path

import pytest

from itasca_personal import module_manifest as manifest
from itasca_personal import plot_composition
from itasca_personal import softbonded_adapter as adapter
from itasca_personal import softbonded_plot as plot
from itasca_personal import softbonded_runtime as runtime
from itasca_personal.native_plot_verification import build_expected_native_plot, verify_native_plot
from tests import test_softbonded_adapter as provider_fixtures

engine = provider_fixtures.engine
plan = provider_fixtures.plan


def groups(engine, plan):
    return [
        adapter.state(engine, plan, ["softbonded.stress." + a, "softbonded.strain." + a]) for a in ("xx", "yy", "zz")
    ]


def test_merge_has_all_six_full_histories(engine, plan):
    result = runtime.merge_groups(plan, groups(engine, plan))
    assert set(result["histories"]) == set(plan["monitor_bindings"])
    assert len(result["group_receipts"]) == 3 and result["observed_points"] == 12
    assert all(len(h["samples"]) == 2 for h in result["histories"].values())


@pytest.mark.parametrize("bad", ["pid", "cycle", "domain", "reference", "step", "missing"])
def test_merge_rejects_group_drift(engine, plan, bad):
    parts = groups(engine, plan)
    if bad == "pid":
        parts[1]["engine_pid"] += 1
    if bad == "cycle":
        parts[1]["cycle"] += 1
    if bad == "domain":
        parts[1]["domain_lengths"]["x"] += 0.001
    if bad == "reference":
        parts[1]["globals"]["Lx0"] += 0.001
    if bad == "step":
        parts[1]["histories"]["softbonded.stress.yy"]["samples"][0][0] += 1
    if bad == "missing":
        parts.pop()
    with pytest.raises(ValueError):
        runtime.merge_groups(plan, parts)


def proof_fixture(tmp_path):
    script, source = tmp_path / "restore.py", tmp_path / "bound.sav"
    admission = dict(
        plan_id="a" * 24,
        run_id="a" * 24,
        stage_id="final",
        checkpoint_generation="a" * 64,
        checkpoint_source=str(source),
        entry_script=str(script),
    )
    instance = dict(instance_id="own-instance", pid=1234)
    terminal = dict(
        status="completed",
        bridge_instance=instance.copy(),
        data=dict(task_id="own-task", entry_script=str(script), start_time=1, end_time=20),
    )
    result = dict(
        state="completed",
        run_id="a" * 24,
        stage_id="final",
        phase="restore_import",
        code_stage="restore_import",
        engine_pid=1234,
        validated_import=True,
        checkpoint=str(source),
        checkpoint_generation="a" * 64,
        checkpoint_sha256="a" * 64,
        progress=[dict(stage="model_restore.enter", source=str(source), generation="a" * 64, utc_epoch=10)],
    )
    submitted = dict(ok=True, data=dict(task_id="own-task"))
    return result, admission, script, submitted, terminal, instance, "own-task"


def test_own_restore_proof(tmp_path):
    args = proof_fixture(tmp_path)
    proof = runtime.validate_restore_proof(*args)
    assert proof["task_id"] == "own-task" and proof["generation"] == "a" * 64


@pytest.mark.parametrize(
    "bad",
    [
        "generation",
        "status_task",
        "submitted_task",
        "pid",
        "instance",
        "entry",
        "run",
        "stage",
        "source",
        "restore_source",
        "window",
    ],
)
def test_restore_proof_rejects_foreign_evidence(tmp_path, bad):
    args = proof_fixture(tmp_path)
    result, admission, script, submitted, terminal, instance, task = args
    if bad == "generation":
        result["checkpoint_generation"] = "b" * 64
    if bad == "status_task":
        terminal["data"]["task_id"] = "foreign"
    if bad == "submitted_task":
        submitted["data"]["task_id"] = "foreign"
    if bad == "pid":
        result["engine_pid"] = 5678
    if bad == "instance":
        terminal["bridge_instance"]["instance_id"] = "foreign"
    if bad == "entry":
        terminal["data"]["entry_script"] = str(tmp_path / "foreign.py")
    if bad == "run":
        result["run_id"] = "b" * 24
    if bad == "stage":
        result["stage_id"] = "foreign"
    if bad == "source":
        result["checkpoint"] = str(tmp_path / "foreign.sav")
    if bad == "restore_source":
        result["progress"][0]["source"] = str(tmp_path / "foreign.sav")
    if bad == "window":
        result["progress"][0]["utc_epoch"] = 21
    with pytest.raises(ValueError):
        runtime.validate_restore_proof(*args)


def plot_fixture(engine, plan):
    current = runtime.merge_groups(plan, groups(engine, plan))
    request = dict(
        schema_version=2,
        plot_name="native_zz",
        model={"items": ["native_system"]},
        layout=copy.deepcopy(plot.DEFAULT_LAYOUT),
        style=copy.deepcopy(plot.DEFAULT_STYLE),
        panels=[
            dict(
                id="axial",
                curves=[
                    dict(
                        id="zz", x="softbonded.strain.zz", y="softbonded.stress.zz", mode="history", label="轴向正应力"
                    )
                ],
            )
        ],
    )
    context = dict(
        product="pfc3d",
        dimension="3d",
        version="9.0",
        stage=plan["stage_id"],
        run_id=plan["run_id"],
        cycle=20,
        source_plot=dict(name="system", available=True),
        bindings=current["histories"],
        assembly=dict(dimension="3d", source_item_count=6, camera={"eye": {"x": 0, "y": -1, "z": 0.4}}),
    )
    return request, context


def test_public_3d_compiler_preserves_camera_items_and_independent_expected(engine, plan):
    request, context = plot_fixture(engine, plan)
    before = copy.deepcopy(context)
    compiled = plot_composition.compile_composition(request, context)
    assert context == before and compiled["chart_item_index"] == 7
    assert compiled["commands"][0] == "plot 'system' copy 'native_zz'"
    assert not any("view" in c or "delete" in c or "map" in c for c in compiled["commands"])
    expected = build_expected_native_plot(request, context)
    assert expected["status"] == "ready" and expected["charts"][0]["vs"] == "e_zz"
    assert verify_native_plot(request, context, "unrecognized native export")["status"] == "unknown"


@pytest.mark.parametrize("bad", ["product", "camera", "layout", "unit", "range", "panel_title", "model_title", "canvas"])
def test_3d_rejects_unsupported_declarations(engine, plan, bad):
    request, context = plot_fixture(engine, plan)
    if bad == "product":
        context["product"] = "flac3d"
    if bad == "camera":
        context["assembly"]["camera"] = {}
    if bad == "layout":
        request["layout"]["model_projection"] = "xy"
    if bad == "unit":
        request["panels"][0]["curves"][0]["y_unit"] = "MPa"
    if bad == "range":
        request["panels"][0]["axes"] = {"y_min": 0}
    if bad == "panel_title":
        request["panels"][0]["title"] = "ignored"
    if bad == "model_title":
        request["model"]["title"] = "ignored"
    if bad == "canvas":
        request["canvas_size"] = [100, 100]
    with pytest.raises(ValueError):
        plot.compile_composition(request, context)


def test_formal_restore_admission_is_exact_and_source_bound(tmp_path, monkeypatch):
    monkeypatch.setattr(manifest, "REGISTRY", tmp_path / "registry")
    from itasca_personal import case_workflow

    monkeypatch.setattr(case_workflow, "_check_product", lambda *a: None)
    source = tmp_path / "source.sav"
    source.write_bytes(b"fixture")
    plan = runtime.build_plan(
        checkpoint_path=str(source), source_branch="triax-p10000", work_dir=str(tmp_path / "runs")
    )
    entry = Path(plan["restore_import_script"])
    admission = manifest.admission(entry, entry.read_text(), reserve_hops=False)
    assert admission["module_phase"] == "restore_import" and "reservations" not in admission
    assert admission["checkpoint_generation"] == manifest.digest(source)
    with pytest.raises(ValueError):
        manifest.admission(entry, entry.read_text() + "\n# changed", reserve_hops=False)
    assert plan["solve_script"] == "" and plan["cycle_limit"] == 0
    with pytest.raises((ValueError, OSError)):
        manifest.completed_checkpoint(plan)
