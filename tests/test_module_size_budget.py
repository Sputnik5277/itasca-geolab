"""Mechanical anti-bloat gate: enforces <=500 L on all new/sliced modules and freezes monolith high-water marks."""
from __future__ import annotations

from pathlib import Path

SRC_PKG = Path(__file__).resolve().parents[1] / "src" / "itasca_geolab"

# All new & P3-D sliced modules MUST stay <= 500 lines (poteto inverted-triangle Tier 2 gate)
STRICT_500L_MODULES = (
    "bricks/falsification.py",
    "bricks/pid_resolver.py",
    "closeout/asset_packager.py",
    "bricks/promoter.py",
    "bricks/tools.py",
    "code/env_fingerprint.py",
    "code/batch_scheduler.py",
    "code/calibrate_tools.py",
    "code/console_batch.py",
    "code/console_fail_fast.py",
    "code/case_feedback_ingestor.py",
    "code/failure_cluster_ledger.py",
    "code/self_harness_audit.py",
    "code/rule_catalog.py",
    "code/sav_extractor.py",
    "execution/timing_ledger.py",
    "gui/gui_job.py",
    "gui/job_close.py",
    "gui/job_helpers.py",
    "gui/job_runner.py",
    "gui/job_state.py",
    "modules/manifest_admission.py",
    "modules/manifest_composition.py",
    "modules/module_manifest.py",
    "plot/figure_presets.py",
    "plot/figure_slots.py",
    "plot/figure_spec.py",
    "plot/figure_styles.py",
    "plot/native_gui_curve.py",
    "plot/panel_grid.py",
    "plot/paper_archetypes.py",
    "monitor/ae_statistics.py",
    "monitor/contact_fabric_rose.py",
    "monitor/contact_rose_3d.py",
    "monitor/energy_budget.py",
    "monitor/measure_crosshair.py",
    "monitor/moment_tensor_ae.py",
    "monitor/sff_anisotropy.py",
    "monitor/continuity_runner.py",
    "monitor/postprocess_presets.py",
    "monitor/wave_m1_runner.py",
    "code/pfc_script_hygiene.py",
    "plot/ae_3d_bubble_plot.py",
    "plot/ae_diagnostics_plot.py",
    "plot/contact_rose_3d_plot.py",
    "plot/contact_rose_plot.py",
    "plot/crack_aperture_kde.py",
    "plot/sff_anisotropy_plot.py",
    "plot/stereonet_dfn.py",
)

# Remaining unsplit legacy monoliths frozen at current high-water mark (only allowed to shrink, never grow)
MONOLITH_HIGH_WATER = {
    "knowledge/indexer.py": 1430,
    "knowledge/doc_loader.py": 1430,
    "bricks/engine.py": 910,
}


def _line_count(rel: str) -> int:
    p = SRC_PKG / rel
    assert p.is_file(), f"Missing tracked module: {rel}"
    return len(p.read_text(encoding="utf-8", errors="replace").splitlines())


def test_new_and_sliced_modules_stay_under_500_lines() -> None:
    over = [(rel, _line_count(rel)) for rel in STRICT_500L_MODULES if _line_count(rel) > 500]
    assert not over, f"Modules exceeded 500-line anti-bloat budget: {over}"


def test_legacy_monoliths_never_grow_past_high_water_mark() -> None:
    regressed = [
        (rel, _line_count(rel), cap)
        for rel, cap in MONOLITH_HIGH_WATER.items()
        if (SRC_PKG / rel).is_file() and _line_count(rel) > cap
    ]
    assert not regressed, f"Monolith grew past frozen high-water mark (slice instead of appending): {regressed}"
