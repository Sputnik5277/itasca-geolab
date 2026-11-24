"""P7a resource thin layer: the three templates, real reads, and the negative cases.

These tests use a real in-memory FastMCP server and a real ``Client`` -- the same
path a production client takes. Nothing here registers on the production server,
connects to a bridge, or touches the authorization database.

Two rules govern the comparisons in this file:

* The resource channel and the *old tool channel* are compared through a
  projection defined here, not through helpers imported from the module under
  test. ``_project`` below is written against the corpus, so a bug in the
  module's own projection cannot make both sides agree.
* Every expected value that comes from the corpus is read from the corpus in
  the test, then asserted non-empty. A test that compares two empty strings
  would pass on a page with no content.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from fastmcp import Client, FastMCP  # noqa: E402

from itasca_personal import doc_resource  # noqa: E402

SOFTWARE = "pfc"
VERSION = "9.0"

# One real key per kind, chosen to be present in the 9.0 corpus.
REAL_KEYS = {
    "commands": "ball create",
    "constitutive": "linear",
    "fish": "ball.pos",
    "python": "itasca.ball.create",
    "plot": "ball",
}

#: Keys the Python corpora share through the ``_common`` baseline. They are real
#: entries, but reading one does not show which engine answered -- a test that
#: proves per-engine isolation has to pick an engine-specific key.
_COMMON_PYTHON_KEYS = frozenset({
    "itasca.add_save_variable",
    "itasca.clear_save_variables",
    "itasca.command",
    "itasca.cycle",
    "itasca.timestep",
    "itasca.mech_age",
    "itasca.dim",
})


RICH_KEYS = {
    "commands": "ball create",
    "constitutive": "linear",
    "fish": "ball.pos",
    "python": "itasca.ball.create",
    "plot": "ball",
}


# --------------------------------------------------------------------------
# the test-side projection (independent of the module's own)
# --------------------------------------------------------------------------


def _project(kind: str, software: str, version: str, key: str, payload: dict) -> dict:
    """Project a browse/resource payload onto the compared fields.

    Written here on purpose: it reads the corpus shapes directly (entry-level
    fields plus the nested ``doc``/overview the source puts on the entry) so a
    defect in the module's projection cannot make both sides match.
    """
    entries = payload.get("entries") or []
    entry = entries[0] if entries else {}
    if not isinstance(entry, dict):
        entry = {}
    nested = entry.get("doc") if isinstance(entry.get("doc"), dict) else {}
    summary = payload.get("summary") or {}
    if not isinstance(summary, dict):
        summary = {}

    def first(*values):
        return next((value for value in values if value is not None), None)

    return {
        "kind": kind,
        "doc_key": key,
        "software": software,
        "version": version,
        "name": first(entry.get("name"), entry.get("command"), entry.get("item"), nested.get("command"), nested.get("name"), key),
        "signature": first(entry.get("signature"), entry.get("syntax"), nested.get("signature"), nested.get("syntax")),
        "description": first(entry.get("description"), nested.get("description")),
        "category": first(entry.get("category"), nested.get("category"), summary.get("category")),
        "available_in": first(entry.get("available_in"), nested.get("available_in"), summary.get("available_in")),
        "count": summary.get("count"),
        "source_path": first(summary.get("path"), summary.get("module_path")),
    }


def _diff(projected: dict, other: dict) -> dict:
    return {
        field: {"left": projected.get(field), "right": other.get(field)}
        for field in projected
        if projected.get(field) != other.get(field)
    }


@pytest.fixture()
def server() -> FastMCP:
    """A fresh in-memory server with only the P7a resources registered."""
    mcp = FastMCP("p7a-test")
    doc_resource.register_resources(mcp)
    return mcp


@pytest.fixture()
def tool_server() -> FastMCP:
    """An in-memory server with the *old* tool registered next to the resources.

    The old ``itasca_browse_doc`` tool is registered on the same instance, so a
    resource read and a tool call in one test are answered by the same corpus
    through two different channels -- which is the comparison the plan asks for.
    """
    from itasca_mcp.tools import browse_doc

    mcp = FastMCP("p7a-tool-test")
    browse_doc.register(mcp)
    doc_resource.register_resources(mcp)
    return mcp


async def _read(server: FastMCP, uri: str):
    async with Client(server) as client:
        return await client.read_resource(uri)


async def _call_tool(server: FastMCP, name: str, arguments: dict):
    async with Client(server) as client:
        return await client.call_tool(name, arguments)


async def _templates(server: FastMCP) -> list[str]:
    async with Client(server) as client:
        return sorted(template.uriTemplate for template in await client.list_resource_templates())


# --------------------------------------------------------------------------
# 1. templates: two entry families, three registered templates
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_registered_templates_are_exactly_the_documented_three(server: FastMCP):
    """The plan's template list and the registered list must be the same three.

    Two entry families (one document, one bounded index); the index needs a
    second template for continuation. Nothing here is allowed to claim two.
    """
    templates = await _templates(server)
    assert templates == sorted(doc_resource.TEMPLATE_STRINGS)
    assert len(templates) == 3
    assert doc_resource.DOCS_TEMPLATE in templates
    assert doc_resource.CATALOG_TEMPLATE in templates
    assert doc_resource.CATALOG_PAGE_TEMPLATE in templates


def test_template_strings_match_the_constants():
    assert doc_resource.template_strings() == doc_resource.TEMPLATE_STRINGS
    assert len(doc_resource.TEMPLATE_STRINGS) == 3


@pytest.mark.asyncio
async def test_templates_have_the_address_parameters(server: FastMCP):
    """The template must carry software/version/kind/doc_key -- a ``{path:path}``
    form was measured to fail registration in the plan's probe."""
    async with Client(server) as client:
        templates = {t.uriTemplate: t for t in await client.list_resource_templates()}
    docs = templates[doc_resource.DOCS_TEMPLATE]
    assert docs.name == "itasca_document"
    assert "doc_key" in docs.uriTemplate
    assert templates[doc_resource.CATALOG_TEMPLATE].name == "itasca_catalog"


# --------------------------------------------------------------------------
# 2. real reads against the old tool channel, through the test-side projection
# --------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", sorted(REAL_KEYS))
async def test_real_entry_matches_the_old_tool_channel(tool_server: FastMCP, kind: str):
    """A resource read and ``itasca_browse_doc`` must agree on every compared field.

    The tool is the *existing* one, called through a real Client. The projection
    is ``_project`` from this file, never a helper imported from the module.
    """
    key = REAL_KEYS[kind]
    uri = f"itasca://docs/{SOFTWARE}/{VERSION}/{kind}/{key.replace(' ', '%20')}"
    resource_payload = json.loads((await _read(tool_server, uri))[0].text)

    source = doc_resource._KIND_SPECS[kind].source
    path = doc_resource._key_to_path(kind, SOFTWARE, key)
    tool_result = await _call_tool(
        tool_server,
        "itasca_browse_doc",
        {"software": SOFTWARE, "source": source, "path": path, "version": VERSION},
    )
    tool_payload = json.loads(tool_result.content[0].text)

    tool_projected = _project(kind, SOFTWARE, VERSION, key, tool_payload.get("data") or {})
    # The resource channel answers the same page; its document projection plus
    # its body echo is what the tool's payload carries under entries[0].doc.
    resource_document = resource_payload["document"]
    resource_projected = _project(kind, SOFTWARE, VERSION, key, {"entries": [{"doc": resource_document}]})

    mismatches = _diff(tool_projected, resource_projected)
    # `count` and `source_path` come from the tool's summary, which the resource
    # channel does not echo; compare them only when the resource states them.
    mismatches.pop("count", None)
    mismatches.pop("source_path", None)
    assert not mismatches, f"{kind} '{key}' tool/resource mismatch: {mismatches}"

    # The body echo must be the same page's content, not an empty shell.
    # Every echoed field the tool channel also reports is compared by value --
    # comparing only ``description``, and only when it is non-empty, lets a
    # tampered signature or syntax pass unnoticed.
    body = resource_document.get("body") or {}
    assert body, f"{kind} '{key}' has no body echo"
    truncated = set(body.get("_truncated_fields") or ())
    compared = 0
    for field in ("description", "signature", "syntax"):
        if field in truncated:
            # The echo dropped this field for size; the module says so.
            continue
        if field not in body:
            # A field the page does not carry is not a mismatch -- only a field
            # both channels report has to agree.
            continue
        if tool_projected.get(field) is None:
            continue
        assert body[field] == tool_projected[field], (
            f"{kind} '{key}' body.{field} differs from the tool channel: "
            f"{body[field]!r} != {tool_projected[field]!r}"
        )
        compared += 1
    assert compared >= 1, (
        f"{kind} '{key}' compared no body field against the tool channel; "
        f"body keys={sorted(body)} truncated={sorted(truncated)}"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", sorted(RICH_KEYS))
async def test_comparison_includes_a_non_empty_key_value(server: FastMCP, kind: str):
    """The value comparison must have something real to compare."""
    key = RICH_KEYS[kind]
    result = await _read(server, f"itasca://docs/{SOFTWARE}/{VERSION}/{kind}/{key.replace(' ', '%20')}")
    payload = json.loads(result[0].text)
    document = payload["document"]

    assert document["description"], f"{kind} '{key}' has an empty description"
    assert document["version"] == VERSION
    assert payload["evidence"]["version_evidence"]
    assert payload["evidence"]["index_sha256"]
    assert payload["evidence"]["index_path"]
    assert payload["evidence"]["documented"] is True
    assert payload["evidence"]["installed"] == "unknown"
    assert payload["evidence"]["activated"] == "unknown"
    assert payload["evidence"]["compiled"] == "unknown"
    assert payload["evidence"]["measured"] == "unknown"


@pytest.mark.asyncio
async def test_projection_would_catch_a_tampered_value(server: FastMCP):
    """A negative case proving the comparison is on values, not field names."""
    key = "ball create"
    result = await _read(server, f"itasca://docs/{SOFTWARE}/{VERSION}/commands/{key.replace(' ', '%20')}")
    payload = json.loads(result[0].text)

    tampered = json.loads(json.dumps(payload))
    tampered["document"]["description"] = "a description that was never in the corpus"

    honest = _project("commands", SOFTWARE, VERSION, key, {"entries": [{"doc": payload["document"]}]})
    changed = _project("commands", SOFTWARE, VERSION, key, {"entries": [{"doc": tampered["document"]}]})

    assert _diff(honest, honest) == {}
    assert _diff(honest, changed) != {}
    assert "description" in _diff(honest, changed)


@pytest.mark.asyncio
async def test_projection_would_catch_a_dropped_field(server: FastMCP):
    """Dropping a populated field must be caught too, not only changing one."""
    key = "linear"
    result = await _read(server, f"itasca://docs/{SOFTWARE}/{VERSION}/constitutive/{key}")
    payload = json.loads(result[0].text)

    # ``description`` is the field this page actually populates; a dropped empty
    # field would not be caught by any projection.
    assert payload["document"]["description"]

    dropped = json.loads(json.dumps(payload))
    dropped["document"].pop("description", None)

    honest = _project("constitutive", SOFTWARE, VERSION, key, {"entries": [{"doc": payload["document"]}]})
    changed = _project("constitutive", SOFTWARE, VERSION, key, {"entries": [{"doc": dropped["document"]}]})

    assert "description" in honest
    assert _diff(honest, changed) != {}
    assert "description" in _diff(honest, changed)


# --------------------------------------------------------------------------
# 3. kind <-> category binding
# --------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kind,uri,forbidden",
    [
        # ``ball`` is a plot-items entry; a constitutive address for it is a
        # cross-category read, not a missing one, so the whitelist refuses it.
        ("constitutive", "itasca://docs/pfc/9.0/constitutive/ball", "plot-items"),
        # ``ball`` again, aimed at constitutive: same entry, wrong kind.
        ("plot", "itasca://docs/pfc/9.0/plot/contact-models%20linear", "contact-models"),
    ],
)
async def test_kind_cannot_reach_another_category(server: FastMCP, kind: str, uri: str, forbidden: str):
    """A constitutive address must not resolve a plot-items document and vice versa.

    The browse service behind the resource answers from any category the
    reference tree has, so the binding has to be enforced by the resource layer
    itself -- a category constant check alone would not stop the read.
    """
    with pytest.raises(Exception) as excinfo:
        await _read(server, uri)
    message = str(excinfo.value)
    # Either the catalog whitelist refuses the key outright, or the category
    # binding refuses the resolution. Both are correct rejections.
    assert (
        "is not in the" in message
        or "does not name" in message
        or "not the requested" in message
        or "not found" in message
    ), message


@pytest.mark.asyncio
async def test_multi_word_key_cannot_smuggle_a_category(server: FastMCP):
    """A key that names another category explicitly is refused, not re-parsed."""
    with pytest.raises(Exception) as excinfo:
        await _read(server, "itasca://docs/pfc/9.0/constitutive/plot-items%20ball")
    assert "plot-items" in str(excinfo.value)


@pytest.mark.asyncio
async def test_multi_category_engine_refuses_a_bare_ambiguous_name(server: FastMCP):
    """flac has two constitutive categories; a bare name is not an address."""
    with pytest.raises(Exception) as excinfo:
        await _read(server, "itasca://docs/flac/9.0/constitutive/zone-interface")
    assert "ambiguous" in str(excinfo.value) or "does not name" in str(excinfo.value)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "software,uri",
    [
        ("flac", "itasca://docs/flac/9.0/constitutive/interface-and-joints%20zone-interface"),
        ("3dec", "itasca://docs/3dec/9.0/constitutive/joint-models%20ratestate"),
    ],
)
async def test_prefixed_key_reads_back_in_its_own_category(server: FastMCP, software: str, uri: str):
    """A prefixed key resolves, and the answer is bound to the prefixed category."""
    payload = json.loads((await _read(server, uri))[0].text)
    assert payload["document"]["software"] == software
    assert payload["document"]["description"]
    category = uri.split("/")[-1].split("%20")[0]
    assert payload["document"]["category"] == category
    assert payload["evidence"]["category_index"]["category"] == category


def test_categories_are_declared_not_inferred():
    """The constitutive category list is a declaration, and plot comes from the tree."""
    assert doc_resource.CONSTITUTIVE_CATEGORIES["pfc"] == ("contact-models",)
    assert set(doc_resource.CONSTITUTIVE_CATEGORIES["flac"]) == {"constitutive-models", "interface-and-joints"}
    assert doc_resource._categories_for("plot", "pfc") == ("plot-items",)


# --------------------------------------------------------------------------
# 4. cross-product consistency: catalog -> read -> same corpus
# --------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("software", ["pfc", "flac", "3dec"])
async def test_catalog_then_read_are_consistent_per_product(server: FastMCP, software: str):
    """A catalog key must read back, and the read must come from that product's corpus.

    The Python corpora are per-engine files that genuinely differ (pfc lists
    ``itasca.ball.create``, flac lists ``itasca.zone.field``); a read answered
    from another engine's corpus would report that engine's source path.
    """
    catalog = json.loads((await _read(server, f"itasca://catalog/{software}/{VERSION}/python"))[0].text)
    assert catalog["total"] > 0
    assert catalog["software"] == software
    assert catalog["coverage"]["index_path"].replace("\\", "/").endswith(f"{software}/python_sdk_docs/index.json")
    keys = [entry["doc_key"] for entry in catalog["entries"]]
    assert keys == sorted(keys)
    assert len(keys) == len(set(keys))

    sample = keys[0]
    read = json.loads((await _read(server, f"itasca://docs/{software}/{VERSION}/python/{sample}"))[0].text)
    assert read["document"]["doc_key"] == sample
    assert read["document"]["software"] == software
    # The address is answered from this engine's corpus: the index is the
    # engine's own file, and the body is either that engine's file or the
    # shared ``_common`` baseline -- never another engine's corpus.
    body = read["evidence"]["body"]
    assert body["source_pointer"]
    assert body["source_pointer"].startswith((f"{software}/", "_common/")), body
    assert body["source_sha256"]
    assert read["evidence"]["version_status"] == "version_unverified"
    # The catalog's own index hash is the engine's index file.
    assert read["evidence"]["index_path"].replace("\\", "/").endswith(f"{software}/python_sdk_docs/index.json")


@pytest.mark.asyncio
async def test_python_corpus_differs_between_products(server: FastMCP):
    """The three engines' Python corpora are not one shared file: pfc has an entry
    the other two do not, and the resource must not answer it from pfc bytes."""
    pfc = json.loads((await _read(server, "itasca://docs/pfc/9.0/python/itasca.ball.create"))[0].text)
    assert pfc["evidence"]["body"]["source_pointer"].startswith("pfc/")
    assert pfc["document"]["signature"]

    for software in ("flac", "3dec"):
        with pytest.raises(Exception):
            await _read(server, f"itasca://docs/{software}/9.0/python/itasca.ball.create")


@pytest.mark.asyncio
async def test_python_reads_a_real_flac_entry_from_flac_bytes(server: FastMCP):
    """A FLAC python entry is answered from FLAC bytes, not from the PFC corpus.

    The key is taken from the catalog rather than hardcoded: the catalog is the
    whitelist, and a hardcoded key that is not in it is refused.
    """
    catalog = json.loads((await _read(server, "itasca://catalog/flac/9.0/python"))[0].text)
    # The catalog is sorted, and the first entries are the shared ``_common``
    # baseline. Pick one the engine owns, so the test proves FLAC bytes are read
    # rather than the shared baseline.
    entries = [row["doc_key"] for row in catalog["entries"]]
    flac_only = [k for k in entries if k not in _COMMON_PYTHON_KEYS]
    assert flac_only, "the FLAC catalog has no engine-specific python entries"
    key = flac_only[0]
    payload = json.loads((await _read(server, f"itasca://docs/flac/9.0/python/{key}"))[0].text)
    pointer = payload["evidence"]["body"]["source_pointer"]
    assert pointer.startswith("flac/"), payload["evidence"]["body"]
    assert payload["evidence"]["body"]["source_sha256"]
    assert payload["document"]["software"] == "flac"


@pytest.mark.asyncio
async def test_cross_product_negative_is_checked_against_the_corpus(server: FastMCP):
    """The negative case is confirmed against the corpus, not assumed.

    The FLAC index keys modules relative to ``itasca``, so the check reads the
    index's own shape rather than guessing a spelling.
    """
    from itasca_mcp.knowledge.python_api import PythonAPILoader

    flac_index = PythonAPILoader.load_index(software="flac")
    quick_ref = flac_index.get("quick_ref") or {}
    modules = flac_index.get("modules") or {}
    assert "itasca.ball.create" not in quick_ref
    assert "ball.create" not in quick_ref
    assert "zone.field" in modules, sorted(modules)
    assert (modules.get("zone.field") or {}).get("file", "").startswith("flac/")


# --------------------------------------------------------------------------
# 5. version evidence
# --------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("version", ["5.0", "8.0", "9.8", "abc"])
async def test_unknown_version_is_refused_for_every_kind(server: FastMCP, version: str):
    """A version the engine's corpus does not cover fails, for every kind.

    The Python kind is included: it previously answered 5.0/8.0/9.8 with an
    unverified document instead of refusing.
    """
    for kind in doc_resource.KINDS:
        with pytest.raises(Exception) as excinfo:
            await _read(server, f"itasca://docs/{SOFTWARE}/{version}/{kind}/ball")
        message = str(excinfo.value)
        # The version is refused before the key is looked at, so the message
        # names the version; a key-whitelist message is also a refusal.
        assert (
            version in message
            or "is not in the" in message
            or "unsupported_version" in message
        ), message


@pytest.mark.asyncio
async def test_python_version_status_is_never_verified(server: FastMCP):
    """The Python corpus has no engine-version field, so it cannot be ``verified``."""
    payload = json.loads((await _read(server, f"itasca://docs/{SOFTWARE}/{VERSION}/python/itasca.ball.create"))[0].text)
    assert payload["evidence"]["version_status"] == "version_unverified"
    assert "no engine-version field" in payload["evidence"]["version_evidence"]
    assert "9.8" not in payload["evidence"]["version_evidence"]


@pytest.mark.asyncio
async def test_no_payload_claims_a_98_baseline(server: FastMCP):
    """The unsourced 9.8 claim is gone from the whole matrix."""
    for software in ("pfc", "flac", "3dec"):
        matrix = doc_resource.coverage_matrix(software)
        for row in matrix["kinds"]:
            evidence = row["version_evidence"] or ""
            assert "9.8 baseline" not in evidence, (software, row["kind"], evidence)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "software,kind,version,key",
    [
        ("pfc", "commands", "9.0", "ball create"),
        ("pfc", "fish", "9.0", "ball.pos"),
        ("pfc", "constitutive", "9.0", "linear"),
        ("3dec", "constitutive", "9.0", "joint-models ratestate"),
    ],
)
async def test_supported_versions_keep_their_source_evidence(server: FastMCP, software: str, kind: str, version: str, key: str):
    """A version the corpus covers stays readable, with its evidence intact."""
    uri = f"itasca://docs/{software}/{version}/{kind}/{key.replace(' ', '%20')}"
    payload = json.loads((await _read(server, uri))[0].text)
    assert payload["evidence"]["version_status"] in {"verified", "version_unverified"}
    assert payload["evidence"]["version_evidence"]


def test_version_status_criterion_is_mechanical():
    """The criterion is the corpus's own version list / availability map."""
    from itasca_mcp.knowledge.fish import FishLoader

    fish_versions = FishLoader.load_index(software=SOFTWARE).get("versions") or []
    assert doc_resource._version_status("fish", SOFTWARE, "9.0") == ("verified" if "9.0" in fish_versions else "version_not_supported")
    assert doc_resource._version_status("fish", SOFTWARE, "5.0") == "version_not_supported"
    assert doc_resource._version_status("python", SOFTWARE, "9.0") == "version_unverified"
    assert doc_resource._version_status("commands", SOFTWARE, "9.0") == "verified"


# --------------------------------------------------------------------------
# 6. provenance closure
# --------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", sorted(REAL_KEYS))
async def test_body_hash_is_bound_to_the_file_actually_read(server: FastMCP, kind: str):
    """The reported body hash must be the hash of the file the page came from."""
    key = REAL_KEYS[kind]
    payload = json.loads((await _read(server, f"itasca://docs/{SOFTWARE}/{VERSION}/{kind}/{key.replace(' ', '%20')}"))[0].text)
    body = payload["evidence"]["body"]
    if body["source_kind"] != "document_body":
        pytest.skip(f"{kind} body is a manual anchor, not a corpus file")
    assert body["source_path"]
    assert body["source_sha256"] == hashlib.sha256(Path(body["source_path"]).read_bytes()).hexdigest()
    assert body["source_bytes"] == Path(body["source_path"]).stat().st_size


@pytest.mark.asyncio
async def test_index_hash_and_body_hash_are_distinct_facts(server: FastMCP):
    """The index hash is not the body hash and is never reported under one name."""
    payload = json.loads((await _read(server, f"itasca://docs/{SOFTWARE}/{VERSION}/commands/ball%20create"))[0].text)
    evidence = payload["evidence"]
    assert evidence["index_sha256"]
    assert evidence["body"]["source_sha256"]
    assert evidence["index_sha256"] != evidence["body"]["source_sha256"]
    assert "source_sha256" not in evidence


@pytest.mark.asyncio
async def test_coverage_lists_every_category_a_kind_uses(server: FastMCP):
    """The matrix must name both constitutive categories for flac and 3dec."""
    for software, expected in (
        ("pfc", {"contact-models"}),
        ("flac", {"constitutive-models", "interface-and-joints"}),
        ("3dec", {"constitutive-models", "joint-models"}),
    ):
        matrix = doc_resource.coverage_matrix(software)
        by_kind = {row["kind"]: row for row in matrix["kinds"]}
        assert set(by_kind["constitutive"]["categories"]) == expected
        assert set(by_kind["plot"]["categories"]) == {"plot-items"}
        for row in matrix["kinds"]:
            assert row["index_sha256"], (software, row["kind"])
            assert "source_sha256" not in row


@pytest.mark.asyncio
async def test_catalog_rows_carry_the_category_they_read_from(server: FastMCP):
    """A catalog row's category is the category its own read is bound to."""
    catalog = json.loads((await _read(server, "itasca://catalog/flac/9.0/constitutive"))[0].text)
    assert catalog["total"] > 0
    seen = set()
    for row in catalog["entries"]:
        category, _ = doc_resource._parse_key("constitutive", "flac", row["doc_key"])
        assert category in doc_resource.CONSTITUTIVE_CATEGORIES["flac"]
        seen.add(category)
        read = json.loads((await _read(server, row["uri"]))[0].text)
        assert read["document"]["category"] == category
        assert read["evidence"]["category_index"]["category"] == category
    assert seen == set(doc_resource.CONSTITUTIVE_CATEGORIES["flac"])


# --------------------------------------------------------------------------
# 7. catalog
# --------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", sorted(REAL_KEYS))
async def test_catalog_lists_real_entries_and_uris(server: FastMCP, kind: str):
    result = await _read(server, f"itasca://catalog/{SOFTWARE}/{VERSION}/{kind}")
    payload = json.loads(result[0].text)
    assert payload["kind"] == kind
    assert payload["software"] == SOFTWARE
    assert payload["total"] > 0
    assert payload["entries"], f"{kind} catalog is empty"
    for entry in payload["entries"]:
        assert entry["doc_key"]
        assert entry["uri"].startswith(f"itasca://docs/{SOFTWARE}/{VERSION}/{kind}/")
    assert payload["coverage"]["documented"] is True
    assert payload["coverage"]["measured"] == "unknown"


@pytest.mark.asyncio
async def test_catalog_is_bounded_and_continuable(server: FastMCP):
    result = await _read(server, f"itasca://catalog/{SOFTWARE}/{VERSION}/fish")
    payload = json.loads(result[0].text)
    assert payload["page"] == 1
    if payload["truncated"]:
        assert len(payload["entries"]) == doc_resource.CATALOG_PAGE_SIZE
        assert payload["next"].endswith("/2")
        second = json.loads((await _read(server, payload["next"]))[0].text)
        assert second["page"] == 2
        first_keys = {e["doc_key"] for e in payload["entries"]}
        second_keys = {e["doc_key"] for e in second["entries"]}
        assert not (first_keys & second_keys), "catalog pages must not repeat keys"
    else:
        assert payload["total"] <= doc_resource.CATALOG_PAGE_SIZE


@pytest.mark.asyncio
async def test_catalog_page_zero_is_refused(server: FastMCP):
    with pytest.raises(Exception) as excinfo:
        await _read(server, f"itasca://catalog/{SOFTWARE}/{VERSION}/fish/0")
    assert "page must be >= 1" in str(excinfo.value)


@pytest.mark.asyncio
async def test_catalog_page_past_the_end_is_refused(server: FastMCP):
    """A page beyond the last is an error, not an empty page.

    An empty page would be indistinguishable from a catalog with no entries and
    a client paging forward could not tell it had overrun.
    """
    with pytest.raises(Exception) as excinfo:
        await _read(server, f"itasca://catalog/{SOFTWARE}/{VERSION}/fish/9999")
    assert "past the end" in str(excinfo.value)


@pytest.mark.asyncio
async def test_catalog_pages_walk_to_the_end(server: FastMCP):
    seen: list[str] = []
    page = 1
    while True:
        uri = f"itasca://catalog/{SOFTWARE}/{VERSION}/commands" + (f"/{page}" if page > 1 else "")
        payload = json.loads((await _read(server, uri))[0].text)
        seen.extend(entry["doc_key"] for entry in payload["entries"])
        if not payload["truncated"]:
            break
        page += 1
        assert page < 100, "catalog walk did not terminate"
    assert len(seen) == len(set(seen)), "catalog pages repeated a key"
    assert len(seen) > doc_resource.CATALOG_PAGE_SIZE


# --------------------------------------------------------------------------
# 8. negative cases: the resource error channel
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unknown_kind_fails(server: FastMCP):
    with pytest.raises(Exception) as excinfo:
        await _read(server, f"itasca://docs/{SOFTWARE}/{VERSION}/nosuchkind/ball")
    message = str(excinfo.value)
    assert "unknown kind" in message
    assert "nosuchkind" in message


@pytest.mark.asyncio
async def test_unknown_version_fails(server: FastMCP):
    with pytest.raises(Exception) as excinfo:
        await _read(server, f"itasca://docs/{SOFTWARE}/5.0/commands/ball")
    assert "5.0" in str(excinfo.value)


@pytest.mark.asyncio
async def test_unknown_software_fails(server: FastMCP):
    with pytest.raises(Exception) as excinfo:
        await _read(server, f"itasca://docs/nosuchengine/{VERSION}/commands/ball")
    assert "unknown software" in str(excinfo.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", sorted(REAL_KEYS))
async def test_unknown_key_fails(server: FastMCP, kind: str):
    with pytest.raises(Exception) as excinfo:
        await _read(server, f"itasca://docs/{SOFTWARE}/{VERSION}/{kind}/no-such-entry-zzz")
    assert "no-such-entry-zzz" in str(excinfo.value)


@pytest.mark.asyncio
async def test_double_encoded_key_fails(server: FastMCP):
    """A key still percent-encoded when it reaches the handler is refused.

    The router decodes once (measured: ``%252F`` arrives as ``%2F``); decoding
    again would turn it into ``/`` and let a double-encoded slash pose as a key
    separator.
    """
    with pytest.raises(Exception) as excinfo:
        await _read(server, f"itasca://docs/{SOFTWARE}/{VERSION}/commands/%25252F")
    assert "percent-encoded" in str(excinfo.value)


@pytest.mark.asyncio
async def test_double_encoded_traversal_fails(server: FastMCP):
    """``%252e%252e`` arrives as ``%2e%2e``; the handler refuses it rather than
    decoding a second time into ``..``."""
    with pytest.raises(Exception) as excinfo:
        await _read(server, f"itasca://docs/{SOFTWARE}/{VERSION}/commands/%252e%252e")
    message = str(excinfo.value)
    assert "percent-encoded" in message or "not a document name" in message


@pytest.mark.asyncio
async def test_path_traversal_key_is_refused_before_it_reaches_the_handler(server: FastMCP):
    with pytest.raises(Exception) as excinfo:
        await _read(server, f"itasca://docs/{SOFTWARE}/{VERSION}/commands/..")
    message = str(excinfo.value)
    assert "not found" in message.lower() or "not a document name" in message


@pytest.mark.asyncio
async def test_separator_in_key_fails(server: FastMCP):
    with pytest.raises(Exception) as excinfo:
        await _read(server, f"itasca://docs/{SOFTWARE}/{VERSION}/commands/a%2Fb")
    assert "separator" in str(excinfo.value)


@pytest.mark.asyncio
async def test_empty_key_fails(server: FastMCP):
    with pytest.raises(Exception) as excinfo:
        await _read(server, f"itasca://docs/{SOFTWARE}/{VERSION}/commands/")
    message = str(excinfo.value).lower()
    assert "empty" in message or "not found" in message or "unknown resource" in message


@pytest.mark.asyncio
async def test_normal_encoding_still_reads(server: FastMCP):
    """The encoding boundary is one decode by the router: a normally encoded key reads."""
    payload = json.loads((await _read(server, f"itasca://docs/{SOFTWARE}/{VERSION}/commands/ball%20create"))[0].text)
    assert payload["document"]["doc_key"] == "ball create"


# --------------------------------------------------------------------------
# 9. a document's own error field is not a resource failure
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_document_whose_body_contains_an_error_field_reads(server: FastMCP, monkeypatch):
    """A document whose body carries an ``error`` field must still read.

    Upstream 6c66d376 folded ad-hoc ``prerequisites.failure_scenarios`` into
    ``notes`` across the corpus; attach the pre-fold ``failure_scenarios[].error``
    shape onto the real ``fragment register`` payload to keep testing that an
    ``error`` field inside a document body is never mistaken for a resource error.
    """
    import copy

    orig_spec = doc_resource._KIND_SPECS["commands"]
    orig_browse = orig_spec.browse

    def browse_with_error_field(software: str, path: str | None, version: str):
        envelope = copy.deepcopy(orig_browse(software, path, version))
        if envelope.get("ok") and path == "fragment register":
            doc = envelope["data"]["entries"][0]["doc"]
            doc["prerequisites"] = {
                "failure_scenarios": [
                    {
                        "condition": "No contacts exist in model",
                        "error": "Registration may fail or produce unexpected results",
                        "solution": "Generate geometry and call model clean first",
                    },
                    {
                        "condition": "Specified contact type does not exist",
                        "error": "Cannot register non-existent contact type",
                        "solution": "Verify contact type name",
                    },
                ]
            }
        return envelope

    monkeypatch.setitem(
        doc_resource._KIND_SPECS,
        "commands",
        doc_resource._KindSpec(orig_spec.kind, orig_spec.source, browse_with_error_field),
    )
    key = "fragment register"
    uri = f"itasca://docs/{SOFTWARE}/{VERSION}/commands/{key.replace(' ', '%20')}"
    result = await _read(server, uri)
    payload = json.loads(result[0].text)
    assert payload["document"]["doc_key"] == key
    # The page carries real ``error`` fields under
    # ``prerequisites.failure_scenarios[]`` -- a nested location a top-level
    # ``"error" in body`` check would miss. Assert the field, not the
    # substring: the old ``"error" in raw.lower()`` passed on the word
    # "error" appearing in the prose, which proves nothing.
    body = payload["document"].get("body") or {}
    scenarios = (body.get("prerequisites") or {}).get("failure_scenarios") or []
    errors = [item["error"] for item in scenarios if isinstance(item, dict) and item.get("error")]
    assert errors, f"no failure_scenarios[].error in: {sorted(body)}"
    assert any("fail" in e.lower() or "cannot" in e.lower() for e in errors), errors


@pytest.mark.asyncio
async def test_business_failure_goes_through_the_error_channel(server: FastMCP):
    """A genuine miss fails through the resource error channel, not a fallback page."""
    with pytest.raises(Exception) as excinfo:
        await _read(server, f"itasca://docs/{SOFTWARE}/{VERSION}/commands/no-such-command-zzz")
    message = str(excinfo.value)
    # A key the catalog does not list is refused by the whitelist before the
    # browse service is asked; the channel is still the resource error channel.
    assert (
        "is not in the" in message
        or "command_not_found" in message
        or "not found" in message
    ), message
    assert "Error reading resource" in message


def test_error_of_ignores_a_payload_key():
    """The read helper only treats a *browse* error as failure, never a payload key."""
    envelope = {
        "ok": True,
        "data": {"entries": [{"name": "x", "description": "has an error key"}], "summary": {"count": 1, "error": "documented note"}},
    }
    assert doc_resource._error_of(envelope) is None
    assert doc_resource._error_of({"ok": False, "error": {"code": "x", "message": "y"}}) == {"code": "x", "message": "y"}


# --------------------------------------------------------------------------
# 9.1 the catalog is a whitelist, and the content hash is per entry
# --------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", sorted(REAL_KEYS))
async def test_a_key_outside_the_catalog_is_refused(server: FastMCP, kind: str):
    """A real-looking key the catalog does not list must be refused.

    The browse service answers from any path its parser accepts, so without this
    check a function added to a corpus file would become readable through the
    resource layer even though the catalog does not list it.
    """
    bogus = {
        "commands": "ball definitely-not-a-command-zzz",
        "constitutive": "definitely-not-a-model-zzz",
        "fish": "definitely-not-an-intrinsic-zzz",
        "python": "itasca.definitely.not.a.module.zzz",
        "plot": "definitely-not-an-item-zzz",
    }[kind]
    with pytest.raises(Exception) as excinfo:
        await _read(server, f"itasca://docs/{SOFTWARE}/{VERSION}/{kind}/{bogus.replace(' ', '%20')}")
    message = str(excinfo.value)
    assert "is not in the" in message, message
    assert str(len(doc_resource._catalog_entries(kind, SOFTWARE, VERSION))) in message


@pytest.mark.asyncio
async def test_the_whitelist_accepts_an_equivalent_prefixed_spelling(server: FastMCP):
    """A prefixed spelling of a catalog key is the same address, not a new one."""
    bare = json.loads((await _read(server, f"itasca://docs/{SOFTWARE}/{VERSION}/constitutive/linear"))[0].text)
    prefixed = json.loads(
        (await _read(server, f"itasca://docs/{SOFTWARE}/{VERSION}/constitutive/contact-models%20linear"))[0].text
    )
    assert bare["document"]["name"] == prefixed["document"]["name"] == "linear"


@pytest.mark.asyncio
async def test_content_hash_is_per_entry_and_container_file_is_flagged(server: FastMCP):
    """The content hash is the entry's, and a container pointer is named as one.

    A Python function's page lives inside the module file that carries its
    siblings, so the file hash changes when any sibling changes while the entry's
    own content does not. Both facts are reported, and they differ.
    """
    payload = json.loads(
        (await _read(server, f"itasca://docs/{SOFTWARE}/{VERSION}/python/itasca.ball.create"))[0].text
    )
    body = payload["evidence"]["body"]
    assert body["source_sha256"]
    assert body["content_sha256"]
    assert body["source_sha256"] != body["content_sha256"], "container hash and content hash must differ"
    assert body["container_file"] is True, "a module file carrying nine functions is a container"
    # The content hash is stable across two reads of the same entry.
    again = json.loads(
        (await _read(server, f"itasca://docs/{SOFTWARE}/{VERSION}/python/itasca.ball.create"))[0].text
    )
    assert again["evidence"]["body"]["content_sha256"] == body["content_sha256"]


@pytest.mark.asyncio
async def test_a_leaf_entry_is_not_flagged_as_a_container(server: FastMCP):
    """A one-entry-per-file kind reports ``container_file=False``."""
    payload = json.loads(
        (await _read(server, f"itasca://docs/{SOFTWARE}/{VERSION}/commands/ball%20create"))[0].text
    )
    body = payload["evidence"]["body"]
    assert body["source_kind"] == "document_body"
    assert body["container_file"] is False


def test_command_pointer_resolves_the_long_name_first():
    """The longest candidate name wins, so a shared word cannot hijack the file.

    ``inlet modify`` must bind to ``brick/inlet-modify.json``, not to
    ``measure/modify.json`` -- the shorter candidate ``modify`` exists too.
    """
    path, pointer = doc_resource._command_file_pointer(SOFTWARE, "inlet modify")
    assert pointer.endswith("brick/inlet-modify.json"), pointer
    assert path is not None and path.is_file()

    path, pointer = doc_resource._command_file_pointer(SOFTWARE, "contact cmat add")
    assert pointer.endswith("contact/cmat-add.json"), pointer


def test_command_pointer_is_none_for_a_command_with_no_file():
    """A command the corpus has no file for reports no pointer rather than a wrong one."""
    assert doc_resource._command_file_pointer(SOFTWARE, "fragment group-isolated") is None


@pytest.mark.asyncio
async def test_every_catalog_command_either_hashes_or_is_declared_missing(server: FastMCP):
    """No command silently reports no provenance.

    The corpus has files for most commands; the ones it does not are named here
    so a new gap cannot appear unnoticed.
    """
    known_missing = {
        "fragment group-isolated",
        "fragment group-slot",
        "rblock configure bbm",
        "rblock results",
        "wall activeside",
        "wall conveyor",
    }
    unresolved = []
    for row in doc_resource._catalog_entries("commands", SOFTWARE, VERSION):
        payload = json.loads(
            (await _read(server, f"itasca://docs/{SOFTWARE}/{VERSION}/commands/{row['doc_key'].replace(' ', '%20')}"))[0].text
        )
        if payload["evidence"]["body"]["source_kind"] != "document_body":
            unresolved.append(row["doc_key"])
    assert set(unresolved) <= known_missing, (
        f"new commands without a source file: {sorted(set(unresolved) - known_missing)}"
    )


# --------------------------------------------------------------------------
# 9.2 version is explicit in the coverage matrix
# --------------------------------------------------------------------------


def test_coverage_matrix_counts_the_requested_version():
    """``coverage_matrix`` must count the version it is asked for.

    Hardcoding one version inside makes the matrix disagree with
    ``read_catalog`` / ``read_document``, which resolve the version from the
    address -- the two would report different entry counts for the same engine.
    """
    matrix_90 = doc_resource.coverage_matrix(SOFTWARE, "9.0")
    by_kind_90 = {row["kind"]: row for row in matrix_90["kinds"]}
    # Every kind's count must equal what the catalog actually lists for 9.0.
    for kind in doc_resource.KINDS:
        expected = len(doc_resource._catalog_entries(kind, SOFTWARE, "9.0"))
        assert by_kind_90[kind]["entry_count"] == expected, (
            kind, by_kind_90[kind]["entry_count"], expected
        )
    # A different supported version gives its own counts, not 9.0's.
    matrix_70 = doc_resource.coverage_matrix(SOFTWARE, "7.0")
    by_kind_70 = {row["kind"]: row for row in matrix_70["kinds"]}
    for kind in doc_resource.KINDS:
        expected = len(doc_resource._catalog_entries(kind, SOFTWARE, "7.0"))
        assert by_kind_70[kind]["entry_count"] == expected, ("entry_count", kind)
        assert by_kind_70[kind]["source_hashed"] == doc_resource._count_hashed(
            kind, SOFTWARE, "7.0", doc_resource._catalog_entries(kind, SOFTWARE, "7.0")
        ), ("source_hashed", kind)
        assert by_kind_70[kind]["supported"] == doc_resource._is_supported(
            kind, SOFTWARE, "7.0"
        ), ("supported", kind)
    # The default stays 9.0 for existing call sites.
    assert doc_resource.coverage_matrix(SOFTWARE) == matrix_90


def test_coverage_matrix_reports_the_requested_versions_support():
    """``supported`` must come from the requested version, not a constant.

    On pfc every kind is supported in both 7.0 and 9.0, so a hardcoded version
    is unobservable there. FLAC does not cover 5.0 at all, which makes the
    difference visible: commands and fish are unsupported, the rest are not.
    """
    matrix = doc_resource.coverage_matrix("flac", "5.0")
    by_kind = {row["kind"]: row for row in matrix["kinds"]}
    assert by_kind["commands"]["supported"] is False
    assert by_kind["fish"]["supported"] is False
    assert by_kind["constitutive"]["supported"] is True
    # The same engine at a version it does cover reports the opposite.
    matrix90 = doc_resource.coverage_matrix("flac", "9.0")
    by_kind90 = {row["kind"]: row for row in matrix90["kinds"]}
    assert by_kind90["commands"]["supported"] is True
    assert by_kind90["fish"]["supported"] is True


def test_list_coverage_takes_a_version():
    """``list_coverage`` forwards its version to the catalog walk."""
    rows = doc_resource.list_coverage(SOFTWARE, "7.0")
    by_kind = {row.kind: row for row in rows}
    assert by_kind["commands"].entry_count == len(
        doc_resource._catalog_entries("commands", SOFTWARE, "7.0")
    )
    assert by_kind["fish"].entry_count == len(
        doc_resource._catalog_entries("fish", SOFTWARE, "7.0")
    )


def test_the_error_field_assertion_is_structural():
    """The error-field test must fail when the field is absent.

    Guards the assertion itself: the previous version checked a substring, so
    a page whose prose merely mentioned "error" would pass.
    """
    payload = json.loads(json.dumps({
        "document": {"body": {"description": "this mentions error in prose"}}
    }))
    body = payload["document"].get("body") or {}
    scenarios = (body.get("prerequisites") or {}).get("failure_scenarios") or []
    errors = [i["error"] for i in scenarios if isinstance(i, dict) and i.get("error")]
    assert not errors, "prose alone must not satisfy the structural check"


# --------------------------------------------------------------------------
# 10. no production registration, no side effects
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_import_registers_nothing():
    from itasca_mcp import server as production_server

    fresh = FastMCP("fresh")
    templates = await fresh.list_resource_templates()
    assert [t.uri_template for t in templates] == []
    assert not hasattr(production_server, "doc_resource")


def test_registration_is_explicit(server: FastMCP):
    layer = doc_resource.register_resources(server)
    assert callable(layer.read_document)
    assert callable(layer.read_catalog)
    assert layer.templates == doc_resource.TEMPLATE_STRINGS


def test_coverage_matrix_does_not_claim_measurement():
    matrix = doc_resource.coverage_matrix(SOFTWARE)
    assert [row["kind"] for row in matrix["kinds"]] == list(doc_resource.KINDS)
    for row in matrix["kinds"]:
        assert row["measured"] == "unknown"
        assert row["installed"] == "unknown"
        assert row["activated"] == "unknown"
    assert {row["kind"] for row in matrix["kinds"]} == set(doc_resource.KINDS)


def test_constitutive_is_a_slice_not_the_whole_reference_tree():
    categories = doc_resource.CONSTITUTIVE_CATEGORIES[SOFTWARE]
    assert categories
    assert all(cat != "range-elements" for cat in categories)
    assert all(cat != "plot-items" for cat in categories)
    matrix = doc_resource.coverage_matrix(SOFTWARE)
    by_kind = {row["kind"]: row for row in matrix["kinds"]}
    assert by_kind["plot"]["categories"] == ["plot-items"]
    assert by_kind["constitutive"]["categories"] == list(categories)


def test_multi_category_engines_enumerate_every_constitutive_category():
    for software in ("flac", "3dec"):
        declared = doc_resource.CONSTITUTIVE_CATEGORIES[software]
        assert len(declared) > 1, f"{software} was expected to span two categories"
        rows = doc_resource._catalog_entries("constitutive", software, VERSION)
        seen = {row["category"] for row in rows}
        assert seen == set(declared), f"{software} listed {sorted(seen)}, declared {sorted(declared)}"
        keys = [row["doc_key"] for row in rows]
        assert len(keys) == len(set(keys)), f"{software} constitutive keys repeat"
        second_only = [row for row in rows if row["category"] == declared[1]]
        assert second_only, f"{software} has no rows from {declared[1]}"


def test_key_translation_round_trip():
    assert doc_resource._key_to_path("constitutive", SOFTWARE, "linear") == "contact-models linear"
    assert doc_resource._path_to_key("constitutive", SOFTWARE, "contact-models linear") == "linear"
    assert doc_resource._key_to_path("plot", SOFTWARE, "ball") == "plot-items ball"
    assert doc_resource._path_to_key("plot", SOFTWARE, "plot-items ball") == "ball"
    assert doc_resource._key_to_path("commands", SOFTWARE, "ball create") == "ball create"


def test_safe_key_rejects_the_confusion_cases():
    """The handler sees post-router text, so anything still percent-encoded is a
    double-encoding and a slash is a separator, whatever it was on the wire."""
    for raw in ("..", ".", "a/b", "a\\b", "%2F", "%252F", ""):
        with pytest.raises(doc_resource.ResourceError):
            doc_resource._safe_key(raw)
    assert doc_resource._safe_key("ball create") == "ball create"


def test_decode_boundary_is_the_routers_one_decode():
    """The handler decodes nothing: the router already decoded once (measured)."""
    assert doc_resource._decode_once("ball%20create") == "ball%20create"
    assert doc_resource._decode_once("%252F") == "%252F"
