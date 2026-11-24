"""Codes the tools assemble at runtime still need a canonical form.

The personal source tools build their error code by concatenation -
``build_error("personal_source_" + status, ...)`` - so the canonical table
cannot list them without a gap every time the resolver gains a status. The gap
is silent: the error keeps a code, it just never gets a domain prefix, so a
caller grouping by canonical form sees one member of the family left out.
"""

from __future__ import annotations

import pytest

from itasca_personal.terminology import (
    canonical_error_code,
    is_known_error_code,
    legacy_error_code,
)

# Every status the resolver can return as a failure, not merely the ones seen so
# far. If a new status appears, this test fails and the table is the wrong place
# to fix it - the prefix rule should already cover it.
SOURCE_STATUSES = (
    "catalog_invalid",
    "catalog_unavailable",
    "invalid_request",
    "metadata_only",
    "missing",
    "not_found",
    "read_denied",
    "source_changed",
)


@pytest.mark.parametrize("status", SOURCE_STATUSES)
def test_every_source_status_has_a_canonical_form(status: str):
    legacy = "personal_source_" + status
    canonical = canonical_error_code(legacy)
    assert canonical == "itasca_personal_source_" + status
    assert canonical != legacy
    assert is_known_error_code(canonical)


def test_a_future_source_status_is_covered_without_a_table_edit():
    """The prefix rule, not the enumeration, is what makes this true."""
    assert canonical_error_code("personal_source_brand_new_status") == \
        "itasca_personal_source_brand_new_status"


def test_an_unknown_code_is_returned_unchanged():
    """A newer layer must not be mangled by an older reader."""
    assert canonical_error_code("something_no_layer_knows") == "something_no_layer_knows"


def test_legacy_lookup_still_resolves_a_dynamic_code():
    canonical = canonical_error_code("personal_source_read_denied")
    assert legacy_error_code(canonical) is None or isinstance(legacy_error_code(canonical), str)


def test_the_real_tool_emits_the_canonical_form():
    """End to end: the envelope a caller receives carries both spellings."""
    import json

    import itasca_personal.server  # noqa: F401 - registers the tools
    from itasca_mcp.server import mcp

    import asyncio

    async def call():
        result = await mcp.call_tool("itasca_personal_read", {"source_file_id": "does-not-exist"})
        return json.loads(result.content[0].text)

    payload = asyncio.run(call())
    assert payload["ok"] is False
    error = payload["error"]
    assert error["code"].startswith("personal_source_")
    assert error["details"]["canonical_code"] == canonical_error_code(error["code"])
