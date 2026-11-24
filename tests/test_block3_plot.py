"""Regression tests for Block 3 (itasca_personal.plot)."""
from __future__ import annotations

from itasca_personal import user_figure
from itasca_personal.plot import (
    PlotArtifact,
    PlotRequest,
    composition_facade,
    validate_plot_request,
)


def test_slot_validator_enforces_orphan_balls_and_udec_headless() -> None:
    bad_orphan = validate_plot_request(PlotRequest(slot_kind="ball", orphan_ball_cnt=3))
    assert bad_orphan["ok"] is False
    assert any("orphan_ball_cnt" in e for e in bad_orphan["errors"])

    bad_udec = validate_plot_request(
        PlotRequest(slot_kind="A", headless_udec=True, raw_commands="plot create 'live'")
    )
    assert bad_udec["ok"] is False

    ok = validate_plot_request(PlotRequest(slot_kind="C", entities=["axial_stress"], dpi=200))
    assert ok["ok"] is True


def test_plot_artifact_and_shim_and_facade() -> None:
    art = PlotArtifact(png_path="out.png", sha256="0" * 64, dims=(1200, 900))
    assert len(art.to_dict()["visual_checklist_5"]) == 5
    assert hasattr(user_figure, "render")
    assert hasattr(user_figure, "build_lego_commands")
    assert hasattr(composition_facade.plot_composition, "compile_composition")
    assert hasattr(composition_facade.case_render, "render_case")
