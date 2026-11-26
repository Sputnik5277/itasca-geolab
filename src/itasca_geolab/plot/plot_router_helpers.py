"""Helper extractors for plot_router (triage/figure_routing normalization and gradient inference)."""
from __future__ import annotations

from typing import Any


def extract_triage_items(pe: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(pe, dict):
        return []
    for key in ("figure_triage_table", "figure_reproduction_plan", "figure_routing"):
        sub = pe.get(key)
        if isinstance(sub, dict) and isinstance(sub.get("reproducible_figures"), list) and sub["reproducible_figures"]:
            return list(sub["reproducible_figures"])
        if isinstance(sub, list) and sub:
            normalized: list[dict[str, Any]] = []
            for item in sub:
                if not isinstance(item, dict):
                    continue
                st = str(item.get("status") or "").strip().lower()
                if st and st != "reproducible":
                    continue
                slots = item.get("bound_slots") if isinstance(item.get("bound_slots"), list) else []
                normalized.append({
                    "paper_fig_id": item.get("paper_fig_id") or item.get("paper_fig") or item.get("fig_id") or "",
                    "template_id": item.get("template_id") or (slots[0] if slots else "STD-01"),
                    "observable": item.get("observable") or item.get("description") or "",
                    "reason": item.get("reason") or "",
                })
            if normalized:
                return normalized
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
