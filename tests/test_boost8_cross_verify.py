"""Red->Green cross-verify regression suite for the 8 boost fixes."""
from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path
from typing import Any

import pytest


# --- Step 1: gui_render_sidecar warm-state cleanup & idempotent plot create ---
def test_step1_sidecar_warm_reuse_cleans_state_and_default_codegen_idempotent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from geolab_v2.drivers.gui_render_sidecar import GuiRenderSidecarDriver
    from geolab_v2.drivers import DriverJobSpec

    code = GuiRenderSidecarDriver._build_default_render_code(
        "pfc3d", "C:/a.sav", "C:/a.png", "Test", prj_str=None
    )
    assert "plot 'v2_pub' delete" in code
    assert "plot 'v2_pub' clear" in code
    assert "try:\n    itasca.command(\"plot create 'v2_pub'\")" in code

    executed: list[str] = []
    out_png = tmp_path / "out.png"

    class _FakeACL:
        def health(self, timeout: float = 1.5) -> dict[str, Any]:
            return {"ok": True}

        def execute_code(self, py: str, timeout: float = 60.0) -> dict[str, Any]:
            executed.append(py)
            if "export bitmap" in py or "RENDER_MARKER" in py:
                ihdr = struct.pack(">IIBBBBB", 16, 16, 8, 2, 0, 0, 0)
                def _chunk(t: bytes, d: bytes) -> bytes:
                    return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
                out_png.write_bytes(b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IEND", b""))
            return {"ok": True}

    class _FakeProc:
        pid = 99999

    from geolab_v2.capabilities import CapabilityRegistry
    drv = GuiRenderSidecarDriver(CapabilityRegistry(), keep_warm=True, idle_ttl_s=0.0)
    drv._warm_proc = _FakeProc()  # type: ignore[assignment]
    drv._warm_product = "pfc3d"
    drv._warm_acl = _FakeACL()  # type: ignore[assignment]
    drv._warm_epoch = "ep1"
    drv._warm_port = 19999

    monkeypatch.setattr("geolab_v2.drivers.gui_render_sidecar.is_pid_alive", lambda pid: True)
    monkeypatch.setattr("geolab_v2.drivers.gui_render_sidecar.get_main_window_handle", lambda pid, expected_title_tokens=(): 12345)

    events: list[tuple[str, dict[str, Any]]] = []
    spec = DriverJobSpec(
        job_id="j_warm_1",
        product="pfc3d",
        operation="render",
        script_text="",
        output_png_name="out.png",
        extra={"custom_python_code": "# RENDER_MARKER\n", "save_project": False},
    )
    outcome = drv.run(spec, tmp_path, tmp_path / "dumps", lambda ev, pl: events.append((ev, pl)), lambda pid, job: None)
    assert outcome.status == "SUCCEEDED"
    assert len(executed) >= 2, f"Expected warm cleanup call before render, got {len(executed)} calls"
    assert "plot 'v2_pub' delete" in executed[0]
    assert "globals().pop" in executed[0]
    assert "RENDER_MARKER" in executed[-1]
    assert any(ev == "SIDECAR_WARM_CLEANED" for ev, _ in events)


# --- Step 2: case_bridge idempotent plot create + red/blue cracks & 3/4 cutaway presets ---
def test_step2_case_bridge_idempotent_and_new_presets() -> None:
    from geolab_v2.case_bridge import (
        REPLAY_SCRIPT_TEMPLATE,
        VALID_V2_PRESETS,
        build_v2_preset_render_code,
    )

    for prod in ("pfc3d", "flac3d"):
        tpl = REPLAY_SCRIPT_TEMPLATE[prod]
        assert "plot 'v2_pub' delete" in tpl
        assert "try:\n    itasca.command(\"plot create 'v2_pub'\")" in tpl

    assert "pfc_cracks_red_blue" in VALID_V2_PRESETS["pfc3d"]
    assert "flac_3quarter_cutaway" in VALID_V2_PRESETS["flac3d"]

    pfc_code = build_v2_preset_render_code(
        "pfc3d", "pfc_cracks_red_blue", "C:/a.sav", "C:/a.png", "Cracks"
    )
    assert "try:\n    itasca.command(\"plot create 'v2_pub'\")" in pfc_code
    assert "transparency" in pfc_code
    assert "color 'red'" in pfc_code and "color 'blue'" in pfc_code
    assert "tension" in pfc_code and "shear" in pfc_code
    assert "label 'Default=Tension_Crack' active on color 'red'" in pfc_code
    assert "label 'Default=Shear_Crack' active on color 'blue'" in pfc_code
    assert "label 'Tension_Crack' active on color 'red'" in pfc_code
    assert "label 'Shear_Crack' active on color 'blue'" in pfc_code
    assert "color-by uniform" not in pfc_code
    rock_code = build_v2_preset_render_code("pfc3d", "rock_mode_b", "C:/a.sav", "C:/a.png", "Rock")
    assert "color-by uniform" not in rock_code

    flac_code = build_v2_preset_render_code(
        "flac3d", "flac_3quarter_cutaway", "C:/f.sav", "C:/f.png", "Cutaway"
    )
    assert "keep_3q" in flac_code
    assert "method average" in flac_code
    assert "range position-x" not in flac_code


# --- Step 3: plot_router normalization, L1 dedup, and execute_plot_plan ---
def test_step3_plot_router_normalize_dedup_and_execute(tmp_path: Path) -> None:
    from itasca_geolab.plot.plot_router import build_plot_plan, execute_plot_plan, write_plot_plan

    pe = {
        "figure_triage_table": [
            {"paper_fig_id": "Fig. 4", "template_id": "PUB-01", "observable": "UCS vs saturation"},
            {"paper_fig_id": "Fig. 7", "template_id": "PUB-04", "observable": "Energy budget A"},
            {"paper_fig_id": "Fig. 8", "template_id": "PUB-04", "observable": "Energy budget B"},
            {"paper_fig_id": "Fig. 9", "template_id": "PUB-04", "observable": "Energy budget C"},
            {"paper_fig_id": "Fig. 12", "template_id": "MON-01-3D", "observable": "3D AE evolution A"},
            {"paper_fig_id": "Fig. 13", "template_id": "MON-01-3D", "observable": "3D AE evolution B"},
            {"paper_fig_id": "Fig. 15", "template_id": "PUB-06", "observable": "3D crack cloud cutaway"},
        ]
    }
    plan = build_plot_plan(case_id="TEST_CASE", plot_mode="reproduce", paper_extraction=pe)
    figs = plan["figures"]
    # Every figure has normalized figure_id, slot, engine
    for f in figs:
        assert f["figure_id"] == f["fig_id"]
        assert f["slot"] == f["slot_kind"]
        assert f["engine"] in ("matplotlib", "itasca_gui")
    # Deduplicated PUB-04 and MON-01-3D
    pub04 = [f for f in figs if f["template_id"] == "PUB-04"]
    mon3d = [f for f in figs if f["template_id"] == "MON-01-3D"]
    assert len(pub04) == 3, f"Expected 3 distinct 1:1 paper PUB-04 figures, got {len(pub04)}"
    assert len(mon3d) == 2, f"Expected 2 distinct 1:1 paper MON-01-3D figures, got {len(mon3d)}"
    assert {f["paper_fig_id"] for f in pub04} == {"Fig. 7", "Fig. 8", "Fig. 9"}
    assert {f["paper_fig_id"] for f in mon3d} == {"Fig. 12", "Fig. 13"}

    # Execute bridge
    case_dir = tmp_path / "TEST_CASE"
    write_plot_plan(plan, case_dir)
    plots_dir = case_dir / "outputs" / "plots"
    plots_dir.mkdir(parents=True, exist_ok=True)
    (plots_dir / "PUB-01_UCS.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")

    res = execute_plot_plan(case_dir, write_receipt=True, allow_unproven_existing=True)
    assert res["ok"] is True
    assert res["total_planned"] == len(figs)
    assert res["existing_count"] >= 1
    assert (case_dir / "outputs" / "plot_execution_receipt.json").is_file()


# --- Step 4: mcp_server itasca_pipeline postprocess & plot_execute ---
def test_step4_mcp_pipeline_postprocess_and_plot_execute(tmp_path: Path) -> None:
    import asyncio
    from fastmcp import Client
    from geolab_v2.mcp_server import build_v2_server
    from itasca_geolab.plot.plot_router import build_plot_plan, write_plot_plan

    mcp = build_v2_server()
    cases_root = tmp_path / "cases"
    cdir = cases_root / "CMP_TEST_PIPE"
    (cdir / "outputs" / "plots").mkdir(parents=True, exist_ok=True)
    plan = build_plot_plan(case_id="CMP_TEST_PIPE", plot_mode="original", emphasis_tags=("damage",))
    write_plot_plan(plan, cdir)

    ext_dir = cdir / "outputs" / "extract"
    ext_dir.mkdir(parents=True, exist_ok=True)
    (ext_dir / "wave_m1_manifest.json").write_text(json.dumps({"step": 100, "n_balls": 50}), encoding="utf-8")
    (ext_dir / "cracks_dfn.csv").write_text(
        "id,mode,x,y,z,nx,ny,nz,radius,gap,slip,age\n"
        "1,tension,0.001,0.002,0.010,0,0,1,0.002,1e-5,0.0,0.01\n"
        "2,shear,0.002,0.001,0.012,0,1,0,0.002,0.0,2e-5,0.02\n"
        "3,tension,-0.001,0.001,0.020,1,0,0,0.002,1.5e-5,0.0,0.03\n",
        encoding="utf-8",
    )

    async def _run() -> tuple[dict[str, Any], dict[str, Any]]:
        async with Client(mcp) as client:
            r1 = await client.call_tool("itasca_pipeline", {
                "stage": "plot_execute",
                "case_id": "CMP_TEST_PIPE",
                "params": {"cases_root": str(cases_root)},
                "write_outputs": True,
            })
            r2 = await client.call_tool("itasca_pipeline", {
                "stage": "postprocess",
                "case_id": "CMP_TEST_PIPE",
                "params": {"cases_root": str(cases_root), "extract_dir": str(ext_dir), "modules": ["ae"], "render_plots": False},
                "write_outputs": True,
            })
            d1 = json.loads(r1.content[0].text)
            d2 = json.loads(r2.content[0].text)
            return d1, d2

    res_exec, res_pp = asyncio.run(_run())
    assert res_exec["ok"] is True, res_exec
    assert res_exec["stage"] == "plot_execute"
    assert isinstance(res_exec["receipts"], list)
    assert res_pp["ok"] is True, res_pp
    assert res_pp["stage"] == "postprocess"
    assert "postprocess" in res_pp


# --- Step 5: ae_3d_bubble_plot info-box clearance below Y (mm) label ---
def test_step5_ae_3d_board_infobox_no_overlap_with_ylabel(tmp_path: Path) -> None:
    import inspect
    from itasca_geolab.plot import ae_3d_bubble_plot as mod

    src = inspect.getsource(mod.render_ae_3d_evolution_board)
    assert "-0.055" not in src, "Old overlapping y=-0.055 text2D position still present"
    assert "-0.22" in src

    out_png = tmp_path / "ae_board.png"
    events = [
        {"x": 0.005 * (i % 5 - 2), "y": 0.004 * ((i // 5) % 5 - 2), "z": 0.01 + 0.008 * i, "m0": 1.0 + i, "tau": 0.1 * (i + 1) / 10.0, "n_cracks": 1}
        for i in range(10)
    ]
    res = mod.render_ae_3d_evolution_board(
        [{"row_label": "Dry", "events": events, "stress_tau": [0.0, 0.5, 1.0], "stress_mpa": [0.0, 40.0, 20.0]}],
        out_png,
        suptitle="AE 3D Clearance Test",
        dpi=100,
    )
    assert out_png.is_file() and res["size_bytes"] > 10_000


# --- Step 6: moment_tensor_ae resolve_effective_dt_thresh span/25 auto-scale ---
def test_step6_moment_tensor_dt_thresh_autoscale() -> None:
    from itasca_geolab.monitor.moment_tensor_ae import invert_cracks_to_ae_events, resolve_effective_dt_thresh

    # 100 cracks over span=0.10s with dt_thresh=0.02 (> span/25 = 0.004)
    cracks = [
        {
            "id": i + 1, "mode": "tension",
            "x": 0.001 * (i % 5), "y": 0.001 * ((i // 5) % 5), "z": 0.01 + 0.0005 * i,
            "nx": 0.0, "ny": 0.0, "nz": 1.0,
            "radius": 0.002, "gap": 1e-5, "slip": 0.0,
            "age": 0.001 * i,
        }
        for i in range(100)
    ]
    span = 0.099
    eff = resolve_effective_dt_thresh(cracks, 0.02)
    assert eff == pytest.approx(max(span / 120.0, 1.0e-5), rel=1e-6), f"Expected auto-scaled dt_thresh, got {eff}"

    # Well-scaled long run (span=10.0s, dt_thresh=0.02 <= 0.4) should NOT be rescaled
    long_cracks = [dict(c, age=0.1 * i) for i, c in enumerate(cracks)]
    assert resolve_effective_dt_thresh(long_cracks, 0.02) == pytest.approx(0.02)

    # Small (<20) crack list preserves explicit dt_thresh
    assert resolve_effective_dt_thresh(cracks[:5], 0.02) == pytest.approx(0.02)

    # End-to-end inversion produces fine-grained events instead of collapsing into 1 mega-event
    events = invert_cracks_to_ae_events(cracks, d_thresh=0.05, dt_thresh=0.02)
    assert len(events) >= 20, f"Expected fine-grained AE events, got {len(events)}"


# --- Step 7: closeout plot_plan reconciliation & png_sanity low-contrast degeneracy ---
def test_step7_png_sanity_low_contrast_and_closeout_plot_plan_reconcile(tmp_path: Path) -> None:
    from PIL import Image
    from itasca_geolab.closeout.png_sanity import validate_png_visual_sanity
    from itasca_geolab.closeout.closeout_service import reconcile_plot_plan_with_disk
    from itasca_geolab.closeout.contracts import CloseoutInput
    from itasca_geolab.closeout.closeout_service import run_closeout_bundle
    from itasca_geolab.plot.plot_router import build_plot_plan, write_plot_plan

    # 1. Nearly-monochrome / low-contrast PNG (white canvas with 3 near-white pixels -> old len(samples)>=3 missed this!)
    low_c = tmp_path / "low_contrast.png"
    im = Image.new("RGB", (800, 600), (252, 252, 252))
    im.putpixel((0, 0), (250, 250, 250))
    im.putpixel((33, 25), (255, 255, 255))
    im.save(low_c)
    with pytest.raises(ValueError, match="low-contrast|monochrome"):
        validate_png_visual_sanity(low_c)

    # 2. Mostly blank white canvas with only 1 high-contrast dot (>99.5% identical pixels)
    blank_dot = tmp_path / "blank_dot.png"
    im2 = Image.new("RGB", (800, 600), (255, 255, 255))
    im2.putpixel((0, 0), (0, 0, 0))
    im2.save(blank_dot)
    with pytest.raises(ValueError, match="monochrome|blank|dominant"):
        validate_png_visual_sanity(blank_dot)

    # 3. Valid high-contrast figure passes
    good = tmp_path / "good.png"
    im3 = Image.new("RGB", (800, 600), (255, 255, 255))
    for x in range(100, 700):
        for y in range(100, 500):
            im3.putpixel((x, y), (30, 90, 180))
    im3.save(good)
    validate_png_visual_sanity(good)

    # 4. Closeout plot_plan reconciliation emits closeout_warnings on missing planned figures
    cdir = tmp_path / "own_reconcile"
    (cdir / "outputs" / "plots").mkdir(parents=True)
    (cdir / "evidence").mkdir(parents=True)
    (cdir / "outputs" / "results_summary.json").write_text(json.dumps({"ok": True}), encoding="utf-8")
    (cdir / "evidence" / "autoloop-closeout.json").write_text("{}", encoding="utf-8")
    im3.save(cdir / "outputs" / "plots" / "PUB-01_UCS.png")
    (cdir / "outputs" / "plots" / "PUB-01_UCS.p3prj").write_text("prj", encoding="utf-8")

    pe = {
        "figure_triage_table": [
            {"paper_fig_id": "Fig. 4", "template_id": "PUB-01", "observable": "UCS"},
            {"paper_fig_id": "Fig. 5", "template_id": "STD-01", "observable": "Stress-strain"},
        ]
    }
    plan = build_plot_plan(case_id="own_reconcile", plot_mode="reproduce", paper_extraction=pe)
    write_plot_plan(plan, cdir)

    rec = reconcile_plot_plan_with_disk(cdir)
    assert any("STD-01" in w for w in rec["warnings"]), rec
    assert not any("PUB-01" in w for w in rec["warnings"]), rec

    bundle = run_closeout_bundle(CloseoutInput(case_dir=str(cdir), product="pfc3d", version="9.0", write_back=False))
    assert bundle.verdict == "PASS"
    assert any("STD-01" in w for w in bundle.assertions.get("closeout_warnings", [])), bundle.assertions


# --- Step 8: timing_ledger consistent geolab_module normalization ---
def test_step8_timing_ledger_consistent_geolab_module(tmp_path: Path) -> None:
    from itasca_geolab.execution.timing_ledger import record_timing_span

    ledger = tmp_path / "timing-ledger.jsonl"
    sp1 = record_timing_span(
        ledger, case_id="C1", source_tool="geolab_v2", phase="plotting_render",
        duration_ms=100.0, module_stage="plot_execute",
    )
    assert sp1["geolab_module"] == "M5"

    sp2 = record_timing_span(
        ledger, case_id="C1", source_tool="geolab_v2", phase="post_extract",
        duration_ms=100.0, module_stage="postprocess",
    )
    assert sp2["geolab_module"] == "M7"

    sp3 = record_timing_span(
        ledger, case_id="C1", source_tool="geolab_v2", phase="short_code",
        duration_ms=100.0, module_stage="assemble",
    )
    assert sp3["geolab_module"] == "M3"

    # When neither geolab_module nor module_stage is passed, infer from canonical phase
    sp4 = record_timing_span(
        ledger, case_id="C1", source_tool="console_batch", phase="loading_solve",
        duration_ms=100.0,
    )
    assert sp4["geolab_module"] == "M4"

    # Explicit invalid geolab_module still ignored (backward-compat with test_m1_trace_spans)
    sp5 = record_timing_span(
        ledger, case_id="C1", source_tool="geolab_v2", phase="loading_solve",
        duration_ms=100.0, geolab_module="INVALID_99",
    )
    assert "geolab_module" not in sp5


# --- Adversarial review regression tests (Steps 1, 2, 3, 4, 5, 7) ---
def test_adversarial_step1_warm_cleanup_preserves_bridge_and_ipython_globals() -> None:
    from geolab_v2.drivers.gui_render_sidecar import GuiRenderSidecarDriver

    code = GuiRenderSidecarDriver._build_warm_cleanup_code()
    for sym in ("itasca_mcp_bridge", "os", "sys", "get_ipython", "In", "Out"):
        assert sym in code, f"Warm cleanup must preserve {sym}"


def test_adversarial_step2_flac_cutaway_uses_centroid_and_distinct_fish_locals() -> None:
    from geolab_v2.case_bridge import build_v2_preset_render_code

    code = build_v2_preset_render_code("flac3d", "flac_3quarter_cutaway", "C:/f.sav", "C:/f.png", "Cutaway")
    assert "_cx" in code and "_cy" in code
    assert "_z1" in code and "_z2" in code


def test_adversarial_step3_mcp_postprocess_accepts_none_numeric_params(tmp_path: Path) -> None:
    import asyncio
    from geolab_v2.mcp_server import build_v2_server

    srv = build_v2_server()
    pp_fn = asyncio.run(srv.get_tool("itasca_pipeline")).fn
    ext = tmp_path / "ext"
    ext.mkdir()
    res = pp_fn(
        stage="postprocess",
        case_id="V02_Ding2026_JRMGE_Imbibition",
        params={"extract_dir": str(ext), "dt_thresh": None, "young_modulus": None, "poisson_ratio": None, "d_thresh": None},
        write_outputs=False,
    )
    # Should reach wave_m1_runner (FileNotFoundError for missing CSV), NOT crash with TypeError on float(None)
    assert res.get("ok") is False
    err_msg = str((res.get("error") or {}).get("message", ""))
    assert "TypeError" not in err_msg, err_msg


def test_adversarial_step4_plot_executor_token_boundary_and_postprocess_dir(tmp_path: Path) -> None:
    from itasca_geolab.plot.plot_plan_executor import _match_existing_png, execute_plot_plan

    # PUB-01 must NOT false-match PUB-010_something.png
    assert _match_existing_png({"template_id": "PUB-01", "figure_id": "REPRO-L1-01"}, [Path("PUB-010_something.png")]) is None
    assert _match_existing_png({"template_id": "PUB-01", "figure_id": "REPRO-L1-01"}, [Path("PUB-010_something.png"), Path("case_PUB-01_ucs.png")]) == Path("case_PUB-01_ucs.png")

    # execute_plot_plan must discover PNGs written to outputs/postprocess/
    cdir = tmp_path / "case_pp"
    (cdir / "outputs" / "postprocess").mkdir(parents=True)
    png = cdir / "outputs" / "postprocess" / "MON-01_ae_diagnostics.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 128)
    plan = {
        "case_id": "case_pp",
        "figures": [{"fig_id": "REPRO-L1-01", "template_id": "MON-01", "slot_kind": "C"}],
    }
    res = execute_plot_plan(cdir, plot_plan=plan, dry_run=False, write_receipt=False)
    assert res["existing_count"] == 1
    assert res["missing_count"] == 0
    assert res["receipts"][0]["status"] == "existing"


def test_adversarial_step5_ae_3d_info_box_zero_bbox_overlap(tmp_path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from itasca_geolab.monitor.moment_tensor_ae import invert_cracks_to_ae_events
    from itasca_geolab.plot.ae_3d_bubble_plot import render_ae_3d_evolution_board

    cracks = [
        {"x": 0.001 * i - 0.015, "y": 0.0005 * i - 0.008, "z": 0.003 * i, "age": 0.001 * i, "type": "tension" if i % 2 == 0 else "shear", "radius": 0.002}
        for i in range(1, 31)
    ]
    events = invert_cracks_to_ae_events(cracks, d_thresh=0.008, dt_thresh=0.001)

    for n_rows in (1, 2):
        orig_close = plt.close
        captured: list[Any] = []
        plt.close = lambda fig=None: captured.append(fig) if fig is not None else None  # type: ignore[assignment]
        try:
            rows = [
                {"label": f"Case {r+1}", "events": events, "curve_strain": [0.0, 0.5, 1.0], "curve_stress": [0.0, 30.0, 20.0]}
                for r in range(n_rows)
            ]
            render_ae_3d_evolution_board(rows, tmp_path / f"ae_{n_rows}.png", suptitle="Probe", subtitle="Sub")
            fig = captured[-1]
            fig.canvas.draw()
            ren = fig.canvas.get_renderer()
            ax3ds = [ax for ax in fig.axes if ax.name == "3d"]
            assert len(ax3ds) >= 4 * n_rows
            for ax in ax3ds:
                texts = [t for t in ax.texts if "AE=" in t.get_text()]
                if not texts:
                    continue
                tb = texts[0].get_window_extent(ren)
                yb = ax.yaxis.label.get_window_extent(ren)
                xb = ax.xaxis.label.get_window_extent(ren)
                assert not tb.overlaps(yb), f"Info-box overlaps Y (mm) label: {tb} vs {yb}"
                assert not tb.overlaps(xb), f"Info-box overlaps X (mm) label: {tb} vs {xb}"
                assert tb.y0 >= 0.0, f"Info-box clipped below figure bottom: y0={tb.y0}"
            if n_rows >= 2:
                r0_tb = [t for t in ax3ds[0].texts if "AE=" in t.get_text()][0].get_window_extent(ren)
                r1_title = ax3ds[4].title.get_window_extent(ren)
                assert not r0_tb.overlaps(r1_title), f"Row 0 info-box overlaps Row 1 title: {r0_tb} vs {r1_title}"
            orig_close(fig)
        finally:
            plt.close = orig_close


def test_adversarial_step7_v2_case_closeout_reconciles_plot_plan(tmp_path: Path) -> None:
    from PIL import Image
    from geolab_v2.case_bridge import run_v2_case_closeout
    from itasca_geolab.plot.plot_router import build_plot_plan, write_plot_plan

    cases_root = tmp_path / "cases"
    cdir = cases_root / "v2_reconcile_test"
    (cdir / "outputs" / "plots").mkdir(parents=True)
    (cdir / "evidence").mkdir(parents=True)
    (cdir / "outputs" / "results_summary.json").write_text(json.dumps({"ok": True, "peak_stress_mpa": 35.2, "crack_total": 420}), encoding="utf-8")
    (cdir / "evidence" / "autoloop-closeout.json").write_text("{}", encoding="utf-8")
    (cdir / "evidence" / "render-review.json").write_text(json.dumps({"user_figures": {"PUB-01_UCS.png": {"status": "PASS"}}}), encoding="utf-8")
    im = Image.new("RGB", (800, 600), (255, 255, 255))
    for x in range(100, 700):
        for y in range(100, 500):
            im.putpixel((x, y), (30, 90, 180))
    im.save(cdir / "outputs" / "plots" / "PUB-01_UCS.png")
    (cdir / "outputs" / "plots" / "PUB-01_UCS.p3prj").write_text("prj", encoding="utf-8")

    pe = {
        "figure_triage_table": [
            {"paper_fig_id": "Fig. 4", "template_id": "PUB-01", "observable": "UCS"},
            {"paper_fig_id": "Fig. 5", "template_id": "STD-01", "observable": "Stress-strain"},
        ]
    }
    plan = build_plot_plan(case_id="v2_reconcile_test", plot_mode="reproduce", paper_extraction=pe)
    write_plot_plan(plan, cdir)

    res = run_v2_case_closeout(
        "v2_reconcile_test",
        cases_root=cases_root,
        db_path=tmp_path / "test_wh.db",
        require_render_review=False,
        write_back=False,
    )
    assert res.get("accepted") is True, res
    assert res.get("plot_plan_reconciliation", {}).get("has_plan") is True, res
    assert any("STD-01" in w for w in res.get("closeout_warnings", [])), res


def test_l1_paper_1to1_preserves_distinct_paper_figs_and_panel_grid_stitch(tmp_path):
    """Distinct paper_fig_ids sharing a template must stay 1:1 in L1_paper_1to1 and support built-in panel_grid stitch."""
    from PIL import Image
    from itasca_geolab.plot.plot_router import build_plot_plan, execute_plot_plan

    pe = {
        "figure_triage_table": [
            {"paper_fig_id": "Fig. 13", "template_id": "PUB-04", "observable": "saturation cutaway contour"},
            {"paper_fig_id": "Fig. 14", "template_id": "PUB-04", "observable": "stress cutaway contour"},
            {"paper_fig_id": "Fig. 14", "template_id": "PUB-04", "observable": "duplicate entry"},
        ]
    }
    plan = build_plot_plan(case_id="CMP_L1_TEST", plot_mode="reproduce", paper_extraction=pe, available_quantities=["stress_profile"])
    l1 = [f for f in plan["figures"] if f.get("layer") == "L1_paper_1to1"]
    assert [f["paper_fig_id"] for f in l1] == ["Fig. 13", "Fig. 14"]

    sub_a = tmp_path / "p_a.png"
    sub_b = tmp_path / "p_b.png"
    Image.new("RGB", (400, 300), (220, 40, 40)).save(sub_a)
    Image.new("RGB", (400, 300), (40, 80, 220)).save(sub_b)

    res = execute_plot_plan(
        tmp_path,
        plot_plan=plan,
        panel_specs={
            "Fig. 14": {
                "panel_paths": [str(sub_a), str(sub_b)],
                "nrows": 1,
                "ncols": 2,
                "output_name": "fig14_stitched.png",
                "suptitle": "Fig. 14 Stitched",
                "panel_titles": ["sigma1", "sigma3"],
            }
        },
        write_receipt=True,
    )
    assert res["rendered_count"] == 1
    assert res["l1_planned_count"] == 2
    assert res["l1_delivered_count"] == 1
    assert res["l1_1to1_coverage_pct"] == 50.0
    assert res["l1_missing_paper_figs"] == ["Fig. 13"]
    assert (tmp_path / "outputs" / "plots" / "fig14_stitched.png").is_file()
