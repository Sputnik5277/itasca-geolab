"""FastMCP tools for the local personal-knowledge layer."""

from __future__ import annotations

from typing import Any
from functools import lru_cache

from fastmcp import FastMCP
from pydantic import Field

from itasca_geolab.contracts import build_error, build_ok

from . import bm25
from .code_history import get_history, list_sessions, mark_best, save_code_version
from .errors import record_error, search_errors
from .fields import (
    ERROR_TYPES,
    EVIDENCE_STATUSES,
    PATTERN_SOFTWARE,
    PERSONAL_SOFTWARE,
    SEARCH_BACKENDS,
    VERSION_CONFIDENCES,
    VERSION_FAMILIES,
)
from .index import read_entry, reindex, record_experience, search
from .messages import TOOL_ERROR_MESSAGES
from .patterns import query_pattern, save_pattern
from .version_profiles import product_matrix, resolve_version_context

from mcp.types import ToolAnnotations


# Accepted product vocabularies, spelled out once so every tool can reuse them.
# Each tool narrows this to the values its store actually holds; the union is
# the safe set for a filter the caller leaves open.
_SOFTWARE_VALUES = ", ".join(sorted(PERSONAL_SOFTWARE))


def _fail(code: str, exc: Exception, **details: Any) -> dict[str, Any]:
    """Wrap a failure with a readable message instead of a raw exception.

    The layer used to pass ``str(exc)`` straight through, which gave callers a
    Python sentence and no sense of what to do next. The message table is keyed
    by code so adding an entry can never swallow a failure it does not name.

    ``details.cause`` carries the underlying reason. Several failures share one
    code - a bad enum, a blank query and a corrupted index all surface as
    ``personal_search_failed`` - and a single sentence for all three would be
    wrong for each. The table entry stays the actionable half; the cause is the
    specific half.
    """
    message = TOOL_ERROR_MESSAGES.get(code) or str(exc)
    # `cause` always survives, even when it is the only detail: a code whose
    # sentence covers every trigger still needs the specific reason attached,
    # and dropping it for a lone-cause failure made the common case worse.
    cause = details.pop("cause", None)
    if cause:
        details["cause"] = str(cause)
    return build_error(code, message, details or None)


def _choice(raw: str, allowed: tuple[str, ...], field: str) -> str:
    """Reject a value the description only spelled out.

    Without this, a mis-typed enum reached the store and either raised deep
    inside it or - worse for the filters - returned zero rows that read as
    "the library does not know this".
    """
    value = (raw or "").strip().casefold()
    if value not in allowed:
        raise ValueError(f"{field} must be one of: {', '.join(allowed)}")
    return value


@lru_cache(maxsize=1)
def _source_resolver():
    """Reuse the read-only catalog; the resolver rechecks catalog stat identity."""
    from .source_resolver import get_default_resolver
    return get_default_resolver()


_RECIPE_KEYWORD_ALIASES: dict[str, tuple[str, ...]] = {
    "arraystrength": ("arraystrength", "array", "strength", "球阵"),
    "bondedassembly": ("bondedassembly", "bonded", "assembly", "胶结成样"),
    "brazilian": ("brazilian", "splitting", "劈裂", "割理", "巴西", "cleat", "uts"),
    "buttress": ("buttress", "飞扶壁"),
    "fragmentation": ("fragmentation", "fragment", "破碎", "碎块"),
    "granulometry": ("granulometry", "sieve", "级配", "筛分"),
    "pullout": ("pullout", "拉拔", "锚"),
    "restitution": ("restitution", "rebound", "恢复系数"),
    "rockslide": ("rockslide", "slide", "滑坡", "岩崩"),
    "rocktesting": ("rocktesting", "ucs", "triaxial", "compression", "单轴", "三轴"),
    "rocktesting3d": ("rocktesting3d", "rocktesting", "ucs", "triaxial", "compression", "单轴", "三轴"),
    "shearpull": ("shearpull", "shear", "剪切"),
    "sleevedtriaxial": ("sleevedtriaxial", "sleeved", "sleeve", "membrane", "triaxial", "三轴", "柔性膜", "套筒", "dk06"),
    "slidingwedge": ("slidingwedge", "wedge", "楔形体", "滑块"),
    "softbonded": ("softbonded", "soft", "triaxial", "三轴", "软粘结"),
    "tunnelbbm": ("tunnelbbm", "tunnel", "bbm", "隧洞", "开挖"),
}

_BILINGUAL_QUERY_EXPANSIONS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("柔性膜", "套筒", "dk06", "dk.06"), ("sleevedtriaxial", "sleeved", "triaxial", "01_specimen_sleeve.dat")),
    (("sleeved", "membrane", "sleeve"), ("柔性膜", "套筒", "triaxial")),
    (("巴西劈裂", "劈裂", "割理"), ("brazilian", "splitting", "cleat")),
    (("brazilian", "cleat"), ("巴西劈裂", "劈裂", "割理")),
    (("冻融", "冻胀", "dk04"), ("freeze", "thaw", "twophase")),
    (("单轴",), ("uniaxial", "ucs")),
    (("三轴",), ("triaxial",)),
)


def _expand_bilingual_query(query: str) -> str:
    """Append paired Chinese/English keywords so single-language queries hit bilingual assets."""
    raw = (query or "").strip()
    low = raw.lower()
    additions: list[str] = []
    for triggers, targets in _BILINGUAL_QUERY_EXPANSIONS:
        if any(t in low for t in triggers):
            for tgt in targets:
                if tgt.lower() not in low and tgt not in additions:
                    additions.append(tgt)
    return (raw + " " + " ".join(additions)).strip() if additions else raw


def _match_official_recipes(query: str) -> list[dict[str, Any]]:
    """Scan official recipes and case_entrypoints modular_scripts with bilingual expansion."""
    import ast
    import json
    from pathlib import Path

    q_expanded = _expand_bilingual_query(query or "")
    q_lower = q_expanded.strip().lower()
    if not q_lower:
        return []
    tokens = [t for t in q_lower.replace("_", " ").replace("-", " ").split() if len(t) >= 2]
    base_dir = Path(__file__).resolve().parent
    recipes_dir = base_dir / "recipes"
    manifest_map: dict[str, Any] = {}
    manifest_path = base_dir / "case_entrypoints.json"
    if manifest_path.is_file():
        try:
            manifest_map = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            manifest_map = {}
    if not recipes_dir.is_dir():
        return []
    matches: list[dict[str, Any]] = []
    for py_path in sorted(recipes_dir.glob("*.py")):
        stem = py_path.stem
        if stem in {"__init__", "common"}:
            continue
        doc = ""
        try:
            tree = ast.parse(py_path.read_text(encoding="utf-8", errors="replace"))
            doc = (ast.get_docstring(tree) or "").splitlines()[0] if ast.get_docstring(tree) else ""
        except Exception:
            doc = ""
        entry = manifest_map.get(stem) or {}
        aliases = _RECIPE_KEYWORD_ALIASES.get(stem, (stem,))
        extra_aliases = tuple(entry.get("aliases") or ())
        haystack = f"{stem} {' '.join(aliases)} {' '.join(extra_aliases)} {doc}".lower()
        hit = (
            stem in q_lower
            or any(alias.lower() in q_lower for alias in (*aliases, *extra_aliases))
            or any(tok in haystack for tok in tokens if len(tok) >= 3)
        )
        if hit:
            item: dict[str, Any] = {
                "case_id": stem,
                "module": f"itasca_geolab.recipes.{stem}",
                "path": str(py_path),
                "summary": doc or f"{stem} official case recipe",
            }
            if entry.get("modular_scripts"):
                item["modular_scripts"] = list(entry["modular_scripts"])
            matches.append(item)
    return matches


def register(mcp: FastMCP) -> None:
    """Register personal knowledge tools without touching upstream tools."""

    @mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=False))
    def itasca_personal_source_files(
        source_id: str | None = Field(None, description="Declared source/group ID, such as R01. At least one selector is required."),
        entry_id: str | None = Field(None, description="Existing index identity to list explicitly associated source files; ambiguous matches remain a list."),
        asset_id: str | None = Field(None, description="P1-A asset identity. Does not search or modify the formal index."),
        limit: int = Field(5, ge=1, le=20, description="Maximum compact file summaries in this page."),
        offset: int = Field(0, ge=0, description="Pagination offset."),
    ) -> dict[str, Any]:
        """List declared originals, dependencies and variants from the detached source catalog.

        File read permissions are manifest-specific and do not expand scanning
        roots. Registration and static dependency declarations are not runtime
        or scientific validation. Existing search/read tools remain unchanged.
        """
        try:
            data = _source_resolver().list_files(source_id=source_id, entry_id=entry_id,
                asset_id=asset_id, limit=limit, offset=offset)
            status = data.get("status", "failed")
            if status not in {"ok", "partial"}:
                return build_error("personal_source_" + status,
                    "Source selection could not be completed; inspect data.", data=data)
            return build_ok(data)
        except Exception as exc:
            return _fail("personal_source_files_failed", exc, cause=exc)

    @mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=False))
    def itasca_personal_source_read(
        source_file_id: str = Field(..., min_length=1, description="Exact source_file_id returned by source_files; arbitrary paths are not accepted."),
        start_line: int = Field(1, ge=1, description="First original source line, one-based."),
        line_count: int = Field(100, ge=1, le=200, description="Maximum original lines; byte and response budgets can further limit output."),
    ) -> dict[str, Any]:
        """Read a specifically declared text file with original lines and provenance.

        Never executes code, follows arbitrary paths, reindexes, or writes.
        Missing, changed, denied and binary sources return explicit states.
        """
        try:
            data = _source_resolver().read_source(source_file_id=source_file_id,
                start_line=start_line, line_count=line_count)
            status = data.get("status", "failed")
            if status not in {"ok", "partial"}:
                return build_error("personal_source_" + status,
                    "Source read could not be completed; inspect data.", data=data)
            return build_ok(data)
        except Exception as exc:
            return _fail("personal_source_read_failed", exc, cause=exc)

    @mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=False))
    def itasca_personal_task_context(
        query: str = Field(..., min_length=1, description="Simulation task or research keywords, such as triaxial or 三轴."),
        software: str | None = Field(None, description="Optional product: pfc, pfc2d, pfc3d, flac/flac3d, 3dec, or udec."),
        product_version: str | None = Field(None, description="Numeric product version; unknown and other versions remain separate reference sections."),
        dimension: str | None = Field(None, description="Optional 2d or 3d constraint; unknown or incompatible evidence is reference only."),
        limit: int = Field(2, ge=1, le=3, description="Maximum summaries per version partition of each group; the global response budget may reduce returned items."),
        include_udec: bool = Field(False, description="Explicit opt-in to historical UDEC knowledge; does not enable UDEC execution."),
        backend: str = Field("auto", description="Existing search backend: auto, bm25, or weighted."),
    ) -> dict[str, Any]:
        """Collect read-only task references, materials, patterns, errors and code versions.

        Returns compact grouped summaries and read_ref values for
        itasca_personal_read. No GUI, model execution, saving or reindexing.
        Source-local scores are not a global ranking; partial failures and
        version/dimension uncertainty are explicit.
        """
        try:
            from .task_context import task_context
            from .case_workflow import match_own_library_templates, scan_work_history_assets

            expanded_query = _expand_bilingual_query(query)
            data = task_context(query=expanded_query, software=software,
                product_version=product_version, dimension=dimension, limit=limit,
                include_udec=include_udec, backend=backend)
            if isinstance(data, dict):
                data["matched_official_recipes"] = _match_official_recipes(expanded_query)
                data["matched_templates"] = match_own_library_templates(expanded_query)
                data["work_history_assets"] = scan_work_history_assets(expanded_query)
                try:
                    from .code.dual_host_lock import check_owner_lock
                    lk = check_owner_lock()
                    data["dual_host_lock"] = {
                        "locked": bool(lk.get("locked")),
                        "owner": lk.get("owner"),
                        "scope": lk.get("scope"),
                        "expired": bool(lk.get("expired")),
                    }
                except Exception:
                    data["dual_host_lock"] = {"locked": False, "owner": None, "scope": None, "expired": False}
                try:
                    from .bricks.tools import run_parity_bricks_action
                    bres = run_parity_bricks_action(action="search", query=expanded_query, limit=3)
                    raw_hits = ((bres or {}).get("data") or {}).get("results") or []
                    data["parity_bricks_top3"] = [
                        {"id": h.get("id"), "kind": h.get("kind"), "title": h.get("title")}
                        for h in raw_hits[:3] if isinstance(h, dict)
                    ]
                except Exception:
                    data["parity_bricks_top3"] = []
            if data.get("status") == "failed":
                return build_error("personal_task_context_sources_failed",
                    "All task-context sources failed; inspect source_status.", data=data)
            return build_ok(data)
        except Exception as exc:
            return _fail("personal_task_context_failed", exc, cause=exc)

    @mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=False))
    def itasca_personal_search(
        query: str = Field(
            ...,
            min_length=1,
            max_length=500,
            description=(
                "Keywords or a phrase, including Chinese text. Not empty: a blank query "
                "returns nothing and cannot tell \"no match\" from \"nothing asked\". "
                "Keep it short - a 10k-character query was measured at 29s."
            ),
        ),
        software: str | list[str] | None = Field(
            None,
            description=(
                f"Optional product filter: {_SOFTWARE_VALUES}. A list is allowed for the "
                "coupled-reading case (for example ['pfc3d', 'flac3d'] when a result only "
                "means something across products). 'pfc' covers pfc/pfc2d/pfc3d and 'flac' "
                "covers flac2d/flac3d. Pass it whenever you can: an unfiltered query scans "
                "every entry and is 10-90x slower than a filtered one."
            ),
        ),
        kind: str | None = Field(
            None,
            description=(
                "Optional entry kind filter: tutorial, case, or runtime-evidence. "
                "This is the entry's kind, not its evidence_status."
            ),
        ),
        evidence_status: str | None = Field(
            None,
            description=(
                "Optional evidence filter: " + ", ".join(EVIDENCE_STATUSES) + ". "
                "runtime_evidence means this machine observed the run; it is not "
                "scientific acceptance."
            ),
        ),
        product_version: str | None = Field(
            None,
            description="Optional exact version filter, such as 5.0, 5.2, 6.0, 7.0, or 9.0.",
        ),
        version_family: str | None = Field(
            None,
            description="Optional generation filter: " + ", ".join(VERSION_FAMILIES) + ".",
        ),
        include_unknown_version: bool | None = Field(
            None,
            description=(
                "Whether entries with unknown versions are included. Defaults to true for "
                "unversioned searches and false when an explicit version/family filter is used."
            ),
        ),
        prefer_version: str | None = Field(
            None,
            description=(
                "Optional tie-break preference. With a software filter and no version filter, "
                "9.0 is preferred but lower-version results are never silently excluded."
            ),
        ),
        min_version_confidence: str = Field(
            "any",
            description=(
                "Version-match strictness: " + ", ".join(VERSION_CONFIDENCES) + ". "
                "Use medium or high when exact version evidence is required."
            ),
        ),
        include_udec: bool = Field(False, description="UDEC is excluded by default from the unified execution knowledge path."),
        include_probes: bool = Field(False, description="Include explicit tool acceptance probes. Their runtime_evidence concerns tools, not scientific simulation."),
        backend: str = Field(
            "auto",
            description="Ranking backend: " + ", ".join(SEARCH_BACKENDS) + ". auto is the normal choice.",
        ),
        limit: int = Field(10, ge=1, le=50, description="Maximum number of results."),
    ) -> dict[str, Any]:
        """Search the user's own tutorials, cases, code and recorded runtime evidence.

        Separate from the official Itasca documentation tools
        (itasca_query_doc / itasca_browse_doc). Results carry a source path, an
        evidence status and a line basis; read the original with
        itasca_personal_read.

        This store does not hold the structured error library (use
        itasca_personal_search_errors), the simulation-pattern library (use
        itasca_personal_query_pattern) or code-history versions (use
        itasca_personal_code_history). Those grow only through their own writers.
        """
        try:
            if not query.strip():
                raise ValueError("query must not be empty or only whitespace")
            if evidence_status is not None:
                _choice(evidence_status, EVIDENCE_STATUSES, "evidence_status")
            if version_family is not None:
                _choice(version_family, VERSION_FAMILIES, "version_family")
            _choice(min_version_confidence, VERSION_CONFIDENCES, "min_version_confidence")
            _choice(backend, SEARCH_BACKENDS, "backend")
            return build_ok(
                search(
                    _expand_bilingual_query(query),
                    software=software,
                    kind=kind,
                    evidence_status=evidence_status,
                    product_version=product_version,
                    version_family=version_family,
                    include_unknown_version=include_unknown_version,
                    prefer_version=prefer_version,
                    min_version_confidence=min_version_confidence,
                    include_udec=include_udec,
                    include_probes=include_probes,
                    limit=limit,
                    backend=backend,
                )
            )
        except Exception as exc:
            return _fail("personal_search_failed", exc, cause=exc)

    @mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=False))
    def itasca_personal_read(
        entry_id: str | None = Field(
            None,
            description="Entry id from itasca_personal_search or itasca_personal_task_context.",
        ),
        path: str | None = Field(
            None,
            description="Absolute path under an approved knowledge root. Prefer entry_id when available.",
        ),
        source_file_id: str | None = Field(
            None,
            description=(
                "Catalog file id from itasca_personal_source_files. Accepting it here "
                "closes a broken promise: that tool used to hand back a read_ref this "
                "tool could not consume. Exactly one of entry_id, path or "
                "source_file_id is required."
            ),
        ),
        start_line: int = Field(1, ge=1, description="One-based first line."),
        line_count: int = Field(
            100, ge=1, le=200, description="Maximum number of lines to return."
        ),
    ) -> dict[str, Any]:
        """Read a source file, an indexed official DAT source, or an aggregate case.

        Text is returned with one-based line numbers. Images and binary assets
        return metadata only; binary bytes are never returned.

        Three selectors are accepted, matching the three read_ref shapes the
        other tools emit: ``entry_id`` for indexed entries, ``path`` for a file
        under an approved root, ``source_file_id`` for a catalog-declared source.
        Give exactly one.
        """
        given = [name for name, value in (("entry_id", entry_id), ("path", path),
                                          ("source_file_id", source_file_id)) if value]
        if len(given) != 1:
            reason = f"exactly one of entry_id, path or source_file_id is required; got {given or ['none']}"
            return _fail(
                "personal_read_failed",
                reason,
                cause=reason,
                selectors=given or ["none"],
                entry_id=entry_id,
                path=path,
                source_file_id=source_file_id,
            )
        try:
            if source_file_id is not None:
                data = _source_resolver().read_source(
                    source_file_id=source_file_id,
                    start_line=start_line,
                    line_count=line_count,
                )
                status = data.get("status", "failed")
                if status not in {"ok", "partial"}:
                    return build_error("personal_source_" + status,
                                       "Source read could not be completed; inspect data.", data=data)
                return build_ok(data)
            return build_ok(read_entry(entry_id=entry_id, path=path, start_line=start_line, line_count=line_count))
        except Exception as exc:
            return _fail("personal_read_failed", exc, cause=exc, entry_id=entry_id, path=path)

    @mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=False, destructiveHint=True,
    idempotentHint=False, openWorldHint=False))
    def itasca_personal_reindex(
        include_udec: bool = Field(
            False,
            description=(
                "Include historical UDEC entries in the personal index when true. "
                "Matches itasca_personal_search's default, so an entry indexed here "
                "is reachable by a default search."
            ),
        ),
        dry_run: bool = Field(
            True,
            description=(
                "Report the planned change without writing. Defaults to true: a real "
                "rebuild takes 90-110s and writes a full index backup on this machine."
            ),
        ),
    ) -> dict[str, Any]:
        """Incrementally refresh the unified personal-knowledge index.

        Only the fixed approved roots are scanned. Existing entries are kept,
        old sidecar paths are corrected, and a pre-write backup is created.

        Call dry_run=true first to see the counts. A full rebuild is slow and
        writes a large backup, so run it only when the user asks for one.
        """
        try:
            if not dry_run:
                from .code.dual_host_lock import assert_host_lock_available
                assert_host_lock_available(scope="personal_reindex")
            return build_ok(reindex(include_udec=include_udec, dry_run=dry_run))
        except Exception as exc:
            return _fail("personal_reindex_failed", exc, cause=exc)

    @mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=False, destructiveHint=True,
    idempotentHint=False, openWorldHint=False))
    def itasca_personal_record_experience(
        title: str = Field(..., description="Short human-readable title."),
        content: str = Field(..., description="Experience, result, failure, or recovery note to preserve."),
        software: str = Field("unknown", description=f"Product: {_SOFTWARE_VALUES}."),
        product_version: str = Field(
            "unknown",
            description=(
                "Itasca version if supported by evidence; otherwise unknown. "
                "Versions outside the supported range are rejected, not guessed."
            ),
        ),
        evidence_status: str = Field(
            "unknown",
            description=(
                "How this statement is backed: " + ", ".join(EVIDENCE_STATUSES) + ". "
                "Defaults to unknown on purpose - runtime_evidence means this machine "
                "observed the run and must be claimed explicitly."
            ),
        ),
        task_id: str | None = Field(None, description="Bridge task id (from itasca_execute_task) this result came from."),
        related_paths: list[str] = Field(default_factory=list, description="Approved-root source paths this note refers to."),
        tags: list[str] = Field(default_factory=list, description="Optional searchable tags."),
    ) -> dict[str, Any]:
        """Append a new immutable experience record and index it.

        The experience file uses a unique name and is opened with exclusive
        creation; an append-only JSONL log and a pre-write index backup are kept.
        Records cannot be edited or deleted through the tools - write a new one.

        Retrieval: itasca_personal_search. This store is not read by
        itasca_personal_search_errors, itasca_personal_query_pattern or
        itasca_personal_code_history.
        """
        try:
            _choice(evidence_status, EVIDENCE_STATUSES, "evidence_status")
            payload = record_experience(
                title=title,
                content=content,
                software=software,
                version=product_version,
                evidence_status=evidence_status,
                task_id=task_id,
                related_paths=related_paths,
                tags=tags,
            )
            bm25.invalidate()
            payload["reindex_status"] = {"mode": "incremental_upsert", "ok": True}
            return build_ok(payload)
        except Exception as exc:
            return _fail("personal_record_failed", exc, cause=exc)

    @mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=False))
    def itasca_personal_version_context(
        software: str = Field(
            ...,
            description=(
                "Product: pfc, pfc2d, pfc3d, flac, flac3d, 3dec, udec, mpoint, or massflow. "
                "Call this before itasca_browse_doc / itasca_query_doc to learn which "
                "documentation version this machine's install actually matches."
            ),
        ),
        requested_version: str | None = Field(
            None,
            description="Exact requested version, such as 5.2, 6.0, 7.0, or 9.0.",
        ),
        install_dir: str | None = Field(
            None,
            description="Optional absolute local installation directory to resolve without launching the product.",
        ),
        include_matrix: bool = Field(
            False,
            description="Include the static product/version investigation matrix.",
        ),
    ) -> dict[str, Any]:
        """Resolve product generation, local installation evidence, and execution contracts.

        This is a read-only compatibility resolver. It never starts a GUI,
        connects to a bridge, or treats a documented version as a live runtime
        version. Distinguish requested, resolved, fallback, and confidence.
        """
        try:
            payload = resolve_version_context(
                software,
                requested_version=requested_version,
                install_dir=install_dir,
            )
            if include_matrix:
                payload["product_matrix"] = product_matrix()
            return build_ok(payload)
        except Exception as exc:
            return _fail("personal_version_context_failed", exc,
                         software=software, requested_version=requested_version)

    @mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=False))
    def itasca_personal_search_errors(
        query: str = Field("", description="Keywords matched against symptom, cause, recovery, message, and code. Empty returns recent records."),
        software: str | None = Field(None, description=f"Optional product filter: {_SOFTWARE_VALUES}."),
        product_version: str | None = Field(None, description="Optional exact version filter, such as 5.2, 6.0, 7.0, or 9.0."),
        error_type: str | None = Field(None, description="Optional filter: " + ", ".join(ERROR_TYPES) + "."),
        limit: int = Field(10, ge=1, le=50, description="Maximum number of results."),
    ) -> dict[str, Any]:
        """Search structured known-error records before generating new code.

        Records carry symptom, cause, and recovery fields plus software and
        product version, and grow only through itasca_personal_record_error.

        An empty result is not evidence that the error is unknown: this library
        starts empty on this machine. The response carries
        ``library_empty: true`` in that case - check it before concluding, and
        fall back to itasca_personal_search for experience notes.
        """
        try:
            if error_type is not None:
                _choice(error_type, ERROR_TYPES, "error_type")
            return build_ok(
                search_errors(
                    query,
                    software=software,
                    product_version=product_version,
                    error_type=error_type,
                    limit=limit,
                )
            )
        except Exception as exc:
            return _fail("personal_search_errors_failed", exc, cause=exc)

    @mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=False, destructiveHint=True,
    idempotentHint=False, openWorldHint=False))
    def itasca_personal_record_error(
        title: str = Field(..., description="Short human-readable error title."),
        error_message: str = Field(..., description="The actual error message or trace."),
        software: str = Field("unknown", description=f"Product: {_SOFTWARE_VALUES}."),
        product_version: str = Field(
            "unknown",
            description="Itasca version if supported by evidence; otherwise unknown.",
        ),
        error_type: str = Field("error", description="Failure class: " + ", ".join(ERROR_TYPES) + "."),
        symptom: str = Field("", description="Observable symptom or failure pattern."),
        cause: str = Field("", description="Root cause once identified."),
        recovery: str = Field("", description="Working fix or recovery procedure."),
        code: str = Field("", description="The code or command snippet that triggered the error."),
        evidence_status: str = Field(
            "unknown",
            description=(
                "How this record is backed: " + ", ".join(EVIDENCE_STATUSES) + ". "
                "Defaults to unknown; runtime_evidence must be claimed explicitly."
            ),
        ),
        task_id: str | None = Field(None, description="Bridge task id (from itasca_execute_task) this error came from."),
        related_paths: list[str] = Field(default_factory=list, description="Approved-root source paths this record refers to."),
        tags: list[str] = Field(default_factory=list, description="Optional searchable tags."),
    ) -> dict[str, Any]:
        """Record one immutable structured error for future retrieval.

        Unrecognized versions are rejected instead of guessed; use unknown
        when no version evidence exists. Retrieval is
        itasca_personal_search_errors - this store is separate from
        itasca_personal_search's experience notes.
        """
        try:
            _choice(error_type, ERROR_TYPES, "error_type")
            _choice(evidence_status, EVIDENCE_STATUSES, "evidence_status")
            payload = record_error(
                title=title,
                error_message=error_message,
                software=software,
                product_version=product_version,
                error_type=error_type,
                symptom=symptom,
                cause=cause,
                recovery=recovery,
                code=code,
                evidence_status=evidence_status,
                task_id=task_id,
                related_paths=related_paths,
                tags=tags,
            )
            bm25.invalidate()
            payload["reindex_status"] = {"mode": "incremental_upsert", "ok": True}
            return build_ok(payload)
        except Exception as exc:
            return _fail("personal_error_record_failed", exc, cause=exc, title=title, software=software)

    @mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=False))
    def itasca_personal_code_history(
        session_id: str = Field(
            "",
            description=(
                "Session to inspect. Leave empty to list all sessions. Session ids are "
                "the ones passed to itasca_personal_save_code_version; Unicode is allowed."
            ),
        ),
        software: str | None = Field(None, description="Optional product hint when session names repeat."),
    ) -> dict[str, Any]:
        """Browse code-history sessions and their saved versions.

        Shows labels, timestamps, best-version markers, and file paths. Use
        itasca_personal_read on a version file path to view the code.
        """
        try:
            if not session_id.strip():
                sessions = list_sessions()
                return build_ok({"sessions": sessions, "count": len(sessions)})
            return build_ok(get_history(session_id, software))
        except Exception as exc:
            return _fail("personal_code_history_failed", exc,
                         session_id=session_id, software=software)

    @mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=False, destructiveHint=True,
    idempotentHint=False, openWorldHint=False))
    def itasca_personal_save_code_version(
        session_id: str = Field(..., description="Session name; created on first save. Unicode names are allowed."),
        code: str = Field(
            ...,
            description="Full code or command text to preserve (max 1,000,000 UTF-8 bytes, about 0.95 MiB).",
        ),
        software: str = Field("unknown", description=f"Product: {_SOFTWARE_VALUES}."),
        product_version: str = Field(
            "unknown",
            description="Itasca version if supported by evidence; otherwise unknown.",
        ),
        label: str | None = Field(None, description="Optional short label embedded in the filename."),
        notes: str = Field("", description="What changed in this version and why."),
        evidence_status: str = Field(
            "unknown",
            description=(
                "How this version is backed: " + ", ".join(EVIDENCE_STATUSES) + ". "
                "Defaults to unknown; runtime_evidence must be claimed explicitly."
            ),
        ),
        language: str = Field("python", description="Language: python, dat, or fish; picks the file extension and comment style."),
    ) -> dict[str, Any]:
        """Save a new immutable code version inside a history session.

        Files are never overwritten and never executed. The unified index is
        updated with a stable entry id that survives mark_best renames.
        Read a session back with itasca_personal_code_history.
        """
        try:
            _choice(evidence_status, EVIDENCE_STATUSES, "evidence_status")
            _choice(language, ("python", "dat", "fish"), "language")
            payload = save_code_version(
                session_id=session_id,
                code=code,
                software=software,
                product_version=product_version,
                label=label,
                notes=notes,
                evidence_status=evidence_status,
                language=language,
            )
            bm25.invalidate()
            payload["reindex_status"] = {"mode": "incremental_upsert", "ok": True}
            return build_ok(payload)
        except Exception as exc:
            return _fail("personal_save_code_version_failed", exc,
                         session_id=session_id, software=software)

    @mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=False, destructiveHint=True,
    idempotentHint=False, openWorldHint=False))
    def itasca_personal_mark_best(
        session_id: str = Field(..., description="Session containing the version."),
        version: int = Field(..., ge=1, description="Version number to mark as best."),
        software: str | None = Field(None, description="Optional product hint when session names repeat."),
    ) -> dict[str, Any]:
        """Mark one version as the best in a code-history session.

        Mirrors the legacy behavior: the best file gains a _best filename
        suffix, the previous marker is cleared, and the index entry follows.
        """
        try:
            return build_ok(mark_best(session_id, version, software))
        except Exception as exc:
            return _fail("personal_mark_best_failed", exc,
                         session_id=session_id, version=version)

    @mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=False))
    def itasca_personal_query_pattern(
        query: str | None = Field(None, description="Keyword search over pattern names, metadata, sections, and bodies; omitted with pattern omitted lists the library."),
        pattern: str | None = Field(None, description="Exact pattern name to load, e.g. pfc3d_ucs_error_fixes_2026."),
        software: str | None = Field(
            None,
            description="Optional product library filter: " + ", ".join(PATTERN_SOFTWARE) + ".",
        ),
        product_version: str | None = Field(None, description="Optional version filter such as 6.0, 7.0, or 9.0."),
        include_probes: bool = Field(False, description="Include tool acceptance probes in searches/lists; exact pattern loads remain available."),
        limit: int = Field(20, ge=1, le=50, description="Maximum number of search or list results."),
    ) -> dict[str, Any]:
        """Query the migrated simulation-pattern library (load / search / list).

        Preserves the legacy per-product experience contract: pattern names
        load full raw text, keyword search keeps the old scoring, and the
        library grows through save_pattern instead of source-tree writes.
        This is a separate store from itasca_personal_search.
        """
        try:
            if software is not None:
                _choice(software, PATTERN_SOFTWARE, "software")
            return build_ok(
                query_pattern(
                    query,
                    pattern,
                    software=software,
                    product_version=product_version,
                    include_probes=include_probes,
                    limit=limit,
                )
            )
        except Exception as exc:
            return _fail("personal_query_pattern_failed", exc,
                         pattern=pattern, software=software)

    @mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=False, destructiveHint=True,
    idempotentHint=False, openWorldHint=False))
    def itasca_personal_save_pattern(
        name: str = Field(..., description="Unique pattern name, alphanumeric + underscore, e.g. triaxial_coal_2026."),
        software: str = Field(
            ...,
            description="Product library to save into: " + ", ".join(PATTERN_SOFTWARE) + ".",
        ),
        sim_type: str = Field(..., description="Simulation type, e.g. uniaxial_compression, triaxial, tunnel_bbm."),
        material: str = Field(..., description="Material description, e.g. coal_rock_combined, sandstone."),
        model_setup: str = Field(..., description="Markdown describing domain, generation, and packing."),
        contact_models: str = Field(..., description="Markdown describing contact models and parameters."),
        loading_conditions: str = Field(..., description="Markdown describing loading, servo, and stop conditions."),
        common_issues: str = Field("", description="Optional Markdown of known issues and fixes."),
        parameter_reference: str = Field("", description="Optional Markdown of parameter ranges and notes."),
        product_version: str = Field(
            "unknown",
            description="Itasca version if supported by evidence; otherwise unknown.",
        ),
        evidence_status: str = Field(
            "unknown",
            description=(
                "How this pattern is backed: " + ", ".join(EVIDENCE_STATUSES) + ". "
                "Defaults to unknown; runtime_evidence must be claimed explicitly."
            ),
        ),
    ) -> dict[str, Any]:
        """Save one reusable simulation pattern after a verified run.

        Keeps the legacy save contract (fixed sections, overwrite allowed)
        while adding software, product_version, and evidence_status.
        Unrecognized versions are rejected instead of guessed.
        Read patterns back with itasca_personal_query_pattern.
        """
        try:
            _choice(software, PATTERN_SOFTWARE, "software")
            _choice(evidence_status, EVIDENCE_STATUSES, "evidence_status")
            payload = save_pattern(
                name=name,
                software=software,
                sim_type=sim_type,
                material=material,
                model_setup=model_setup,
                contact_models=contact_models,
                loading_conditions=loading_conditions,
                common_issues=common_issues,
                parameter_reference=parameter_reference,
                product_version=product_version,
                evidence_status=evidence_status,
            )
            bm25.invalidate()
            payload["reindex_status"] = {"mode": "incremental_upsert", "ok": True}
            return build_ok(payload)
        except Exception as exc:
            return _fail("personal_save_pattern_failed", exc,
                         name=name, software=software)
