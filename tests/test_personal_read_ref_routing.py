"""Every read_ref the personal tools emit must be consumable by personal_read.

Three tools hand out references to text:

* ``itasca_personal_search`` and ``itasca_personal_task_context`` emit
  ``{"entry_id": ...}`` or ``{"path": ...}``
* ``itasca_personal_source_files`` / ``_source_read`` emit
  ``{"source_file_id": ...}``

``itasca_personal_read`` used to accept only the first two, so the catalog's
``read_ref`` was a reference the tool that named it could not follow. These
tests drive each shape through the real call path rather than asserting on the
shape itself.
"""

from __future__ import annotations

import json

import pytest
from fastmcp import FastMCP

from itasca_personal.tools import register as register_personal_tools

pytestmark = pytest.mark.anyio


@pytest.fixture()
def server() -> FastMCP:
    instance = FastMCP("read-ref-probe")
    register_personal_tools(instance)
    return instance


async def _call(server: FastMCP, name: str, args: dict) -> dict:
    result = await server.call_tool(name, args)
    return json.loads(result.content[0].text)


async def test_a_path_ref_from_task_context_is_accepted(server):
    """``task_context`` emits ``{"path": ...}``; that path must still be readable.

    The catalog's approved roots are configured for this machine, so the probe
    asserts on the refusal path rather than requiring a real note: a path that
    is not under an approved root is rejected, which proves the selector was
    understood rather than ignored.
    """
    payload = await _call(server, "itasca_personal_read", {"path": "C:/Windows/win.ini"})
    assert payload["ok"] is False
    assert payload["error"]["code"] == "personal_read_failed"


async def test_a_catalog_ref_is_accepted_through_the_same_tool(server):
    """``source_file_id`` is the shape the catalog hands back."""
    payload = await _call(server, "itasca_personal_read", {"source_file_id": "no-such-file-id"})
    # The id is unknown, but the failure must come from the catalog read path,
    # not from "selector not understood".
    assert payload["ok"] is False
    assert payload["error"]["code"].startswith("personal_source_")


async def test_giving_no_selector_is_a_caller_error_not_an_empty_read(server):
    payload = await _call(server, "itasca_personal_read", {})
    assert payload["ok"] is False
    cause = payload["error"]["details"]["cause"]
    assert "exactly one" in cause


async def test_giving_two_selectors_is_refused(server):
    """Two selectors would make the winner ambiguous; refuse instead of guessing."""
    payload = await _call(
        server,
        "itasca_personal_read",
        {"entry_id": "x", "source_file_id": "y"},
    )
    assert payload["ok"] is False
    cause = payload["error"]["details"]["cause"]
    assert "exactly one" in cause


async def test_the_catalog_and_the_reader_agree_on_line_bounds(server):
    """``line_count`` is capped at 200 by both paths, so the shared default cannot
    ask for more than the narrower store allows."""
    tools = {tool.name: tool for tool in await server.list_tools()}
    read_params = tools["itasca_personal_read"].parameters["properties"]
    source_params = tools["itasca_personal_source_read"].parameters["properties"]
    read_limit = read_params["line_count"].get("maximum")
    source_limit = source_params["line_count"].get("maximum")
    assert read_limit == source_limit == 200


async def test_line_count_default_matches_the_narrower_store(server):
    """The shared default must be legal for the catalog path too."""
    tools = {tool.name: tool for tool in await server.list_tools()}
    read_default = tools["itasca_personal_read"].parameters["properties"]["line_count"].get("default")
    source_max = tools["itasca_personal_source_read"].parameters["properties"]["line_count"].get("maximum")
    assert read_default <= source_max
