"""Deterministic 3-Pass PBM Calibration Engine (fixed 0.5 MPa seating preload + Pareto tolerance)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class CalibrationSample:
    pass_index: int
    emod_gpa: float
    pb_ten_mpa: float
    pb_coh_mpa: float
    obs_e_gpa: float
    obs_ucs_mpa: float
    seating_preload_mpa: float = 0.5


def get_dry_benchmark_tolerance(engine: str = "pfc3d") -> float:
    """Return Tier-2 dry benchmark convergence tolerance aligned with M7 SSOT (FLAC <= 3%, PFC <= 5%)."""
    from itasca_geolab.closeout.assertions import ERROR_TIER_THRESHOLDS

    eng = (engine or "pfc3d").strip().lower()
    if eng.startswith("flac"):
        return ERROR_TIER_THRESHOLDS["tier2_dry_benchmark_flac_pct"] / 100.0
    return ERROR_TIER_THRESHOLDS["tier2_dry_benchmark_pfc_pct"] / 100.0


def evaluate_calibration_window(
    obs_e_gpa: float,
    obs_ucs_mpa: float,
    target_e_gpa: float = 6.15,
    target_ucs_mpa: float = 76.10,
    mode: Literal["pareto", "strict", "dry_benchmark"] = "pareto",
    engine: str = "pfc3d",
) -> dict:
    """Evaluate calibration convergence: dry_benchmark/strict aligns with Tier-2 (FLAC<=3%, PFC<=5%), pareto=+/-12%."""
    if mode in ("dry_benchmark", "strict"):
        tol = get_dry_benchmark_tolerance(engine)
    else:
        tol = 0.12
    e_err = (obs_e_gpa - target_e_gpa) / target_e_gpa
    ucs_err = (obs_ucs_mpa - target_ucs_mpa) / target_ucs_mpa
    passed = abs(e_err) <= tol and abs(ucs_err) <= tol
    return {
        "passed": passed,
        "mode": mode,
        "tolerance": tol,
        "e_rel_err": round(e_err, 4),
        "ucs_rel_err": round(ucs_err, 4),
    }


def propose_next_calibration_params(
    history: list[CalibrationSample],
    target_e_gpa: float = 6.15,
    target_ucs_mpa: float = 76.10,
    mode: Literal["pareto", "strict", "dry_benchmark"] = "pareto",
    engine: str = "pfc3d",
) -> dict:
    """Compute Pass 2 first-order scaling or Pass 3 secant/power-law update with overshoot guard."""
    if not history:
        raise ValueError("history must contain at least Pass 1 sample")
    last = history[-1]
    verdict = evaluate_calibration_window(
        last.obs_e_gpa, last.obs_ucs_mpa, target_e_gpa, target_ucs_mpa, mode=mode, engine=engine
    )
    if verdict["passed"]:
        return {"action": "ACCEPT", "verdict": verdict, "next_params": None}

    if len(history) >= 2 and abs(history[-1].seating_preload_mpa - history[-2].seating_preload_mpa) > 1e-6:
        raise ValueError(
            "Boundary condition drift: seating_preload_mpa changed between passes; "
            "fix preload at 0.5 MPa before applying scaling laws."
        )

    coh_ratio = last.pb_coh_mpa / last.pb_ten_mpa if last.pb_ten_mpa > 0 else 0.90

    # Check 2-round consecutive overshoot alert (poteto P25)
    overshoot_alert = False
    if len(history) >= 2:
        prev_err = history[-2].obs_ucs_mpa - target_ucs_mpa
        curr_err = last.obs_ucs_mpa - target_ucs_mpa
        if (prev_err < 0 < curr_err or prev_err > 0 > curr_err) and abs(curr_err) >= abs(prev_err):
            overshoot_alert = True

    if len(history) == 1:
        # Pass 1 -> Pass 2: First-order linear scaling under fixed preload
        next_emod = last.emod_gpa * (target_e_gpa / max(last.obs_e_gpa, 1e-6))
        next_ten = last.pb_ten_mpa * (target_ucs_mpa / max(last.obs_ucs_mpa, 1e-6))
        method = "pass2_first_order_linear"
    else:
        # Pass 2 -> Pass 3+: Empirical effective amplification secant / power-law update
        p_prev, p_curr = history[-2], history[-1]
        # Log-slope secant with clamping to absorb softening nonlinear coupling
        if (
            abs(p_curr.emod_gpa - p_prev.emod_gpa) > 1e-6
            and p_curr.obs_e_gpa > 0
            and p_prev.obs_e_gpa > 0
        ):
            alpha_e = max(0.75, min(1.25, (p_curr.obs_e_gpa / p_curr.emod_gpa) / (p_prev.obs_e_gpa / p_prev.emod_gpa)))
            eff_e_ratio = (p_curr.obs_e_gpa / p_curr.emod_gpa) * (alpha_e ** 0.5)
            next_emod = target_e_gpa / max(eff_e_ratio, 1e-6)
        else:
            next_emod = last.emod_gpa * (target_e_gpa / max(last.obs_e_gpa, 1e-6))

        if (
            abs(p_curr.pb_ten_mpa - p_prev.pb_ten_mpa) > 1e-6
            and p_curr.obs_ucs_mpa > 0
            and p_prev.obs_ucs_mpa > 0
        ):
            alpha_u = max(0.75, min(1.25, (p_curr.obs_ucs_mpa / p_curr.pb_ten_mpa) / (p_prev.obs_ucs_mpa / p_prev.pb_ten_mpa)))
            eff_u_ratio = (p_curr.obs_ucs_mpa / p_curr.pb_ten_mpa) * (alpha_u ** 0.5)
            next_ten = target_ucs_mpa / max(eff_u_ratio, 1e-6)
        else:
            next_ten = last.pb_ten_mpa * (target_ucs_mpa / max(last.obs_ucs_mpa, 1e-6))
        method = "pass3_secant_coupling"

    next_coh = next_ten * coh_ratio
    return {
        "action": "RECALIBRATE",
        "method": method,
        "overshoot_alert": overshoot_alert,
        "verdict": verdict,
        "next_params": {
            "emod_gpa": round(next_emod, 3),
            "pb_ten_mpa": round(next_ten, 3),
            "pb_coh_mpa": round(next_coh, 3),
            "seating_preload_mpa": last.seating_preload_mpa,
        },
    }


import math as _math
from typing import Any


@dataclass(frozen=True)
class MetricTarget:
    """Single macro calibration or holdout validation target."""
    name: str
    target: float
    unit: str = ""
    weight: float = 1.0
    tolerance: float = 0.12
    stage: Literal["elastic", "strength", "fatigue", "anisotropy", "all"] = "all"
    split: Literal["calibration", "holdout"] = "calibration"


def evaluate_multi_targets(
    observed: dict[str, float],
    targets: list[MetricTarget],
) -> dict[str, Any]:
    """Evaluate calibration targets (for optimization score) separately from holdout targets."""
    if not targets:
        raise ValueError("targets must not be empty")
    cal_items: list[dict[str, Any]] = []
    holdout_items: list[dict[str, Any]] = []
    weighted_sq = 0.0
    total_w = 0.0
    cal_passed = True
    holdout_passed = True

    for t in targets:
        if t.name not in observed:
            raise ValueError(f"Missing observed metric '{t.name}'")
        obs_v = float(observed[t.name])
        denom = max(abs(t.target), 1e-12)
        rel_err = (obs_v - t.target) / denom
        ok = abs(rel_err) <= t.tolerance
        rec = {
            "name": t.name,
            "observed": round(obs_v, 6),
            "target": t.target,
            "unit": t.unit,
            "rel_err": round(rel_err, 4),
            "tolerance": t.tolerance,
            "stage": t.stage,
            "split": t.split,
            "passed": ok,
        }
        if t.split == "holdout":
            holdout_items.append(rec)
            if not ok:
                holdout_passed = False
        else:
            cal_items.append(rec)
            weighted_sq += t.weight * ((rel_err / max(t.tolerance, 1e-6)) ** 2)
            total_w += t.weight
            if not ok:
                cal_passed = False

    if total_w <= 0.0:
        raise ValueError("At least one target with split='calibration' and weight > 0 is required")
    score = round(_math.sqrt(weighted_sq / total_w), 4)
    return {
        "passed": cal_passed,
        "holdout_passed": holdout_passed if holdout_items else None,
        "score": score,
        "calibration_metrics": cal_items,
        "holdout_metrics": holdout_items,
    }


def propose_constrained_update(
    history: list[dict[str, Any]],
    targets: list[MetricTarget],
    *,
    param_to_metric: dict[str, str],
    locked_params: set[str] | list[str] | None = None,
    param_bounds: dict[str, tuple[float, float]] | None = None,
    max_log_step: float = 1.0,
    max_rounds: int = 3,
) -> dict[str, Any]:
    """Deterministic constrained multi-target calibration update with Grade-A parameter lock & 3-round fuse.

    Each history entry must be {'params': {name: float, ...}, 'observed': {metric: float, ...}}.
    Locked parameters (e.g. Grade-A paper values like pb_coh=1e8 Pa) are guaranteed delta == 0.0.
    Holdout targets are audited but NEVER enter parameter update steps.
    """
    if not history:
        raise ValueError("history must contain at least 1 calibration sample")
    locked = set(locked_params or ())
    bounds = param_bounds or {}
    cal_target_map = {t.name: t for t in targets if t.split == "calibration"}

    evals = [evaluate_multi_targets(h["observed"], targets) for h in history]
    curr_eval = evals[-1]
    curr_params = {k: float(v) for k, v in history[-1]["params"].items()}

    if curr_eval["passed"]:
        disclosure = [
            {
                "param": p,
                "status": "LOCKED_GRADE_A" if p in locked else "FREE_CALIBRATED",
                "old": v,
                "new": v,
                "factor": 1.0,
            }
            for p, v in sorted(curr_params.items())
        ]
        return {
            "action": "ACCEPT",
            "verdict": curr_eval,
            "next_params": None,
            "deteriorated": False,
            "scaling_disclosure": disclosure,
        }

    if len(history) >= max_rounds:
        disclosure = [
            {
                "param": p,
                "status": "LOCKED_GRADE_A" if p in locked else "FREE_UNCONVERGED",
                "old": v,
                "new": v,
                "factor": 1.0,
            }
            for p, v in sorted(curr_params.items())
        ]
        return {
            "action": "FUSE_ESCALATE",
            "reason": f"Calibration did not converge within {max_rounds} rounds; escalate for premise/physics review.",
            "verdict": curr_eval,
            "next_params": None,
            "deteriorated": len(evals) >= 2 and curr_eval["score"] > evals[-2]["score"],
            "scaling_disclosure": disclosure,
        }

    deteriorated = len(evals) >= 2 and curr_eval["score"] > evals[-2]["score"]
    shrink = 0.5 if deteriorated else 1.0
    base_idx = -2 if deteriorated else -1
    base_params = {k: float(v) for k, v in history[base_idx]["params"].items()}
    base_obs = history[base_idx]["observed"]

    next_params: dict[str, float] = {}
    disclosure: list[dict[str, Any]] = []

    for pname, old_val in sorted(base_params.items()):
        if pname in locked:
            next_params[pname] = old_val
            disclosure.append({
                "param": pname,
                "status": "LOCKED_GRADE_A",
                "old": old_val,
                "new": old_val,
                "factor": 1.0,
            })
            continue
        mname = param_to_metric.get(pname)
        if not mname or mname not in cal_target_map:
            next_params[pname] = old_val
            disclosure.append({
                "param": pname,
                "status": "UNMAPPED_HELD",
                "old": old_val,
                "new": old_val,
                "factor": 1.0,
            })
            continue

        tgt = cal_target_map[mname].target
        obs = max(float(base_obs[mname]), 1e-12)
        raw_ratio = max(tgt / obs, 1e-6)
        log_step = _math.log(raw_ratio) * shrink
        clamped_log = max(-abs(max_log_step), min(abs(max_log_step), log_step))
        proposed = old_val * _math.exp(clamped_log)
        if pname in bounds:
            lo, hi = bounds[pname]
            proposed = max(float(lo), min(float(hi), proposed))
        proposed = round(proposed, 6)
        next_params[pname] = proposed
        disclosure.append({
            "param": pname,
            "status": "FREE_UPDATED",
            "old": old_val,
            "new": proposed,
            "factor": round(proposed / old_val, 4) if old_val != 0 else 1.0,
            "target_metric": mname,
        })

    return {
        "action": "RECALIBRATE",
        "method": "constrained_log_step_rollback" if deteriorated else "constrained_log_step",
        "deteriorated": deteriorated,
        "step_shrink": shrink,
        "verdict": curr_eval,
        "next_params": next_params,
        "scaling_disclosure": disclosure,
    }
