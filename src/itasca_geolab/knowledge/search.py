"""Unified search & reading engine for Block 1 (Knowledge Engine)."""
from __future__ import annotations

import json
import sqlite3
import os
import re
import sys
from pathlib import Path
from typing import Any, Sequence

from .. import bm25
from ..config import DEFAULT_MAX_TEXT_BYTES, INDEX_PATH
from ..patterns import is_tool_probe
from ..version_profiles import (
    DEFAULT_VERSION_PREFERENCE,
    normalize_family_filter,
    normalize_version,
    version_family as classify_version_family,
    version_matches,
    version_preference_rank,
)
from .contracts import KnowledgeHit, KnowledgeQuery, KnowledgeResult
from .doc900_overlay import search_overlay
from .fts_store import get_entry_by_id, search_fts, stats as fts_stats
from .indexer import (
    _software_in_text,
    _title_from,
    _wanted_software_set,
    load_index,
    normalize_software,
    read_text,
)

def _query_terms(query: str) -> list[str]:
    """Tokens used for matched-term reporting and the weighted fallback.

    Delegates to bm25.query_terms so the two backends agree on what a query
    contains: that is where Chinese function words (怎么 / 如何 / 是否...) and
    single-character CJK tokens are dropped. Keeping a second, differently
    behaved tokenizer here meant a query could be reported as matching only
    its own full string while BM25 was actually scoring the content terms.
    """
    return bm25.query_terms(query)


def _line_for_index(text: str, needle: str, fallback: int = 1) -> int:
    position = text.casefold().find(needle.casefold())
    if position < 0:
        return fallback
    return text.count("\n", 0, position) + 1


def _snippet(text: str, needle: str, chars: int = 320) -> tuple[str, int]:
    lowered = text.casefold()
    position = lowered.find(needle.casefold())
    if position < 0:
        return text[:chars].strip(), 1
    start = max(0, position - chars // 3)
    end = min(len(text), position + len(needle) + chars)
    snippet = text[start:end].strip()
    return snippet, text.count("\n", 0, position) + 1


def search(
    query: str,
    *,
    software: str | Sequence[str] | None = None,
    kind: str | None = None,
    evidence_status: str | None = None,
    product_version: str | None = None,
    version_family: str | None = None,
    include_unknown_version: bool | None = None,
    prefer_version: str | None = None,
    min_version_confidence: str = "any",
    include_udec: bool = False,
    include_probes: bool = False,
    limit: int = 10,
    backend: str = "auto",
) -> dict[str, Any]:
    fts5_fast_err: str | None = None
    requested = (backend or "auto").casefold()
    if requested not in {"auto", "bm25", "weighted"}:
        raise ValueError("backend must be one of: auto, bm25, weighted")
    wanted_confidence = (min_version_confidence or "any").casefold()
    confidence_levels = {"none": 0, "unknown": 0, "low": 1, "medium": 2, "high": 3, "any": 0}
    if wanted_confidence not in confidence_levels:
        raise ValueError("min_version_confidence must be one of: any, low, medium, high")
    minimum_confidence = confidence_levels[wanted_confidence]
    idx_mod = sys.modules.get('itasca_geolab.index')
    _loader = getattr(idx_mod, 'load_index', load_index) if idx_mod is not None else load_index
    _idx_path = getattr(idx_mod, 'INDEX_PATH', INDEX_PATH) if idx_mod is not None else INDEX_PATH
    _is_live_default = (Path(_idx_path).resolve() == Path(INDEX_PATH).resolve()) and (_loader is load_index)
    if requested == "auto" and _is_live_default and query.strip():
        try:
            _st = fts_stats()
            _json_absent = not Path(_idx_path).is_file()
            if _st.get("exists") and (_st.get("count", 0) >= 50000 or _json_absent):
                wanted_sw_fast = _wanted_software_set(software)
                pref_v = normalize_version(prefer_version) if prefer_version else None
                if pref_v is None and wanted_sw_fast and not product_version and not version_family:
                    pref_v = DEFAULT_VERSION_PREFERENCE
                fts_rows = search_fts(
                    query,
                    softwares=wanted_sw_fast or None,
                    kind=(kind.casefold() if kind else None),
                    evidence_status=evidence_status,
                    product_version=product_version,
                    version_family=version_family,
                    include_unknown_version=include_unknown_version,
                    min_version_confidence=wanted_confidence,
                    prefer_version=pref_v,
                    exclude_udec=not include_udec,
                    exclude_probes=not include_probes,
                    limit=max(1, min(limit, 50)),
                )
                fast_entries: list[dict[str, Any]] = [
                    {
                        "id": str(fr.get("id") or ""),
                        "title": str(fr.get("title") or ""),
                        "software": str(fr.get("software") or "unknown"),
                        "version": str(fr.get("version") or "unknown"),
                        "version_family": str(fr.get("version_family") or classify_version_family(fr.get("version"))),
                        "version_confidence": str(fr.get("version_confidence") or ""),
                        "kind": str(fr.get("kind") or ""),
                        "collection": str(fr.get("collection") or "fts5"),
                        "evidence_status": str(fr.get("evidence_status") or "unknown"),
                        "path": str(fr.get("path") or ""),
                        "local_path": str(fr.get("path") or ""),
                        "score": float(fr.get("score") or 1.0),
                        "backend_source": "sqlite_fts5_unified",
                    }
                    for fr in fts_rows[: max(1, min(limit, 50))]
                ]
                return {
                    "source_type": "personal_knowledge",
                    "action": "search",
                    "query": query,
                    "backend": "sqlite_fts5_unified",
                    "entries": fast_entries,
                    "summary": {
                        "count": len(fast_entries),
                        "total_matches": len(fast_entries),
                        "backend_requested": requested,
                        "backend_used": "sqlite_fts5_unified",
                        "fts5_total_rows": _st["count"],
                        "fts5_merged": len(fast_entries),
                        "fts5_warning": None,
                        "hint": "Use itasca_personal_read with entry_id for source text and line numbers.",
                    },
                }
        except (OSError, sqlite3.Error) as exc:
            fts5_fast_err = f"{type(exc).__name__}: {exc}"
    document = _loader()
    entries = list(document.get("entries") or [])
    delta_path = _idx_path.parent / "records_delta_index.json"
    if delta_path.is_file():
        try:
            d_rows = json.loads(delta_path.read_text(encoding="utf-8")).get("entries") or []
            seen_ids = {str(e.get("id")) for e in entries if isinstance(e, dict)}
            for dr in d_rows:
                if isinstance(dr, dict) and str(dr.get("id")) not in seen_ids:
                    entries.append(dr)
                    seen_ids.add(str(dr.get("id")))
        except Exception:
            pass
    terms = _query_terms(query)
    wanted_software = _wanted_software_set(software)
    wanted_kind = kind.casefold() if kind else None
    wanted_evidence = evidence_status.casefold() if evidence_status else None
    wanted_version = normalize_version(product_version)
    wanted_family = normalize_family_filter(version_family)
    if include_unknown_version is None:
        include_unknown_version = wanted_family == "unknown" or not (wanted_version or wanted_family)
    preferred_version = normalize_version(prefer_version) if prefer_version else None
    if preferred_version is None and wanted_software and not wanted_version and not wanted_family:
        preferred_version = DEFAULT_VERSION_PREFERENCE

    candidates: list[tuple[int, dict[str, Any], str]] = []
    excluded_udec = 0
    excluded_probes = 0
    excluded_unknown_version = 0
    excluded_version_mismatch = 0
    excluded_low_confidence_version = 0
    for position, entry in enumerate(entries):
        if not include_probes and is_tool_probe(entry):
            excluded_probes += 1
            continue
        entry_software = _entry_software(entry)
        if not include_udec and entry_software == "udec":
            excluded_udec += 1
            continue
        if wanted_software and entry_software not in wanted_software:
            continue
        if wanted_kind and str(entry.get("kind") or "").casefold() != wanted_kind:
            continue
        if wanted_evidence and str(entry.get("evidence_status") or "").casefold() != wanted_evidence:
            continue
        entry_version = str(entry.get("version") or "unknown")
        entry_family = classify_version_family(entry_version)
        if entry_family == "unknown" and not include_unknown_version:
            excluded_unknown_version += 1
            continue
        if wanted_version and not version_matches(entry_version, wanted_version):
            excluded_version_mismatch += 1
            continue
        if wanted_family and entry_family != wanted_family:
            excluded_version_mismatch += 1
            continue
        entry_confidence = str(entry.get("version_confidence") or "").casefold()
        if minimum_confidence and confidence_levels.get(entry_confidence, 0) < minimum_confidence:
            excluded_low_confidence_version += 1
            continue
        candidates.append((position, entry, entry_software))

    used = "weighted"
    fallback_reason: str | None = None
    matches: list[dict[str, Any]] = []
    if requested in {"auto", "bm25"}:
        try:
            bm25_index = bm25.load_index(_idx_path)
        except Exception as exc:  # pragma: no cover - defensive
            bm25_index = None
            fallback_reason = f"bm25_index_unavailable: {exc}"
        if bm25_index is not None:
            scores = bm25_index.score(query)
            matches = _bm25_matches(candidates, scores, terms, query)
            used = "bm25"
    if not matches and requested in {"auto", "weighted"}:
        if requested == "auto" and fallback_reason is None:
            fallback_reason = "bm25_no_match"
        matches = _weighted_matches(candidates, terms, query)
        used = "weighted"
    elif requested == "bm25" and not matches:
        fallback_reason = "bm25_no_match"

    fts_merged = 0
    fts5_warning: str | None = fts5_fast_err
    if fts5_fast_err:
        fallback_reason = f"fts5_unavailable: {fts5_fast_err}" + (f"; {fallback_reason}" if fallback_reason else "")
    if requested in {"auto", "bm25"} and query.strip():
        try:
            sw_arg = next(iter(wanted_software)) if (wanted_software and len(wanted_software) == 1) else None
            fts_rows = search_fts(query, software=sw_arg, kind=wanted_kind, limit=max(1, min(limit, 25)))
            seen_ids = {str(m.get("id") or "") for m in matches}
            for fr in fts_rows:
                fid = str(fr.get("id") or "")
                if not fid or fid in seen_ids:
                    continue
                f_sw = str(fr.get("software") or "unknown").casefold()
                if not include_udec and f_sw == "udec":
                    continue
                if wanted_software and f_sw not in wanted_software:
                    continue
                if wanted_evidence and str(fr.get("evidence_status") or "").casefold() != wanted_evidence:
                    continue
                f_score = float(fr.get("score") or 0.0)
                if f_score <= 0.0:
                    f_score = round(12.0 / (1.0 + abs(float(fr.get("rank") or 0.0))), 4)
                matches.append({
                    "id": fid,
                    "title": str(fr.get("title") or fid),
                    "software": str(fr.get("software") or "unknown"),
                    "version": str(fr.get("version") or "unknown"),
                    "kind": str(fr.get("kind") or ""),
                    "collection": str(fr.get("collection") or "fts5"),
                    "evidence_status": str(fr.get("evidence_status") or "verified"),
                    "path": str(fr.get("path") or ""),
                    "local_path": str(fr.get("path") or ""),
                    "score": f_score,
                    "backend_source": "fts5_bm25",
                })
                seen_ids.add(fid)
                fts_merged += 1
        except (OSError, sqlite3.Error) as exc:
            fts5_warning = f"{type(exc).__name__}: {exc}"

    matches.sort(
        key=lambda item: (
            -float(item["score"]),
            version_preference_rank(str(item.get("version") or "unknown"), preferred_version),
            str(item["title"] or ""),
        )
    )
    result = matches[: max(1, min(limit, 50))]
    return {
        "source_type": "personal_knowledge",
        "action": "search",
        "query": query,
        "backend": used,
        "entries": result,
        "summary": {
            "count": len(result),
            "total_matches": len(matches),
            "excluded_udec": excluded_udec,
            "include_udec": include_udec,
            "include_probes": include_probes,
            "excluded_probes": excluded_probes,
            "software_filter": sorted(wanted_software) if wanted_software else None,
            "kind_filter": wanted_kind,
            "evidence_filter": wanted_evidence,
            "version_filter": wanted_version,
            "version_family_filter": wanted_family,
            "include_unknown_version": include_unknown_version,
            "preferred_version": preferred_version,
            "excluded_unknown_version": excluded_unknown_version,
            "excluded_version_mismatch": excluded_version_mismatch,
            "min_version_confidence": wanted_confidence,
            "excluded_low_confidence_version": excluded_low_confidence_version,
            "backend_requested": requested,
            "backend_used": used,
            "fallback_reason": fallback_reason,
            "candidate_entries": len(candidates),
            "fts5_merged": fts_merged,
            "fts5_warning": fts5_warning,
            "hint": "Use itasca_personal_read with entry_id for source text and line numbers.",
        },
    }


def _entry_software(entry: dict[str, Any]) -> str:
    stored = str(entry.get("software") or entry.get("product") or "")
    if stored:
        return _software_in_text(stored) or "unknown"
    return normalize_software(
        "",
        f"{entry.get('title') or ''}\n{entry.get('local_path') or ''}",
        str(entry.get("search_text") or ""),
    )


def _matched_terms(entry: dict[str, Any], terms: list[str]) -> list[str]:
    haystack = "\n".join(
        (
            str(entry.get("title") or "").casefold(),
            str(entry.get("local_path") or "").replace("\\", "/").casefold(),
            " ".join(str(tag) for tag in entry.get("tags") or []).casefold(),
            str(entry.get("search_text") or "").casefold(),
        )
    )
    return [term for term in terms if term in haystack]


def _snippet_for(entry: dict[str, Any], matched: list[str]) -> tuple[str, int]:
    indexed_text = str(entry.get("search_text") or "")
    indexed_parts = indexed_text.split("\n", 2)
    source_text = indexed_parts[2] if len(indexed_parts) == 3 else ""
    needle = next((term for term in matched if term in source_text.casefold()), matched[0] if matched else "")
    if source_text and needle and needle in source_text.casefold():
        return _snippet(source_text, needle)
    return _snippet(indexed_text, needle) if needle else (indexed_text[:320].strip(), 1)


def _match_record(
    entry: dict[str, Any],
    entry_software: str,
    matched: list[str],
    score: float,
    backend: str,
) -> dict[str, Any]:
    snippet, line_start = _snippet_for(entry, matched)
    version = str(entry.get("version") or "unknown")
    version_source = str(entry.get("version_source") or "")
    version_confidence = str(entry.get("version_confidence") or "")
    if not version_source:
        version_source = "legacy_index" if version != "unknown" else "unknown"
    if not version_confidence:
        version_confidence = "low" if version != "unknown" else "none"
    record = {
        "entry_id": entry.get("id"),
        "title": entry.get("title"),
        "source_path": entry.get("source_path") or entry.get("local_path"),
        "local_path": entry.get("local_path"),
        "software": entry_software,
        "version": version,
        "version_family": classify_version_family(version),
        "version_source": version_source,
        "version_confidence": version_confidence,
        "kind": entry.get("kind") or "unknown",
        "evidence_status": entry.get("evidence_status") or "unknown",
        "collection": entry.get("collection") or "unknown",
        "line_start": line_start,
        "line_basis": entry.get("line_basis") or "indexed_search_text",
        "snippet": snippet,
        "matched_terms": matched,
        "score": round(score, 4) if backend == "bm25" else record_score(score),
        "backend": backend,
        "legacy_case": entry.get("legacy_case"),
        "record_role": "tool_probe" if is_tool_probe(entry) else "knowledge",
        "evidence_scope": "tool_acceptance_only" if is_tool_probe(entry) else (entry.get("evidence_scope") or "as_recorded"),
    }
    if entry.get("source_read_mode"):
        record.update({
            "source_read_mode": entry["source_read_mode"],
            "source_status": entry.get("source_status", "unknown"),
            "read_ref": {"entry_id": entry.get("id"), "start_line": 1},
            "runtime_verified": False,
            "scientific_acceptance": False,
        })
    return record


def record_score(score: float) -> int:
    """Keep the historical integer score shape for the weighted backend."""
    return int(round(score))


def _weighted_matches(
    candidates: list[tuple[int, dict[str, Any], str]], terms: list[str], query: str
) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    lowered_query = query.casefold()
    for _position, entry, entry_software in candidates:
        local_path = str(entry.get("local_path") or "")
        title = str(entry.get("title") or "").casefold()
        basename = Path(local_path).name.casefold()
        path_text = local_path.replace("\\", "/").casefold()
        tag_text = " ".join(str(tag) for tag in entry.get("tags") or []).casefold()
        search_text = str(entry.get("search_text") or "").casefold()
        haystack = "\n".join((title, path_text, tag_text, search_text))
        matched = [term for term in terms if term in haystack]
        if not matched:
            continue
        score = 0.0
        for position, term in enumerate(matched):
            if term in basename:
                score += 22 if len(term) >= 5 and re.fullmatch(r"[a-z0-9_.:+-]+", term) else 14
                score += max(0, 3 - position)
            elif term in title:
                score += 8
            elif term in path_text:
                score += 4
            elif term in tag_text:
                score += 3
            else:
                score += 1
        if lowered_query in haystack:
            score += 25
        score += round(10 * len(matched) / max(1, len(terms)))
        if "/backups/" in f"/{path_text}" or "learning_backups" in path_text:
            score -= 35
        if "__pycache__" in path_text:
            score -= 50
        matches.append(_match_record(entry, entry_software, matched, score, "weighted"))
    return matches


def _bm25_matches(
    candidates: list[tuple[int, dict[str, Any], str]],
    scores: dict[int, float],
    terms: list[str],
    query: str,
) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    for position, entry, entry_software in candidates:
        score = scores.get(position)
        if not score or score <= 0:
            continue
        matched = _matched_terms(entry, terms)
        if not matched:
            matched = terms[:1]
        path_text = str(entry.get("local_path") or "").replace("\\", "/").casefold()
        if "/backups/" in f"/{path_text}" or "learning_backups" in path_text:
            score *= 0.4
        if "__pycache__" in path_text:
            score *= 0.2
        matches.append(_match_record(entry, entry_software, matched, score, "bm25"))
    return matches


def find_entry(entry_id: str) -> dict[str, Any] | None:
    try:
        hit = get_entry_by_id(entry_id)
        if hit is not None:
            return hit
    except (OSError, sqlite3.Error):
        pass
    idx_mod = sys.modules.get("itasca_geolab.index")
    idx_path = getattr(idx_mod, "INDEX_PATH", INDEX_PATH) if idx_mod is not None else INDEX_PATH
    if not Path(idx_path).is_file():
        return None
    for entry in load_index().get("entries", []):
        if str(entry.get("id")) == entry_id:
            return entry
    return None


def _case_entry_read(entry: dict[str, Any], start_line: int, line_count: int) -> dict[str, Any]:
    aggregate = Path(str(entry.get("local_path") or ""))
    resolved = validate_read_path(str(aggregate))
    data = json.loads(read_text(resolved))
    case_index = entry.get("case_index")
    cases = data.get("cases") if isinstance(data, dict) else data
    if not isinstance(cases, list) or not isinstance(case_index, int) or not 0 <= case_index < len(cases):
        raise ValueError("aggregate case entry does not contain a valid case_index")
    case = cases[case_index]
    text = json.dumps(case, ensure_ascii=False, indent=2)
    lines = text.splitlines()
    start = max(1, start_line)
    end = min(len(lines), start + max(1, line_count) - 1)
    excerpt = "\n".join(f"{number}: {lines[number - 1]}" for number in range(start, end + 1))
    return {
        "entry_id": entry.get("id"),
        "title": case.get("name") or entry.get("title"),
        "source_path": str(resolved),
        "line_basis": "aggregate_json_entry",
        "aggregate_path": str(resolved),
        "case_index": case_index,
        "line_start": start,
        "line_end": end,
        "total_lines": len(lines),
        "text": excerpt,
        "truncated": end < len(lines),
        "case": case,
    }


def _cap_batch_read(result: dict[str, Any]) -> dict[str, Any]:
    """Keep new source reads transport-bounded, including JSON escaping."""
    if len(json.dumps(result.get("provenance", {}), ensure_ascii=False)) > 2500:
        result["provenance"] = {"metadata_truncated": True,
                                "full_record_id": result.get("entry_id")}
    while len(json.dumps(result, ensure_ascii=False)) > 18000:
        text = result.get("text", "")
        if not text:
            raise ValueError("source metadata exceeds response budget")
        excess = len(json.dumps(result, ensure_ascii=False)) - 18000
        result["text"] = text[:max(0, len(text) - max(1, (excess + 1) // 2))]
        result["truncated"] = True
        result["response_limited"] = True
        result["line_end"] = ((result.get("line_start") or 1) + result["text"].count("\n")) if result["text"] else None
        if "segments" in result:
            returned = result["text"].count("\n") + 1 if result["text"] else 0
            segments = []
            for segment in result["segments"]:
                if segment["text_line_start"] > returned:
                    continue
                segment = dict(segment)
                segment["text_line_end"] = min(segment["text_line_end"], returned)
                segment["source_line_end"] = segment["source_line_start"] + segment["text_line_end"] - segment["text_line_start"]
                segments.append(segment)
            result["segments"] = segments
            result["next_start_line"] = result.get("excerpt_relative_start", 1) + returned
            result["line_start"] = segments[0]["source_line_start"] if len(segments) == 1 else None
            result["line_end"] = segments[0]["source_line_end"] if len(segments) == 1 else None
    return result


def _read_batch_entry(entry: dict[str, Any], start_line: int, line_count: int) -> dict[str, Any]:
    """Explicit batch source modes; never enlarge ordinary read/scan roots."""
    mode = entry.get("source_read_mode")
    start = max(1, start_line)
    count = min(200, max(1, line_count))
    if mode == "metadata_only":
        return _cap_batch_read({
            "entry_id": entry.get("id"), "title": entry.get("title"),
            "source_path": entry.get("local_path"), "line_basis": "indexed_metadata",
            "metadata_only": True, "binary": not bool(entry.get("is_text")),
            "source_status": entry.get("source_status") or ("paused" if entry.get("paused") else entry.get("read_status", "metadata_only")),
            "verified_current_file": False, "text": "",
            "provenance": entry.get("source_provenance", entry.get("d01_provenance", {})),
            "message": "Recorded metadata only; no original file was opened.",
        })
    if mode == "indexed_excerpt":
        basis = entry.get("excerpt_line_basis", "retained_report")
        if basis not in {"retained_report", "retained_source_file"}:
            raise ValueError("invalid retained excerpt line basis")
        excerpt = entry.get("source_excerpt")
        base_line = entry.get("excerpt_start_line", 1)
        if not isinstance(excerpt, str) or type(base_line) is not int or base_line < 1:
            raise ValueError("invalid retained-report excerpt")
        pieces = entry.get("source_excerpts") or [{"source_excerpt": excerpt,
                   "report_start_line": base_line,
                   "report_path": entry.get("report_path") or entry.get("local_path")}]
        mapped = []
        for piece_id, piece in enumerate(pieces):
            if (not isinstance(piece, dict) or not isinstance(piece.get("source_excerpt"), str)
                    or type(piece.get("report_start_line")) is not int or piece["report_start_line"] < 1):
                raise ValueError("invalid retained report segment")
            mapped.extend((piece_id, piece["report_start_line"] + offset, line)
                          for offset, line in enumerate(piece["source_excerpt"].splitlines()))
        selected = mapped[start - 1:start - 1 + count]
        out = []
        segments = []
        used = 0
        char_limited = False
        for piece_id, n, text in selected:
            if segments and segments[-1]["piece_id"] != piece_id and len(segments) >= 8:
                char_limited = True
                break
            line = f"{n}: {text}"
            available = 16000 - used - (1 if out else 0)
            if available <= 0:
                char_limited = True
                break
            out.append(line[:available])
            piece = pieces[piece_id]
            if segments and segments[-1]["piece_id"] == piece_id:
                segments[-1].update(source_line_end=n, text_line_end=len(out))
            else:
                original_range = piece.get("original_line_range")
                if len(json.dumps(original_range, ensure_ascii=False)) > 500:
                    original_range = {"summary": str(original_range)[:400], "metadata_truncated": True}
                segments.append({"piece_id": piece_id, "source_path": piece.get("report_path"),
                    "source_line_start": n, "source_line_end": n,
                    "text_line_start": len(out), "text_line_end": len(out),
                    "original_source": piece.get("original_source", entry.get("original_source")),
                    "original_line_range": original_range})
            used += len(out[-1]) + (1 if len(out) > 1 else 0)
            if len(line) > available:
                char_limited = True
                break
        return _cap_batch_read({
            "entry_id": entry.get("id"), "title": entry.get("title"),
            "source_path": entry.get("report_path") or entry.get("local_path"),
            "line_basis": basis, "line_start": segments[0]["source_line_start"] if len(segments) == 1 else None,
            "line_end": segments[0]["source_line_end"] if len(segments) == 1 else None,
            "excerpt_total_lines": len(mapped), "text": "\n".join(out), "segments": segments,
            "next_start_line": start + len(out),
            "excerpt_relative_start": start,
            "truncated": char_limited or start - 1 + len(out) < len(mapped),
            "request_limited": line_count > count,
            "original_file_opened": False,
            "provenance": entry.get("source_provenance", entry.get("d01_provenance", {})),
            "message": "Retained source-file snapshot; not a fresh file read." if basis == "retained_source_file" else "Retained investigation-report excerpt; not a fresh read of the original project/archive.",
        })
    if mode != "catalog_bound":
        raise ValueError("unknown batch source read mode")
    file_id = entry.get("source_file_id")
    path = entry.get("local_path")
    if not isinstance(file_id, str) or not file_id or not isinstance(path, str) or not Path(path).is_absolute():
        raise ValueError("batch source requires a declared file ID and absolute binding")
    from .source_resolver import get_default_resolver
    result = get_default_resolver().read_source(file_id, start_line=start, line_count=count)
    if result.get("status") not in {"ok", "partial"}:
        raise ValueError("source read failed: " + str(result.get("status")) + ": " + str(result.get("error", "")))
    actual = result.get("source_path")
    if not isinstance(actual, str) or os.path.normcase(os.path.abspath(actual)) != os.path.normcase(os.path.abspath(path)):
        raise ValueError("indexed source binding differs from catalog source")
    recorded_asset = (result.get("source") or {}).get("asset_id")
    if recorded_asset and entry.get("asset_id") and recorded_asset != entry["asset_id"]:
        raise ValueError("indexed asset binding differs from catalog source")
    return _cap_batch_read({**result, "entry_id": entry.get("id"), "title": entry.get("title"),
            "source_file_id": file_id, "request_limited": line_count > count,
            "truncated": any((result.get("truncation") or {}).values())})


def read_entry(
    *,
    entry_id: str | None = None,
    path: str | None = None,
    start_line: int = 1,
    line_count: int = 80,
) -> dict[str, Any]:
    entry = find_entry(entry_id) if entry_id else None
    if entry_id and entry is None:
        raise ValueError("entry_id was not found")
    if entry and entry.get("case_index") is not None:
        return _case_entry_read(entry, start_line, line_count)
    official_source = bool(entry and entry.get("collection") == "legacy-dat-index" and not path)
    if entry and not path and not official_source and entry.get("source_read_mode"):
        return _read_batch_entry(entry, start_line, line_count)
    raw_path = path or (entry.get("local_path") if entry else None)
    if not raw_path:
        raise ValueError("entry_id or path is required")
    resolved = legacy_dat_index.resolve_source_path(entry) if official_source else validate_read_path(str(raw_path))
    suffix = resolved.suffix.casefold()
    size = resolved.stat().st_size
    if suffix in IMAGE_EXTENSIONS or suffix not in TEXT_EXTENSIONS:
        return {
            "entry_id": entry.get("id") if entry else None,
            "title": entry.get("title") if entry else resolved.stem,
            "source_path": str(resolved),
            "binary": True,
            "size_bytes": size,
            "modified_at": datetime.fromtimestamp(resolved.stat().st_mtime).astimezone().isoformat(timespec="seconds"),
            "extension": suffix,
            "line_basis": "binary_metadata",
            "message": "Binary content is not returned; use the source path and metadata.",
        }
    text = read_text(resolved)
    lines = text.splitlines()
    start = max(1, start_line)
    end = min(len(lines), start + max(1, line_count) - 1)
    excerpt = "\n".join(f"{number}: {lines[number - 1]}" for number in range(start, end + 1))
    return {
        "entry_id": entry.get("id") if entry else None,
        "title": entry.get("title") if entry else _title_from(text, resolved),
        "source_path": str(resolved),
        "line_basis": "source_file",
        "index_source_path": entry.get("local_path") if official_source else None,
        "record_role": "tool_probe" if entry and is_tool_probe(entry) else "knowledge",
        "evidence_scope": "tool_acceptance_only" if entry and is_tool_probe(entry) else "as_recorded",
        "legacy_relative_path": (entry.get("legacy_case") or {}).get("legacy_relative_path") if official_source else None,
        "line_start": start,
        "line_end": end,
        "total_lines": len(lines),
        "text": excerpt,
        "truncated": end < len(lines),
    }


def search_knowledge(req: KnowledgeQuery) -> KnowledgeResult:
    """Typed Block 1 entrypoint uniting FTS5, personal index, and 9.0/UDEC local overlay."""
    raw = search(
        req.query,
        software=req.software,
        kind=req.kind,
        evidence_status=req.evidence_status,
        product_version=req.product_version,
        include_udec=req.include_udec,
        limit=req.limit,
        backend=req.backend,
    )
    if str(raw.get("backend") or "") == "sqlite_fts5_unified":
        fts_hits = []
    else:
        fts_hits = search_fts(
            req.query,
            softwares=_wanted_software_set(req.software) or None,
            kind=req.kind,
            evidence_status=req.evidence_status,
            product_version=req.product_version,
            exclude_udec=not req.include_udec,
            exclude_probes=True,
            limit=req.limit,
        )
    overlay = search_overlay(req.query, limit=min(5, req.limit)) if req.include_overlay_900 else []

    hits: list[KnowledgeHit] = []
    seen: set[str] = set()
    for item in raw.get("entries", []):
        eid = str(item.get("id") or "")
        seen.add(eid)
        hits.append(KnowledgeHit(
            id=eid,
            title=str(item.get("title") or ""),
            software=str(item.get("software") or "unknown"),
            version=str(item.get("version") or "unknown"),
            kind=str(item.get("kind") or ""),
            tier=str(item.get("collection") or "personal_knowledge"),
            score=float(item.get("score") or 0.0),
            path=str(item.get("path") or ""),
            snippet=str(item.get("snippet") or ""),
            evidence_status=str(item.get("evidence_status") or "unknown"),
        ))
    for fitem in fts_hits:
        eid = str(fitem.get("id") or "")
        if eid and eid not in seen:
            seen.add(eid)
            hits.append(KnowledgeHit(
                id=eid,
                title=str(fitem.get("title") or ""),
                software=str(fitem.get("software") or "unknown"),
                version=str(fitem.get("version") or "unknown"),
                kind=str(fitem.get("kind") or ""),
                tier=str(fitem.get("collection") or "fts5"),
                score=float(fitem.get("score") or 0.0),
                path=str(fitem.get("path") or ""),
                evidence_status=str(fitem.get("evidence_status") or "unknown"),
            ))
    citations = [h.path for h in hits if h.path] + [o["path"] for o in overlay if o.get("path")]
    return KnowledgeResult(
        query=req.query,
        backend=str(raw.get("backend") or "auto"),
        hits=hits[: req.limit],
        citations=citations,
        overlay_hits=overlay,
        summary=raw.get("summary") or {},
    )
