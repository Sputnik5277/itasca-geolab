"""MCP tool facade for Theory-Simulation Parity Bricks (validate/search/compose/inspect/skeleton/sync)."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from ..code.rea151_linter import find_rea151_violations
from ..envelope_v2 import build_v2
from .engine import BrickRepository, compose_check, emit_skeleton, load_doc, validate_repository
from .fts_adapter import DEFAULT_PARITY_BRICKS_ROOT, sync_parity_bricks_to_fts
from .falsification import record_physics_falsification
from .promoter import promote_calibration_to_ppc
from ..code.slot_compiler import compile_five_slot_script
from .theory_workbench import run_theory_workbench


def _resolve_root(parity_bricks_root: str | None) -> Path:
    return Path(parity_bricks_root) if parity_bricks_root else DEFAULT_PARITY_BRICKS_ROOT


def _search_repo(
    repo: BrickRepository,
    *,
    query: str | None = None,
    kind: str | None = None,
    layer: str | None = None,
    limit: int = 12,
) -> list[dict[str, Any]]:
    q = (query or "").strip().lower()
    buckets: list[tuple[str, dict[str, tuple[Path, dict[str, Any]]]]] = [
        ("theory", repo.theory),
        ("sim", repo.sim),
        ("paper", repo.papers),
        ("composition", repo.compositions),
    ]
    hits: list[dict[str, Any]] = []
    for bkind, mapping in buckets:
        if kind and kind != bkind:
            continue
        for bid, (fp, doc) in sorted(mapping.items()):
            if layer and doc.get("layer") != layer:
                continue
            hay = " ".join(
                str(x)
                for x in [
                    bid,
                    doc.get("title", ""),
                    doc.get("family", ""),
                    doc.get("layer", ""),
                    doc.get("software", ""),
                    " ".join(doc.get("domain_tags") or []),
                    doc.get("summary_zh", ""),
                    doc.get("purpose", ""),
                ]
            ).lower()
            if q and not all(tok in hay for tok in q.split()):
                continue
            hits.append({
                "id": bid,
                "kind": bkind,
                "title": doc.get("title", ""),
                "layer": doc.get("layer"),
                "family": doc.get("family"),
                "software": doc.get("software") or doc.get("target_software"),
                "evidence_status": doc.get("evidence_status"),
                "path": str(fp),
            })
            if len(hits) >= limit:
                return hits
    return hits


def _inspect_paper_card(repo: BrickRepository, paper_id: str) -> dict[str, Any]:
    if paper_id not in repo.papers:
        raise KeyError(f"Unknown paper_id '{paper_id}'. Available: {sorted(repo.papers.keys())}")
    fp, doc = repo.papers[paper_id]
    params = doc.get("parameters") or {}
    grade_a = list(params.get("grade_A_direct") or [])
    grade_b = list(params.get("grade_B_derived") or [])
    grade_c = list(params.get("grade_C_missing_calibrate") or [])
    uncalibrated = [
        c for c in grade_c if str(c.get("status", "uncalibrated")).lower() == "uncalibrated"
    ]
    return {
        "paper_id": paper_id,
        "title": doc.get("title", ""),
        "path": str(fp),
        "evidence_status": doc.get("evidence_status"),
        "theory_bricks": list(doc.get("theory_bricks") or []),
        "sim_bricks": list(doc.get("sim_bricks") or []),
        "grade_a_count": len(grade_a),
        "grade_b_count": len(grade_b),
        "grade_c_total": len(grade_c),
        "grade_c_uncalibrated": uncalibrated,
        "production_blocked": len(uncalibrated) > 0,
        "calibration_policy": doc.get("calibration_policy"),
        "benchmark_figures": list(doc.get("benchmark_figures") or []),
    }


def run_parity_bricks_action(
    *,
    action: str,
    query: str | None = None,
    kind: str | None = None,
    layer: str | None = None,
    paper_id: str | None = None,
    composition_id: str | None = None,
    script_path: str | None = None,
    output_skeleton_path: str | None = None,
    parity_bricks_root: str | None = None,
    limit: int = 12,
    calibrated_slots: dict[str, float | int] | None = None,
    case_ref: str = "",
    verdict: str = "PASS",
    holdout_tested: bool = False,
    notes: str = "",
    falsification_spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    root = _resolve_root(parity_bricks_root)
    tool_name = "itasca_parity_bricks"
    if not root.exists():
        return build_v2(
            tool_name,
            ok=False,
            state="FAILED",
            error={"code": "parity_bricks_root_missing", "message": f"Parity bricks root not found: {root}"},
            next_actions=["Verify D:/CodexSidecars/itasca-mcp/own-library/parity-bricks or pass parity_bricks_root"],
        )

    if action == "validate":
        res = validate_repository(root)
        ok = res.get("status") == "PASS"
        return build_v2(
            tool_name,
            ok=ok,
            state="SUCCEEDED" if ok else "FAILED",
            data=res,
            error=None if ok else {"code": "parity_bricks_validation_failed", "message": f"{len(res.get('errors', []))} validation errors"},
            next_actions=[] if ok else ["Fix listed schema or analytical_checks errors in parity-bricks"],
        )

    if action == "sync_fts":
        count = sync_parity_bricks_to_fts(parity_bricks_root=root)
        return build_v2(
            tool_name,
            ok=True,
            state="SUCCEEDED",
            data={"synced_entries": count, "root": str(root)},
            next_actions=["Query synced bricks via itasca_personal_search"],
        )

    repo = BrickRepository(root)

    if action == "search":
        lim = max(1, min(int(limit), 50))
        hits = _search_repo(repo, query=query, kind=kind, layer=layer, limit=lim)
        fts5_warning: str | None = None
        if query and query.strip() and not layer:
            import sqlite3 as _sqlite3
            try:
                from ..knowledge.fts_store import search_fts
                seen_ids = {str(h.get("id") or "") for h in hits}
                for fr in search_fts(query, kind=kind, limit=lim):
                    fid = str(fr.get("id") or "")
                    if fid and fid not in seen_ids and fr.get("collection") in {"parity_bricks", "figure_templates", "code_capabilities"}:
                        hits.append({
                            "id": fid,
                            "kind": fr.get("kind"),
                            "title": fr.get("title"),
                            "software": fr.get("software"),
                            "evidence_status": fr.get("evidence_status"),
                            "path": fr.get("path"),
                            "source": "fts5_bm25",
                        })
                        seen_ids.add(fid)
                        if len(hits) >= lim:
                            break
            except (OSError, _sqlite3.Error) as exc:
                fts5_warning = f"{type(exc).__name__}: {exc}"
        data_out: dict[str, Any] = {"count": len(hits), "hits": hits[:lim], "root": str(root)}
        if fts5_warning:
            data_out["fts5_warning"] = fts5_warning
        return build_v2(
            tool_name,
            ok=True,
            state="SUCCEEDED",
            data=data_out,
            next_actions=["Call inspect_paper_card or compose_check on a returned ID"],
        )

    if action == "inspect_paper_card":
        if not paper_id:
            return build_v2(
                tool_name,
                ok=False,
                state="FAILED",
                error={"code": "missing_argument", "message": "paper_id is required for action='inspect_paper_card'"},
                next_actions=["Pass paper_id from action='search' with kind='paper'"],
            )
        try:
            info = _inspect_paper_card(repo, paper_id)
        except KeyError as exc:
            return build_v2(
                tool_name,
                ok=False,
                state="FAILED",
                error={"code": "unknown_paper_card", "message": str(exc)},
                next_actions=["List available paper cards with action='search', kind='paper'"],
            )
        next_acts = (
            ["Calibrate listed grade_c_uncalibrated slots via itasca_calibrate before run_mode=production"]
            if info["production_blocked"]
            else ["Proceed to action='compose_check' with matching composition_id"]
        )
        return build_v2(tool_name, ok=True, state="SUCCEEDED", data=info, next_actions=next_acts)

    if action in ("compose_check", "emit_skeleton"):
        if not composition_id:
            return build_v2(
                tool_name,
                ok=False,
                state="FAILED",
                error={"code": "missing_argument", "message": f"composition_id is required for action='{action}'"},
                next_actions=["List compositions with action='search', kind='composition'"],
            )
        if composition_id in repo.compositions:
            comp_doc = repo.compositions[composition_id][1]
        elif Path(composition_id).is_file():
            comp_doc = load_doc(Path(composition_id))
        else:
            return build_v2(
                tool_name,
                ok=False,
                state="FAILED",
                error={"code": "unknown_composition", "message": f"Unknown composition_id '{composition_id}'"},
                next_actions=["List compositions with action='search', kind='composition'"],
            )
        script_txt = Path(script_path).read_text(encoding="utf-8", errors="replace") if script_path else None
        res = compose_check(comp_doc, repo, script_text=script_txt)
        if action == "compose_check":
            ok = int(res.get("exit_code", 1)) == 0
            return build_v2(
                tool_name,
                ok=ok,
                state="SUCCEEDED" if ok else "FAILED",
                data=res,
                error=None if ok else {"code": "compose_check_failed", "message": f"exit_code={res.get('exit_code')}"},
                next_actions=["Resolve violations/grade_c_blockers before production run"] if not ok else ["Call emit_skeleton or proceed to preflight"],
            )
        # emit_skeleton
        if not output_skeleton_path:
            return build_v2(
                tool_name,
                ok=False,
                state="FAILED",
                error={"code": "missing_argument", "message": "output_skeleton_path is required for action='emit_skeleton'"},
                next_actions=["Pass an explicit target .p3dat path under a work directory"],
            )
        if int(res.get("exit_code", 1)) != 0:
            return build_v2(
                tool_name,
                ok=False,
                state="FAILED",
                data=res,
                error={"code": "compose_check_failed", "message": "Refusing to emit skeleton for invalid composition"},
                next_actions=["Fix composition violations or switch run_mode='calibration'"],
            )
        skel = emit_skeleton(comp_doc, repo)
        self_chk = compose_check(comp_doc, repo, script_text=skel)
        lint_crit = [v for v in find_rea151_violations(skel, filename=output_skeleton_path) if v.get("severity") == "CRITICAL"]
        if int(self_chk.get("exit_code", 1)) != 0 or lint_crit:
            return build_v2(
                tool_name,
                ok=False,
                state="FAILED",
                data={"compose_self_check": self_chk, "lint_critical": lint_crit},
                error={"code": "skeleton_self_check_failed", "message": "Generated skeleton failed compose or REA-151 gate"},
                next_actions=["Inspect template/brick snippets for antipatterns"],
            )
        out_p = Path(output_skeleton_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(skel, encoding="utf-8", newline="\n")
        sha = hashlib.sha256(skel.encode("utf-8")).hexdigest()
        return build_v2(
            tool_name,
            ok=True,
            state="SUCCEEDED",
            data={"output_skeleton_path": str(out_p), "sha256": sha, "bytes": len(skel.encode("utf-8")), "compose_self_check": self_chk},
            next_actions=["Review generated skeleton and run via itasca_gui_job or itasca_console_batch"],
        )

    if action == "promote_calibration":
        if not paper_id:
            return build_v2(
                tool_name,
                ok=False,
                state="FAILED",
                error={"code": "missing_paper_id", "message": "paper_id is required for action='promote_calibration'"},
                next_actions=["Pass paper_id='PPC-...' and calibrated_slots={slot: value}"],
            )
        res = promote_calibration_to_ppc(
            paper_id=paper_id,
            calibrated_slots=calibrated_slots or {},
            case_ref=case_ref or paper_id,
            verdict=verdict,
            holdout_tested=holdout_tested,
            notes=notes,
            parity_bricks_root=root,
        )
        ok = bool(res.get("ok"))
        return build_v2(
            tool_name,
            ok=ok,
            state="SUCCEEDED" if ok else "FAILED",
            data=res if ok else None,
            error=None if ok else {"code": str(res.get("status", "promote_failed")).lower(), "message": str(res.get("reason", "promotion failed"))},
            next_actions=["Run bricks.engine export-moc to refresh read-only MOC"] if ok else ["Verify verdict=='PASS' and physical_bounds"],
        )

    if action == "record_falsification":
        spec = falsification_spec or {}
        fid = str(spec.get("falsification_id") or paper_id or "UNNAMED")
        res = record_physics_falsification(
            fid,
            rejected_hypothesis=str(spec.get("rejected_hypothesis") or ""),
            counter_evidence=str(spec.get("counter_evidence") or ""),
            resolution=str(spec.get("resolution") or notes or ""),
            ppc_id=str(spec.get("ppc_id") or paper_id or ""),
            tb_id=str(spec.get("tb_id") or ""),
            case_ref=str(spec.get("case_ref") or case_ref or ""),
            software=str(spec.get("software") or "pfc3d"),
            parity_bricks_root=root,
        )
        ok = bool(res.get("ok"))
        return build_v2(
            tool_name, ok=ok, state="SUCCEEDED" if ok else "FAILED",
            data=res if ok else None,
            error=None if ok else {"code": str(res.get("status", "falsification_failed")).lower(), "message": str(res.get("reason", "failed"))},
        )

        return build_v2(
        tool_name,
        ok=False,
        state="FAILED",
        error={"code": "invalid_action", "message": f"Unsupported action '{action}'"},
        next_actions=["Use one of: validate, search, inspect_paper_card, compose_check, emit_skeleton, sync_fts, promote_calibration"],
    )


def register(mcp: FastMCP) -> None:
    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=False,
        )
    )
    def itasca_parity_bricks(
        action: Literal[
            "validate",
            "search",
            "inspect_paper_card",
            "compose_check",
            "emit_skeleton",
            "sync_fts",
            "promote_calibration",
            "record_falsification",
        ] = Field(
            ...,
            description="Operation: validate repo schemas/math, search bricks, inspect_paper_card Grade-A/B/C readiness, compose_check DAG/gates, emit_skeleton verified .p3dat, or sync_fts into knowledge_fts.",
        ),
        query: str | None = Field(
            None,
            description="action=search: space-separated keywords matched against brick IDs, titles, families, layers, and domain tags.",
        ),
        kind: Literal["theory", "sim", "paper", "composition"] | None = Field(
            None,
            description="action=search: optional filter by brick kind (theory, sim, paper, or composition).",
        ),
        layer: str | None = Field(
            None,
            description="action=search: optional Sim Brick layer filter (e.g. SB-GEN, SB-CON, SB-BC, SB-MON, SB-PLT).",
        ),
        paper_id: str | None = Field(
            None,
            description="action=inspect_paper_card: Paper Parity Card ID (e.g. PPC-2025-Song-DK06).",
        ),
        composition_id: str | None = Field(
            None,
            description="action=compose_check|emit_skeleton: Composition ID (e.g. COMP-M2-DAMAGED-FLEX-TRIAXIAL) or path to composition JSON.",
        ),
        script_path: str | None = Field(
            None,
            description="action=compose_check: optional path to a .p3dat/.p3fis script to check against mounted Sim Brick antipatterns.",
        ),
        output_skeleton_path: str | None = Field(
            None,
            description="action=emit_skeleton: target path to write the self-verified .p3dat skeleton file.",
        ),
        parity_bricks_root: str | None = Field(
            None,
            description="Optional override directory for the parity-bricks repository (defaults to own-library/parity-bricks).",
        ),
        limit: int = Field(
            12,
            description="action=search: maximum number of matching brick records to return (1..50).",
        ),
        calibrated_slots: dict[str, float | int] | None = Field(
            None,
            description="action=promote_calibration: mapping of verified Grade-C {slot: numeric_value} within physical_bounds.",
        ),
        case_ref: str = Field(
            "",
            description="action=promote_calibration: source case path or URN PID (converted via pid_resolver).",
        ),
        verdict: str = Field(
            "PASS",
            description="action=promote_calibration: closeout verdict; only 'PASS' is accepted.",
        ),
        holdout_tested: bool = Field(
            False,
            description="action=promote_calibration: whether calibrated parameters passed hold-out/out-of-sample verification.",
        ),
        notes: str = Field("", description="action=promote_calibration|record_falsification: summary or resolution notes."),
        falsification_spec: dict[str, Any] | None = Field(None, description="action=record_falsification: {falsification_id, ppc_id, tb_id, rejected_hypothesis, counter_evidence, resolution}."),
    ) -> dict[str, Any]:
        """Validate, search, inspect, compose, and promote verified calibrations on Theory-Simulation Parity Bricks."""
        return run_parity_bricks_action(
            action=action,
            query=query,
            kind=kind,
            layer=layer,
            paper_id=paper_id,
            composition_id=composition_id,
            script_path=script_path,
            output_skeleton_path=output_skeleton_path,
            parity_bricks_root=parity_bricks_root,
            limit=limit,
            calibrated_slots=calibrated_slots,
            case_ref=case_ref,
            verdict=verdict,
            holdout_tested=holdout_tested,
            notes=notes,
            falsification_spec=falsification_spec,
        )
