"""P0-1 regression tests: BrickRepository str fix, FTS reindex arrival path, itasca_parity_bricks MCP tool."""
from __future__ import annotations

import asyncio
from pathlib import Path

from itasca_personal.bricks.engine import BrickRepository, validate_repository
from itasca_personal.bricks.tools import run_parity_bricks_action

PARITY_ROOT = Path(r"D:\CodexSidecars\itasca-mcp\own-library\parity-bricks")


def test_brick_repository_accepts_str_path() -> None:
    repo = BrickRepository(str(PARITY_ROOT))
    assert len(repo.theory) >= 10
    assert len(repo.sim) >= 12
    res = validate_repository(str(PARITY_ROOT))
    assert res["status"] == "PASS"


def test_parity_bricks_tool_validate_search_inspect_compose(tmp_path: Path) -> None:
    val = run_parity_bricks_action(action="validate", parity_bricks_root=str(PARITY_ROOT))
    assert val["ok"] is True
    assert val["schema_version"] == "2.0"
    assert val["state"] == "SUCCEEDED"

    sea = run_parity_bricks_action(action="search", query="cleat", kind="sim", parity_bricks_root=str(PARITY_ROOT))
    assert sea["ok"] is True
    assert sea["data"]["count"] >= 1

    card = run_parity_bricks_action(
        action="inspect_paper_card",
        paper_id="PPC-2025-Song-DK06",
        parity_bricks_root=str(PARITY_ROOT),
    )
    assert card["ok"] is True
    assert card["data"]["paper_id"] == "PPC-2025-Song-DK06"
    assert isinstance(card["data"]["production_blocked"], bool)

    chk = run_parity_bricks_action(
        action="compose_check",
        composition_id="COMP-M2-DAMAGED-FLEX-TRIAXIAL",
        parity_bricks_root=str(PARITY_ROOT),
    )
    assert chk["ok"] is True

    # RED: COMP-M2 mixes SB-GEN automatic timestep + dkt-cst shell -> emit_skeleton MUST refuse via REA-151 self-check
    bad_skel = tmp_path / "blocked_m2.p3dat"
    em_bad = run_parity_bricks_action(
        action="emit_skeleton",
        composition_id="COMP-M2-DAMAGED-FLEX-TRIAXIAL",
        output_skeleton_path=str(bad_skel),
        parity_bricks_root=str(PARITY_ROOT),
    )
    assert em_bad["ok"] is False
    assert em_bad["error"]["code"] == "skeleton_self_check_failed"
    assert any(v["rule"] == "PFC9_SHELL_TIMESTEP_AUTO" for v in em_bad["data"]["lint_critical"])
    assert not bad_skel.exists()

    # GREEN: clean composition emits self-verified .p3dat skeleton
    out_skel = tmp_path / "emitted_ch51.p3dat"
    em_ok = run_parity_bricks_action(
        action="emit_skeleton",
        composition_id="COMP-CH51-ENDPOINTS-ZONES",
        output_skeleton_path=str(out_skel),
        parity_bricks_root=str(PARITY_ROOT),
    )
    assert em_ok["ok"] is True
    assert out_skel.is_file() and out_skel.stat().st_size > 200


def test_parity_bricks_tool_registered_in_server() -> None:
    import itasca_personal.server as srv
    tool_names = [t.name for t in asyncio.run(srv.mcp.list_tools())]
    assert "itasca_parity_bricks" in tool_names
