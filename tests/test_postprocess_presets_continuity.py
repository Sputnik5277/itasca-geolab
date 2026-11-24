"""Red->green tests for study_preset post-process recipes, multi-case continuity runner & 3-row parity board."""
from __future__ import annotations

import json
from pathlib import Path

from itasca_personal.code.console_batch import run_console_batch_action
from tests.test_wave_m1_mcp_runner import _seed_extract_dir, _write_render_review


def test_postprocess_presets_contract_and_3row_protocol() -> None:
    from itasca_personal.monitor.postprocess_presets import (
        PAPER_REPRO_PROTOCOL,
        POST_PROCESS_RECIPES,
        resolve_study_preset,
    )

    assert set(POST_PROCESS_RECIPES.keys()) >= {
        "moisture_diffusion_ucs",
        "triaxial_pillar_coupling",
        "brazilian_fracture_indentation",
        "slope_seepage_coupling",
    }
    for name, rec in POST_PROCESS_RECIPES.items():
        assert rec["gui_native_first"], name
        assert "ae" in rec["always_compute_monitors"], f"{name} must compute AE in background"
        assert 1 <= len(rec["default_render_modules"]) <= 2, f"{name} foreground plots must be <=2"
    assert PAPER_REPRO_PROTOCOL["pareto_rel_err_tol_pct"] == 30.0
    assert PAPER_REPRO_PROTOCOL["thesis_core_rel_err_tol_pct"] == 10.0
    assert len(PAPER_REPRO_PROTOCOL["three_row_board_rows"]) == 3
    assert resolve_study_preset("moisture_diffusion_ucs")["name"] == "moisture_diffusion_ucs"


def test_analyze_wave_m1_multi_case_continuity_with_study_preset(tmp_path: Path) -> None:
    """Passing extract_dirs + study_preset computes background AE/SFF/rose/energy across cases and renders <=2 continuity PNGs."""
    e1 = _seed_extract_dir(tmp_path / "ext_dry")
    e2 = _seed_extract_dir(tmp_path / "ext_d1e8")
    e3 = _seed_extract_dir(tmp_path / "ext_d1e7")
    rr = _write_render_review(tmp_path / "render-review.json", status="VERIFIED - PASS")
    out = tmp_path / "out_continuity"

    res = run_console_batch_action(
        action="analyze_wave_m1",
        extract_dirs=[str(e1), str(e2), str(e3)],
        case_labels=["Dry", "D=1e-8", "D=1e-7"],
        study_preset="moisture_diffusion_ucs",
        out_dir=str(out),
        render_plots=True,
        render_review_path=str(rr),
        require_native_3c=True,
    )
    assert res["ok"] is True, res
    data = res["data"]
    assert data["mode"] == "multi_case_continuity"
    assert data["study_preset"] == "moisture_diffusion_ucs"
    assert len(data["cases"]) == 3
    for row in data["cases"]:
        assert "ae" in row["monitors"] and row["monitors"]["ae"]["n_events"] > 0
        assert "rose_3d" in row["monitors"]
        assert "sff" in row["monitors"]
        assert "energy" in row["monitors"]
    assert 1 <= len(data["rendered_pngs"]) <= 2
    for p in data["rendered_pngs"]:
        assert Path(p).is_file() and Path(p).stat().st_size > 15_000
    assert (out / "wave_m1_continuity_summary.json").is_file()
    summary = json.loads((out / "wave_m1_continuity_summary.json").read_text(encoding="utf-8"))
    assert len(summary["continuity_table"]) == 3


def test_render_paper_parity_3row_board_creates_valid_png(tmp_path: Path) -> None:
    """3-row visual parity board: Row 1 paper images, Row 2 sim images, Row 3 graphical error/advantage charts."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from itasca_personal.monitor.postprocess_presets import render_paper_parity_3row_board

    imgs = []
    for name in ("paper_a.png", "paper_b.png", "sim_a.png", "sim_b.png"):
        p = tmp_path / name
        fig, ax = plt.subplots(figsize=(3, 2), dpi=80)
        ax.plot([0, 1], [0, 1])
        ax.set_title(name)
        fig.savefig(p)
        plt.close(fig)
        imgs.append(p)

    out_png = tmp_path / "board_3row.png"
    meta = render_paper_parity_3row_board(
        title="Test 3-Row Paper Parity Board",
        row1_paper=[{"label": "Paper Fig A", "path": str(imgs[0])}, {"label": "Paper Fig B", "path": str(imgs[1])}],
        row2_sim=[{"label": "Sim 3D A", "path": str(imgs[2])}, {"label": "Sim 3D B", "path": str(imgs[3])}],
        metrics_compare=[
            {"label": "Dry", "paper": 61.6, "sim": 60.7},
            {"label": "D=1e-8", "paper": 32.9, "sim": 31.9},
            {"label": "D=1e-7", "paper": 24.8, "sim": 24.6},
        ],
        capability_deltas=[
            {"axis": "宏观UCS精度", "paper_score": 0.96, "sim_score": 0.97},
            {"axis": "3D空间表征", "paper_score": 0.40, "sim_score": 0.95},
            {"axis": "全监测AE/SFF", "paper_score": 0.35, "sim_score": 0.95},
            {"axis": "浸水自裂N0", "paper_score": 0.95, "sim_score": 0.20},
        ],
        out_png=out_png,
        pareto_tol_pct=30.0,
    )
    assert meta["ok"] is True
    assert out_png.is_file() and out_png.stat().st_size > 20_000


def test_render_paper_parity_3row_board_rejects_mismatched_pairs(tmp_path: Path) -> None:
    import pytest
    from itasca_personal.monitor.postprocess_presets import render_paper_parity_3row_board

    with pytest.raises(ValueError, match="1:1 pairing mismatch"):
        render_paper_parity_3row_board(
            title="Bad Pair",
            row1_paper=[{"fig_id": "Fig19a", "label": "Fig19a", "path": str(tmp_path / "a.png")}],
            row2_sim=[{"fig_id": "M1_Rose3D", "label": "Wrong M1", "path": str(tmp_path / "b.png")}],
            metrics_compare=[{"label": "Dry", "paper": 60.0, "sim": 59.0}],
            capability_deltas=[{"axis": "UCS", "paper_score": 0.9, "sim_score": 0.9}],
            out_png=tmp_path / "bad.png",
            strict_pair=True,
        )
