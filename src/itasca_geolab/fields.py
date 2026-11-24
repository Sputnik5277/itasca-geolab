"""Schema vocabulary shared by the personal-layer tools.

Upstream defines its enumerations as ``str`` Enums in ``itasca_mcp.utils``, so
the JSON Schema a client sees carries an ``enum`` and a wrong value is rejected
before the function body runs. The personal layer did not: fourteen parameters
accepted a bare ``str`` and spelled their legal values only in the description.
An agent that mis-spelled ``bm25`` or ``runtime_evidence`` got either a runtime
``ValueError`` wrapped as ``personal_*_failed`` or - worse - a silent zero-result
search, which reads as "the library does not know this" rather than "you asked
for something the library cannot match".

The enumerations below give the same behaviour upstream already has. They are
defined here rather than in ``utils`` because the values are personal-layer
vocabulary; upstream tools do not use them.
"""

from __future__ import annotations

from enum import Enum

__all__ = [
    "ERROR_TYPES",
    "EVIDENCE_STATUSES",
    "SEARCH_BACKENDS",
    "VERSION_CONFIDENCES",
    "VERSION_FAMILIES",
    "PERSONAL_SOFTWARE",
    "PATTERN_SOFTWARE",
    "ALL_SOFTWARE",
]


class _Choice(str, Enum):
    """A string enum whose members serialise as their value."""

    def __str__(self) -> str:  # pragma: no cover - cosmetic
        return self.value


class EvidenceStatus(_Choice):
    """How a recorded statement is backed.

    ``unknown`` is the honest default. ``runtime_evidence`` means the claim was
    observed by this machine's own run and must not be granted implicitly: the
    gate elsewhere refuses self-declared booleans, so a writer that defaults to
    the strongest claim would make every casual note look verified.
    """

    TUTORIAL_CLAIM = "tutorial_claim"
    RUNTIME_EVIDENCE = "runtime_evidence"
    SOURCE_CODE = "source_code"
    LEGACY_PATTERN = "legacy_pattern"
    UNKNOWN = "unknown"


class SearchBackend(_Choice):
    """Ranking backend. ``auto`` is the only value an agent should normally use."""

    AUTO = "auto"
    BM25 = "bm25"
    WEIGHTED = "weighted"


class VersionFamily(_Choice):
    """Itasca generation buckets used by the personal index."""

    LEGACY_5 = "legacy_5"
    GENERATION_6_7 = "generation_6_7"
    UNIFIED_9 = "unified_9"
    UNKNOWN = "unknown"


class VersionConfidence(_Choice):
    """How strict a version match must be."""

    ANY = "any"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ErrorType(_Choice):
    """Failure taxonomy for recorded errors."""

    ERROR = "error"
    TIMEOUT = "timeout"
    TERMINATED = "terminated"
    WARNING = "warning"


class PersonalSoftware(_Choice):
    """Products the personal knowledge layer indexes.

    ``pfc`` and ``flac`` are families that cover their 2D/3D builds; the
    concrete names are accepted too. UDEC is historical knowledge and stays
    opt-in everywhere.
    """

    PFC = "pfc"
    PFC2D = "pfc2d"
    PFC3D = "pfc3d"
    FLAC = "flac"
    FLAC3D = "flac3d"
    THREEDec = "3dec"
    UDEC = "udec"


class PatternSoftware(_Choice):
    """Products with a saved simulation-pattern library.

    ``pfc``/``flac`` are deliberately absent: the pattern library stores
    per-product files and has no family-level bucket.
    """

    PFC2D = "pfc2d"
    PFC3D = "pfc3d"
    FLAC3D = "flac3d"
    THREEDec = "3dec"
    UDEC = "udec"


# Frozen membership tuples for the validators that cannot take an Enum.
EVIDENCE_STATUSES = tuple(member.value for member in EvidenceStatus)
SEARCH_BACKENDS = tuple(member.value for member in SearchBackend)
VERSION_FAMILIES = tuple(member.value for member in VersionFamily)
VERSION_CONFIDENCES = tuple(member.value for member in VersionConfidence)
ERROR_TYPES = tuple(member.value for member in ErrorType)
PERSONAL_SOFTWARE = tuple(member.value for member in PersonalSoftware)
PATTERN_SOFTWARE = tuple(member.value for member in PatternSoftware)
ALL_SOFTWARE = tuple(member.value for member in PersonalSoftware)
