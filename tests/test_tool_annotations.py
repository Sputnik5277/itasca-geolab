"""Every registered tool states what it does to the world.

The MCP specification describes ``annotations`` as optional properties
describing tool behaviour, and says clients MUST treat them as untrusted --
they are a hint, not a guarantee. What they buy is that a client can tell a
read from a write without parsing the docstring: a tool that mutates state can
be confirmed with the user first, and a read can be run unattended.

So the assertions here are about *coverage and consistency*, not about the
hints being enforced:

* every tool carries annotations at all;
* a tool marked read-only is one whose implementation does not write;
* a tool that writes or starts an engine is not marked read-only.

The third is the one that matters -- a wrong ``readOnlyHint=True`` is worse
than a missing one, because it is a promise.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from itasca_personal import server as personal_server


def _tools() -> list[Any]:
    return asyncio.run(personal_server.mcp.list_tools())


def test_every_tool_declares_annotations() -> None:
    tools = _tools()
    assert tools, "the server registered no tools"
    missing = [t.name for t in tools if getattr(t, "annotations", None) is None]
    assert not missing, f"tools without annotations: {missing}"


def test_read_only_tools_do_not_mutate() -> None:
    """A read-only hint must not be given to a tool that writes.

    The list is derived from what each tool does, not from its name: the
    personal layer records, reindexes and saves; the execution layer submits,
    runs and interrupts. Anything outside both sets is treated as read-only
    only if it has no side effect.
    """
    writers = {
        # execution
        "itasca_execute_task",
        "itasca_execute_code",
        "itasca_interrupt_task",
        # personal layer, write side
        "itasca_personal_reindex",
        "itasca_personal_record_experience",
        "itasca_personal_record_error",
        "itasca_personal_save_code_version",
        "itasca_personal_mark_best",
        "itasca_personal_save_pattern",
        # case workflow
        "itasca_case_closeout",
        "itasca_case_repair",
        "itasca_gui_job",
        "itasca_udec_conpty",
    }
    wrong = [
        t.name
        for t in _tools()
        if t.name in writers and t.annotations.readOnlyHint is True
    ]
    assert not wrong, f"write-capable tools marked read-only: {wrong}"


def test_destructive_tools_say_so() -> None:
    """Starting an engine or interrupting a run must not read as harmless."""
    destructive = {
        "itasca_execute_task",
        "itasca_execute_code",
        "itasca_interrupt_task",
        "itasca_case_repair",
        "itasca_gui_job",
        "itasca_udec_conpty",
    }
    wrong = [
        t.name
        for t in _tools()
        if t.name in destructive and t.annotations.destructiveHint is not True
    ]
    assert not wrong, f"state-changing tools not marked destructive: {wrong}"


def test_no_tool_claims_to_be_open_world() -> None:
    """Every tool works against local files, a local bridge, or the corpus.

    A tool that reached the network would have to say so; none does.
    """
    open_world = [t.name for t in _tools() if t.annotations.openWorldHint is True]
    assert not open_world, f"tools claiming network access: {open_world}"


@pytest.mark.parametrize(
    "name",
    [
        "itasca_browse_doc",
        "itasca_query_doc",
        "itasca_check_task_status",
        "itasca_list_tasks",
        "itasca_case_list",
        "itasca_case_budget",
    ],
)
def test_known_reads_are_marked_read_only(name: str) -> None:
    by_name = {t.name: t for t in _tools()}
    assert by_name[name].annotations.readOnlyHint is True
    assert by_name[name].annotations.destructiveHint is False


# The other direction: a read that claims to write is a false alarm, and a
# client that asks before every harmless query has been misled just as surely
# as one that ran a write unattended.
READERS = {
    "itasca_browse_doc",
    "itasca_query_doc",
    "itasca_check_task_status",
    "itasca_list_tasks",
    "itasca_personal_source_files",
    "itasca_personal_source_read",
    "itasca_personal_task_context",
    "itasca_personal_search",
    "itasca_personal_read",
    "itasca_personal_version_context",
    "itasca_personal_search_errors",
    "itasca_personal_code_history",
    "itasca_personal_query_pattern",
    "itasca_case_list",
    "itasca_case_budget",
    "itasca_official_plots",
}


def test_readers_do_not_claim_to_write() -> None:
    wrong = [
        t.name
        for t in _tools()
        if t.name in READERS and t.annotations.readOnlyHint is not True
    ]
    assert not wrong, f"read-only tools not marked as such: {wrong}"

def test_all_registered_tools_have_non_empty_param_descriptions() -> None:
    empty = []
    for t in _tools():
        schema = getattr(t, "parameters", None) or getattr(t, "inputSchema", {}) or {}
        props = schema.get("properties", {}) if isinstance(schema, dict) else {}
        for pname, pinfo in props.items():
            if not (pinfo.get("description") or "").strip():
                empty.append(f"{t.name}.{pname}")
    assert not empty, f"tools with empty parameter descriptions: {empty}"
