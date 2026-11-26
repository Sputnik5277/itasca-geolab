"""Pillar 5 Analytical Physics Oracles: Verified Theory Curves & PFC9 .tab Exporters."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Sequence


def newman_2d_3d_diffusion(
    *,
    diffusivity_2d: float = 2.5e-8,
    hours: Sequence[float] = (0.0, 1.0, 3.0, 5.0, 7.0, 10.0, 15.0, 20.0),
    lx_m: float = 0.05,
    ly_m: float = 0.10,
    w_sat_pct: float = 2.93,
    n_terms: int = 60,
) -> dict[str, Any]:
    """Yu2026 Eq.(26) 2D Newman analytical water content + exact 3D cylindrical Bessel J0 equivalent D."""
    bessel_j0_root1 = 2.4048255577
    geom_ratio = (bessel_j0_root1 ** 2) / ((math.pi / 2.0) ** 2)  # ~2.343
    d_3d_eq = diffusivity_2d / geom_ratio
    pi2 = math.pi * math.pi
    pts: list[tuple[float, float]] = []
    for h in hours:
        t_sec = float(h) * 3600.0
        if t_sec <= 0.0:
            pts.append((float(h), 0.0))
            continue
        sx = sum((1.0 / ((2 * k + 1) ** 2)) * math.exp(-diffusivity_2d * ((2 * k + 1) ** 2) * pi2 * t_sec / (lx_m * lx_m)) for k in range(n_terms))
        sy = sum((1.0 / ((2 * k + 1) ** 2)) * math.exp(-diffusivity_2d * ((2 * k + 1) ** 2) * pi2 * t_sec / (ly_m * ly_m)) for k in range(n_terms))
        w = max(0.0, min(w_sat_pct, w_sat_pct * (1.0 - (8.0 / pi2) * sx * (8.0 / pi2) * sy)))
        pts.append((float(h), round(w, 5)))
    return {"oracle": "newman_2d_3d_diffusion", "d_2d": diffusivity_2d, "d_3d_eq": d_3d_eq, "geom_ratio": round(geom_ratio, 4), "points": pts}


def xrd_4x4_cohesion_mean(
    *,
    sw_frac: float,
    xrd_probs: Sequence[float] = (0.543, 0.201, 0.135, 0.121),
    dry_coh_mpa: Sequence[Sequence[float]] = (
        (42.3, 32.5, 27.4, 15.4),
        (32.5, 38.1, 25.7, 13.7),
        (27.4, 25.7, 28.6, 12.0),
        (15.4, 13.7, 12.0, 9.52),
    ),
    k_mat: Sequence[Sequence[float]] = (
        (1.5, 2.5, 4.5, 12.0),
        (2.5, 4.0, 6.0, 14.0),
        (4.5, 6.0, 8.0, 16.0),
        (12.0, 14.0, 16.0, 30.0),
    ),
    beta_w: float = 0.205,
) -> float:
    """Yu2026 Eq.(28) XRD-weighted 4x4 mineral-pair parallel-bond cohesion expectation (MPa)."""
    total = 0.0
    for i, pi in enumerate(xrd_probs):
        for j, pj in enumerate(xrd_probs):
            total += float(pi) * float(pj) * float(dry_coh_mpa[i][j]) * math.exp(-beta_w * float(k_mat[i][j]) * float(sw_frac))
    return round(total, 4)


def ding2026_imbibition_props(sr_pct: float, *, axial_strain: float = 0.0055) -> dict[str, float]:
    """Ding2026 (JRMGE) Table 1 & Fig. 4 exponential weakening laws + continuum core/shell axial stress estimate."""
    sr = max(0.0, min(100.0, float(sr_pct)))
    e_gpa = 5.79 + 4.4 * math.exp(-0.033 * sr)
    coh_mpa = 8.28 + 7.08 * math.exp(-0.056 * sr)
    phi_rad = -0.047 * (sr / 100.0) + 0.642
    ucs_uni_mpa = 29.90 + 28.94 * math.exp(-0.055 * sr)
    ucs_imb_mpa = 26.22 + 32.61 * math.exp(-0.023 * sr)
    return {
        "sr_pct": sr,
        "e_gpa": round(e_gpa, 4),
        "coh_mpa": round(coh_mpa, 4),
        "phi_deg": round(math.degrees(phi_rad), 3),
        "ucs_uniform_mpa": round(ucs_uni_mpa, 3),
        "ucs_imbibition_mpa": round(ucs_imb_mpa, 3),
        "sigma3_est_mpa": round(-e_gpa * 1000.0 * axial_strain, 2),
    }


def hondros_brazilian_bts(*, peak_load_n: float, diameter_m: float = 0.05, thickness_m: float = 0.025) -> float:
    """ISRM / Hondros analytical Brazilian indirect tensile strength (MPa)."""
    if diameter_m <= 0.0 or thickness_m <= 0.0:
        raise ValueError("diameter_m and thickness_m must be positive")
    return round((2.0 * float(peak_load_n)) / (math.pi * float(diameter_m) * float(thickness_m)) / 1.0e6, 4)


def fang2026_triaxial_damage(
    *,
    strains: Sequence[float],
    e0_mpa: float,
    e_p_mpa: float,
    eps_cc: float,
    a_gumbel: float,
    b_gumbel: float,
    s_wri: float,
    p_weibull: float,
    k_weibull: float,
) -> list[tuple[float, float]]:
    """Fang2026 (IJRMMS) Eq.(15)-(16) unified water-rock interaction damage constitutive stress-strain curve (MPa)."""
    def _safe_gumbel(val: float) -> float:
        inner = max(-700.0, min(700.0, -(val - a_gumbel) / max(b_gumbel, 1e-9)))
        return math.exp(-min(700.0, math.exp(inner)))

    sig_cc = (e0_mpa + (e_p_mpa - e0_mpa) * _safe_gumbel(eps_cc)) * eps_cc
    out: list[tuple[float, float]] = []
    for eps in strains:
        e = float(eps)
        if e <= 0.0:
            out.append((e, 0.0))
        elif e <= eps_cc:
            sig = (e0_mpa + (e_p_mpa - e0_mpa) * _safe_gumbel(e)) * e
            out.append((e, round(sig, 4)))
        else:
            ratio = max(0.0, e / max(p_weibull, 1e-9))
            w_exp = min(700.0, math.exp(min(700.0, k_weibull * math.log(ratio)))) if ratio > 0.0 else 0.0
            sig = e_p_mpa * (1.0 - s_wri) * math.exp(-w_exp) * (e - eps_cc) + sig_cc
            out.append((e, round(sig, 4)))
    return out


def export_oracle_pfc9_tab(out_path: str | Path, points: Sequence[tuple[float, float]], *, table_name: str) -> Path:
    """Write any theory oracle curve in verified PFC3D 9.0 official table import format."""
    from ..plot.native_gui_curve import write_itasca_table_file
    return write_itasca_table_file(out_path, points, table_name=table_name)


def _strip_script_comments_for_phase(script_text: str) -> str:
    """Strip inline/full-line `;` (Itasca DAT/FISH) and `#` (Python) comments while respecting quotes."""
    cleaned: list[str] = []
    for raw_ln in script_text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        in_sq = False
        in_dq = False
        cut = len(raw_ln)
        for idx, ch in enumerate(raw_ln):
            if ch == "'" and not in_dq:
                in_sq = not in_sq
            elif ch == '"' and not in_sq:
                in_dq = not in_dq
            elif not in_sq and not in_dq and ch in (";", "#"):
                cut = idx
                break
        part = raw_ln[:cut].strip()
        if part:
            cleaned.append(part)
    return "\n".join(cleaned)


def check_phase_plan_requirements(script_text: str, required_phases: Sequence[str]) -> dict[str, Any]:
    """Pillar-5 mechanical workflow-DAG gate: ensure scripts implement declared phases (no silent cyclic->monotonic shortcuts)."""
    low = _strip_script_comments_for_phase(script_text).lower()
    missing: list[dict[str, str]] = []
    for phase in required_phases:
        tok = str(phase).strip().upper()
        if tok == "ENERGY_ON" and not (
            "model energy mechanical on" in low
            or "zone mechanical energy active true" in low
            or "zone mechanical energy active on" in low
        ):
            missing.append({"phase": tok, "reason": "Missing `model energy mechanical on` (PFC) or `zone mechanical energy active true` (FLAC3D) required by energy-budget phase plan."})
        elif tok == "CYCLIC_LOAD" and not (
            ("unload" in low or "floor" in low) and ("level" in low or "stage" in low or "cyc_" in low)
        ):
            missing.append({"phase": tok, "reason": "Missing multilevel unload/reload cycle tokens required by CYCLIC_LOAD phase plan."})
        elif tok == "FLAC_LARGE_STRAIN" and "model large-strain on" not in low:
            missing.append({"phase": tok, "reason": "Missing `model large-strain on` required by FLAC3D phase plan."})
        elif tok == "WET_SWELLING" and not any(k in low for k in ("swell", "imbib", "moisture", "saturat", "water", "sr_")):
            missing.append({"phase": tok, "reason": "Missing wet-swelling/moisture tokens required by WET_SWELLING phase plan."})
        elif tok == "EQUIL" and not any(k in low for k in ("ratio-average", "model solve", "model calm")):
            missing.append({"phase": tok, "reason": "Missing mechanical equilibrium command required by EQUIL phase plan."})
    return {"ok": len(missing) == 0, "required_phases": list(required_phases), "missing": missing}
