"""Auto-discovering anti-bloat gate: enforces <=500L across ALL src/itasca_geolab/**/*.py except frozen legacy monoliths."""
from __future__ import annotations

from pathlib import Path

SRC_PKG = Path(__file__).resolve().parents[1] / "src" / "itasca_geolab"
SRC_V2_PKG = Path(__file__).resolve().parents[1] / "src" / "geolab_v2"

# Frozen geolab_v2 monoliths (>500L as of 2026-11-29 S3): only allowed to shrink, NEVER grow.
V2_MONOLITH_HIGH_WATER: dict[str, int] = {
    "admission.py": 658,
    "case_bridge.py": 889,
    "mcp_server.py": 682,
    "rsi_promoter.py": 663,
    "supervisor.py": 567,
}
DEFAULT_MAX_LINES = 500

# Frozen legacy monoliths (>500L as of 2026-11-25): only allowed to shrink, NEVER grow.
MONOLITH_HIGH_WATER: dict[str, int] = {
    "knowledge/doc_loader.py": 1430,
    "knowledge/indexer.py": 1425,
    "gui/gui_workflow.py": 945,
    "plot_composition.py": 940,
    "version_profiles.py": 940,
    "code/rea151_linter.py": 940,
    "stage_tools.py": 935,
    "bricks/engine.py": 910,
    "tools.py": 895,
    "code/workflow_runner.py": 895,
    "module_engine.py": 890,
    "gui/udec_conpty.py": 865,
    "rocktesting_adapter.py": 840,
    "knowledge/search.py": 775,
    "closeout/assertions.py": 700,
    "module_runtime.py": 680,
    "gui/gui_plot.py": 660,
    "plot/figure_render.py": 600,
    "pb_event_provider.py": 565,
    "native_plot_verification.py": 550,
}


def find_size_budget_violations(
    pkg_root: Path,
    *,
    monolith_caps: dict[str, int] | None = None,
    default_cap: int = DEFAULT_MAX_LINES,
) -> list[tuple[str, int, int]]:
    """Return list of (rel_posix, actual_lines, cap) for every .py exceeding its budget."""
    caps = monolith_caps if monolith_caps is not None else MONOLITH_HIGH_WATER
    violations: list[tuple[str, int, int]] = []
    for p in sorted(pkg_root.rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        rel = p.relative_to(pkg_root).as_posix()
        n = len(p.read_text(encoding="utf-8", errors="replace").splitlines())
        cap = caps.get(rel, default_cap)
        if n > cap:
            violations.append((rel, n, cap))
    return violations


def test_all_src_modules_respect_auto_discovered_500l_budget() -> None:
    """Every existing non-monolith AND every future new .py under src/itasca_geolab/ must stay <= 500L."""
    violations = find_size_budget_violations(SRC_PKG)
    assert not violations, f"Modules exceeded size budget (slice instead of bloating): {violations}"


def test_all_geolab_v2_modules_respect_auto_discovered_500l_budget() -> None:
    """Every non-monolith AND every future new .py under src/geolab_v2/ must stay <= 500L; monoliths may only shrink."""
    violations = find_size_budget_violations(SRC_V2_PKG, monolith_caps=V2_MONOLITH_HIGH_WATER)
    assert not violations, f"geolab_v2 modules exceeded size budget (slice instead of bloating): {violations}"


def test_auto_budget_gate_catches_501_line_new_module(tmp_path: Path) -> None:
    """Red->Green proof: a brand-new 501-line module is rejected automatically without manual registration."""
    bad = tmp_path / "new_bloated_module.py"
    bad.write_text("# line\n" * 501, encoding="utf-8")
    v = find_size_budget_violations(tmp_path, monolith_caps={})
    assert v == [("new_bloated_module.py", 501, 500)]
    bad.write_text("# line\n" * 500, encoding="utf-8")
    assert find_size_budget_violations(tmp_path, monolith_caps={}) == []


LEGACY_EXCLUSIONS_RATCHET_CAP = 25


def test_fast_ci_exclusions_ratchet_never_grows() -> None:
    """Ratchet gate: scripts/run_fast_ci.py LEGACY_OR_SLOW_EXCLUSIONS may only shrink, NEVER grow."""
    ci_path = Path(__file__).resolve().parents[1] / "scripts" / "run_fast_ci.py"
    ns: dict = {"__file__": str(ci_path)}
    exec(compile(ci_path.read_text(encoding="utf-8"), str(ci_path), "exec"), ns)
    exclusions = ns["LEGACY_OR_SLOW_EXCLUSIONS"]
    assert len(exclusions) <= LEGACY_EXCLUSIONS_RATCHET_CAP, (
        f"LEGACY_OR_SLOW_EXCLUSIONS grew past ratchet cap ({len(exclusions)} > {LEGACY_EXCLUSIONS_RATCHET_CAP})"
    )
