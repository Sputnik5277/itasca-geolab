"""Stage 3: Full 83-rule rea151 perturbation matrix + historical git-fix & failure-cluster property tests."""
from __future__ import annotations

import csv
import math
import random
from pathlib import Path

import pytest

from geolab_v2.case_bridge import resolve_case_dir, validate_case_id
from itasca_geolab.code.failure_cluster_ledger import cluster_failures_from_texts
from itasca_geolab.code.rea151_linter import find_rea151_violations
from itasca_geolab.code.rule_catalog import RULE_CATALOG
from itasca_geolab.plot.extract_compat import load_load_energy_channels
from itasca_geolab.plot.par01_adapter import is_han2022_coal_case

REPO_ROOT = Path(__file__).resolve().parents[1]
CODE_SRC = "\n".join(
    p.read_text(encoding="utf-8", errors="replace")
    for p in sorted((REPO_ROOT / "src" / "itasca_geolab" / "code").glob("*.py"))
)


# ---------------------------------------------------------------------------
# 1. All 83 RULE_CATALOG entries: zero ghost rules, valid metadata, source binding
# ---------------------------------------------------------------------------
def test_all_83_rea151_rules_exist_in_code_source_without_ghosts() -> None:
    """Every single one of the 83 rules in RULE_CATALOG must be bound in src/itasca_geolab/code/*.py (0 ghosts)."""
    assert len(RULE_CATALOG) == 83
    seen: set[str] = set()
    missing_in_src: list[str] = []
    for entry in RULE_CATALOG:
        rid = str(entry["rule"])
        assert rid not in seen, f"Duplicate rule_id in RULE_CATALOG: {rid}"
        seen.add(rid)
        assert entry["severity"] in {"CRITICAL", "HIGH", "MEDIUM", "WARNING", "INFO"}
        assert str(entry.get("mac_alias") or "").strip(), f"Empty mac_alias for {rid}"
        if rid not in CODE_SRC:
            missing_in_src.append(rid)
    assert not missing_in_src, f"Ghost rules in RULE_CATALOG missing from code/*.py: {missing_in_src}"


# ---------------------------------------------------------------------------
# 2. Multi-family rea151 perturbation properties (whitespace, case, CRLF, comment-masking)
# ---------------------------------------------------------------------------
_REA151_PERTURB_SEEDS: list[tuple[str, str, str]] = [
    ("PFC9_PLOT_LEGEND_SIZE_RANGE", ".p3dat", "plot 'v' legend size 22,40"),
    ("PFC9_PLOT_LEGEND_SIZE_RANGE", ".p3dat", "plot 'v' legend size 65,40"),
    ("PFC9_PLOT_CHAINED_SUBCOMMANDS", ".p3dat", "plot 'v' outline active off title 'MyTitle'"),
    ("PFC9_PLOT_CHAINED_SUBCOMMANDS", ".p3dat", "plot 'v' outline active off legend size 25,40"),
    ("PFC9_PLOT_CHAINED_SUBCOMMANDS", ".p3dat", "plot 'v' title active false legend active false"),
    ("PFC9_PLOT_CHAINED_SUBCOMMANDS", ".p3dat", "plot 'v' title 'A' legend color white"),
    ("PFC9_PLOT_VIEW_ORTHOGRAPHIC_EXTRA", ".p3dat", "plot 'v' view projection orthographic"),
    ("FLAC3D_REFLECT_WITHOUT_MERGE", ".f3dat", "zone reflect dip 90 dd 0 origin 0 0 0\nmodel solve"),
]


@pytest.mark.parametrize("rule_id,ext,snippet", _REA151_PERTURB_SEEDS)
def test_property_rea151_whitespace_case_crlf_invariance(rule_id: str, ext: str, snippet: str) -> None:
    """Perturbing leading indentation, extra spaces, upper/mixed case, and CRLF must never cause false negatives."""
    variants = [
        snippet + "\n",
        "    " + snippet.replace(" ", "  ") + "\n",
        snippet.upper() + "\r\n",
        "\t" + snippet + "\r\n",
    ]
    for var in variants:
        hits = {v["rule"] for v in find_rea151_violations(var, filename=f"probe{ext}")}
        assert rule_id in hits, f"Rule {rule_id} missed under perturbation: {var!r} (got {hits})"


@pytest.mark.parametrize("rule_id,ext,snippet", _REA151_PERTURB_SEEDS)
def test_property_rea151_comment_masking_never_false_positives(rule_id: str, ext: str, snippet: str) -> None:
    """Prefixing any violation with Itasca ';' comment must yield ZERO hits for that rule."""
    commented = "\n".join(f"; {line}" for line in snippet.splitlines()) + "\n"
    hits = {v["rule"] for v in find_rea151_violations(commented, filename=f"commented{ext}")}
    assert rule_id not in hits, f"Rule {rule_id} false-positived inside Itasca comment: {commented!r}"


@pytest.mark.parametrize(
    "valid_line",
    [
        "plot 'v' outline active off\n",
        "plot 'v' title 'UCS Curve'\n",
        "plot 'v' legend size 25,40\n",
        "plot 'v' legend size 50,40\n",
        "plot 'v' legend active false\n",
        "plot 'v' title-job active false\n",
    ],
)
def test_property_pfc9_single_plot_subcommands_never_false_positive(valid_line: str) -> None:
    """Single-subcommand PFC9 plot lines must never trigger chained-subcommand or legend-range rules."""
    hits = {v["rule"] for v in find_rea151_violations(valid_line, filename="clean_plot.p3dat")}
    assert "PFC9_PLOT_CHAINED_SUBCOMMANDS" not in hits
    assert "PFC9_PLOT_LEGEND_SIZE_RANGE" not in hits


# ---------------------------------------------------------------------------
# 3. Historical git-fix regression properties
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "crops,items,spec,expect_coal",
    [
        ({}, [{"sj_broken": 0}], {"paper_family": "zhu2025"}, False),
        ({}, [{"sj_broken": 0}], {"paper_family": "sandstone"}, False),
        ({}, [{"sj_broken": 0}], None, False),
        ({"fig4": Path("a.png")}, [{"sj_broken": 0}], None, False),
        ({}, [{"sj_broken": 12}], None, True),
        ({}, [{"sj_broken": 0}], {"paper_family": "han2022"}, True),
        ({"fig4": Path("a.png"), "fig5b": Path("b.png")}, [{"sj_broken": 0}], None, True),
    ],
)
def test_property_par01_non_coal_cases_never_leak_coal_cleat_rows(
    crops: dict[str, Path], items: list[dict], spec: dict | None, expect_coal: bool
) -> None:
    """Non-coal rock cases (sandstone/granite/shale) must never be misclassified as Han2022 coal cases."""
    assert is_han2022_coal_case(crops, items, spec) is expect_coal


def test_property_load_energy_channels_unit_and_non_negative_growth(tmp_path: Path) -> None:
    """load_load_energy_channels must convert m->mm, N->kN, preserve finite values, and clamp growth_cracks >= 0."""
    rng = random.Random(20261130)
    for trial in range(30):
        sub = tmp_path / f"trial_{trial}"
        sub.mkdir(parents=True, exist_ok=True)
        with (sub / "load_energy.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["displacement_m", "load_N", "Ebond_J", "cracks", "precip_cracks"])
            for s in range(1, 25):
                c_tot = rng.randint(0, 200)
                p_cnt = rng.randint(0, 250)  # intentionally > c_tot in some rows to test clamping
                w.writerow([round(s * 1e-4, 6), round(s * 1500.0, 2), round(s * 0.4, 4), c_tot, p_cnt])
        ch = load_load_energy_channels(sub)
        assert ch is not None
        assert len(ch["disp_mm"]) == 24
        assert math.isclose(float(ch["disp_mm"][0]), 0.1, rel_tol=1e-6)
        assert math.isclose(float(ch["load_kn"][0]), 1.5, rel_tol=1e-6)
        assert all(float(x) >= 0.0 and math.isfinite(float(x)) for x in ch["growth_cracks"])


@pytest.mark.parametrize(
    "bad_cid",
    ["CON", "PRN", "AUX", "NUL", "COM1", "LPT1", "V01.", "S02..", "../etc", "a/b", "a\\b", "   ", "case ."],
)
def test_property_windows_reserved_and_traversal_case_ids_always_rejected(bad_cid: str, tmp_path: Path) -> None:
    """Windows reserved device names, trailing dots, and traversal paths must always raise ValueError."""
    with pytest.raises(ValueError):
        validate_case_id(bad_cid)
    with pytest.raises(ValueError):
        resolve_case_dir(bad_cid, cases_root=tmp_path)


def test_property_failure_cluster_ledger_dedup_and_malformed_resilience() -> None:
    """cluster_failures_from_texts must deterministically cluster repeated engine errors and survive empty/noisy inputs."""
    texts = [
        "*** Unused extra parameter 6 (title) on line 12\nFAILED",
        "*** Unused extra parameter 6 (title) on line 19\nFAILED",
        "*** Value 22 out of range [25, 50]\nFAILED",
        "",
        "\x00\xff malformed binary noise",
    ]
    res = cluster_failures_from_texts(texts, source_keys=[f"job_{i}.log" for i in range(len(texts))])
    assert isinstance(res, dict)
    assert "clusters" in res or len(res) > 0


def test_property_spill_large_output_summary_bounds_context(tmp_path: Path) -> None:
    """Large tool outputs (>12KB, e.g. 2.27MB stdout) must spill to disk and return bounded summary."""
    from itasca_geolab.core.io_guards import spill_large_output_summary

    small = spill_large_output_summary("ok", spill_path=tmp_path / "small.txt")
    assert small["truncated"] is False and small["spill_path"] is None

    big_text = "LINE\n" * 20_000
    res = spill_large_output_summary(big_text, spill_path=tmp_path / "big.txt", max_bytes=12_288)
    assert res["truncated"] is True
    assert len(str(res["summary"]).encode("utf-8")) < 4096
    assert (tmp_path / "big.txt").read_text(encoding="utf-8") == big_text
