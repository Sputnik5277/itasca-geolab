"""Batch 2 Red-to-Green regression tests for pure lu/main recurrence channels."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastmcp import Client, FastMCP

from itasca_personal import case_closeout, case_workflow, gui_job, tools, user_figure as uf


@pytest.mark.asyncio
async def test_b2_gui_job_restore_rebuilds_3cloud_and_discard_case_no_conflict(monkeypatch, tmp_path):
    """1) execute_code with model restore passes live_plot_preset='3cloud'; 2) job_type='case' + discard_unsaved=True does not force-save."""
    server = FastMCP("b2-gui-job")
    saved_cmds = []

    @server.tool()
    async def itasca_execute_code(code: str, timeout: int) -> dict:
        saved_cmds.append(code)
        return {"ok": True, "data": {}}

    prep_calls = []

    async def fake_prepare_gui(url, **kwargs):
        prep_calls.append(kwargs)
        return {
            "product": "pfc3d", "port": 9012, "started": True,
            "instance": {"instance_id": "bridge", "pid": 43210},
            "plot_presentation": {"visible": True},
        }

    gui_job.register(server, asyncio.Lock())
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(gui_job, "prepare_gui", fake_prepare_gui)
    monkeypatch.setattr(gui_job, "_same_instance", AsyncMock())
    monkeypatch.setattr(gui_job, "_require_idle", AsyncMock())
    monkeypatch.setattr(gui_job, "inspect_target_plot", AsyncMock(return_value={"visible": True}))
    stop = AsyncMock(return_value=(
        "proc  pfc3d900_gui  CLOSED pid=43210 forced=False\n"
        "port  9012 FREE\n"
        'STOP_RESULT {"Product":"pfc3d","Legacy":false,"Ok":true,"Failures":[],"CloseRequests":[{"pid":43210,"submitted":true,"error":null}]}\n'
    ))
    monkeypatch.setattr(gui_job, "_run", stop)

    async with Client(server) as client:
        opened = (await client.call_tool("itasca_gui_job", {
            "action": "open", "work_dir": str(tmp_path), "job_type": "case", "live_plot_preset": "3cloud"
        })).structured_content
        assert opened["ok"]
        jid = opened["data"]["job_id"]
        prep_calls.clear()

        res_exec = (await client.call_tool("itasca_gui_job", {
            "action": "execute_code", "job_id": jid,
            "code": "import itasca\nitasca.command(\"model restore 'x.sav'\")"
        })).structured_content
        assert res_exec["ok"]
        assert prep_calls and prep_calls[-1].get("live_plot_preset") == "3cloud", (
            f"Expected post-restore prepare_gui(..., live_plot_preset='3cloud'), got {prep_calls}"
        )

        saved_cmds.clear()
        closed = (await client.call_tool("itasca_gui_job", {
            "action": "close", "job_id": jid, "discard_unsaved": True
        })).structured_content
        assert closed["ok"], closed
        assert closed["data"]["close_evidence"]["ClosePolicy"] == "test_discard"
        assert not any("model save" in c for c in saved_cmds), f"Unexpected model save on discard_unsaved=True: {saved_cmds}"


def test_b2_case_workflow_blocks_fish9_syntax_and_ft_formula_errors(tmp_path):
    """_check_unregistered must catch PFC 9.0 FISH errors and DK.04 formula errors including called .p3fis files."""
    bad_fis = tmp_path / "bad_ft.p3fis"
    bad_fis.write_text(
        "fish define bad\n"
        "  local a = math.mod(10, 3)\n"
        "  if list.size(ball.contactmap(bp)) = 0 then\n"
        "    ball.extra(bp, 2) = 0.09 * ft_dongzhang_factor * v0\n"
        "  endif\n"
        "end\n",
        encoding="utf-8",
    )
    entry = tmp_path / "run_bad.py"
    entry.write_text(f"import itasca\nitasca.command(\"program call '{bad_fis.as_posix()}'\")\n", encoding="utf-8")
    with pytest.raises(case_workflow.WorkflowError):
        case_workflow.preflight(entry_script=str(entry), reserve_hops=False)

    # Bad freeze-thaw curve missing (1 - ex)
    bad_curve = tmp_path / "bad_curve.p3fis"
    bad_curve.write_text(
        "fish define ft_u(dt)\n"
        "  local dj = 1.0 + 0.139 * ((1.0 / dt)^(1.0 / 3.0)) * math.ln((1.0 + math.exp(-0.268 * dt)) / 2.0)\n"
        "end\n",
        encoding="utf-8",
    )
    with pytest.raises(case_workflow.WorkflowError):
        case_workflow._check_unregistered(f"import itasca\nitasca.command(\"program call '{bad_curve.as_posix()}'\")\n", tmp_path)

    # Good script must pass cleanly
    good_fis = Path(r"D:\CodexSidecars\itasca-mcp\own-library\cases\S03_PFC3D_Freeze_Thaw_Damage\01_ft_zero_intrusion.p3fis")
    if good_fis.is_file():
        case_workflow._check_unregistered(f"import itasca\nitasca.command(\"program call '{good_fis.as_posix()}'\")\n", tmp_path)


def test_b2_user_figure_normalizes_default_prefix_and_emits_both_labels():
    """group_colors accepts both Default=shui and shui, and emitted commands cover both label forms."""
    spec = uf._check_slots({
        "slots": [
            {"kind": "ball", "color_by": "group", "group_colors": {"Default=yanshi": "lightgray", "shui": "cyan"}},
            {"kind": "fracture", "color_by": "group", "group_colors": {"Default=tension": "red", "shear": "blue"}},
        ]
    }, "pfc3d")
    ball_cmd = " ".join(uf._slot_3d_cmds("P1", spec["slots"][0], next(iter(uf.STYLES.values()))))
    frac_cmd = " ".join(uf._slot_fracture_cmds("P1", spec["slots"][1], next(iter(uf.STYLES.values()))))
    for expected in ('label "Default=yanshi"', 'label "yanshi"', 'label "Default=shui"', 'label "shui"'):
        assert expected in ball_cmd, f"Missing {expected} in {ball_cmd}"
    for expected in ('label "Default=tension"', 'label "tension"', 'label "Default=shear"', 'label "shear"'):
        assert expected in frac_cmd, f"Missing {expected} in {frac_cmd}"


@pytest.mark.asyncio
async def test_b2_case_closeout_routes_own_case_dir(tmp_path):
    """itasca_case_closeout MCP tool accepts case_dir and invokes closeout_own_case."""
    server = FastMCP("b2-closeout")
    case_closeout.register(server)
    case_dir = tmp_path / "S03_Custom"
    (case_dir / "outputs" / "plots").mkdir(parents=True)
    (case_dir / "evidence").mkdir(parents=True)
    (case_dir / "outputs" / "results_summary.json").write_text(json.dumps({"case_id": "S-03"}), encoding="utf-8")
    (case_dir / "outputs" / "plots" / "fig1.png").write_bytes(b"png")
    (case_dir / "outputs" / "plots" / "fig1.p3prj").write_bytes(b"prj")
    (case_dir / "evidence" / "autoloop-closeout.json").write_text(json.dumps({"accepted": True}), encoding="utf-8")

    async with Client(server) as client:
        ok_res = (await client.call_tool("itasca_case_closeout", {"case_dir": str(case_dir)})).structured_content
        assert ok_res["ok"] is True, ok_res
        assert ok_res["data"]["accepted"] is True
        assert ok_res["data"]["paired_plots"] == 1

        bad_res = (await client.call_tool("itasca_case_closeout", {"case_dir": str(tmp_path / "missing")})).structured_content
        assert bad_res["ok"] is False
        assert bad_res["error"]["code"] == "case_closeout_rejected"


@pytest.mark.asyncio
async def test_b2_template_arrival_path_hits_twophase_freeze_thaw():
    """match_own_library_templates & itasca_personal_task_context must surface twophase freeze-thaw template."""
    hits = case_workflow.match_own_library_templates("freeze thaw two-phase specimen")
    assert any("template_pfc9_twophase_freeze_thaw_specimen.p3dat" in h["path"] for h in hits), f"No template hit: {hits}"
    assert any("template_pfc9_freeze_thaw_driver.p3fis" in h["path"] for h in hits), f"No driver template hit: {hits}"

    server = FastMCP("b2-tools")
    tools.register(server)
    async with Client(server) as client:
        res = (await client.call_tool("itasca_personal_task_context", {"query": "freeze thaw specimen"})).structured_content
        assert res["ok"] is True
        tpls = res["data"].get("matched_templates") or []
        assert any("template_pfc9_twophase_freeze_thaw_specimen.p3dat" in t["path"] for t in tpls), f"Missing matched_templates: {tpls}"


def test_b2_controlled_probe_allowed_while_blind_probe_still_blocked(tmp_path):
    blind = tmp_path / "probe_blind.py"
    blind.write_text("import itasca\n", encoding="utf-8")
    with pytest.raises(case_workflow.WorkflowError, match="Blind probe guard"):
        case_workflow.preflight(entry_script=str(blind), reserve_hops=False)

    controlled = tmp_path / "probe_ok.py"
    controlled.write_text("# ALLOW_CONTROLLED_PROBE\nimport itasca\n", encoding="utf-8")
    assert case_workflow.preflight(entry_script=str(controlled), reserve_hops=False) is None


def test_g2_case_workflow_blocks_halt_ball_extra_loop_and_inner_model_clean(tmp_path):
    """G-2: Red-to-Green on real 11-21 s03_ucs_lib.p3fis (3.2x drag) and inner-loop model clean."""
    bad_ucs = tmp_path / "bad_ucs.p3fis"
    bad_ucs.write_text(
        "fish define ucs_update_ball_stress_extra\n"
        "  loop foreach local bp ball.list\n"
        "    ball.extra(bp, 1) = -ball.stress.zz(bp) * 1.0e-6\n"
        "  end_loop\n"
        "end\n"
        "fish define ucs_sample_and_halt\n"
        "  ucs_update_ball_stress_extra\n"
        "end\n",
        encoding="utf-8",
    )
    with pytest.raises(case_workflow.WorkflowError, match="PERF_HALT_BALL_LOOP_EXTRA"):
        case_workflow._check_unregistered(f"import itasca\nitasca.command(\"program call '{bad_ucs.as_posix()}'\")\n", tmp_path)

    bad_clean = tmp_path / "bad_clean.p3fis"
    bad_clean.write_text(
        "fish define ft_driver\n"
        "  loop for (local cyc = 1, cyc <= 10, cyc = cyc + 1)\n"
        "    loop for (local jj = 1, jj <= 40, jj = jj + 1)\n"
        "      command\n"
        "        model clean\n"
        "      endcommand\n"
        "    end_loop\n"
        "  end_loop\n"
        "end\n",
        encoding="utf-8",
    )
    with pytest.raises(case_workflow.WorkflowError, match="PERF_INNER_LOOP_MODEL_CLEAN"):
        case_workflow._check_unregistered(f"import itasca\nitasca.command(\"program call '{bad_clean.as_posix()}'\")\n", tmp_path)

    # New freeze-thaw driver template must pass cleanly
    drv_tpl = Path(r"D:\CodexSidecars\itasca-mcp\own-library\templates\template_pfc9_freeze_thaw_driver.p3fis")
    assert drv_tpl.is_file()
    case_workflow._check_unregistered(f"import itasca\nitasca.command(\"program call '{drv_tpl.as_posix()}'\")\n", tmp_path)
