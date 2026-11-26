"""FTS5 sync adapter for Theory-Simulation Parity Bricks + Pipe-3 cases_feedback (zero DDL changes to fts_store.py)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..config import OWN_LIBRARY_ROOT
from ..knowledge.fts_store import bulk_upsert, upsert_entry
from .engine import BrickRepository, _cjk_bigram_tokens, build_fts_entries

DEFAULT_PARITY_BRICKS_ROOT = OWN_LIBRARY_ROOT / "parity-bricks"


def format_case_feedback_fts_entry(fp: Path, doc: dict[str, Any]) -> dict[str, Any]:
    """Convert a Pipe-3 CFC-*.json case feedback card into an fts_store-compatible row."""
    card_id = fp.stem
    case_id = str(doc.get("case_id") or card_id)
    title = str(doc.get("title") or case_id)
    coupling = str(doc.get("coupling_mode") or "unknown")
    scripts = " ".join(str(x) for x in (doc.get("known_good_scripts") or []))
    mon_mods = " ".join(str(x) for x in (doc.get("monitor_modules_used") or []))
    plot_mods = " ".join(str(x) for x in (doc.get("plot_modules_used") or []))
    metrics = " ".join(f"{k}={v}" for k, v in (doc.get("key_metrics") or {}).items())
    raw_text = " ".join([card_id, case_id, title, coupling, scripts, mon_mods, plot_mods, metrics])
    sw = str(doc.get("software") or "").strip().lower()
    if not sw:
        cm_low = coupling.lower()
        if "flac3d" in cm_low and "pfc3d" not in cm_low:
            sw = "flac3d"
        elif "3dec" in cm_low:
            sw = "3dec"
        elif "udec" in cm_low:
            sw = "udec"
        else:
            sw = "pfc3d"
    row = dict(doc)
    row.update({
        "id": card_id,
        "title": title,
        "software": sw,
        "version": "9.0",
        "collection": "parity_bricks",
        "kind": "case_feedback",
        "evidence_status": "verified",
        "path": str(fp),
        "search_text": raw_text[:24000],
    })
    return row


def collect_parity_brick_entries(parity_bricks_root: Path | None = None) -> list[dict[str, Any]]:
    """Build fts_store.bulk_upsert()-compatible entry dicts for all parity bricks and Pipe-3 case feedback cards."""
    root = Path(parity_bricks_root) if parity_bricks_root else DEFAULT_PARITY_BRICKS_ROOT
    if not root.exists():
        return []
    repo = BrickRepository(root)
    formatted: list[dict[str, Any]] = []
    for e in build_fts_entries(repo):
        row = dict(e["payload"])
        row.update({
            "id": e["id"],
            "title": e["title"],
            "software": e["software"],
            "version": e["version"],
            "collection": e["collection"],
            "kind": e["kind"],
            "evidence_status": e["evidence_status"],
            "path": e["path"],
            "search_text": e["search_text"],
        })
        formatted.append(row)

    fb_dir = root / "cases_feedback"
    if fb_dir.is_dir():
        for fp in sorted(fb_dir.glob("CFC-*.json")):
            try:
                doc = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
                if isinstance(doc, dict):
                    formatted.append(format_case_feedback_fts_entry(fp, doc))
            except Exception:
                continue
    from ..plot.paper_archetypes import ARCHETYPE_CATALOG
    from ..plot.flow_archetypes import FLOW_ARCHETYPE_CATALOG
    merged_archetypes = {**ARCHETYPE_CATALOG, **FLOW_ARCHETYPE_CATALOG}
    for tid, meta in sorted(merged_archetypes.items()):
        raw = " ".join([tid, meta["title"], meta["layout"], meta["gui_atom"], meta["renderer"], " ".join(meta.get("tags", []))])
        row = dict(meta)
        row.update({
            "id": tid,
            "title": meta["title"],
            "software": "pfc3d",
            "version": "9.0",
            "collection": "figure_templates",
            "kind": "paper_archetype",
            "evidence_status": "verified",
            "path": str(Path(__file__).resolve().parent.parent / "plot" / "paper_archetypes.py"),
            "search_text": raw[:24000],
        })
        formatted.append(row)
    pkg_root = Path(__file__).resolve().parent.parent
    code_capabilities = (
        {
            "id": "MON-01-3D",
            "title": "MON-01-3D MATLAB-parity 3D AE Solid-Sphere Bubble & 1x4 Evolution Renderer",
            "software": "pfc3d",
            "rel_path": "plot/ae_3d_bubble_plot.py",
            "tags": "MON-01-3D ae_3d_bubble_plot render_ae_3d_bubble_cylinder render_ae_3d_evolution_board 3D AE bubble sphere MATLAB M0 wetting front",
        },
        {
            "id": "CAP-PFC-HYGIENE",
            "title": "PFC3D 9.0 CRLF Hygiene, 40-Ball Full-Height Dilatancy Gauge & FLAC3D Smooth 3/4 Cutaway",
            "software": "pfc3d",
            "rel_path": "code/pfc_script_hygiene.py",
            "tags": "pfc_script_hygiene write_p3dat_crlf normalize_p3dat_crlf 40-ball surface dilatancy volumetric strain build_full_height_radial_gauge_fish build_flac3d_smooth_contour_cmd method average 3quarter",
        },
        {
            "id": "CAP-AE-R-MW",
            "title": "True-Physics Feignier-Young R-Mw Moment Tensor Source Mechanism Diagnostics (No Fake RA-AF)",
            "software": "pfc3d",
            "rel_path": "plot/ae_diagnostics_plot.py",
            "tags": "R-Mw Feignier-Young r_regime ae_diagnostics_plot ae_statistics moment_tensor_ae Hanks-Kanamori Mw no fake ms/V",
        },
        {
            "id": "CAP-THEORY-ORACLE",
            "title": "Top-5 Analytical Theory Oracles & PFC9 .tab Exporter (Newman/XRD/Ding/Hondros/Fang)",
            "software": "pfc3d",
            "rel_path": "bricks/theory_oracle.py",
            "tags": "theory_oracle export_oracle_pfc9_tab newman_2d_3d_diffusion xrd_4x4_cohesion_mean ding2026_imbibition_props hondros_brazilian_bts fang2026_triaxial_damage",
        },
        {
            "id": "CAP-WAVE-M1-IN-MEMORY",
            "title": "Pre-Exit In-Memory Wave M1 Flush Snippet (Bypass PFC9 9.00.184 Console Bytepack .sav Bug)",
            "software": "pfc3d",
            "rel_path": "code/sav_extractor.py",
            "tags": "build_wave_m1_in_memory_flush_script sav_extractor console_fail_fast run_console_fail_fast bytepack Wave M1",
        },
    )
    for cap in code_capabilities:
        raw = " ".join([cap["id"], cap["title"], cap["rel_path"], cap["tags"]])
        formatted.append({
            "id": cap["id"],
            "title": cap["title"],
            "software": cap["software"],
            "version": "9.0",
            "collection": "code_capabilities",
            "kind": "code_capability",
            "evidence_status": "verified",
            "path": str(pkg_root / cap["rel_path"]),
            "search_text": raw[:24000],
        })
    fdir = root / "falsifications"
    if fdir.is_dir():
        for pf in sorted(fdir.glob("PF-*.json")):
            try:
                fdoc = json.loads(pf.read_text(encoding="utf-8", errors="replace"))
                if isinstance(fdoc, dict):
                    formatted.append(format_falsification_fts_entry(pf, fdoc))
            except Exception:
                continue
    edir = root / "errata"
    if edir.is_dir():
        for ef in sorted(edir.glob("ERRATA-*.json")):
            try:
                edoc = json.loads(ef.read_text(encoding="utf-8", errors="replace"))
                if isinstance(edoc, dict) and str(edoc.get("admission_stage") or "").upper() != "REJECTED":
                    formatted.append(format_errata_fts_entry(ef, edoc))
            except Exception:
                continue
    cdir = root / "contrast"
    if cdir.is_dir():
        for cf in sorted(cdir.glob("CONTRAST-*.json")):
            try:
                cdoc = json.loads(cf.read_text(encoding="utf-8", errors="replace"))
                if isinstance(cdoc, dict):
                    formatted.append(format_contrast_fts_entry(cf, cdoc))
            except Exception:
                continue
    tbdir = root / "theory_bundles"
    if tbdir.is_dir():
        for tf in sorted(tbdir.glob("TBUNDLE-*.json")):
            try:
                tdoc = json.loads(tf.read_text(encoding="utf-8", errors="replace"))
                if isinstance(tdoc, dict):
                    formatted.append(format_theory_bundle_fts_entry(tf, tdoc))
            except Exception:
                continue
    prdir = root / "plot_routing_rules"
    if prdir.is_dir():
        for pf in sorted(prdir.glob("PRULE-*.json")):
            try:
                pdoc = json.loads(pf.read_text(encoding="utf-8", errors="replace"))
                if isinstance(pdoc, dict):
                    formatted.append(format_plot_rule_fts_entry(pf, pdoc))
            except Exception:
                continue
    ssdir = root / "sim_slots"
    if ssdir.is_dir():
        for sf in sorted(ssdir.glob("*.json")):
            try:
                sdoc = json.loads(sf.read_text(encoding="utf-8", errors="replace"))
                if isinstance(sdoc, dict) and str(sdoc.get("tier") or "").upper() != "REJECTED":
                    formatted.append(format_sim_slot_fts_entry(sf, sdoc))
            except Exception:
                continue
    mpdir = root / "monitor_probes"
    if mpdir.is_dir():
        for mf in sorted(mpdir.glob("*.json")):
            try:
                mdoc = json.loads(mf.read_text(encoding="utf-8", errors="replace"))
                if isinstance(mdoc, dict) and str(mdoc.get("tier") or "").upper() != "REJECTED":
                    formatted.append(format_monitor_probe_fts_entry(mf, mdoc))
            except Exception:
                continue
    return formatted


def format_errata_fts_entry(card_path: Path, doc: dict[str, Any]) -> dict[str, Any]:
    eid = str(doc.get("errata_id") or doc.get("id") or card_path.stem)
    title = str(doc.get("title") or eid)[:180]
    raw = " | ".join([
        eid,
        str(doc.get("paper_id") or ""),
        f"DOI:{doc.get('doi')}" if doc.get("doi") else "",
        str(doc.get("case_id") or ""),
        str(doc.get("location") or ""),
        f"FORBIDDEN_NOMINAL:{doc.get('forbidden_nominal_formula') or ''}",
        f"CORRECTED:{doc.get('corrected_formula') or ''}",
        f"REASON:{doc.get('physical_reason') or ''}",
        str(doc.get("bilingual_keywords") or ""),
    ])
    row = dict(doc)
    row.update({
        "id": eid,
        "title": title,
        "software": str(doc.get("software") or "pfc3d").lower(),
        "version": "9.0",
        "collection": "parity_bricks_errata",
        "kind": "literature_errata",
        "evidence_status": "standoff_errata_verified",
        "path": str(card_path),
        "search_text": raw[:24000],
    })
    return row


def format_contrast_fts_entry(card_path: Path, doc: dict[str, Any]) -> dict[str, Any]:
    cid = str(doc.get("contrast_id") or doc.get("id") or card_path.stem)
    title = str(doc.get("title") or cid)[:180]
    raw = " | ".join([
        cid,
        str(doc.get("case_id") or ""),
        str(doc.get("silver_ref") or ""),
        f"REMOVED_CMDS:{doc.get('removed_cmds') or []}",
        f"ADDED_CMDS:{doc.get('added_cmds') or []}",
        f"SYMPTOMS:{doc.get('forensic_symptoms') or []}",
        json.dumps(doc.get("trials") or [], ensure_ascii=False)[:4000],
    ])
    row = dict(doc)
    row.update({
        "id": cid,
        "title": title,
        "software": str(doc.get("software") or "pfc3d").lower(),
        "version": "9.0",
        "collection": "parity_bricks_contrast",
        "kind": "contrastive_insight",
        "evidence_status": "runtime_evidence",
        "path": str(card_path),
        "search_text": raw[:24000],
    })
    return row


def upsert_errata_card_to_fts(card_path: str | Path, *, db_path: Path | None = None) -> int:
    fp = Path(card_path)
    if not fp.is_file():
        return 0
    doc = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
    if not isinstance(doc, dict) or str(doc.get("admission_stage") or "").upper() == "REJECTED":
        return 0
    upsert_entry(format_errata_fts_entry(fp, doc), db_path=db_path)
    return 1


def upsert_contrast_card_to_fts(card_path: str | Path, *, db_path: Path | None = None) -> int:
    fp = Path(card_path)
    if not fp.is_file():
        return 0
    doc = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
    if not isinstance(doc, dict):
        return 0
    upsert_entry(format_contrast_fts_entry(fp, doc), db_path=db_path)
    return 1

def format_falsification_fts_entry(card_path: Path, doc: dict[str, Any]) -> dict[str, Any]:
    fid = str(doc.get("falsification_id") or card_path.stem)
    title = f"{fid}: {str(doc.get('rejected_hypothesis') or '')[:90]}"
    raw = " ".join([
        fid,
        str(doc.get("ppc_id") or ""),
        str(doc.get("tb_id") or ""),
        str(doc.get("case_pid") or ""),
        str(doc.get("rejected_hypothesis") or ""),
        str(doc.get("counter_evidence") or ""),
        str(doc.get("resolution") or ""),
    ])
    return {
        "id": fid,
        "title": title,
        "software": str(doc.get("software") or "pfc3d"),
        "version": "9.0",
        "collection": "parity_bricks",
        "kind": "physics_falsification",
        "evidence_status": str(doc.get("evidence_status") or "runtime_falsified"),
        "path": str(card_path),
        "search_text": raw[:24000],
    }


def upsert_falsification_card_to_fts(
    card_path: str | Path,
    *,
    db_path: Path | None = None,
) -> int:
    fp = Path(card_path)
    if not fp.is_file():
        return 0
    doc = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
    if not isinstance(doc, dict):
        return 0
    upsert_entry(format_falsification_fts_entry(fp, doc), db_path=db_path)
    return 1


def upsert_case_feedback_card_to_fts(
    card_path: str | Path,
    *,
    db_path: Path | None = None,
) -> int:
    """Incrementally upsert a single CFC-*.json feedback card into knowledge_fts.sqlite3 (idempotent)."""
    fp = Path(card_path)
    if not fp.is_file():
        return 0
    doc = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
    if not isinstance(doc, dict):
        return 0
    upsert_entry(format_case_feedback_fts_entry(fp, doc), db_path=db_path)
    return 1


def sync_parity_bricks_to_fts(
    *,
    db_path: Path | None = None,
    parity_bricks_root: Path | None = None,
) -> int:
    """Incrementally upsert all parity bricks (including Pipe-3 cases_feedback) into knowledge_fts.sqlite3."""
    entries = collect_parity_brick_entries(parity_bricks_root=parity_bricks_root)
    if not entries:
        return 0
    return bulk_upsert(entries, db_path=db_path)


def format_theory_bundle_fts_entry(card_path: Path, doc: dict[str, Any]) -> dict[str, Any]:
    bid = str(doc.get("bundle_id") or doc.get("id") or card_path.stem)
    title = str(doc.get("title") or bid)[:180]
    raw = " | ".join([
        bid,
        str(doc.get("case_id") or ""),
        str(doc.get("paper_id") or ""),
        title,
        " ".join(str(x) for x in (doc.get("errata_ids") or [])),
        " ".join(str(x) for x in (doc.get("pending_c_tier_calibration") or [])),
        " ".join(str(x) for x in (doc.get("required_monitor_probes") or [])),
        " ".join((doc.get("tab_refs") or {}).keys()),
    ])
    return {
        "id": bid,
        "title": title,
        "software": str(doc.get("software") or "flac3d"),
        "version": "9.0",
        "collection": "parity_bricks",
        "kind": "theory_bundle",
        "evidence_status": "verified",
        "path": str(card_path),
        "search_text": f"{raw} {_cjk_bigram_tokens(raw)}"[:24000],
    }


def upsert_theory_bundle_to_fts(card_path: str | Path, *, db_path: Path | None = None) -> int:
    fp = Path(card_path)
    if not fp.is_file():
        return 0
    doc = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
    if not isinstance(doc, dict):
        return 0
    upsert_entry(format_theory_bundle_fts_entry(fp, doc), db_path=db_path)
    return 1


def format_plot_rule_fts_entry(card_path: Path, doc: dict[str, Any]) -> dict[str, Any]:
    rid = str(doc.get("rule_id") or doc.get("id") or card_path.stem)
    title = str(doc.get("title") or rid)[:180]
    raw = " | ".join([
        rid,
        str(doc.get("case_id") or ""),
        str(doc.get("plot_mode") or ""),
        " ".join(str(x) for x in (doc.get("process_patterns") or [])),
        " ".join(str(x) for x in (doc.get("emphasis_tags") or [])),
        " ".join(str(x) for x in (doc.get("selected_templates") or [])),
        " ".join(str(x) for x in (doc.get("available_quantities") or [])),
    ])
    return {
        "id": rid,
        "title": title,
        "software": "pfc3d",
        "version": "9.0",
        "collection": "parity_bricks",
        "kind": "plot_routing_rule",
        "evidence_status": "verified",
        "path": str(card_path),
        "search_text": f"{raw} {_cjk_bigram_tokens(raw)}"[:24000],
    }


def upsert_plot_rule_to_fts(card_path: str | Path, *, db_path: Path | None = None) -> int:
    fp = Path(card_path)
    if not fp.is_file():
        return 0
    doc = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
    if not isinstance(doc, dict):
        return 0
    upsert_entry(format_plot_rule_fts_entry(fp, doc), db_path=db_path)
    return 1


def format_sim_slot_fts_entry(card_path: Path, doc: dict[str, Any]) -> dict[str, Any]:
    sid = str(doc.get("brick_id") or doc.get("id") or card_path.stem)
    raw = " | ".join([sid, str(doc.get("case_id") or ""), str(doc.get("engine") or ""), str(doc.get("loading_mode") or ""),
        str(doc.get("backbone_id") or ""), " ".join(str(x) for x in (doc.get("s3_plugin_ids") or [])),
        " ".join(str(x) for x in (doc.get("eq_ids_bound") or [])), str(doc.get("tier") or "WATCH")])
    return {"id": sid, "title": str(doc.get("title") or sid)[:180], "software": str(doc.get("engine") or "pfc3d").lower(),
        "version": "9.0", "collection": "parity_bricks_sim_slots", "kind": "sim_slot_brick",
        "evidence_status": str(doc.get("tier") or "WATCH").lower(), "path": str(card_path),
        "search_text": f"{raw} {_cjk_bigram_tokens(raw)}"[:24000]}


def format_monitor_probe_fts_entry(card_path: Path, doc: dict[str, Any]) -> dict[str, Any]:
    pid = str(doc.get("probe_card_id") or doc.get("probe_id") or doc.get("id") or card_path.stem)
    raw = " | ".join([pid, str(doc.get("probe_id") or ""), str(doc.get("case_id") or ""), str(doc.get("engine") or ""),
        " ".join(str(x) for x in (doc.get("available_quantities") or doc.get("provides_quantities") or [])), str(doc.get("tier") or "WATCH")])
    return {"id": pid, "title": str(doc.get("title") or pid)[:180], "software": str(doc.get("engine") or "pfc3d").lower(),
        "version": "9.0", "collection": "parity_bricks_monitor_probes", "kind": "monitor_probe_brick",
        "evidence_status": str(doc.get("tier") or "WATCH").lower(), "path": str(card_path),
        "search_text": f"{raw} {_cjk_bigram_tokens(raw)}"[:24000]}


def _upsert_non_rejected_brick(card_path: str | Path, formatter: Any, *, db_path: Path | None = None) -> int:
    fp = Path(card_path)
    doc = json.loads(fp.read_text(encoding="utf-8", errors="replace")) if fp.is_file() else None
    if not isinstance(doc, dict) or str(doc.get("tier") or "").upper() == "REJECTED":
        return 0
    upsert_entry(formatter(fp, doc), db_path=db_path)
    return 1


def upsert_sim_slot_to_fts(card_path: str | Path, *, db_path: Path | None = None) -> int:
    return _upsert_non_rejected_brick(card_path, format_sim_slot_fts_entry, db_path=db_path)


def upsert_monitor_probe_to_fts(card_path: str | Path, *, db_path: Path | None = None) -> int:
    return _upsert_non_rejected_brick(card_path, format_monitor_probe_fts_entry, db_path=db_path)
