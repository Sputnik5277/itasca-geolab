"""Red-to-Green tests for Batch 4B 5 P0 upstream/gate/template fixes."""
from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest


def test_gui_plot_3cloud_dynamic_dz_and_honest_axis() -> None:
    from itasca_personal import gui_plot

    # Old bug 1: hardcoded dz=0.098 collided on H=0.10014 m cylinders; expect dz >= 1.25 * H
    cmds = gui_plot.build_live_3cloud_commands(
        specimen_height=0.10014,
        strain_history="step_num",
    )
    joined = "\n".join(cmds)
    assert "0.098" not in joined, "Hardcoded dz=0.098 must not be used for H=0.10014 m"
    # Extract translate (0, 0, <z>) from first cloud
    import re

    m = re.search(r"translate\s*\(\s*0\s*,\s*0\s*,\s*([0-9.]+)\s*\)", joined)
    assert m is not None
    dz_val = float(m.group(1))
    assert dz_val >= 1.25 * 0.10014 - 1e-6

    # Explicit undersized dz must also clamp up to >= 1.25 * specimen_height when specimen_height is given
    cmds_clamped = gui_plot.build_live_3cloud_commands(specimen_height=0.15, dz=0.098)
    m2 = re.search(r"translate\s*\(\s*0\s*,\s*0\s*,\s*([0-9.]+)\s*\)", "\n".join(cmds_clamped))
    assert m2 is not None and float(m2.group(1)) >= 1.25 * 0.15 - 1e-6

    # Old bug 2: step_num mislabeled as '轴向应变 (%)'
    assert "轴向应变 (%)" not in joined
    assert "step" in joined or "步" in joined


def test_gui_plot_and_gui_job_no_path_nameerror_on_reload(tmp_path: Path) -> None:
    from itasca_personal import gui_job, gui_plot

    # Reproduce exact <execute_code> line-3 failure scenario inside an empty globals() dict
    src_dir = str(Path(__file__).resolve().parents[1] / "src")
    sandbox_ns: dict = {}
    exec(
        f"import sys, importlib\n"
        f"sys.path.insert(0, {src_dir!r})\n"
        "from itasca_personal import gui_plot as _gp\n"
        "importlib.reload(_gp)\n"
        "assert 'Path' in vars(_gp)\n",
        sandbox_ns,
    )

    importlib.reload(gui_plot)
    importlib.reload(gui_job)

    class _FakeBall:
        def __init__(self, z: float) -> None:
            self._z = z

        def pos_z(self) -> float:
            return self._z

    class _FakeBallColl:
        def list(self):
            return [_FakeBall(-0.05), _FakeBall(0.05)]

        def count(self) -> int:
            return 2

    class _FakePlotPage:
        def isVisible(self) -> bool:
            return True

        def visibleRegion(self):
            return self

        def isEmpty(self) -> bool:
            return False

        def width(self) -> int:
            return 400

        def height(self) -> int:
            return 300

        def parentWidget(self):
            return None

    class _FakeEngine:
        def __init__(self) -> None:
            self.cmds: list[str] = []
            self.ball = _FakeBallColl()

        def command(self, cmd: str) -> None:
            self.cmds.append(cmd)

        def cycle(self) -> int:
            return 10

    # Mock minimal widget hierarchy via QMainWindow/TiledViewer/ItascaDockWidget
    class _Obj:
        def __init__(self, cls_name: str, title: str = "", parent=None, *, vis: bool = True) -> None:
            self._cls = cls_name
            self._title = title
            self._parent = parent
            self._vis = vis

        class _Meta:
            def __init__(self, c: str) -> None:
                self._c = c

            def className(self) -> str:
                return self._c

        def metaObject(self):
            return self._Meta(self._cls)

        def windowTitle(self) -> str:
            return self._title

        def objectName(self) -> str:
            return self._title

        def isVisible(self) -> bool:
            return self._vis

        def isMinimized(self) -> bool:
            return False

        def inherits(self, name: str) -> bool:
            return self._cls == name

        def parentWidget(self):
            return self._parent

        def visibleRegion(self):
            return self

        def isEmpty(self) -> bool:
            return False

        def width(self) -> int:
            return 400

        def height(self) -> int:
            return 300

    main = _Obj("QMainWindow", "PFC3D")
    viewer = _Obj("TiledViewer", "Viewer", parent=main)
    dock = _Obj("ItascaDockWidget", "MCP Live Model", parent=viewer)
    page = _Obj("Qt::PlotPage", "", parent=dock)
    disp = _Obj("Qt::PlotDisplay", "", parent=dock)

    class _FakeApp:
        def topLevelWidgets(self):
            return [main]

        def allWidgets(self):
            return [main, viewer, dock, page, disp]

    eng = _FakeEngine()
    res = gui_plot.present_engine_plot(
        eng,
        "MCP Live Model",
        "ball",
        refresh_model=True,
        require_model=True,
        application=_FakeApp(),
        preset="3cloud",
    )
    assert res["visible"] is True
    assert any("translate (0, 0, 0.125)" in c for c in eng.cmds)


def test_sleevedtriaxial_modular_entry_bilingual_search_and_work_scan(tmp_path: Path) -> None:
    from itasca_personal import tools as personal_tools
    from itasca_personal.code import workflow_runner

    manifest_path = Path(workflow_runner.MANIFEST)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    st = manifest["sleevedtriaxial"]
    modular_Joined = " ".join(st.get("modular_scripts") or [])
    assert "01_specimen_sleeve.dat" in modular_Joined
    assert "SLEEVED-3V.p3dat" in modular_Joined

    # Bilingual search: Chinese-only query must match English official recipe/modular files
    matched_cn = personal_tools._match_official_recipes("柔性膜三轴")
    assert any(m["case_id"] == "sleevedtriaxial" for m in matched_cn)
    matched_cleat = personal_tools._match_official_recipes("3D 割理巴西劈裂")
    assert any(m["case_id"] == "brazilian" for m in matched_cleat)

    # Error-time work history asset scanner
    fake_work = tmp_path / "work"
    (fake_work / "itasca-sleevedtriaxial-modular-20261115" / "scripts").mkdir(parents=True)
    s1 = fake_work / "itasca-sleevedtriaxial-modular-20261115" / "scripts" / "01_specimen_sleeve.dat"
    s1.write_text("; sleeve test\n", encoding="utf-8")
    hits = workflow_runner.scan_work_history_assets("柔性膜 炸膜 Null Pointer", work_root=fake_work)
    assert any("01_specimen_sleeve.dat" in h["path"] for h in hits)


def test_rea151_and_inspect_4_new_rules_plus_mcp_ban() -> None:
    from itasca_personal import server as personal_server
    from itasca_personal.code.rea151_linter import find_rea151_violations
    from itasca_personal.code.rule_catalog import RULE_CATALOG

    bad_servo = "wall servo force (0,0,-1e5) gain-factor 0.5 activate true range id 3\n"
    bad_shell = "structure shell import from-geometry 'Default' element-type dkt-cst\nmodel mechanical timestep automatic\n"
    bad_solve_and = "model solve ratio-average 1e-5 cycles 30000 and\n"
    bad_chart = "plot 'MCP Live Model' item create chart-history active on history 'a' vs 'b' position 52 51\n"

    catalog_rules = {r["rule"] for r in RULE_CATALOG}
    for bad_txt, expected_rule in (
        (bad_servo, "PFC9_WALL_SERVO_NO_VMAX"),
        (bad_shell, "PFC9_SHELL_TIMESTEP_AUTO"),
        (bad_solve_and, "PFC9_SOLVE_AND_FORCE_FULL_CYCLES"),
        (bad_chart, "PFC9_CHART_HISTORY_MISSING_TITLE"),
    ):
        v_mcp = find_rea151_violations(bad_txt, filename="bad.p3dat")
        assert any(v["rule"] == expected_rule and v["severity"] == "CRITICAL" for v in v_mcp), f"MCP missing {expected_rule}"
        assert expected_rule in catalog_rules, f"RULE_CATALOG missing {expected_rule}"

    good_txt = (
        "program threads 16\n"
        "structure shell import from-geometry 'Default' element-type dkt-cst\n"
        "model mechanical timestep scale\n"
        "wall servo force (0,0,-1e5) velocity-max 1e-5 activate true range id 3\n"
        "plot 'M' item create chart-history active on history 'a' vs 'b' title active true text 'Curve'\n"
        "model solve ratio-average 1e-5 cycles 30000\n"
    )
    assert [v for v in find_rea151_violations(good_txt, filename="good.p3dat") if v["severity"] == "CRITICAL"] == []

    # MCP instructions concurrency ban
    instr = personal_server.mcp.instructions or ""
    assert "itasca_check_task_status" in instr and "itasca_gui_job" in instr


def test_supervision_template_upgrade_and_8_section_ledger() -> None:
    from itasca_personal import server as personal_server

    instr = personal_server.mcp.instructions or ""
    for token in ("2400x1600", "read_file", "itasca_case_closeout", "self_harness_audit"):
        assert token in instr, f"Missing supervision contract token in mcp.instructions: {token}"
    ops_skill_p = Path(r"C:\Users\win\.gemini\config\skills\itasca-mcp-ops\SKILL.md")
    if ops_skill_p.is_file():
        ops_skill = ops_skill_p.read_text(encoding="utf-8")
        assert "read_file" in ops_skill and "itasca-mcp-ops" in ops_skill
