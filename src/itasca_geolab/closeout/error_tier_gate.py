"""M7 4-tier error threshold and >2x formula-forensic redline mechanical gate."""
from __future__ import annotations

import json
import re
from typing import Any

from .assertions import ERROR_TIER_THRESHOLDS


def check_error_tiers_and_2x_redline(
    summary_data: dict[str, Any],
    *,
    product: str = "",
    auditor_doc: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Mechanically enforce 4-tier error thresholds and the >2x formula-forensic redline.

    Any Tier-2 dry benchmark breach (FLAC >3% / PFC >5%), Tier-3 extrapolation hard-max breach (>15%),
    or >2x discrepancy vs paper target (ratio >= 2.0 or abs(err_pct) >= 100%) MUST be backed by a
    certified PASS_WITH_PAPER_DISCREPANCY (disc_confirmed=True + numeric_counterproof naming the metric);
    otherwise this gate returns vetoed=True.
    """
    if not isinstance(summary_data, dict) or not summary_data:
        return {"checked": False, "vetoed": False, "violations": [], "certified_outliers": []}

    prod_low = (product or str(summary_data.get("product") or summary_data.get("engine") or "")).lower()
    dry_limit = (
        ERROR_TIER_THRESHOLDS["tier2_dry_benchmark_flac_pct"]
        if "flac" in prod_low and "pfc" not in prod_low
        else ERROR_TIER_THRESHOLDS["tier2_dry_benchmark_pfc_pct"]
    )
    tier3_hard = ERROR_TIER_THRESHOLDS["tier3_extrapolation_hard_max_pct"]

    dry_keys = {"dry_ucs_err_pct", "dry_e_err_pct", "dry_err_vs_exp_pct", "dry_err_vs_sim_pct"}
    tier3_keys = {
        "max_ucs_rel_err_pct", "max_e_rel_err_pct", "max_wet_ucs_abs_err_pct",
        "max_wet_rel_err_pct", "max_bts_rel_err_pct", "max_rel_err_pct",
    }

    raw_breaches: list[dict[str, Any]] = []

    def _to_float(val: Any) -> float | None:
        if isinstance(val, bool) or val is None:
            return None
        try:
            f = float(val)
            return f if f == f else None
        except (TypeError, ValueError):
            return None

    def _scan(node: Any, prefix: str = "") -> None:
        if isinstance(node, dict):
            # Pairwise >2x check: key vs target_<key> / paper_<key>
            for k, v in node.items():
                if not isinstance(k, str):
                    continue
                kl = k.lower()
                fv = _to_float(v)
                full_k = f"{prefix}.{k}" if prefix else k
                if fv is not None:
                    if kl in dry_keys and abs(fv) > dry_limit:
                        raw_breaches.append({
                            "kind": "tier2_dry_benchmark",
                            "metric": full_k,
                            "value": fv,
                            "limit": dry_limit,
                            "detail": f"{full_k}={fv:.2f}% exceeds Tier-2 dry limit {dry_limit:.1f}%",
                        })
                    elif kl in tier3_keys and abs(fv) > tier3_hard:
                        raw_breaches.append({
                            "kind": "tier3_hard_redline",
                            "metric": full_k,
                            "value": fv,
                            "limit": tier3_hard,
                            "detail": f"{full_k}={fv:.2f}% exceeds Tier-3 hard redline {tier3_hard:.1f}%",
                        })
                    elif kl.endswith("_err_pct") and abs(fv) >= 100.0:
                        raw_breaches.append({
                            "kind": "redline_2x",
                            "metric": full_k,
                            "value": fv,
                            "limit": 100.0,
                            "detail": f"{full_k}={fv:.2f}% (>=2x discrepancy requires formula forensic counterproof)",
                        })
                    elif (kl.endswith("_ratio_vs_paper") or kl.endswith("_vs_paper_ratio") or kl == "ratio_vs_paper") and (fv >= 2.0 or (0.0 < fv <= 0.5)):
                        raw_breaches.append({
                            "kind": "redline_2x",
                            "metric": full_k,
                            "value": fv,
                            "limit": 2.0,
                            "detail": f"{full_k}={fv:.2f}x (>=2x discrepancy requires formula forensic counterproof)",
                        })
                    # Explicit target_<k> / paper_<k> pair check
                    for ref_pfx in ("target_", "paper_"):
                        ref_key = f"{ref_pfx}{k}"
                        if ref_key in node:
                            rv = _to_float(node[ref_key])
                            if rv is not None and abs(rv) > 1e-9 and abs(fv) > 1e-9:
                                ratio = max(abs(fv / rv), abs(rv / fv))
                                if ratio >= 2.0:
                                    raw_breaches.append({
                                        "kind": "redline_2x",
                                        "metric": full_k,
                                        "value": fv,
                                        "target": rv,
                                        "ratio": round(ratio, 3),
                                        "detail": f"{full_k}={fv} vs {ref_key}={rv} ({ratio:.2f}x >= 2.0x)",
                                    })
                elif isinstance(v, (dict, list)):
                    _scan(v, full_k)
        elif isinstance(node, list):
            for idx, item in enumerate(node[:50]):
                if isinstance(item, (dict, list)):
                    _scan(item, f"{prefix}[{idx}]")

    _scan(summary_data)
    if not raw_breaches:
        return {"checked": True, "vetoed": False, "violations": [], "certified_outliers": []}

    # Check if auditor_doc certifies PASS_WITH_PAPER_DISCREPANCY with numeric_counterproof
    disc_certified = False
    proof_blob = ""
    if isinstance(auditor_doc, dict):
        v_state = str(auditor_doc.get("verdict") or "").strip().upper()
        disc_ok = auditor_doc.get("disc_confirmed") is True
        ev_map = auditor_doc.get("discrepancy_evidence") if isinstance(auditor_doc.get("discrepancy_evidence"), dict) else {}
        nc = auditor_doc.get("numeric_counterproof") if auditor_doc.get("numeric_counterproof") is not None else ev_map.get("numeric_counterproof")
        if v_state == "PASS_WITH_PAPER_DISCREPANCY" and disc_ok and nc:
            disc_certified = True
            proof_blob = json.dumps(nc, ensure_ascii=False).lower()

    violations: list[dict[str, Any]] = []
    certified_outliers: list[dict[str, Any]] = []
    for br in raw_breaches:
        metric_leaf = br["metric"].split(".")[-1].lower()
        metric_stem = re.sub(r"_(?:mpa|gpa|pct|err_pct|ratio_vs_paper|vs_paper_ratio)$", "", metric_leaf)
        if disc_certified and (metric_leaf in proof_blob or (len(metric_stem) >= 4 and metric_stem in proof_blob)):
            certified_outliers.append(br)
        else:
            violations.append(br)

    return {
        "checked": True,
        "vetoed": len(violations) > 0,
        "violations": violations,
        "certified_outliers": certified_outliers,
        "reasons": [f"error_tier_gate:{v['kind']}:{v['detail']}" for v in violations],
    }

