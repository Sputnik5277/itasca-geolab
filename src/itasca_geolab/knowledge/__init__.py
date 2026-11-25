"""Block 1: Knowledge Engine (FTS5 + 9.0/UDEC Overlay + Personal Index + Profiles + Recipes)."""
from __future__ import annotations

import importlib

from . import contracts, doc900_overlay, fts_store, indexer, search
from .contracts import KnowledgeHit, KnowledgeQuery, KnowledgeResult
from .search import search_knowledge

__all__ = [
    "KnowledgeHit",
    "KnowledgeQuery",
    "KnowledgeResult",
    "contracts",
    "doc900_overlay",
    "doc_loader",
    "fts_store",
    "indexer",
    "profiles",
    "resources",
    "search",
    "search_knowledge",
]


def __getattr__(name: str):
    if name in {"doc_loader", "profiles", "resources"}:
        return importlib.import_module(f".{name}", __package__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
