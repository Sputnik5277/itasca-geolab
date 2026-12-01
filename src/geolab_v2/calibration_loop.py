"""M5 closed-loop damped inverse calibration with Grade-A lock & porosity/mesh decoupling (<=190L)."""
from __future__ import annotations

from typing import Any

GRADE_A_LOCKED_KEYS: frozenset[str] = frozenset({
    "radius", "diameter", "height", "thickness", "density",
    "loading_mode", "water_content", "specimen_geometry", "porosity",
})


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
    """Compute next damped pb_ten/pb_coh/emod proposal; forbids Grade-A mutation and decouples porosity vs mesh Z_bond."""
    # 1. Hard Grade-A lock
    mut_keys = set((requested_mutations or {}).keys())
    forbidden = sorted(mut_keys & GRADE_A_LOCKED_KEYS)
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

    # 4. Damped bounded inverse update
    damp = max(0.2, min(float(damping), 1.0))
    next_p = dict(current_params)
    # Strength ratio (sigma_t or ucs)
    s_key = next((k for k in ("sigma_t", "ucs", "peak_stress") if k in targets and k in measured and measured[k] > 0), None)
    if s_key and ("pb_ten" in next_p or "pb_coh" in next_p):
        raw_ratio = float(targets[s_key]) / float(measured[s_key])
        damped_ratio = max(0.4, min(2.5, 1.0 + damp * (raw_ratio - 1.0)))
        if z_bond_base and z_bond_current and z_bond_base > 0 and z_bond_current > 0:
            damped_ratio *= max(0.75, min(1.25, float(z_bond_base) / float(z_bond_current)))
        if "pb_ten" in next_p:
            next_p["pb_ten"] = round(float(next_p["pb_ten"]) * damped_ratio, 6)
        if "pb_coh" in next_p:
            next_p["pb_coh"] = round(float(next_p["pb_coh"]) * damped_ratio, 6)

    # Modulus ratio (E / elastic_modulus)
    e_key = next((k for k in ("E", "elastic_modulus", "emod_macro") if k in targets and k in measured and measured[k] > 0), None)
    if e_key and "emod" in next_p:
        raw_e = float(targets[e_key]) / float(measured[e_key])
        damped_e = max(0.4, min(2.5, 1.0 + damp * (raw_e - 1.0)))
        next_p["emod"] = round(float(next_p["emod"]) * damped_e, 6)

    return {
        "ok": True,
        "converged": False,
        "max_err_pct": round(max_err, 4),
        "mean_err_pct": round(mean_err, 4),
        "per_metric_err_pct": {k: round(v, 4) for k, v in rel_errs.items()},
        "budget_remaining": budget_remaining,
        "next_params": next_p,
        "action": "PROPOSE_NEXT_SUBMIT",
    }
