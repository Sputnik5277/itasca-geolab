"""Wave 2B external objective acceptance gates for M2 Theory Workbench, M5 Dual-Track Plot Router & M7 3-Way Parity."""
from __future__ import annotations

import asyncio
import copy
import json
import sqlite3
from pathlib import Path

import pytest

from geolab_v2.capabilities import CapabilityRegistry
from geolab_v2.case_bridge import run_v2_case_closeout
from geolab_v2.catalog_port import get_catalog_domain
from geolab_v2.knowledge_port import KnowledgePort
from geolab_v2.lineage_events import emit_lineage_event
from geolab_v2.mcp_server import build_v2_server
from geolab_v2.supervisor import OutOfProcessSupervisor
from itasca_geolab import errors as err_mod, patterns as pat_mod
from itasca_geolab.bricks.theory_workbench import (
    TheoryAuditError,
    build_v02_theory_workbench_inputs,
    build_v04_theory_workbench_inputs,
    run_theory_workbench,
)
from itasca_geolab.closeout import writeback as wb_mod
from itasca_geolab.core.paths import OWN_LIBRARY_ROOT
from itasca_geolab.knowledge import fts_store
from itasca_geolab.monitor.postprocess_presets import (
    align_and_compare_three_way,
    parse_pfc9_tab,
    render_three_way_parity_overlay,
)
from itasca_geolab.plot.plot_router import (
    FORBIDDEN_RAINBOW_CMAPS,
    build_plot_plan,
    write_plot_plan,
)

V02_SRC = OWN_LIBRARY_ROOT / "cases" / "V02_Ding2026_JRMGE_Imbibition"
V04_SRC = OWN_LIBRARY_ROOT / "cases" / "V04_Shi2024_SciRep_WaterPillar"


def test_m2_v04_and_v02_real_replay_four_piece_plus_subprocess_plot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if not V04_SRC.is_dir() or not V02_SRC.is_dir():
        pytest.skip("V02/V04 fixtures absent")

    for cname, src_dir, builder, force_sub in (
        ("V04_Shi2024_SciRep_WaterPillar", V04_SRC, build_v04_theory_workbench_inputs, False),
        ("V02_Ding2026_JRMGE_Imbibition", V02_SRC, build_v02_theory_workbench_inputs, True),
    ):
        cdir = tmp_path / "cases" / cname
        (cdir / "outputs").mkdir(parents=True, exist_ok=True)
        (cdir / "outputs" / "paper_extraction.json").write_text(
            (src_dir / "outputs" / "paper_extraction.json").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        spec, hoff = builder(cdir)
        res = run_theory_workbench(
            spec,
            case_dir=cdir,
            handoff_spec=hoff,
            write_back=False,
            force_subprocess_plot=force_sub,
        )
        assert res["ok"] is True
        assert Path(res["derivation_card_path"]).read_text(encoding="utf-8").strip()
        assert len(res["plots"]) >= 2
        for pm in res["plots"]:
            assert Path(pm["out_png"]).stat().st_size > 10_000
        assert len(res["tab_paths"]) >= 4
        for tp in res["tab_paths"].values():
            assert Path(tp).stat().st_size > 20

        hoff_loaded = json.loads(Path(res["handoff_path"]).read_text(encoding="utf-8"))
        assert set(hoff_loaded["slots"].keys()) == {
            "S1_geometry",
            "S2_constitutive",
            "S3_field_or_defect_plugin",
            "S4_boundary",
            "S5_loading",
        }
        assert len(hoff_loaded["required_monitor_probes"]) >= 2
        gal = json.loads(Path(res["gallery_manifest_path"]).read_text(encoding="utf-8"))
        assert gal["category"] == "Theory"
        assert len(gal["items"]) >= 2


def test_m2_six_redlight_mutations_and_no_silent_plot_swallow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cdir = tmp_path / "MutCase"
    (cdir / "outputs").mkdir(parents=True, exist_ok=True)
    spec, hoff = build_v04_theory_workbench_inputs(V04_SRC if V04_SRC.is_dir() else cdir)

    # 1. Paper Dc(0) = 2.36
    s1 = copy.deepcopy(spec)
    s1["equations"][0]["expr"] = "0.49*exp(-x/0.92) + 1.8689"
    with pytest.raises(TheoryAuditError, match="boundary_at"):
        run_theory_workbench(s1, case_dir=cdir, handoff_spec=hoff)

    # 2. Inverted Kozeny-Carman (K0/K)^(1/3)
    s2 = copy.deepcopy(spec)
    for eq in s2["equations"]:
        if eq["eq_id"] == "V04_Eq15_KC":
            eq["expr"] = "phi0*(K0/K)**(1/3)"
    with pytest.raises(TheoryAuditError, match="non_decreasing"):
        run_theory_workbench(s2, case_dir=cdir, handoff_spec=hoff)

    # 3. Auxetic Table 1 K=3.1 < G=6.2
    s3 = copy.deepcopy(spec)
    s3["constants"]["K_sand"] = 3.1
    s3["constants"]["G_sand"] = 6.2
    with pytest.raises(TheoryAuditError, match="outside physical_bounds|inequality"):
        run_theory_workbench(s3, case_dir=cdir, handoff_spec=hoff)

    # 4. 1000x MPa vs GPa unit-magnitude bound violation
    s4 = copy.deepcopy(spec)
    s4["constants"]["K_sand"] = 6200.0
    with pytest.raises(TheoryAuditError, match="physical_bounds"):
        run_theory_workbench(s4, case_dir=cdir, handoff_spec=hoff)

    # 5. assert_peak_exists on strictly monotonic curve
    s5 = copy.deepcopy(spec)
    for eq in s5["equations"]:
        if eq["eq_id"] == "V04_Coal_Piecewise_Stress":
            eq["piecewise"] = [{"when": "else", "expr": "710.0 * eps_ax"}]
    with pytest.raises(TheoryAuditError, match="assert_peak_exists"):
        run_theory_workbench(s5, case_dir=cdir, handoff_spec=hoff)

    # 6. Missing matplotlib + invalid GEOLAB_PLOT_PYTHON raises THEORY_PLOT_RENDER_FAILED (never silent 0-plot PASS)
    monkeypatch.setenv("GEOLAB_PLOT_PYTHON", str(tmp_path / "nonexistent_python.exe"))
    with pytest.raises(RuntimeError, match="THEORY_PLOT_RENDER_FAILED"):
        run_theory_workbench(spec, case_dir=cdir, handoff_spec=hoff, force_subprocess_plot=True)


def test_m5_dual_track_router_reproduce_vs_original_and_overflow(tmp_path: Path) -> None:
    if not V02_SRC.is_dir():
        pytest.skip("V02 fixture absent")
    pe = json.loads((V02_SRC / "outputs" / "paper_extraction.json").read_text(encoding="utf-8"))
    _, hoff = build_v02_theory_workbench_inputs(V02_SRC)

    plan_repro = build_plot_plan(
        case_id="V02_Ding2026_JRMGE_Imbibition",
        plot_mode="reproduce",
        paper_extraction=pe,
        handoff=hoff,
        process_patterns=("continuous_gradient", "interface_jump"),
        gradient_count=6,
        gradient_labels=["0%", "20%", "40%", "60%", "77%", "100%"],
        requested_cmaps={"TPL-02": "jet", "Fig. 13 (a, b)": "rainbow"},
    )
    assert plan_repro["slot_validator_ok"] is True
    assert plan_repro["style_locked_pct"] == 100.0
    assert any(f["layer"] == "L1_paper_1to1" for f in plan_repro["figures"])
    assert any(f["layer"] == "L2_process_extension" for f in plan_repro["figures"])
    assert all(f["colormap"] not in FORBIDDEN_RAINBOW_CMAPS for f in plan_repro["figures"])
    assert any(f.get("cmap_replaced") is True for f in plan_repro["figures"])
    tiers = {f.get("tier") for f in plan_repro["figures"] if f["template_id"] == "TPL-02"}
    assert tiers == {"main", "appendix"}

    plan_orig = build_plot_plan(
        case_id="Ch5_Self_Imbibition",
        plot_mode="original",
        handoff=hoff,
        emphasis_tags=("wet_dry_front", "ae_precursor", "continuous_gradient"),
        available_quantities=("field_slice", "ae_moment_tensor", "displacement_cloud", "crack_cloud"),
        gradient_count=6,
    )
    assert plan_orig["slot_validator_ok"] is True
    assert plan_orig["style_locked_pct"] == 100.0
    assert not any(f["layer"] == "L1_paper_1to1" for f in plan_orig["figures"])
    assert {"TPL-01", "TPL-02", "TPL-05", "MON-01-3D", "PUB-01", "PAR-01"}.issubset(
        {f["template_id"] for f in plan_orig["figures"]}
    )
    p_out = write_plot_plan(plan_orig, tmp_path / "orig_case")
    assert p_out.is_file()


def test_m7_three_way_normalized_parity_and_unit_mismatch_guard(tmp_path: Path) -> None:
    spec, hoff = build_v04_theory_workbench_inputs(V04_SRC if V04_SRC.is_dir() else tmp_path)
    cdir = tmp_path / "ThreeWayCase"
    (cdir / "outputs").mkdir(parents=True)
    res = run_theory_workbench(spec, case_dir=cdir, handoff_spec=hoff)
    tab_pts = parse_pfc9_tab(res["tab_paths"]["V04_Eq5_Dc"])
    # Sim reported in % x fraction, Exp in fraction x fraction
    sim_pts = [(x * 100.0, y * 0.98) for x, y in tab_pts]
    exp_pts = [(0.0, 1.0), (0.5, 0.77), (1.0, 0.46)]
    aligned = align_and_compare_three_way(
        theory_points=tab_pts,
        sim_points=sim_pts,
        exp_points=exp_pts,
        x_units=("fraction", "%", "fraction"),
        y_units=("fraction", "fraction", "fraction"),
        target_x_unit="fraction",
        target_y_unit="fraction",
        n_grid=40,
    )
    assert aligned["ok"] is True
    assert aligned["sim_vs_theory_peak_rel_err_pct"] == pytest.approx(2.0, abs=0.2)
    out_png = cdir / "outputs" / "plots" / "v04_three_way_dc.png"
    r_png = render_three_way_parity_overlay(
        aligned,
        title="V04 Three-Way Parity: Dc(Sw)",
        xlabel=r"Water Saturation $S_w$ (-)",
        ylabel=r"Softening Coefficient $D_c$ (-)",
        out_png=out_png,
    )
    assert r_png["size_bytes"] > 10_000

    with pytest.raises(ValueError, match="Incompatible unit families"):
        align_and_compare_three_way(
            theory_points=tab_pts,
            sim_points=sim_pts,
            x_units=("MPa", "m", "fraction"),
            y_units=("fraction", "fraction", "fraction"),
        )


def test_round2_full_loop_writeback_fts_rocrate_idempotency_and_6_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if not V04_SRC.is_dir():
        pytest.skip("V04 fixture absent")
    monkeypatch.setattr(pat_mod, "PATTERNS_DIR", tmp_path / "patterns")
    monkeypatch.setattr(err_mod, "ERRORS_DIR", tmp_path / "errors")
    pb_root = tmp_path / "pb"
    pb_root.mkdir()
    monkeypatch.setattr(wb_mod, "DEFAULT_FEEDBACK_DIR", pb_root / "cases_feedback")

    cdir = tmp_path / "cases" / "V04_Shi2024_SciRep_WaterPillar"
    for sub in ("outputs", "evidence", "scripts"):
        (cdir / sub).mkdir(parents=True, exist_ok=True)
    for rel in ("outputs/results_summary.json", "outputs/paper_extraction.json", "evidence/autoloop-closeout.json"):
        src_f = V04_SRC / rel
        if src_f.is_file():
            (cdir / rel).write_text(src_f.read_text(encoding="utf-8"), encoding="utf-8")

    spec, hoff = build_v04_theory_workbench_inputs(cdir)
    run_theory_workbench(spec, case_dir=cdir, handoff_spec=hoff, write_back=False)
    pe = json.loads((cdir / "outputs" / "paper_extraction.json").read_text(encoding="utf-8"))
    plan = build_plot_plan(
        case_id="V04_Shi2024_SciRep_WaterPillar",
        plot_mode="reproduce",
        paper_extraction=pe,
        handoff=hoff,
        process_patterns=("multi_width", "interface_jump"),
        gradient_count=6,
    )
    write_plot_plan(plan, cdir)

    fts_db = tmp_path / "fts.sqlite3"
    db_p = tmp_path / "wf.sqlite3"
    tid = "trc-r2-e2e-v04"
    emit_lineage_event(
        event_type="INTAKE_HYDRATED",
        payload={"fts_ids": ["ERRATA-V04-DISC-01"]},
        trace_id=tid,
        case_id="V04_Shi2024_SciRep_WaterPillar",
        case_dir=cdir,
        db_path=db_p,
    )

    res1 = run_v2_case_closeout(
        "V04_Shi2024_SciRep_WaterPillar",
        mode="headless_numeric",
        write_back=True,
        trace_id=tid,
        cases_root=tmp_path / "cases",
        parity_bricks_root=pb_root,
        fts_db_path=fts_db,
        db_path=db_p,
    )
    assert res1["accepted"] is True
    rcpts = {r["substore"]: r for r in res1["writeback_receipts"]}
    assert rcpts["theory_bundles"]["module_id"] == "M2"
    assert rcpts["theory_bundles"]["fts_synced"] is True
    assert rcpts["theory_bundles"]["sha256"]
    assert rcpts["plot_routing_rules"]["module_id"] == "M5"
    assert rcpts["plot_routing_rules"]["fts_synced"] is True
    assert rcpts["plot_routing_rules"]["sha256"]

    # FTS5 recall check for TBUNDLE & PRULE
    assert fts_store.get_entry_by_id("TBUNDLE-V04", db_path=fts_db) is not None
    assert fts_store.get_entry_by_id("PRULE-V04", db_path=fts_db) is not None

    # RO-Crate PROV symmetric check
    rc = json.loads((cdir / "ro-crate-metadata.json").read_text(encoding="utf-8"))
    ds = next(x for x in rc["@graph"] if x.get("@id") == "./")
    derived = {x["@id"] for x in ds["prov:wasDerivedFrom"]}
    assert {"TBUNDLE-V04", "PRULE-V04"}.issubset(derived)
    assert {"@id": "ERRATA-V04-DISC-01"} in ds["prov:used"]

    # Idempotency on 2nd closeout
    tb_before = (pb_root / "theory_bundles" / "TBUNDLE-V04.json").read_bytes()
    pr_before = (pb_root / "plot_routing_rules" / "PRULE-V04.json").read_bytes()
    res2 = run_v2_case_closeout(
        "V04_Shi2024_SciRep_WaterPillar",
        mode="headless_numeric",
        write_back=True,
        trace_id=tid,
        cases_root=tmp_path / "cases",
        parity_bricks_root=pb_root,
        fts_db_path=fts_db,
        db_path=db_p,
    )
    assert res2["accepted"] is True
    assert (pb_root / "theory_bundles" / "TBUNDLE-V04.json").read_bytes() == tb_before
    assert (pb_root / "plot_routing_rules" / "PRULE-V04.json").read_bytes() == pr_before

    # Control-plane invariant: strictly 6 tools + updated catalog domains
    sup = OutOfProcessSupervisor(tmp_path / "sup_rt", enforce_dual_host_lock=False)
    mcp = build_v2_server(sup)
    assert len(asyncio.run(mcp.list_tools())) == 6
    assert "theory_workbench" in get_catalog_domain("theory")["l1_entrypoints"]
    assert "plot_router" in get_catalog_domain("plot")["l1_entrypoints"]
    assert "three_way_parity" in get_catalog_domain("postprocess")["l1_entrypoints"]
