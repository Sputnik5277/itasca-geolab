"""Contracts for what a caller can do with a failure or an empty tool surface.

The layer used to fail in ways that left a caller unable to act: a bare
``str(exc)`` where a reason belonged, a code echoed as its own message, a tool
whose action named a function that was never registered, and an empty result
that read as "not known" when it meant "never recorded". Each test here pins one
of those, so a later change cannot quietly restore them.

The tools are registered the way ``itasca_personal.server`` registers them,
rather than through that module, so importing this file cannot mutate the global
``mcp`` instance other tests share.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fastmcp import FastMCP

from itasca_personal.case_closeout import register as register_case_closeout
from itasca_personal.case_repair import register as register_case_repair
from itasca_personal.gui_job import register as register_gui_job
from itasca_personal.official_plots import register as register_official_plots
from itasca_personal.stage_tools import register as register_stage_tools
from itasca_personal.tools import register as register_personal_tools

pytestmark = pytest.mark.anyio


@pytest.fixture()
def personal_mcp() -> FastMCP:
    server = FastMCP("contract-probe")
    register_personal_tools(server)
    register_case_closeout(server)
    register_case_repair(server)
    register_official_plots(server)
    register_stage_tools(server)
    register_gui_job(server, asyncio.Lock())
    return server


async def _call(server: FastMCP, name: str, args: dict | None = None) -> dict:
    result = await server.call_tool(name, args or {})
    return json.loads(result.content[0].text)


async def test_blank_query_is_refused_rather_than_returning_an_empty_library(personal_mcp):
    """A blank query must not look like "the library does not know this"."""
    payload = await _call(personal_mcp, "itasca_personal_search", {"query": "   "})
    assert payload["ok"] is False
    assert payload["error"]["details"]["cause"]


async def test_unknown_enum_is_named_with_its_allowed_values(personal_mcp):
    """A mis-typed enum is a caller error, not an empty result."""
    payload = await _call(
        personal_mcp,
        "itasca_personal_search",
        {"query": "ball", "evidence_status": "definitely_verified"},
    )
    assert payload["ok"] is False
    cause = payload["error"]["details"]["cause"]
    assert "evidence_status" in cause
    assert "runtime_evidence" in cause


async def test_evidence_status_defaults_to_unknown_not_to_the_strongest_claim(tmp_path: Path, monkeypatch):
    """A writer must claim runtime evidence; it cannot inherit it by omission."""
    from itasca_personal import index as index_mod
    from itasca_personal.index import record_experience

    monkeypatch.setattr(index_mod, "BASE_DIR", tmp_path)
    monkeypatch.setattr(index_mod, "RECORDS_DIR", tmp_path / "records")
    monkeypatch.setattr(index_mod, "EXPERIENCE_LOG_PATH", tmp_path / "records" / "experience_log.jsonl")
    monkeypatch.setattr(index_mod, "INDEX_PATH", tmp_path / "unified_search_index.json")
    record = record_experience(title="contract probe", content="body")
    path = Path(record["record_path"])
    try:
        assert "evidence_status: unknown" in path.read_text(encoding="utf-8")
    finally:
        path.unlink(missing_ok=True)


async def test_case_list_exposes_every_registered_case_and_its_entry_scripts(personal_mcp):
    """Without this the only way to learn a valid case_id was to read the manifest."""
    from itasca_personal.case_workflow import catalog

    payload = await _call(personal_mcp, "itasca_case_list")
    assert payload["ok"] is True
    cases = payload["data"]["cases"]
    assert {case["case_id"] for case in cases} == set(catalog())
    for case in cases:
        assert case["solve"] and case["render"] and case["work"]
        assert isinstance(case["accepted"], bool)


async def test_case_closeout_rejects_a_glob_case_id_instead_of_expanding_it(personal_mcp):
    """``case_id`` feeds a glob; a wildcard must be refused, not honoured."""
    payload = await _call(personal_mcp, "itasca_case_closeout", {"case_id": "*"})
    assert payload["ok"] is False
    assert payload["error"]["details"]["valid_case_ids"]


async def test_case_budget_reports_per_case_not_one_row_per_figure():
    """The store has hundreds of figure rows; the answer is a per-case verdict."""
    from itasca_personal.case_repair import _budget_rows

    rows = _budget_rows()
    ids = [row["case_id"] for row in rows]
    assert len(ids) == len(set(ids))
    for row in rows:
        assert "hops_remaining" in row
        assert row["hops_remaining"] >= 0


async def test_exhausted_budget_has_a_reachable_repair_tool(personal_mcp):
    """The refusal used to name ``authorize_repair``, which was never registered."""
    from itasca_personal.case_workflow import _repair_mismatch_message

    message = _repair_mismatch_message("x", {"cause": "pins_drifted", "files": ["a.py"]})
    assert "itasca_case_repair" in message
    assert "authorize_repair(" not in message
    tools = {tool.name for tool in await personal_mcp.list_tools()}
    assert "itasca_case_repair" in tools


async def test_real_entrypoint_registers_every_new_case_tool():
    """A tool defined in a module but never wired into server.py is unreachable.

    ``itasca_case_repair`` was missing from the entrypoint for its first draft,
    and a test that registered it by hand passed anyway. This reads the module
    that actually runs.
    """
    import itasca_personal.server as entrypoint

    tools = {tool.name for tool in await entrypoint.mcp.list_tools()}
    for name in ("itasca_case_list", "itasca_case_budget", "itasca_case_repair"):
        assert name in tools


async def test_run_status_error_carries_a_sentence_not_its_own_code():
    """``{"code": "unknown_session", "message": "unknown_session"}`` helped no one."""
    from itasca_personal.stage_tools import _error

    payload = _error("itasca_run_status", "unknown_session", session_id="nope")
    error = payload["error"]
    assert error["code"] == "unknown_session"
    assert error["message"] != "unknown_session"
    assert "itasca_session_open" in error["message"]


async def test_official_plots_answers_a_missing_file_with_an_envelope(personal_mcp):
    """An unreadable project used to raise past the handler as a framework error."""
    payload = await _call(
        personal_mcp,
        "itasca_official_plots",
        {"prj_path": "D:/CodexSidecars/work/definitely-not-here.prj"},
    )
    assert payload["ok"] is False
    assert payload["error"]["code"] == "official_plots_decode_failed"


async def test_failed_task_query_keeps_its_failure_out_of_the_error_field():
    """A failed task is a successful query; ``data.error`` read as a failed call."""
    import inspect

    from itasca_mcp.tools import check_task_status

    source = inspect.getsource(check_task_status)
    assert "failure_reason" in source
    assert 'result["error"] = data["error"]' not in source


async def test_reindex_defaults_to_a_dry_run(personal_mcp):
    """A full rebuild takes 90-110s and writes a large backup; it must be opt-in."""
    import inspect

    from itasca_personal import tools

    source = inspect.getsource(tools)
    assert 'dry_run: bool = Field(' in source
    assert "include_udec: bool = Field(\n            False" in source


async def test_instructions_describe_the_personal_layer():
    """Upstream's instructions describe only its own tools, hiding the rest."""
    from itasca_mcp.server import mcp

    import itasca_personal.server  # noqa: F401 - importing applies the append

    instructions = mcp.instructions or ""
    assert "itasca_personal_search" in instructions
    assert "itasca_case_list" in instructions
    assert "itasca_case_repair" in instructions
