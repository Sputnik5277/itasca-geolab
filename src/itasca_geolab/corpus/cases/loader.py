"""Read the catalog of the install's official example projects.

The install ships 460 example cases under ``exe64/DataFiles2D`` and
``exe64/DataFiles3D``. Each case is a directory whose name carries the case
name, the product label and the project file name::

    Brazilian Test flac2d (FLAC2D) (Brazilian-test.prj)

The project files are JSON text (``"Type": "ITASCA PROJECT FILE"``) and carry
a ``HiddenPlots`` section -- the official plot definitions the rendering
workflow reads. All 460 catalogued cases have one.

Only the catalog is vendored; the projects stay in the install. That keeps the
corpus small and makes the binding explicit: reading a project's bytes is the
install's job, and a catalog entry says where they are.

Product labels are taken from the directory name verbatim. ``COMMON2D`` /
``COMMON3D`` and ``COUPLING`` are not engines, so they keep their own
``software`` value instead of being forced into one.
"""

from __future__ import annotations

import functools
import json
import pathlib
from typing import Any

CASES_DIR = pathlib.Path(__file__).resolve().parent.parent / "resources" / "cases_docs"

_SOFTWARE_VALUES = {"pfc", "flac", "3dec", "massflow", "mpoint", "_common", "coupling"}
_DIMENSIONS = {"2D", "3D"}


class CasesCatalogError(RuntimeError):
    """The catalog is missing, unreadable, or does not match its contract."""


@functools.lru_cache(maxsize=4)
def _load_from_dir(cases_dir_str: str) -> dict[str, Any]:
    path = pathlib.Path(cases_dir_str) / "index.json"
    if not path.is_file():
        raise CasesCatalogError(f"cases catalog not found at {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CasesCatalogError(f"cases catalog unreadable: {exc}") from exc
    cases = data.get("cases")
    if not isinstance(cases, list) or not cases:
        raise CasesCatalogError("cases catalog has no entries")
    return data


def _load() -> dict[str, Any]:
    return _load_from_dir(str(CASES_DIR))


@functools.lru_cache(maxsize=4)
def _name_counts_for_dir(cases_dir_str: str) -> dict[tuple[str, str], int]:
    counts: dict[tuple[str, str], int] = {}
    for c in _load_from_dir(cases_dir_str)["cases"]:
        key = (c.get("software", ""), c.get("case_name", "").lower())
        counts[key] = counts.get(key, 0) + 1
    return counts


def _name_counts() -> dict[tuple[str, str], int]:
    return _name_counts_for_dir(str(CASES_DIR))


def clear_cache() -> None:
    """Clear memory caches for catalog reloading during tests."""
    _load_from_dir.cache_clear()
    _name_counts_for_dir.cache_clear()


def count() -> int:
    """How many cases the catalog lists."""
    return len(_load()["cases"])


def list_cases(
    software: str | None = None,
    dimension: str | None = None,
) -> list[dict[str, Any]]:
    """Every case, optionally filtered by software or dimension.

    Filtering is exact: an unknown ``software`` returns nothing rather than
    falling back to all cases, because a caller that asked for one engine and
    got another's would not notice.
    """
    cases = _load()["cases"]
    if software is not None:
        if software not in _SOFTWARE_VALUES:
            return []
        cases = [c for c in cases if c.get("software") == software]
    if dimension is not None:
        if dimension not in _DIMENSIONS:
            return []
        cases = [c for c in cases if c.get("dimension") == dimension]
    return list(cases)


def get_unique_path(case: dict[str, Any]) -> str:
    """A deterministic, 100% unique browse path for every case, resolving homonyms."""
    sw = case.get("software", "")
    name = case.get("case_name", "")
    key = (sw, name.lower())
    if _name_counts().get(key, 0) == 1:
        return f"{sw} {name}"
    dim = case.get("dimension", "")
    dir_name = pathlib.Path(case.get("case_dir", "")).name
    return f"{sw} {name} [{dim}, {dir_name}]"


def get_case(
    case_name: str,
    software: str | None = None,
    project_name: str | None = None,
) -> dict[str, Any] | None:
    """One case by unique path, or by name plus optional ``software`` / ``project_name`` filters.

    Resolution order, and what each outcome means:

    1. A case whose *unique path* equals ``case_name`` wins outright - that is the form
       ``get_unique_path`` hands out and the form a caller copies back from a listing.
    2. Otherwise the name is matched exactly (case-insensitive), then narrowed by
       ``software`` and ``project_name`` when given.
    3. ``0`` matches -> ``None`` (a miss is a miss).
       ``1`` match  -> that record.
       ``>1``       -> ``CasesCatalogError`` naming every candidate's unique path.

    The last rule is the point: a bucket can hold several cases with one name
    (``Rock Testing`` twice in pfc, ``FISH Tutorial`` five times in flac) and even the
    ``project_name`` filter can leave more than one. Returning the first of those would
    hide the others silently, so ambiguity is an error the caller must resolve by path.
    """
    candidates = list_cases(software=software)
    needle = case_name.strip().lower()

    for case in candidates:
        if get_unique_path(case).lower() == needle:
            return case

    matches = [case for case in candidates if case.get("case_name", "").lower() == needle]
    if project_name is not None:
        wanted = project_name.strip().lower()
        matches = [case for case in matches if case.get("project_name", "").lower() == wanted]

    if not matches:
        return None
    if len(matches) == 1:
        return matches[0]

    paths = [get_unique_path(case) for case in matches]
    scope = f"in '{software}'" if software else "across buckets"
    raise CasesCatalogError(
        f"{len(matches)} cases match '{case_name}' {scope}"
        + (f" with project_name '{project_name}'" if project_name is not None else "")
        + f": {paths}. Resolve by passing one of these unique paths as case_name."
    )


def search(query: str, limit: int = 20) -> list[dict[str, Any]]:
    """Case name and product label search.

    Every whitespace-separated term must appear in the case name or the product
    label; a term that matches nothing scores nothing rather than being dropped.
    Dropping it would let a nonsense query return the whole catalog.
    """
    terms = [t for t in query.lower().split() if t]
    if not terms:
        return []
    scored: list[tuple[int, dict[str, Any]]] = []
    for case in _load()["cases"]:
        haystack = (
            f"{case.get('case_name', '')} {case.get('product_label', '')}"
        ).lower()
        score = sum(1 for t in terms if t in haystack)
        if score == len(terms):
            scored.append((score, case))
    scored.sort(key=lambda pair: (-pair[0], pair[1].get("case_name", "")))
    return [case for _, case in scored[: max(0, limit)]]


def verify_paths() -> tuple[int, int]:
    """How many catalogued projects exist on disk, and how many do not.

    Returns ``(present, missing)``. A catalog that points at an install that
    has moved is a real failure, not a theoretical one, so this is callable.
    """
    present = missing = 0
    for case in _load()["cases"]:
        raw = case.get("project_path")
        if not raw:
            missing += 1
            continue
        if pathlib.Path(raw).is_file():
            present += 1
        else:
            missing += 1
    return present, missing
