"""``cases`` bucket qualifiers: an explicit bucket that does not exist must be refused, and the
public scope is five buckets.

Two decisions are pinned here (both 2026-11-12):

* ``bucket:<name>`` in a cases query used to be silently swapped for the ``software`` bucket when
  ``<name>`` was not a bucket (``bucket:nonexist`` answered with the whole flac bucket). A caller who
  mistypes a bucket must get an error, not another bucket's cases.
* The user narrowed the public ``cases`` scope to ``pfc / flac / 3dec / _common / coupling``
  (443 cases). ``mpoint`` and ``massflow`` projects stay in the catalog data (460 rows, untouched) but
  are not reachable through the ``itasca_browse_doc`` / ``itasca_query_doc`` ``cases`` source. This is a
  supported-scope decision, not data loss.

Errors are asserted on the envelope the public tool returns, through a *freshly built* FastMCP
instance (an isolated instance, not the resident service).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from fastmcp import FastMCP  # noqa: E402

from itasca_personal.corpus.cases import loader as cases_catalog  # noqa: E402
from itasca_mcp.tools import browse_doc as browse_doc_tool  # noqa: E402
from itasca_mcp.tools import query_doc as query_doc_tool  # noqa: E402
from itasca_personal.corpus import cases_query as cases  # noqa: E402

SIZES = {"pfc": 65, "flac": 218, "3dec": 132, "_common": 22, "coupling": 6}
SUPPORTED = set(SIZES)
EXCLUDED = ("mpoint", "massflow")
TOTAL = 443


@pytest.fixture(scope="module")
def server() -> FastMCP:
    """Isolated-instance verification: Option A itasca_case_list(action='catalog_*') on fresh FastMCP."""
    from itasca_personal.closeout import closeout_service

    fresh = FastMCP("isolated-cases-bucket-validation")
    browse_doc_tool.register(fresh)
    query_doc_tool.register(fresh)
    closeout_service.register(fresh)
    return fresh


async def _call(server: FastMCP, tool: str, args: dict) -> dict:
    result = await server.call_tool(tool, args)
    return json.loads(result.content[0].text)


async def _query(server: FastMCP, query: str, software: str = "flac", **extra) -> dict:
    return await _call(server, "itasca_case_list", {"action": "catalog_query", "software": software, "query": query, **extra})


async def _browse(server: FastMCP, path: str | None, software: str = "flac") -> dict:
    args: dict = {"action": "catalog_browse", "software": software}
    if path is not None:
        args["path"] = path
    return await _call(server, "itasca_case_list", args)


def _expected(buckets, *terms: str) -> int:
    """Independent count of cases whose name / product label / project name contain every term."""
    total = 0
    for bucket in buckets:
        for case in cases_catalog.list_cases(software=bucket):
            haystack = f'{case["case_name"]} {case["product_label"]} {case["project_name"]}'.lower()
            if all(term.lower() in haystack for term in terms):
                total += 1
    return total


def _names(details: dict) -> set[str]:
    return {bucket["name"] for bucket in details["available_buckets"]}


def _assert_not_found(payload: dict, invalid: list[str]) -> None:
    assert payload["ok"] is False, f"expected a refusal, got ok=True summary={payload.get('data', {}).get('summary')}"
    assert payload.get("data") is None, "a refusal must not carry a case list"
    error = payload["error"]
    assert error["code"] == "cases_bucket_not_found"
    details = error["details"]
    assert details["invalid_values"] == invalid
    assert _names(details) == SUPPORTED
    assert details["special_selectors"] == ["all"]
    assert "all" in details["hint"]


def _assert_unsupported(payload: dict, unsupported: list[str]) -> None:
    assert payload["ok"] is False, f"expected a refusal, got ok=True summary={payload.get('data', {}).get('summary')}"
    assert payload.get("data") is None, "a refusal must not carry a case list"
    error = payload["error"]
    assert error["code"] == "cases_bucket_unsupported"
    details = error["details"]
    assert details["unsupported_buckets"] == unsupported
    assert _names(details) == SUPPORTED
    assert details["special_selectors"] == ["all"]


# --- 1. an unknown or empty bucket qualifier is refused, never swapped for another bucket ---------------


@pytest.mark.parametrize(
    ("query", "invalid"),
    [
        ("bucket:nonexist", ["nonexist"]),
        ("bucket:nonexist Tunnel", ["nonexist"]),
        ("Tunnel bucket:nonexist", ["nonexist"]),
        ("BUCKET:NoSuch Tunnel", ["NoSuch"]),
        ("bucket:", [""]),
        ("bucket: Tunnel", [""]),
        ("Tunnel bucket:", [""]),
    ],
)
async def test_an_unknown_or_empty_bucket_is_refused(server: FastMCP, query: str, invalid: list[str]) -> None:
    for software in ("flac", "pfc", "3dec"):
        _assert_not_found(await _query(server, query, software=software), invalid)


@pytest.mark.parametrize(
    ("query", "invalid"),
    [
        ("bucket:flac bucket:nonexist", ["nonexist"]),
        ("bucket:nonexist bucket:flac", ["nonexist"]),
        ("bucket:all bucket:nonexist", ["nonexist"]),
        ("bucket:nonexist bucket:all", ["nonexist"]),
        ("bucket:flac bucket:3dec bucket:nope Tunnel", ["nope"]),
        ("bucket:flac bucket:", [""]),
        ("bucket:nonexist bucket:other", ["nonexist", "other"]),
    ],
)
async def test_one_bad_qualifier_refuses_the_whole_query(server: FastMCP, query: str, invalid: list[str]) -> None:
    """The valid qualifier must not rescue the query: the bad one is not silently dropped."""
    _assert_not_found(await _query(server, query), invalid)


async def test_the_refusal_names_all_as_a_special_selector(server: FastMCP) -> None:
    payload = await _query(server, "bucket:nonexist")
    details = payload["error"]["details"]
    assert details["special_selectors"] == ["all"]
    assert "all" in details["hint"]
    assert {bucket["name"]: bucket["case_count"] for bucket in details["available_buckets"]} == SIZES


# --- 2. legal queries keep their meaning ------------------------------------------------------------------


@pytest.mark.parametrize("query", ["bucket:flac Tunnel", "BUCKET:FLAC Tunnel", "Bucket:Flac tunnel", "bucket:FLAC TUNNEL"])
async def test_a_legal_bucket_is_case_insensitive(server: FastMCP, query: str) -> None:
    payload = await _query(server, query, software="pfc")
    assert payload["ok"] is True
    summary = payload["data"]["summary"]
    assert summary["bucket"] == "flac"
    assert summary["matched"] == _expected(["flac"], "tunnel") > 0
    assert {entry["bucket"] for entry in payload["data"]["entries"]} == {"flac"}


async def test_several_legal_buckets_still_combine(server: FastMCP) -> None:
    payload = await _query(server, "bucket:flac bucket:3dec Tunnel", software="pfc")
    assert payload["ok"] is True
    assert payload["data"]["summary"]["matched"] == _expected(["flac", "3dec"], "tunnel")
    assert {entry["bucket"] for entry in payload["data"]["entries"]} <= {"flac", "3dec"}


async def test_all_covers_exactly_the_five_buckets(server: FastMCP) -> None:
    payload = await _query(server, "bucket:all", limit=20)
    assert payload["ok"] is True
    assert payload["data"]["summary"]["matched"] == TOTAL
    assert payload["data"]["summary"]["bucket"] == "all"
    narrowed = await _query(server, "bucket:all Tunnel")
    assert narrowed["data"]["summary"]["matched"] == _expected(SUPPORTED, "tunnel")
    assert {entry["bucket"] for entry in narrowed["data"]["entries"]} <= SUPPORTED


@pytest.mark.parametrize(("word", "expected"), [("_common", SIZES["_common"]), ("coupling", SIZES["coupling"])])
async def test_a_bare_shared_bucket_word_still_selects_the_bucket(server: FastMCP, word: str, expected: int) -> None:
    payload = await _query(server, word, software="pfc", limit=20)
    assert payload["ok"] is True
    assert payload["data"]["summary"]["matched"] == expected
    assert {entry["bucket"] for entry in payload["data"]["entries"]} == {word}


@pytest.mark.parametrize("bucket", sorted(SIZES))
async def test_each_bucket_qualifier_matches_the_bucket_total(server: FastMCP, bucket: str) -> None:
    payload = await _query(server, f"bucket:{bucket}", limit=20)
    assert payload["ok"] is True
    assert payload["data"]["summary"]["matched"] == SIZES[bucket]
    assert payload["data"]["summary"]["bucket"] == bucket
    assert {entry["bucket"] for entry in payload["data"]["entries"]} == {bucket}
    # returned entries are capped by limit; they are not the bucket total
    assert payload["data"]["summary"]["count"] == min(20, SIZES[bucket])


@pytest.mark.parametrize("software", ["pfc", "flac", "3dec"])
async def test_without_a_qualifier_the_software_bucket_is_searched(server: FastMCP, software: str) -> None:
    payload = await _query(server, "Tunnel", software=software)
    assert payload["ok"] is True
    assert payload["data"]["summary"]["bucket"] == software
    assert payload["data"]["summary"]["matched"] == _expected([software], "tunnel")


async def test_a_legal_bucket_with_no_match_is_an_empty_success(server: FastMCP) -> None:
    for query in ("bucket:coupling zzqqxx", "bucket:_common zzqqxx", "bucket:all zzqqxx", "bucket:flac zzqqxx"):
        payload = await _query(server, query)
        assert payload["ok"] is True, query
        assert payload["data"]["entries"] == []
        assert payload["data"]["summary"]["matched"] == 0


async def test_an_ordinary_unknown_word_is_text_not_a_bucket(server: FastMCP) -> None:
    """Only the ``bucket:`` prefix names a bucket; an unknown plain word is just a search term."""
    payload = await _query(server, "Tunnel nonexist")
    assert payload["ok"] is True
    assert payload["data"]["summary"]["bucket"] == "flac"
    assert payload["data"]["entries"] == []


# --- 3. the public scope is five buckets ------------------------------------------------------------------


async def test_the_root_lists_five_buckets_and_443_cases(server: FastMCP) -> None:
    payload = await _browse(server, None)
    assert payload["ok"] is True
    entries = {entry["name"]: entry["case_count"] for entry in payload["data"]["entries"]}
    assert entries == SIZES
    assert payload["data"]["summary"]["total_cases"] == TOTAL == sum(SIZES.values())
    assert not set(EXCLUDED) & set(entries)


def test_the_catalog_data_is_untouched_by_the_scope_decision() -> None:
    """460 rows stay in the data layer; only the public ``cases`` entry points are narrowed to 443."""
    assert cases_catalog.count() == 460
    hidden = [case for case in cases_catalog.list_cases() if case["software"] in EXCLUDED]
    assert len(hidden) == 460 - TOTAL == 17
    assert {case["software"] for case in hidden} == set(EXCLUDED)


@pytest.mark.parametrize("bucket", sorted(SIZES))
async def test_the_five_buckets_still_paginate_completely(server: FastMCP, bucket: str) -> None:
    collected: list[str] = []
    current: str | None = bucket
    guard = 0
    while current and guard < 10:
        payload = await _browse(server, current)
        assert payload["ok"] is True, current
        collected.extend(entry["path"] for entry in payload["data"]["entries"])
        current = payload["data"]["summary"].get("next_path")
        guard += 1
    assert len(collected) == SIZES[bucket]
    assert len(set(collected)) == SIZES[bucket]


@pytest.mark.parametrize("bucket", EXCLUDED)
async def test_browsing_an_excluded_bucket_is_refused(server: FastMCP, bucket: str) -> None:
    for path in (bucket, f"{bucket} page 1", bucket.upper(), f"{bucket} Anything"):
        _assert_unsupported(await _browse(server, path), [bucket])


@pytest.mark.parametrize("bucket", EXCLUDED)
async def test_querying_an_excluded_bucket_is_refused(server: FastMCP, bucket: str) -> None:
    for query in (
        f"bucket:{bucket}",
        f"bucket:{bucket} Tunnel",
        f"BUCKET:{bucket.upper()}",
        f"bucket:all bucket:{bucket}",
        f"bucket:flac bucket:{bucket}",
    ):
        _assert_unsupported(await _query(server, query), [bucket])


@pytest.mark.parametrize("software", EXCLUDED)
async def test_naming_an_excluded_product_as_software_cannot_bypass_the_scope(server: FastMCP, software: str) -> None:
    """``software`` is the default bucket for a cases query; it must not smuggle an excluded product in."""
    for query in ("Tunnel", "bucket:pfc", "bucket:all", "_common"):
        payload = await _query(server, query, software=software)
        _assert_unsupported(payload, [software])
        assert payload["error"]["details"]["requested_software"] == software
    for path in (None, "pfc", "pfc page 1", software):
        payload = await _browse(server, path, software=software)
        _assert_unsupported(payload, [software])
        assert payload["error"]["details"]["requested_software"] == software


async def test_an_excluded_bucket_with_an_unknown_one_reports_both(server: FastMCP) -> None:
    payload = await _query(server, "bucket:mpoint bucket:nonexist")
    assert payload["ok"] is False
    error = payload["error"]
    assert error["code"] == "cases_bucket_not_found"
    assert error["details"]["invalid_values"] == ["nonexist"]
    assert error["details"]["unsupported_buckets"] == ["mpoint"]


def test_no_excluded_case_is_reachable_by_any_cases_entry_point() -> None:
    hidden = [case for case in cases_catalog.list_cases() if case["software"] in EXCLUDED]
    assert len(hidden) == 17
    for case in hidden:
        path = cases_catalog.get_unique_path(case)
        refused = cases.browse("pfc", path, "9.0")
        assert refused["ok"] is False and refused["error"]["code"] == "cases_bucket_unsupported", path
        entries, _ = cases.search("pfc", f"bucket:all {case['case_name']}", 20, "9.0")
        assert all(entry["bucket"] in SUPPORTED for entry in entries), path
        assert path not in {entry["path"] for entry in entries}, path


def test_the_internal_search_refuses_too_not_only_the_tool_wrapper() -> None:
    error_type = getattr(cases, "CasesQueryError", None)
    assert error_type is not None, "cases.search needs a refusal channel"
    with pytest.raises(error_type) as caught:
        cases.search("flac", "bucket:nonexist", 10, "9.0")
    assert caught.value.envelope["error"]["code"] == "cases_bucket_not_found"


@pytest.mark.asyncio
async def test_the_browse_description_lists_only_the_supported_buckets(server: FastMCP) -> None:
    tool = await server.get_tool("itasca_case_list")
    line = next(item for item in (tool.description or "").splitlines() if "catalog_browse" in item)
    for bucket in SUPPORTED:
        assert bucket in line, f"{bucket} missing from {line}"
    for bucket in EXCLUDED:
        assert bucket not in line, f"excluded {bucket} leaked into {line}"


# --- 4. nothing outside the cases source changes ----------------------------------------------------------


@pytest.mark.parametrize("source", ["commands", "python_api", "fish", "reference"])
async def test_other_sources_do_not_read_bucket_syntax(server: FastMCP, source: str) -> None:
    payload = await _call(
        server, "itasca_query_doc", {"software": "pfc", "source": source, "query": "bucket:nonexist ball"}
    )
    assert payload["ok"] is True, payload.get("error")


async def test_the_merged_search_still_excludes_cases_and_ignores_bucket_syntax(server: FastMCP) -> None:
    payload = await _call(server, "itasca_query_doc", {"software": "pfc", "query": "bucket:nonexist ball"})
    assert payload["ok"] is True
    assert all(entry["source"] != "cases" for entry in payload["data"]["entries"])


@pytest.mark.parametrize("software", EXCLUDED)
async def test_mpoint_and_massflow_keep_their_other_documentation_trees(server: FastMCP, software: str) -> None:
    for source in ("commands", "fish", "python_api"):
        payload = await _call(server, "itasca_browse_doc", {"software": software, "source": source})
        assert payload["ok"] is True, (software, source, payload.get("error"))
    merged = await _call(server, "itasca_query_doc", {"software": software, "query": software})
    assert merged["ok"] is True
    assert merged["data"]["entries"], "the merged search for the product itself must still answer"
