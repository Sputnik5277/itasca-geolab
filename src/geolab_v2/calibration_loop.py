"""M5 closed-loop damped inverse calibration with Grade-A lock & porosity/mesh decoupling (<=190L)."""
from __future__ import annotations

import re
from typing import Any

GRADE_A_LOCKED_STEMS: frozenset[str] = frozenset({
    "radius", "diameter", "height", "thickness", "density",
    "loading_mode", "water_content", "specimen_geometry", "porosity",
})
_UNIT_SUFFIX_RE = re.compile(r"_(?:m|mm|cm|kg_m3|pct|deg|rad)$", re.I)
_STRENGTH_PARAM_KEYS: tuple[str, ...] = (
    "pb_ten", "pb_ten_pa", "pb_ten_mpa", "pb_coh", "pb_coh_pa", "pb_coh_mpa",
    "fj_ten", "fj_ten_pa", "fj_coh", "fj_coh_pa",
)
_MODULUS_PARAM_KEYS: tuple[str, ...] = (
    "emod", "emod_pa", "emod_gpa", "emod_dry", "emod_dry_pa", "pb_emod", "pb_emod_pa",
)


def _is_grade_a_locked(key: str) -> bool:
    kl = key.strip().lower()
    stem = _UNIT_SUFFIX_RE.sub("", kl)
    return kl in GRADE_A_LOCKED_STEMS or stem in GRADE_A_LOCKED_STEMS


def compute_next_calibration_step(
    *,
    targets: dict[str, float],
    measured: dict[str, float],
    current_params: dict[str, float],
    submits_used: int = 1,
    max_submits: int = 12,
    no_progress_rounds: int = 0,
    no_progress_patience: int = 3,
    damping: float = 0.70,
    base_porosity: float | None = None,
    current_porosity: float | None = None,
    z_bond_base: float | None = None,
    z_bond_current: float | None = None,
    requested_mutations: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute next damped micro-param proposal; forbids Grade-A mutations (incl. *_m/*_mm) and supports *_pa aliases."""
    # 1. Hard Grade-A lock (unit-suffix invariant)
    forbidden = sorted(k for k in (requested_mutations or {}) if _is_grade_a_locked(str(k)))
    if forbidden:
        return {
            "ok": False,
            "error_code": "GRADE_A_MUTATION_FORBIDDEN",
            "message": f"Calibration cannot mutate Grade-A locked parameters: {forbidden}",
            "converged": False,
        }

    # 2. Explicit porosity alignment check (never mask porosity mismatch with mesh scaling!)
    if base_porosity is not None and current_porosity is not None:
        if abs(float(current_porosity) - float(base_porosity)) > 1e-4:
            return {
                "ok": False,
                "error_code": "POROSITY_BASELINE_MISMATCH",
                "message": (
                    f"Porosity mismatch ({current_porosity:.4f} vs baseline {base_porosity:.4f}); "
                    "align porosity before applying mesh coordination scaling."
                ),
                "recommended_porosity": float(base_porosity),
                "converged": False,
            }

    # 3. Compute errors
    rel_errs: dict[str, float] = {}
    for k, tgt in targets.items():
        if k in measured and float(tgt) > 0:
            rel_errs[k] = abs(float(measured[k]) - float(tgt)) / float(tgt) * 100.0
    if not rel_errs:
        return {"ok": False, "error_code": "NO_OVERLAPPING_METRICS", "converged": False}

    max_err = max(rel_errs.values())
    mean_err = sum(rel_errs.values()) / len(rel_errs)
    converged = (max_err <= 5.0) and (mean_err <= 3.0)
    budget_remaining = max(0, int(max_submits) - int(submits_used))

    if converged:
        return {
            "ok": True,
            "converged": True,
            "max_err_pct": round(max_err, 4),
            "mean_err_pct": round(mean_err, 4),
            "per_metric_err_pct": {k: round(v, 4) for k, v in rel_errs.items()},
            "budget_remaining": budget_remaining,
            "next_params": dict(current_params),
            "action": "STOP_CONVERGED",
        }

    if budget_remaining <= 0 or int(no_progress_rounds) >= int(no_progress_patience):
        return {
            "ok": True,
            "converged": False,
            "max_err_pct": round(max_err, 4),
            "mean_err_pct": round(mean_err, 4),
            "budget_remaining": budget_remaining,
            "next_params": dict(current_params),
            "action": "BUDGET_CIRCUIT_BREAKER",
        }

    # 4. Damped bounded inverse update across canonical & unit-suffixed micro keys
    damp = max(0.2, min(float(damping), 1.0))
    next_p = dict(current_params)
    updated_keys: list[str] = []

    s_key = next((k for k in ("sigma_t", "sigma_t_mpa", "ucs", "ucs_mpa", "peak_stress", "peak_stress_mpa") if k in targets and k in measured and measured[k] > 0), None)
    if s_key:
        raw_ratio = float(targets[s_key]) / float(measured[s_key])
        damped_ratio = max(0.4, min(2.5, 1.0 + damp * (raw_ratio - 1.0)))
        if z_bond_base and z_bond_current and z_bond_base > 0 and z_bond_current > 0:
            damped_ratio *= max(0.75, min(1.25, float(z_bond_base) / float(z_bond_current)))
        for pk in _STRENGTH_PARAM_KEYS:
            if pk in next_p:
                next_p[pk] = round(float(next_p[pk]) * damped_ratio, 6)
                updated_keys.append(pk)

    e_key = next((k for k in ("E", "E_gpa", "elastic_modulus", "emod_macro", "emod_gpa", "modulus_gpa") if k in targets and k in measured and measured[k] > 0), None)
    if e_key:
        raw_e = float(targets[e_key]) / float(measured[e_key])
        damped_e = max(0.4, min(2.5, 1.0 + damp * (raw_e - 1.0)))
        for pk in _MODULUS_PARAM_KEYS:
            if pk in next_p:
                next_p[pk] = round(float(next_p[pk]) * damped_e, 6)
                updated_keys.append(pk)

    if not updated_keys:
        return {
            "ok": False,
            "error_code": "NO_ADJUSTABLE_MICRO_PARAM",
            "message": f"No recognized micro parameter keys in current_params={sorted(current_params.keys())}; prevents silent no-op stall.",
            "converged": False,
        }

    return {
        "ok": True,
        "converged": False,
        "max_err_pct": round(max_err, 4),
        "mean_err_pct": round(mean_err, 4),
        "per_metric_err_pct": {k: round(v, 4) for k, v in rel_errs.items()},
        "budget_remaining": budget_remaining,
        "updated_keys": updated_keys,
        "next_params": next_p,
        "action": "PROPOSE_NEXT_SUBMIT",
    }
