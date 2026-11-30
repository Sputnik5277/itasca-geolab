"""Wave 3A Red-Team Fixes + Wave 3B M3 Five-Slot Compiler & M4 Hook Probes E2E Regression Tests."""
from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path

import pytest

from geolab_v2.admission import AdmissionPipeline
from geolab_v2.capabilities import CapabilityRegistry
from geolab_v2.case_bridge import run_v2_case_closeout
from geolab_v2.catalog_port import VALID_CATALOG_DOMAINS, get_catalog_domain
from geolab_v2.lineage_events import emit_lineage_event
from geolab_v2.mcp_server import build_v2_server
from geolab_v2.supervisor import OutOfProcessSupervisor
from itasca_geolab import errors as err_mod, patterns as pat_mod
from itasca_geolab.bricks.fts_adapter import collect_parity_brick_entries
from itasca_geolab.bricks.theory_case_presets import (
    build_v02_theory_workbench_inputs,
    build_v04_theory_workbench_inputs,
)
from itasca_geolab.bricks.theory_oracle import check_phase_plan_requirements
from itasca_geolab.bricks.theory_workbench import run_theory_workbench
from itasca_geolab.closeout import asset_packager, consolidator
from itasca_geolab.closeout.contracts import CloseoutInput
from itasca_geolab.code.pfc_script_hygiene import ensure_p3dat_crlf_file, read_script_preserve_newlines
from itasca_geolab.code.rea151_linter import find_rea151_violations
from itasca_geolab.code.rule_catalog import RULE_CATALOG
from itasca_geolab.code.s3_plugins import S3CompositionError, resolve_and_validate_s3_plugins
from itasca_geolab.code.slot_backbone import list_backbones
from itasca_geolab.code.slot_compiler import (
    SlotCompileError,
    compile_five_slot_script,
    locate_error_line,
)
from itasca_geolab.core.paths import OWN_LIBRARY_ROOT, PARITY_BRICKS_ROOT
from itasca_geolab.knowledge.fts_store import search_fts
from itasca_geolab.monitor.energy_budget import compute_energy_budget
from itasca_geolab.monitor.hook_probes import (
    CANONICAL_PROBE_IDS,
    HookProbeSpec,
    ProbeGuardError,
    check_m3_m4_script_guards,
    guard_and_prepare_probes,
)
from itasca_geolab.monitor.pb_classifier import classify_pb_event
from itasca_geolab.plot.plot_router import build_plot_plan, write_plot_plan

V02_SRC = Path(r"D:\CodexSidecars\itasca-mcp\own-library\cases\V02_Ding2026_JRMGE_Imbibition")
V04_SRC = Path(r"D:\CodexSidecars\itasca-mcp\own-library\cases\V04_Shi2024_SciRep_WaterPillar")
LIVE_TEMPLATES_DIR = OWN_LIBRARY_ROOT / "templates"


# ==============================================================================
# Wave 3A: Red-to-Green Tests for Red-Team Bugs (R1, R3, R6, R7, R8, R10, R11)
# ==============================================================================

def test_r1_mixed_crlf_lf_program_call_caught_and_healed(tmp_path: Path) -> None:
    mixed = "model new\r\nprogram call 'probe.p3fis'\nmodel solve cycles 100\n"
    viols = find_rea151_violations(mixed, filename="mixed.p3dat")
    assert any(v["rule"] == "PFC9_PROGRAM_CALL_LF_SWALLOW" for v in viols)

    adm = AdmissionPipeline(CapabilityRegistry())
    res_adm = adm.evaluate(product="pfc3d", script_text=mixed, operation="solve", language="dat")
    assert any(v.rule_id == "PFC9_PROGRAM_CALL_LF_SWALLOW" for v in res_adm.violations)

    fp = tmp_path / "mixed.p3dat"
    fp.write_bytes(mixed.encode("utf-8"))
    healed = ensure_p3dat_crlf_file(fp)
    assert "\n" not in healed.replace("\r\n", "")
    assert "; [hygiene] CRLF padding line 1" in healed
    assert not any(v["rule"] == "PFC9_PROGRAM_CALL_LF_SWALLOW" for v in find_rea151_violations(healed, filename="mixed.p3dat"))


def test_r3_energy_budget_excess_not_masked_when_e_break_none() -> None:
    eb = compute_energy_budget(w_boundary=10.0, e_strain=20.0, e_slip=0.0, e_break=None)
    assert eb["E_break"] == 0.0
    assert eb["closure_residual_J"] == pytest.approx(-10.0)
    assert eb["closure_error_pct"] == pytest.approx(100.0)

    eb_bal = compute_energy_budget(w_boundary=25.0, e_strain=15.0, e_slip=5.0, e_break=None)
    assert eb_bal["E_break"] == pytest.approx(5.0)
    assert eb_bal["closure_residual_J"] == 0.0
    assert eb_bal["closure_error_pct"] == 0.0


def test_r6_asset_packager_invalidates_stale_crate_on_png_byte_change(tmp_path: Path) -> None:
    cdir = tmp_path / "V99_ByteChange"
    (cdir / "outputs" / "plots").mkdir(parents=True)
    png = cdir / "outputs" / "plots" / "fig1.png"
    png.write_bytes(b"PNG_V1")
    r1 = asset_packager.package_case_research_object(cdir, verdict="PASS", used_assets=[])
    png.write_bytes(b"PNG_V2_MODIFIED")
    r2 = asset_packager.package_case_research_object(cdir, verdict="PASS", used_assets=[])

    assert r2["ro_crate_sha256"] != r1["ro_crate_sha256"]
    crate = json.loads((cdir / "ro-crate-metadata.json").read_text(encoding="utf-8"))
    fnode = next(n for n in crate["@graph"] if n["@id"] == "outputs/plots/fig1.png")
    assert fnode["sha256"] == hashlib.sha256(b"PNG_V2_MODIFIED").hexdigest()


def test_r7_phase_plan_strips_comments_and_admission_enforces_required_phases() -> None:
    commented = "; model energy mechanical on\n; model large-strain on\n; unload stage 1\nmodel cycle 1\n"
    res = check_phase_plan_requirements(commented, ["ENERGY_ON", "FLAC_LARGE_STRAIN", "CYCLIC_LOAD"])
    assert res["ok"] is False
    assert {m["phase"] for m in res["missing"]} == {"ENERGY_ON", "FLAC_LARGE_STRAIN", "CYCLIC_LOAD"}

    adm = AdmissionPipeline(CapabilityRegistry())
    bad_script = "; @required_phases: ENERGY_ON,FLAC_LARGE_STRAIN\r\nprogram threads 8\r\nmodel new\r\nmodel cycle 10\r\n"
    r_adm = adm.evaluate(product="flac3d", script_text=bad_script, operation="solve", language="dat")
    assert r_adm.admitted is False
    assert "PHASE_PLAN_MISSING_ENERGY_ON" in r_adm.lineage_receipt["intercepted_by"]
    assert "PHASE_PLAN_MISSING_FLAC_LARGE_STRAIN" in r_adm.lineage_receipt["intercepted_by"]


def test_r8_plot_router_blocks_unmeasured_quantities_in_strict_mode() -> None:
    _, hoff = build_v02_theory_workbench_inputs(V02_SRC if V02_SRC.is_dir() else Path("V02_Mock"))
    plan_repro = build_plot_plan(
        case_id="V99_NoData",
        plot_mode="reproduce",
        handoff=hoff,
        process_patterns=("continuous_gradient",),
        available_quantities=[],
        include_three_way_parity=False,
    )
    assert plan_repro["available_quantities"] == []
    assert plan_repro["quantity_source"] == "verified_monitor"
    assert not any(f["layer"] == "L2_process_extension" for f in plan_repro["figures"])
    assert "field_slice" in plan_repro["missing_quantities"]

    plan_orig = build_plot_plan(
        case_id="V99_NoDataOrig",
        plot_mode="original",
        emphasis_tags=("energy_instability",),
        available_quantities=[],
        include_three_way_parity=False,
    )
    assert plan_orig["figures"] == []
    assert "mechanical_energy" in plan_orig["missing_quantities"]


def test_r10_catalog_port_code_and_monitor_domains_and_6_tools(tmp_path: Path) -> None:
    assert "code" in VALID_CATALOG_DOMAINS
    code_cat = get_catalog_domain("code")
    assert code_cat["ok"] is True
    assert len(code_cat["backbones"]) == 6
    assert len(code_cat["s3_plugins"]) == 10
    assert "slot_compiler" in code_cat["l1_entrypoints"]

    mon_cat = get_catalog_domain("monitor")
    assert mon_cat["ok"] is True
    assert len(mon_cat["canonical_probe_ids"]) == 6
    assert len(mon_cat["hook_probes"]) == 12
    assert "hook_probes" in mon_cat["l1_entrypoints"]

    th_cat = get_catalog_domain("theory")
    assert "theory_workbench" in th_cat["l1_entrypoints"]

    sup = OutOfProcessSupervisor(runtime_dir=tmp_path / "rt", enforce_dual_host_lock=False)
    mcp = build_v2_server(sup)
    assert len(asyncio.run(mcp.list_tools())) == 7
    assert len(RULE_CATALOG) == 81


def test_r11_consolidator_blocks_live_own_library_write_under_pytest(tmp_path: Path) -> None:
    live_probe = PARITY_BRICKS_ROOT / "sim_slots" / "PYTEST_LIVE_LEAK_GUARD.json"
    with pytest.raises(PermissionError):
        consolidator._write_json_idempotent(live_probe, {"should": "never_write"})
    assert not live_probe.exists()


# ==============================================================================
# Wave 3B: M3 Dual-Engine Five-Slot Compiler & S3 Plugins & M4 Three-Hook Probes
# ==============================================================================

@pytest.mark.parametrize("engine", ["pfc3d", "flac3d"])
@pytest.mark.parametrize("loading_mode", ["ucs", "triaxial", "bts"])
def test_m3_dual_engine_gold_backbones_compile_and_pass_admission(tmp_path: Path, engine: str, loading_mode: str) -> None:
    res = compile_five_slot_script(
        engine=engine,
        loading_mode=loading_mode,
        s3_plugins=("plugin_moisture_weakening", "plugin_prefab_flaw", "plugin_bedding_dip", "plugin_cavity_hole"),
        probe_ids=CANONICAL_PROBE_IDS,
        case_id=f"T_GOLD_{engine}_{loading_mode}",
        case_dir=tmp_path,
    )
    assert res["ok"] is True
    am = res["assembly_manifest"]
    assert am["gate_verification"]["passed"] is True
    assert am["gate_verification"]["rea151_critical_count"] == 0
    assert am["s3_plugin_ids"] == [
        "plugin_cavity_hole",
        "plugin_bedding_dip",
        "plugin_prefab_flaw",
        "plugin_moisture_weakening",
    ]
    assert len(res["available_quantities"]) == 12

    script_p = Path(res["written_paths"]["script_path"])
    raw_disk = read_script_preserve_newlines(script_p)
    assert "\n" not in raw_disk.replace("\r\n", "")

    adm = AdmissionPipeline(CapabilityRegistry())
    adm_res = adm.evaluate(
        product=engine,
        script_text=raw_disk,
        operation="solve",
        language="dat",
        work_dir=tmp_path,
    )
    assert adm_res.admitted is True, adm_res.violations


def test_a1_s3_permutation_invariance_and_collision_detection() -> None:
    p1 = resolve_and_validate_s3_plugins("pfc3d", ["plugin_moisture_weakening", "plugin_bedding_dip", "plugin_prefab_flaw"])
    p2 = resolve_and_validate_s3_plugins("pfc3d", ["plugin_prefab_flaw", "plugin_moisture_weakening", "plugin_bedding_dip"])
    assert [x.plugin_id for x in p1] == [x.plugin_id for x in p2] == [
        "plugin_bedding_dip",
        "plugin_prefab_flaw",
        "plugin_moisture_weakening",
    ]
    assert len({x.group_slot for x in p1}) == 3

    bad_custom = [
        HookProbeSpec(probe_id="bad_dummy", engine="pfc3d", title="x", hook_cost_class="O1_SCALAR", provides_quantities=())
    ]
    assert len(bad_custom) == 1

    from itasca_geolab.code.s3_plugins import S3PluginSpec
    dup_slot = [
        S3PluginSpec(
            plugin_id="plugin_custom_dup",
            engine="pfc3d",
            sub_phase=25,
            group_slot="s3_bedding",
            title="Duplicate slot",
            lines=("; noop",),
        )
    ]
    with pytest.raises(S3CompositionError, match="GROUP_SLOT_COLLISION"):
        resolve_and_validate_s3_plugins("pfc3d", ["plugin_bedding_dip", "plugin_custom_dup"], custom_plugins=dup_slot)


def test_b1_line_attribution_100pct_and_missing_param_interception(tmp_path: Path) -> None:
    custom_probe = HookProbeSpec(
        probe_id="probe_custom_call",
        engine="pfc3d",
        title="Custom probe with program call",
        hook_cost_class="O1_SCALAR",
        provides_quantities=("custom_q",),
        history_ids=(701,),
        history_interval=50,
        hooks={
            "pre_load": ("program call 'custom_probe.p3fis'", "history interval 50", "history id 701 fish @c_val"),
        },
    )
    res = compile_five_slot_script(
        engine="pfc3d",
        loading_mode="ucs",
        s3_plugins=("plugin_bedding_dip", "plugin_moisture_weakening"),
        probe_ids=("probe_stress_strain", "probe_custom_call"),
        custom_probes=(custom_probe,),
        case_dir=tmp_path,
    )
    am = res["assembly_manifest"]
    disk_lines = read_script_preserve_newlines(res["written_paths"]["script_path"]).splitlines()
    assert len(disk_lines) == am["line_count"]

    for sp in am["spans"]:
        hit = locate_error_line(am, sp["body_start"])
        assert hit is not None
        assert hit["brick_id"] == sp["brick_id"]
        assert hit["slot"] == sp["slot"]

    with pytest.raises(SlotCompileError, match="Missing required parameters"):
        compile_five_slot_script(engine="pfc3d", loading_mode="ucs", params={"emod_dry": None})


def test_c1_probe_guards_5_mutations_and_0_1_based_crack_alignment() -> None:
    base = "model new\nmodel deterministic on\n"
    # 1. Missing `model energy mechanical on` -> auto-injected cleanly
    p_energy = HookProbeSpec(
        probe_id="p_en",
        engine="pfc3d",
        title="energy",
        hook_cost_class="O1_SCALAR",
        provides_quantities=("mechanical_energy",),
        required_engine_flags=("model energy mechanical on",),
        history_ids=(211,),
        history_interval=50,
        hooks={"pre_load": ("history interval 50", "history id 211 mechanical energy-strain")},
    )
    g1 = guard_and_prepare_probes([p_energy], base, engine="pfc3d")
    assert "model energy mechanical on" in g1["auto_injected_flags"]

    # 2..5: interval 1, hot-loop list(), hot-loop fragment compute, colliding history id
    bad_mutations = [
        [HookProbeSpec("p_iv1", "pfc3d", "iv1", "O1_SCALAR", ("stress_strain",), history_ids=(111,), history_interval=1, hooks={"during_step": ("history interval 1",)})],
        [HookProbeSpec("p_list", "pfc3d", "lst", "ON_SCAN", ("stress_strain",), hooks={"during_step": ("for b in list(it.ball.list()): pass",)})],
        [HookProbeSpec("p_frag", "pfc3d", "frg", "O1_SCALAR", ("crack_cloud",), hooks={"during_step": ("fragment compute",)})],
        [
            HookProbeSpec("p_a", "pfc3d", "a", "O1_SCALAR", ("stress_strain",), history_ids=(10,), history_interval=50, hooks={"pre_load": ("history id 10 fish @a",)}),
            HookProbeSpec("p_b", "pfc3d", "b", "O1_SCALAR", ("crack_cloud",), history_ids=(10,), history_interval=50, hooks={"pre_load": ("history id 10 fish @b",)}),
        ],
    ]
    for mut in bad_mutations:
        with pytest.raises(ProbeGuardError):
            guard_and_prepare_probes(mut, base, engine="pfc3d")

    # Script-level check catches fragment compute inside @hook:during_step & unscoped delete
    bad_script = "@hook:during_step\nfragment compute\nball delete\n"
    m34 = check_m3_m4_script_guards(bad_script, product="pfc3d")
    rules = {v["rule_id"] for v in m34}
    assert {"M4_HOTLOOP_FRAGMENT_COMPUTE", "M3_UNSCOPED_DELETE_NO_RANGE"}.issubset(rules)

    # 0/1-based crack alignment: Python payload[1]==1 (tension), 2 (shear) matches FISH normalized mode
    assert classify_pb_event("linearpbond", ["contact", 1, 5.0e6, 0.2])["category"] == "tension"
    assert classify_pb_event("linearpbond", ["contact", 2, 8.0e6, 0.4])["category"] == "shear"


def test_full_e2e_handoff_to_m3_m4_m5_closeout_fts5_rocrate_and_legacy_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not V02_SRC.is_dir():
        pytest.skip("V02 fixture absent")
    monkeypatch.setattr(pat_mod, "PATTERNS_DIR", tmp_path / "patterns")
    monkeypatch.setattr(err_mod, "ERRORS_DIR", tmp_path / "errors")

    cdir = tmp_path / "cases" / "V02_Ding2026_JRMGE_Imbibition"
    for sub in ("outputs", "evidence", "scripts"):
        (cdir / sub).mkdir(parents=True, exist_ok=True)
    for rel in ("outputs/results_summary.json", "outputs/paper_extraction.json", "evidence/autoloop-closeout.json"):
        src_f = V02_SRC / rel
        if src_f.is_file():
            (cdir / rel).write_text(src_f.read_text(encoding="utf-8"), encoding="utf-8")

    # M2 Theory Workbench -> handoff
    spec, hoff = build_v02_theory_workbench_inputs(cdir)
    run_theory_workbench(spec, case_dir=cdir, handoff_spec=hoff, write_back=False)

    # M3 + M4 Compile directly consuming M2 handoff + theory_spec
    comp = compile_five_slot_script(
        engine="pfc3d",
        loading_mode="ucs",
        s3_plugins=("plugin_moisture_weakening",),
        probe_ids=("probe_energy_budget",),
        handoff=hoff,
        theory_spec=spec,
        case_id=spec["case_id"],
        case_dir=cdir,
    )
    assert comp["assembly_manifest"]["eq_ids_bound"]
    assert "field_slice" in comp["available_quantities"]
    assert "mechanical_energy" in comp["available_quantities"]

    # M5 Plot Router consuming M4 probe_manifest (strict verified quantities)
    pe = json.loads((cdir / "outputs" / "paper_extraction.json").read_text(encoding="utf-8"))
    plan = build_plot_plan(
        case_id=spec["case_id"],
        plot_mode="reproduce",
        paper_extraction=pe,
        handoff=hoff,
        probe_manifest=comp["probe_manifest"],
        process_patterns=("continuous_gradient", "interface_jump"),
        gradient_count=6,
    )
    assert plan["quantity_source"] == "verified_monitor"
    write_plot_plan(plan, cdir)

    pb_root = tmp_path / "pb"
    pb_root.mkdir()
    fts_db = tmp_path / "fts.sqlite3"
    db_p = tmp_path / "wf.sqlite3"
    emit_lineage_event(
        event_type="INTAKE_HYDRATED",
        payload={"fts_ids": ["TB-WCM-SPATIOTEMP-IMBIBITION-01"]},
        trace_id="trc-w3-e2e",
        case_id=spec["case_id"],
        case_dir=cdir,
        db_path=db_p,
    )

    # write_back=False must NOT write into pb_root
    dry_res = run_v2_case_closeout(
        spec["case_id"],
        mode="headless_numeric",
        write_back=False,
        cases_root=tmp_path / "cases",
        parity_bricks_root=pb_root,
        fts_db_path=fts_db,
        db_path=db_p,
    )
    assert dry_res["accepted"] is True
    assert not (pb_root / "sim_slots").exists()
    assert not (pb_root / "monitor_probes").exists()

    # write_back=True -> M3/M4 writeback to WATCH + FTS5 + discrete RO-Crate PROV + 0-diff idempotency
    res1 = run_v2_case_closeout(
        spec["case_id"],
        mode="headless_numeric",
        write_back=True,
        cases_root=tmp_path / "cases",
        parity_bricks_root=pb_root,
        fts_db_path=fts_db,
        db_path=db_p,
    )
    assert res1["accepted"] is True
    rcpts = {r["substore"]: r for r in res1["writeback_receipts"]}
    assert rcpts["sim_slots"]["module_id"] == "M3"
    assert rcpts["sim_slots"]["tier"] == "WATCH"
    assert rcpts["sim_slots"]["fts_synced"] is True
    assert rcpts["monitor_probes"]["module_id"] == "M4"
    assert rcpts["monitor_probes"]["tier"] == "WATCH"
    assert rcpts["monitor_probes"]["fts_synced"] is True

    # FTS5 search hits new sim_slots & monitor_probes bricks
    hits_s3 = search_fts("plugin_moisture_weakening", db_path=fts_db)
    hits_m4 = search_fts("probe_seepage_pore", db_path=fts_db)
    assert any(h["collection"] == "parity_bricks_sim_slots" for h in hits_s3)
    assert any(h["collection"] == "parity_bricks_monitor_probes" for h in hits_m4)

    # collect_parity_brick_entries picks them up cleanly
    pb_entries = collect_parity_brick_entries(pb_root)
    assert any(e["collection"] == "parity_bricks_sim_slots" for e in pb_entries)
    assert any(e["collection"] == "parity_bricks_monitor_probes" for e in pb_entries)

    # Discrete PROV nodes (zero comma-joining)
    crate = json.loads((cdir / "ro-crate-metadata.json").read_text(encoding="utf-8"))
    ds = next(x for x in crate["@graph"] if x.get("@id") == "./")
    used_ids = [x["@id"] for x in ds["prov:used"]]
    derived_ids = [x["@id"] for x in ds["prov:wasDerivedFrom"]]
    assert "BB-PFC3D-UCS-V1" in used_ids
    assert "plugin_moisture_weakening" in used_ids
    assert all("," not in x for x in used_ids + derived_ids)

    # Idempotent 2nd run -> 0 net file diff
    before_bytes = {
        p.relative_to(pb_root).as_posix(): p.read_bytes()
        for p in sorted(pb_root.rglob("*.json"))
    }
    res2 = run_v2_case_closeout(
        spec["case_id"],
        mode="headless_numeric",
        write_back=True,
        cases_root=tmp_path / "cases",
        parity_bricks_root=pb_root,
        fts_db_path=fts_db,
        db_path=db_p,
    )
    assert res2["accepted"] is True
    after_bytes = {
        p.relative_to(pb_root).as_posix(): p.read_bytes()
        for p in sorted(pb_root.rglob("*.json"))
    }
    assert before_bytes == after_bytes

    # Verify Decision 2A: all 8 legacy templates remain untouched
    assert len(list(LIVE_TEMPLATES_DIR.glob("*"))) == 8
    assert not (PARITY_BRICKS_ROOT / "sim_slots").exists()
    assert not (PARITY_BRICKS_ROOT / "monitor_probes").exists()
