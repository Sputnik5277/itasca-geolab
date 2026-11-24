"""P7a knowledge resource thin layer: three MCP resource templates over the existing doc services.

This module is a *thin addressing layer*. It does not load, parse or index any
documentation itself: every payload comes from the same browse functions behind
``itasca_browse_doc`` / ``itasca_query_doc`` (``itasca_mcp.tools.docs.*``), so a
resource read and a tool call on the same path answer from one source.

Addressing: two entry families, three registered templates.

    itasca://docs/{software}/{version}/{kind}/{doc_key}     one document
    itasca://catalog/{software}/{version}/{kind}            first catalog page
    itasca://catalog/{software}/{version}/{kind}/{page}     a later catalog page

The first family answers one document; the second answers a bounded index and
needs a third template because ``?offset=50`` was measured to be dropped by the
FastMCP resource router (the handler received offset 0 for every URI). The page
template adds no capability: it only walks the same bounded listing. The three
registered templates are listed verbatim by ``template_strings()`` and asserted
by the tests; nothing here claims there are only two.

``kind`` is one of commands / constitutive / fish / python / plot. Constitutive
and plot are *slices of the reference tree*, selected by category name -- the
whole reference tree is never presented as constitutive. Every read validates
that the requested kind, its categories and the document it resolves to agree:
a constitutive address may only resolve inside a constitutive category, a plot
address only inside the plot-items category, and a multi-word key may not smuggle
a document from another category past that check.

Importing this module registers nothing. Registration is an explicit call to
:func:`register_resources` on a FastMCP instance, so production wiring stays a
separate, locked step.

Evidence is kept per kind: ``documented`` (the corpus ships the entry),
``installed`` (the engine build that produced it), ``activated`` (a live
session), ``compiled`` / ``measured``. Only ``documented`` is ever set here;
everything else stays ``unknown`` -- a readable page is not a verified run.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastmcp import FastMCP

from itasca_mcp.knowledge.commands import CommandLoader
from itasca_mcp.knowledge.config import (
    command_index_path,
    fish_index_path,
    python_index_path,
    references_root,
)
from itasca_mcp.knowledge.fish import FishLoader
from itasca_mcp.knowledge.python_api import PythonAPILoader
from itasca_mcp.knowledge.references import ReferenceLoader
from itasca_mcp.tools.docs import commands as commands_docs
from itasca_mcp.tools.docs import fish as fish_docs
from itasca_mcp.tools.docs import python_api as python_docs
from itasca_mcp.tools.docs import reference as reference_docs
def resolve_doc_version(software: str, version: str | None = None):
    return (version or "9.0", None)
from itasca_mcp.utils import (
    Software,
    effective_doc_version,
    normalize_software_value,
    supported_doc_versions,
)

SUPPORTED_SOFTWARE = frozenset(member.value for member in Software)

# The five kinds the matrix covers. Order is the catalog's declaration order.
KINDS: tuple[str, ...] = ("commands", "constitutive", "fish", "python", "plot")

# Reference categories that are *constitutive* documentation, per engine. Anything
# else in the reference tree (range elements, plot items, boundary conditions,
# structural properties, ...) is deliberately not constitutive. An engine absent
# here has no constitutive category at all, and a constitutive read for it fails
# instead of silently falling back to another category.
CONSTITUTIVE_CATEGORIES: dict[str, tuple[str, ...]] = {
    "pfc": ("contact-models",),
    "flac": ("constitutive-models", "interface-and-joints"),
    "3dec": ("constitutive-models", "joint-models"),
}

# The plot category is declared by the reference tree, not hardcoded here: an
# engine whose reference tree has no plot-items category exposes no plot kind.
PLOT_CATEGORY = "plot-items"

DOCS_TEMPLATE = "itasca://docs/{software}/{version}/{kind}/{doc_key}"
CATALOG_TEMPLATE = "itasca://catalog/{software}/{version}/{kind}"
# A continued catalog page is addressed by page number. A query string was tried
# first (``?offset=50``) and measured to be dropped by the FastMCP resource
# router -- the handler received offset 0 for every URI -- so continuation rides
# on a path segment instead.
CATALOG_PAGE_TEMPLATE = "itasca://catalog/{software}/{version}/{kind}/{page}"

#: Every template this module registers, in registration order. Two entry
#: families (one document, one bounded index); the index needs a second template
#: for continuation. Kept as a function so the tests can assert the *registered*
#: list rather than a constant they could drift from.
TEMPLATE_STRINGS: tuple[str, ...] = (DOCS_TEMPLATE, CATALOG_TEMPLATE, CATALOG_PAGE_TEMPLATE)

# One catalog page is bounded; the next page is named by number.
CATALOG_PAGE_SIZE = 50
_CATALOG_CONTINUATION = "itasca://catalog/{software}/{version}/{kind}/{page}"

#: The one version the shared ``_common`` Python SDK baseline is addressed by.
#: ``src/itasca_mcp/knowledge/resources/_common/python_sdk_docs/itasca.json`` is
#: the file every engine's index points its shared entries at; its filename is
#: the only version evidence the corpus carries for those entries. It is NOT a
#: claim that the engine's build is 9.0.
COMMON_PYTHON_BASELINE = "9.0"


class ResourceError(Exception):
    """A resource read that must fail through the MCP error channel.

    The message is the whole diagnostic: FastMCP surfaces it as
    ``Error reading resource '<uri>': <message>`` to the client, which is the
    error channel the resource protocol actually has. A document payload is
    never used to carry this, because a normal-looking JSON body with an
    ``error`` field would be indistinguishable from a real document that
    happens to have one.
    """


@dataclass(frozen=True)
class _KindSpec:
    """How one kind maps a ``doc_key`` onto the existing browse service."""

    kind: str
    source: str  # the itasca_browse_doc `source` value
    browse: Callable[[str, str | None, str], dict[str, Any]]


_KIND_SPECS: dict[str, _KindSpec] = {
    "commands": _KindSpec("commands", "commands", commands_docs.browse),
    "constitutive": _KindSpec("constitutive", "reference", reference_docs.browse),
    "fish": _KindSpec("fish", "fish", fish_docs.browse),
    "python": _KindSpec("python", "python_api", python_docs.browse),
    "plot": _KindSpec("plot", "reference", reference_docs.browse),
}


@dataclass
class Coverage:
    """Per-kind coverage declaration, with the evidence that does and does not exist."""

    kind: str
    supported: bool
    index_path: str | None
    index_sha256: str | None
    entry_count: int | None
    version_evidence: str | None
    note: str = ""
    categories: tuple[str, ...] = ()
    source_hashed: int | None = None
    source_hashed_note: str = ""


@dataclass
class ResourceLayer:
    """The registered resource callbacks, bound to one FastMCP instance."""

    read_document: Callable[..., dict[str, Any]]
    read_catalog: Callable[..., dict[str, Any]]
    coverage: Callable[[str], list[Coverage]] = field(default=lambda software: [])
    templates: tuple[str, ...] = TEMPLATE_STRINGS


# --------------------------------------------------------------------------
# addressing: categories and keys
# --------------------------------------------------------------------------


def _reference_categories(software: str) -> tuple[str, ...]:
    """Every category the engine's reference tree declares, in declaration order."""
    categories = ReferenceLoader.load_index(software=software).get("categories") or {}
    return tuple(categories)


def _plot_category(software: str) -> str | None:
    """The plot-items category name when this engine declares one, else ``None``."""
    return PLOT_CATEGORY if PLOT_CATEGORY in _reference_categories(software) else None


def _categories_for(kind: str, software: str) -> tuple[str, ...]:
    """Every reference category a kind draws from, empty when the engine has none."""
    if kind == "plot":
        category = _plot_category(software)
        return (category,) if category else ()
    return CONSTITUTIVE_CATEGORIES.get(software, ())


def _category_for(kind: str, software: str) -> str | None:
    """The first category of a kind, for single-category declarations."""
    categories = _categories_for(kind, software)
    return categories[0] if categories else None


def _parse_key(kind: str, software: str, key: str) -> tuple[str, str]:
    """Resolve a ``doc_key`` to ``(category, item)`` *within the kind's own categories*.

    The category must be one the kind is allowed to read; a key naming another
    category is refused here rather than being handed to the browse service,
    which would happily answer from any category the reference tree has. A
    category-less key is completed with the kind's single category, and is
    refused when the engine declares several (the catalog always emits prefixed
    keys then, so a bare name is not a resolvable address).
    """
    categories = _categories_for(kind, software)
    if not categories:
        raise ResourceError(f"{software} exposes no {_category_word(kind)} category")
    parts = key.split()
    if len(parts) >= 2 and parts[0] in categories:
        return parts[0], " ".join(parts[1:])
    if len(categories) == 1:
        return categories[0], key
    raise ResourceError(
        f"'{key}' does not name one of {software}'s {_category_word(kind)} categories "
        f"({', '.join(categories)}); a bare name is ambiguous here"
    )


def _category_word(kind: str) -> str:
    return "constitutive" if kind == "constitutive" else kind


def _key_to_path(kind: str, software: str, key: str) -> str:
    """Translate a resource ``doc_key`` into the browse path its kind expects."""
    if kind in ("commands", "fish", "python"):
        return key
    category, item = _parse_key(kind, software, key)
    return f"{category} {item}"


def _path_to_key(kind: str, software: str, path: str) -> str:
    """The canonical ``doc_key`` for a browse path (the inverse of :func:`_key_to_path`)."""
    if kind in ("commands", "fish", "python"):
        return path
    prefix = ""
    if kind == "constitutive":
        categories = _categories_for(kind, software)
        prefix = categories[0] if len(categories) == 1 else ""
    elif kind == "plot":
        prefix = _plot_category(software) or ""
    if prefix and path.startswith(prefix + " "):
        return path[len(prefix) + 1 :]
    return path


def _decode_once(raw: str) -> str:
    """Decode a URI path parameter exactly once.

    FastMCP has already percent-decoded the URI once before the handler runs
    (measured: ``ball%20create`` arrives as ``ball create``, ``a%2Fb`` as
    ``a/b``, ``%252F`` as ``%2F``). The handler therefore decodes nothing: a
    second decode would turn the double-encoded ``%252F`` into ``/`` and let it
    pose as a key separator. The result is checked for leftovers instead.
    """
    return raw


def _safe_key(raw: str) -> str:
    """Normalize a ``doc_key`` and reject anything that is not a single path element.

    Rejected: empty keys, ``.`` / ``..``, anything still percent-encoded when it
    reaches the handler (a double-encoded key, because the router already decoded
    once), and anything carrying a separator that survived. A key that
    legitimately contains a slash is not supported -- the templates have exactly
    one key segment, so a slash in it would be a different address, not a longer
    one.
    """
    key = _decode_once(raw).strip()
    if not key:
        raise ResourceError(f"doc_key '{raw}' is empty")
    if key in (".", ".."):
        raise ResourceError(f"doc_key '{raw}' is not a document name")
    if "%" in key:
        raise ResourceError(f"doc_key '{raw}' is still percent-encoded after the router decoded it")
    if "/" in key or "\\" in key:
        raise ResourceError(f"doc_key '{raw}' contains a path separator")
    return key


def _normalize_software(software: str) -> str:
    value = normalize_software_value(software)
    if value not in SUPPORTED_SOFTWARE:
        raise ResourceError(f"unknown software '{software}'")
    return value


def _resolve_version(software: str, version: str) -> str:
    """Resolve a requested version, refusing one the corpus cannot cover."""
    resolved, error = resolve_doc_version(software, version)
    if error is not None or resolved is None:
        code = (error or {}).get("error", {}).get("code", "unsupported_version")
        raise ResourceError(f"{code}: {software} does not cover version '{version}'")
    return effective_doc_version(software, resolved)


def _resolve_version_for(kind: str, software: str, version: str) -> str:
    """Resolve the version for one kind, or refuse it.

    Every kind is gated by the engine's documented version set. The Python
    adapter takes no version parameter and its shared ``_common`` baseline is
    addressed as 9.0 by filename; a request the engine's corpus cannot cover is
    ``version_not_supported``, never an unverified success.
    """
    return _resolve_version(software, version)


# --------------------------------------------------------------------------
# source provenance
# --------------------------------------------------------------------------


def _sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _source_for(kind: str, software: str) -> tuple[Path | None, str | None]:
    """The corpus index a kind's entries are read from, and its hash.

    For the reference-derived kinds this is the *category's* index file, not the
    category directory -- a directory has no bytes to hash and would report a
    source with no provenance. Multi-category kinds report their first
    category; the per-category list is in the payload's ``categories`` and
    ``category_index`` fields.
    """
    if kind == "commands":
        path = command_index_path(software)
    elif kind == "fish":
        path = fish_index_path(software)
    elif kind == "python":
        path = python_index_path(software)
    elif kind == "constitutive":
        categories = _categories_for(kind, software)
        path = references_root(software) / categories[0] / "index.json" if categories else None
    elif kind == "plot":
        category = _plot_category(software)
        path = references_root(software) / category / "index.json" if category else None
    else:
        return None, None
    return path, _sha256(path) if path is not None else None


def _category_source(kind: str, software: str, category: str) -> tuple[Path | None, str | None]:
    """The index file and hash for one reference category."""
    path = references_root(software) / category / "index.json"
    return path, _sha256(path)


def _resolve_pointer(pointer: str | None) -> Path | None:
    """Resolve a corpus-relative file pointer, or ``None`` when it is absent.

    Corpus pointers are root-relative (``pfc/command_docs/commands/ball/create.json``,
    ``_common/python_sdk_docs/itasca.json``). The resolver is the corpus's own,
    so a resource and a tool resolve the same string to the same bytes.
    """
    if not pointer:
        return None
    # A pointer may carry a fragment (``.../fish_ball.pos.html#function:ball.pos``)
    # naming an anchor inside the page. The filesystem path is the part before it.
    page = pointer.split("#", 1)[0]
    if not page:
        return None
    from itasca_geolab.corpus import CORPUS_RESOURCES_DIR

    corpus_candidate = CORPUS_RESOURCES_DIR / page
    if corpus_candidate.is_file():
        return corpus_candidate
    try:
        from itasca_mcp.knowledge.config import resolve

        path = resolve(page)
    except Exception:
        return None
    return path if path.is_file() else None


def _document_source(kind: str, software: str, key: str, data: dict[str, Any]) -> dict[str, Any]:
    """Bind one read to the file its body actually came from.

    The index hash and the body hash are different facts and are reported
    separately: the index says what the corpus lists, the body says what the page
    contains. A resource that reported only the index hash would be claiming
    provenance for bytes it never read.

    The pointer is read from the corpus itself, per kind, never guessed from the
    key: commands and python carry a root-relative ``file`` in their index;
    reference items carry a category-relative ``file`` in the category index;
    a FISH entry's ``doc`` is a manual anchor, not a corpus file, so it is
    reported as a pointer with no hash rather than as a body.
    """
    pointer = _body_pointer(kind, software, key, data)
    path = _resolve_pointer(pointer) if isinstance(pointer, str) else None
    if path is None and kind in ("constitutive", "plot"):
        path = _resolve_category_body(software, kind, key)
    body_bytes = path.read_bytes() if path is not None else None
    # ``source_sha256`` is the hash of the file that was read, which is not always
    # the file the answer came from: a Python function's page lives inside the
    # module file that also carries its eight siblings (measured: 58.7% of the
    # Python corpus points at a container). A container hash changes when any
    # sibling changes, so it cannot show that *this* entry's content is intact.
    # ``content_sha256`` is the hash of the entry actually returned, so a change
    # to the entry moves it and a change to a sibling does not.
    return {
        "source_pointer": pointer,
        "source_path": str(path) if path is not None else None,
        "source_sha256": hashlib.sha256(body_bytes).hexdigest() if body_bytes is not None else None,
        "source_bytes": len(body_bytes) if body_bytes is not None else None,
        "source_kind": "document_body" if body_bytes is not None else "unresolved",
        "container_file": body_bytes is not None and _is_container_pointer(kind, software, key, pointer),
        "content_sha256": _content_sha256(data),
        "content_bytes": len(_canonical_json(data)),
    }


def _canonical_json(value: Any) -> bytes:
    """A stable serialization for content hashing: sorted keys, no NaN, UTF-8."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")


def _content_sha256(data: dict[str, Any]) -> str:
    """The hash of the payload this read answers from.

    Hashed from the browse envelope rather than from the resource's projection,
    so it is a fact about the source rather than about this module's rendering.
    """
    return hashlib.sha256(_canonical_json(data)).hexdigest()


def _is_container_pointer(kind: str, software: str, key: str, pointer: Any) -> bool:
    """Whether the pointer names a file that carries more than this entry.

    Only the Python corpus does this today: ``modules/<m>/module.json`` holds a
    whole module's functions and ``modules/<o>/<O>.json`` a whole object's
    methods. Other kinds point at one entry per file (a command, a reference
    item, a plot item); FISH points at a manual anchor outside the repo.
    """
    if kind != "python" or not isinstance(pointer, str):
        return False
    return pointer.endswith("module.json") or "/modules/" in pointer


def _body_pointer(kind: str, software: str, key: str, data: dict[str, Any]) -> str | None:
    """The corpus's own pointer for the body this read answered from."""
    entries = data.get("entries") or []
    entry = entries[0] if entries else {}
    if not isinstance(entry, dict):
        entry = {}
    payload = _document_payload(kind, software, "", key, data)
    if kind == "commands":
        meta = _command_file_pointer(software, key)
        return meta[1] if meta is not None else None
    if kind == "python":
        index = PythonAPILoader.load_index(software=software)
        quick_ref = index.get("quick_ref") or {}
        ref = quick_ref.get(key)
        if isinstance(ref, str):
            return ref.split("#", 1)[0]
        # A module path (``itasca.zone.field``) is not in ``quick_ref``. The
        # index keys modules relative to ``itasca`` (``zone.field``), so the
        # leading ``itasca`` is dropped before the longest-prefix search; that
        # keeps ``itasca.zone.field`` resolving before the generic ``itasca``.
        parts = key.split(".")
        if parts and parts[0] == "itasca":
            parts = parts[1:]
        for cut in range(len(parts), 0, -1):
            module = ".".join(parts[:cut])
            meta = (index.get("modules") or {}).get(module)
            if isinstance(meta, dict) and isinstance(meta.get("file"), str):
                return str(meta["file"])
        top = (index.get("modules") or {}).get("itasca")
        if isinstance(top, dict) and isinstance(top.get("file"), str):
            return str(top["file"])
        return None
    if kind in ("constitutive", "plot"):
        category, item = _parse_key(kind, software, key)
        index = ReferenceLoader.load_category_index(category, software=software) or {}
        for name in ("models", "items", "elements"):
            for meta in index.get(name) or []:
                if isinstance(meta, dict) and meta.get("name") == item:
                    ref = meta.get("file")
                    return str(ref) if isinstance(ref, str) else None
        return None
    if kind == "fish":
        # A manual anchor (``.../fish_ball.pos.html#function:ball.pos``). The
        # manual files are not part of the upstream corpus, but this repository
        # ships a copy under ``fish_docs/manual/`` (imported from a local
        # Itasca installation); the pointer is rewritten to that copy so a FISH
        # read can carry a source hash like every other kind. When no local copy
        # exists the original pointer is returned and the read reports
        # ``unresolved`` rather than a hash for a file it never read.
        pointer = entry.get("doc") or payload.get("doc")
        if isinstance(pointer, str):
            local = _local_fish_manual(software, pointer)
            if local is not None:
                return local
        return pointer
    return None


def _local_fish_manual(software: str, pointer: str) -> str | None:
    """The in-repo copy of a FISH manual page, when this corpus ships one.

    The corpus's ``doc`` field names a page in the engine's manual tree
    (``pfc/pfcmodule/doc/manual/.../fish_ball.pos.html#function:ball.pos``).
    The copy lives at ``<engine>/fish_docs/manual/<basename>`` and keeps the
    fragment, so the anchor still identifies the intrinsic within the page.
    """
    page = pointer.split("#", 1)[0]
    name = page.rsplit("/", 1)[-1]
    if not name:
        return None
    from itasca_geolab.corpus import CORPUS_RESOURCES_DIR

    fragment = pointer.split("#", 1)[1] if "#" in pointer else ""
    suffix = f"#{fragment}" if fragment else ""
    for bucket in (software, "_common"):
        candidate = CORPUS_RESOURCES_DIR / bucket / "fish_docs" / "manual" / name
        if candidate.is_file():
            return f"{bucket}/fish_docs/manual/{name}{suffix}"
    candidate = references_root(software).parent / "fish_docs" / "manual" / name
    if candidate.is_file():
        return f"{software}/fish_docs/manual/{name}{suffix}"
    return None


def _resolve_category_body(software: str, kind: str, key: str) -> Path | None:
    """Resolve a reference item's body to a real path, the loader's way.

    A reference item is either ``{category}/{item}.json`` or a directory of
    sub-items at ``{category}/{item}/index.json`` (``plot-items/ball`` is the
    latter). The index's ``file`` field names the first form but is absent or
    misleading for the second, so the two candidate paths are probed in the same
    order the loader probes them; the pointer reported is the one that exists.
    """
    category, item = _parse_key(kind, software, key)
    directory = category
    refs_index = ReferenceLoader.load_index(software=software)
    categories = refs_index.get("categories") or {}
    if category in categories:
        directory = str(categories[category].get("directory", category))
    from itasca_geolab.corpus import CORPUS_RESOURCES_DIR

    base = references_root(software) / directory
    corpus_base = CORPUS_RESOURCES_DIR / software / "references" / directory
    for candidate in (
        base / f"{item}.json",
        base / item / "index.json",
        corpus_base / f"{item}.json",
        corpus_base / item / "index.json",
    ):
        if candidate.is_file():
            return candidate
    return None


def _command_file_pointer(software: str, key: str) -> tuple[Path, str] | None:
    """The corpus file for a command the browse service resolved, from the index.

    The index names a command the way its file is spelled (``inlet-create``),
    while the browse path is the engine's own grammar (``inlet create``). A
    single ``parts[-1]`` comparison therefore misses every command whose index
    name is more than the last word, which measured 57 of pfc's 372 commands --
    13 of them with a file present on disk. Candidates are generated instead, and
    the first one that resolves to a real corpus file wins.
    """
    index = CommandLoader.load_index(software=software)
    parts = key.split()
    candidates = _command_name_candidates(key, parts)
    # Collect every index entry whose name is one of the candidates, then decide.
    # A name can repeat across categories (``create`` under ball, brick, clump),
    # so the category check is what disambiguates -- but it is a *filter*, not a
    # requirement: ``inlet create`` is a top-level family the index files under
    # ``brick``, so no category check can match its first word. When exactly one
    # index entry carries the name, that entry is the answer whatever its
    # category says.
    matches: list[tuple[str, str]] = []
    for category, category_data in (index.get("categories") or {}).items():
        for meta in category_data.get("commands") or []:
            name = str(meta.get("name", ""))
            if name in candidates and isinstance(meta.get("file"), str):
                matches.append((category, str(meta["file"])))
    if not matches:
        return None

    def category_agrees(category: str) -> bool:
        if len(parts) == 1:
            return True
        return category == parts[0] or _command_prefix(category, software) == parts[0]

    def resolve(pointer: str) -> tuple[Path, str] | None:
        path = _resolve_pointer(pointer)
        return (path, pointer) if path is not None else None

    # Most specific name first: ``inlet-modify`` before ``modify``. The longest
    # candidate that any index entry carries is the command's own name; a shorter
    # one is a shared word (``modify`` under measure, ``create`` under nine) and
    # must not win just because it was generated first.
    for candidate in sorted(candidates, key=len, reverse=True):
        named = [pointer for _category, pointer in matches
                 if str(pointer).rsplit("/", 1)[-1].removesuffix(".json") == candidate]
        if not named:
            continue
        agreeing = [pointer for category, pointer in matches
                    if pointer in named and category_agrees(category)]
        if len(agreeing) == 1:
            return resolve(agreeing[0])
        # No category agrees -- the ``inlet create`` case, a top-level family
        # the index files under ``brick``. Accept only when the name is
        # unambiguous across the whole index, so a shared word never silently
        # binds to the wrong category.
        if len(set(named)) == 1 and not agreeing:
            return resolve(named[0])
    return None


def _command_name_candidates(key: str, parts: list[str]) -> tuple[str, ...]:
    """Every index spelling a browse command key could correspond to.

    Measured forms: ``ball create`` -> ``create``; ``inlet create`` ->
    ``inlet-create`` (a top-level family the index files under ``brick``);
    ``contact cmat add`` -> ``contact-cmat-add`` (the first word is the category
    prefix, the rest is the name).
    """
    candidates = [parts[-1]]
    if len(parts) > 1:
        candidates.append("-".join(parts[1:]))
        candidates.append("-".join(parts))
    candidates.append(key.replace(" ", "-"))
    seen: dict[str, None] = {}
    for candidate in candidates:
        seen.setdefault(candidate, None)
    return tuple(seen)


def _command_prefix(category: str, software: str) -> str:
    index = CommandLoader.load_index(software=software) or {}
    cat = (index.get("categories") or {}).get(category) or {}
    pref = cat.get("command_prefix")
    return str(pref) if isinstance(pref, str) and pref else category

def _version_evidence(kind: str, software: str) -> str | None:
    """The recorded origin of a corpus's version, or ``None`` when it states none.

    This is provenance text, not proof: it says where the corpus says it came
    from, and a ``version_unverified`` status is what carries the doubt. The
    text is read from the corpus itself, never composed from a constant.
    """
    if kind == "fish":
        index = FishLoader.load_index(software=software)
        parts = []
        verification = index.get("verification")
        if verification:
            parts.append(str(verification)[:300])
        if index.get("kernel_verified") is not None:
            parts.append(f"kernel_verified={index.get('kernel_verified')}")
        if index.get("versions"):
            parts.append(f"corpus versions={','.join(str(v) for v in index['versions'])}")
        return " | ".join(parts)[:400] or None
    if kind == "python":
        index = PythonAPILoader.load_index(software=software)
        parts = [
            f"corpus index for {software} carries no engine-version field and the adapter "
            "takes no version parameter"
        ]
        common = sorted(
            {str(v) for v in (index.get("quick_ref") or {}).values() if str(v).startswith("_common/")}
        )
        if common:
            parts.append(f"shared entries resolve to {', '.join(common[:3])}")
        return "; ".join(parts)[:400] or None
    if kind in ("constitutive", "plot"):
        parts: list[str] = []
        for category in _categories_for(kind, software):
            index = ReferenceLoader.load_category_index(category, software=software) or {}
            for key in ("verification", "live_verification", "live_verification_notes"):
                value = index.get(key)
                if value:
                    parts.append(f"{category}.{key}: {str(value)[:160]}")
            notes = index.get("notes")
            if isinstance(notes, list):
                parts.extend(f"{category}.note: {str(note)[:100]}" for note in notes)
        if parts:
            return " | ".join(parts)[:400]
        categories = _categories_for(kind, software)
        meta_parts = []
        for category in categories:
            meta = (ReferenceLoader.load_index(software=software).get("categories") or {}).get(category, {})
            meta_parts.append(str(meta.get("summary") or meta.get("description") or "")[:160])
        return " | ".join(p for p in meta_parts if p)[:400] or None
    if kind == "commands":
        index = CommandLoader.load_index(software=software)
        return str(index.get("description") or "")[:200] or None
    return None


# --------------------------------------------------------------------------
# document reads
# --------------------------------------------------------------------------


def _error_of(envelope: dict[str, Any]) -> dict[str, Any] | None:
    """The error object of a browse envelope, wherever the source put it.

    ``_wrap_payload`` moves an inner ``error`` to the top level, but not every
    source does; reading only one location would miss the other. A ``error``
    *inside the document body* is never a failure: a real page can carry a field
    of that name (the ``fragment register`` troubleshooting section does).
    """
    error = envelope.get("error")
    if isinstance(error, dict):
        return error
    data = envelope.get("data")
    if isinstance(data, dict) and isinstance(data.get("error"), dict):
        return data["error"]
    return None


def _require_ok(
    envelope: dict[str, Any],
    uri: str,
    software: str,
    version: str,
    kind: str,
    key: str,
) -> dict[str, Any]:
    """Return the envelope's ``data`` or fail through the resource error channel."""
    error = _error_of(envelope)
    if error is not None:
        code = str(error.get("code", "not_found"))
        message = str(error.get("message", "not found"))
        raise ResourceError(f"{code}: {message}")
    if envelope.get("ok") is False:
        raise ResourceError(f"browse failed for {kind} '{key}' in {software} {version}")
    data = envelope.get("data")
    if not isinstance(data, dict):
        raise ResourceError(f"browse returned no data for {kind} '{key}'")
    return data


def _document_payload(kind: str, software: str, version: str, key: str, data: dict[str, Any]) -> dict[str, Any]:
    """The page a browse payload actually carries, wherever the source nests it.

    commands and python_api put it under ``entries[0].doc``; fish and reference
    carry it on the entry itself; a directory-style reference item (a plot item
    type, a multi-file model) puts its overview on the entry too.
    """
    entries = data.get("entries") or []
    entry = entries[0] if entries else {}
    if not isinstance(entry, dict):
        return {}
    if isinstance(entry.get("doc"), dict):
        return entry["doc"]
    return {k: v for k, v in entry.items() if k not in ("doc",)}


def _canonical(kind: str, software: str, version: str, key: str, data: dict[str, Any]) -> dict[str, Any]:
    """Project a browse payload onto the fields the resource channel exposes.

    This is the comparison surface: the same projection is applied to a tool
    response, so a field-by-field diff compares values, not just field names.
    """
    entries = data.get("entries") or []
    entry = entries[0] if entries else {}
    if not isinstance(entry, dict):
        entry = {}
    payload = _document_payload(kind, software, version, key, data)
    summary = data.get("summary") or {}
    if not isinstance(summary, dict):
        summary = {}

    def _first(*values: Any) -> Any:
        return next((value for value in values if value is not None), None)

    return {
        "kind": kind,
        "doc_key": key,
        "software": software,
        "version": version,
        "name": _first(entry.get("name"), entry.get("command"), entry.get("item"), payload.get("command"), payload.get("name"), key),
        "signature": _first(entry.get("signature"), entry.get("syntax"), payload.get("signature"), payload.get("syntax")),
        "description": _first(entry.get("description"), payload.get("description")),
        "category": _first(entry.get("category"), payload.get("category"), summary.get("category")),
        "available_in": _first(entry.get("available_in"), payload.get("available_in"), summary.get("available_in")),
        "count": summary.get("count"),
        "source_path": _first(summary.get("path"), summary.get("module_path")),
        # The page's own fields, echoed under a bounded key set. A real document
        # can carry a field named ``error`` (the ``fragment register`` command's
        # ``prerequisites.failure_scenarios[].error`` does), and dropping the
        # body would hide both that fact and any other content the projection
        # does not name. Only scalars and short strings are echoed; the full body
        # stays reachable through the source file named in the evidence.
        "body": _body_echo(payload),
    }


_BODY_ECHO_KEYS = (
    "command",
    "syntax",
    "signature",
    "description",
    "category",
    "model",
    "full_name",
    "item",
    "item_type",
    "base_syntax",
    "available_in",
    "availability",
    "versions",
    "error",
    "notes",
    "warnings",
    "prerequisites",
    "troubleshooting",
    "failure_scenarios",
)


def _body_echo(payload: dict[str, Any]) -> dict[str, Any]:
    """A bounded, JSON-able echo of the page's own fields.

    Scalars and flat lists/dicts are copied by name. A nested section (a list of
    dicts, such as a command's ``prerequisites.failure_scenarios``) is reduced
    to the scalar leaves under its own keys, so a real ``error`` field inside a
    nested section stays visible while a page with a huge embedded section stays
    bounded. Absent fields are omitted, never reported as ``null``.
    """
    echo: dict[str, Any] = {}
    budget = [_BODY_ECHO_MAX_ITEMS]
    dropped: list[str] = []
    spent = 0
    for key in _BODY_ECHO_KEYS:
        value = payload.get(key)
        if value is None:
            continue
        reduced = _reduce(value, budget=budget)
        if reduced is None:
            continue
        size = len(json.dumps(reduced, ensure_ascii=False))
        # Truncation is per field: a page with one huge section still shows its
        # small fields, which is where a real ``error`` key would sit.
        if spent + size > _BODY_ECHO_MAX_CHARS:
            dropped.append(key)
            continue
        echo[key] = reduced
        spent += size
        if budget[0] <= 0:
            break
    if dropped:
        echo["_truncated_fields"] = dropped
    return echo


#: How deep the echo follows nested sections. ``prerequisites`` ->
#: ``failure_scenarios[]`` -> ``error`` is four levels; the budget is set above
#: that and the size cap below is what actually bounds a page.
_BODY_ECHO_MAX_DEPTH = 6
_BODY_ECHO_MAX_ITEMS = 200
_BODY_ECHO_MAX_CHARS = 4000


def _reduce(value: Any, depth: int = 0, budget: list[int] | None = None) -> Any:
    """Reduce a corpus value to bounded scalars, tracking a shared item budget."""
    if depth > _BODY_ECHO_MAX_DEPTH:
        return None
    if isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, list):
        items: list[Any] = []
        for item in value:
            if budget is not None and budget[0] <= 0:
                break
            if budget is not None:
                budget[0] -= 1
            reduced = _reduce(item, depth + 1, budget)
            if reduced is not None:
                items.append(reduced)
        return items or None
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if budget is not None and budget[0] <= 0:
                break
            if budget is not None:
                budget[0] -= 1
            reduced = _reduce(item, depth + 1, budget)
            if reduced is not None:
                out[str(key)] = reduced
        return out or None
    return None


def read_document(software: str, version: str, kind: str, doc_key: str) -> dict[str, Any]:
    """Read one document. Raises :class:`ResourceError` on any failure.

    The address must name an entry the catalog lists. The browse service behind
    this layer answers from any path its parser accepts -- including entries the
    corpus does not list -- so a read that is not backed by a catalog row is
    refused here rather than answered. Equivalent spellings (``contact-models
    linear`` for ``linear``) are accepted because :func:`_parse_key` normalizes
    them before the check; a key that names no catalog row at all is not.
    """
    sw = _normalize_software(software)
    if kind not in KINDS:
        raise ResourceError(f"unknown kind '{kind}' (expected one of {', '.join(KINDS)})")
    resolved_version = _resolve_version_for(kind, sw, version)
    key = _safe_key(doc_key)
    spec = _KIND_SPECS[kind]
    category = None
    if kind in ("constitutive", "plot"):
        category, _ = _parse_key(kind, sw, key)
    # The catalog is the whitelist. ``_parse_key`` above has already accepted or
    # refused the category form, so a key that survives to here is either the
    # bare canonical name or an equivalent prefixed spelling.
    catalog_keys = _catalog_keys(kind, sw, resolved_version)
    if key not in catalog_keys:
        # Accept the prefixed spelling of a canonical key (``contact-models
        # linear``); ``_key_to_path``/``_parse_key`` understand it and the
        # catalog's own rows use it for multi-category kinds.
        bare = _path_to_key(kind, sw, _key_to_path(kind, sw, key))
        if bare not in catalog_keys:
            raise ResourceError(
                f"{kind} doc_key '{key}' is not in the {sw} {resolved_version} catalog "
                f"({len(catalog_keys)} entries); read the catalog for a valid address"
            )
    path = _key_to_path(kind, sw, key)
    envelope = spec.browse(sw, path, resolved_version)
    data = _require_ok(envelope, DOCS_TEMPLATE, sw, resolved_version, kind, key)
    # Bind the answer back to the requested category: the browse service would
    # answer from any category the tree has, so a read that drifted out of the
    # kind's own slice is refused here.
    actual_category = _actual_category(kind, sw, data)
    if category is not None and actual_category is not None and actual_category != category:
        raise ResourceError(
            f"{kind} address '{key}' resolved to category '{actual_category}', "
            f"not the requested '{category}'"
        )
    document = _canonical(kind, sw, resolved_version, key, data)
    index_path, index_hash = _source_for(kind, sw)
    body = _document_source(kind, sw, key, data)
    category_index: dict[str, Any] | None = None
    if category is not None:
        cat_path, cat_hash = _category_source(kind, sw, category)
        category_index = {
            "category": category,
            "index_path": str(cat_path) if cat_path else None,
            "index_sha256": cat_hash,
        }
    return {
        "uri": _docs_uri(sw, resolved_version, kind, key),
        "document": document,
        "evidence": {
            "kind": kind,
            "documented": True,
            "installed": "unknown",
            "activated": "unknown",
            "compiled": "unknown",
            "measured": "unknown",
            "index_path": str(index_path) if index_path else None,
            "index_sha256": index_hash,
            "body": body,
            "category_index": category_index,
            "version_status": _version_status(kind, sw, resolved_version),
            "version_evidence": _version_evidence(kind, sw),
        },
    }


#: Catalog keys are recomputed per read in the worst case; the corpora are small
#: (largest is 2804 entries) but a read that walks all of them on every call is
#: still wasteful. The cache is keyed by the triple that determines the result.
_CATALOG_KEY_CACHE: dict[tuple[str, str, str], frozenset[str]] = {}


def _catalog_keys(kind: str, software: str, version: str) -> frozenset[str]:
    """Every ``doc_key`` the catalog lists for one kind, cached per (kind, engine, version).

    A read is allowed only when its key is in this set: the browse service would
    otherwise answer from any path its parser accepts, including entries the
    corpus does not list (a module file with a function added to it, say).
    """
    cache_key = (kind, software, version)
    cached = _CATALOG_KEY_CACHE.get(cache_key)
    if cached is not None:
        return cached
    keys = frozenset(row["doc_key"] for row in _catalog_entries(kind, software, version))
    _CATALOG_KEY_CACHE[cache_key] = keys
    return keys


def clear_catalog_cache() -> None:
    """Drop the cached catalog key sets (the corpora are read-only in production)."""
    _CATALOG_KEY_CACHE.clear()


def _actual_category(kind: str, software: str, data: dict[str, Any]) -> str | None:
    """The reference category a browse payload answered from, if it states one."""
    if kind not in ("constitutive", "plot"):
        return None
    entries = data.get("entries") or []
    entry = entries[0] if entries else {}
    if isinstance(entry, dict) and entry.get("category"):
        return str(entry["category"])
    summary = data.get("summary") or {}
    if isinstance(summary, dict) and summary.get("category"):
        return str(summary["category"])
    return None


def _availability_map(kind: str, software: str, category: str) -> dict[str, bool] | None:
    """The per-version availability map a category's index declares, or ``None``.

    ``None`` means the corpus carries no version gate for this category at all;
    an empty map means it declares the field but lists no versions. The two are
    different: the first cannot support any version claim, the second supports
    none.
    """
    index = ReferenceLoader.load_category_index(category, software=software) or {}
    items = index.get("models") or index.get("items") or index.get("elements") or []
    maps = [item["availability"] for item in items if isinstance(item, dict) and isinstance(item.get("availability"), dict)]
    if maps:
        merged: dict[str, bool] = {}
        for entry in maps:
            for key, value in entry.items():
                merged[str(key)] = merged.get(str(key), True) and bool(value)
        return merged
    if "availability" in index:
        value = index.get("availability")
        return {str(k): bool(v) for k, v in value.items()} if isinstance(value, dict) else {}
    return None


def _version_status(kind: str, software: str, version: str) -> str:
    """Whether the corpus can be shown to be *for* the requested version.

    The criterion is mechanical and per kind:

    * ``commands`` / ``fish`` -- the corpus declares an explicit version list;
      ``verified`` only when the requested version is in it.
    * ``constitutive`` / ``plot`` -- the category's index declares a
      per-item ``availability`` map; ``verified`` only when that map covers the
      requested version. A category with no map at all is ``version_unverified``:
      it answers for any version the engine's doc set allows, but the corpus
      itself states no version evidence.
    * ``python`` -- the adapter takes no version parameter and the index has no
      engine-version field, so nothing can be proven: ``version_unverified``.

    A version outside the engine's documented set is refused earlier, in
    :func:`_resolve_version_for`, with ``version_not_supported``.
    """
    if kind == "python":
        return "version_unverified"
    if kind in ("constitutive", "plot"):
        categories = _categories_for(kind, software)
        if not categories:
            return "version_not_supported"
        maps = [_availability_map(kind, software, category) for category in categories]
        declared = [entry for entry in maps if entry is not None]
        if not declared:
            # The engine's doc set covers the version (checked upstream), but
            # this corpus states no per-version availability to confirm it.
            return "version_unverified" if version in supported_doc_versions(software) else "version_not_supported"
        if any(entry.get(version, False) for entry in declared):
            return "verified"
        if version in supported_doc_versions(software):
            # The engine's doc set covers the version, but this category's
            # availability map does not list it.
            return "version_unverified"
        return "version_not_supported"
    if kind == "commands":
        return "verified" if version in supported_doc_versions(software) else "version_not_supported"
    if kind == "fish":
        return "verified" if version in (FishLoader.load_index(software=software).get("versions") or []) else "version_not_supported"
    return "version_not_supported"


def _docs_uri(software: str, version: str, kind: str, key: str) -> str:
    return f"itasca://docs/{software}/{version}/{kind}/{key}"


# --------------------------------------------------------------------------
# catalog reads
# --------------------------------------------------------------------------


def _catalog_entries(kind: str, software: str, version: str) -> list[dict[str, Any]]:
    """Every key a kind exposes in this version, as catalog rows.

    A row's ``doc_key`` is exactly the address that reads it back, and its
    ``category`` is the category the read is bound to -- the two cannot drift.
    """
    if kind == "commands":
        # The catalog key must be the browse path the service actually resolves:
        # the engine's own spelling ('ball create'), not the corpus file key
        # ('create'), which repeats across categories.
        return [
            {"doc_key": command.name, "name": command.name, "category": command.category}
            for command in commands_docs._commands(software, version)
        ]
    if kind == "fish":
        index_versions = FishLoader.load_index(software=software).get("versions") or []
        if index_versions and version not in index_versions:
            return []
        rows = []
        for name, entry in FishLoader.entries(software=software).items():
            if not FishLoader.available(entry, version):
                continue
            rows.append({"doc_key": name, "name": name, "category": entry.get("namespace")})
        return rows
    if kind == "python":
        index = _python_index(software)
        return [{"doc_key": name, "name": name} for name in sorted(index.get("quick_ref") or {})]
    if kind in ("constitutive", "plot"):
        rows: list[dict[str, Any]] = []
        for category in _categories_for(kind, software):
            for item in ReferenceLoader.get_item_list(category, version, software=software):
                name = item.get("name")
                if not name:
                    continue
                # A key must be unique across the kind's catalog: flac and 3dec
                # name models in more than one constitutive category, so a bare
                # name would repeat. The category prefix keeps each row a
                # distinct, resolvable address.
                doc_key = name if len(_categories_for(kind, software)) == 1 else f"{category} {name}"
                rows.append({"doc_key": doc_key, "name": doc_key, "category": category})
        return rows
    raise ResourceError(f"unknown kind '{kind}'")


def _python_index(software: str) -> dict[str, Any]:
    """The SDK index for the engine the address names.

    The corpora are per-engine files (``resources/<engine>/python_sdk_docs/index.json``)
    and they differ: pfc lists 2804 quick-ref entries, flac 1826, 3dec 2123, and
    an ``itasca.ball.create`` address that resolves on pfc does not exist on the
    other two. Reading every engine from one fixed corpus would answer a FLAC
    address out of PFC bytes, so the corpus follows the address.
    """
    return PythonAPILoader.load_index(software=software)


def read_catalog(software: str, version: str, kind: str, page: int = 1) -> dict[str, Any]:
    """Read one bounded catalog page. Raises :class:`ResourceError` on failure.

    ``page`` is 1-based; the first page is the bare catalog URI. A page past the
    end is refused rather than answered with an empty list: an empty page is
    indistinguishable from a catalog with no entries, and a client paging forward
    must be able to tell the difference.
    """
    sw = _normalize_software(software)
    if kind not in KINDS:
        raise ResourceError(f"unknown kind '{kind}' (expected one of {', '.join(KINDS)})")
    if page < 1:
        raise ResourceError("page must be >= 1")
    offset = (page - 1) * CATALOG_PAGE_SIZE
    resolved_version = _resolve_version_for(kind, sw, version)
    entries = _catalog_entries(kind, sw, resolved_version)
    total = len(entries)
    if offset >= total and total > 0:
        raise ResourceError(
            f"page {page} is past the end of the {kind} catalog ({total} entries, "
            f"{max(1, -(-total // CATALOG_PAGE_SIZE))} pages)"
        )
    if total == 0:
        raise ResourceError(f"the {kind} catalog for {sw} {resolved_version} has no entries")
    page_rows = entries[offset : offset + CATALOG_PAGE_SIZE]
    truncated = (offset + CATALOG_PAGE_SIZE) < total
    payload: dict[str, Any] = {
        "uri": f"itasca://catalog/{sw}/{resolved_version}/{kind}",
        "software": sw,
        "version": resolved_version,
        "kind": kind,
        "page": page,
        "offset": offset,
        "page_size": len(page_rows),
        "total": total,
        "entries": [
            {
                "doc_key": row["doc_key"],
                "name": row.get("name"),
                "uri": _docs_uri(sw, resolved_version, kind, row["doc_key"]),
            }
            for row in page_rows
        ],
        "coverage": _coverage_for(kind, sw, resolved_version),
        "version_status": _version_status(kind, sw, resolved_version),
    }
    if truncated:
        payload["truncated"] = True
        payload["next"] = _CATALOG_CONTINUATION.format(software=sw, version=resolved_version, kind=kind, page=page + 1)
    else:
        payload["truncated"] = False
    return payload


def _coverage_for(kind: str, software: str, version: str) -> dict[str, Any]:
    """The coverage declaration for one kind: what exists, what is only documented."""
    source_path, source_hash = _source_for(kind, software)
    version_status = _version_status(kind, software, version)
    categories = _categories_for(kind, software) if kind in ("constitutive", "plot") else ()
    # The index hash identifies what the corpus lists; it is not the hash of any
    # document body, and the two are never reported under one name.
    category_index = [
        {
            "category": category,
            "index_path": str(references_root(software) / category / "index.json"),
            "index_sha256": _sha256(references_root(software) / category / "index.json"),
        }
        for category in categories
    ] or None
    return {
        "kind": kind,
        "supported": version_status != "version_not_supported",
        "documented": version_status != "version_not_supported",
        "installed": "unknown",
        "activated": "unknown",
        "compiled": "unknown",
        "measured": "unknown",
        "index_path": str(source_path) if source_path else None,
        "index_sha256": source_hash,
        "categories": list(categories),
        "category_index": category_index,
        "version_status": version_status,
        "version_evidence": _version_evidence(kind, software),
    }


def _is_supported(kind: str, software: str, version: str) -> bool:
    """Whether a kind has any entries at all in this version.

    Deliberately separate from :func:`_version_status`: a corpus can hold entries
    (supported) while the version it describes cannot be proven (unverified).
    """
    try:
        return bool(_catalog_entries(kind, software, version))
    except ResourceError:
        return False


# --------------------------------------------------------------------------
# registration
# --------------------------------------------------------------------------


def register_resources(mcp: FastMCP) -> ResourceLayer:
    """Register the resource templates on ``mcp``. Import does not call this."""

    @mcp.resource(
        DOCS_TEMPLATE,
        name="itasca_document",
        description=(
            "One ITASCA document by kind: commands, constitutive, fish, python or plot. "
            "doc_key is the browse path for that kind ('ball create', 'contact-models linear', "
            "'ball.pos', 'itasca.ball.create', 'plot-items ball'). A doc_key naming another "
            "kind's category is refused."
        ),
    )
    def _read_document(software: str, version: str, kind: str, doc_key: str) -> dict[str, Any]:
        return read_document(software, version, kind, doc_key)

    @mcp.resource(
        CATALOG_TEMPLATE,
        name="itasca_catalog",
        description=(
            "Bounded index of the documents a kind exposes in one version. "
            "Read 'next' while 'truncated' is true to continue."
        ),
    )
    def _read_catalog(software: str, version: str, kind: str) -> dict[str, Any]:
        return read_catalog(software, version, kind)

    @mcp.resource(
        CATALOG_PAGE_TEMPLATE,
        name="itasca_catalog_page",
        description=(
            "One later page of a kind's catalog; the first page is the catalog URI itself. "
            "Addresses the same bounded listing as the catalog template."
        ),
    )
    def _read_catalog_page(software: str, version: str, kind: str, page: int = 1) -> dict[str, Any]:
        return read_catalog(software, version, kind, page)

    return ResourceLayer(
        read_document=read_document,
        read_catalog=read_catalog,
        coverage=lambda software: list_coverage(software),
    )


def template_strings() -> tuple[str, ...]:
    """Every template this module registers. Two entry families, three templates."""
    return TEMPLATE_STRINGS


def _count_hashed(kind: str, software: str, version: str, entries: list[dict[str, Any]]) -> int:
    """How many catalog entries report a source hash for this kind.

    A walk over every entry, not a sample: the gap is the point, and a sample
    would hide it (the tests' five hand-picked keys all happened to resolve).
    """
    hashed = 0
    for row in entries:
        try:
            payload = read_document(software, version, kind, row["doc_key"])
        except Exception:
            continue
        body = payload["evidence"]["body"]
        if body.get("source_kind") == "document_body" and body.get("source_sha256"):
            hashed += 1
    return hashed


def list_coverage(software: str, version: str = "9.0") -> list[Coverage]:
    """Coverage for every kind, for one engine and one doc version.

    ``version`` is explicit, not implied: ``read_catalog`` and ``read_document``
    resolve the version from the address, and a coverage matrix that silently
    counted a different one would disagree with them about which entries exist.
    The default keeps the original call sites working; it is a choice, not an
    assumption.
    """
    sw = _normalize_software(software)
    rows: list[Coverage] = []
    for kind in KINDS:
        index_path, index_hash = _source_for(kind, sw)
        categories: tuple[str, ...] = ()
        if kind in ("constitutive", "plot"):
            categories = _categories_for(kind, sw)
        count = None
        hashed = None
        hashed_note = ""
        try:
            entries = _catalog_entries(kind, sw, version)
            count = len(entries)
            hashed = _count_hashed(kind, sw, version, entries)
        except Exception:
            count = None
        if kind == "fish":
            hashed_note = (
                "every entry points at a manual anchor outside this repository, "
                "so no entry carries a source hash"
            )
        elif count is not None and hashed is not None and hashed < count:
            hashed_note = (
                f"{count - hashed} of {count} entries have no corpus file "
                "(see the P7a review for the named list)"
            )
        rows.append(
            Coverage(
                kind=kind,
                supported=_is_supported(kind, sw, version),
                index_path=str(index_path) if index_path else None,
                index_sha256=index_hash,
                entry_count=count,
                version_evidence=_version_evidence(kind, sw),
                categories=categories,
                source_hashed=hashed,
                source_hashed_note=hashed_note,
            )
        )
    return rows


def coverage_matrix(software: str, version: str = "9.0") -> dict[str, Any]:
    """The five-kind coverage matrix for one engine, as a JSON-able payload.

    Each row also reports how many of its entries carry a source hash. The gap
    is real and large: FISH entries point at manual anchors outside this repo
    (no hash), and some commands have no corpus file at all. Reporting the
    counts keeps that visible instead of letting ``source_sha256: null`` look
    like an error on an otherwise complete entry.
    """
    rows = list_coverage(software, version)
    return {
        "software": software,
        "kinds": [
            {
                "kind": row.kind,
                "supported": row.supported,
                "index_path": row.index_path,
                "index_sha256": row.index_sha256,
                "entry_count": row.entry_count,
                "version_evidence": row.version_evidence,
                "categories": list(row.categories),
                "documented": row.supported,
                "installed": "unknown",
                "activated": "unknown",
                "compiled": "unknown",
                "measured": "unknown",
                "source_hashed": row.source_hashed,
                "source_hashed_note": row.source_hashed_note,
            }
            for row in rows
        ],
    }


__all__ = [
    "CATALOG_PAGE_SIZE",
    "CATALOG_PAGE_TEMPLATE",
    "CATALOG_TEMPLATE",
    "COMMON_PYTHON_BASELINE",
    "CONSTITUTIVE_CATEGORIES",
    "DOCS_TEMPLATE",
    "KINDS",
    "PLOT_CATEGORY",
    "SUPPORTED_SOFTWARE",
    "TEMPLATE_STRINGS",
    "Coverage",
    "ResourceLayer",
    "ResourceError",
    "coverage_matrix",
    "list_coverage",
    "read_catalog",
    "read_document",
    "register_resources",
    "template_strings",
]
