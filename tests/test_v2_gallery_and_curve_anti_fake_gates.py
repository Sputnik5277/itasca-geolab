"""Property & regression tests for Wave G1: anti-empty gap analysis gate & anti-linear-masquerade curve gate."""
from __future__ import annotations

import pytest

from itasca_geolab.closeout.audit_gallery_gate import check_gallery_gap_analysis_not_empty
from itasca_geolab.plot.plot_quality_gates import PlotQualityGateError, assert_repro_curve_provenance


def test_gallery_gap_gate_rejects_v5_placeholder_and_accepts_quantitative_audit() -> None:
    empty_html = (
        '<section class="audit-section" data-section-key="gap_root_cause">'
        '<h3>四、差距在哪？</h3><div class="gap-list"><div class="gap-item gap-minor">'
        '<h4>原图对照来源</h4><p>论文原图对照：fig8.jpg</p></div></div></section>'
    )
    hits = check_gallery_gap_analysis_not_empty(empty_html)
    assert len(hits) == 1 and hits[0].startswith("GALLERY_GAP_ANALYSIS_EMPTY")

    good_html = (
        '<section class="audit-section" data-section-key="gap_root_cause">'
        '<h3>四、差距在哪？</h3><p>本机细网 30609 球峰值抗拉强度 9.32 MPa 较论文 6.81 MPa 偏高 36.88%，'
        '主因孔隙率 0.12 与配位数 10.93 差异。</p></section>'
    )
    assert check_gallery_gap_analysis_not_empty(good_html) == []


def test_repro_curve_provenance_blocks_linear_masquerade_and_coarse_mesh_claim() -> None:
    xs = [0.0, 0.2, 0.4, 0.6, 0.8, 1.0]
    linear_ys = [6.81 * (1.0 - 0.9 * x) for x in xs]
    with pytest.raises(PlotQualityGateError, match="REPRO_ANALYTIC_MASQUERADE_AS_DEM"):
        assert_repro_curve_provenance(linear_ys, xs, repro_claim="dem_simulation")

    ok_ana = assert_repro_curve_provenance(linear_ys, xs, repro_claim="analytic_reference", source_kind="analytic_linear")
    assert ok_ana["gate_passed"] is True

    dem_ys = [6.81, 6.10, 5.15, 3.80, 1.95, 0.35]
    ok_dem = assert_repro_curve_provenance(dem_ys, xs, repro_claim="dem_simulation", mesh_tier_claimed="fine", n_balls=30609)
    assert ok_dem["gate_passed"] is True and ok_dem["linear_r2"] < 0.99999

    with pytest.raises(PlotQualityGateError, match="REPRO_MESH_TIER_MISMATCH"):
        assert_repro_curve_provenance(dem_ys, xs, repro_claim="dem_simulation", mesh_tier_claimed="fine", n_balls=8585)
