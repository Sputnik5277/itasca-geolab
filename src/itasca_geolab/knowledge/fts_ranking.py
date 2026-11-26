"""Authority-weighted reranking and snippet hygiene for SQLite FTS5 search hits."""
from __future__ import annotations

import re
from typing import Any

from ..version_profiles import normalize_version, version_preference_rank

COLLECTION_AUTHORITY_WEIGHT: dict[str, float] = {
    "installed-doc-900": 1.45,
    "geolab-fish-manual-9": 1.40,
    "upstream-official-9": 1.35,
    "geolab-verified-900-delta": 1.35,
    "geolab-official-overlay": 1.35,
    "pattern-records": 1.25,
    "error-records": 1.25,
    "parity_bricks": 1.25,
    "parity_bricks_errata": 1.25,
    "parity_bricks_contrast": 1.20,
    "experience-records": 1.15,
    "sim-patterns": 1.15,
    "obsidian-itasca": 1.10,
    "own-library": 1.05,
    "runtime-history": 0.20,
}

_WS_RE = re.compile(r"\s+")


def collection_authority_weight(collection: str | None) -> float:
    """Return ranking multiplier favoring verified 9.0 manuals/patterns over raw history noise."""
    key = (collection or "").strip().lower()
    if not key:
        return 1.0
    if key in COLLECTION_AUTHORITY_WEIGHT:
        return COLLECTION_AUTHORITY_WEIGHT[key]
    if key.startswith("source-catalog:"):
        return 0.90
    return 1.0


def clean_fts_snippet(raw: str | None, max_chars: int = 360) -> str:
    """Normalize FTS5 snippet whitespace while preserving readable syntax excerpts."""
    if not raw:
        return ""
    text = _WS_RE.sub(" ", str(raw)).strip()
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 3].rstrip() + "..."


def rerank_fts_hits(
    hits: list[dict[str, Any]],
    *,
    prefer_version: str | None = None,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Apply collection authority weighting and optional version preference, returning top `limit`."""
    if not hits:
        return []
    weighted: list[dict[str, Any]] = []
    for item in hits:
        copy = dict(item)
        base = float(copy.get("score") or 0.0)
        weight = collection_authority_weight(copy.get("collection"))
        copy["score"] = round(base * weight, 4)
        weighted.append(copy)
    if prefer_version:
        pref_norm = normalize_version(prefer_version)
        weighted.sort(
            key=lambda it: (
                -version_preference_rank(str(it.get("version") or ""), pref_norm),
                -float(it.get("score") or 0.0),
                str(it.get("id") or ""),
            )
        )
    else:
        weighted.sort(key=lambda it: (-float(it.get("score") or 0.0), str(it.get("id") or "")))
    return weighted[:limit]

_FTS_COMMON_STOP = frozenset({"the", "and", "for", "with", "on", "of", "in"})
_CJK_STOP_SPLIT_RE = re.compile(r"[的了和与在中对及下上是为]|怎么|如何|什么|进行|研究|分析|模拟")


def _extract_fts_tokens(raw: str) -> list[str]:
    out: list[str] = []
    for seg in re.findall(r"[a-zA-Z0-9_.+#-]+|[\u4e00-\u9fff]+", raw or ""):
        if re.fullmatch(r"[\u4e00-\u9fff]+", seg):
            for sub in _CJK_STOP_SPLIT_RE.split(seg):
                if len(sub) < 2:
                    continue
                if len(sub) <= 3:
                    out.append(sub)
                    if len(sub) == 3:
                        out.extend([sub[:2], sub[1:]])
                else:
                    out.extend(sub[i : i + 2] for i in range(0, len(sub) - 1, 2))
                    out.extend(sub[i : i + 2] for i in range(1, len(sub) - 1, 2))
        elif len(seg.strip("-")) >= 2:
            out.append(seg)
    return list(dict.fromkeys(out))[:24]


def _sanitize_fts_query(raw: str, *, mode: str = "or") -> str:
    tokens = _extract_fts_tokens(raw)
    if not tokens:
        return ""
    if mode == "and":
        return " AND ".join(f'"{t}"' for t in tokens[:6])
    distinct = [t for t in tokens if t.lower() not in _FTS_COMMON_STOP]
    return " OR ".join(f'"{t}"' for t in (distinct or tokens)[:20])
