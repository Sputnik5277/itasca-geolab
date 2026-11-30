"""End-to-end MCP wiring tests for 3+7 adapters (PUB-01, paper_fig_id/observable, plot_execute->render, closeout->HTML)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fastmcp import Client
from PIL import Image

from geolab_v2.mcp_server import build_v2_server
from geolab_v2.supervisor import OutOfProcessSupervisor
from itasca_geolab.closeout.audit_gallery_gate import evaluate_audit_gallery_closeout
from itasca_geolab.plot.plot_archetype_adapters import EXTRACT_DRIVEN_TEMPLATES
from itasca_geolab.plot.plot_plan_executor import execute_plot_plan


def _write_png(path: Path, color: tuple[int, int, int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (180, 120), color)
    img.save(path, format="PNG")


def _seed_case(case_dir: Path, *, with_gui_cells: bool = True) -> None:
    ext = case_dir / "outputs" / "extract"
    for cid, sr in (("A1", 0.0), ("A2", 50.0)):
        sub = ext / cid
        sub.mkdir(parents=True, exist_ok=True)
        (sub / f"metrics_{cid}.json").write_text(json.dumps({"cond": cid, "sr_pct": sr}), encoding="utf-8")
        (sub / "stress_strain_table.csv").write_text(
            "step,axial_stress_mpa,axial_strain,crack_total,crack_tension,crack_shear\n"
            "0,0.0,0.0,0,0,0\n100,4.5,0.004,120,100,20\n",
            encoding="utf-8",
        )
    (ext / "extract_manifest.json").write_text(json.dumps({"case_id": case_dir.name, "study_preset": "brazilian"}), encoding="utf-8")
    (case_dir / "outputs" / "results_summary.json").write_text(
        json.dumps({"case_id": case_dir.name, "product": "pfc3d", "peak_stress_mpa": 4.5, "crack_total": 120, "ek_eb_ratio": 0.002}),
        encoding="utf-8",
    )
    if with_gui_cells:
        _write_png(case_dir / "outputs" / "plots" / "A1_disp_frameless.png", (20, 90, 180))
        _write_png(case_dir / "outputs" / "plots" / "A2_disp_frameless.png", (40, 120, 200))
        _write_png(case_dir / "outputs" / "plots" / "A1_crack_frameless.png", (190, 40, 40))
        _write_png(case_dir / "outputs" / "plots" / "A2_crack_frameless.png", (210, 70, 50))


def test_pub01_in_extract_driven_and_executor_passthrough(tmp_path: Path, monkeypatch) -> None:
    assert "PUB-01" in EXTRACT_DRIVEN_TEMPLATES
    cdir = tmp_path / "CASE_PUB01"
    _seed_case(cdir, with_gui_cells=True)

    captured: list[tuple[str | None, str | None]] = []
    import itasca_geolab.plot.plot_archetype_adapters as pad
    orig_fn = pad.render_archetype_from_extract

    def _spy(tid, case_dir, out_png, **kw):
        captured.append((kw.get("paper_fig_id"), kw.get("observable")))
        return orig_fn(tid, case_dir, out_png, **kw)

    monkeypatch.setattr(pad, "render_archetype_from_extract", _spy)
    plan = {
        "schema_version": "plot_plan.v1",
        "case_id": "CASE_PUB01",
        "figures": [
            {
                "fig_id": "REPRO-L1-01",
                "layer": "L1_paper_1to1",
                "paper_fig_id": "Fig. 12",
                "observable": "Displacement + crack matrix",
                "template_id": "PUB-01",
                "slot_kind": "B",
            }
        ],
    }
    res = execute_plot_plan(cdir, plot_plan=plan, write_receipt=True)
    assert res["ok"] is True
    assert captured == [("Fig. 12", "Displacement + crack matrix")]
    rec = res["receipts"][0]
    assert rec["status"] == "rendered"
    assert rec["adapter"] == "extract_auto"
    assert rec["paper_fig_id"] == "Fig. 12"
    assert rec["observable"] == "Displacement + crack matrix"
    assert Path(rec["png_path"]).is_file()


def test_mcp_plot_execute_chains_render_and_closeout_builds_v35_html(tmp_path: Path, monkeypatch) -> None:
    import geolab_v2.case_bridge as cb_mod
    import itasca_geolab.core.io_guards as ig_mod

    monkeypatch.setattr(ig_mod, "is_pytest_live_target_blocked", lambda *a, **kw: False)
    cases_root = tmp_path / "cases"
    cdir = cases_root / "SMOKE_V2_WIRING"
    _seed_case(cdir, with_gui_cells=False)
    monkeypatch.setattr(cb_mod, "DEFAULT_CASES_ROOT", cases_root)

    sup = OutOfProcessSupervisor(tmp_path / "rt", enforce_dual_host_lock=False)
    sav_p = tmp_path / "end.sav"
    sav_p.write_bytes(b"SAV_STUB")
    sav_sha = sup.cas.put_file(sav_p, kind="sav").sha256

    submitted: list[dict] = []

    def _fake_submit(**kwargs):
        submitted.append(kwargs)
        return {"job_id": f"rnd_{len(submitted)}", "admitted": True}

    monkeypatch.setattr(sup, "submit_job", _fake_submit)
    mcp = build_v2_server(sup)

    async def _run():
        async with Client(mcp) as client:
            r_exec = await client.call_tool(
                "itasca_pipeline",
                {
                    "stage": "plot_execute",
                    "case_id": "SMOKE_V2_WIRING",
                    "write_outputs": True,
                    "params": {
                        "cases_root": str(cases_root),
                        "sav_cas_sha256": sav_sha,
                        "product": "pfc3d",
                        "plot_plan": {
                            "schema_version": "plot_plan.v1",
                            "case_id": "SMOKE_V2_WIRING",
                            "figures": [
                                {"fig_id": "F1", "template_id": "TPL-05", "slot_kind": "C", "paper_fig_id": "Fig. 1", "observable": "Crack curve"},
                                {"fig_id": "F2", "template_id": "PUB-01", "slot_kind": "B", "paper_fig_id": "Fig. 2", "observable": "Displacement + crack matrix"},
                            ],
                        },
                        "build_audit_gallery": True,
                    },
                },
            )
            r_gal = await client.call_tool(
                "itasca_pipeline",
                {
                    "stage": "audit_gallery",
                    "case_id": "SMOKE_V2_WIRING",
                    "write_outputs": True,
                    "params": {"cases_root": str(cases_root)},
                },
            )
            return r_exec.structured_content, r_gal.structured_content

    exec_out, gal_out = asyncio.run(_run())
    assert exec_out["ok"] is True
    assert len(submitted) == 1
    assert submitted[0]["operation"] == "render"
    assert submitted[0]["extra"]["preset"] == "pfc_cracks_frameless"
    assert len(exec_out["chained_render_jobs"]) == 1
    assert exec_out["audit_gallery"]["ok"] is True
    assert Path(exec_out["audit_gallery"]["html_path"]).is_file()
    assert gal_out["ok"] is True
    html_txt = Path(gal_out["html_path"]).read_text("utf-8")
    assert "v35SearchInput" in html_txt and "v35LbStage" in html_txt
    gate = evaluate_audit_gallery_closeout(cdir / "outputs" / "audit_gallery_manifest.json", require_present=True, verify_screenshot_files=False)
    assert not [v for v in gate["violations"] if "v35_shell" in v or "invalid_or_non_base64" in v]

    # Also verify itasca_artifact(action="closeout", build_audit_gallery=True) path
    (cdir / "evidence").mkdir(parents=True, exist_ok=True)
    (cdir / "evidence" / "autoloop-closeout.json").write_text(json.dumps({"accepted": True}), encoding="utf-8")
    (cdir / "evidence" / "auditor_verdict.json").write_text(json.dumps({"schema_version": "auditor_verdict.v1", "verdict": "PASS", "effective_verdict": "PASS", "case_id": "SMOKE_V2_WIRING"}), encoding="utf-8")
    (cdir / "outputs" / "audit_gallery.html").unlink(missing_ok=True)
    (cdir / "outputs" / "audit_gallery_manifest.json").unlink(missing_ok=True)
    async def _run_co():
        async with Client(mcp) as client:
            return (await client.call_tool("itasca_artifact", {"action": "closeout", "case_id": "SMOKE_V2_WIRING", "mode": "headless_numeric", "build_audit_gallery": True})).structured_content
    co_out = asyncio.run(_run_co())
    assert co_out["closeout"]["audit_gallery_built"]["ok"] is True
    assert (cdir / "outputs" / "audit_gallery.html").is_file()
    assert (cdir / "outputs" / "audit_gallery_manifest.json").is_file()
    assert "playwright_missing_viewport:1440x900" in co_out["audit_gallery_check"]["violations"]

    # With valid Playwright receipt + screenshots -> full closeout PASS!
    shot_1440 = cdir / "outputs" / "shot_1440.png"
    shot_390 = cdir / "outputs" / "shot_390.png"
    _write_png(shot_1440, (255, 255, 255))
    _write_png(shot_390, (255, 255, 255))
    pw_rec = {
        "1440x900": {"horizontal_overflow_px": 0, "table_wrap_count": 4, "table_wrap_max_overflow_px": 0, "table_wrap_overflows": [], "console_errors": 0, "page_errors": 0, "screenshot": str(shot_1440)},
        "390x844": {"horizontal_overflow_px": 0, "table_wrap_count": 4, "table_wrap_max_overflow_px": 0, "table_wrap_overflows": [], "console_errors": 0, "page_errors": 0, "screenshot": str(shot_390)},
    }
    (cdir / "outputs" / "audit_gallery_playwright_receipt.json").write_text(json.dumps(pw_rec), encoding="utf-8")
    co_ok = asyncio.run(_run_co())
    assert co_ok["accepted"] is True
    assert co_ok["audit_gallery_check"]["ok"] is True
