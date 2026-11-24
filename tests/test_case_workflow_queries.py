"""Regression coverage for query versus executed command classification."""
import asyncio

import pytest
from fastmcp import FastMCP

from itasca_mcp.tools import execute_code
from itasca_personal import case_workflow as policy


@pytest.fixture
def handler(monkeypatch):
    monkeypatch.setattr(policy, "catalog", lambda: {})
    seen = []

    class Bridge:
        async def execute_code(self, **kwargs):
            seen.append(kwargs["code"])
            return {"status": "success", "stdout": "", "data": {}}

    async def bridge():
        return Bridge()

    monkeypatch.setattr(execute_code, "get_bridge_client", bridge)
    mcp = FastMCP("query-policy")
    execute_code.register(mcp)

    def invoke(code):
        async def run():
            result = await mcp.call_tool("itasca_execute_code", {"code": code})
            return result.structured_content
        return asyncio.run(run())

    return invoke, seen


@pytest.mark.parametrize("code", [
    '# plot x export bitmap\nprint(it.cycle())',
    'print("plot x item modify 1; program call \'missing.py\'")',
    'help_text = "plot x export bitmap"\nprint(help_text)',
    'it.fish.eval("cycle")',
    'it.fish.get("item modify")',
    'it.command("plot \'export bitmap\' show")',
    'it.command("plot \'item modify\' list")',
    'it.command("plot \'program call missing.py\' show")',
    'it.command("model list ; plot x export bitmap")',
    'it.command("model solve ratio-average 1e-5")',
])
def test_queries_and_physics_reach_bridge(handler, code):
    invoke, seen = handler
    result = invoke(code)
    assert result["ok"], result
    assert seen == [code]


@pytest.mark.parametrize("code", [
    'it.command("plot x export bitmap")',
    'it.command("plot \'name with spaces\' item modify 1")',
    'it.command("PLOT x EXPORT\\x20BITMAP")',
    'it.command("plot x item " "modify 1")',
    'it.command("model list\\nplot x export bitmap")',
    'it.command("program call \'missing.py\'")',
    'exec("print(1)")',
    'eval("1")',
    'import runpy; runpy.run_path("render.py")',
    'from itasca_personal import gui_diag_recipes',
])
def test_protected_operations_rejected_before_bridge(handler, code):
    invoke, seen = handler
    result = invoke(code)
    assert not result["ok"]
    assert result["error"]["code"] == "case_workflow_rejected"
    assert result["error"]["details"]["dispatched"] is False
    assert seen == []


@pytest.mark.parametrize("quote", ["'", '"'])
def test_called_data_file_inspected_without_scanning_comments(tmp_path, monkeypatch, quote):
    monkeypatch.setattr(policy, "catalog", lambda: {})
    child = tmp_path / "commands.dat"
    command = f"program call {quote}{child}{quote}"
    code = f"it.command({command!r})"
    child.write_text("; plot x export bitmap\nmodel list\n", encoding="utf-8")
    assert policy.preflight(code=code) is None
    child.write_text("plot 'Live' item modify 1\n", encoding="utf-8")
    with pytest.raises(policy.WorkflowError, match="Formal plot work"):
        policy.preflight(code=code)
