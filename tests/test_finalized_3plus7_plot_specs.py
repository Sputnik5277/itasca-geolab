"""Red-to-green gates for finalized 3-core + extensible-7-optional plot architecture."""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import pytest


def _write_synthetic_extract_case(case_dir: Path) -> None:
    ext = case_dir / "outputs" / "extract"
    cond_specs = [("A1", 0.0, 1.20), ("A2", 2.20, 0.55), ("A3", 4.41, 0.18)]
    manifest = {"case_id": case_dir.name, "study_preset": "coal_water_bts", "conditions": {}}
    rng = np.random.default_rng(42)

    for idx, (cid, w_pct, pk) in enumerate(cond_specs):
        sub = ext / cid
        sub.mkdir(parents=True, exist_ok=True)
        manifest["conditions"][cid] = {"omega_pct": w_pct, "sr_pct": w_pct * 22.0}
        (sub / f"metrics_{cid}.json").write_text(
            json.dumps({
                "cond": cid, "omega_pct": w_pct, "peak_sigma_t_mpa": pk,
                "target_sigma_t_mpa": pk * 1.03, "sj_broken": 400 + idx * 350,
                "sj_broken_pct": 4.0 + idx * 3.5, "ek_eb_boundary_final_pct": 0.25 + 0.05 * idx,
                "inertial_number_I": 5.0e-5 * (1 + idx),
            }),
            encoding="utf-8",
        )
        n_pts = 40
        eps = np.linspace(0.0, 0.006 - idx * 0.001, n_pts)
        sig = pk * np.sin(np.linspace(0.0, np.pi * 0.72, n_pts))
        with (sub / "stress_strain_table.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["step", "axial_force_n", "axial_stress_mpa", "axial_strain", "crack_total", "crack_tension", "crack_shear"])
            for s in range(n_pts):
                ct = int((s / (n_pts - 1)) ** 2 * (500 + idx * 60))
                w.writerow([s * 500, sig[s] * 1900, sig[s], eps[s], ct, int(ct * 0.94), ct - int(ct * 0.94)])

        with (sub / "probe_energy_budget.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["step", "e_strain", "e_slip", "e_kin", "e_pb", "e_dashpot"])
            for s in range(n_pts):
                st = s * 500
                frac = (s / (n_pts - 1)) ** 1.5
                w.writerow([st, 0.12 * frac, 0.04 * frac, 0.0005 * frac, 0.08 * frac, 0.015 * frac])

        with (sub / "ae_events.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["event_id", "n_cracks", "tension_cracks", "shear_cracks", "dominant_type", "x", "y", "z", "age_s", "tau_mean", "duration_s", "m0", "mw", "r_val"])
            for e_i in range(25):
                tau = (e_i + 1) / 26.0
                m0 = (0.30 - 0.07 * idx) * (0.2 + tau)
                w.writerow([e_i + 1, 8, 7, 1, "tension", rng.uniform(-0.01, 0.01), rng.uniform(-0.005, 0.005), rng.uniform(-0.02, 0.02), tau * 0.005, tau, 1e-4, m0, 0.5, 65.0])

        with (sub / "cracks_dfn.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["x", "y", "z", "nx", "ny", "nz", "dip", "ddir", "radius", "opening", "slip", "mode", "age", "dfn_name"])
            for c_i in range(80):
                age = (0.005 - idx * 0.0008) * ((c_i + 1) / 80.0) ** 0.7
                w.writerow([rng.uniform(-0.012, 0.012), rng.uniform(-0.008, 0.008), rng.uniform(-0.02, 0.02), 1.0, 0.0, 0.0, 90.0, 0.0, 0.001, 1e-5, 2e-5, "tension" if c_i % 10 else "shear", age, "crack_tension" if c_i % 10 else "crack_shear"])

        pos = rng.uniform(-0.02, 0.02, size=(120, 3))
        pos[:, 0] = rng.uniform(-0.024, 0.024, size=120)
        pos[:, 1] = rng.uniform(-0.011, 0.011, size=120)
        pos[:, 2] = rng.uniform(-0.024, 0.024, size=120)
        np.savez(sub / "balls_endstate.npz", pos=pos, radius=np.full(120, 0.00095), u_mag=rng.uniform(0, 8e-5, size=120), coord=np.full(120, 8.0))

        with (sub / "contacts.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["x", "y", "z", "nx", "ny", "nz", "fn", "fs", "fsx", "fsy", "fsz", "bonded", "slip", "b1_id", "b2_id"])
            for k_i in range(180):
                th = rng.uniform(0, 2 * np.pi)
                ph = rng.uniform(0, np.pi)
                nx, ny, nz = np.sin(ph) * np.cos(th), np.sin(ph) * np.sin(th), np.cos(ph)
                fn = (1.5 - 0.3 * idx) * (0.3 + 2.5 * abs(nz) ** 2)
                fs = 0.25 * fn
                w.writerow([rng.uniform(-0.02, 0.02), rng.uniform(-0.01, 0.01), rng.uniform(-0.02, 0.02), nx, ny, nz, fn, fs, fs * 0.5, 0.0, fs * 0.5, 1, 1 if k_i % 4 == 0 else 0, k_i, k_i + 1])

    (ext / "extract_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def test_router_3core_plus_extensible_optional_tiers() -> None:
    from itasca_geolab.plot.plot_router import (
        CORE_MANDATORY_TEMPLATES,
        OPTIONAL_TEMPLATE_CATALOG,
        build_plot_plan,
        register_optional_template,
    )

    assert CORE_MANDATORY_TEMPLATES == ("FLOW-01", "STD-01", "PAR-01")
    for opt in ("PUB-01", "MON-01-3D", "MON-01", "MON-04", "TPL-05", "TPL-06", "WAVE-M1"):
        assert opt in OPTIONAL_TEMPLATE_CATALOG

    register_optional_template("CUSTOM-OPT-99", {"trigger": "custom", "slot_kind": "C"})
    try:
        assert "CUSTOM-OPT-99" in OPTIONAL_TEMPLATE_CATALOG
        plan = build_plot_plan(case_id="SMOKE_3PLUS7", plot_mode="original", available_quantities=["stress_strain", "crack_total", "ae_moment_tensor"])
        assert plan["template_tiers"]["core_mandatory"] == ["FLOW-01", "STD-01", "PAR-01"]
        assert "WAVE-M1" in plan["template_tiers"]["optional_library"]
    finally:
        OPTIONAL_TEMPLATE_CATALOG.pop("CUSTOM-OPT-99", None)


def test_std01_profiles_and_extract_driven_registry() -> None:
    from itasca_geolab.plot.plot_archetype_adapters import EXTRACT_DRIVEN_TEMPLATES
    from itasca_geolab.plot.std01_adapter import STD01_3C_2CURVE_PROFILES

    for prof in ("pfc_lab", "pfc_hydromech", "flac_continuum", "dem_block_3dec"):
        assert prof in STD01_3C_2CURVE_PROFILES
        assert len(STD01_3C_2CURVE_PROFILES[prof]["clouds"]) == 3
        assert len(STD01_3C_2CURVE_PROFILES[prof]["curves"]) == 2
    for tid in ("FLOW-01", "STD-01", "PAR-01", "WAVE-M1", "MON-01", "MON-01-3D", "MON-04", "TPL-05", "TPL-06"):
        assert tid in EXTRACT_DRIVEN_TEMPLATES


@pytest.mark.parametrize(
    "tid",
    ("FLOW-01", "STD-01", "PAR-01", "WAVE-M1", "MON-01-3D", "MON-04", "TPL-05", "TPL-06"),
)
def test_finalized_extract_adapter_renders_valid_png(tid: str, tmp_path: Path) -> None:
    from itasca_geolab.plot.plot_archetype_adapters import render_archetype_from_extract

    case_dir = tmp_path / "SMOKE_3PLUS7"
    _write_synthetic_extract_case(case_dir)
    out_dir = tmp_path / "plots"
    out_dir.mkdir()
    out_png = out_dir / f"{tid}.png"
    res = render_archetype_from_extract(tid, case_dir, out_png)
    assert res is not None, f"{tid} returned None"
    assert out_png.is_file() and out_png.stat().st_size > 10_000
    assert out_png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_finalized_extract_adapters_sha_distinct_contract(tmp_path: Path) -> None:
    from itasca_geolab.plot.plot_archetype_adapters import (
        assert_no_duplicate_sha256_outputs,
        render_archetype_from_extract,
    )

    case_dir = tmp_path / "SMOKE_3PLUS7_SHA"
    _write_synthetic_extract_case(case_dir)
    out_dir = tmp_path / "plots"
    out_dir.mkdir()
    rendered: list[Path] = []
    for tid in ("FLOW-01", "PAR-01"):
        out_png = out_dir / f"{tid}.png"
        render_archetype_from_extract(tid, case_dir, out_png)
        rendered.append(out_png)
    assert assert_no_duplicate_sha256_outputs(rendered)["ok"] is True
    alias_png = out_dir / "PAR-01-DUP.png"
    alias_png.write_bytes((out_dir / "PAR-01.png").read_bytes())
    dup_chk = assert_no_duplicate_sha256_outputs(rendered + [alias_png])
    assert dup_chk["ok"] is False and dup_chk["duplicates"]


def test_finalized_plot_modules_respect_500_line_hard_cap() -> None:
    repo = Path(__file__).resolve().parents[1]
    for rel in (
        "src/itasca_geolab/plot/std01_adapter.py",
        "src/itasca_geolab/plot/par01_adapter.py",
        "src/itasca_geolab/plot/matrix_adapters.py",
        "src/itasca_geolab/plot/wave_m1_composite.py",
        "src/itasca_geolab/plot/plot_archetype_adapters.py",
        "src/itasca_geolab/plot/plot_router.py",
        "src/itasca_geolab/plot/flow_archetypes.py",
    ):
        p = repo / rel
        assert p.is_file(), f"Missing {rel}"
        n_lines = len(p.read_text(encoding="utf-8").splitlines())
        assert n_lines <= 500, f"{rel} has {n_lines}L > 500L"
    assert len((repo / "src/geolab_v2/case_bridge.py").read_text(encoding="utf-8").splitlines()) <= 889
    assert len((repo / "src/geolab_v2/mcp_server.py").read_text(encoding="utf-8").splitlines()) <= 682
