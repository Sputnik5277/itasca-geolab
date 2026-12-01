"""True 1:1 Paper Figure Structure & Curve-Count Contract (paper_fig_spec.v1, <=180L)."""
from __future__ import annotations

from typing import Any, Mapping, Sequence


def validate_paper_fig_spec(
    spec: Mapping[str, Any] | None,
    delivered: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Validate that a rendered 1:1 paper figure matches expected curve count, subplots, and series contract."""
    if not spec:
        return {"ok": True, "checked": False, "paper_fig_id": "", "violations": []}

    pfig = str(spec.get("paper_fig_id") or spec.get("figure_id") or "")
    deliv = dict(delivered or {})
    violations: list[str] = []

    exp_curves = spec.get("expected_curve_count")
    if exp_curves is not None:
        got_curves = int(deliv.get("curve_count") or 0)
        if got_curves < int(exp_curves):
            violations.append(
                f"{pfig}: curve_count_mismatch (expected>={int(exp_curves)}, got={got_curves}; single-curve proxy forbidden)"
            )

    exp_subs = spec.get("expected_subplots")
    if exp_subs is not None:
        got_subs = int(deliv.get("subplot_count") or 0)
        if got_subs < int(exp_subs):
            violations.append(
                f"{pfig}: subplot_count_mismatch (expected>={int(exp_subs)}, got={got_subs})"
            )

    req_labels: Sequence[str] = spec.get("required_series_labels") or ()
    got_labels = {str(x).strip().lower() for x in (deliv.get("series_labels") or ())}
    for lbl in req_labels:
        if str(lbl).strip().lower() not in got_labels:
            violations.append(f"{pfig}: missing_required_series:{lbl}")

    if spec.get("require_3d_rose") and deliv.get("used_2d_polar_proxy"):
        violations.append(f"{pfig}: 2d_polar_proxy_forbidden_for_3d_contact_rose")

    if spec.get("forbid_generic_single_k") and deliv.get("single_k_only"):
        violations.append(f"{pfig}: generic_single_k_curve_forbidden_for_multik_family")

    return {
        "ok": len(violations) == 0,
        "checked": True,
        "schema_version": "paper_fig_spec.v1",
        "paper_fig_id": pfig,
        "violations": violations,
        "delivered": deliv,
    }


def extract_plan_paper_fig_specs(plot_plan: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Collect paper_fig_spec dicts indexed by figure_id and paper_fig_id from plot_plan.v1."""
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(plot_plan, Mapping):
        return out
    top_specs = plot_plan.get("paper_fig_specs")
    if isinstance(top_specs, Mapping):
        for k, v in top_specs.items():
            if isinstance(v, Mapping):
                out[str(k)] = dict(v)
    for fig in plot_plan.get("figures") or []:
        if not isinstance(fig, Mapping):
            continue
        pfs = fig.get("paper_fig_spec")
        if isinstance(pfs, Mapping):
            d = dict(pfs)
            if not d.get("paper_fig_id") and fig.get("paper_fig_id"):
                d["paper_fig_id"] = fig["paper_fig_id"]
            for key in (fig.get("figure_id"), fig.get("fig_id"), fig.get("paper_fig_id")):
                if key:
                    out[str(key)] = d
    return out
