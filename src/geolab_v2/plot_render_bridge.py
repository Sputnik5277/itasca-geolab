"""Bridge between itasca_pipeline(stage='plot_execute'), itasca_render sidecar jobs, and audit_gallery_auto."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_SAV_EXTS: tuple[str, ...] = (".p3sav", ".f3sav", ".3dsav", ".p2sav", ".f2sav", ".sav")
_EXT_TO_PRODUCT: dict[str, str] = {
    ".p3sav": "pfc3d",
    ".p2sav": "pfc2d",
    ".f3sav": "flac3d",
    ".f2sav": "flac2d",
    ".3dsav": "3dec",
}


def _discover_local_sav_files(case_dir: Path) -> list[tuple[str, Path]]:
    """Discover local .sav/.p3sav/.f3sav files per condition (latest per condition folder)."""
    found: dict[str, Path] = {}
    scan_roots = (
        case_dir / "outputs" / "sim",
        case_dir / "outputs" / "code",
        case_dir / "outputs" / "snapshots",
        case_dir / "outputs",
        case_dir,
    )
    for sroot in scan_roots:
        if not sroot.is_dir():
            continue
        it = sroot.rglob("*") if sroot != case_dir else sroot.glob("*")
        for fp in sorted(it, key=lambda p: (p.stat().st_mtime if p.is_file() else 0.0, p.name.lower())):
            if not fp.is_file() or fp.suffix.lower() not in _SAV_EXTS:
                continue
            if "_tmp" in fp.stem.lower() or "backup" in str(fp.parent).lower():
                continue
            cond_key = fp.parent.name if fp.parent not in scan_roots else fp.stem
            found[cond_key] = fp
    return sorted(found.items(), key=lambda kv: kv[0].lower())


def _infer_render_configs(
    rec: dict[str, Any],
    case_dir: Path,
    params: dict[str, Any],
    sup: Any,
) -> list[dict[str, Any]]:
    """Build 1..N GUI render configs from params, v2_manifest CAS hashes, or local .sav files (auto-CAS ingest)."""
    fid = str(rec.get("figure_id") or "")
    pfig = str(rec.get("paper_fig_id") or "")
    tid = str(rec.get("template_id") or "")
    obs = str(rec.get("observable") or "")
    specs = params.get("gui_render_specs") if isinstance(params.get("gui_render_specs"), dict) else {}
    cfg = specs.get(fid) or specs.get(pfig) or specs.get(tid) or {}
    if not isinstance(cfg, dict):
        cfg = {}

    sav_sha = str(cfg.get("sav_cas_sha256") or params.get("sav_cas_sha256") or "").strip()
    product = str(cfg.get("product") or params.get("product") or "").strip().lower()
    if not sav_sha or not product:
        man_p = case_dir / "outputs" / "v2_manifest.json"
        if man_p.is_file():
            try:
                runs = json.loads(man_p.read_text(encoding="utf-8", errors="replace")).get("runs") or []
                for r in reversed(runs):
                    if isinstance(r, dict):
                        ch = r.get("cas_hashes") if isinstance(r.get("cas_hashes"), dict) else {}
                        cand_sha = r.get("output_cas_sha") or ch.get("sav") or ch.get("output_sav")
                        if not sav_sha and cand_sha:
                            sav_sha = str(cand_sha).strip()
                        if not product and r.get("product"):
                            product = str(r["product"]).strip().lower()
                        if sav_sha and product:
                            break
            except Exception:
                pass

    obs_low = obs.lower()

    def _default_sav_origin(product: str, cfg: dict[str, Any], params: dict[str, Any]) -> str:
        explicit = str(cfg.get("sav_origin") or params.get("sav_origin") or "").strip()
        if explicit:
            return explicit
        return "replay_script" if str(product or "").strip().lower() == "pfc3d" else "console"

    def _default_preset(prod: str) -> str | None:
        if cfg.get("preset"):
            return str(cfg["preset"])
        if prod == "pfc3d":
            if "crack" in obs_low or "fracture" in obs_low:
                return "pfc_cracks_frameless"
            if "disp" in obs_low or "u_mag" in obs_low or tid.upper() == "PUB-01":
                return "pfc_displacement_frameless"
        return None

    # Fallback: scan local .sav/.p3sav/.f3sav across conditions and ingest into CAS
    if not sav_sha:
        local_savs = _discover_local_sav_files(case_dir)
        configs: list[dict[str, Any]] = []
        cas = getattr(sup, "cas", None)
        for cond_key, sav_p in local_savs:
            eff_prod = product or _EXT_TO_PRODUCT.get(sav_p.suffix.lower(), "pfc3d")
            ingested_sha = ""
            if cas is not None and hasattr(cas, "put_file"):
                try:
                    put_res = cas.put_file(sav_p, kind="sav")
                    ingested_sha = str(getattr(put_res, "sha256", put_res) or "").strip()
                except TypeError:
                    try:
                        put_res = cas.put_file(sav_p, sav_p.suffix.lower() or ".sav")
                        ingested_sha = str(getattr(put_res, "sha256", put_res) or "").strip()
                    except Exception:
                        ingested_sha = ""
                except Exception:
                    ingested_sha = ""
            if not ingested_sha:
                continue
            out_png = (
                f"gui_cells/{cond_key}_{fid.lower() or tid.lower()}_frameless.png"
                if (len(local_savs) >= 2 or tid.upper() == "PUB-01")
                else str(cfg.get("output_png_name") or f"{fid.lower() or tid.lower() or 'gui'}_frameless.png")
            )
            configs.append({
                "condition_id": cond_key,
                "product": eff_prod,
                "sav_cas_sha256": ingested_sha,
                "sav_origin": _default_sav_origin(eff_prod, cfg, params),
                "preset": _default_preset(eff_prod),
                "output_png_name": out_png,
                "plot_title": str(cfg.get("plot_title") or " · ".join(x for x in (cond_key, pfig, obs) if x) or fid),
                "custom_python_code": cfg.get("custom_python_code"),
                "source_sav_path": str(sav_p),
            })
        return configs

    if not product:
        return []
    out_png = str(cfg.get("output_png_name") or f"{fid.lower() or tid.lower() or 'gui'}_frameless.png")
    return [{
        "product": product,
        "sav_cas_sha256": sav_sha,
        "sav_origin": _default_sav_origin(product, cfg, params),
        "preset": _default_preset(product),
        "output_png_name": out_png,
        "plot_title": str(cfg.get("plot_title") or " · ".join(x for x in (pfig, obs) if x) or fid),
        "custom_python_code": cfg.get("custom_python_code"),
    }]


def run_plot_execute_stage(
    *,
    sup: Any,
    cdir: Path,
    cid: str,
    eff_trace: str,
    params: dict[str, Any],
    write_outputs: bool,
) -> dict[str, Any]:
    """Execute plot_plan, force-chain itasca_render for GUI slots (zero silent skips), and optionally build audit_gallery."""
    from itasca_geolab.plot.plot_router import execute_plot_plan

    plan_override = params.get("plot_plan") if isinstance(params.get("plot_plan"), dict) else None
    exec_res = execute_plot_plan(
        cdir,
        plot_plan=plan_override,
        plots_dir=params.get("plots_dir"),
        dry_run=not bool(write_outputs),
        write_receipt=bool(write_outputs),
        panel_specs=params.get("panel_specs") if isinstance(params.get("panel_specs"), dict) else None,
        extract_dir=params.get("extract_dir"),
        auto_crop_legend=bool(params.get("auto_crop_legend", True)),
    )

    chained_jobs: list[dict[str, Any]] = []
    gui_render_errors: list[dict[str, Any]] = []
    if write_outputs and bool(params.get("chain_gui_renders", True)):
        gui_recs = [r for r in (exec_res.get("receipts") or []) if r.get("status") == "requires_gui_sidecar"]
        for rec in gui_recs:
            rcfgs = _infer_render_configs(rec, cdir, params, sup)
            if not rcfgs:
                err_item = {
                    "figure_id": rec.get("figure_id"),
                    "paper_fig_id": rec.get("paper_fig_id"),
                    "template_id": rec.get("template_id"),
                    "status": "gui_render_blocked_missing_sav",
                    "reason": "GUI_RENDER_SKIPPED_OR_FAILED: missing output_cas_sha in v2_manifest and no local .sav/.p3sav/.f3sav found.",
                }
                gui_render_errors.append(err_item)
                rdir = getattr(sup, "runtime_dir", None)
                if rdir is not None:
                    try:
                        from .rsi_live_hook import record_live_failure_to_cluster_ledger
                        record_live_failure_to_cluster_ledger(
                            rdir,
                            job_id=f"gui_bridge:{rec.get('figure_id') or rec.get('template_id')}",
                            case_id=cid,
                            product=str(params.get("product") or "pfc3d"),
                            error_text=err_item["reason"],
                            source="plot_render_bridge",
                            force_allow_test=False,
                            trigger_rsi_async=False,
                        )
                    except Exception:
                        pass
                continue
            for rcfg in rcfgs:
                extra_opts: dict[str, Any] = {
                    "case_id": cid,
                    "save_project": bool(params.get("save_project", True)),
                    "idle_ttl_s": float(params.get("idle_ttl_s", 0.0)),
                }
                if params.get("cases_root"):
                    extra_opts["cases_root"] = str(params["cases_root"])
                if rcfg.get("preset"):
                    from .case_bridge import validate_v2_preset
                    extra_opts["preset"] = validate_v2_preset(rcfg["product"], str(rcfg["preset"]))
                if rcfg.get("custom_python_code"):
                    extra_opts["custom_python_code"] = rcfg["custom_python_code"]
                sub_res = sup.submit_job(
                    product=rcfg["product"],
                    script_text=str(rcfg.get("custom_python_code") or ""),
                    operation="render",
                    language="python",
                    input_cas_sha=rcfg["sav_cas_sha256"],
                    sav_origin=rcfg["sav_origin"],
                    output_png_name=rcfg["output_png_name"],
                    plot_title=rcfg["plot_title"],
                    trace_id=eff_trace or None,
                    timeout_seconds=float(params.get("render_timeout_seconds", 90.0)),
                    inject_threads=False,
                    extra=extra_opts,
                )
                chained_jobs.append({
                    "figure_id": rec.get("figure_id"),
                    "paper_fig_id": rec.get("paper_fig_id"),
                    "condition_id": rcfg.get("condition_id"),
                    "observable": rec.get("observable"),
                    "template_id": rec.get("template_id"),
                    "preset": rcfg.get("preset"),
                    "output_png_name": rcfg["output_png_name"],
                    "job_id": sub_res.get("job_id"),
                    "admitted": sub_res.get("admitted", True),
                    "submit_result": sub_res,
                })

    gallery_res: dict[str, Any] | None = None
    if bool(params.get("build_audit_gallery")):
        from itasca_geolab.closeout.audit_gallery_auto import build_audit_gallery_on_demand
        gallery_res = build_audit_gallery_on_demand(
            cdir,
            case_id=cid,
            write_outputs=bool(write_outputs),
            title=str(params.get("gallery_title") or ""),
        )

    return {
        "ok": bool(exec_res.get("ok", True)),
        "stage": "plot_execute",
        "case_id": cid,
        "trace_id": eff_trace,
        "write_outputs": bool(write_outputs),
        "preview_only": not bool(write_outputs),
        "execution": exec_res,
        **exec_res,
        "chained_render_jobs": chained_jobs,
        "chained_gui_renders": chained_jobs,
        "gui_render_errors": gui_render_errors,
        "audit_gallery": gallery_res,
    }
