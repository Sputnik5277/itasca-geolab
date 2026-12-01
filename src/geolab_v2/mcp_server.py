from __future__ import annotations
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Literal

from fastmcp import FastMCP
from mcp.types import ToolAnnotations

from .errors import CanonicalErrorCode
from .knowledge_port import KnowledgePort
from .supervisor import OutOfProcessSupervisor

V2_INSTRUCTIONS = """Itasca-GeoLab v2 Execution Kernel (Out-of-Process Supervisor + Headless-First, 7 Core Primitives).

Workflow (propagate `trace_id` & `case_id` end-to-end):
1. `itasca_knowledge`: Query capabilities, 115k+ FTS5, 4-Store errors, and 9.00.184 delta.
2. `itasca_verify`: Preflight scripts via AdmissionPipeline (70 REA-151 + RSI 4-state HELD/WATCH/PROMOTED/DEMOTED).
3. `itasca_pipeline`: Run `theory` | `assemble` | `calibrate` | `plot_plan` | `postprocess` | `plot_execute` | `roadmap` stages -> standard `outputs/` or preview.
4. `itasca_submit`: Submit headless solve (ConsoleBatchDriver) or UDEC ConPTY jobs (`trace_id` & `case_id`).
5. `itasca_job`: Poll status, filter list by `case_id`/`trace_id`, read logs/events, or cancel.
6. `itasca_render`: Render CAS `.sav` or `sav_origin="replay_script"` via GuiRenderSidecarDriver (2400x1600 / 1200x1600 frameless PNG).
7. `itasca_artifact`: Verify/locate CAS blobs (`.sav/.png/.json/.csv/.tab`) or run Block 6 `closeout`.

Progressive Disclosure Resources (read on demand):
- `itasca://capabilities` | `itasca://rules/rea151` | `itasca://recipes/{product}` | `itasca://jobs/{job_id}/log`
- `itasca://catalog/{domain}` (`theory` | `code` | `monitor` | `postprocess` | `plot` presets & `replay_script`)

Hard invariants: Headless solve first -> CAS handoff or `replay_script` -> GUI Sidecar render only. Single-case 2D/3D contour/crack plots MUST use native GUI Sidecar (never matplotlib/PIL); multi-case curves/panels use `itasca_geolab.plot`. Inspect 2400x1600 PNGs visually.
"""


def build_v2_server(supervisor: OutOfProcessSupervisor | None = None) -> FastMCP:
    sup = supervisor or OutOfProcessSupervisor(
        Path(os.environ.get("GEOLAB_V2_RUNTIME", r"D:\CodexSidecars\itasca-geolab\runtime\v2-supervisor")),
        gui_sidecar_port=0,
        keep_gui_warm=False,
        gui_idle_ttl_s=0.0,
    )
    kport = KnowledgePort(sup.registry)
    mcp = FastMCP("itasca-geolab-v2", instructions=V2_INSTRUCTIONS)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False))
    def itasca_submit(
        product: Literal["pfc3d", "pfc2d", "flac3d", "flac2d", "3dec", "udec"],
        script_text: str,
        language: Literal["dat", "python"] = "dat",
        expected_sav_name: str | None = None,
        case_id: str | None = None,
        batch_size: int = 1,
        idempotency_key: str | None = None,
        trace_id: str | None = None,
        bypass_auto_rules: list[str] | None = None,
        timeout_seconds: float = 180.0,
        parent_span_id: str | None = None,
        agent_id: str | None = None,
        geolab_module: str | None = None,
        module_stage: str | None = None,
    ) -> dict[str, Any]:
        """Submit a headless solve or UDEC ConPTY job; optional case_id mirrors outputs and batch_size hints concurrent thread budget."""
        extra_opts: dict[str, Any] = {"batch_size": max(1, int(batch_size))}
        if case_id:
            from .case_bridge import validate_case_id
            extra_opts["case_id"] = validate_case_id(case_id)
        if parent_span_id:
            extra_opts["parent_span_id"] = str(parent_span_id)[:80]
        if agent_id:
            extra_opts["agent_id"] = str(agent_id)[:80]
        if geolab_module:
            extra_opts["geolab_module"] = str(geolab_module)[:16]
        if module_stage:
            extra_opts["module_stage"] = str(module_stage)[:32]
        res = sup.submit_job(
            product=product, script_text=script_text, operation="solve", language=language,
            expected_sav_name=expected_sav_name, idempotency_key=idempotency_key,
            trace_id=trace_id, bypass_auto_rules=bypass_auto_rules, timeout_seconds=timeout_seconds, extra=extra_opts,
        )
        if case_id and res.get("admitted") and not res.get("deduplicated"):
            from .contract_guard import record_submit_usage
            record_submit_usage(case_id=extra_opts["case_id"])
        return res

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False))
    def itasca_job(
        action: Literal["status", "list", "events", "log", "cancel"],
        job_id: str | None = None,
        case_id: str | None = None,
        trace_id: str | None = None,
        offset: int = 0,
        limit: int = 20,
        last_seq: int = 0,
    ) -> dict[str, Any]:
        """Query durable SQLite job state, filter history by case_id/trace_id, read events/logs, or cancel via Win32 Job Object."""
        if action == "list":
            return sup.list_jobs(offset=offset, limit=limit, case_id=case_id, trace_id=trace_id)
        if not job_id:
            return {"error": {"code": CanonicalErrorCode.ADMISSION_REJECTED, "message": "job_id required"}}
        if action == "status":
            return {"job": sup.get_job(job_id)}
        if action == "events":
            return {"events": sup.ledger.get_events_since(job_id=job_id, last_seq=last_seq, limit=limit)}
        if action == "cancel":
            return sup.cancel_job(job_id)
        job = sup.get_job(job_id)
        if not job:
            return {"log": "", "job_id": job_id}
        st_up = str(job.get("status") or "").upper()
        if st_up in ("FAILED", "CRASHED"):
            from .lineage_events import emit_lineage_event
            emit_lineage_event(
                event_type="FORENSIC_TRIGGERED",
                payload={
                    "status": st_up,
                    "operation": job.get("operation"),
                    "log_path": job.get("log_path"),
                },
                trace_id=(trace_id or "").strip() or str(job.get("trace_id") or ""),
                case_id=(case_id or "").strip() or str(job.get("case_id") or ""),
                job_id=job_id,
                ledger=sup.ledger,
                event_id=f"forensic:{job_id}",
            )
        if not job.get("log_path"):
            return {"log": "", "job_id": job_id}
        p = Path(job["log_path"])
        from itasca_geolab.core.io_guards import spill_large_output_summary as _spill
        raw_txt = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
        sp = _spill(raw_txt, spill_path=p) if p.exists() else {"truncated": False, "summary": "", "spill_path": None}
        return {"job_id": job_id, "log_tail": raw_txt[-4000:], **sp}

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False))
    def itasca_render(
        product: Literal["pfc3d", "pfc2d", "flac3d", "flac2d", "3dec"],
        sav_cas_sha256: str = "",
        plot_title: str = "Itasca-GeoLab v2 Render",
        output_png_name: str = "render_2400x1600.png",
        sav_origin: Literal["console", "gui", "replay_script"] = "console",
        case_id: str | None = None,
        preset: str | None = None,
        idle_ttl_s: float = 0.0,
        save_project: bool = True,
        custom_python_code: str | None = None,
        trace_id: str | None = None,
        bypass_auto_rules: list[str] | None = None,
        timeout_seconds: float = 90.0,
        parent_span_id: str | None = None,
        agent_id: str | None = None,
        geolab_module: str | None = None,
        module_stage: str | None = None,
    ) -> dict[str, Any]:
        """Render an immutable CAS .sav to 2400x1600 PNG + paired project via GuiRenderSidecarDriver (supports Block 3 preset & case_id mirror)."""
        if sav_origin == "replay_script" and not (custom_python_code or "").strip():
            return {
                "job_id": None,
                "admitted": False,
                "error": {
                    "code": CanonicalErrorCode.ADMISSION_REJECTED,
                    "message": "sav_origin='replay_script' requires non-empty custom_python_code.",
                },
                "admission": {
                    "admitted": False,
                    "violations": [{"rule_id": "REPLAY_SCRIPT_MISSING_CODE", "severity": "CRITICAL"}],
                },
            }
        extra_opts: dict[str, Any] = {"idle_ttl_s": idle_ttl_s, "save_project": save_project}
        if case_id:
            from .case_bridge import validate_case_id
            extra_opts["case_id"] = validate_case_id(case_id)
        if preset:
            from .case_bridge import validate_v2_preset
            try:
                extra_opts["preset"] = validate_v2_preset(product, preset)
            except ValueError as exc:
                return {
                    "job_id": None,
                    "admitted": False,
                    "error": {"code": CanonicalErrorCode.ADMISSION_REJECTED, "message": str(exc)},
                }
        if custom_python_code:
            extra_opts["custom_python_code"] = custom_python_code
        if parent_span_id:
            extra_opts["parent_span_id"] = str(parent_span_id)[:80]
        if agent_id:
            extra_opts["agent_id"] = str(agent_id)[:80]
        if geolab_module:
            extra_opts["geolab_module"] = str(geolab_module)[:16]
        if module_stage:
            extra_opts["module_stage"] = str(module_stage)[:32]
        return sup.submit_job(
            product=product, script_text=custom_python_code or "", operation="render", language="python",
            input_cas_sha=sav_cas_sha256, sav_origin=sav_origin,
            output_png_name=output_png_name, plot_title=plot_title,
            trace_id=trace_id, bypass_auto_rules=bypass_auto_rules, timeout_seconds=timeout_seconds, inject_threads=False,
            extra=extra_opts,
        )

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False))
    def itasca_artifact(
        action: Literal["verify", "locate", "closeout", "list_case", "read_case_file"],
        sha256: str = "",
        ext: Literal[".sav", ".png", ".p2prj", ".p3prj", ".f3prj", ".3dprj", ".json", ".csv", ".tab"] = ".sav",
        case_id: str | None = None,
        mode: Literal["full", "headless_numeric"] = "full",
        write_back: bool = False,
        require_render_review: bool = False,
        require_audit_gallery: bool = False,
        build_audit_gallery: bool = False,
        trace_id: str | None = None,
        rel_path: str = "", start_line: int = 1, max_lines: int = 150,
    ) -> dict[str, Any]:
        """Verify/locate CAS artifacts, inspect case files (list_case/read_case_file), or run Block 6 closeout."""
        if action in ("list_case", "read_case_file"):
            from .case_io_port import list_case_files, read_case_file
            return _bound(list_case_files(case_id or "", rel_dir=rel_path, limit=max_lines) if action == "list_case" else read_case_file(case_id or "", rel_path, start_line=start_line, max_lines=max_lines), f"io_{case_id}")
        if action == "closeout":
            if not case_id:
                return {"accepted": False, "error": "case_id required for action='closeout'"}
            from .case_bridge import run_v2_case_closeout
            from .contract_guard import enforce_closeout_gate8
            pre = enforce_closeout_gate8(case_id=case_id, closeout_result={"accepted": True})
            if not pre.get("accepted", True):
                return pre
            res = run_v2_case_closeout(case_id, mode=mode, write_back=write_back, require_render_review=require_render_review, require_audit_gallery=require_audit_gallery, build_audit_gallery=build_audit_gallery, trace_id=trace_id, db_path=sup.ledger.db_path)
            return _bound(enforce_closeout_gate8(case_id=case_id, closeout_result=res), f'closeout_{case_id}')
        try:
            p = sup.cas.get_path(sha256, ext)
            ok = sup.cas.verify(sha256, ext) if action == "verify" else True
            return {"sha256": sha256, "ext": ext, "verified": ok, "size_bytes": p.stat().st_size, "path": str(p)}
        except FileNotFoundError as exc:
            return {"sha256": sha256, "verified": False, "error": {"code": CanonicalErrorCode.ARTIFACT_INTEGRITY_ERROR, "message": str(exc)}}

    def _bound(obj: dict[str, Any], tag: str) -> dict[str, Any]:
        from itasca_geolab.core.io_guards import bound_mcp_payload
        return bound_mcp_payload(obj, spill_dir=sup.runtime_dir / "mcp_spills", tag=tag)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False))
    def itasca_knowledge(
        query: str,
        product: str | None = None,
        version_family: str | None = None,
        limit: int = 8,
        trace_id: str | None = None,
        case_id: str | None = None,
    ) -> dict[str, Any]:
        """Query unified KnowledgePort: CapabilityRegistry + 115k+ SQLite FTS5 (read-only) + 4-Store known errors + 9.00 delta."""
        res = kport.query(query, product=product, version_family=version_family, limit=limit)
        if trace_id or case_id:
            from .lineage_events import emit_lineage_event
            emit_lineage_event(
                event_type="INTAKE_HYDRATED",
                payload={"query": query, **(res.get("lineage_receipt") or {}).get("hydrated_from", {})},
                trace_id=trace_id or "",
                case_id=case_id or "",
                ledger=sup.ledger,
            )
        return _bound(res, 'knowledge')

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False))
    def itasca_verify(
        product: Literal["pfc3d", "pfc2d", "flac3d", "flac2d", "3dec", "udec"],
        script_text: str,
        operation: Literal["solve", "render"] = "solve",
        language: Literal["dat", "python"] = "dat",
        sav_origin: Literal["console", "gui", "replay_script"] = "console",
        trace_id: str | None = None,
        case_id: str | None = None,
    ) -> dict[str, Any]:
        """Dry-run the single Mutating->Validating AdmissionPipeline without executing the solver."""
        res = sup.admission.evaluate(
            product=product, script_text=script_text, operation=operation, language=language,
            sav_origin=sav_origin, trace_id=trace_id, source='verify', case_id=case_id or "",
        )
        if trace_id or case_id:
            from .lineage_events import emit_lineage_event
            emit_lineage_event(
                event_type="VERIFY_GATE_HIT",
                payload={
                    "admitted": res.admitted,
                    "intercepted_by": (res.lineage_receipt or {}).get("intercepted_by", []),
                    "warned_by": (res.lineage_receipt or {}).get("warned_by", []),
                },
                trace_id=res.trace_id,
                case_id=case_id or "",
                ledger=sup.ledger,
            )
        return _bound(res.to_dict(), 'verify')

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False))
    def itasca_pipeline(
        stage: Literal["theory", "assemble", "calibrate", "plot_plan", "postprocess", "plot_execute", "roadmap", "audit_gallery", "init_contract", "save_final_sav", "extract_paper", "assemble_multi", "calibrate_loop"],
        case_id: str,
        trace_id: str | None = None,
        params: dict[str, Any] | None = None,
        write_outputs: bool = True,
    ) -> dict[str, Any]:
        """Run M2 theory, M3/M4 slot assembly, M5 plot_plan/plot_execute, Wave M1 postprocess, or roadmap rendering with formal-case write guard."""
        from .case_bridge import (
            DEFAULT_CASES_ROOT,
            DEFAULT_ROADMAPS_ROOT,
            is_protected_formal_case,
            resolve_case_dir,
            validate_case_id,
        )
        from .lineage_events import backfill_case_lineage_events, emit_lineage_event
        from itasca_geolab.core.io_guards import is_pytest_live_target_blocked

        def _err(code: CanonicalErrorCode, msg: str) -> dict[str, Any]:
            return {
                "ok": False,
                "stage": stage,
                "case_id": case_id,
                "trace_id": (trace_id or "").strip(),
                "error": {"code": code, "message": msg},
            }

        def _read_json_if_file(fp: Path) -> dict[str, Any] | None:
            if not fp.is_file():
                return None
            try:
                obj = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
                return obj if isinstance(obj, dict) else None
            except Exception:
                return None

        p = dict(params or {})
        try:
            cid = validate_case_id(case_id)
            eff_cases_root = Path(p["cases_root"]) if p.get("cases_root") else DEFAULT_CASES_ROOT
            cdir = resolve_case_dir(cid, cases_root=eff_cases_root)
        except (ValueError, TypeError) as exc:
            return _err(CanonicalErrorCode.ADMISSION_REJECTED, str(exc))

        eff_trace = (trace_id or "").strip()
        if write_outputs:
            protected, prot_reason = is_protected_formal_case(cid, cdir)
            if protected:
                return _err(
                    CanonicalErrorCode.ADMISSION_REJECTED,
                    f"Protected formal case '{cid}' cannot be overwritten ({prot_reason}); use an isolated case_id or write_outputs=False.",
                )
            if is_pytest_live_target_blocked(cdir):
                return _err(
                    CanonicalErrorCode.ADMISSION_REJECTED,
                    f"Pytest write to live case directory '{cdir}' blocked; pass isolated cases_root or write_outputs=False.",
                )

        try:
            with tempfile.TemporaryDirectory() as _preview_tmp:
                target_dir = cdir if write_outputs else (Path(_preview_tmp) / cid)
                out_payload: dict[str, Any]

                if stage == "theory":
                    from itasca_geolab.bricks.theory_workbench import run_theory_workbench

                    spec = p.get("spec") if isinstance(p.get("spec"), dict) else _read_json_if_file(cdir / "outputs" / "theory" / "theory_spec.json")
                    hoff = (
                        p.get("handoff_spec")
                        if isinstance(p.get("handoff_spec"), dict)
                        else _read_json_if_file(cdir / "outputs" / "theory" / "theory_to_sim_handoff.json")
                    )
                    if not isinstance(spec, dict) or not isinstance(hoff, dict):
                        return _err(
                            CanonicalErrorCode.ADMISSION_REJECTED,
                            "stage='theory' requires params.spec and params.handoff_spec (or existing outputs/theory/*.json).",
                        )
                    res = run_theory_workbench(
                        spec,
                        case_dir=target_dir,
                        handoff_spec=hoff,
                        write_back=bool(p.get("write_back", False)) if write_outputs else False,
                        force_subprocess_plot=bool(p.get("force_subprocess_plot", True)),
                        strict=bool(p.get("strict", True)),
                    )
                    out_payload = {
                        "ok": bool(res.get("ok", True)),
                        "stage": stage,
                        "case_id": cid,
                        "trace_id": eff_trace,
                        "write_outputs": bool(write_outputs),
                        "preview_only": not bool(write_outputs),
                        "result": res if write_outputs else {
                            "ok": bool(res.get("ok", True)),
                            "equations_count": len((res.get("eval_res") or {}).get("equations", {})),
                            "plots_count": len(res.get("plots") or []),
                            "tab_count": len(res.get("tab_paths") or {}),
                        },
                    }

                elif stage == "assemble":
                    from itasca_geolab.code.slot_compiler import compile_five_slot_script

                    hoff = p.get("handoff") if isinstance(p.get("handoff"), dict) else _read_json_if_file(cdir / "outputs" / "theory" / "theory_to_sim_handoff.json")
                    tspec = p.get("theory_spec") if isinstance(p.get("theory_spec"), dict) else _read_json_if_file(cdir / "outputs" / "theory" / "theory_spec.json")
                    eng = p.get("engine") or (hoff.get("engine") if isinstance(hoff, dict) else None)
                    if not eng and isinstance(hoff, dict) and isinstance(hoff.get("engines"), list) and hoff["engines"]:
                        eng = hoff["engines"][0]
                    lmode = p.get("loading_mode") or (hoff.get("loading_mode") if isinstance(hoff, dict) else None)
                    if not eng or not lmode:
                        return _err(
                            CanonicalErrorCode.ADMISSION_REJECTED,
                            "stage='assemble' requires params.engine and params.loading_mode (or handoff fields).",
                        )
                    res = compile_five_slot_script(
                        engine=str(eng),
                        loading_mode=str(lmode),
                        params=p.get("slot_params") if isinstance(p.get("slot_params"), dict) else None,
                        s3_plugins=tuple(p.get("s3_plugins") or ()),
                        probe_ids=tuple(p.get("probe_ids") or ()),
                        handoff=hoff,
                        theory_spec=tspec,
                        case_id=cid,
                        case_dir=cdir if write_outputs else None,
                        script_filename=p.get("script_filename"),
                    )
                    out_payload = {
                        "ok": bool(res.get("ok", True)),
                        "stage": stage,
                        "case_id": cid,
                        "trace_id": eff_trace,
                        "write_outputs": bool(write_outputs),
                        "preview_only": not bool(write_outputs),
                        "backbone_id": res.get("backbone_id"),
                        "script_filename": res.get("script_filename"),
                        "script_sha256": res.get("script_sha256"),
                        "written_paths": res.get("written_paths") or {},
                    }

                elif stage == "calibrate":
                    from itasca_geolab.code.calibrate_tools import (
                        run_calibrate_action,
                        validate_micro_skeleton_guard,
                    )

                    sk_guard = validate_micro_skeleton_guard(p.get("skeleton") if isinstance(p.get("skeleton"), dict) else None)
                    if not sk_guard["ok"]:
                        return _err(
                            CanonicalErrorCode.ADMISSION_REJECTED,
                            "Micro-skeleton guard rejected calibration: " + "; ".join(v["message"] for v in sk_guard["violations"]),
                        )
                    cal_res = run_calibrate_action(
                        action=str(p.get("action") or "propose"),
                        targets=list(p.get("targets") or []),
                        observed=p.get("observed") if isinstance(p.get("observed"), dict) else None,
                        history=p.get("history") if isinstance(p.get("history"), list) else None,
                        param_to_metric=p.get("param_to_metric") if isinstance(p.get("param_to_metric"), dict) else None,
                        locked_params=list(p.get("locked_params") or []) or None,
                        param_bounds=p.get("param_bounds") if isinstance(p.get("param_bounds"), dict) else None,
                        max_log_step=float(p.get("max_log_step", 1.0)) if p.get("max_log_step") is not None else 1.0,
                        max_rounds=int(p.get("max_rounds", 3)) if p.get("max_rounds") is not None else 3,
                        engine=str(p.get("engine") or "pfc3d"),
                        require_tri_target=bool(p.get("require_tri_target", False)),
                    )
                    out_payload = {
                        "ok": bool(cal_res.get("ok", False)),
                        "stage": stage,
                        "case_id": cid,
                        "trace_id": eff_trace,
                        "skeleton_guard": sk_guard,
                        "calibration": cal_res,
                    }

                elif stage == "plot_plan":
                    from itasca_geolab.plot.plot_router import build_plot_plan, write_plot_plan

                    pe = p.get("paper_extraction") if isinstance(p.get("paper_extraction"), dict) else _read_json_if_file(cdir / "outputs" / "paper_extraction.json")
                    hoff = p.get("handoff") if isinstance(p.get("handoff"), dict) else _read_json_if_file(cdir / "outputs" / "theory" / "theory_to_sim_handoff.json")
                    pm = p.get("probe_manifest") if isinstance(p.get("probe_manifest"), dict) else _read_json_if_file(cdir / "outputs" / "monitor" / "probe_manifest.json")
                    pmode = str(p.get("plot_mode") or ("reproduce" if pe else "original"))
                    if pmode not in ("reproduce", "original"):
                        return _err(CanonicalErrorCode.ADMISSION_REJECTED, f"Invalid plot_mode: {pmode!r}")
                    plan = build_plot_plan(
                        case_id=cid,
                        plot_mode=pmode,  # type: ignore[arg-type]
                        paper_extraction=pe,
                        handoff=hoff,
                        process_patterns=tuple(p.get("process_patterns") or ()),
                        emphasis_tags=tuple(p.get("emphasis_tags") or ()),
                        available_quantities=p.get("available_quantities"),
                        probe_manifest=pm,
                        gradient_count=int(p.get("gradient_count", 4)),
                        gradient_labels=tuple(p.get("gradient_labels") or ()),
                        requested_cmaps=p.get("requested_cmaps"),
                        include_three_way_parity=bool(p.get("include_three_way_parity", True)),
                    )
                    written_p = str(write_plot_plan(plan, cdir)) if write_outputs else None
                    out_payload = {
                        "ok": True,
                        "stage": stage,
                        "case_id": cid,
                        "trace_id": eff_trace,
                        "write_outputs": bool(write_outputs),
                        "preview_only": not bool(write_outputs),
                        "plot_mode": pmode,
                        "plot_plan_path": written_p,
                        "plan": plan,
                    }

                elif stage == "postprocess":
                    from itasca_geolab.monitor.table2_stresses import (
                        extract_table2_characteristic_stresses,
                        extract_table2_from_csv,
                    )
                    from itasca_geolab.monitor.wave_m1_runner import CORE_WAVE_M1_MODULES, run_wave_m1_analysis

                    raw_ext = p.get("extract_dir")
                    if raw_ext:
                        eff_ext = Path(str(raw_ext))
                    else:
                        eff_ext = next(
                            (
                                cand
                                for cand in (
                                    cdir / "outputs" / "extract",
                                    cdir / "outputs" / "sim",
                                    cdir / "outputs",
                                )
                                if cand.is_dir()
                            ),
                            cdir / "outputs" / "extract",
                        )
                    if not eff_ext.is_dir():
                        return _err(
                            CanonicalErrorCode.ADMISSION_REJECTED,
                            f"stage='postprocess' requires an existing extract_dir (not found: {eff_ext}).",
                        )
                    eff_out = (
                        Path(str(p["out_dir"]))
                        if (write_outputs and p.get("out_dir"))
                        else ((cdir / "outputs" / "postprocess") if write_outputs else (target_dir / "postprocess"))
                    )
                    pp_res = run_wave_m1_analysis(
                        extract_dir=eff_ext,
                        out_dir=eff_out,
                        modules=p.get("modules") or list(CORE_WAVE_M1_MODULES),
                        render_plots=bool(p.get("render_plots", True)),
                        render_review_path=p.get("render_review_path"),
                        require_native_3c=bool(p.get("require_native_3c", True)),
                        case_label=str(p.get("case_label") or cid),
                        plane=str(p.get("plane") or "xz"),
                        young_modulus=float(p["young_modulus"]) if p.get("young_modulus") is not None else 10e9,
                        poisson_ratio=float(p["poisson_ratio"]) if p.get("poisson_ratio") is not None else 0.25,
                        d_thresh=float(p["d_thresh"]) if p.get("d_thresh") is not None else 0.0025,
                        dt_thresh=(
                            float(p["dt_thresh"])
                            if p.get("dt_thresh") is not None
                            else (None if "dt_thresh" in p else 0.05)
                        ),
                    )
                    ran_mods = set((pp_res.get("modules") or {}).keys()) if isinstance(pp_res, dict) else set()
                    missing_core = [m for m in CORE_WAVE_M1_MODULES if m not in ran_mods]
                    table2_res = None
                    if isinstance(p.get("stress_strain_rows"), list):
                        table2_res = extract_table2_characteristic_stresses(p["stress_strain_rows"])
                    elif p.get("stress_strain_csv"):
                        table2_res = extract_table2_from_csv(p["stress_strain_csv"])
                    agg_res = None
                    if bool(p.get("aggregate_summary", False)):
                        from itasca_geolab.closeout.summary_aggregator import aggregate_case_summary
                        agg_res = aggregate_case_summary(
                            cdir,
                            pareto_tol_pct=float(p.get("pareto_tol_pct", 30.0)),
                            analytical_tol_pct=float(p.get("analytical_tol_pct", 2.0)),
                            write_output=bool(write_outputs),
                        )
                    out_payload = {
                        "ok": bool(pp_res.get("ok", True)),
                        "stage": stage,
                        "core_4of4_modules": list(CORE_WAVE_M1_MODULES),
                        "missing_core_modules": missing_core,
                        "core_4of4_complete": len(missing_core) == 0,
                        "table2_stresses": table2_res,
                        "summary_aggregation": agg_res,
                        "case_id": cid,
                        "trace_id": eff_trace,
                        "write_outputs": bool(write_outputs),
                        "preview_only": not bool(write_outputs),
                        "extract_dir": str(eff_ext),
                        "out_dir": str(eff_out) if write_outputs else None,
                        "postprocess": pp_res,
                    }

                elif stage == "plot_execute":
                    from .plot_render_bridge import run_plot_execute_stage
                    if not isinstance(p.get("plot_plan"), dict) and not (cdir / "outputs" / "plot_plan.json").is_file():
                        return _err(CanonicalErrorCode.ADMISSION_REJECTED, "stage='plot_execute' requires outputs/plot_plan.json or params.plot_plan.")
                    out_payload = run_plot_execute_stage(sup=sup, cdir=cdir, cid=cid, eff_trace=eff_trace, params=p, write_outputs=bool(write_outputs))

                elif stage == "audit_gallery":
                    from itasca_geolab.closeout.audit_gallery_auto import build_audit_gallery_on_demand
                    ag_res = build_audit_gallery_on_demand(cdir, case_id=cid, title=p.get("title"), engine_label=p.get("engine_label"), write_outputs=bool(write_outputs))
                    out_payload = {"stage": stage, "trace_id": eff_trace, **ag_res}

                elif stage == "roadmap":
                    from itasca_geolab.plot.roadmap_ir import build_ir_from_paper_extraction
                    from itasca_geolab.plot.roadmap_render import render_roadmap

                    ir = p.get("ir") if isinstance(p.get("ir"), dict) else None
                    if ir is None:
                        pe = p.get("paper_extraction") if isinstance(p.get("paper_extraction"), dict) else _read_json_if_file(cdir / "outputs" / "paper_extraction.json")
                        if not isinstance(pe, dict):
                            return _err(
                                CanonicalErrorCode.ADMISSION_REJECTED,
                                "stage='roadmap' requires params.ir or params.paper_extraction (or outputs/paper_extraction.json).",
                            )
                        ir = build_ir_from_paper_extraction(pe, cid)

                    eff_rm_root = Path(p["roadmap_root"]) if p.get("roadmap_root") else DEFAULT_ROADMAPS_ROOT
                    out_rm_dir = (eff_rm_root / cid) if write_outputs else (target_dir / "roadmap")
                    if write_outputs and is_pytest_live_target_blocked(out_rm_dir, protected_roots=(DEFAULT_ROADMAPS_ROOT,)):
                        return _err(
                            CanonicalErrorCode.ADMISSION_REJECTED,
                            f"Pytest write to live roadmap directory '{out_rm_dir}' blocked; pass isolated roadmap_root or write_outputs=False.",
                        )
                    rm = render_roadmap(ir, out_rm_dir, title=p.get("title"), dpi=int(p.get("dpi", 200)))
                    out_payload = {
                        "ok": bool(rm.get("ok", True)),
                        "stage": stage,
                        "case_id": cid,
                        "trace_id": eff_trace,
                        "write_outputs": bool(write_outputs),
                        "preview_only": not bool(write_outputs),
                        "png_path": str(out_rm_dir / str(rm.get("png") or "")) if write_outputs else None,
                        "svg_path": str(out_rm_dir / str(rm.get("svg") or "")) if write_outputs else None,
                        "roadmap": rm,
                    }
                elif stage in ("init_contract", "save_final_sav", "extract_paper", "assemble_multi", "calibrate_loop"):
                    from .case_io_port import run_case_io_pipeline_stage
                    out_payload = run_case_io_pipeline_stage(stage=stage, cid=cid, cdir=cdir, target_dir=target_dir, params=p, write_outputs=write_outputs, eff_trace=eff_trace, sup=sup)
                else:
                    return _err(CanonicalErrorCode.ADMISSION_REJECTED, f"Unsupported pipeline stage: {stage!r}")

                if write_outputs and cdir.is_dir():
                    try:
                        backfill_case_lineage_events(cdir, db_path=sup.ledger.db_path, trace_ids=[eff_trace] if eff_trace else None, canonical_only=True)
                    except Exception:
                        pass
                    emit_lineage_event(
                        event_type="PIPELINE_STAGE_COMPLETED",
                        payload={"stage": stage, "ok": out_payload.get("ok", True)},
                        trace_id=eff_trace,
                        case_id=cid,
                        case_dir=cdir,
                        ledger=sup.ledger,
                    )
                return _bound(out_payload, f'pipe_{stage}_{cid}')
        except Exception as exc:
            return _err(CanonicalErrorCode.SUPERVISOR_INTERNAL, f"{type(exc).__name__}: {exc}")

    @mcp.resource("itasca://capabilities")
    def res_capabilities() -> str:
        return json.dumps(sup.registry.raw, indent=2, ensure_ascii=False)

    @mcp.resource("itasca://rules/rea151")
    def res_rules() -> str:
        return json.dumps(sup.registry.rules, indent=2, ensure_ascii=False)

    @mcp.resource("itasca://recipes/{product}")
    def res_recipe(product: str) -> str:
        cap = sup.registry.get_product(product)
        return json.dumps({
            "product": cap.product, "driver": cap.default_solve_driver,
            "recommended_threads": cap.recommended_threads,
            "console_sav_handoff_safe": cap.console_sav_handoff_safe,
            "canonical_errors": [c.value for c in CanonicalErrorCode],
        }, indent=2)

    @mcp.resource("itasca://jobs/{job_id}/log")
    def res_job_log(job_id: str) -> str:
        job = sup.get_job(job_id)
        if not job or not job.get("log_path"):
            return ""
        p = Path(job["log_path"])
        return p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""

    @mcp.resource("itasca://catalog/{domain}")
    def res_catalog_domain(domain: str) -> str:
        from .catalog_port import get_catalog_domain
        return json.dumps(get_catalog_domain(domain), indent=2, ensure_ascii=False)

    return mcp
