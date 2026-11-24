"""MCP tool facade for deterministic multi-target calibration with Grade-A parameter lock."""
from __future__ import annotations

from typing import Any, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from ..envelope_v2 import build_v2
from .calibrate_3pass import MetricTarget, evaluate_multi_targets, propose_constrained_update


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
) -> dict[str, Any]:
    tool_name = "itasca_calibrate"
    try:
        parsed_targets = _parse_targets(targets)
        if action == "evaluate":
            if not observed:
                raise ValueError("observed metrics dict is required for action='evaluate'")
            res = evaluate_multi_targets(observed, parsed_targets)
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
