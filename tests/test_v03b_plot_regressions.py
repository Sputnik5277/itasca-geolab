"""Regression guards for V03b native-review defects (PAR-01 band order, low-stress BTS ylim, 3D axis mm, MON-01 stress)."""
from __future__ import annotations

import inspect
from pathlib import Path

import pytest

import itasca_personal.monitor.postprocess_presets as pp
import itasca_personal.plot.ae_diagnostics_plot as aed

SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "itasca_personal"


def test_par01_pareto_band_order_when_tol_lt_10() -> None:
    """When pareto_tol_pct=5.0 (<10.0), green fine band must be [0, 5] and yellow band [5, 10], never inverted."""
    assert hasattr(pp, "compute_pareto_error_bands"), "Missing compute_pareto_error_bands helper"
    bands = pp.compute_pareto_error_bands(5.0)
    assert len(bands) == 2
    low_band, high_band = bands[0], bands[1]
    assert low_band["ymin"] == 0.0 and low_band["ymax"] == 5.0
    assert high_band["ymin"] == 5.0 and high_band["ymax"] == 10.0
    assert "<=5%" in low_band["label"]
    assert "<=10%" in high_band["label"]
    bands30 = pp.compute_pareto_error_bands(30.0)
    assert bands30[0]["ymin"] == 0.0 and bands30[0]["ymax"] == 10.0
    assert bands30[1]["ymin"] == 10.0 and bands30[1]["ymax"] == 30.0


def test_ae_3d_evo_low_stress_bts_ylim_not_crushed() -> None:
    """Low-stress Brazilian tensile curves (0.204 MPa) must not be crushed by a hardcoded 10.0 MPa floor."""
    src = (SRC_ROOT / "plot" / "ae_3d_bubble_plot.py").read_text(encoding="utf-8")
    assert "def compute_evolution_stress_ylim(" in src, "Missing compute_evolution_stress_ylim helper"
    assert "max(float(sig_s.max()) * 1.18, 10.0)" not in src
    try:
        import itasca_personal.plot.ae_3d_bubble_plot as ae3d
    except ModuleNotFoundError:
        return
    y_hi = ae3d.compute_evolution_stress_ylim([0.0, 0.12, 0.204])
    assert 0.22 <= y_hi <= 0.40, f"Low-stress BTS ylim crushed or invalid: {y_hi}"


def test_ae_3d_axis_labels_include_mm_and_no_negative_pad() -> None:
    """3D cylinder X/Y/Z axis labels must all include (mm) and avoid negative labelpad collisions."""
    src = (SRC_ROOT / "plot" / "ae_3d_bubble_plot.py").read_text(encoding="utf-8")
    assert 'set_xlabel("X (mm)"' in src
    assert 'set_ylabel("Y (mm)"' in src
    assert "labelpad=-5" not in src


def test_ae_diag_supports_injected_stress_and_honest_title(tmp_path: Path) -> None:
    """MON-01 must support external stress_series injection and report has_stress_curve honestly."""
    sig = inspect.signature(aed.render_ae_diagnostics_figure)
    assert "stress_series" in sig.parameters
    assert "stress_ylabel" in sig.parameters
    assert "log_m0" in sig.parameters
    try:
        import matplotlib  # noqa: F401
    except ModuleNotFoundError:
        return
    events = [
        {"tau_mean": 0.1 * i, "m0": 0.1 * (i + 1), "mw": -7.5 + 0.05 * i, "r_pct": 55.0}
        for i in range(1, 26)
    ]
    spec = aed.build_ae_diagnostics_spec(events, case_label="A1", window=10, step=5)
    res0 = aed.render_ae_diagnostics_figure(spec, out_png=tmp_path / "no_stress.png")
    assert res0.get("has_stress_curve") is False
    res1 = aed.render_ae_diagnostics_figure(
        spec,
        out_png=tmp_path / "with_stress.png",
        stress_series=([0.0, 0.5, 1.0], [0.0, 1.2, 0.7]),
        stress_ylabel="间接抗拉应力 σ_t (MPa)",
        log_m0=True,
    )
    assert res1.get("has_stress_curve") is True


def test_ae_3d_supports_brazilian_upright_and_load_arrows() -> None:
    """3D AE plot must render upright Brazilian disc + radial load arrows and uniaxial axial arrows."""
    geom_p = SRC_ROOT / "plot" / "ae_3d_geometry.py"
    assert geom_p.is_file(), "Missing ae_3d_geometry.py helper"
    gsrc = geom_p.read_text(encoding="utf-8")
    assert "def draw_brazilian_disc_shell_and_arrows(" in gsrc
    assert "def draw_uniaxial_shell_and_arrows(" in gsrc
    assert "ax.quiver(" in gsrc
    bsrc = (SRC_ROOT / "plot" / "ae_3d_bubble_plot.py").read_text(encoding="utf-8")
    assert 'loading_mode: str = "uniaxial"' in bsrc
    assert "show_load_arrows: bool = True" in bsrc


def test_pub_font_style_tnr_stix_unified() -> None:
    """Global publication font helper must exist with STIX math + TNR numeric tick helper."""
    p = SRC_ROOT / "plot" / "pub_font_style.py"
    assert p.is_file(), "Missing pub_font_style.py unified TNR+CJK font helper"
    src = p.read_text(encoding="utf-8")
    assert "def configure_pub_tnr_cjk_fonts(" in src
    assert "def apply_tnr_ticks(" in src
    assert '"stix"' in src
    assert "Times New Roman" in src


def test_all_core_plot_modules_wired_to_pub_font_style() -> None:
    """All 7 core matplotlib plot modules must delegate fonts to pub_font_style."""
    targets = [
        SRC_ROOT / "plot" / "ae_diagnostics_plot.py",
        SRC_ROOT / "plot" / "ae_3d_bubble_plot.py",
        SRC_ROOT / "plot" / "flow_archetypes.py",
        SRC_ROOT / "plot" / "paper_archetypes.py",
        SRC_ROOT / "plot" / "paper_archetypes_energy.py",
        SRC_ROOT / "plot" / "crack_aperture_kde.py",
        SRC_ROOT / "monitor" / "postprocess_presets.py",
    ]
    for path in targets:
        src = path.read_text(encoding="utf-8")
        assert "configure_pub_tnr_cjk_fonts" in src, f"{path.name} not wired to pub_font_style"


def test_flow_archetypes_v2_chinese_default_and_shadow_cards() -> None:
    """FLOW-01/02 must default to Chinese labels with lang='zh'|'en' switch and v2 shadow card styling."""
    src = (SRC_ROOT / "plot" / "flow_archetypes.py").read_text(encoding="utf-8")
    assert 'lang: str = "zh"' in src
    assert "启动耦合算法" in src
    assert "顺序弱耦合主循环" in src
    assert "否（迭代修正）" in src


