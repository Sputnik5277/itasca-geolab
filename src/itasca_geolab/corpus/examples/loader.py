"""Loader for the official example-script catalog (``examples_docs``).

The catalog is a committed pointer index built by
``scripts/corpus/build_examples_catalog.py`` from the install's own
``doc/out_examples.txt``. This loader reads it with caching and answers the
two questions the documentation tools ask of a corpus: *what is in it* and
*which entries match a query*.

It is deliberately not a fifth documentation tree. The four existing trees
(``command_docs`` / ``fish_docs`` / ``python_sdk_docs`` / ``references``)
hold documentation *about* the engines; this corpus holds the *example
scripts* the documentation points at. Nothing in it is served through
``itasca_browse_doc`` / ``itasca_query_doc`` -- those tools' source selector
is a closed enum (``commands`` / ``python_api`` / ``fish`` / ``reference``)
and widening it is the total controller's call, not this corpus's.

Attribution is the vendor's, not inferred: each entry records whether its
engine came from the page title's label (``(3DEC)``, ``(COMMON3D)``,
``(COUPLING)``) or, failing that, from the page-tree prefix. Content-based
engine detection was measured as a cross-check and is not used, because
``block`` is a FLAC3D keyword too and a 41-byte script carries no marker.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any, cast

from itasca_geolab.corpus import CORPUS_RESOURCES_DIR as RESOURCES_DIR

EXAMPLES_DIR = RESOURCES_DIR / "examples_docs"
INDEX_PATH = EXAMPLES_DIR / "index.json"
MANIFEST_PATH = EXAMPLES_DIR / "manifest.json"

#: Engines the catalog may name. ``_common`` is the shared kernel examples and
#: ``coupling`` a cross-engine example; neither is a ``software`` selector
#: value, so a caller filtering by engine must map or exclude them.
CATALOG_ENGINES = ("pfc", "flac", "3dec", "mpoint", "massflow", "_common", "coupling")

_TOKEN = re.compile(r"[a-z0-9]+")


class ExamplesLoader:
    """Cached access to the official example-script catalog."""

    @staticmethod
    @lru_cache(maxsize=4)
    def load_index() -> dict[str, Any]:
        """Load the catalog index (one document, ~900 entries)."""
        if not INDEX_PATH.exists():
            raise FileNotFoundError(f"Examples catalog not found: {INDEX_PATH}")
        with INDEX_PATH.open(encoding="utf-8") as handle:
            return cast(dict[str, Any], json.load(handle))

    @staticmethod
    @lru_cache(maxsize=4)
    def load_manifest() -> dict[str, Any]:
        """Load the build manifest (install root, map hash, entry counts)."""
        if not MANIFEST_PATH.exists():
            raise FileNotFoundError(f"Examples manifest not found: {MANIFEST_PATH}")
        with MANIFEST_PATH.open(encoding="utf-8") as handle:
            return cast(dict[str, Any], json.load(handle))

    @staticmethod
    def entries() -> list[dict[str, Any]]:
        """Every catalog entry, in catalog order."""
        return list(ExamplesLoader.load_index().get("entries") or [])

    @staticmethod
    def summary() -> dict[str, Any]:
        """The catalog's own summary block (counts, engines, dialects)."""
        return dict(ExamplesLoader.load_index().get("summary") or {})

    @staticmethod
    def engines() -> dict[str, int]:
        """Engine -> entry count, as the catalog recorded it."""
        return dict(ExamplesLoader.summary().get("by_engine") or {})

    @staticmethod
    def get(name: str) -> dict[str, Any] | None:
        """One entry by file name (``AdvancingLinedTunnel.dat``)."""
        wanted = Path(name).name
        for entry in ExamplesLoader.entries():
            if entry.get("file") == wanted:
                return entry
        return None

    @staticmethod
    def by_engine(engine: str) -> list[dict[str, Any]]:
        """Every entry attributed to one engine (``_common``/``coupling`` included)."""
        return [entry for entry in ExamplesLoader.entries() if entry.get("engine") == engine]

    @staticmethod
    def by_page(page: str) -> list[dict[str, Any]]:
        """Every script the catalog attributes to one manual page."""
        return [entry for entry in ExamplesLoader.entries() if entry.get("page") == page]

    @staticmethod
    def resolve(entry: dict[str, Any]) -> Path | None:
        """The install path for an entry, if the install is present on this machine.

        A catalog entry is a pointer; a missing install is a ``None`` here, not
        an error -- the corpus is searchable without the engines installed.
        """
        raw = str(entry.get("install_path") or "")
        if not raw:
            return None
        path = Path(raw)
        return path if path.is_file() else None

    @staticmethod
    def search(query: str, *, engine: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
        """Rank entries by a keyword query over file name, page title and page path.

        A substring score on the file stem and page title, so ``tunnel`` finds
        ``AdvancingLinedTunnel.dat`` and its page. Every query term must hit at
        least one field: a term that matches nothing is not silently dropped,
        because a partial-credit search would return unrelated scripts for a
        mistyped name. This is a catalog lookup, not a corpus search -- it does
        not read the scripts, and it does not claim a match inside one.
        """
        terms = [t for t in _TOKEN.findall(query.casefold()) if t]
        if not terms:
            return []
        pool = ExamplesLoader.by_engine(engine) if engine else ExamplesLoader.entries()
        scored: list[tuple[int, dict[str, Any]]] = []
        for entry in pool:
            stem = Path(str(entry.get("file") or "")).stem.casefold()
            title = str(entry.get("page_title") or "").casefold()
            page = str(entry.get("page") or "").casefold()
            fields = (stem, title, page)
            score = 0
            for term in terms:
                if any(term in field for field in fields):
                    score += 1
                else:
                    score = 0
                    break
            if score:
                scored.append((score, entry))
        scored.sort(key=lambda pair: (-pair[0], str(pair[1].get("file") or "")))
        return [entry for _score, entry in scored[: max(0, limit)]]

    @staticmethod
    def clear_cache() -> None:
        """Drop the cached index and manifest (used by tests and rebuilds)."""
        ExamplesLoader.load_index.cache_clear()
        ExamplesLoader.load_manifest.cache_clear()

    # -- verification ---------------------------------------------------------

    @staticmethod
    def verify(*, check_install: bool = False) -> dict[str, Any]:
        """Mechanical checks over the catalog: counts agree, every pointer resolves.

        ``check_install=False`` (the default) verifies the catalog against
        itself -- entry count matches the summary, file names are unique, every
        engine is a known one. ``check_install=True`` additionally stats each
        ``install_path``, which requires the Itasca install on this machine.
        """
        document = ExamplesLoader.load_index()
        entries = ExamplesLoader.entries()
        summary = document.get("summary") or {}
        problems: list[str] = []

        names = [str(entry.get("file") or "") for entry in entries]
        duplicates = [name for name, count in Counter(names).items() if count > 1]
        if duplicates:
            problems.append(f"duplicate file names: {duplicates[:5]}")
        if len(names) != len(set(names)):
            problems.append("entry count does not match distinct file count")

        expected = int(summary.get("catalog_entries") or 0)
        if expected and expected != len(entries):
            problems.append(f"summary.catalog_entries={expected} but index has {len(entries)}")

        unknown_engines = sorted({str(e.get("engine")) for e in entries} - set(CATALOG_ENGINES))
        if unknown_engines:
            problems.append(f"unknown engines: {unknown_engines}")

        missing_files = 0
        if check_install:
            for entry in entries:
                if ExamplesLoader.resolve(entry) is None:
                    missing_files += 1
            if missing_files:
                problems.append(f"{missing_files} install paths do not resolve")

        return {
            "ok": not problems,
            "entries": len(entries),
            "distinct_files": len(set(names)),
            "engines": dict(sorted(Counter(str(e.get("engine")) for e in entries).items())),
            "dialects": dict(sorted(Counter(str(e.get("dialect")) for e in entries).items())),
            "dimensions": dict(sorted(Counter(str(e.get("dimension")) for e in entries).items())),
            "missing_install_paths": missing_files,
            "problems": problems,
        }
