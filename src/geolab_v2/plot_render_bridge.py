"""Bridge between itasca_pipeline(stage='plot_execute'), itasca_render sidecar jobs, and audit_gallery_auto."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _infer_render_defaults(rec: dict[str, Any], case_dir: Path, params: dict[str, Any]) -> dict[str, Any] | None:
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
                        if not sav_sha and r.get("output_cas_sha"):
                            sav_sha = str(r["output_cas_sha"]).strip()
                        if not product and r.get("product"):
                            product = str(r["product"]).strip().lower()
                        if sav_sha and product:
                            break
            except Exception:
                pass
    if not sav_sha or not product:
        return None

    obs_low = obs.lower()
    default_preset = cfg.get("preset")
    if not default_preset and product == "pfc3d":
        if "crack" in obs_low or "fracture" in obs_low:
            default_preset = "pfc_cracks_frameless"
        elif "disp" in obs_low or "u_mag" in obs_low or tid.upper() == "PUB-01":
            default_preset = "pfc_displacement_frameless"
    out_png = str(cfg.get("output_png_name") or f"{fid.lower() or tid.lower() or 'gui'}_frameless.png")
    return {
        "product": product,
        "sav_cas_sha256": sav_sha,
        "sav_origin": str(cfg.get("sav_origin") or params.get("sav_origin") or "console"),
        "preset": default_preset,
        "output_png_name": out_png,
        "plot_title": str(cfg.get("plot_title") or " · ".join(x for x in (pfig, obs) if x) or fid),
        "custom_python_code": cfg.get("custom_python_code"),
    }


def run_plot_execute_stage(
    *,
    sup: Any,
    cdir: Path,
    cid: str,
    eff_trace: str,
    params: dict[str, Any],
    write_outputs: bool,
) -> dict[str, Any]:
    """Execute plot_plan, optionally chain itasca_render for GUI slots, and optionally build audit_gallery HTML."""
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
    if write_outputs and bool(params.get("chain_gui_renders", True)):
        gui_recs = [r for r in (exec_res.get("receipts") or []) if r.get("status") == "requires_gui_sidecar"]
        for rec in gui_recs:
            rcfg = _infer_render_defaults(rec, cdir, params)
            if rcfg is None:
                continue
            extra_opts: dict[str, Any] = {
                "case_id": cid,
                "save_project": bool(params.get("save_project", True)),
                "idle_ttl_s": float(params.get("idle_ttl_s", 0.0)),
            }
            if params.get("cases_root"):
                extra_opts["cases_root"] = str(params["cases_root"])
            if rcfg["preset"]:
                from .case_bridge import validate_v2_preset
                extra_opts["preset"] = validate_v2_preset(rcfg["product"], str(rcfg["preset"]))
            if rcfg["custom_python_code"]:
                extra_opts["custom_python_code"] = rcfg["custom_python_code"]
            sub_res = sup.submit_job(
                product=rcfg["product"],
                script_text=str(rcfg["custom_python_code"] or ""),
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
                "observable": rec.get("observable"),
                "template_id": rec.get("template_id"),
                "output_png_name": rcfg["output_png_name"],
                "preset": rcfg["preset"],
                "job_id": sub_res.get("job_id"),
                "admitted": sub_res.get("admitted", True),
                "submit_result": sub_res,
            })

    gallery_res: dict[str, Any] | None = None
    if write_outputs and bool(params.get("build_audit_gallery", False)):
        from itasca_geolab.closeout.audit_gallery_auto import build_audit_gallery_on_demand
        gallery_res = build_audit_gallery_on_demand(cdir, case_id=cid, title=params.get("title"), write_outputs=True)

    return {
        "ok": bool(exec_res.get("ok", True)),
        "stage": "plot_execute",
        "case_id": cid,
        "trace_id": eff_trace,
        "write_outputs": bool(write_outputs),
        "preview_only": not bool(write_outputs),
        "execution": exec_res,
        "adapter_rendered_count": int(exec_res.get("adapter_rendered_count", 0)),
        "receipts": exec_res.get("receipts", []),
        "chained_render_jobs": chained_jobs,
        "audit_gallery": gallery_res,
    }
