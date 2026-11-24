"""MCP Resources that expose the top-level ``docs/agentic/`` guidebooks.

Two resources, no new tools:

* ``itasca://guides/agentic``         catalog: name / bytes / sha256 / uri per guide
* ``itasca://guides/agentic/{name}``  one guide's full text with bytes and sha256

``name`` is never joined onto a path. It is looked up in a dictionary built by
scanning the directory's top level at call time, so a caller cannot reach a
subdirectory or a parent (``../x``, ``%2e%2e``, ``figure-audit/...``).

The guides live in the source checkout, not in the wheel (``pyproject.toml``
packages only ``src/itasca_mcp`` and ``src/itasca_geolab``). Outside a checkout
the catalog reports ``available: False`` instead of failing.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .knowledge.doc_loader import ResourceError

GUIDES_CATALOG_URI = "itasca://guides/agentic"
GUIDE_TEMPLATE = "itasca://guides/agentic/{name}"
_SUFFIXES = frozenset({".md", ".json"})


def _guides_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "docs" / "agentic"


def _listing() -> dict[str, Path]:
    """Top-level ``*.md`` / ``*.json`` files only, keyed by file name. Not recursive."""
    root = _guides_dir()
    if not root.is_dir():
        return {}
    return {
        p.name: p
        for p in sorted(root.iterdir(), key=lambda q: q.name)
        if p.is_file() and p.suffix in _SUFFIXES
    }


def _guide_uri(name: str) -> str:
    return f"itasca://guides/agentic/{name}"


def list_guides() -> dict[str, Any]:
    files = _listing()
    guides: list[dict[str, Any]] = []
    for name, path in files.items():
        raw = path.read_bytes()
        guides.append({
            "name": name,
            "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "uri": _guide_uri(name),
        })
    return {
        "uri": GUIDES_CATALOG_URI,
        "available": _guides_dir().is_dir(),
        "count": len(guides),
        "guides": guides,
    }


def read_guide(name: str) -> dict[str, Any]:
    files = _listing()
    # The whitelist is the directory scan itself; caller text is never joined onto a path.
    path = files.get(name) if isinstance(name, str) else None
    if path is None:
        raise ResourceError(
            f"Unknown guide {name!r}. Read {GUIDES_CATALOG_URI} for the available names."
        )
    raw = path.read_bytes()
    return {
        "uri": _guide_uri(name),
        "name": name,
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "text": raw.decode("utf-8"),
    }


def register_resources(mcp: object) -> None:
    """Register the guide catalog and per-guide resources on a FastMCP server."""
    resource = getattr(mcp, "resource", None)
    if not callable(resource):
        return

    @resource(
        GUIDES_CATALOG_URI,
        name="itasca_agentic_guides_catalog",
        description="Index of the top-level agentic guidebooks (docs/agentic/) with bytes and sha256.",
    )
    def _catalog() -> dict[str, Any]:
        return list_guides()

    @resource(
        GUIDE_TEMPLATE,
        name="itasca_agentic_guide",
        description="Read one agentic guidebook (figure cookbook, layout spec, engine facts, ...) by file name.",
    )
    def _guide(name: str) -> dict[str, Any]:
        return read_guide(name)
