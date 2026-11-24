"""S-02 poteto regression suite (Test First: must fail on old code, pass after fixes)."""
from __future__ import annotations

import asyncio
import json
import struct
import zlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from itasca_personal import (
    bm25,
    case_closeout,
    case_workflow,
    config,
    gui_plot,
    official_plots,
    user_figure as uf,
)


def _png_bytes(width: int = 2400, height: int = 1600) -> bytes:
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"\x00" + b"\xff\x00\x00" * (width * height)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def _sample_prj_json(plot_name: str, table_name: str) -> dict:
    chart = {
        "Chart": {
            "Series": [{"ID": table_name}],
            "XAxis": {"Alias": "轴向压缩应变 (%)", "MinAuto": True, "MaxAuto": True},
            "YAxis": {"Alias": "轴向压应力 (MPa)", "MinAuto": True, "MaxAuto": True},
        }
    }
    page = {
        "PlotPage": {
            "ID": 1,
            "Name": plot_name,
            "PlotItems": [
                {"Name": "ball", "Item": {"Spheres": {"Active": True}}},
                {"Name": "fracture", "Item": {"Fractures": {"Active": True}}},
                {"Name": "chart", "Item": chart},
            ],
            "Title": {"Text": ""},
        }
    }
    return {
        "GuiModuleList": [
            {
                "Name": "Plot",
                "Entry": {
                    "Plots": [
                        {"Name": plot_name, "Buf": list(json.dumps(page).encode("utf-8"))},
                    ],
                    "HiddenPlots": [],
                },
            }
        ]
    }


def test_reject_python_outer_cycle_loop(tmp_path: Path) -> None:
    tpl = Path(r"D:\CodexSidecars\itasca-mcp\own-library\templates\template_pfc9_servo_triaxial.p3dat")
    assert tpl.is_file(), f"Missing native servo template: {tpl}"

    bad_while = (
        "import itasca\n"
        "step = 0\n"
        "while step < 10:\n"
        '    itasca.command("model cycle 200")\n'
        "    step += 1\n"
    )
    with pytest.raises(case_workflow.WorkflowError, match="template_pfc9_servo_triaxial.p3dat"):
        case_workflow._check_unregistered(bad_while, tmp_path)

    bad_for = (
        "import itasca\n"
        "for _ in range(5):\n"
        '    itasca.command("model solve cycles 500")\n'
    )
    with pytest.raises(case_workflow.WorkflowError, match="template_pfc9_servo_triaxial.p3dat"):
        case_workflow._check_unregistered(bad_for, tmp_path)


def test_reject_wall_delete_without_walls(tmp_path: Path) -> None:
    bad = 'import itasca\nitasca.command("wall delete range id 4")\n'
    with pytest.raises(case_workflow.WorkflowError, match="wall delete walls range"):
        case_workflow._check_unregistered(bad, tmp_path)

    good = 'import itasca\nitasca.command("wall delete walls range id 4")\n'
    case_workflow._check_unregistered(good, tmp_path)


def test_reject_invalid_energy_calls_and_missing_emod(tmp_path: Path) -> None:
    bad_ball = 'import itasca\nke = ball.energy.sum("energy-kinetic")\n'
    with pytest.raises(case_workflow.WorkflowError) as exc_ball:
        case_workflow._check_unregistered(bad_ball, tmp_path)
    assert "itasca.ball.energy('energy-kinetic'" in str(exc_ball.value)

    bad_contact = 'import itasca\nu = itasca.contact.energy("strain") + itasca.contact.energy("pb_strain")\n'
    with pytest.raises(case_workflow.WorkflowError) as exc_contact:
        case_workflow._check_unregistered(bad_contact, tmp_path)
    msg = str(exc_contact.value)
    assert "energy-linear" in msg and "energy-pb" in msg and "energy-slip" in msg

    bad_emod = 'import itasca\nitasca.command("contact cmat default model linearpbond")\n'
    with pytest.raises(case_workflow.WorkflowError, match="method deform emod"):
        case_workflow._check_unregistered(bad_emod, tmp_path)


def test_reserve_and_preflight_inject_bm25_top3(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    idx_path = tmp_path / "unified_search_index.json"
    entries = [
        {"id": "doc1", "title": "triaxial servo unloading", "kind": "note", "local_path": "triaxial_servo.md", "search_text": "pfc3d true triaxial servo fish-halt"},
        {"id": "doc2", "title": "linearpbond energy-linear energy-pb", "kind": "note", "local_path": "energy.md", "search_text": "energy-linear energy-pb energy-slip triaxial"},
        {"id": "doc3", "title": "rockburst mode b plot", "kind": "note", "local_path": "mode_b.md", "search_text": "true triaxial unloading rockburst"},
        {"id": "doc4", "title": "unrelated flac seepage", "kind": "note", "local_path": "seepage.md", "search_text": "darcy flow"},
    ]
    idx_path.write_text(json.dumps({"entries": entries}, ensure_ascii=False), encoding="utf-8")
    bm25.invalidate()
    monkeypatch.setattr(config, "INDEX_PATH", idx_path)

    render = tmp_path / "render_triaxial.py"
    render.write_text("from itasca_personal import gui_diag_recipes\nrender_case()\n", encoding="utf-8")
    solve = tmp_path / "solve_triaxial.py"
    solve.write_text("print('triaxial')\n", encoding="utf-8")
    (tmp_path / "state.sav").write_bytes(b"sav")
    spec = {
        "triaxial_probe": {
            "solve": str(solve),
            "render": str(render),
            "work": str(tmp_path),
            "product": "pfc3d",
            "pinned": {str(render): case_workflow.digest(render), str(solve): case_workflow.digest(solve)},
            "figures": [{"id": "fig1", "stage": "state"}],
        }
    }
    manifest = tmp_path / "entries.json"
    manifest.write_text(json.dumps(spec), encoding="utf-8")
    monkeypatch.setenv("ITASCA_MCP_BRIDGE_URL", "http://127.0.0.1:9012")
    monkeypatch.setattr(case_workflow, "MANIFEST", manifest)
    monkeypatch.setattr(case_workflow, "STATE", tmp_path / "ttl.sqlite3")

    rows = case_workflow.reserve("triaxial_probe", [("fig1", "snap1")])
    assert isinstance(rows, list) and len(rows) == 1
    assert "bm25_references" in rows[0]
    assert 1 <= len(rows[0]["bm25_references"]) <= 3

    adm_solve = case_workflow.preflight(entry_script=str(solve))
    assert isinstance(adm_solve, dict)
    assert "bm25_references" in adm_solve and len(adm_solve["bm25_references"]) == 3

    adm_render = case_workflow.preflight(entry_script=str(render), reserve_hops=False)
    assert isinstance(adm_render, dict)
    assert "bm25_references" in adm_render and len(adm_render["bm25_references"]) == 3

    from itasca_personal import errors as personal_errors
    monkeypatch.setattr(
        personal_errors,
        "search_errors",
        lambda q="", **kw: {"results": [{"record_id": "err:1", "title": "wall delete crash", "recovery": "use walls"}]},
    )

    @case_workflow.guard_execution
    async def guarded(code: str):
        return {"ok": False, "error": {"code": "exec_err", "message": "wall delete failed"}}

    out_err = asyncio.run(guarded(code="print(1)"))
    assert out_err["error"]["details"]["error_references"][0]["record_id"] == "err:1"


def test_closeout_rejects_silent_zero_physics_and_missing_prj(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    out_dir = tmp_path / "outputs"
    out_dir.mkdir()
    summary_path = out_dir / "results_summary.json"

    # Round 1 silent zero physics
    summary_path.write_text(json.dumps({"peak_stress_mpa": 0.0, "crack_total": 0}), encoding="utf-8")
    with pytest.raises(ValueError, match="Silent zero physics"):
        case_closeout._validate_results_summary(summary_path)

    # Round 2 silent zero strain energy
    summary_path.write_text(
        json.dumps({
            "peak_stress_mpa": 136.15,
            "crack_total": 1521,
            "energy_partition_final_J": {"boundary_work": 90.82, "strain_energy": 0.0, "slip_energy": 0.0},
        }),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Energy conservation violation"):
        case_closeout._validate_results_summary(summary_path)

    # Valid summary
    summary_path.write_text(
        json.dumps({
            "peak_stress_mpa": 136.15,
            "crack_total": 1521,
            "energy_partition_final_J": {"boundary_work": 90.82, "strain_energy": 35.4, "slip_energy": 12.1},
        }),
        encoding="utf-8",
    )
    case_closeout._validate_results_summary(summary_path)

    # Full closeout rejects missing .p3prj/.f3prj
    from itasca_personal import index

    solve = tmp_path / "solve.py"
    render = tmp_path / "render.py"
    solve.write_text("print('solve')\n", encoding="utf-8")
    render.write_text("from itasca_personal import gui_diag_recipes\nrender_case()\n", encoding="utf-8")
    note = tmp_path / "human.md"
    note.write_text("render.py", encoding="utf-8")
    sav = tmp_path / "state.sav"
    sav.write_bytes(b"sav")
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    img = evidence / "state-cn.png"
    img.write_bytes(_png_bytes(10, 10))
    physics = evidence / "physics.json"
    physics.write_text(json.dumps({"status": "completed", "errors": []}), encoding="utf-8")
    row = {
        "stage": "state", "cycle_before": 10, "cycle_after": 10,
        "sav_before": case_workflow.digest(sav), "sav_after": case_workflow.digest(sav),
        "state_unchanged": True, "exports": [str(img)],
    }
    (evidence / "render-receipt.json").write_text(json.dumps({"status": "completed", "stages": [row]}), encoding="utf-8")
    review = {
        "images": {"state-cn.png": {**dict.fromkeys(["object", "quantity", "stage", "unit", "chinese", "official_composition"], True), "sha256": case_workflow.digest(img)}},
        "machine_entry_id": "fixture",
        "physical": {"receipt": str(physics), "sha256": case_workflow.digest(physics), "accepted": True},
    }
    (evidence / "render-review.json").write_text(json.dumps(review), encoding="utf-8")
    spec = {
        "s02_case": {
            "solve": str(solve), "render": str(render), "work": str(tmp_path),
            "product": "pfc3d", "human_note": str(note),
            "figures": [{"id": "state-cn", "stage": "state"}],
        }
    }
    manifest = tmp_path / "entries.json"
    manifest.write_text(json.dumps(spec), encoding="utf-8")
    monkeypatch.setattr(case_workflow, "MANIFEST", manifest)
    monkeypatch.setattr(case_closeout, "catalog", lambda: spec)
    monkeypatch.setattr(index, "read_entry", lambda **kw: {"text": "render.py"})

    class ClosedSocket:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def settimeout(self, v): pass
        def connect_ex(self, addr): return 1

    monkeypatch.setattr("itasca_personal.case_closeout.socket", SimpleNamespace(socket=ClosedSocket))
    monkeypatch.setenv("ITASCA_MCP_BRIDGE_URL", "http://127.0.0.1:9012")

    with pytest.raises(ValueError, match=r"\.p3prj"):
        case_closeout.closeout("s02_case")

    # Once valid .p3prj exists, closeout succeeds
    (out_dir / "s02.p3prj").write_text(json.dumps(_sample_prj_json("P1", "T1")), encoding="utf-8")
    accepted = case_closeout.closeout("s02_case")
    assert accepted["status"] == "accepted"


@pytest.mark.asyncio
async def test_user_figure_rock_mode_b_origin_and_p98_and_prj_verify(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # 1. Stress tab starting at (0.25, 66.8) gets auto-prepended with (0.0, 0.0)
    stress_tab = uf.write_itasca_tab(
        tmp_path / "s02_stress_strain.tab",
        [(0.25, 66.8), (0.40, 120.0), (0.50, 136.15)],
        "Strain",
        "Stress",
    )
    expanded = uf._expand_preset({
        "preset": "rock_mode_b",
        "rock_label": "花岗岩",
        "table_prefix": "Granite_TT",
        "plot_name": "S02_MODE_B",
        "stress_tab": str(stress_tab),
    })
    lines = stress_tab.read_text(encoding="ascii").splitlines()
    assert lines[1].startswith("4 ")
    assert lines[2].split() == ["0.0", "0.0"]
    assert expanded["slots"][0]["color_max_percentile"] == 98

    # 2. Overlap guard in _check_slots
    with pytest.raises(uf.FigureError, match="overlap"):
        uf._check_slots({
            "slots": [
                {"kind": "ball", "color_by": "displacement", "translate": [-0.005, 0.0, 0.0]},
                {"kind": "fracture", "color_by": "group", "translate": [0.005, 0.0, 0.0]},
            ]
        }, "pfc3d")
    with pytest.raises(uf.FigureError, match="legend_height"):
        uf._check_slots({
            "plot_legend": True,
            "legend_height": 20,
            "slots": [
                {"kind": "ball", "color_by": "displacement", "translate": [-0.032, 0.0, 0.0], "legend_active": True},
                {"kind": "fracture", "color_by": "group", "translate": [0.032, 0.0, 0.0], "legend_active": True},
            ],
        }, "pfc3d")

    # 3. render() saves .p3prj in-transaction and runs decode_project_plots + verify_native_plot
    from itasca_personal import gui_job

    bak_dir = tmp_path / "bak"
    bak_dir.mkdir()
    sav = tmp_path / "final.sav"
    sav.write_bytes(b"SAV")
    out_png = tmp_path / "s02_mode_b.png"
    out_prj = out_png.with_suffix(".p3prj")
    state = {"balls": 3782, "walls": 5, "clumps": 0, "contacts": 15000, "cycle": 20000, "ball_sha256": "b", "wall_sha256": "w"}

    async def fake_idle():
        return None

    async def fake_engine(code: str):
        ns = {}
        exec(compile(code.split("import hashlib")[0], "<hdr>", "exec"), ns)
        cmds = ns["CMDS"]
        assert any(c.startswith("project save ") and out_prj.as_posix() in c for c in cmds)
        out_prj.write_text(json.dumps(_sample_prj_json("S02_MODE_B", "Granite_TT_Stress")), encoding="utf-8")
        staged = Path(cmds[-1].split("filename '")[1].split("' size ")[0])
        staged.write_bytes(_png_bytes(2400, 1600))
        return {
            "ok": True,
            "stage": "draw",
            "pre": state,
            "loaded": state,
            "after": state,
            "counts": {"ball": 3782, "wall": 5, "clump": 0, "contact": 15000},
            "backup": {"path": str(bak_dir / "b.sav"), "made": True, "size": 100, "removed": True},
            "replace": {"attempted": True, "replaced": True},
            "restore": {"attempted": False, "restored": False, "verified": False},
        }

    monkeypatch.setenv(uf.BACKUP_DIR_ENV, str(bak_dir))
    monkeypatch.setattr(uf, "_own_product", lambda: "pfc3d")
    monkeypatch.setattr(uf, "_protected_dirs", lambda: [])
    monkeypatch.setattr(gui_job, "_require_idle", fake_idle)
    monkeypatch.setattr(uf, "_engine", fake_engine)

    res = await uf.render(
        "paper",
        {"kind": "sav", "path": str(sav)},
        {"preset": "rock_mode_b", "rock_label": "花岗岩", "table_prefix": "Granite_TT", "plot_name": "S02_MODE_B", "stress_tab": str(stress_tab)},
        str(out_png),
        [2400, 1600],
    )
    assert out_prj.is_file()
    assert res["project_path"] == str(out_prj)
    assert res["project_plots"]["plot_count"] == 1
    assert res["native_verification"]["status"] == "passed"

    # 4. present_engine_plot includes verification
    class FakeBall:
        def count(self) -> int:
            return 10

    class FakeEngine:
        ball = FakeBall()
        def command(self, cmd: str) -> None:
            if "project save" in cmd:
                p = Path(cmd.split("'")[1])
                p.write_text(json.dumps(_sample_prj_json("MCP Live Model", "T1")), encoding="utf-8")
        def cycle(self) -> int:
            return 100

    monkeypatch.setattr(
        gui_plot,
        "inspect_engine_plot",
        lambda engine, name, item, **kw: {"name": name, "visible": True, "window_visible": True, "model_count": 10, "cycle": 100},
    )
    pres = gui_plot.present_engine_plot(
        FakeEngine(),
        "MCP Live Model",
        "ball",
        refresh_model=True,
        application=object(),
        preset="3cloud",
        project_path=tmp_path / "live.p3prj",
    )
    assert pres["verification"]["status"] == "passed"


def test_query_doc_search_all_fuses_cases_bm25_and_error_warnings(monkeypatch: pytest.MonkeyPatch) -> None:
    from itasca_mcp.tools.query_doc import _search_all
    from itasca_personal import errors as personal_errors
    from itasca_personal import index as personal_index

    monkeypatch.setattr(
        personal_index,
        "search",
        lambda query, software=None, backend="bm25", limit=3, **kw: {
            "entries": [
                {"id": f"bm25:{i}", "title": f"hit-{i}", "software": software, "backend": backend}
                for i in range(1, limit + 1)
            ]
        },
    )
    monkeypatch.setattr(
        personal_errors,
        "search_errors",
        lambda query="", software=None, limit=2, **kw: {
            "results": [
                {"entry_id": f"err:{i}", "title": f"warn-{i}", "software": software}
                for i in range(1, limit + 1)
            ]
        },
    )

    from itasca_personal.geolab_middleware import _fuse_query_doc_outbound
    _env = {"ok": True, "data": _search_all("pfc", "compression", 20, "9.0")}
    _fuse_query_doc_outbound(_env, {"software": "pfc", "query": "compression", "limit": 20})
    res = _env["data"]
    summary = res["summary"]
    assert "cases" in summary["by_source"]
    assert 1 <= summary["by_source"]["cases"] <= 3
    assert any(e.get("source") == "cases" for e in res["entries"])
    assert "personal_bm25_top3" in summary and len(summary["personal_bm25_top3"]) == 3
    assert summary["personal_bm25_top3"][0]["id"] == "bm25:1"
    assert "known_error_warnings" in summary and len(summary["known_error_warnings"]) == 2
    assert summary["known_error_warnings"][0]["entry_id"] == "err:1"


def test_server_instructions_top_feature_map_and_five_step_mainline() -> None:
    from itasca_personal import server as personal_server

    text = (personal_server.mcp.instructions or "").lstrip()
    head = text[:2200]
    assert r"E:\Obsidian\Obsidian_\Itasca知识库\CLAUDE.md" in head
    assert "00-总索引.md" in head
    assert "Code -> Plot -> Monitor -> Closeout" in head
    assert "itasca_personal_task_context" in head and "itasca_query_doc" in head
    assert "own-library/templates/" in head
    assert "rock_mode_b" in head and "decode_project_plots" in head and "verify_native_plot" in head
    assert "magpie-vision" in head and "read_file" in head
    assert "itasca_case_closeout" in head
    # Top screen must lead with the 4-layer Feature Map, not upstream bare execute_code instructions
    assert text.index("00-总索引.md") < text.find("ITASCA MCP server for PFC")


@pytest.mark.asyncio
async def test_task_run_decouples_final_plot_front_and_gui_job_close_save_mode(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import importlib.util
    from unittest.mock import AsyncMock
    from fastmcp import Client, FastMCP
    from itasca_personal import gui_job

    # 1. itasca_task_run.py decouples final_plot_front from acceptance/state and bans plot current in FRONT_NAMED_CODE
    runner_path = (
        Path(__file__).resolve().parents[1]
        / "scripts"
        / "local-gui-runtime"
        / "scripts"
        / "itasca_task_run.py"
    )
    spec = importlib.util.spec_from_file_location("itasca_task_run_wave2", runner_path)
    assert spec and spec.loader
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)

    assert "plot '%s' current" not in runner.FRONT_NAMED_CODE

    summary: dict = {"steps": {}, "solver": {"status": "completed", "completed": True}}
    args = SimpleNamespace(port=9012, product="pfc3d", front_plot="Case Plot", export="")
    monkeypatch.setattr(runner, "bridge_health", AsyncMock(return_value={"instance": {"instance_id": "b1"}}))
    monkeypatch.setattr(
        runner,
        "front_named",
        AsyncMock(return_value={"step": None, "plot": {"name": "Case Plot", "visible": False, "error": "hidden dock"}}),
    )
    rc = await runner._present_terminal(object(), args, summary, lambda: None, "b1")
    assert rc == 0
    assert summary["acceptance"]["accepted"] is True
    assert summary["state"] == "completed"
    assert summary["presentation"]["status"] == "warning"

    # 2. gui_job(close) supports save_mode="save_project" and save_mode="discard_test"
    server = FastMCP("wave2-close-save-mode")
    saved_cmds: list[str] = []

    @server.tool()
    async def itasca_execute_code(code: str, timeout: int = 20) -> dict:
        saved_cmds.append(code)
        for line in code.splitlines():
            if "save '" in line:
                target = Path(line.split("save '", 1)[1].rsplit("'", 1)[0])
                target.write_bytes(b"prj-bytes")
        return {"ok": True, "data": {}}

    gui_job.register(server, asyncio.Lock())
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(
        gui_job,
        "prepare_gui",
        AsyncMock(
            return_value={
                "product": "pfc3d",
                "port": 9012,
                "started": True,
                "instance": {"instance_id": "b1", "pid": 43210},
            }
        ),
    )
    monkeypatch.setattr(gui_job, "_same_instance", AsyncMock())
    monkeypatch.setattr(gui_job, "_require_idle", AsyncMock())
    stop = AsyncMock(
        return_value=(
            "proc  pfc3d900_gui  CLOSED pid=43210 forced=False\n"
            "port  9012 FREE\n"
            "STOP_RESULT "
            '{"Product":"pfc3d","Legacy":false,"Ok":true,"Failures":[],'
            '"CloseRequests":[{"pid":43210,"submitted":true,"error":null}],'
            '"At":"2026-11-17 21:35:00"}'
        )
    )
    monkeypatch.setattr(gui_job, "_run", stop)

    async with Client(server) as client:
        # Case A: default save_mode="save_project" saves .p3prj before graceful close
        opened_a = (await client.call_tool("itasca_gui_job", {"action": "open", "work_dir": str(tmp_path)})).structured_content
        job_a = opened_a["data"]["job_id"]
        closed_a = (
            await client.call_tool(
                "itasca_gui_job",
                {"action": "close", "job_id": job_a, "save_mode": "save_project"},
            )
        ).structured_content
        assert closed_a["ok"] is True, closed_a
        assert closed_a["data"]["saved_project"].endswith(".p3prj")
        assert any("project save" in c for c in saved_cmds)
        assert "-GracefulOnly" in stop.await_args.args

        # Case B: save_mode="discard_test" skips saving and passes -DialogAction Discard without blocking
        saved_cmds.clear()
        opened_b = (await client.call_tool("itasca_gui_job", {"action": "open", "work_dir": str(tmp_path)})).structured_content
        job_b = opened_b["data"]["job_id"]
        closed_b = (
            await client.call_tool(
                "itasca_gui_job",
                {"action": "close", "job_id": job_b, "save_mode": "discard_test"},
            )
        ).structured_content
        assert closed_b["ok"] is True, closed_b
        assert closed_b["data"]["saved_project"] is None
        assert not saved_cmds
        assert "Discard" in stop.await_args.args


def test_server_prunes_stage_tools_and_clarifies_module_vs_recipes() -> None:
    import inspect
    from itasca_personal import server as personal_server

    src = inspect.getsource(personal_server)
    assert "register_stage_tools" not in src
    tools = asyncio.run(personal_server.mcp.list_tools())
    tool_names = {t.name for t in tools}
    for pruned in ("itasca_session_open", "itasca_run_status", "itasca_stage_manifest", "itasca_stage_run"):
        assert pruned not in tool_names
    assert "itasca_gui_job" in tool_names
    text = personal_server.mcp.instructions or ""
    assert "15" in text and "src/itasca_geolab/recipes/*.py" in text
    assert "softbonded" in text


def test_official_recipes_direct_match_in_query_doc_and_task_context(monkeypatch: pytest.MonkeyPatch) -> None:
    from itasca_mcp.tools.query_doc import _search_all
    from itasca_personal import tools as personal_tools
    from fastmcp import FastMCP

    matched = personal_tools._match_official_recipes("sleeved triaxial brazilian tunnel")
    matched_ids = {m["case_id"] for m in matched}
    assert {"sleevedtriaxial", "brazilian", "tunnelbbm"}.issubset(matched_ids)
    assert all(Path(m["path"]).is_file() for m in matched)

    from itasca_personal.geolab_middleware import _fuse_query_doc_outbound
    _qenv = {"ok": True, "data": _search_all("pfc", "sleeved triaxial", 10, "9.0")}
    _fuse_query_doc_outbound(_qenv, {"software": "pfc", "query": "sleeved triaxial", "limit": 10})
    q_res = _qenv["data"]
    assert "matched_official_recipes" in q_res["summary"]
    assert any(m["case_id"] == "sleevedtriaxial" for m in q_res["summary"]["matched_official_recipes"])

    monkeypatch.setattr(
        "itasca_personal.task_context.task_context",
        lambda **kw: {"status": "ok", "query": kw.get("query")},
    )
    server = FastMCP("recipes-context-test")
    personal_tools.register(server)
    tool = asyncio.run(server.get_tool("itasca_personal_task_context"))
    assert tool is not None
    ctx_out = tool.fn(query="brazilian fragmentation")
    assert ctx_out["ok"] is True
    ctx_ids = {m["case_id"] for m in ctx_out["data"]["matched_official_recipes"]}
    assert {"brazilian", "fragmentation"}.issubset(ctx_ids)


def test_five_stage_timings_and_static_boundary_gui_refresh(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import importlib.util
    import re
    import sys
    from itasca_personal import gui_job

    # 1. S-02 results_summary.json and solve_s02_entry.py runtime execution produce 7-key stage_timings_sec
    s02_dir = Path("D:/CodexSidecars/itasca-mcp/own-library/cases/S02_PFC3D_True_Triaxial_Unloading")
    s02_summary_path = s02_dir / "outputs" / "results_summary.json"
    s02_entry_path = s02_dir / "solve_s02_entry.py"

    out_tmp = tmp_path / "s02_runtime_out"
    tab_tmp = out_tmp / "tables"
    plots_tmp = out_tmp / "plots"
    out_tmp.mkdir(parents=True, exist_ok=True)
    tab_tmp.mkdir(parents=True, exist_ok=True)
    plots_tmp.mkdir(parents=True, exist_ok=True)

    commands_issued: list[str] = []

    def _fake_cmd(cmd: str) -> None:
        commands_issued.append(cmd)
        if "history export" in cmd:
            (out_tmp / "s02_raw_histories.txt").write_text(
                "1 136.15 0.45 1521 1473 48 0.12\n2 95.21 0.5154 1521 1473 48 0.05\n",
                encoding="utf-8",
            )

    fake_itasca = SimpleNamespace(
        command=_fake_cmd,
        ball=SimpleNamespace(list=lambda: [1, 2, 3], energy=lambda k: 0.9),
        wall=SimpleNamespace(energy=lambda k: 90.82),
        contact=SimpleNamespace(energy=lambda k: 25.81),
    )
    monkeypatch.setitem(sys.modules, "itasca", fake_itasca)
    spec = importlib.util.spec_from_file_location("solve_s02_entry_under_test", s02_entry_path)
    assert spec and spec.loader
    s02_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(s02_mod)
    monkeypatch.setattr(s02_mod, "OUT_DIR", out_tmp)
    monkeypatch.setattr(s02_mod, "TAB_DIR", tab_tmp)
    monkeypatch.setattr(s02_mod, "PLOTS_DIR", plots_tmp)
    s02_mod.main()

    runtime_summary = case_closeout._validate_results_summary(out_tmp / "results_summary.json")
    assert len(commands_issued) >= 5  # split pre-loading and unloading commands measured separately
    assert runtime_summary["stage_timings_sec"]["total_sec"] > 0

    validated = case_closeout._validate_results_summary(s02_summary_path)
    timings = validated.get("stage_timings_sec")
    assert isinstance(timings, dict)
    expected_keys = {
        "compaction_sec",
        "bonding_sec",
        "prestress_sec",
        "unloading_solve_sec",
        "postprocess_sec",
        "render_sec",
        "total_sec",
    }
    assert expected_keys.issubset(timings.keys())
    assert timings["total_sec"] > 0
    assert all(float(timings[k]) >= 0.0 for k in expected_keys)

    # 2. _validate_results_summary rejects invalid stage_timings_sec
    bad_summary = tmp_path / "bad_summary.json"
    bad_payload = dict(validated)
    bad_payload["stage_timings_sec"] = {**timings, "total_sec": 0.0}
    bad_summary.write_text(json.dumps(bad_payload), encoding="utf-8")
    with pytest.raises(ValueError, match="stage_timings_sec"):
        case_closeout._validate_results_summary(bad_summary)

    # 3. gui_job.Job.view() forwards stage_timings_sec when present in results_summary.json
    (tmp_path / "outputs").mkdir(exist_ok=True)
    (tmp_path / "outputs" / "results_summary.json").write_text(
        s02_summary_path.read_text(encoding="utf-8"), encoding="utf-8"
    )
    job = gui_job.Job(
        id="j_s02",
        url="http://127.0.0.1:9012",
        route={"product": "pfc3d", "port": 9012, "started": True, "instance": {"pid": 1, "instance_id": "b"}},
        directory=tmp_path,
        state="completed",
    )
    view = job.view()
    assert view.get("stage_timings_sec") == timings

    # 4. template_pfc9_servo_triaxial.p3dat has static-boundary GUI refresh outside FISH loops
    tpl_path = Path("D:/CodexSidecars/itasca-mcp/own-library/templates/template_pfc9_servo_triaxial.p3dat")
    tpl_text = tpl_path.read_text(encoding="utf-8")
    assert tpl_text.count("plot 'MCP Live Model'") >= 3
    for fish_block in re.findall(r"fish define .*?end", tpl_text, flags=re.S):
        assert "plot 'MCP Live Model'" not in fish_block


def test_connection_aware_dynamic_tool_visibility(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import AsyncMock
    from itasca_personal import gui_workflow, server as personal_server

    assert gui_workflow.REQUIRES_SESSION_TAG == "requires_active_gui_session"
    expected_gated = {
        "itasca_execute_code",
        "itasca_execute_task",
        "itasca_interrupt_task",
        "itasca_history_read",
        "itasca_user_figure",
        "itasca_case_closeout",
    }
    assert gui_workflow.SESSION_GATED_TOOLS == expected_gated

    all_tools = asyncio.run(personal_server.mcp.list_tools())
    all_names = [t.name for t in all_tools]
    assert len(all_names) == 36

    hidden_names = gui_workflow.visible_tool_names(all_names, session_active=False, enforce_gate=True)
    assert set(hidden_names).isdisjoint(expected_gated)
    assert len(hidden_names) == 30
    assert {"itasca_query_doc", "itasca_browse_doc", "itasca_gui_job", "itasca_module_runtime", "itasca_case_list"}.issubset(hidden_names)

    shown_names = gui_workflow.visible_tool_names(all_names, session_active=True, enforce_gate=True)
    assert len(shown_names) == 36

    mw_inactive = gui_workflow.VisibleGuiWorkflow(job_active=lambda: False, enforce_dynamic_visibility=True)
    listed_inactive = asyncio.run(mw_inactive.on_list_tools(None, AsyncMock(return_value=all_tools)))
    assert len(listed_inactive) == 30
    assert {t.name for t in listed_inactive}.isdisjoint(expected_gated)

    mw_active = gui_workflow.VisibleGuiWorkflow(job_active=lambda: True, enforce_dynamic_visibility=True)
    listed_active = asyncio.run(mw_active.on_list_tools(None, AsyncMock(return_value=all_tools)))
    assert len(listed_active) == 36
    gated_active = [t for t in listed_active if t.name in expected_gated]
    assert len(gated_active) == 6
    for t in gated_active:
        assert gui_workflow.REQUIRES_SESSION_TAG in (t.tags or set())
        assert (t.meta or {}).get("requires_active_gui_session") is True
        assert (t.meta or {}).get("session_active") is True

    # Dual-layer enforcement: even if a client cached list_tools(), on_call_tool blocks
    # every SESSION_GATED_TOOLS call when dynamic visibility is enabled and no GUI session is open.
    from fastmcp import Client, FastMCP
    gate_server = FastMCP("dual-layer-session-gate")
    @gate_server.tool()
    def itasca_query_doc(query: str) -> dict:
        return {"ok": True, "query": query}
    @gate_server.tool()
    def itasca_execute_code(code: str) -> dict:
        return {"ok": True, "dispatched": True}
    @gate_server.tool()
    def itasca_user_figure(content: dict) -> dict:
        return {"ok": True, "dispatched": True}
    active_flag = {"open": False}
    gate_server.add_middleware(gui_workflow.VisibleGuiWorkflow(job_active=lambda: active_flag["open"]))
    monkeypatch.setenv("ITASCA_DYNAMIC_TOOL_VISIBILITY", "1")

    async def _probe_dual_layer():
        async with Client(gate_server) as client:
            tools_off = await client.list_tools()
            assert [t.name for t in tools_off] == ["itasca_query_doc"]
            refused_exec = (await client.call_tool("itasca_execute_code", {"code": "print(1)"})).structured_content
            assert refused_exec["ok"] is False
            assert refused_exec["error"]["code"] == "session_required"
            assert refused_exec["error"]["canonical_code"] == "itasca_gui_session_required"
            assert refused_exec["error"]["details"]["dispatched"] is False
            assert "itasca_gui_job" in refused_exec["error"]["message"]
            refused_fig = (await client.call_tool("itasca_user_figure", {"content": {}})).structured_content
            assert refused_fig["ok"] is False and refused_fig["error"]["code"] == "session_required"
            active_flag["open"] = True
            tools_on = await client.list_tools()
            assert {t.name for t in tools_on} == {"itasca_query_doc", "itasca_execute_code", "itasca_user_figure"}
            ok_fig = (await client.call_tool("itasca_user_figure", {"content": {}})).structured_content
            assert ok_fig["ok"] is True

    asyncio.run(_probe_dual_layer())


@pytest.mark.asyncio
async def test_module_runtime_supports_all_16_official_recipes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from fastmcp import Client, FastMCP
    from itasca_personal import module_manifest, module_runtime

    monkeypatch.setattr(module_manifest, "REGISTRY", tmp_path / "registry")
    monkeypatch.setattr(case_workflow, "STATE", tmp_path / "ttl.sqlite3")

    server = FastMCP("all-16-recipes-test")
    module_runtime.register(server, asyncio.Lock())

    cases_16 = (
        "tunnelbbm", "softbonded", "rocktesting", "rocktesting3d",
        "bondedassembly", "pullout", "brazilian", "buttress",
        "fragmentation", "granulometry", "restitution", "rockslide",
        "shearpull", "sleevedtriaxial", "slidingwedge", "arraystrength",
    )
    async with Client(server) as client:
        for case_id in cases_16:
            work_dir = tmp_path / case_id
            res = (
                await client.call_tool(
                    "itasca_module_runtime",
                    {"action": "plan", "case_id": case_id, "work_dir": str(work_dir)},
                )
            ).structured_content
            assert res["ok"] is True, f"{case_id} failed: {res}"
            data = res["data"]
            assert data["case_id"] == case_id
            assert data["adapter"] == "official_recipe"
            assert data["recipe_module"] == f"itasca_geolab.recipes.{case_id}"
            assert (work_dir / "plan.json").is_file()

def test_server_main_preserves_full_handshake_catalog_and_supports_opt_in_visibility(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from itasca_personal import gui_workflow, server as personal_server

    monkeypatch.setenv("ITASCA_DYNAMIC_TOOL_VISIBILITY", "sentinel")
    monkeypatch.delenv("ITASCA_DYNAMIC_TOOL_VISIBILITY", raising=False)
    monkeypatch.setattr(personal_server, "upstream_main", lambda: None)
    personal_server.main()

    # Default handshake preserves all 33 tools with session metadata so hosts that freeze
    # tools/list on initialize never deadlock before steps 3-5.
    listed_default = asyncio.run(personal_server.mcp.list_tools())
    assert len(listed_default) == 36
    gated = [t for t in listed_default if t.name in gui_workflow.SESSION_GATED_TOOLS]
    assert len(gated) == 6
    assert all(gui_workflow.REQUIRES_SESSION_TAG in (t.tags or set()) for t in gated)

    # Opt-in dynamic filtering hides the 6 session-gated tools until gui_job opens.
    monkeypatch.setenv("ITASCA_DYNAMIC_TOOL_VISIBILITY", "1")
    listed_gated = asyncio.run(personal_server.mcp.list_tools())
    assert len(listed_gated) == 30


def test_gui_job_workflow_todo_and_state_delta_in_view_and_progress_json(tmp_path: Path) -> None:
    from itasca_personal.gui_job import Job, _write_progress

    job = Job(
        id="jobtodo123456",
        url="http://127.0.0.1:9012",
        route={"product": "pfc3d", "port": 9012, "started": True, "instance": {"instance_id": "i1", "pid": 100}},
        directory=tmp_path,
        live_plot_preset="mode_b",
    )
    _write_progress(job, status="ready", detail="gui opened")
    v1 = job.view()
    assert "workflow_todo" in v1 and len(v1["workflow_todo"]) == 5
    assert [step["step"] for step in v1["workflow_todo"]] == [
        "1_context_retrieval", "2_code_solve", "3_monitor_history", "4_plot_mode_b", "5_case_closeout"
    ]
    assert v1["state_delta"]["changed"] is True
    assert v1["state_delta"]["to_state"] == "ready"

    job.state = "running"
    _write_progress(job, status="running", detail="solve started")
    v2 = job.view()
    assert v2["state_delta"]["from_state"] == "ready"
    assert v2["state_delta"]["to_state"] == "running"
    assert v2["workflow_todo"][1]["status"] == "in_progress"

    job.state = "completed"
    job.receipt = {"result_completed": True, "presentation": {"state": "visible"}}
    _write_progress(job, status="completed", detail="solve and plot completed")
    p_disk = json.loads((tmp_path / "progress.json").read_text(encoding="utf-8"))
    assert p_disk["state_delta"]["to_state"] == "completed"
    assert p_disk["workflow_todo"][3]["status"] == "done"
    v3 = job.view()
    assert v3["pareto_evaluation"]["hard_gate_100_passed"] is True
    assert v3["pareto_evaluation"]["stop_directive"] == "STOP_RE_SOLVING"


@pytest.mark.asyncio
async def test_user_figure_emits_pareto_stop_directive_and_t1_visual_review_contract(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from unittest.mock import AsyncMock

    from itasca_personal import gui_job, user_figure

    out_png = tmp_path / "s02_mode_b.png"
    out_prj = tmp_path / "s02_mode_b.p3prj"
    sav_file = tmp_path / "model.sav"
    sav_file.write_bytes(b"SAV")
    tab = user_figure.write_itasca_tab(tmp_path / "curve.tab", [(0.0, 0.0), (1.0, 50.0)])

    async def fake_engine(_code: str) -> dict:
        out_prj.write_text("PRJ", encoding="utf-8")
        return {"ok": True, "timings": {"total_engine_ms": 120.0}}

    def fake_after(*_args, **_kwargs) -> dict:
        out_png.write_bytes(_png_bytes(2400, 1600))
        return {
            "figure_kind": "user_figure",
            "output_path": str(out_png),
            "image": {"path": str(out_png), "bytes": out_png.stat().st_size, "width": 2400, "height": 1600},
            "model_state": {"unchanged": True},
            "timings": {"total_engine_ms": 120.0},
        }

    monkeypatch.setenv("ITASCA_MCP_BRIDGE_URL", "http://127.0.0.1:9012")
    monkeypatch.setattr(user_figure, "_engine", fake_engine)
    monkeypatch.setattr(user_figure, "_after_engine", fake_after)
    monkeypatch.setattr(gui_job, "_require_idle", AsyncMock())
    monkeypatch.setattr(user_figure, "_verify_project_and_native", lambda *_a, **_kw: ({"plot_count": 1}, {"status": "passed"}))

    res = await user_figure.render(
        style_id="paper",
        model_source={"kind": "sav", "path": str(sav_file)},
        content={
            "preset": "rock_mode_b",
            "displacement_title": "位移 (m)",
            "fracture_title": "微裂纹",
            "curves": [{"table": "axial", "tab_path": str(tab), "color": "blue"}],
        },
        output_path=str(out_png),
        size=[2400, 1600],
    )
    assert res["pareto_evaluation"]["hard_gate_100_passed"] is True
    assert res["pareto_evaluation"]["pareto_knee_reached"] is True
    assert res["pareto_evaluation"]["pareto_target_band"] == "55-65%"
    assert res["pareto_evaluation"]["stop_directive"] == "STOP_OVERPOLISHING"
    assert res["t1_visual_review_contract"]["required_tool"] == "read_file"
    assert "magpie-vision:analyze_image" in res["t1_visual_review_contract"]["forbidden_tools"]


def test_gate_events_ledger_and_closeout_effectiveness_receipt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from itasca_personal import case_closeout

    db_path = tmp_path / "autoloop.sqlite3"
    monkeypatch.setattr(case_workflow, "STATE", db_path)

    case_dir = tmp_path / "case-eff" / "scripts"
    case_dir.mkdir(parents=True, exist_ok=True)
    bad_script = case_dir / "bad_loop.py"
    bad_script.write_text("import itasca\nfor _ in range(3):\n    itasca.command('model cycle 10')\n", encoding="utf-8")

    @case_workflow.guard_execution
    async def dummy_exec(entry_script: str | None = None, code: str | None = None):
        return {"ok": True, "data": {}}

    rejected = asyncio.run(dummy_exec(entry_script=str(bad_script)))
    assert rejected["ok"] is False
    # Unscoped inline code rejection must NOT pollute case-eff's case-scoped interception count.
    rejected_inline = asyncio.run(dummy_exec(code="import matplotlib.pyplot as plt\n"))
    assert rejected_inline["ok"] is False
    case_workflow.record_gate_event("bm25_injection", "auto_bm25_top3", "injected 3 refs", case_id="case-eff")

    summary = case_workflow.summarize_gate_events(case_id="case-eff")
    assert summary["auto_gate_interceptions"] == 1
    assert summary["unscoped_gate_interceptions"] == 1
    assert summary["auto_bm25_injections"] == 1
    assert summary["intercepted_rules"] == ["python_outer_loop"]

    import inspect
    closeout_src = inspect.getsource(case_closeout.closeout)
    assert "institution_effectiveness_receipt" in closeout_src


def test_workflow_inspect_all_declared_tools_are_registered() -> None:
    from itasca_personal import server as personal_server, workflow_inspect

    fmap = workflow_inspect.feature_map()
    for feat in fmap["features"]:
        for tool_name in feat["tools"]:
            assert asyncio.run(personal_server.mcp.get_tool(tool_name)) is not None, (
                f"Dead/unregistered tool in workflow_inspect.FEATURES[{feat['feature_id']}]: {tool_name}"
            )
