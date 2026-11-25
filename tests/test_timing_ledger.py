"""P3-A regression tests: unified timing_ledger across gui_job, console_batch, user_figure & closeout."""
from __future__ import annotations

import json
from pathlib import Path

from itasca_personal.closeout.assertions import closeout_own_case
from itasca_personal.code.console_batch import extract_sav_isolated
from itasca_personal.execution.timing_ledger import (
    emit_gui_job_timing_spans,
    infer_phase_from_script,
    read_timing_spans,
    record_timing_span,
    summarize_timing_ledger,
)
from itasca_personal.plot.figure_render import _attach_t1_visual_contract


def test_phase_inference_covers_geomechanics_lifecycle() -> None:
    assert infer_phase_from_script("dk06_stage1_specimen.p3dat") == "specimen_gen"
    assert infer_phase_from_script("stage2_membrane_confine.p3dat") == "precond"
    assert infer_phase_from_script("dk06_path_sp2.p3dat") == "loading_solve"
    assert infer_phase_from_script("cleat3d_extract_all.p3dat") == "post_extract"
    assert infer_phase_from_script("render_3cloud_panel.py") == "plotting_render"


def _valid_test_png_bytes(width: int = 800, height: int = 600) -> bytes:
    """Build a minimal valid 800x600 non-monochrome RGB PNG for closeout sanity gates."""
    import struct
    import zlib

    def chunk(ctype: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", zlib.crc32(ctype + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    even_row = b"\x00" + (b"\xf8\xf9\xfa" * width)
    odd_row = b"\x00" + (b"\x1e\x3a\x5f" * width)
    raw_img = b"".join(even_row if r % 2 == 0 else odd_row for r in range(height))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw_img, 6)) + chunk(b"IEND", b"")


def test_end_to_end_four_tool_timing_ledger_and_phase_p4_summary(tmp_path: Path) -> None:
    case_dir = tmp_path / "dk06_demo"
    ev = case_dir / "evidence"
    plots = case_dir / "outputs" / "plots"
    ev.mkdir(parents=True)
    plots.mkdir(parents=True)
    (case_dir / "outputs" / "results_summary.json").write_text('{"ok": true}', encoding="utf-8")
    (ev / "autoloop-closeout.json").write_text('{"status": "ready"}', encoding="utf-8")
    png = plots / "dk06_5path.png"
    png.write_bytes(_valid_test_png_bytes())
    png.with_suffix(".p3prj").write_text("dummy", encoding="utf-8")
    global_idx = tmp_path / "global_timing_index.jsonl"

    # 1. gui_job closes Stage 1 specimen + Stage 2 membrane
    emit_gui_job_timing_spans(
        work_dir=case_dir,
        job_id="job_abc123",
        timings={
            "open_ms": 1200.0,
            "runs": [
                {"script": "dk06_stage1_specimen.p3dat", "run_wall_ms": 12000.0},
                {"script": "dk06_stage2_membrane.p3dat", "run_wall_ms": 18000.0},
            ],
            "short_codes": [{"total_ms": 300.0}],
            "close_ms": 500.0,
            "total_e2e_ms": 33000.0,
            "unaccounted_gap_ms": 1000.0,
        },
        status="SUCCEEDED",
    )

    # 2. console_batch runs loading + isolated extract_sav
    ledger_p = ev / "timing-ledger.jsonl"
    record_timing_span(
        ledger_p,
        case_id=case_dir.name,
        source_tool="console_batch",
        phase="loading_solve",
        branch_tag="sp2_star",
        duration_ms=45000.0,
        threads=8,
        wave=1,
        status="SUCCEEDED",
        update_global_index=True,
        global_index_path=global_idx,
    )
    sav = case_dir / "outputs" / "sp2_star.sav"
    sav.write_bytes(b"SAV")
    extract_sav_isolated(
        [sav],
        case_dir / "outputs" / "extract",
        runner=lambda cmd, to: (0, "EXTRACT_ENERGY_JSON=2.0,1.0,0.2,0.001,0.3\n", "", False),
    )

    # 3. user_figure writes plotting_render span + review stub; mark PASS to pass closeout
    _attach_t1_visual_contract({"output_path": str(png)}, png, preset="panel_grid", duration_ms=1500.0)
    rev_p = ev / "render-review.json"
    rev_doc = json.loads(rev_p.read_text(encoding="utf-8"))
    rev_doc["user_figures"][png.name]["status"] = "PASS"
    rev_p.write_text(json.dumps(rev_doc), encoding="utf-8")

    # 4. closeout_own_case emits closeout_audit span & attaches compact Phase P4 summary
    co = closeout_own_case(case_dir)
    assert co["accepted"] is True
    summary = co["timing_summary"]
    assert summary["case_id"] == "dk06_demo"
    assert summary["span_count"] >= 7
    assert summary["effective_solve_ms"] == 75000.0  # 12k + 18k + 45k
    assert 90.0 < summary["effective_solve_pct"] < 100.0
    assert summary["bottleneck_top3"][0]["branch_tag"] == "sp2_star"
    assert len(summary["gantt_spans"]) == summary["span_count"]
    # Compact payload well under /mcp-app-development 1 MiB trajectory cap
    assert len(json.dumps(summary, ensure_ascii=False)) < 32768
    # Global index received isolated entry
    assert global_idx.is_file() and "dk06_demo" in global_idx.read_text(encoding="utf-8")


def test_parse_log_stage_spans_and_envelope_v2_timing(tmp_path: Path) -> None:
    from itasca_personal.envelope_v2 import build_v2
    from itasca_personal.execution.timing_ledger import build_envelope_timing, parse_log_stage_spans

    log_txt = (
        "ITASCA_TIMING_STAGE|phase=specimen_gen|event=start|branch=dk06_sp2|wall_s=0.0\n"
        "ITASCA_TIMING_STAGE|phase=specimen_gen|event=end|branch=dk06_sp2|wall_s=12.5\n"
        "ITASCA_TIMING_STAGE|phase=bonding_gate|event=start|branch=dk06_sp2|wall_s=12.5\n"
        "ITASCA_TIMING_STAGE|phase=bonding_gate|event=end|branch=dk06_sp2|wall_s=14.0\n"
        "ITASCA_TIMING_STAGE|phase=loading_solve|event=start|branch=dk06_sp2|wall_s=14.0\n"
        "ITASCA_TIMING_STAGE|phase=loading_solve|event=end|branch=dk06_sp2|wall_s=64.0\n"
    )
    spans = parse_log_stage_spans(
        log_txt, case_id="dk06", source_tool="console_batch", branch_tag="dk06_sp2", total_elapsed_ms=64000.0
    )
    assert [s["phase"] for s in spans] == ["specimen_gen", "bonding_gate", "loading_solve"]
    assert [s["duration_ms"] for s in spans] == [12500.0, 1500.0, 50000.0]

    # Verify envelope_v2 zero-drift when timing=None, and clean data['timing'] when supplied
    env_plain = build_v2("itasca_console_batch", ok=True, state="SUCCEEDED", data={"ok": 1})
    assert "timing" not in env_plain["data"]

    ledger_p = tmp_path / "timing-ledger.jsonl"
    ids = [record_timing_span(ledger_p, **sp)["span_id"] for sp in spans]
    t_meta = build_envelope_timing(ledger_p, span_ids=ids, phase="loading_solve", duration_ms=64000.0)
    env_timed = build_v2("itasca_console_batch", ok=True, state="SUCCEEDED", data={"ok": 1}, timing=t_meta)
    assert env_timed["data"]["timing"]["effective_solve_pct"] == 100.0
    assert env_timed["data"]["timing"]["span_count"] == 3
    assert set(env_timed.keys()) == set(env_plain.keys())  # zero top-level key drift!
