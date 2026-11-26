"""Regression tests for B-line cross-verify fixes: driver CR fail-fast, plot_router, panel_grid, closeout, writeback, postprocess, rea151."""
from __future__ import annotations

import asyncio
import hashlib
import json
import struct
import zlib
from pathlib import Path
from unittest.mock import patch

import pytest

from geolab_v2.admission import AdmissionPipeline
from geolab_v2.capabilities import CapabilityRegistry
from geolab_v2.drivers import DriverJobSpec
from geolab_v2.drivers.console_batch import ConsoleBatchDriver
from itasca_geolab.knowledge.fts_store import ensure_schema
from itasca_geolab.closeout.assertions import _validate_results_summary, closeout_own_case
from itasca_geolab.closeout.contracts import CloseoutInput
from itasca_geolab.closeout.writeback import emit_closeout_writeback
from itasca_geolab.code.rea151_linter import find_rea151_violations
from itasca_geolab.monitor.postprocess_presets import (
    align_and_compare_three_way,
    render_paper_parity_3row_board,
)
from itasca_geolab.plot import panel_grid
from itasca_geolab.plot.plot_router import build_plot_plan, export_plot_routing_rule_asset


def _make_avg_white_png(w: int = 800, h: int = 600) -> bytes:
    row0 = b"\x03\xff\xff\xff" + (b"\x80\x80\x80" * (w - 1))
    rowN = b"\x03\x80\x80\x80" + (b"\x00\x00\x00" * (w - 1))
    raw_scan = row0 + (rowN * (h - 1))
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw_scan, 1)) + chunk(b"IEND", b"")


def _make_2color_png(w: int = 800, h: int = 600) -> bytes:
    half = w // 2
    row = b"\x00" + (b"\xff\xff\xff" * half) + (b"\x10\x20\x30" * (w - half))
    raw_scan = row * h
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw_scan, 1)) + chunk(b"IEND", b"")


def test_console_batch_cr_progress_bar_triggers_fail_fast(tmp_path: Path) -> None:
    fake_exe = tmp_path / "flac3d900_console.exe"
    fake_exe.write_bytes(b"exe")
    import dataclasses
    reg = CapabilityRegistry()
    cap_f3 = dataclasses.replace(reg.get_product("flac3d"), console_exe=str(fake_exe))
    reg._products["flac3d"] = cap_f3
    drv = ConsoleBatchDriver(reg, syntax_grace_sec=0.05)

    import threading
    class _FakeProc:
        pid = 99999
        def __init__(self, job):
            self._job = job
        def wait(self, timeout=None):
            self._job._done.wait(timeout=min(timeout or 2.0, 2.0))
            return self._job.terminated_code or 0
        def close_handles(self):
            pass

    class _FakeJobObj:
        def __init__(self, log_p: Path):
            self._log_p = log_p
            self._done = threading.Event()
            self.terminated_code = None
        def spawn_in_job(self, cmd, *, cwd, log_path, no_window=True):
            # Write exact real-world \r progress bar bytes preceding *** error
            log_path.write_bytes(b"Generating Zones( 0%)\x08\x08\r                     \r*** Zone primitive error: points are not properly ordered.\n")
            return _FakeProc(self)
        def terminate(self, code: int = 1):
            self.terminated_code = code
            self._done.set()
        def terminate_and_drain(self, code: int = 1):
            if self.terminated_code is None:
                self.terminated_code = code
            self._done.set()
        def peak_memory_bytes(self) -> int:
            return 1024
        def close(self):
            pass

    holder: dict[str, _FakeJobObj] = {}
    def _mk_job():
        j = _FakeJobObj(tmp_path / "job_x.console.log")
        holder["j"] = j
        return j

    spec = DriverJobSpec(job_id="job_cr", product="flac3d", operation="solve", script_text="model new\n", timeout_seconds=5.0)
    with patch("geolab_v2.drivers.console_batch.Win32JobObject", side_effect=_mk_job):
        out = drv.run(spec, tmp_path, tmp_path, lambda *a: None, lambda *a: None)
    assert out.status == "FAILED"
    assert "Zone primitive error" in (out.error or {}).get("message", "")
    assert holder["j"].terminated_code == 66


def test_plot_router_figure_routing_auto_gradient_and_export_guard(tmp_path: Path) -> None:
    pe_routing = {
        "paper_id": "Ding2026_Test",
        "condition_matrix": {"uniform": ["0%", "20%", "40%"], "imbibition": ["20%", "40%", "60%"]},
        "figure_triage_table": {"reproducible_figures": []},
        "figure_routing": [
            {"paper_fig": "Fig. 1", "status": "non_reproducible", "bound_slots": []},
            {"paper_fig": "Fig. 4", "status": "reproducible", "bound_slots": ["PUB-01"], "description": "UCS vs Sr curve"},
        ],
    }
    plan = build_plot_plan(
        case_id="CMP_Ding_Route",
        plot_mode="reproduce",
        paper_extraction=pe_routing,
        available_quantities=["axial_stress", "field_slice", "stress_strain", "failure_cloud"],
    )
    assert plan["slot_validator_ok"] is True
    assert any(f["layer"] == "L1_paper_1to1" and f["paper_fig_id"] == "Fig. 4" for f in plan["figures"])
    assert any(f["layer"] == "L2_process_extension" for f in plan["figures"])
    assert plan["gradient_count"] == 6

    # 0 L1 figures in reproduce mode must fail validation
    pe_empty = {"figure_routing": [{"paper_fig": "Fig. 1", "status": "non_reproducible", "bound_slots": []}]}
    bad_plan = build_plot_plan(case_id="V09_EmptyL1", plot_mode="reproduce", paper_extraction=pe_empty)
    assert bad_plan["slot_validator_ok"] is False

    # export_plot_routing_rule_asset must block CMP_ and invalid plans
    pb = tmp_path / "pb"
    pb.mkdir()
    r_cmp = export_plot_routing_rule_asset(plan, parity_bricks_root=pb, write_back=True)
    assert r_cmp["ok"] is False and r_cmp["skipped"] == "comparison_or_smoke_case_blocked"
    r_bad = export_plot_routing_rule_asset(bad_plan, parity_bricks_root=pb, write_back=True)
    assert r_bad["ok"] is False and r_bad["skipped"] == "invalid_plot_plan_blocked"


def test_panel_grid_locks_all_rows_and_uses_non_rainbow_colorbar(tmp_path: Path) -> None:
    calls: list[list[dict]] = []
    async def _fake_uf_call(name, default_fn, **kwargs):
        calls.append(kwargs["content"]["slots"])
        Path(kwargs["output_path"]).write_bytes(_make_2color_png(200, 200))
        return {"ok": True}

    out_png = tmp_path / "grid.png"
    with patch("itasca_geolab.plot.panel_grid._uf_call", side_effect=_fake_uf_call):
        res = asyncio.run(
            panel_grid.render_panel_grid(
                style_id="paper_pfc3d",
                content={
                    "title": "Test Shared Colorbar",
                    "views": ["front", "top"],
                    "panels": [
                        {"label": "Dry", "sav": "a.sav", "slots": [{"kind": "ball", "color_by": "displacement", "color_max": 100.0}]},
                        {"label": "Wet", "sav": "b.sav", "slots": [{"kind": "ball", "color_by": "displacement"}]},
                    ],
                    "colorbar": {"min": 0.0, "max": 10.0, "title": "disp"},
                },
                output_path=str(out_png),
            )
        )
    assert Path(res["output_path"]).is_file()
    assert len(calls) == 4
    for slots in calls:
        assert slots[0]["color_min"] == 0.0 and slots[0]["color_max"] == 10.0
    pg_src = Path(panel_grid.__file__).read_text(encoding="utf-8")
    assert "(0, 0, 255), (0, 255, 255), (0, 255, 0), (255, 255, 0), (255, 0, 0)" not in pg_src


def test_closeout_blocks_nan_white_avg_png_empty_review_and_fail_writeback(tmp_path: Path) -> None:
    # 1. NaN blocked
    nan_p = tmp_path / "nan_summary.json"
    nan_p.write_text('{"peak_stress_mpa": NaN, "strain_energy": NaN, "boundary_work": 100.0, "crack_total": 1}', encoding="utf-8")
    with pytest.raises(ValueError, match="NaN|Non-finite"):
        _validate_results_summary(nan_p)

    # 2. Pure white Average-filtered PNG blocked
    cdir = tmp_path / "V09_White"
    (cdir / "outputs" / "plots").mkdir(parents=True)
    (cdir / "evidence").mkdir(parents=True)
    (cdir / "outputs" / "results_summary.json").write_text(json.dumps({"case_id": "V09_White"}), encoding="utf-8")
    (cdir / "evidence" / "autoloop-closeout.json").write_text(json.dumps({"accepted": True}), encoding="utf-8")
    white_b = _make_avg_white_png(800, 600)
    (cdir / "outputs" / "plots" / "w.png").write_bytes(white_b)
    (cdir / "outputs" / "plots" / "w.p3prj").write_text("prj", encoding="utf-8")
    (cdir / "evidence" / "render-review.json").write_text(
        json.dumps({"user_figures": {"w.png": {"status": "PASS", "sha256": hashlib.sha256(white_b).hexdigest()}}}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="monochrome|blank"):
        closeout_own_case(cdir, require_render_review=True)

    # 3. Valid 2-color PNG, but accepted=false or empty {} review must block
    good_b = _make_2color_png(800, 600)
    (cdir / "outputs" / "plots" / "w.png").write_bytes(good_b)
    (cdir / "evidence" / "autoloop-closeout.json").write_text(json.dumps({"accepted": False, "verdict": "FAIL"}), encoding="utf-8")
    with pytest.raises(ValueError, match="FAIL|rejected"):
        closeout_own_case(cdir, require_render_review=True)

    (cdir / "evidence" / "autoloop-closeout.json").write_text(json.dumps({"accepted": True}), encoding="utf-8")
    (cdir / "evidence" / "render-review.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="user_figures"):
        closeout_own_case(cdir, require_render_review=True)

    # 4. writeback FAIL must NOT write VERIFIED_PLOTS SILVER
    pb = tmp_path / "pb"
    pb.mkdir()
    fts_db = tmp_path / "fts.sqlite3"
    ensure_schema(db_path=fts_db)
    rcpts = emit_closeout_writeback(
        CloseoutInput(case_id="V09_FailSilver", case_dir=str(cdir), product="pfc3d", write_back=True),
        verdict="FAIL",
        summary_text="failed closeout",
        parity_bricks_root=pb,
        fts_db_path=fts_db,
    )
    assert not any(r.tier == "SILVER" and r.status == "VERIFIED_PLOTS" for r in rcpts)


def test_postprocess_presets_no_peak_swallow_and_no_empty_pareto_pass(tmp_path: Path) -> None:
    al = align_and_compare_three_way(
        theory_points=[(0.0, 10.0), (0.49, 10.0), (0.50, 100.0), (0.51, 10.0), (1.0, 10.0)],
        sim_points=[(0.0, 10.0), (1.0, 10.0)],
        exp_points=[(0.0, 10.0), (1.0, 10.0)],
        n_grid=50,
    )
    assert al["sim_vs_theory_peak_rel_err_pct"] == 90.0

    out_png = tmp_path / "par.png"
    res_empty = render_paper_parity_3row_board(
        title="Empty Check",
        row1_paper=[],
        row2_sim=[],
        metrics_compare=[],
        capability_deltas=[{"axis": "A", "paper_score": 0.5, "sim_score": 0.8}],
        out_png=out_png,
    )
    assert res_empty["within_pareto_tol"] is False


def test_rea151_and_admission_expand_python_exec_driver(tmp_path: Path) -> None:
    assert "FLAC3D_CYLINDER_LEFTHANDED" in {v["rule"] for v in find_rea151_violations("zone create cylinder point 0 (0,0,0) point 1 (0.025,0,0) point 2 (0,0,0.10) point 3 (0,0.025,0) size 16 14 8", filename="a.f3dat")}
    assert "ITASCA_PYTHON_EXEC_SEMICOLON" in {v["rule"] for v in find_rea151_violations('python exec "import sys; x=1"', filename="a.f3dat")}
    assert "FLAC3D_ZONE_STATE_BITMASK_SWAP" in {v["rule"] for v in find_rea151_violations("states = za.state(True)\nn_ten = (states & 12) != 0\n", filename="drv.py")}
    assert "FLAC3D_ZONEARRAY_GHOST_API" in {v["rule"] for v in find_rea151_violations("v = za.vol()\ns = zonearray.stress_prin()\n", filename="drv.py")}
    assert "PERF_PYTHON_LOOP_OBJECT_LIST" in {v["rule"] for v in find_rea151_violations("for i, z in enumerate(it.zone.list()):\n    pass\n", filename="drv.py")}

    drv = tmp_path / "bad_drv.py"
    drv.write_text("import itasca as it\nstates = it.zonearray.state(True)\nn_ten = ((states & 12) != 0).sum()\n", encoding="utf-8")
    adm = AdmissionPipeline(CapabilityRegistry())
    r = adm.evaluate(
        product="flac3d",
        script_text=f'program threads 8\nmodel new\npython exec(open(r"{drv}").read())\n',
        language="dat",
        work_dir=tmp_path,
        source="verify",
        record_decision=False,
    )
    assert r.admitted is False
    assert "FLAC3D_ZONE_STATE_BITMASK_SWAP" in (r.lineage_receipt or {}).get("intercepted_by", [])
