"""MCP tool facade for deterministic multi-target calibration with Grade-A parameter lock."""
from __future__ import annotations

from typing import Any, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from ..envelope_v2 import build_v2
from .calibrate_3pass import (
    MetricTarget,
    evaluate_multi_targets,
    get_dry_benchmark_tolerance,
    propose_constrained_update,
)


def _parse_targets(raw_targets: list[dict[str, Any]]) -> list[MetricTarget]:
    out: list[MetricTarget] = []
    for item in raw_targets:
        out.append(
            MetricTarget(
                name=str(item["name"]),
                target=float(item["target"]),
                unit=str(item.get("unit", "")),
                weight=float(item.get("weight", 1.0)),
                tolerance=float(item.get("tolerance", 0.12)),
                stage=item.get("stage", "all"),
                split=item.get("split", "calibration"),
            )
        )
    return out


def validate_micro_skeleton_guard(skeleton: dict[str, Any] | None) -> dict[str, Any]:
    """Enforce micro-skeleton physical guards before 3-pass calibration (blocks loose/coarse fake fits)."""
    if not isinstance(skeleton, dict) or not skeleton:
        return {"ok": True, "violations": []}
    violations: list[dict[str, Any]] = []
    por = skeleton.get("porosity")
    if por is not None and float(por) > 0.25:
        violations.append({
            "rule_id": "MICRO_SKELETON_POROSITY_TOO_HIGH",
            "message": f"PFC3D packing porosity={float(por):.3f} > 0.25 (violates rocktesting3d dense standard).",
        })
    coord = skeleton.get("coordination_number")
    if coord is None:
        coord = skeleton.get("Z")
    if coord is not None and float(coord) < 9.0:
        violations.append({
            "rule_id": "MICRO_SKELETON_LOW_COORDINATION",
            "message": f"PFC3D mean coordination number Z={float(coord):.2f} < 9.0 (risks brittle crack collapse).",
        })
    het = skeleton.get("het_spread")
    if het is not None and float(het) <= 0.0:
        violations.append({
            "rule_id": "MICRO_SKELETON_ZERO_HETEROGENEITY",
            "message": f"PFC3D het_spread={float(het):.3f} <= 0 (requires micro-heterogeneity > 0 for realistic AE/cracking).",
        })
    dr_mm = skeleton.get("dr_mm")
    if dr_mm is None and skeleton.get("radius") is not None and skeleton.get("mesh_r"):
        dr_mm = (float(skeleton["radius"]) * 1000.0) / float(skeleton["mesh_r"])
    if dr_mm is not None and float(dr_mm) > 1.05:
        violations.append({
            "rule_id": "MICRO_SKELETON_FLAC_MESH_TOO_COARSE",
            "message": f"FLAC3D radial mesh dr={float(dr_mm):.2f} mm > 1.0 mm (too coarse for interface stress spike).",
        })
    return {"ok": len(violations) == 0, "violations": violations}




_TRI_TARGET_AXES: dict[str, tuple[str, ...]] = {
    "strength": ("ucs", "sigma_c", "sigmac", "peak_stress", "compressive", "strength", "cohesion"),
    "modulus": ("young", "modulus", "e_gpa", "emod", "stiffness", "elastic_modulus", "e_dry", "e"),
    "lateral_or_tensile": ("poisson", "nu", "bts", "sigma_t", "sigmat", "tensile", "tension", "t_c_ratio", "crack_ratio", "dilation"),
}


def _classify_dry_target_axis(name: str) -> str | None:
    low = (name or "").strip().lower()
    if low == "e":
        return "modulus"
    for axis, tokens in _TRI_TARGET_AXES.items():
        for tok in tokens:
            if tok == "e":
                continue
            if tok == low or tok in low:
                return axis
    return None


def validate_dry_tri_target_calibration(
    targets: list[MetricTarget],
    observed: dict[str, float] | None = None,
    *,
    engine: str = "pfc3d",
    require_tri_target: bool = False,
) -> dict[str, Any]:
    """Audit dry-state tri-target joint calibration (strength + modulus + lateral/tensile) against Tier-2 bounds."""
    tol = get_dry_benchmark_tolerance(engine)
    covered: dict[str, list[str]] = {k: [] for k in _TRI_TARGET_AXES}
    dry_eval: list[dict[str, Any]] = []
    any_exceed = False
    for t in targets:
        if t.split != "calibration":
            continue
        axis = _classify_dry_target_axis(t.name)
        if axis is not None:
            covered[axis].append(t.name)
        if observed is not None and t.name in observed and abs(t.target) > 1e-12:
            obs_v = float(observed[t.name])
            rel_err = abs(obs_v - t.target) / abs(t.target)
            passed_t2 = rel_err <= tol
            if not passed_t2:
                any_exceed = True
            dry_eval.append({
                "name": t.name,
                "axis": axis or "other",
                "target": t.target,
                "observed": obs_v,
                "rel_err_pct": round(rel_err * 100.0, 3),
                "tier2_tol_pct": round(tol * 100.0, 2),
                "passed_tier2": passed_t2,
            })
    missing_axes = [ax for ax, names in covered.items() if not names]
    tri_complete = len(missing_axes) == 0
    ok = (tri_complete and not any_exceed) if require_tri_target else True
    return {
        "ok": ok,
        "engine": engine,
        "tier2_tolerance_pct": round(tol * 100.0, 2),
        "tri_target_complete": tri_complete,
        "covered_axes": covered,
        "missing_axes": missing_axes,
        "tier2_all_passed": (not any_exceed) if dry_eval else None,
        "metrics": dry_eval,
    }


def run_calibrate_action(
    *,
    action: str,
    targets: list[dict[str, Any]],
    observed: dict[str, float] | None = None,
    history: list[dict[str, Any]] | None = None,
    param_to_metric: dict[str, str] | None = None,
    locked_params: list[str] | None = None,
    param_bounds: dict[str, list[float]] | None = None,
    max_log_step: float = 1.0,
    max_rounds: int = 3,
    engine: str = "pfc3d",
    require_tri_target: bool = False,
) -> dict[str, Any]:
    tool_name = "itasca_calibrate"
    try:
        parsed_targets = _parse_targets(targets)
        if action == "evaluate":
            if not observed:
                raise ValueError("observed metrics dict is required for action='evaluate'")
            res = evaluate_multi_targets(observed, parsed_targets)
            tri_audit = validate_dry_tri_target_calibration(
                parsed_targets, observed, engine=engine, require_tri_target=require_tri_target
            )
            res["dry_tri_target_audit"] = tri_audit
            if require_tri_target and not tri_audit["ok"]:
                return build_v2(
                    tool_name,
                    ok=False,
                    state="FAILED",
                    data=res,
                    error={
                        "code": "dry_tri_target_incomplete",
                        "message": f"Dry tri-target joint calibration failed (missing_axes={tri_audit['missing_axes']}, tier2_all_passed={tri_audit['tier2_all_passed']}).",
                    },
                    next_actions=["Provide all 3 dry targets (strength, modulus, lateral/tensile) within Tier-2 bounds"],
                )
            return build_v2(
                tool_name,
                ok=True,
                state="SUCCEEDED",
                data=res,
                next_actions=["Accept parameters"] if res["passed"] else ["Call action='propose' with locked_params"],
            )
        if action == "propose":
            if not history or not param_to_metric:
                raise ValueError("history and param_to_metric are required for action='propose'")
            bounds = (
                {k: (float(v[0]), float(v[1])) for k, v in param_bounds.items()}
                if param_bounds
                else None
            )
            res = propose_constrained_update(
                history,
                parsed_targets,
                param_to_metric=param_to_metric,
                locked_params=locked_params,
                param_bounds=bounds,
                max_log_step=max_log_step,
                max_rounds=max_rounds,
            )
            act = res["action"]
            next_acts = (
                ["Accept calibrated parameters and record scaling_disclosure"]
                if act == "ACCEPT"
                else (
                    ["Stop recalibrating and escalate to human/sim-verifier premise audit"]
                    if act == "FUSE_ESCALATE"
                    else ["Run next trial with returned next_params (locked_params held strictly invariant)"]
                )
            )
            last_obs = history[-1].get("observed") if history and isinstance(history[-1], dict) else None
            res["dry_tri_target_audit"] = validate_dry_tri_target_calibration(
                parsed_targets, last_obs if isinstance(last_obs, dict) else None, engine=engine, require_tri_target=require_tri_target
            )
            return build_v2(tool_name, ok=True, state="SUCCEEDED", data=res, next_actions=next_acts)
        raise ValueError(f"Unsupported action '{action}'")
    except Exception as exc:
        return build_v2(
            tool_name,
            ok=False,
            state="FAILED",
            error={"code": "calibration_error", "message": str(exc)},
            next_actions=["Check targets/history/param_to_metric inputs and retry"],
        )


def register(mcp: FastMCP) -> None:
    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=False,
        )
    )
    def itasca_calibrate(
        action: Literal["evaluate", "propose"] = Field(
            ...,
            description="Operation: 'evaluate' macro targets (splitting calibration vs holdout) or 'propose' next constrained parameters with Grade-A lock.",
        ),
        targets: list[dict[str, Any]] = Field(
            ...,
            description="List of MetricTarget dicts: {name, target, unit, weight, tolerance, stage, split ('calibration'|'holdout')}.",
        ),
        observed: dict[str, float] | None = Field(
            None,
            description="action=evaluate: map of observed macro metric names to float values.",
        ),
        history: list[dict[str, Any]] | None = Field(
            None,
            description="action=propose: ordered list of prior trials, each {'params': {k: float}, 'observed': {metric: float}}.",
        ),
        param_to_metric: dict[str, str] | None = Field(
            None,
            description="action=propose: mapping from free parameter name to its primary calibration metric name.",
        ),
        locked_params: list[str] | None = Field(
            None,
            description="action=propose: Grade-A parameter names held strictly invariant (delta == 0.0) across calibration passes.",
        ),
        param_bounds: dict[str, list[float]] | None = Field(
            None,
            description="action=propose: optional [min, max] bounds per free parameter.",
        ),
        max_log_step: float = Field(
            1.0,
            description="action=propose: maximum per-pass natural-log step clamp (default 1.0).",
        ),
        max_rounds: int = Field(
            3,
            description="action=propose: hard 3-round fuse limit before returning action='FUSE_ESCALATE'.",
        ),
    ) -> dict[str, Any]:
        """Run deterministic multi-target calibration evaluation or Grade-A locked parameter proposal (pure math, zero side effects)."""
        return run_calibrate_action(
            action=action,
            targets=targets,
            observed=observed,
            history=history,
            param_to_metric=param_to_metric,
            locked_params=locked_params,
            param_bounds=param_bounds,
            max_log_step=max_log_step,
            max_rounds=max_rounds,
        )
