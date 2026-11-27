"""MCP closeout registration, bundle runner & lazy facade over recovery/repair/audit/evidence."""
from __future__ import annotations

from typing import Annotated

import importlib
import json
from pathlib import Path
from typing import Any

from pydantic import Field
from itasca_geolab.contracts import build_error, build_ok
from mcp.types import ToolAnnotations

from .assertions import (
    _CASE_ID_PATTERN,
    _co_call,
    _next_actions_on_reject,
    _own_product,
    _validate_results_summary,
    catalog,
    closeout,
    closeout_own_case,
)
from ..code.env_fingerprint import collect_env_fingerprint, stamp_manifest_with_env
from .asset_packager import package_case_research_object
from .audit_gallery_builder import build_audit_gallery_html as build_audit_gallery_html
from .audit_gallery_gate import evaluate_audit_gallery_closeout
from .contracts import CloseoutBundle, CloseoutInput
from .writeback import emit_closeout_writeback

LAZY_CLOSEOUT_MODULES = (
    "audit",
    "case_repair",
    "evidence",
    "workflow_evidence",
    "workflow_recovery",
)

def _case_ids() -> list[str]:
    return sorted(catalog())


def _case_summary(case_id: str, spec: dict) -> dict:
    """The facts an agent needs to pick a case and find its entry scripts.

    Before this existed the only way to learn all 16 registered case ids (15 legacy + brazilian), their
    solve/render entry paths and their work directories was to read
    case_entrypoints.json off disk - which the agent could not do, because that
    path is outside every approved knowledge root.
    """
    evidence = Path(spec['work']).parent / 'evidence'
    return {
        'case_id': case_id,
        'product': spec.get('product'),
        'solve': spec.get('solve'),
        'render': spec.get('render'),
        'work': spec.get('work'),
        'figures': len(spec.get('figures') or []),
        'stages': len(spec.get('stages') or []),
        'human_note': spec.get('human_note'),
        'accepted': (evidence / 'autoloop-closeout.json').is_file(),
    }


def register(mcp):
    @mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=False))
    def itasca_case_list(
        action: Annotated[str, Field(description="Action: 'list' (registered workspace cases), 'catalog_browse' or 'catalog_query' (460 official example cases).")] = "list",
        software: Annotated[str, Field(description="Target software bucket for catalog actions: 'pfc', 'flac', '3dec', '_common', or 'coupling'.")] = "pfc",
        query: Annotated[str, Field(description="Keyword query when action='catalog_query' (supports optional bucket:<name>).")] = "",
        path: Annotated[str, Field(description="Optional bucket/case path when action='catalog_browse'.")] = "",
        limit: Annotated[int, Field(ge=1, le=50, description="Maximum number of results when action='catalog_query'.")] = 10,
    ) -> dict:
        """List registered workspace cases (action='list') or browse/query the 460 official Itasca example cases.

        - action='list' (default): list registered workspace cases and entry scripts before gui_job/closeout.
        - action='catalog_browse': browse official example case buckets (pfc, flac, 3dec, _common, coupling; software, path).
        - action='catalog_query': search official example cases by keywords (software, query, limit).
        """
        if action in ("catalog_browse", "catalog_query"):
            from ..corpus import cases_query

            try:
                if action == "catalog_browse":
                    env = cases_query.browse(software, path or None, "9.0")
                    if isinstance(env, dict) and env.get("ok") and isinstance(env.get("data"), dict):
                        summary = env["data"].setdefault("summary", {})
                        summary.setdefault("catalog_version", "9.0")
                    return env
                if not query.strip():
                    return build_error("invalid_query", "query is required when action='catalog_query'")
                entries, extras = cases_query.search(software, query, limit, "9.0")
                for e in entries:
                    e.setdefault("source", "cases")
                summary = {"count": len(entries), "catalog_version": "9.0", **extras}
                return build_ok({"source": "cases", "action": "query", "entries": entries, "summary": summary})
            except cases_query.CasesQueryError as exc:
                return exc.envelope
        entries = _co_call('catalog', catalog)
        return build_ok({
            'count': len(entries),
            'cases': [_case_summary(case_id, spec) for case_id, spec in sorted(entries.items())],
        })

    def _infer_closeout_product(
        case_id: str | None,
        case_dir: str | None,
        assertions: dict[str, Any] | None = None,
        warnings_out: list[str] | None = None,
    ) -> str:
        for key in ("product", "software"):
            val = str((assertions or {}).get(key) or "").strip().lower()
            if val in {"flac3d", "pfc3d", "pfc2d", "3dec", "udec"}:
                return val
        if case_id:
            try:
                spec = (_co_call('catalog', catalog) or {}).get(case_id) or {}
                prod = str(spec.get("product") or "").strip().lower()
                if prod in {"flac3d", "pfc3d", "pfc2d", "3dec", "udec"}:
                    return prod
            except Exception as exc:
                if warnings_out is not None:
                    warnings_out.append(f"catalog_lookup:{type(exc).__name__}: {exc}")
        if case_dir:
            cpath = Path(case_dir)
            sum_p = cpath / "outputs" / "results_summary.json"
            if sum_p.is_file():
                try:
                    sdata = json.loads(sum_p.read_text(encoding="utf-8"))
                    for key in ("product", "software"):
                        val = str(sdata.get(key) or "").strip().lower()
                        if val in {"flac3d", "pfc3d", "pfc2d", "3dec", "udec"}:
                            return val
                except Exception as exc:
                    if warnings_out is not None:
                        warnings_out.append(f"summary_product_parse:{type(exc).__name__}: {exc}")
            plots_p = cpath / "outputs" / "plots"
            if plots_p.is_dir():
                for ext, prod in ((".p3prj", "pfc3d"), (".f3prj", "flac3d"), (".p2prj", "pfc2d"), (".3dprj", "3dec")):
                    if any(plots_p.glob(f"*{ext}")):
                        return prod
        own = (_own_product() or "").strip().lower()
        return own if own in {"flac3d", "pfc3d", "pfc2d", "3dec", "udec"} else "unknown"

    def _emit_wb(case_id: str | None, case_dir: str | None, verdict: str, summary_text: str, assertions: dict[str, Any] | None, write_back: bool) -> list[dict[str, Any]]:
        co_warnings: list[str] = []
        inferred_prod = _infer_closeout_product(case_id, case_dir, assertions, warnings_out=co_warnings)
        if assertions is not None and "env_fingerprint" not in assertions:
            ef = collect_env_fingerprint(solver_product=inferred_prod)
            assertions["env_fingerprint"] = ef
            if case_dir:
                co_p = Path(case_dir) / "evidence" / "autoloop-closeout.json"
                if co_p.is_file():
                    try:
                        stamp_manifest_with_env(co_p, ef)
                    except Exception as exc:
                        co_warnings.append(f"stamp_manifest_env:{type(exc).__name__}: {exc}")
        if assertions is not None and co_warnings:
            assertions.setdefault("closeout_warnings", []).extend(co_warnings)
        req = CloseoutInput(
            case_id=case_id,
            case_dir=case_dir,
            product=inferred_prod,
            version="9.0",
            write_back=write_back,
        )
        receipts = _co_call('emit_closeout_writeback', emit_closeout_writeback, req, verdict=verdict, summary_text=summary_text, assertions=assertions)
        return [r.to_dict() if hasattr(r, "to_dict") else dict(r) for r in (receipts or [])]

    @mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=False, destructiveHint=False,
    idempotentHint=False, openWorldHint=False))
    def itasca_case_closeout(
        case_id: str | None = Field(
            default=None,
            description=(
                "Registered case id, e.g. softbonded. Use itasca_case_list to see "
                "every valid id with its entry scripts and work directory. Letters, "
                "digits, dot, underscore and hyphen only. Omit when passing case_dir."
            ),
        ),
        case_dir: str | None = Field(
            default=None,
            description=(
                "Optional absolute directory path for a custom or own-library case "
                "(e.g. D:\\ItascaRuns\\S03_...); validates outputs/results_summary.json, "
                "paired .png+.p3prj plots, and evidence/autoloop-closeout.json via closeout_own_case."
            ),
        ),
        write_back: bool = Field(
            default=True,
            description=(
                "Emit Block 5 bidirectional PASS/FAIL writeback receipts to patterns, errors, "
                "and evolution_runs (auto-skipped for unisolated pytest calls)."
            ),
        ),
        require_render_review: bool = Field(
            default=False,
            description="Require evidence/render-review.json even for minimal summaries (auto-enforced on full simulation summaries).",
        ),
    ) -> dict:
        """Reject incomplete image review, stale dual records or an open engine port.

        render-review.json must identify every current PNG by hash and record
        object, quantity, stage, SI unit, Chinese labels and official composition
        checks. The per-figure render budget (TTL) never accepts a wrong physical
        quantity or stage, and the cn/en pair must differ in bytes - a declared
        'chinese: true' is not proof that the figure carries any Chinese.

        On rejection the response carries next_actions naming the exact file to
        fix or entry to run.
        """
        if write_back:
            from ..code.dual_host_lock import DualHostLockConflict, assert_host_lock_available
            try:
                assert_host_lock_available(scope="case_closeout")
            except DualHostLockConflict as exc:
                return build_error("dual_host_lock_conflict", str(exc), {"case_id": case_id, "case_dir": case_dir})
        if case_dir:
            cdir = Path(case_dir)
            if not cdir.is_absolute():
                msg = f'case_dir must be an absolute path: {case_dir}'
                wb = _emit_wb(None, case_dir, 'FAIL', msg, None, write_back)
                return build_error(
                    'case_closeout_rejected',
                    msg,
                    None,
                    data={'accepted': False, 'writeback_receipts': wb, 'next_actions': ['Pass an existing absolute case directory path.']},
                )
            try:
                req_rev = require_render_review is True
                result = _co_call('closeout_own_case', closeout_own_case, cdir, require_render_review=req_rev)
                pp_rec = reconcile_plot_plan_with_disk(cdir)
                if pp_rec["has_plan"]:
                    result["plot_plan_reconciliation"] = pp_rec
                    if pp_rec["warnings"]:
                        result.setdefault("closeout_warnings", []).extend(pp_rec["warnings"])
                summary_p = cdir / 'outputs' / 'results_summary.json'
                s_data = json.loads(summary_p.read_text(encoding='utf-8'))
                if 'peak_stress_mpa' in s_data or 'crack_total' in s_data:
                    _validate_results_summary(summary_p)
                pkg = package_case_research_object(cdir, verdict='PASS', env_fingerprint=result.get('env_fingerprint'))
                if pkg.get('ok'):
                    result['ro_crate_path'] = pkg['ro_crate_path']
                    result['metrics_lock_path'] = pkg['metrics_lock_path']
                    result['metrics_lock_sha256'] = pkg['metrics_lock_sha256']
                wb = _emit_wb(None, str(cdir), 'PASS', f"Accepted own-case {cdir}: {result.get('png_count', 0)} PNGs.", result, write_back)
                return build_ok({
                    **result,
                    'writeback_receipts': wb,
                    'next_actions': ['Record the own-library case in ledger and archive final outputs.'],
                })
            except (OSError, ValueError) as exc:
                wb = _emit_wb(None, str(cdir), 'FAIL', str(exc), None, write_back)
                return build_error(
                    'case_closeout_rejected',
                    str(exc),
                    None,
                    data={'accepted': False, 'writeback_receipts': wb, 'next_actions': [str(exc)]},
                )
        if not _CASE_ID_PATTERN.fullmatch(case_id or ''):
            msg = 'case_id must contain only letters, digits, dot, underscore and hyphen'
            wb = _emit_wb(case_id, None, 'FAIL', msg, None, write_back)
            return build_error(
                'case_closeout_rejected',
                msg,
                {'valid_case_ids': _case_ids()},
                data={'accepted': False, 'writeback_receipts': wb, 'next_actions': [
                    'Pick a case_id from valid_case_ids, or call itasca_case_list for the entry scripts.',
                ]},
            )
        try:
            result = _co_call('closeout', closeout, case_id)
        except (OSError, ValueError, KeyError) as exc:
            message = str(exc)
            wb = _emit_wb(case_id, None, 'FAIL', message, None, write_back)
            return build_error(
                'case_closeout_rejected',
                message,
                None,
                data={'accepted': False, 'writeback_receipts': wb, 'next_actions': _next_actions_on_reject(message)},
            )
        wb = _emit_wb(case_id, None, 'PASS', f"Accepted registered case {case_id}.", result, write_back)
        return build_ok({
            **result,
            'writeback_receipts': wb,
            'next_actions': [
                'Record the case in the human note index and the machine ledger',
                'Move to the next case; do not re-run an accepted case',
            ],
        })





from .summary_aggregator import aggregate_case_summary as aggregate_case_summary


def reconcile_plot_plan_with_disk(case_dir: str | Path) -> dict[str, Any]:
    """Reconcile outputs/plot_plan.json against actual PNGs on disk, returning missing warnings."""
    cdir = Path(case_dir)
    plan_p = cdir / "outputs" / "plot_plan.json"
    if not plan_p.is_file():
        return {"has_plan": False, "planned": 0, "matched": 0, "missing": [], "warnings": []}
    try:
        from ..plot.plot_plan_executor import execute_plot_plan
        exec_res = execute_plot_plan(cdir, dry_run=False, write_receipt=False)
    except Exception as exc:
        return {
            "has_plan": True,
            "planned": 0,
            "matched": 0,
            "missing": [],
            "warnings": [f"plot_plan_reconcile_error:{type(exc).__name__}: {exc}"],
        }
    missing: list[str] = []
    warnings: list[str] = []
    matched = 0
    for rec in exec_res.get("receipts") or []:
        st = str(rec.get("status") or "")
        if st in ("existing", "rendered"):
            matched += 1
        else:
            fid = str(rec.get("figure_id") or "")
            tid = str(rec.get("template_id") or "")
            label = f"{fid}({tid})" if tid else fid
            missing.append(label)
            warnings.append(f"plot_plan_missing_figure:{label}: status={st}")
    return {
        "has_plan": True,
        "planned": int(exec_res.get("total_planned", 0)),
        "matched": matched,
        "missing": missing,
        "l1_planned_count": int(exec_res.get("l1_planned_count", 0)),
        "l1_delivered_count": int(exec_res.get("l1_delivered_count", 0)),
        "l1_missing_paper_figs": list(exec_res.get("l1_missing_paper_figs") or []),
        "l1_1to1_coverage_pct": float(exec_res.get("l1_1to1_coverage_pct", 100.0)),
        "warnings": warnings,
    }


def check_table2_stress_completeness(case_dir: str | Path) -> dict[str, Any]:
    """Verify phase2_summary.json includes Table 2 characteristic stresses (poisson_ratio, sigma_ci, sigma_cd)."""
    cdir = Path(case_dir)
    cands = [
        cdir / "outputs" / "sim" / "phase2_pfc3d" / "phase2_summary.json",
        cdir / "outputs" / "phase2_pfc3d" / "phase2_summary.json",
    ]
    p2_path = next((p for p in cands if p.is_file()), None)
    if p2_path is None:
        return {"checked": False, "missing_fields": [], "warnings": []}
    doc = json.loads(p2_path.read_text(encoding="utf-8"))
    conds = doc.get("conditions") or doc.get("cases")
    sample = conds[0] if isinstance(conds, list) and conds else (next(iter(conds.values())) if isinstance(conds, dict) and conds else {})
    missing: list[str] = []
    if isinstance(sample, dict):
        if "poisson_ratio" not in sample and "nu" not in sample:
            missing.append("poisson_ratio")
        if "sigma_ci_mpa" not in sample and "sigma_ci" not in sample:
            missing.append("sigma_ci_mpa")
        if "sigma_cd_mpa" not in sample and "sigma_cd" not in sample:
            missing.append("sigma_cd_mpa")
    warnings = [f"table2_missing_characteristic_stress:{m}" for m in missing]
    return {"checked": True, "summary_path": str(p2_path), "missing_fields": missing, "warnings": warnings}



def check_contour_curve_peak_consistency(
    case_dir: str | Path,
    *,
    max_rel_diff_pct: float = 10.0,
) -> dict[str, Any]:
    """Verify native contour colorbar peaks align with curve/summary peaks (blocks silent >10% mismatch)."""
    cdir = Path(case_dir)
    rr_p = cdir / "evidence" / "render-review.json"
    if not rr_p.is_file():
        return {"checked": False, "mismatches": [], "warnings": []}
    try:
        rr = json.loads(rr_p.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"checked": False, "mismatches": [], "warnings": [f"render_review_parse_error:{exc}"]}

    items = rr.get("peak_checks") or rr.get("contour_vs_curve") or []
    if not items and isinstance(rr.get("figures"), list):
        for fig in rr["figures"]:
            if isinstance(fig, dict) and fig.get("contour_peak") is not None and fig.get("curve_peak") is not None:
                items.append(fig)

    mismatches: list[dict[str, Any]] = []
    warnings: list[str] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        c_val = it.get("contour_peak")
        s_val = it.get("curve_peak")
        if c_val is None or s_val is None:
            continue
        cv, sv = float(c_val), float(s_val)
        denom = max(abs(sv), 1e-9)
        rel_pct = abs(cv - sv) / denom * 100.0
        if rel_pct > max_rel_diff_pct:
            label = str(it.get("figure") or it.get("name") or it.get("metric") or "contour")
            mismatches.append({
                "figure": label,
                "contour_peak": cv,
                "curve_peak": sv,
                "rel_diff_pct": round(rel_pct, 2),
            })
            warnings.append(
                f"contour_curve_peak_mismatch:{label}: contour={cv:.4g} vs curve={sv:.4g} (diff={rel_pct:.1f}% > {max_rel_diff_pct:.1f}%)"
            )
    return {"checked": True, "mismatches": mismatches, "warnings": warnings}


def run_closeout_bundle(req: CloseoutInput) -> CloseoutBundle:
    """Execute closeout assertions and emit Block 5 PASS/FAIL writeback receipts."""
    try:
        if req.case_dir:
            res = closeout_own_case(req.case_dir)
            pp_rec = reconcile_plot_plan_with_disk(req.case_dir)
            if pp_rec["has_plan"]:
                res["plot_plan_reconciliation"] = pp_rec
                if pp_rec["warnings"]:
                    res.setdefault("closeout_warnings", []).extend(pp_rec["warnings"])
            ef = collect_env_fingerprint(solver_product=req.product)
            res["env_fingerprint"] = ef
            pkg = package_case_research_object(req.case_dir, verdict="PASS", env_fingerprint=ef)
            if pkg.get("ok"):
                res["ro_crate_path"] = pkg["ro_crate_path"]
                res["metrics_lock_path"] = pkg["metrics_lock_path"]
                res["metrics_lock_sha256"] = pkg["metrics_lock_sha256"]
            gal_chk = evaluate_audit_gallery_closeout(req.case_dir, expected_case_id=req.case_id or None)
            if gal_chk.get("checked"):
                res["audit_gallery_check"] = gal_chk
                if gal_chk.get("vetoed"):
                    raise ValueError(f"Audit gallery gate vetoed closeout: {gal_chk['violations']}")
            receipt_p = str(Path(req.case_dir) / "evidence" / "autoloop-closeout.json")
            summary = f"Accepted own-case {req.case_dir}: {res.get('png_count', 0)} PNGs."
            wbs = emit_closeout_writeback(req, verdict="PASS", summary_text=summary, assertions=res)
            return CloseoutBundle(
                verdict="PASS",
                assertions=res,
                autoloop_closeout_json=receipt_p,
                writeback_receipts=wbs,
                next_actions=["Move to next case; do not re-run accepted case."],
            )
        if not req.case_id:
            raise ValueError("CloseoutInput requires case_id or case_dir.")
        res = closeout(req.case_id)
        summary = f"Accepted registered case {req.case_id}."
        wbs = emit_closeout_writeback(req, verdict="PASS", summary_text=summary, assertions=res)
        return CloseoutBundle(
            verdict="PASS",
            assertions=res,
            writeback_receipts=wbs,
            next_actions=["Record in human note & machine ledger."],
        )
    except Exception as exc:
        msg = str(exc)
        wbs = emit_closeout_writeback(req, verdict="FAIL", summary_text=msg)
        return CloseoutBundle(
            verdict="FAIL",
            assertions={"accepted": False, "error": msg},
            writeback_receipts=wbs,
            next_actions=_next_actions_on_reject(msg),
        )


def __getattr__(name: str):
    if name in LAZY_CLOSEOUT_MODULES:
        return importlib.import_module(f"..{name}", __package__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
