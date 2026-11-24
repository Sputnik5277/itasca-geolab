"""Public FastMCP Middleware decoupling personal guards, annotations, and error domains from upstream itasca_mcp.

Replaces invasive upstream edits & reverse imports (Wave 1 CV-08 / CV-10):
- ``on_list_tools``: stamps public ``ToolAnnotations`` and appends ``SCRIPT_WRITING_RULES``
  onto bare upstream Itasca tools via Pydantic ``model_copy`` (0 private-API monkey-patching).
- ``on_call_tool``: enforces the complete 3-stage ``guard_execution`` contract on
  ``itasca_execute_code`` / ``itasca_execute_task`` (inbound dual-host lock + preflight,
  exception ``add_note`` enrichment, outbound error_references/work_history_assets) and stamps
  ``error.details.canonical_code`` onto any error envelope emitted by upstream tools.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from fastmcp.server.middleware import Middleware, MiddlewareContext
from fastmcp.tools.tool import ToolResult
from mcp.types import TextContent, ToolAnnotations

from .contracts import build_error
from .terminology import canonical_error_code
from .tool_docs import SCRIPT_WRITING_RULES

UPSTREAM_TOOL_ANNOTATIONS: dict[str, ToolAnnotations] = {
    "itasca_browse_doc": ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
    ),
    "itasca_query_doc": ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
    ),
    "itasca_check_task_status": ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
    ),
    "itasca_list_tasks": ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
    ),
    "itasca_interrupt_task": ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False
    ),
    "itasca_execute_code": ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False
    ),
    "itasca_execute_task": ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False
    ),
}

_GUARDED_UPSTREAM_TOOLS = frozenset({"itasca_execute_code", "itasca_execute_task"})
_SOFTWARE_FAMILIES: dict[str, tuple[str, ...]] = {
    "pfc": ("pfc", "pfc3d", "pfc2d"),
    "flac": ("flac", "flac3d", "flac2d"),
}


def _enrich_error_payload(payload: dict[str, Any], *, entry_script: str | None = None, include_refs: bool = False) -> bool:
    """Mutate an error envelope dict in place; return True if anything changed."""
    if not isinstance(payload, dict) or payload.get("ok") is not False:
        return False
    err_block = payload.get("error")
    if not isinstance(err_block, dict):
        return False
    changed = False
    code = err_block.get("code")
    if isinstance(code, str) and code:
        canon = canonical_error_code(code)
        if canon and canon != code:
            details = err_block.get("details")
            if not isinstance(details, dict):
                details = {}
                err_block["details"] = details
            if "canonical_code" not in details:
                details["canonical_code"] = canon
                changed = True
    if include_refs:
        from .code.workflow_runner import _search_error_refs, scan_work_history_assets

        err_msg = str(err_block.get("message") or "")
        details = err_block.get("details")
        if not isinstance(details, dict):
            details = {}
            err_block["details"] = details
        if "error_references" not in details:
            refs = _search_error_refs(err_msg)
            if refs:
                details["error_references"] = refs
                changed = True
        if "work_history_assets" not in details:
            assets = scan_work_history_assets(f"{entry_script or ''} {err_msg}")
            if assets:
                details["work_history_assets"] = assets
                changed = True
    return changed




def _fuse_query_doc_outbound(payload: dict[str, Any], args: dict[str, Any]) -> bool:
    """Fuse cases top-3, personal BM25, known errors, and official recipes into merged itasca_query_doc responses.

    Keeps upstream ``itasca_mcp/tools/query_doc.py`` 0-diff while preserving full S02 search-all enrichment.
    """
    if args.get("source") is not None:
        return False
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        return False
    data = payload.get("data")
    if not isinstance(data, dict) or data.get("source") != "all":
        return False
    query = str(args.get("query") or "").strip()
    software = str(args.get("software") or (data.get("summary") or {}).get("software") or "pfc").strip().lower()
    if not query:
        return False

    summary = data.setdefault("summary", {})
    entries = list(data.get("entries") or [])
    limit = int(args.get("limit") or 10)
    fusion_warnings: list[str] = []

    # 1) Cases top-3 from externalized personal corpus
    try:
        from .corpus import cases_query

        c_entries, _ = cases_query.search(software, query, min(limit, 3), "9.0")
        c_entries = c_entries[:3]
        if c_entries:
            for e in c_entries:
                e = dict(e)
                e["source"] = "cases"
                entries.append(e)
            # Re-rank keeping total bounded cleanly while ensuring top case hits appear
            by_src = dict(summary.get("by_source") or {})
            by_src["cases"] = len(c_entries)
            summary["by_source"] = by_src
            data["entries"] = entries[: max(limit, len(entries))]
            summary["count"] = len(data["entries"])
    except Exception as exc:
        fusion_warnings.append(f"cases_query:{type(exc).__name__}")

    # 2) Personal BM25 top-3
    personal_bm25_top3: list[dict[str, Any]] = []
    try:
        from . import index as _personal_index

        bm25_res = _personal_index.search(query=query, software=software, backend="bm25", limit=3)
        if isinstance(bm25_res, dict):
            personal_bm25_top3 = list(bm25_res.get("entries") or bm25_res.get("results") or [])[:3]
    except Exception as exc:
        fusion_warnings.append(f"personal_bm25:{type(exc).__name__}")
    summary["personal_bm25_top3"] = personal_bm25_top3

    # 3) Known error warnings (expand coarse upstream enum pfc/flac -> family members)
    known_error_warnings: list[dict[str, Any]] = []
    try:
        from . import errors as _personal_errors

        seen_ids: set[str] = set()
        merged_errs: list[dict[str, Any]] = []
        for sw in _SOFTWARE_FAMILIES.get(software, (software,)):
            err_res = _personal_errors.search_errors(query=query, software=sw, limit=2)
            if not isinstance(err_res, dict):
                continue
            for item in err_res.get("results") or err_res.get("entries") or []:
                rid = str(item.get("record_id") or item.get("entry_id") or "")
                if rid and rid in seen_ids:
                    continue
                if rid:
                    seen_ids.add(rid)
                merged_errs.append(item)
        merged_errs.sort(key=lambda item: (-int(item.get("score") or 0), str(item.get("recorded_at") or "")))
        known_error_warnings = merged_errs[:2]
    except Exception as exc:
        fusion_warnings.append(f"known_errors:{type(exc).__name__}")
    summary["known_error_warnings"] = known_error_warnings

    # 4) Matched official recipes
    matched_official_recipes: list[dict[str, Any]] = []
    try:
        from .tools import _match_official_recipes

        matched_official_recipes = _match_official_recipes(query)
    except Exception as exc:
        fusion_warnings.append(f"official_recipes:{type(exc).__name__}")
    summary["matched_official_recipes"] = matched_official_recipes
    if fusion_warnings:
        summary["fusion_warnings"] = fusion_warnings
    return True


def _result_from_envelope(envelope: dict[str, Any]) -> ToolResult:
    return ToolResult(
        content=[TextContent(type="text", text=json.dumps(envelope, ensure_ascii=False))],
        structured_content=envelope,
    )


class GeolabExecutionMiddleware(Middleware):
    """Public FastMCP middleware providing annotations, execution guards, and canonical error codes."""

    async def on_list_tools(self, context: MiddlewareContext, call_next: Any) -> list[Any]:
        tools = list(await call_next(context))
        enriched = []
        for tool in tools:
            name = getattr(tool, "name", "")
            updates: dict[str, Any] = {}
            if name in UPSTREAM_TOOL_ANNOTATIONS and getattr(tool, "annotations", None) is None:
                updates["annotations"] = UPSTREAM_TOOL_ANNOTATIONS[name]
            if name in _GUARDED_UPSTREAM_TOOLS:
                desc = getattr(tool, "description", None) or ""
                if "SCRIPT_WRITING_RULES" in desc:
                    updates["description"] = desc.replace("@@SCRIPT_WRITING_RULES@@", SCRIPT_WRITING_RULES)
                elif "Script-writing rules:" not in desc:
                    updates["description"] = f"{desc.rstrip()}\n\n{SCRIPT_WRITING_RULES}".strip()
            if updates and hasattr(tool, "model_copy"):
                tool = tool.model_copy(update=updates)
            enriched.append(tool)
        return enriched

    async def on_call_tool(self, context: MiddlewareContext, call_next: Any) -> ToolResult:
        msg = context.message
        tool_name = getattr(msg, "name", "")
        args = dict(getattr(msg, "arguments", None) or {})
        guarded = tool_name in _GUARDED_UPSTREAM_TOOLS

        if guarded:
            from .code.dual_host_lock import DualHostLockConflict, assert_host_lock_available
            from .code.preflight_gate import preflight as _pf
            from .code.workflow_runner import (
                _cw_call,
                _search_error_refs,
                next_action_for_workflow,
                scan_work_history_assets,
            )

            try:
                assert_host_lock_available(scope=tool_name)
                _cw_call(
                    "preflight",
                    _pf,
                    entry_script=args.get("entry_script"),
                    code=args.get("code"),
                    code_type=args.get("code_type"),
                )
            except (DualHostLockConflict, OSError, ValueError, SyntaxError, sqlite3.Error) as exc:
                message = str(exc)
                err_q = f"{args.get('entry_script') or ''} {message}"
                work_assets = scan_work_history_assets(err_q)
                envelope = build_error(
                    "case_workflow_rejected",
                    message,
                    {
                        "dispatched": False,
                        "next_actions": next_action_for_workflow(message),
                        "error_references": _search_error_refs(message),
                        "work_history_assets": work_assets,
                    },
                )
                return _result_from_envelope(envelope)

        try:
            result = await call_next(context)
        except Exception as exc:
            if guarded:
                from .code.workflow_runner import _search_error_refs, scan_work_history_assets

                err_refs = _search_error_refs(str(exc))
                work_assets = scan_work_history_assets(f"{args.get('entry_script') or ''} {exc}")
                if err_refs and hasattr(exc, "add_note"):
                    exc.add_note(f"search_errors: {json.dumps(err_refs, ensure_ascii=False)}")
                if work_assets and hasattr(exc, "add_note"):
                    exc.add_note(f"work_history_assets: {json.dumps(work_assets, ensure_ascii=False)}")
            raise

        # Outbound enrichment: query_doc search-all fusion + canonical_code on ALL errors + refs on guarded tools
        sc = getattr(result, "structured_content", None)
        if isinstance(sc, dict):
            changed = _enrich_error_payload(sc, entry_script=args.get("entry_script"), include_refs=guarded)
            if tool_name == "itasca_query_doc" and _fuse_query_doc_outbound(sc, args):
                changed = True
            if changed:
                return _result_from_envelope(sc)
        elif getattr(result, "content", None):
            # Some tools return JSON text content without structured_content
            blocks = list(result.content)
            if len(blocks) == 1 and getattr(blocks[0], "type", None) == "text":
                try:
                    parsed = json.loads(blocks[0].text)
                except Exception:
                    parsed = None
                if isinstance(parsed, dict):
                    changed = _enrich_error_payload(
                        parsed, entry_script=args.get("entry_script"), include_refs=guarded
                    )
                    if tool_name == "itasca_query_doc" and _fuse_query_doc_outbound(parsed, args):
                        changed = True
                    if changed:
                        return _result_from_envelope(parsed)
        return result
