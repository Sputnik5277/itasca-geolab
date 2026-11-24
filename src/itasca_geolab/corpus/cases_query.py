"""Official example projects shipped with the install: browse by bucket, search by name.

The install carries 460 example projects under ``exe64/DataFiles2D`` / ``DataFiles3D``.
Each one is the composition an official figure is reproduced from: the project file
holds the plot definitions, so a case is the entry point to ``itasca_official_plots``.

The public ``cases`` source covers five buckets only (``pfc``, ``flac``, ``3dec``, ``_common``,
``coupling``: 443 projects). ``mpoint`` and ``massflow`` projects stay in the catalog data but
are outside the supported scope; asking for them is refused, never answered from another bucket.

Exposes ``browse(software, path, version)`` and ``search(software, query, limit, version)``
for the ``cases`` source of itasca_browse_doc / itasca_query_doc.
"""

from __future__ import annotations

import json
import pathlib
import re
from collections import Counter
from typing import Any

from itasca_geolab.contracts import MAX_RESPONSE_CHARS, build_error, build_ok

def build_docs_data(*, source: str, action: str, entries: list, summary: dict | None = None) -> dict:
    return {"source": source, "action": action, "entries": entries, "summary": summary or {}}

from itasca_geolab.corpus.cases import loader as cases

_ENGINES = ("pfc", "flac", "3dec")
_SHARED = ("_common", "coupling")
#: The only buckets the public ``cases`` source serves. Every public entry point (root listing,
#: browse, ``bucket:`` qualifiers, ``bucket:all``, hints, statistics) derives from this one tuple.
_BUCKETS = _ENGINES + _SHARED
#: Catalog buckets outside the supported scope (user decision, 2026-11-12). Their rows remain in the
#: catalog data; only the public cases entry points refuse them.
_EXCLUDED = ("mpoint", "massflow")
#: Selectors that are not buckets but are accepted after ``bucket:``.
_SPECIAL_SELECTORS = ("all",)

_BUCKET_TEXT = {
    "pfc": "Official PFC2D / PFC3D example projects.",
    "flac": "Official FLAC2D / FLAC3D example projects.",
    "3dec": "Official 3DEC example projects.",
    "_common": "Example projects shared by more than one product (COMMON2D / COMMON3D).",
    "coupling": "Example projects in which two products are coupled.",
}

PAGE_SIZE = 40
_PAGE_RE = re.compile(r"^page\s+(-?\d+)$", re.IGNORECASE)


class CasesQueryError(ValueError):
    """A cases query that must be refused; ``envelope`` is the structured error the tool returns.

    ``search`` returns ``(entries, extras)`` and has no error channel of its own, so a refusal travels
    as this exception and ``itasca_query_doc`` turns it back into the envelope. It never reaches a caller
    as an unhandled exception.
    """

    def __init__(self, envelope: dict[str, Any]) -> None:
        super().__init__(envelope["error"]["message"])
        self.envelope = envelope


def _buckets() -> dict[str, list[dict[str, Any]]]:
    """Cases grouped by public bucket. Buckets outside ``_BUCKETS`` never appear here."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for case in cases.list_cases():
        if case["software"] in _BUCKETS:
            grouped.setdefault(case["software"], []).append(case)
    return grouped


def _available_buckets() -> list[dict[str, Any]]:
    grouped = _buckets()
    return [{"name": name, "case_count": len(grouped.get(name, []))} for name in _BUCKETS]


def _unsupported_error(names: list[str], *, requested_software: str | None = None,
                       kind: str = "bucket") -> dict[str, Any]:
    """Refusal for a bucket that exists in the catalog but is outside the supported scope."""
    details: dict[str, Any] = {
        "unsupported_buckets": names,
        "available_buckets": _available_buckets(),
        "special_selectors": list(_SPECIAL_SELECTORS),
        "hint": (
            "The cases source covers only these buckets: " + ", ".join(_BUCKETS)
            + ". 'all' selects every one of them."
        ),
    }
    if requested_software is not None:
        details["requested_software"] = requested_software
    subject = (
        f"software '{requested_software}'" if kind == "software" else "bucket " + ", ".join(f"'{n}'" for n in names)
    )
    return build_error(
        "cases_bucket_unsupported",
        f"The cases source does not support {subject}; supported buckets: {', '.join(_BUCKETS)}.",
        details,
    )


def _unknown_bucket_error(invalid: list[str], *, unsupported: list[str] | None = None) -> dict[str, Any]:
    """Refusal for a bucket name the catalog does not have (an empty name counts as invalid)."""
    shown = ", ".join(repr(v) if v else "(empty)" for v in invalid)
    details: dict[str, Any] = {
        "invalid_values": invalid,
        "available_buckets": _available_buckets(),
        "special_selectors": list(_SPECIAL_SELECTORS),
        "hint": (
            "Use one of the listed buckets, or 'all' (written bucket:all) to select every one of them. "
            "Browse with an empty path to list every bucket with its counts."
        ),
    }
    if unsupported:
        details["unsupported_buckets"] = unsupported
    return build_error(
        "cases_bucket_not_found",
        f"No case bucket named {shown}; valid buckets: {', '.join(_BUCKETS)}, plus 'all'.",
        details,
    )


def _path_of(case: dict[str, Any]) -> str:
    return cases.get_unique_path(case)


def _listing_entry(case: dict[str, Any]) -> dict[str, Any]:
    return {
        "case_name": case["case_name"],
        "dimension": case["dimension"],
        "project_name": case["project_name"],
        "has_official_plots": bool(case.get("has_official_plots", case.get("hidden_plots_count"))),
        "plot_count": case.get("plot_count", case.get("hidden_plots_count", 0)),
        "path": _path_of(case),
    }


def _detail_entry(case: dict[str, Any]) -> dict[str, Any]:
    entry = {
        "case_name": case["case_name"],
        "software": case["software"],
        "product_label": case["product_label"],
        "dimension": case["dimension"],
        "project_name": case["project_name"],
        "project_path": case["project_path"],
        "project_bytes": case["project_bytes"],
        "prj_count": case["prj_count"],
        "has_official_plots": bool(case.get("has_official_plots", case.get("hidden_plots_count"))),
        "plot_count": case.get("plot_count", case.get("hidden_plots_count", 0)),
        "case_dir": case["case_dir"],
        "companion_files": case["companion_files"],
        "next": (
            f'itasca_official_plots(prj_path="{case["project_path"]}") decodes the official composition; '
            f"this project has {case.get('plot_count', case.get('hidden_plots_count', 0))} plot page(s)."
            if case.get("has_official_plots", case.get("hidden_plots_count")) else
            "This project stores no official plot page, so itasca_official_plots returns no plot for it."
        ),
    }
    if case.get("software_note"):
        entry["software_note"] = case["software_note"]
    return entry


def _bucket_entry(name: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    dimensions = Counter(row["dimension"] for row in rows)
    return {
        "name": name,
        "description": _BUCKET_TEXT.get(name, ""),
        "case_count": len(rows),
        "by_dimension": dict(sorted(dimensions.items())),
        "path": name,
    }


def browse(software: str, path: str | None, version: str) -> dict[str, Any]:
    del version
    if software in _EXCLUDED:
        return _unsupported_error([software], requested_software=software, kind="software")
    text = " ".join((path or "").split())
    if not text:
        return _browse_root()

    parts = text.split(" ", 1)
    bucket = parts[0].lower()
    remainder = parts[1] if len(parts) > 1 else ""

    grouped = _buckets()
    if bucket in _EXCLUDED:
        return _unsupported_error([bucket])
    if bucket not in grouped:
        return build_error(
            "cases_bucket_not_found",
            f"No case bucket named '{bucket}'.",
            {
                "invalid_values": [bucket],
                "available_buckets": _available_buckets(),
                "special_selectors": list(_SPECIAL_SELECTORS),
                "hint": "Browse with an empty path to list every bucket with its counts.",
            },
        )

    rows = sorted(grouped[bucket], key=lambda row: row["case_name"].lower())

    if remainder:
        # Check if remainder is pagination request
        page_match = _PAGE_RE.match(remainder)
        if page_match:
            total = len(rows)
            total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
            page = int(page_match.group(1))

            if page < 1 or page > total_pages:
                return build_error(
                    "cases_page_out_of_bounds",
                    f"Page {page} out of bounds for bucket '{bucket}' (valid pages: 1..{total_pages}).",
                    {"bucket": bucket, "page": page, "total_cases": total, "total_pages": total_pages},
                )
            start = (page - 1) * PAGE_SIZE
            end = min(total, start + PAGE_SIZE)
            entries = [_listing_entry(r) for r in rows[start:end]]
            summary = {
                "count": len(entries),
                "total": total,
                "page": page,
                "page_size": PAGE_SIZE,
                "total_pages": total_pages,
                "shown_range": [start + 1, end] if end >= start + 1 else [0, 0],
                "bucket": bucket,
                "catalog_version": "9.0",
            }
            if page < total_pages:
                summary["next_path"] = f"{bucket} page {page + 1}"
            return build_ok(build_docs_data(source="cases", action="browse", entries=entries, summary=summary))

        # 1. Exact unique path match (when case name is unique in bucket, _path_of(row) is f"{bucket} {name}")
        hit = next((row for row in rows if _path_of(row).lower() == f"{bucket} {remainder}".lower()), None)
        if hit is not None:
            return build_ok(build_docs_data(
                source="cases", action="browse", entries=[_detail_entry(hit)],
                summary={"count": 1, "bucket": bucket, "catalog_version": "9.0"},
            ))

        # 2. Match homonyms by case_name
        matches = [row for row in rows if row["case_name"].lower() == remainder.lower()]
        if len(matches) > 1:
            return build_error(
                "cases_homonym_conflict",
                f"Case name '{remainder}' in bucket '{bucket}' matches {len(matches)} cases. Please specify the unique path.",
                {
                    "bucket": bucket,
                    "case_name": remainder,
                    "candidates": [
                        {
                            "case_name": m["case_name"],
                            "dimension": m["dimension"],
                            "project_name": m["project_name"],
                            "path": _path_of(m),
                        }
                        for m in matches
                    ],
                },
            )
        elif len(matches) == 1:
            return build_ok(build_docs_data(
                source="cases", action="browse", entries=[_detail_entry(matches[0])],
                summary={"count": 1, "bucket": bucket, "catalog_version": "9.0"},
            ))

        # 3. Not found
        near = [
            {"case_name": row["case_name"], "path": _path_of(row)}
            for row in cases.search(remainder, limit=5)
            if row["software"] == bucket
        ]
        return build_error(
            "cases_case_not_found",
            f"'{bucket}' has no case matching '{remainder}'.",
            {
                "close_matches": near,
                "hint": "A case path is its exact unique path; use itasca_query_doc(source='cases') to match by keywords.",
            },
        )

    # First page listing
    total = len(rows)
    total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    start = 0
    end = min(total, PAGE_SIZE)
    entries = [_listing_entry(r) for r in rows[start:end]]
    summary = {
        "count": len(entries),
        "total": total,
        "page": 1,
        "page_size": PAGE_SIZE,
        "total_pages": total_pages,
        "shown_range": [1, end] if end >= 1 else [0, 0],
        "bucket": bucket,
        "catalog_version": "9.0",
    }
    if total_pages > 1:
        summary["next_path"] = f"{bucket} page 2"
        summary["hint"] = f"Listing paginated ({PAGE_SIZE} per page); use '{bucket} page N' or browse next_path."
    return build_ok(build_docs_data(source="cases", action="browse", entries=entries, summary=summary))


def _browse_root() -> dict[str, Any]:
    grouped = _buckets()
    entries = [_bucket_entry(name, grouped[name]) for name in _BUCKETS if name in grouped]
    return build_ok(build_docs_data(
        source="cases",
        action="browse",
        entries=entries,
        summary={
            "count": len(entries),
            "total_cases": sum(len(rows) for rows in grouped.values()),
            "bucket": "all",
            "catalog_version": "9.0",
            "note": (
                "Buckets are exact: an engine's listing holds only its own projects. "
                "_common and coupling carry material shared across products and keep their own path."
            ),
            "hint": "Browse any bucket name for its case list; a case's path is its unique path or name.",
        },
    ))


def search(software: str, query: str, limit: int, version: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Match cases by name inside the chosen buckets.

    ``bucket:<name>`` picks a bucket explicitly. An explicit bucket is never reinterpreted: an unknown or
    empty name, or one outside the supported scope, refuses the whole query (``CasesQueryError``) instead of
    falling back to the ``software`` bucket, and one bad qualifier is not rescued by a valid one next to it.
    """
    del version
    if software in _EXCLUDED:
        raise CasesQueryError(_unsupported_error([software], requested_software=software, kind="software"))
    raw_terms = [t for t in query.split() if t]
    if not raw_terms:
        return [], {"count": 0}

    qualifier_buckets: set[str] = set()
    filtered_terms: list[str] = []
    invalid: list[str] = []
    unsupported: list[str] = []
    for term in raw_terms:
        tl = term.lower()
        if tl.startswith("bucket:"):
            target = tl.split(":", 1)[1]
            if target in _SPECIAL_SELECTORS:
                qualifier_buckets.update(_BUCKETS)
            elif target in _BUCKETS:
                qualifier_buckets.add(target)
            elif target in _EXCLUDED:
                unsupported.append(target)
            else:
                invalid.append(term.split(":", 1)[1])
        elif tl in _SHARED:
            qualifier_buckets.add(tl)
        else:
            filtered_terms.append(tl)

    if invalid:
        raise CasesQueryError(_unknown_bucket_error(invalid, unsupported=unsupported or None))
    if unsupported:
        raise CasesQueryError(_unsupported_error(unsupported))

    if qualifier_buckets:
        target_buckets = qualifier_buckets
    else:
        target_buckets = {software}

    all_cases = []
    for b in target_buckets:
        all_cases.extend(cases.list_cases(software=b))

    scored: list[tuple[int, dict[str, Any]]] = []
    for case in all_cases:
        if not filtered_terms:
            # Qualifier-only search (e.g. query='_common' or 'bucket:_common')
            score = 1
        else:
            haystack = f'{case["case_name"]} {case["product_label"]} {case["project_name"]}'.lower()
            score = sum(1 for term in filtered_terms if term in haystack)
            if score < len(filtered_terms):
                continue
        scored.append((score, case))

    scored.sort(key=lambda pair: (-pair[0], pair[1]["software"], pair[1]["case_name"]))
    entries = [
        {
            "path": _path_of(case),
            "case_name": case["case_name"],
            "product_label": case["product_label"],
            "dimension": case["dimension"],
            "project_name": case["project_name"],
            "bucket": case["software"],
            "has_official_plots": bool(case.get("has_official_plots", case.get("hidden_plots_count"))),
            "plot_count": case.get("plot_count", case.get("hidden_plots_count", 0)),
            "score": float(score),
        }
        for score, case in scored[:limit]
    ]
    extras: dict[str, Any] = {
        "count": len(entries),
        "matched": len(scored),
        "bucket": list(target_buckets)[0] if len(target_buckets) == 1 else "all",
        "catalog_version": "9.0",
    }
    if not entries and not qualifier_buckets:
        # Check if shared buckets have matches to provide a helpful hint
        shared_hits = [
            c for c in cases.list_cases()
            if c["software"] in _SHARED and all(t in f'{c["case_name"]} {c["product_label"]} {c["project_name"]}'.lower() for t in filtered_terms)
        ]
        if shared_hits:
            extras["hint"] = (
                f"No match in '{software}' bucket. Found {len(shared_hits)} match(es) in shared buckets; "
                f"try searching with '_common {query}' or 'coupling {query}'."
            )
        else:
            extras["hint"] = (
                f"Case search matches name and product label inside '{software}' bucket; "
                "try fewer keywords, or specify '_common' / 'coupling'."
            )
    return entries, extras
