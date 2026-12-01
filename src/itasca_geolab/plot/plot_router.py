"""M5 Dual-Track Plot Template Router (Reproduce vs. Original) with 2=B Style Lock & 3=B Overflow Split."""
from __future__ import annotations

import datetime
import re
from pathlib import Path
from typing import Any, Literal, Sequence

from ..core.io_guards import atomic_write_json, canonical_sha256
from ..core.paths import PARITY_BRICKS_ROOT
from .contracts import PlotRequest
from .plot_plan_executor import execute_plot_plan as execute_plot_plan, normalize_figure_item
from .plot_router_helpers import (
    ensure_core_mandatory_figures as _ensure_core_mandatory_figures,
    extract_triage_items as _extract_triage_items,
    infer_process_patterns_from_pe as _infer_process_patterns_from_pe,
)
from .slot_validator import validate_plot_request

FORBIDDEN_RAINBOW_CMAPS = frozenset({
    "jet",
    "rainbow",
    "hsv",
    "gist_rainbow",
    "nipy_spectral",
    "turbo",
})
CONTINUOUS_CMAP_REPLACEMENT: dict[str, str] = {
    "jet": "cividis",
    "rainbow": "viridis",
    "hsv": "cividis",
    "gist_rainbow": "viridis",
    "nipy_spectral": "cividis",
    "turbo": "viridis",
}
SEMANTIC_COLOR_ANCHORS: dict[str, str] = {
    "water_saturation": "#0072B2",
    "damage_failure": "#D55E00",
    "dry_baseline": "#2C241B",
    "cohesion_strength": "#009E73",
    "sensitivity_band": "#7B1FA2",
    "neutral_mid": "#56B4E9",
}

PROCESS_EXTENSION_RULES: dict[str, list[dict[str, Any]]] = {
    "continuous_gradient": [
        {
            "template_id": "TPL-01",
            "role": "extension_gradient_grid",
            "requires": ["field_slice"],
            "slot_kind": "A",
            "entities": ["field_slice"],
            "reason": "continuous_gradient requires multi-stage spatial field grid",
        },
        {
            "template_id": "TPL-02",
            "role": "extension_param_row",
            "requires": ["field_slice"],
            "slot_kind": "A",
            "entities": ["field_slice"],
            "overflow_split_at": 4,
            "reason": "continuous_gradient cross-level comparison across moisture/saturation states",
        },
    ],
    "multi_width": [
        {
            "template_id": "TPL-02",
            "role": "extension_width_row",
            "requires": ["plastic_zone_or_core"],
            "slot_kind": "A",
            "entities": ["plastic_zone_or_core"],
            "overflow_split_at": 4,
            "reason": "multi_width size-effect comparison across pillar widths",
        },
        {
            "template_id": "PUB-02",
            "role": "extension_profile_overlay",
            "requires": ["stress_profile"],
            "slot_kind": "C",
            "entities": ["axial_stress", "stress_profile"],
            "reason": "multi_width double-peak abutment stress profile comparison",
        },
    ],
    "interface_jump": [
        {
            "template_id": "TPL-03",
            "role": "extension_curve_plus_cloud",
            "requires": ["stress_strain", "failure_cloud"],
            "slot_kind": "C",
            "entities": ["axial_stress", "failure_cloud"],
            "reason": "interface_jump links macroscopic drop to wet-dry localization",
        },
    ],
    "cyclic_damage": [
        {
            "template_id": "PUB-01",
            "role": "extension_dualrow_matrix",
            "requires": ["displacement_cloud", "crack_cloud"],
            "slot_kind": "B",
            "entities": ["displacement_cloud", "crack_cloud"],
            "overflow_split_at": 4,
            "reason": "cyclic_damage dual-row displacement + tensile/shear crack evolution",
        },
    ],
}

ORIGINAL_EMPHASIS_RULES: dict[str, list[dict[str, Any]]] = {
    "wet_dry_front": [
        {"template_id": "TPL-01", "slot_kind": "A", "entities": ["field_slice"], "requires": ["field_slice"]},
        {"template_id": "TPL-02", "slot_kind": "A", "entities": ["field_slice"], "requires": ["field_slice"], "overflow_split_at": 4},
    ],
    "ae_precursor": [
        {"template_id": "TPL-05", "slot_kind": "C", "entities": ["ae_moment_tensor"], "requires": ["ae_moment_tensor"]},
        {"template_id": "MON-01-3D", "slot_kind": "B", "entities": ["ae_moment_tensor"], "requires": ["ae_moment_tensor"]},
    ],
    "energy_instability": [
        {"template_id": "TPL-06", "slot_kind": "C", "entities": ["mechanical_energy", "stress_strain"], "requires": ["mechanical_energy"]},
    ],
    "continuous_gradient": [
        {"template_id": "TPL-02", "slot_kind": "A", "entities": ["field_slice"], "requires": ["field_slice"], "overflow_split_at": 4},
        {"template_id": "PUB-01", "slot_kind": "B", "entities": ["displacement_cloud", "crack_cloud"], "requires": ["displacement_cloud", "crack_cloud"], "overflow_split_at": 4},
    ],
    "pillar_stability": [
        {"template_id": "PUB-02", "slot_kind": "C", "entities": ["axial_stress", "stress_profile"], "requires": ["stress_profile"]},
        {"template_id": "TPL-02", "slot_kind": "A", "entities": ["plastic_zone_or_core"], "requires": ["plastic_zone_or_core"], "overflow_split_at": 4},
    ],
    "failure_morphology": [
        {"template_id": "PUB-01", "slot_kind": "B", "entities": ["failure_cloud"], "requires": ["failure_cloud"], "overflow_split_at": 4},
        {"template_id": "TPL-03", "slot_kind": "C", "entities": ["axial_stress", "failure_cloud"], "requires": ["stress_strain", "failure_cloud"]},
    ],
}

CORE_MANDATORY_TEMPLATES: tuple[str, ...] = ("FLOW-01", "STD-01", "PAR-01")
OPTIONAL_TEMPLATE_CATALOG: dict[str, dict[str, Any]] = {
    "PUB-01": {"trigger": "multi_condition_failure_matrix", "slot_kind": "B"},
    "MON-01-3D": {"trigger": "ae_moment_tensor_3d", "slot_kind": "B"},
    "MON-01": {"trigger": "ae_moment_tensor_2d", "slot_kind": "C"},
    "MON-04": {"trigger": "crack_aperture_kde", "slot_kind": "C"},
    "TPL-05": {"trigger": "crack_tensile_shear_cleat", "slot_kind": "C"},
    "TPL-06": {"trigger": "mechanical_energy_budget", "slot_kind": "C"},
    "WAVE-M1": {"trigger": "fabric_rose_sff", "slot_kind": "C"},
}

def register_optional_template(template_id: str, meta: Mapping[str, Any]) -> None:
    """Register an extensible optional template into OPTIONAL_TEMPLATE_CATALOG."""
    OPTIONAL_TEMPLATE_CATALOG[str(template_id).strip().upper()] = dict(meta)

def _case_key(case_id: str) -> str:
    first = case_id.split("_")[0]
    if re.match(r"^[A-Za-z]\d+[A-Za-z]?$", first):
        return first.upper()
    return re.sub(r"[^A-Za-z0-9]+", "-", case_id).strip("-").upper()[:40] or "CASE"

def normalize_style_contract(
    requested_cmap: str | None = None,
    semantic_role: str | None = None,
) -> dict[str, Any]:
    """Decision 2=B: Replace forbidden rainbow cmaps, anchor semantic colors to Okabe-Ito, lock TNR+STIX."""
    cmap_low = (requested_cmap or "cividis").strip().lower()
    replaced = cmap_low in FORBIDDEN_RAINBOW_CMAPS
    eff_cmap = CONTINUOUS_CMAP_REPLACEMENT.get(cmap_low, cmap_low)
    return {
        "style_lock": "pub_tnr_stix_semantic_okabe_ito",
        "font_family": "Times New Roman + STIX",
        "isrm_sign": "compression_positive",
        "colormap": eff_cmap,
        "cmap_replaced": replaced,
        "original_cmap": cmap_low if replaced else None,
        "semantic_color_anchor": SEMANTIC_COLOR_ANCHORS.get(semantic_role or "", SEMANTIC_COLOR_ANCHORS["water_saturation"]),
    }


def _select_four_key_indices(n: int) -> list[int]:
    if n <= 4:
        return list(range(n))
    return sorted({0, max(1, round((n - 1) / 3)), min(n - 2, round(2 * (n - 1) / 3)), n - 1})[:4]


def _infer_slot_and_entities(template_id: str, observable: str) -> tuple[str, list[str]]:
    tid_up = template_id.strip().upper()
    if tid_up in ("PAR-01", "STD-01", "FLOW-01", "TPL-03", "TPL-05", "TPL-06", "PUB-02", "MON-01", "MON-04", "WAVE-M1"):
        return "C", ["axial_stress", observable[:40] or template_id]
    if tid_up in ("PUB-01", "MON-01-3D"):
        return "B", [observable[:40] or template_id]
    obs_low = observable.lower()
    if any(k in obs_low for k in ("stress", "ucs", "peak", "strain", "modulus", "energy", "ae", "crack", "flow")):
        return "C", ["axial_stress", observable[:40] or template_id]
    return "A", [observable[:40] or template_id]


def build_plot_plan(
    *,
    case_id: str,
    plot_mode: Literal["reproduce", "original"],
    paper_extraction: dict[str, Any] | None = None,
    handoff: dict[str, Any] | None = None,
    process_patterns: Sequence[str] = (),
    emphasis_tags: Sequence[str] = (),
    available_quantities: Sequence[str] | None = None,
    probe_manifest: dict[str, Any] | None = None,
    gradient_count: int = 4,
    gradient_labels: Sequence[str] = (),
    requested_cmaps: dict[str, str] | None = None,
    include_three_way_parity: bool = True,
) -> dict[str, Any]:
    """Build deterministic, slot-validated plot_plan.v1 for reproduce or original track."""
    if plot_mode not in ("reproduce", "original"):
        raise ValueError(f"Unsupported plot_mode={plot_mode!r}; expected 'reproduce' or 'original'")

    planned_quants: set[str] = set()
    planned_probe_entries: list[dict[str, Any]] = []
    if isinstance(handoff, dict):
        for pr in handoff.get("required_monitor_probes") or []:
            if isinstance(pr, dict):
                planned_probe_entries.append(pr)
                for q in pr.get("quantities") or []:
                    qs = str(q).strip()
                    if qs:
                        planned_quants.add(qs)

    strict_verified = (available_quantities is not None) or (probe_manifest is not None)
    avail: set[str] = set()
    probe_ids: list[str] = []
    if strict_verified:
        if available_quantities is not None:
            avail.update(str(q).strip() for q in available_quantities if str(q).strip())
        if isinstance(probe_manifest, dict):
            avail.update(str(q).strip() for q in (probe_manifest.get("available_quantities") or []) if str(q).strip())
            for pid in probe_manifest.get("probe_ids") or []:
                ps = str(pid).strip()
                if ps and ps not in probe_ids:
                    probe_ids.append(ps)
        for pr in planned_probe_entries:
            pid = str(pr.get("probe_id") or "").strip()
            pquants = [str(q).strip() for q in (pr.get("quantities") or []) if str(q).strip()]
            if pid and pquants and all(q in avail for q in pquants) and pid not in probe_ids:
                probe_ids.append(pid)
        quantity_source = "verified_monitor"
    elif planned_quants:
        avail = set(planned_quants)
        for pr in planned_probe_entries:
            pid = str(pr.get("probe_id") or "").strip()
            if pid and pid not in probe_ids:
                probe_ids.append(pid)
        quantity_source = "planned_handoff"
    else:
        quantity_source = "none"
    missing_quantities: set[str] = set()

    cmaps = dict(requested_cmaps or {})
    figures: list[dict[str, Any]] = []
    conflicts_resolved: list[str] = []

    def _append_with_overflow(base_item: dict[str, Any], split_at: int | None) -> None:
        if split_at and gradient_count > split_at:
            idx4 = _select_four_key_indices(gradient_count)
            labels_list = list(gradient_labels) if len(gradient_labels) == gradient_count else [f"L{i+1}" for i in range(gradient_count)]
            main_item = dict(base_item)
            main_item["tier"] = "main"
            main_item["layout"] = "1x4"
            main_item["selected_indices"] = idx4
            main_item["selected_labels"] = [labels_list[i] for i in idx4]
            app_item = dict(base_item)
            app_item["tier"] = "appendix"
            app_item["layout"] = "2xN"
            app_item["selected_indices"] = list(range(gradient_count))
            app_item["selected_labels"] = labels_list
            figures.extend([main_item, app_item])
            conflicts_resolved.append(
                f"{base_item['template_id']}: gradient_count={gradient_count} > {split_at} -> split into main(1x4) + appendix(2xN)"
            )
        else:
            item = dict(base_item)
            item.setdefault("tier", "main")
            figures.append(item)

    if not process_patterns and isinstance(paper_extraction, dict):
        inf_pats, inf_cnt, inf_lbls = _infer_process_patterns_from_pe(paper_extraction)
        if inf_pats:
            process_patterns = inf_pats
            if gradient_count <= 4 and inf_cnt > gradient_count:
                gradient_count = inf_cnt
            if not gradient_labels and inf_lbls:
                gradient_labels = inf_lbls

    if plot_mode == "reproduce":
        seen_l1: dict[tuple[str, str], dict[str, Any]] = {}
        for idx, tr in enumerate(_extract_triage_items(paper_extraction), 1):
            tid = str(tr.get("template_id") or "STD-01")
            fig_ref = str(tr.get("paper_fig_id") or tr.get("fig_id") or f"Fig.{idx}")
            obs = str(tr.get("observable") or "")
            slot_kind, ents = _infer_slot_and_entities(tid, obs)
            dedup_key = (fig_ref.strip().lower(), tid)
            if dedup_key in seen_l1:
                existing_item = seen_l1[dedup_key]
                merged_ids = existing_item.setdefault("merged_paper_fig_ids", [existing_item["paper_fig_id"]])
                if fig_ref not in merged_ids:
                    merged_ids.append(fig_ref)
                conflicts_resolved.append(
                    f"{tid}: deduplicated L1_paper_1to1 {fig_ref} into {existing_item['fig_id']}"
                )
                continue
            req_cmap = cmaps.get(fig_ref) or cmaps.get(tid) or ("jet" if "contour" in obs.lower() or "cloud" in obs.lower() or "cutaway" in obs.lower() else "cividis")
            sem = "water_saturation" if any(k in obs.lower() for k in ("water", "saturation", "seepage", "sr")) else "damage_failure"
            l1_item = {
                "fig_id": f"REPRO-L1-{len(seen_l1)+1:02d}",
                "layer": "L1_paper_1to1",
                "paper_fig_id": fig_ref,
                "template_id": tid,
                "slot_kind": slot_kind,
                "entities": ents,
                "observable": obs,
                "tier": "main",
                "rule_id": "REPRO_L1_DIRECT_TRIAGE",
                "reason": "1:1 layout alignment with paper triage entry + unified publication style",
                **normalize_style_contract(req_cmap, sem),
            }
            if isinstance(tr.get("paper_fig_spec"), dict):
                l1_item["paper_fig_spec"] = dict(tr["paper_fig_spec"])
            seen_l1[dedup_key] = l1_item
            figures.append(l1_item)

        seen_l2: set[tuple[str, str]] = set()
        for pat in process_patterns:
            for rule in PROCESS_EXTENSION_RULES.get(pat, []):
                req_q = [str(q) for q in (rule.get("requires") or [])]
                if not all(q in avail for q in req_q):
                    missing_quantities.update(q for q in req_q if q not in avail)
                    continue
                if True:
                    key = (rule["template_id"], rule["role"])
                    if key in seen_l2:
                        continue
                    seen_l2.add(key)
                    req_cmap = cmaps.get(rule["template_id"], "cividis")
                    base = {
                        "fig_id": f"REPRO-L2-{len(figures)+1:02d}",
                        "layer": "L2_process_extension",
                        "template_id": rule["template_id"],
                        "role": rule["role"],
                        "slot_kind": rule["slot_kind"],
                        "entities": list(rule["entities"]),
                        "rule_id": f"REPRO_L2_{pat.upper()}",
                        "reason": rule["reason"],
                        **normalize_style_contract(req_cmap, "water_saturation"),
                    }
                    _append_with_overflow(base, rule.get("overflow_split_at"))

    elif plot_mode == "original":
        added_tpls: set[str] = set()
        for tag in emphasis_tags:
            for rule in ORIGINAL_EMPHASIS_RULES.get(tag, []):
                tid = rule["template_id"]
                if tid in added_tpls:
                    continue
                req_q = [str(q) for q in (rule.get("requires") or [])]
                if req_q and not all(q in avail for q in req_q):
                    missing_quantities.update(q for q in req_q if q not in avail)
                    continue
                added_tpls.add(tid)
                req_cmap = cmaps.get(tid, "cividis")
                base = {
                    "fig_id": f"ORIG-{len(figures)+1:02d}",
                    "layer": "ORIGINAL_EMPHASIS",
                    "template_id": tid,
                    "slot_kind": rule["slot_kind"],
                    "entities": list(rule["entities"]),
                    "rule_id": f"ORIG_{tag.upper()}",
                    "reason": f"Selected for original thesis emphasis={tag} over available quantities={sorted(avail)}",
                    **normalize_style_contract(req_cmap, "damage_failure" if "damage" in tag or "failure" in tag else "water_saturation"),
                }
                _append_with_overflow(base, rule.get("overflow_split_at"))

    if include_three_way_parity:
        figures.append({
            "fig_id": "M7-PAR01-3WAY",
            "layer": "M7_THREE_WAY_PARITY",
            "template_id": "PAR-01",
            "slot_kind": "C",
            "entities": ["axial_stress", "theory_tab_overlay"],
            "tier": "main",
            "rule_id": "M7_THREE_WAY_NORMALIZED_PARITY",
            "reason": "Cross-compare M2 theory .tab x simulation x experimental ground truth on aligned grid",
            **normalize_style_contract("cividis", "damage_failure"),
        })

    if not (strict_verified and not avail and not figures):
        _ensure_core_mandatory_figures(figures, normalize_style_contract)
    # Enforce slot_validator + style contract across every item
    sv_errors: list[str] = []
    if plot_mode == "reproduce" and paper_extraction is not None and not any(f.get("layer") == "L1_paper_1to1" for f in figures):
        sv_errors.append("reproduce mode produced 0 L1_paper_1to1 figures (check figure_triage_table/figure_routing)")
    for item in figures:
        normalize_figure_item(item)
        req = PlotRequest(
            slot_kind=item["slot_kind"],
            entities=item["entities"],
            isrm_sign=item["isrm_sign"],
            dpi=220,
        )
        sv = validate_plot_request(req)
        if not sv["ok"]:
            sv_errors.extend(f"{item['fig_id']}: {e}" for e in sv["errors"])
        if item["colormap"] in FORBIDDEN_RAINBOW_CMAPS:
            sv_errors.append(f"{item['fig_id']}: forbidden rainbow colormap {item['colormap']!r}")
        if item["font_family"] != "Times New Roman + STIX":
            sv_errors.append(f"{item['fig_id']}: font_family must be Times New Roman + STIX")

    plan = {
        "schema_version": "plot_plan.v1",
        "case_id": case_id,
        "plot_mode": plot_mode,
        "process_patterns": list(process_patterns),
        "emphasis_tags": list(emphasis_tags),
        "available_quantities": sorted(avail),
        "planned_quantities": sorted(planned_quants),
        "missing_quantities": sorted(missing_quantities),
        "quantity_source": quantity_source,
        "probe_ids_consumed": probe_ids,
        "gradient_count": gradient_count,
        "layout_conflicts_resolved": conflicts_resolved,
        "style_locked_pct": 100.0 if not sv_errors else 0.0,
        "slot_validator_ok": len(sv_errors) == 0,
        "validation_errors": sv_errors,
        "template_tiers": {
            "core_mandatory": list(CORE_MANDATORY_TEMPLATES),
            "optional_library": sorted(OPTIONAL_TEMPLATE_CATALOG),
        },
        "figures": figures,
    }
    plan["content_sha256"] = canonical_sha256(plan)
    return plan


def write_plot_plan(plan: dict[str, Any], case_dir: str | Path) -> Path:
    """Persist outputs/plot_plan.json inside case_dir."""
    out_p = Path(case_dir) / "outputs" / "plot_plan.json"
    atomic_write_json(out_p, plan, idempotent=True, guard_live=False)
    return out_p


def export_plot_routing_rule_asset(
    plan: dict[str, Any],
    *,
    parity_bricks_root: str | Path | None = None,
    fts_db_path: str | Path | None = None,
    write_back: bool = False,
) -> dict[str, Any]:
    """Distill reusable scenario -> template routing rule card to parity-bricks/plot_routing_rules/."""
    ckey = _case_key(str(plan["case_id"]))
    rule_id = f"PRULE-{ckey}"
    if not write_back:
        return {"ok": False, "rule_id": rule_id, "skipped": "write_back_disabled"}
    cid_str = str(plan.get("case_id") or "")
    if re.match(r"^(?:CMP|SMOKE)[_-]", cid_str, re.IGNORECASE):
        return {"ok": False, "rule_id": rule_id, "skipped": "comparison_or_smoke_case_blocked"}
    if plan.get("slot_validator_ok") is not True:
        return {"ok": False, "rule_id": rule_id, "skipped": "invalid_plot_plan_blocked"}
    pb_root = Path(parity_bricks_root) if parity_bricks_root is not None else PARITY_BRICKS_ROOT
    rule_path = pb_root / "plot_routing_rules" / f"{rule_id}.json"
    doc = {
        "schema_version": "plot_routing_rule.v1",
        "kind": "plot_routing_rule",
        "rule_id": rule_id,
        "id": rule_id,
        "case_id": plan["case_id"],
        "title": f"{rule_id} [{plan['plot_mode']}] {','.join(plan.get('process_patterns') or plan.get('emphasis_tags') or ['default'])}",
        "plot_mode": plan["plot_mode"],
        "process_patterns": plan.get("process_patterns") or [],
        "emphasis_tags": plan.get("emphasis_tags") or [],
        "available_quantities": plan.get("available_quantities") or [],
        "selected_templates": sorted({f["template_id"] for f in plan.get("figures") or []}),
        "layout_conflicts_resolved": plan.get("layout_conflicts_resolved") or [],
        "style_locked_pct": plan.get("style_locked_pct", 100.0),
        "distilled_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }
    doc["content_sha256"] = canonical_sha256(doc)
    sha, changed = atomic_write_json(rule_path, doc, idempotent=True, guard_live=True)
    fts_synced = False
    fts_error: str | None = None
    if sha is not None:
        try:
            from ..bricks.fts_adapter import upsert_plot_rule_to_fts
            upsert_plot_rule_to_fts(rule_path, db_path=fts_db_path)
            fts_synced = True
        except Exception as exc:
            fts_error = f"{type(exc).__name__}: {exc}"
    return {
        "ok": sha is not None,
        "rule_id": rule_id,
        "rule_path": str(rule_path),
        "sha256": sha,
        "changed": changed,
        "fts_synced": fts_synced,
        "fts_error": fts_error,
    }


from .native_cutaway_preset import build_flac3d_cutaway_parity_recipe  # noqa: E402,F401
