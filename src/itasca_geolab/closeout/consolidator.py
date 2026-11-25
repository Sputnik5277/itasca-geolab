"""M1-M7 Bi-Level Case Consolidation Helpers for Closeout Writeback."""
from __future__ import annotations

import datetime
import hashlib
import json
from pathlib import Path
from typing import Any

from ..bricks.fts_adapter import (
    DEFAULT_PARITY_BRICKS_ROOT,
    upsert_case_feedback_card_to_fts,
    upsert_contrast_card_to_fts,
    upsert_errata_card_to_fts,
    upsert_plot_rule_to_fts,
    upsert_theory_bundle_to_fts,
)
from ..code.case_feedback_ingestor import DEFAULT_FEEDBACK_DIR, ingest_case_to_parity_feedback
from .bronze_silver import classify_case_scripts
from .contracts import CloseoutInput, WritebackReceipt
from .contrastive_distiller import canonical_sha256, distill_case_artifacts, validate_gold_promotion_guard


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    return _sha256_bytes(path.read_bytes())


def _write_json_idempotent(path: Path, doc: dict[str, Any]) -> tuple[str, bool]:
    """Write JSON atomically only if canonical content changed (0 net diff on repeated closeout)."""
    if path.is_file():
        try:
            old = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(old, dict) and canonical_sha256(old) == canonical_sha256(doc):
                return _sha256_bytes(path.read_bytes()), False
        except Exception:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    raw = (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    tmp.write_bytes(raw)
    tmp.replace(path)
    return _sha256_bytes(raw), True


def run_m1_to_m7_case_consolidation(
    req: CloseoutInput,
    *,
    pb_root: Path,
    fts_db: Path,
    db_path: Path | None,
    ro_crate_info: dict[str, Any] | None,
) -> list[WritebackReceipt]:
    cdir = Path(str(req.case_dir))
    cls = classify_case_scripts(cdir, db_path=db_path)
    distilled = distill_case_artifacts(cdir, classification=cls)
    out: list[WritebackReceipt] = []
    now_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()

    # M1: Prompt / Study Preset Candidate (1A: HELD)
    preset = distilled.get("preset_candidate")
    if isinstance(preset, dict):
        p_path = pb_root / "presets" / f"{preset['preset_id']}.json"
        preset_doc = {**preset, "distilled_at_utc": now_utc}
        sha, _ = _write_json_idempotent(p_path, preset_doc)
        out.append(WritebackReceipt(
            substore="prompt_presets",
            status="HELD_CANDIDATE",
            record_id=preset["preset_id"],
            record_ids=[preset["preset_id"]],
            record_path=str(p_path),
            module_id="M1",
            target_pool="parity-bricks/presets",
            tier="HELD",
            sha256=sha,
        ))
    else:
        reason = "existing_study_preset" if distilled.get("study_preset") else "no_study_preset_declared"
        out.append(WritebackReceipt(
            substore="prompt_presets",
            status="SKIPPED",
            module_id="M1",
            target_pool="parity-bricks/presets",
            tier="SKIPPED",
            skip_reason=reason,
        ))

    # M2: Stand-Off Literature Errata (1A: WATCH after passing anti-poisoning guard, hard-isolated from theory/)
    errata_cards = distilled.get("errata_cards") or []
    written_errata: list[tuple[str, str]] = []
    rejected_errata: list[str] = []
    for ec in errata_cards:
        if ec.get("admission_stage") == "REJECTED":
            rejected_errata.append(str(ec.get("errata_id") or "ERRATA"))
            continue
        ok_g, _ = validate_gold_promotion_guard(ec)
        if not ok_g:
            rejected_errata.append(str(ec.get("errata_id") or "ERRATA"))
            continue
        ep = pb_root / "errata" / f"{ec['errata_id']}.json"
        ec_doc = {**ec, "distilled_at_utc": now_utc}
        sha, _ = _write_json_idempotent(ep, ec_doc)
        fts_ok_e = True
        fts_err_e: str | None = None
        try:
            upsert_errata_card_to_fts(ep, db_path=fts_db)
        except Exception as exc:
            fts_ok_e = False
            fts_err_e = f"{type(exc).__name__}: {exc}"
        written_errata.append((ec["errata_id"], sha, fts_ok_e, fts_err_e))

    if written_errata:
        first_ep = pb_root / "errata" / f"{written_errata[0][0]}.json"
        agg_sha = _sha256_bytes("|".join(s for _, s, _, _ in written_errata).encode("utf-8"))
        err_ids = [eid for eid, _, _, _ in written_errata]
        all_fts_ok = all(ok for _, _, ok, _ in written_errata)
        first_fts_err = next((er for _, _, ok, er in written_errata if not ok and er), None)
        out.append(WritebackReceipt(
            substore="standoff_errata",
            status="WATCH_ERRATA" if all_fts_ok else "PARTIAL_FTS_FAILED",
            record_id=",".join(err_ids),
            record_ids=err_ids,
            record_path=str(first_ep.parent),
            error=first_fts_err,
            module_id="M2",
            target_pool="parity-bricks/errata",
            tier="WATCH",
            sha256=agg_sha,
            fts_synced=all_fts_ok,
            fts_error=first_fts_err,
        ))
    else:
        if rejected_errata:
            skip_r = f"guard_rejected:{','.join(rejected_errata)}"
        elif not distilled.get("has_paper_extraction"):
            skip_r = "missing_paper_extraction"
        else:
            skip_r = "no_paper_discrepancies"
        out.append(WritebackReceipt(
            substore="standoff_errata",
            status="SKIPPED",
            module_id="M2",
            target_pool="parity-bricks/errata",
            tier="SKIPPED",
            skip_reason=skip_r,
        ))

    # M3: Code Cases Feedback (A1 Silver-filtered) + Contrastive Insights
    fb_dir = pb_root / "cases_feedback" if pb_root != DEFAULT_PARITY_BRICKS_ROOT else DEFAULT_FEEDBACK_DIR
    try:
        fb_res = ingest_case_to_parity_feedback(cdir, feedback_dir=fb_dir, db_path=db_path)
        if fb_res.get("ok") and fb_res.get("card_path"):
            fts_ok_c = True
            fts_err_c: str | None = None
            try:
                upsert_case_feedback_card_to_fts(fb_res["card_path"], db_path=fts_db)
            except Exception as exc:
                fts_ok_c = False
                fts_err_c = f"{type(exc).__name__}: {exc}"
            cfc_id = Path(fb_res["card_path"]).stem
            out.append(WritebackReceipt(
                substore="cases_feedback",
                status="PASS_CASE_FEEDBACK" if fts_ok_c else "PARTIAL_FTS_FAILED",
                record_id=cfc_id,
                record_ids=[cfc_id],
                record_path=fb_res["card_path"],
                error=fts_err_c,
                module_id="M3",
                target_pool="parity-bricks/cases_feedback",
                tier="SILVER",
                sha256=str(fb_res.get("sha256") or _sha256_file(Path(fb_res["card_path"])) or ""),
                fts_synced=fts_ok_c,
                fts_error=fts_err_c,
            ))
        else:
            out.append(WritebackReceipt(
                substore="cases_feedback",
                status="SKIPPED",
                error=str(fb_res.get("reason") or "missing_case_evidence"),
                module_id="M3",
                target_pool="parity-bricks/cases_feedback",
                tier="SKIPPED",
                skip_reason=str(fb_res.get("reason") or "missing_case_evidence"),
            ))
    except Exception as exc:
        out.append(WritebackReceipt(
            substore="cases_feedback",
            status="ERROR",
            error=str(exc),
            module_id="M3",
            target_pool="parity-bricks/cases_feedback",
            tier="SKIPPED",
            skip_reason="ingest_error",
        ))

    contrast_cards = distilled.get("contrast_cards") or []
    written_contrast: list[tuple[str, str, bool, str | None]] = []
    for cc in contrast_cards:
        cp = pb_root / "contrast" / f"{cc['contrast_id']}.json"
        cc_doc = {**cc, "distilled_at_utc": now_utc}
        sha, _ = _write_json_idempotent(cp, cc_doc)
        fts_ok_ct = True
        fts_err_ct: str | None = None
        try:
            upsert_contrast_card_to_fts(cp, db_path=fts_db)
        except Exception as exc:
            fts_ok_ct = False
            fts_err_ct = f"{type(exc).__name__}: {exc}"
        written_contrast.append((cc["contrast_id"], sha, fts_ok_ct, fts_err_ct))
    if written_contrast:
        agg_c_sha = _sha256_bytes("|".join(s for _, s, _, _ in written_contrast).encode("utf-8"))
        c_ids = [cid for cid, _, _, _ in written_contrast]
        all_c_fts_ok = all(ok for _, _, ok, _ in written_contrast)
        first_c_err = next((er for _, _, ok, er in written_contrast if not ok and er), None)
        out.append(WritebackReceipt(
            substore="contrastive_insights",
            status="HELD_CONTRAST" if all_c_fts_ok else "PARTIAL_FTS_FAILED",
            record_id=",".join(c_ids),
            record_ids=c_ids,
            record_path=str(pb_root / "contrast"),
            error=first_c_err,
            module_id="M3",
            target_pool="parity-bricks/contrast",
            tier="HELD",
            sha256=agg_c_sha,
            fts_synced=all_c_fts_ok,
            fts_error=first_c_err,
        ))

    # M4: Monitor Prior (coupling_mode + stage timings)
    prior = distilled.get("monitor_prior")
    if isinstance(prior, dict):
        mp_path = pb_root / "monitor_priors" / f"{prior['prior_id']}.json"
        mp_doc = {**prior, "distilled_at_utc": now_utc}
        sha, _ = _write_json_idempotent(mp_path, mp_doc)
        out.append(WritebackReceipt(
            substore="monitor_priors",
            status="CONSOLIDATED",
            record_id=prior["prior_id"],
            record_ids=[prior["prior_id"]],
            record_path=str(mp_path),
            module_id="M4",
            target_pool="parity-bricks/monitor_priors",
            tier="SILVER",
            sha256=sha,
        ))

    # M5: Plot Gallery / Verified Plot Manifest (scans outputs/plots and outputs/plots_v2)
    plots_dir = cdir / "outputs" / "plots"
    plots_v2_dir = cdir / "outputs" / "plots_v2"
    pngs = sorted(
        (list(plots_dir.glob("*.png")) if plots_dir.is_dir() else [])
        + (list(plots_v2_dir.glob("*.png")) if plots_v2_dir.is_dir() else []),
        key=lambda p: p.relative_to(cdir).as_posix(),
    )
    if pngs:
        plot_manifest = "|".join(f"{p.relative_to(cdir).as_posix()}:{_sha256_file(p)}" for p in pngs)
        out.append(WritebackReceipt(
            substore="plot_gallery_assets",
            status="VERIFIED_PLOTS",
            record_id=f"PLOTS-{cdir.name}",
            record_ids=[f"PLOTS-{cdir.name}"],
            record_path=str(plots_dir if plots_dir.is_dir() else plots_v2_dir),
            module_id="M5",
            target_pool="outputs/plots",
            tier="SILVER",
            sha256=_sha256_bytes(plot_manifest.encode("utf-8")),
        ))
    else:
        out.append(WritebackReceipt(
            substore="plot_gallery_assets",
            status="SKIPPED",
            module_id="M5",
            target_pool="outputs/plots",
            tier="SKIPPED",
            skip_reason="no_verified_plots",
        ))

    # M2 Theory Bundle Pool Writeback (when outputs/theory/theory_spec.json + handoff exist)
    t_spec_p = cdir / "outputs" / "theory" / "theory_spec.json"
    t_hoff_p = cdir / "outputs" / "theory" / "theory_to_sim_handoff.json"
    if t_spec_p.is_file() and t_hoff_p.is_file():
        try:
            t_spec = json.loads(t_spec_p.read_text(encoding="utf-8", errors="replace"))
            t_hoff = json.loads(t_hoff_p.read_text(encoding="utf-8", errors="replace"))
            case_id_str = str(t_spec.get("case_id") or distilled.get("case_id") or cdir.name)
            first_tok = case_id_str.split("_")[0]
            import re as _re
            ckey = first_tok.upper() if _re.match(r"^[A-Za-z]\d+[A-Za-z]?$", first_tok) else (_re.sub(r"[^A-Za-z0-9]+", "-", case_id_str).strip("-").upper()[:40] or "CASE")
            bid = f"TBUNDLE-{ckey}"
            bp = pb_root / "theory_bundles" / f"{bid}.json"
            bdoc = {
                "schema_version": "theory_bundle.v1",
                "kind": "theory_bundle",
                "bundle_id": bid,
                "id": bid,
                "case_id": case_id_str,
                "paper_id": str(t_spec.get("paper_id") or ""),
                "title": f"{bid} {t_spec.get('title') or case_id_str}",
                "software": ",".join(t_hoff.get("engines") or [distilled.get("software") or "flac3d"]),
                "equations_count": len(t_spec.get("equations") or []),
                "tab_refs": t_hoff.get("theory_tab_refs") or {},
                "errata_ids": [str(lk.get("errata_id")) for lk in (t_spec.get("errata_links") or []) if isinstance(lk, dict) and lk.get("errata_id")],
                "pending_c_tier_calibration": t_hoff.get("pending_c_tier_calibration") or [],
                "required_monitor_probes": [p.get("probe_id") for p in (t_hoff.get("required_monitor_probes") or []) if isinstance(p, dict) and p.get("probe_id")],
                "theory_spec_sha256": _sha256_file(t_spec_p),
                "handoff_sha256": _sha256_file(t_hoff_p),
                "distilled_at_utc": now_utc,
            }
            bdoc["content_sha256"] = canonical_sha256(bdoc)
            bsha, _ = _write_json_idempotent(bp, bdoc)
            fts_ok_tb = True
            fts_err_tb: str | None = None
            try:
                upsert_theory_bundle_to_fts(bp, db_path=fts_db)
            except Exception as exc:
                fts_ok_tb = False
                fts_err_tb = f"{type(exc).__name__}: {exc}"
            out.append(WritebackReceipt(
                substore="theory_bundles",
                status="VERIFIED_THEORY_BUNDLE" if fts_ok_tb else "PARTIAL_FTS_FAILED",
                record_id=bid,
                record_ids=[bid],
                record_path=str(bp),
                error=fts_err_tb,
                module_id="M2",
                target_pool="parity-bricks/theory_bundles",
                tier="SILVER",
                sha256=bsha,
                fts_synced=fts_ok_tb,
                fts_error=fts_err_tb,
            ))
        except Exception as exc:
            out.append(WritebackReceipt(
                substore="theory_bundles",
                status="ERROR",
                error=str(exc),
                module_id="M2",
                target_pool="parity-bricks/theory_bundles",
                tier="SKIPPED",
                skip_reason="theory_bundle_write_failed",
            ))

    # M5 Plot Routing Rules Writeback (when outputs/plot_plan.json exists)
    pplan_p = cdir / "outputs" / "plot_plan.json"
    if pplan_p.is_file():
        try:
            pplan = json.loads(pplan_p.read_text(encoding="utf-8", errors="replace"))
            from ..plot.plot_router import export_plot_routing_rule_asset
            pr_res = export_plot_routing_rule_asset(
                pplan,
                parity_bricks_root=pb_root,
                fts_db_path=fts_db,
                write_back=True,
            )
            if pr_res.get("ok"):
                fts_ok_pr = bool(pr_res.get("fts_synced"))
                out.append(WritebackReceipt(
                    substore="plot_routing_rules",
                    status="VERIFIED_PLOT_RULE" if fts_ok_pr else "PARTIAL_FTS_FAILED",
                    record_id=pr_res["rule_id"],
                    record_ids=[pr_res["rule_id"]],
                    record_path=pr_res["rule_path"],
                    error=pr_res.get("fts_error"),
                    module_id="M5",
                    target_pool="parity-bricks/plot_routing_rules",
                    tier="SILVER",
                    sha256=pr_res.get("sha256"),
                    fts_synced=fts_ok_pr,
                    fts_error=pr_res.get("fts_error"),
                ))
        except Exception as exc:
            out.append(WritebackReceipt(
                substore="plot_routing_rules",
                status="ERROR",
                error=str(exc),
                module_id="M5",
                target_pool="parity-bricks/plot_routing_rules",
                tier="SKIPPED",
                skip_reason="plot_rule_write_failed",
            ))

    # M7: Post-Processing RO-Crate / PROV Asset Bundle
    crate_p = Path(str((ro_crate_info or {}).get("ro_crate_path") or (cdir / "ro-crate-metadata.json")))
    lock_p = Path(str((ro_crate_info or {}).get("metrics_lock_path") or (cdir / "outputs" / "metrics_lock.json")))
    crate_sha = _sha256_file(crate_p) or _sha256_file(lock_p)
    if crate_sha:
        out.append(WritebackReceipt(
            substore="postprocess_ro_crate",
            status="PACKAGED_RO_CRATE",
            record_id=f"ROCRATE-{cdir.name}",
            record_ids=[f"ROCRATE-{cdir.name}"],
            record_path=str(crate_p if crate_p.is_file() else lock_p),
            module_id="M7",
            target_pool="ro_crate_prov",
            tier="SILVER",
            sha256=crate_sha,
        ))
    else:
        out.append(WritebackReceipt(
            substore="postprocess_ro_crate",
            status="SKIPPED",
            module_id="M7",
            target_pool="ro_crate_prov",
            tier="SKIPPED",
            skip_reason="ro_crate_not_packaged",
        ))

    return out


