"""Benchmark Theory Workbench Presets built from real V04 and V02 paper extractions."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def build_v04_theory_workbench_inputs(case_dir: str | Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build real V04 (Shi2024 SciRep WaterPillar) theory_spec + 5-slot handoff from paper_extraction.json."""
    pe_p = Path(case_dir) / "outputs" / "paper_extraction.json"
    pe = json.loads(pe_p.read_text(encoding="utf-8")) if pe_p.is_file() else {}
    paper_id = str(pe.get("paper_id") or "PPC-2024-Shi-SciRep-WaterPillar")
    spec = {
        "schema_version": "theory_spec.v1",
        "case_id": "V04_Shi2024_SciRep_WaterPillar",
        "paper_id": paper_id,
        "title": "Shi2024 Water-Immersed Coal Pillar Softening & Permeability Coupling",
        "variables": {
            "x": {"unit": "fraction", "physical_bounds": [0.0, 1.0]},
            "s1": {"unit": "MPa", "physical_bounds": [0.0, 100.0]},
            "K": {"unit": "1e-17 m^2", "physical_bounds": [0.01, 500.0]},
            "K0": {"unit": "1e-17 m^2", "physical_bounds": [0.1, 100.0]},
            "phi0": {"unit": "fraction", "physical_bounds": [0.01, 0.5]},
            "S": {"unit": "m", "physical_bounds": [5.0, 100.0]},
            "M": {"unit": "m", "physical_bounds": [1.0, 20.0]},
            "K_sand": {"unit": "GPa", "physical_bounds": [0.5, 80.0]},
            "G_sand": {"unit": "GPa", "physical_bounds": [0.2, 50.0]},
            "eps_ax": {"unit": "fraction", "physical_bounds": [0.0, 0.05]},
        },
        "constants": {"phi0": 0.08, "K0": 7.9549, "M": 7.0, "K_sand": 6.2, "G_sand": 3.1},
        "errata_links": [
            {
                "errata_id": "ERRATA-V04-DISC-01",
                "evidence_tier": "paper_self_contradiction",
                "forbidden_nominal_formula": "Dc(x)=0.49*exp(-x/0.92)+1.8689",
                "corrected_formula": "Dc(x)=1.7932-0.7932*exp(0.520*x)",
            },
            {
                "errata_id": "ERRATA-V04-DISC-02",
                "evidence_tier": "paper_self_contradiction",
                "forbidden_nominal_formula": "Table 1 Medium sandstone K=3.1 GPa, G=6.2 GPa",
                "corrected_formula": "K=6.2 GPa, G=3.1 GPa (nu=0.2857)",
            },
            {
                "errata_id": "ERRATA-V04-DISC-03",
                "evidence_tier": "physics_inference",
                "forbidden_nominal_formula": "phi = phi0*(K0/K)^(1/3)",
                "corrected_formula": "phi = phi0*(K/K0)^(1/3)",
            },
        ],
        "equations": [
            {
                "eq_id": "V04_Eq5_Dc",
                "name": "Cohesion softening Dc(Sw)",
                "expr": "1.7932 - 0.7932*exp(0.520*x)",
                "output_unit": "fraction",
                "physical_bounds": [0.0, 1.0],
                "sweep": {"var": "x", "values": [0.0, 0.2, 0.4, 0.6, 0.8, 1.0], "unit": "fraction"},
                "assertions": [
                    {"kind": "boundary_at", "x": 0.0, "expected": 1.0, "tol": 1e-3},
                    {"kind": "assert_monotonic", "direction": "non_increasing"},
                    {"kind": "range", "min": 0.0, "max": 1.0},
                ],
            },
            {
                "eq_id": "V04_Eq5_Dphi",
                "name": "Friction angle softening Dphi(Sw)",
                "expr": "0.7182*exp(-0.590*x) + 0.2818",
                "output_unit": "fraction",
                "physical_bounds": [0.0, 1.0],
                "sweep": {"var": "x", "values": [0.0, 0.2, 0.4, 0.6, 0.8, 1.0], "unit": "fraction"},
                "assertions": [
                    {"kind": "boundary_at", "x": 0.0, "expected": 1.0, "tol": 1e-3},
                    {"kind": "assert_monotonic", "direction": "non_increasing"},
                ],
            },
            {
                "eq_id": "V04_Eq5_De",
                "name": "Elastic modulus softening De(Sw)",
                "expr": "1.5436 - 0.5436*exp(0.670*x)",
                "output_unit": "fraction",
                "physical_bounds": [0.0, 1.0],
                "sweep": {"var": "x", "values": [0.0, 0.2, 0.4, 0.6, 0.8, 1.0], "unit": "fraction"},
                "assertions": [
                    {"kind": "boundary_at", "x": 0.0, "expected": 1.0, "tol": 1e-3},
                    {"kind": "assert_monotonic", "direction": "non_increasing"},
                ],
            },
            {
                "eq_id": "V04_Eq5_DRC",
                "name": "UCS softening DRC(Sw)",
                "expr": "0.6420*exp(-2.160*x) + 0.3580",
                "output_unit": "fraction",
                "physical_bounds": [0.0, 1.0],
                "sweep": {"var": "x", "values": [0.0, 0.2, 0.4, 0.6, 0.8, 1.0], "unit": "fraction"},
                "assertions": [
                    {"kind": "boundary_at", "x": 0.0, "expected": 1.0, "tol": 1e-3},
                    {"kind": "assert_monotonic", "direction": "non_increasing"},
                ],
            },
            {
                "eq_id": "V04_Eq13_KE",
                "name": "Elastic core permeability KE(sigma1)",
                "expr": "7.9549*exp(-4.8879*(1 - exp(-0.3888*s1)))",
                "output_unit": "1e-17 m^2",
                "physical_bounds": [0.01, 20.0],
                "sweep": {"var": "s1", "values": [0.0, 4.0, 8.0, 12.0, 16.0, 20.0], "unit": "MPa"},
                "assertions": [{"kind": "assert_monotonic", "direction": "non_increasing"}],
            },
            {
                "eq_id": "V04_Eq15_KC",
                "name": "Kozeny-Carman porosity phi(K)",
                "expr": "phi0*(K/K0)**(1/3)",
                "output_unit": "fraction",
                "physical_bounds": [0.01, 0.5],
                "sweep": {"var": "K", "values": [2.0, 4.0, 7.9549, 12.0, 16.0], "unit": "1e-17 m^2"},
                "assertions": [
                    {"kind": "boundary_at", "x": 7.9549, "expected": 0.08, "tol": 1e-4},
                    {"kind": "assert_monotonic", "direction": "non_decreasing"},
                ],
            },
            {
                "eq_id": "V04_Eq21_DL",
                "name": "Critical pillar damage threshold DL(S)",
                "expr": "(S - 2*M)/S * 100",
                "output_unit": "%",
                "physical_bounds": [0.0, 100.0],
                "sweep": {"var": "S", "values": [26.0, 28.0, 30.0, 32.0, 34.0, 36.0], "unit": "m"},
                "assertions": [{"kind": "assert_monotonic", "direction": "non_decreasing"}],
            },
            {
                "eq_id": "V04_Tbl1_nu",
                "name": "Medium sandstone Poisson ratio nu",
                "expr": "(3*K_sand - 2*G_sand)/(2*(3*K_sand + G_sand))",
                "output_unit": "fraction",
                "physical_bounds": [0.0, 0.499],
                "assertions": [
                    {"kind": "range", "min": 0.0, "max": 0.499},
                    {"kind": "inequality", "lhs": "K_sand", "op": ">", "rhs": "G_sand"},
                ],
            },
            {
                "eq_id": "V04_Coal_Piecewise_Stress",
                "name": "Piecewise coal constitutive axial stress curve (pre-peak + post-peak)",
                "piecewise": [
                    {"when": "eps_ax <= 0.010", "expr": "710.0 * eps_ax"},
                    {"when": "else", "expr": "7.10 * exp(-180.0 * (eps_ax - 0.010))"},
                ],
                "output_unit": "MPa",
                "physical_bounds": [0.0, 30.0],
                "sweep": {"var": "eps_ax", "values": [0.0, 0.004, 0.008, 0.010, 0.014, 0.020], "unit": "fraction"},
                "assertions": [
                    {"kind": "boundary_at", "x": 0.0, "expected": 0.0, "tol": 1e-6},
                    {"kind": "assert_peak_exists", "min_peak_x": 0.008, "max_peak_x": 0.012, "min_peak_y": 6.5, "max_peak_y": 8.0},
                ],
            },
        ],
        "plots": [
            {
                "plot_id": "V04-THEORY-01",
                "title": "Shi (2024) Constrained Softening Laws vs. Water Saturation",
                "xlabel": r"Water Saturation $S_w$ (-)",
                "ylabel": r"Softening Coefficient $D$ (-)",
                "series": [
                    {"eq_id": "V04_Eq5_Dc", "label": r"$D_c(S_w)$ Cohesion", "semantic": "water_saturation", "marker": "o"},
                    {"eq_id": "V04_Eq5_Dphi", "label": r"$D_\varphi(S_w)$ Friction", "semantic": "cohesion_strength", "marker": "s"},
                    {"eq_id": "V04_Eq5_De", "label": r"$D_E(S_w)$ Modulus", "semantic": "dry_baseline", "marker": "^"},
                    {"eq_id": "V04_Eq5_DRC", "label": r"$D_{RC}(S_w)$ UCS", "semantic": "damage_failure", "marker": "D"},
                ],
            },
            {
                "plot_id": "V04-THEORY-02",
                "title": "Coal Pillar Critical Damage Threshold & Constitutive Peak",
                "xlabel": r"Pillar Width $S$ (m)",
                "ylabel": r"Critical Damage $D_L$ (%)",
                "series": [
                    {"eq_id": "V04_Eq21_DL", "label": r"$D_L(S) = (S - 2M)/S \times 100\%$", "semantic": "damage_failure", "marker": "o"},
                ],
            },
        ],
    }
    handoff = {
        "schema_version": "theory_to_sim_handoff.v1",
        "case_id": "V04_Shi2024_SciRep_WaterPillar",
        "paper_id": paper_id,
        "engine": "flac3d",
        "loading_mode": "triaxial",
        "engines": ["flac3d"],
        "slots": {
            "S1_geometry": [{"param": "W_pillar in [26..36] m, M=7.0 m", "tier": "A", "engine_bindings": {"flac3d": "zone create brick coal pillar mesh"}}],
            "S2_constitutive": [{"param": "Dc(Sw), Dphi(Sw), De(Sw), DRC(Sw)", "tier": "A", "engine_bindings": {"flac3d": "FISH Mohr-Coulomb softening update"}}],
            "S3_field_or_defect_plugin": [{"param": "KE(s1), Ks(s1), phi=phi0*(K/K0)^(1/3)", "tier": "A", "engine_bindings": {"flac3d": "FISH sequential fluid-solid loop (0..40)"}}],
            "S4_boundary": [{"param": "overburden gamma*H, trapezoidal goaf head", "tier": "A", "engine_bindings": {"flac3d": "zone face apply stress-zz & pp"}}],
            "S5_loading": [{"param": "3-step mining & water immersion sequence (Fig.11)", "tier": "A", "engine_bindings": {"flac3d": "stage1 excavate -> stage2 immerse -> stage3 adjacent face"}}],
        },
        "required_monitor_probes": [
            {
                "probe_id": "PROBE_PILLAR_ELASTIC_CORE",
                "hook_stage": "post_stage_solve",
                "quantities": ["plastic_zone_or_core", "stress_profile"],
                "target_slot": "S3_field_or_defect_plugin",
                "unit": "m / MPa",
                "purpose": "Track elastic core width ratio and double-peak abutment stress vs DL(S)",
            },
            {
                "probe_id": "PROBE_STRAIN_ENERGY_REDISTRIBUTION",
                "hook_stage": "end_of_run",
                "quantities": ["mechanical_energy", "failure_cloud", "stress_strain"],
                "target_slot": "S2_constitutive",
                "unit": "kJ/m^3 / MPa",
                "purpose": "Track elastic strain energy U_e transition from cup-shaped to two-wedge",
            },
        ],
        "relaxed_assumptions": [
            {"theory_assumption": "Limit-equilibrium 1D slice (Eq. 6-12) uniform immersion", "sim_relaxation": "3D trapezoidal seepage front + elastoplastic strain-softening redistribution"}
        ],
        "pending_c_tier_calibration": ["coal_field_cohesion_reduction_factor", "goaf_water_head_step_count"],
    }
    return spec, handoff


def build_v02_theory_workbench_inputs(case_dir: str | Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build real V02 (Ding2026 JRMGE Imbibition) theory_spec + 5-slot handoff from paper_extraction.json."""
    pe_p = Path(case_dir) / "outputs" / "paper_extraction.json"
    pe = json.loads(pe_p.read_text(encoding="utf-8")) if pe_p.is_file() else {}
    paper_id = str(pe.get("paper_id") or "PPC-2026-Ding-SpatiotempImbibition")
    spec = {
        "schema_version": "theory_spec.v1",
        "case_id": "V02_Ding2026_JRMGE_Imbibition",
        "paper_id": paper_id,
        "title": "Ding2026 Two-Phase Imbibition Seepage & Saturation Weakening Laws",
        "variables": {
            "Sr": {"unit": "%", "physical_bounds": [0.0, 100.0]},
            "Sr_frac": {"unit": "fraction", "physical_bounds": [0.01, 1.0]},
            "Pec": {"unit": "MPa", "physical_bounds": [0.1, 50.0]},
            "phi": {"unit": "rad", "physical_bounds": [0.1, 1.2]},
        },
        "constants": {"Pec": 4.82},
        "errata_links": [
            {
                "errata_id": "ERRATA-V02-DISC-01",
                "evidence_tier": "paper_self_contradiction",
                "forbidden_nominal_formula": "Table 3: E = 5.79 + 4.4 exp(-0.033 Sr) MPa",
                "corrected_formula": "E(Sr) = 5.79 + 4.40 * exp(-0.033 * Sr) GPa",
            },
            {
                "errata_id": "ERRATA-V02-DISC-02",
                "evidence_tier": "physics_inference",
                "forbidden_nominal_formula": "phi = -0.047 * Sr(%) + 0.642",
                "corrected_formula": "phi(Sr) = -0.047 * (Sr/100.0) + 0.642 rad",
            },
        ],
        "equations": [
            {
                "eq_id": "V02_Eq4_Pc",
                "name": "Van Genuchten capillary pressure Pc(Sr_frac)",
                "expr": "Pec*(Sr_frac**(-2) - 1)**0.5",
                "output_unit": "MPa",
                "physical_bounds": [0.0, 100.0],
                "sweep": {"var": "Sr_frac", "values": [0.10, 0.20, 0.40, 0.60, 0.77], "unit": "fraction"},
                "assertions": [{"kind": "assert_monotonic", "direction": "non_increasing"}],
            },
            {
                "eq_id": "V02_Eq6_krw",
                "name": "Water relative permeability krw(Sr_frac)",
                "expr": "(Sr_frac**0.5)*(1 - (1 - Sr_frac**2)**0.5)**2",
                "output_unit": "fraction",
                "physical_bounds": [0.0, 1.0],
                "sweep": {"var": "Sr_frac", "values": [0.05, 0.20, 0.40, 0.60, 0.77], "unit": "fraction"},
                "assertions": [
                    {"kind": "assert_monotonic", "direction": "non_decreasing"},
                    {"kind": "range", "min": 0.0, "max": 1.0},
                ],
            },
            {
                "eq_id": "V02_E_Uniform",
                "name": "Elastic modulus weakening E(Sr)",
                "expr": "5.79 + 4.40*exp(-0.033*Sr)",
                "output_unit": "GPa",
                "physical_bounds": [1.0, 20.0],
                "sweep": {"var": "Sr", "values": [0.0, 20.0, 40.0, 60.0, 80.0, 100.0], "unit": "%"},
                "assertions": [{"kind": "assert_monotonic", "direction": "non_increasing"}],
            },
            {
                "eq_id": "V02_UCS_Uniform",
                "name": "Uniform peak strength sigma_p(Sr)",
                "expr": "29.90 + 28.94*exp(-0.055*Sr)",
                "output_unit": "MPa",
                "physical_bounds": [10.0, 80.0],
                "sweep": {"var": "Sr", "values": [0.0, 20.0, 40.0, 60.0, 80.0, 100.0], "unit": "%"},
                "assertions": [{"kind": "assert_monotonic", "direction": "non_increasing"}],
            },
            {
                "eq_id": "V02_phi_rad",
                "name": "Friction angle phi(Sr) in radians",
                "expr": "-0.047*(Sr/100.0) + 0.642",
                "output_unit": "rad",
                "physical_bounds": [0.4, 0.8],
                "sweep": {"var": "Sr", "values": [0.0, 20.0, 40.0, 60.0, 80.0, 100.0], "unit": "%"},
                "assertions": [{"kind": "assert_monotonic", "direction": "non_increasing"}],
            },
        ],
        "plots": [
            {
                "plot_id": "V02-THEORY-01",
                "title": "Ding (2026) Saturation-Dependent UCS & Modulus Weakening",
                "xlabel": r"Saturation Degree $S_r$ (%)",
                "ylabel": r"Peak Strength $\sigma_p$ (MPa)",
                "series": [
                    {"eq_id": "V02_UCS_Uniform", "label": r"$\sigma_p(S_r)$ Uniform", "semantic": "damage_failure", "marker": "o"},
                ],
            },
            {
                "plot_id": "V02-THEORY-02",
                "title": "Ding (2026) Water Relative Permeability vs. Saturation",
                "xlabel": r"Saturation Fraction $S_r$ (-)",
                "ylabel": r"Relative Permeability $k_{rw}$ (-)",
                "series": [
                    {"eq_id": "V02_Eq6_krw", "label": r"$k_{rw}(S_r)$", "semantic": "water_saturation", "marker": "s"},
                ],
            },
        ],
    }
    handoff = {
        "schema_version": "theory_to_sim_handoff.v1",
        "case_id": "V02_Ding2026_JRMGE_Imbibition",
        "paper_id": paper_id,
        "engine": "flac3d",
        "loading_mode": "ucs",
        "engines": ["flac3d", "pfc3d"],
        "slots": {
            "S1_geometry": [{"param": "D=0.05 m, H=0.10 m cylinder", "tier": "A", "engine_bindings": {"flac3d": "zone create cylinder", "pfc3d": "wall generate cylinder"}}],
            "S2_constitutive": [
                {"param": "E(Sr), c(Sr), phi(Sr)", "tier": "A", "engine_bindings": {"flac3d": "zone property young/cohesion/friction", "pfc3d": "contact property pb_emod/pb_coh/pb_fa"}},
                {"param": "pb_ten_dry, pb_coh_dry, emod_dry", "tier": "C", "engine_bindings": {"pfc3d": "parallel-bond dry calibration"}},
            ],
            "S3_field_or_defect_plugin": [{"param": "Pc(Sr), krw(Sr), radial Sr(r,t) front", "tier": "B", "engine_bindings": {"flac3d": "two-phase VG seepage", "pfc3d": "radial Sr CSV field mapping"}}],
            "S4_boundary": [{"param": "Pec=4.82 MPa lateral capillary suction", "tier": "A", "engine_bindings": {"flac3d": "zone face apply pp", "pfc3d": "top/bottom platens"}}],
            "S5_loading": [{"param": "quasi-static axial compression 0.01 mm/s", "tier": "A", "engine_bindings": {"flac3d": "zone face apply velocity-z", "pfc3d": "wall attribute velocity-z"}}],
        },
        "required_monitor_probes": [
            {
                "probe_id": "PROBE_WETTING_FRONT_GRADIENT",
                "hook_stage": "post_stage_solve",
                "quantities": ["field_slice", "stress_strain"],
                "target_slot": "S3_field_or_defect_plugin",
                "unit": "% / MPa",
                "purpose": "Capture radial Sr(r,t) gradient and wet-dry stress bifurcation",
            },
            {
                "probe_id": "PROBE_AE_CRACK_NUCLEATION",
                "hook_stage": "during_solve",
                "quantities": ["ae_moment_tensor", "failure_cloud"],
                "target_slot": "S2_constitutive",
                "unit": "count / Mw",
                "purpose": "Capture AE nucleation & AF-RA crack mode evolution",
            },
        ],
        "relaxed_assumptions": [
            {"theory_assumption": "1D parallel spring k_imb = A*k1 + B*k5", "sim_relaxation": "3D heterogeneous radial Sr(r,t) + explicit discrete tensile/shear bond breakage"}
        ],
        "pending_c_tier_calibration": ["pb_ten_dry", "pb_coh_dry", "emod_dry", "pb_coh_wet_ratio"],
    }
    return spec, handoff


