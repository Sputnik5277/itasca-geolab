"""P0-A JSON-shaped contracts; stdlib only, no storage or runtime access.

Adapters accept decoded JSON mappings. Unknown facts remain ``unknown``.
IDs supplied by a backend are opaque, not globally unique across backends.
Generated IDs describe the available identity evidence, never an old ID.
"""

from __future__ import annotations

from typing import Any

import re
from typing import Any, Literal, TypedDict

VersionMatch = Literal['not_requested', 'match', 'unknown', 'mismatch']


class SourceIds(TypedDict):
    """Exact old ID fields, old aliases, and separately labelled inferred links."""

    entry_id: Any
    record_id: Any
    id: Any
    aliases: list[Any]
    linked_ids: list[str]


class SourceScore(TypedDict):
    source: str
    backend: str
    value: Any


class Record(TypedDict):
    """Serializable dict returned by every adapter; raw is a detached copy.

    source_ids preserves exact supplied IDs (missing fields are None). aliases
    is the detached list of old aliases. linked_ids contains inferred legacy
    associations, not claims that those IDs occurred in the input. id_basis is
    supplied / associated / generated. No run_verified field is inferred.
    """

    id: str
    id_basis: str
    record_type: str
    title: str
    source_path: str
    software: str
    product_version: str
    dimension: Any
    version_basis: str
    confidence: Any
    evidence_status: Any
    scope: Any
    source_status: Any
    relations: list[Any]
    revision: Any
    updated_at: Any
    source_ids: SourceIds
    source_score: SourceScore
    raw: dict[str, Any]
    requested_version: str | None
    version_match: VersionMatch
    version_match_reason: str


def compare_version(record_version: str, requested_version: str | None) -> dict[str, Any]:
    """Return version comparison fields; reject nonnumeric request strings.

    Numeric components compare as integers (9.00 == 9.0). A shorter record
    cannot establish a longer requested version; absent precision is unknown.
    Values are retained verbatim, including leading zeroes and whitespace.
    """
    if requested_version is None:
        return dict(requested_version=None, version_match='not_requested',
                    version_match_reason='not_requested')
    if not isinstance(requested_version, str) or not re.fullmatch(
        r'[0-9]+(?:\.[0-9]+)*', requested_version.strip()
    ):
        raise ValueError('requested_version must be a numeric version string')
    wanted = tuple(int(p) for p in requested_version.strip().split('.'))
    state, reason = 'unknown', 'unknown_record_version'
    if re.fullmatch(r'[0-9]+(?:\.[0-9]+)*', record_version.strip()):
        actual = tuple(int(p) for p in record_version.strip().split('.'))
        common = min(len(actual), len(wanted))
        if actual[:common] != wanted[:common]:
            state, reason = 'mismatch', 'different_components'
        elif len(actual) < len(wanted):
            reason = 'insufficient_precision'
        else:
            state, reason = 'match', 'requested_components_match'
    return dict(requested_version=requested_version, version_match=state,
                version_match_reason=reason)


def build_error(
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Unidirectional personal wrapper over ``itasca_mcp.contracts.build_error``.

    Keeps ``error.code`` unchanged while publishing ``details.canonical_code``
    from ``itasca_geolab.terminology`` without modifying upstream contracts.py.
    """
    from itasca_mcp.contracts import build_error as _upstream_build_error
    from .terminology import canonical_error_code

    canonical = canonical_error_code(code)
    if canonical and canonical != code:
        merged = dict(details or {})
        merged.setdefault("canonical_code", canonical)
        details = merged
    return _upstream_build_error(code, message, details, **kwargs)


def build_ok(*args: Any, **kwargs: Any) -> dict[str, Any]:
    """Pass-through to ``itasca_mcp.contracts.build_ok``."""
    from itasca_mcp.contracts import build_ok as _upstream_build_ok

    return _upstream_build_ok(*args, **kwargs)

MAX_RESPONSE_CHARS = 8000


def build_docs_data(
    *,
    source: str,
    action: str,
    entries: list[dict[str, Any]],
    summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Local fallback matching upstream ``itasca_mcp.contracts.build_docs_data`` without hard-importing ``itasca_mcp``."""
    try:
        from itasca_mcp.contracts import build_docs_data as _upstream_build_docs_data
        return _upstream_build_docs_data(source=source, action=action, entries=entries, summary=summary)
    except ImportError:
        return {
            "source": source,
            "action": action,
            "entries": entries,
            "summary": summary or {},
        }

