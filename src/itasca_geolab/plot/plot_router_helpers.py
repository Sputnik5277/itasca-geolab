"""Helper extractors for plot_router (triage/figure_routing/L1_paper_1to1 normalization and gradient inference)."""
from __future__ import annotations

from typing import Any

_SKIP_STATUSES = frozenset({"skip", "skipped", "excluded", "non_reproducible", "not_reproducible", "omit", "omitted"})


def _normalize_triage_list(items: list[Any], *, default_layer: str = "L1_paper_1to1") -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        st = str(item.get("status") or "").strip().lower()
        if st and (st in _SKIP_STATUSES or (st != "reproducible" and st not in ("l1_paper_1to1", "must_reproduce", "required", "planned"))):
            continue
        slots = item.get("bound_slots") if isinstance(item.get("bound_slots"), list) else []
        normalized.append({
            "paper_fig_id": item.get("paper_fig_id") or item.get("paper_fig") or item.get("fig_id") or item.get("figure_id") or "",
            "template_id": item.get("template_id") or (slots[0] if slots else "STD-01"),
            "observable": item.get("observable") or item.get("description") or item.get("title") or "",
            "reason": item.get("reason") or "",
            "layer": str(item.get("layer") or default_layer),
            **({"paper_fig_spec": dict(item["paper_fig_spec"])} if isinstance(item.get("paper_fig_spec"), dict) else {}),
        })
    return normalized


def extract_triage_items(pe: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(pe, dict):
        return []
    for key in ("L1_paper_1to1", "l1_paper_1to1", "figure_triage_table", "figure_reproduction_plan", "figure_routing"):
        sub = pe.get(key)
        if isinstance(sub, dict):
            for sub_key in ("L1_paper_1to1", "l1_paper_1to1", "reproducible_figures", "figures"):
                cand = sub.get(sub_key)
                if isinstance(cand, list) and cand:
                    if sub_key == "reproducible_figures":
                        return list(cand)
                    norm = _normalize_triage_list(cand)
                    if norm:
                        return norm
        if isinstance(sub, list) and sub:
            norm = _normalize_triage_list(sub)
            if norm:
                return norm
    return []


def infer_process_patterns_from_pe(pe: dict[str, Any] | None) -> tuple[tuple[str, ...], int, list[str]]:
    if not isinstance(pe, dict):
        return (), 0, []
    cm = pe.get("condition_matrix")
    labels: list[str] = []
    has_imb = False
    if isinstance(cm, dict):
        for k, v in cm.items():
            kl = str(k).lower()
            if "imbibition" in kl or "wet" in kl:
                has_imb = True
            if isinstance(v, list):
                labels.extend(str(x) for x in v)
            elif isinstance(v, dict):
                if isinstance(v.get("levels"), list):
                    labels.extend(str(x) for x in v["levels"])
                elif isinstance(v.get("conditions"), list):
                    labels.extend(str(x) for x in v["conditions"])
                else:
                    labels.append(str(k))
            elif v is not None:
                labels.append(str(k))
    elif isinstance(cm, list):
        for item in cm:
            lbl = str(item.get("condition_id") or item.get("name") or item.get("label") or item) if isinstance(item, dict) else str(item)
            if "imbibition" in lbl.lower():
                has_imb = True
            labels.append(lbl)
    if len(labels) >= 3:
        pats = ["continuous_gradient"]
        if has_imb:
            pats.append("interface_jump")
        return tuple(pats), len(labels), labels
    return (), 0, []
_CORE_MANDATORY_SPECS: tuple[dict[str, Any], ...] = (
    {
        "fig_id": "CORE-FLOW-01",
        "template_id": "FLOW-01",
        "slot_kind": "C",
        "entities": ["workflow_architecture", "coupling_loop"],
        "rule_id": "CORE_MANDATORY_AUTO_INJECT",
        "reason": "Mandatory Plot 1: full-chain coupling architecture & blind verification summary",
        "semantic": "water_saturation",
    },
    {
        "fig_id": "CORE-STD-01",
        "template_id": "STD-01",
        "slot_kind": "C",
        "entities": ["displacement_cloud", "force_chain_fabric", "crack_cloud", "axial_stress"],
        "rule_id": "CORE_MANDATORY_AUTO_INJECT",
        "reason": "Mandatory Plot 2: STD-01 3C+2curve coaxial verification dashboard",
        "semantic": "damage_failure",
    },
    {
        "fig_id": "CORE-PAR-01",
        "template_id": "PAR-01",
        "slot_kind": "C",
        "entities": ["axial_stress", "paper_parity"],
        "rule_id": "CORE_MANDATORY_AUTO_INJECT",
        "reason": "Mandatory Plot 3: PAR-01 dynamic multi-row paper parity dashboard",
        "semantic": "damage_failure",
    },
)


def ensure_core_mandatory_figures(figures: list[dict[str, Any]], style_fn: Any) -> list[dict[str, Any]]:
    """Auto-inject missing CORE_MANDATORY (FLOW-01, STD-01, PAR-01) specs into planned figures."""
    present = {str(f.get("template_id") or "").strip().upper() for f in figures}
    injected: list[dict[str, Any]] = []
    for spec in _CORE_MANDATORY_SPECS:
        tid = spec["template_id"]
        if tid in present:
            continue
        injected.append({
            "fig_id": spec["fig_id"],
            "layer": "CORE_MANDATORY",
            "template_id": tid,
            "slot_kind": spec["slot_kind"],
            "entities": list(spec["entities"]),
            "tier": "main",
            "rule_id": spec["rule_id"],
            "reason": spec["reason"],
            **style_fn("cividis", spec["semantic"]),
        })
    if injected:
        figures[:0] = injected
    return figures
