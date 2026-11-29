"""Red->Green tests for mcp-gates-v2 (Yu2026 Fig.5/10 4 mechanical gates)."""
from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest


_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _write_png(p: Path) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(_TINY_PNG)
    return p


def _base_fig(fig_id: str, label: str, img_p: Path, *, done: bool = True, extra_note: str = "实测对比无误。") -> dict:
    return {
        "fig_id": fig_id,
        "label": label,
        "title": f"{label} 复现验证",
        "subtitle": "Yu2026 测试面板",
        "done": done,
        "status": "done" if done else "todo",
        "original_images": [{"path": str(img_p), "caption": f"{label} 原图"}],
        "repro_views": [{"view_id": "v0", "button_label": "复现", "panel_title": "1:1 复现", "path": str(img_p), "caption": "复现图"}],
        "sections": {
            "deconstruction": {"left_items": ["原图拆解条目"], "right_items": [extra_note]},
            "quantitative_table": {"headers": ["指标", "原值", "复现"], "rows": [["UCS (MPa)", "61.6", "63.4"]]},
            "trend_verdict": [{"criterion": "趋势一致", "status": "ok", "status_label": "PASS", "detail": extra_note}],
            "gap_root_cause": [{"title": "边界说明", "severity": "minor", "detail": "已消融核实。"}],
            "mcp_boundary": [{"scope": "GeoLab v2", "status": "ok", "detail": "全链路可追溯。"}],
        },
        "falsification_bar": {
            "falsifier": "独立脚本重算偏差 > 2%",
            "failure_condition": "任一门禁不通过",
            "unknowns": "[P2 客观边界] 单图单元测试固件",
        },
    }


def test_gate1_table_wrap_zero_inner_overflow_fail_closed(tmp_path: Path) -> None:
    """Gate 1: Playwright receipt must prove .table-wrap scrollWidth <= clientWidth (0px inner clip)."""
    from itasca_geolab.closeout.audit_gallery_builder import build_audit_gallery_html
    from itasca_geolab.closeout.audit_gallery_gate import (
        TABLE_WRAP_AUDIT_JS,
        evaluate_audit_gallery_closeout,
        probe_gallery_playwright_layout,
    )

    assert ".table-wrap" in TABLE_WRAP_AUDIT_JS and "scrollWidth" in TABLE_WRAP_AUDIT_JS and "clientWidth" in TABLE_WRAP_AUDIT_JS
    assert callable(probe_gallery_playwright_layout)

    img = _write_png(tmp_path / "img.png")
    shot_d = _write_png(tmp_path / "pw_1440.png")
    shot_m = _write_png(tmp_path / "pw_390.png")
    spec = {
        "case_id": "SMOKE_YU2026_G1",
        "title": "Yu2026 Gate 1 Test",
        "figures": [_base_fig("fig05", "Fig. 5", img, done=True)],
    }
    out_html = tmp_path / "outputs" / "audit_gallery.html"
    manifest_p = tmp_path / "outputs" / "audit_gallery_manifest.json"

    # Case A: missing table_wrap_max_overflow_px must veto fail-closed
    build_audit_gallery_html(
        spec,
        output_html=out_html,
        emit_manifest=manifest_p,
        playwright_receipt={
            "1440x900": {"horizontal_overflow_px": 0, "console_errors": 0, "page_errors": 0, "screenshot": str(shot_d)},
            "390x844": {"horizontal_overflow_px": 0, "console_errors": 0, "page_errors": 0, "screenshot": str(shot_m)},
        },
        verification_receipt={"status": "PASS", "fail_count": 0},
    )
    g_missing = evaluate_audit_gallery_closeout(tmp_path, require_present=True)
    assert g_missing["ok"] is False and g_missing["vetoed"] is True
    assert any("table_wrap" in v for v in g_missing["violations"])

    # Case B: nonzero table_wrap_max_overflow_px > 0 must veto
    man = json.loads(manifest_p.read_text(encoding="utf-8"))
    man["playwright_receipt"]["1440x900"]["table_wrap_max_overflow_px"] = 0
    man["playwright_receipt"]["390x844"]["table_wrap_max_overflow_px"] = 24
    manifest_p.write_text(json.dumps(man, ensure_ascii=False), encoding="utf-8")
    g_clip = evaluate_audit_gallery_closeout(tmp_path, require_present=True)
    assert g_clip["ok"] is False and any("table_wrap" in v for v in g_clip["violations"])

    # Case C: scrollWidth > clientWidth entry in table_wrap_overflows must veto even if max=0
    man["playwright_receipt"]["390x844"]["table_wrap_max_overflow_px"] = 0
    man["playwright_receipt"]["390x844"]["table_wrap_overflows"] = [
        {"fig_id": "fig05", "scrollWidth": 420, "clientWidth": 360, "overflow_px": 60}
    ]
    manifest_p.write_text(json.dumps(man, ensure_ascii=False), encoding="utf-8")
    g_item = evaluate_audit_gallery_closeout(tmp_path, require_present=True)
    assert g_item["ok"] is False and any("table_wrap" in v for v in g_item["violations"])

    # Case D: 0px inner overflow on both viewports passes
    man["playwright_receipt"]["390x844"]["table_wrap_overflows"] = []
    manifest_p.write_text(json.dumps(man, ensure_ascii=False), encoding="utf-8")
    g_ok = evaluate_audit_gallery_closeout(tmp_path, require_present=True)
    assert g_ok["ok"] is True and g_ok["vetoed"] is False


def test_gate2_stale_done_figure_backref_blocked_in_builder_and_gate(tmp_path: Path) -> None:
    """Gate 2: Block stale '留待...Fig. <id>' backrefs in other panels for done=True figures."""
    from itasca_geolab.closeout.audit_gallery_builder import build_audit_gallery_html
    from itasca_geolab.closeout.audit_gallery_gate import (
        evaluate_audit_gallery_closeout,
        find_stale_done_figure_backrefs,
    )

    img = _write_png(tmp_path / "img.png")
    shot_d = _write_png(tmp_path / "pw_1440.png")
    shot_m = _write_png(tmp_path / "pw_390.png")
    pw_ok = {
        "1440x900": {"horizontal_overflow_px": 0, "table_wrap_max_overflow_px": 0, "console_errors": 0, "page_errors": 0, "screenshot": str(shot_d)},
        "390x844": {"horizontal_overflow_px": 0, "table_wrap_max_overflow_px": 0, "console_errors": 0, "page_errors": 0, "screenshot": str(shot_m)},
    }

    # Unit check: Fig. 1 done must NOT falsely match Fig. 10; cross-sentence must NOT falsely match
    hits_clean = find_stale_done_figure_backrefs(
        {"fig04": "参数标定留待 Fig. 10 展开。另见 Fig. 1 已完审。"},
        [{"fig_id": "fig01", "label": "Fig. 1", "done": True}, {"fig_id": "fig10", "label": "Fig. 10", "done": False}],
    )
    assert hits_clean == []

    # Real stale backref to done Fig. 10 in Fig. 4 panel
    stale_spec = {
        "case_id": "SMOKE_YU2026_G2",
        "title": "Yu2026 Gate 2 Test",
        "figures": [
            _base_fig("fig04", "Fig. 4", img, done=True, extra_note="2D/3D 标定留待后续 Fig. 10 展开验证。"),
            _base_fig("fig10", "Fig. 10", img, done=True, extra_note="已完成 2D/3D Bessel 标定。"),
            _base_fig("fig11", "Fig. 11", img, done=False, extra_note="待审面板。"),
        ],
    }

    # Builder fail-closed by default
    with pytest.raises(ValueError, match=r"Fig\.\s*10|fig10|stale"):
        build_audit_gallery_html(stale_spec)

    # Even if built with allow_stale_backrefs=True (or hand-edited HTML), closeout gate MUST veto
    out_html = tmp_path / "outputs" / "audit_gallery.html"
    manifest_p = tmp_path / "outputs" / "audit_gallery_manifest.json"
    build_audit_gallery_html(
        stale_spec,
        output_html=out_html,
        emit_manifest=manifest_p,
        playwright_receipt=pw_ok,
        verification_receipt={"status": "PASS", "fail_count": 0},
        allow_stale_backrefs=True,
    )
    g_stale = evaluate_audit_gallery_closeout(tmp_path, require_present=True)
    assert g_stale["ok"] is False and g_stale["vetoed"] is True
    assert any("stale_done_fig_backref" in v and "fig04" in v and "10" in v for v in g_stale["violations"])

    # Clean spec: pointing to unfinished Fig. 11 and referencing completed Fig. 10 cleanly passes both builder & gate
    clean_spec = {
        "case_id": "SMOKE_YU2026_G2",
        "title": "Yu2026 Gate 2 Clean",
        "figures": [
            _base_fig("fig04", "Fig. 4", img, done=True, extra_note="已在 Fig. 10 闭环；多矿物矩阵留待 Fig. 11 验证。"),
            _base_fig("fig10", "Fig. 10", img, done=True, extra_note="已完成 2D/3D Bessel 标定。"),
            _base_fig("fig11", "Fig. 11", img, done=False, extra_note="待审面板。"),
        ],
    }
    build_audit_gallery_html(
        clean_spec,
        output_html=out_html,
        emit_manifest=manifest_p,
        playwright_receipt=pw_ok,
        verification_receipt={"status": "PASS", "fail_count": 0},
    )
    g_ok = evaluate_audit_gallery_closeout(tmp_path, require_present=True)
    assert g_ok["ok"] is True, f"Unexpected violations: {g_ok}"


def test_gate3_pb_strength_only_no_stiffness_warning_and_exemption() -> None:
    """Gate 3: Detect contact loops updating pb_coh/pb_ten without pb_kn/pb_ks (WARNING + exemption)."""
    from itasca_geolab.code.rea151_linter import check_rea151_gate, find_rea151_violations
    from itasca_geolab.code.rule_catalog import RULE_CATALOG

    assert any(r["rule"] == "PFC9_PB_STRENGTH_ONLY_NO_STIFFNESS" and r["severity"] == "CRITICAL" for r in RULE_CATALOG)

    # Python RED: contact loop weakens pb_coh/pb_ten with zero pb_kn/pb_ks update
    py_bad = (
        "import itasca as it\n"
        "for c in it.contact.list('ball-ball'):\n"
        "    c.set_prop('pb_coh', 12.0e6)\n"
        "    c.set_prop('pb_ten', 6.0e6)\n"
    )
    v_py_bad = [v for v in find_rea151_violations(py_bad, filename="weaken.py") if v["rule"] == "PFC9_PB_STRENGTH_ONLY_NO_STIFFNESS"]
    assert len(v_py_bad) == 1 and v_py_bad[0]["severity"] == "CRITICAL"
    # Must be CRITICAL (blocking in check_rea151_gate)
    with pytest.raises(ValueError, match="PFC9_PB_STRENGTH_ONLY_NO_STIFFNESS"):
        check_rea151_gate(py_bad, filename="weaken.py")

    # Python GREEN 1: co-softens pb_kn and pb_ks
    py_good = (
        "import itasca as it\n"
        "for c in it.contact.list('ball-ball'):\n"
        "    c.set_prop('pb_coh', 12.0e6)\n"
        "    c.set_prop('pb_ten', 6.0e6)\n"
        "    c.set_prop('pb_kn', 5.0e10)\n"
        "    c.set_prop('pb_ks', 2.0e10)\n"
    )
    assert not [v for v in find_rea151_violations(py_good, filename="weaken.py") if v["rule"] == "PFC9_PB_STRENGTH_ONLY_NO_STIFFNESS"]

    # Python GREEN 2: explicit # intentional_strength_only exemption
    py_exempt = (
        "import itasca as it\n"
        "# intentional_strength_only\n"
        "for c in it.contact.list('ball-ball'):\n"
        "    c.set_prop('pb_coh', 12.0e6)\n"
        "    c.set_prop('pb_ten', 6.0e6)\n"
    )
    assert not [v for v in find_rea151_violations(py_exempt, filename="ablation.py") if v["rule"] == "PFC9_PB_STRENGTH_ONLY_NO_STIFFNESS"]

    # Python GREEN 3: read-only inspection of pb_coh must NOT trigger
    py_read = (
        "import itasca as it\n"
        "vals = []\n"
        "for c in it.contact.list('ball-ball'):\n"
        "    vals.append(c.prop('pb_coh'))\n"
    )
    assert not [v for v in find_rea151_violations(py_read, filename="inspect.py") if v["rule"] == "PFC9_PB_STRENGTH_ONLY_NO_STIFFNESS"]

    # FISH RED + GREEN (with stiffness & with ; intentional_strength_only)
    fish_bad = (
        "fish define weaken_contacts\n"
        "  loop foreach local cp contact.list('ball-ball')\n"
        "    contact.prop(cp, 'pb_coh') = 1.5e7\n"
        "    contact.prop(cp, 'pb_ten') = 0.8e7\n"
        "  end_loop\n"
        "end\n"
    )
    v_fish_bad = [v for v in find_rea151_violations(fish_bad, filename="weaken.p2dat") if v["rule"] == "PFC9_PB_STRENGTH_ONLY_NO_STIFFNESS"]
    assert len(v_fish_bad) == 1 and v_fish_bad[0]["severity"] == "CRITICAL"

    fish_exempt = (
        "fish define weaken_contacts\n"
        "  ; intentional_strength_only\n"
        "  loop foreach local cp contact.list('ball-ball')\n"
        "    contact.prop(cp, 'pb_coh') = 1.5e7\n"
        "  end_loop\n"
        "end\n"
    )
    assert not [v for v in find_rea151_violations(fish_exempt, filename="weaken.p2dat") if v["rule"] == "PFC9_PB_STRENGTH_ONLY_NO_STIFFNESS"]


def test_gate4_theory_eval_diffusion_dim_mismatch_and_coarse_be_lag() -> None:
    """Gate 4: Warn on cylinder_3d vs rect_2d diffusion calibration bias & coarse BE dt=3600s lag."""
    from itasca_geolab.bricks.theory_eval import (
        audit_diffusion_calibration_warnings,
        evaluate_theory_spec,
    )

    spec_warn = {
        "schema_version": "theory_spec.v1",
        "case_id": "SMOKE_YU2026_G4",
        "constants": {"D_2d": 2.5e-8, "lx_m": 0.05, "ly_m": 0.10},
        "variables": {
            "h": {"unit": "h", "physical_bounds": [0.0, 24.0]},
        },
        "equations": [
            {
                "eq_id": "eq26_newman",
                "name": "Yu2026 Eq.(26) 2D Newman Diffusion",
                "output_unit": "%",
                "physical_bounds": [0.0, 3.0],
                "experiment_geometry": "cylinder_3d",
                "model_geometry": "rect_2d",
                "time_integration": {"scheme": "BE", "dt_s": 3600.0},
                "oracle_ref": {
                    "func": "newman_2d_3d_diffusion",
                    "kwargs": {"diffusivity_2d": 2.5e-8, "lx_m": 0.05, "ly_m": 0.10, "hours": [0.0, 1.0, 3.0, 10.0]},
                },
            }
        ],
    }

    res = evaluate_theory_spec(spec_warn)
    assert res["ok"] is True
    assert "warnings" in res
    codes = {w["code"] for w in res["warnings"]}
    assert "DIFFUSION_DIM_MISMATCH_2D_VS_3D" in codes
    assert "DIFFUSION_COARSE_BE_STEP_LAG" in codes

    w_dim = next(w for w in res["warnings"] if w["code"] == "DIFFUSION_DIM_MISMATCH_2D_VS_3D")
    assert 2.77 <= w_dim["metrics"]["gamma_early"] <= 2.79
    assert 2.34 <= w_dim["metrics"]["gamma_radial"] <= 2.35
    assert 2.07 <= w_dim["metrics"]["gamma_late"] <= 2.08

    w_be = next(w for w in res["warnings"] if w["code"] == "DIFFUSION_COARSE_BE_STEP_LAG")
    assert w_be["metrics"]["dt_s"] == 3600.0
    assert w_be["metrics"]["lambda1_dt"] > 0.40
    assert w_be["metrics"]["est_be_1step_lag_pct"] < -10.0

    # Clean spec: matched geometry (cylinder_3d == cylinder_3d) + Crank-Nicolson (CN) or fine BE dt=60s -> 0 warnings
    spec_clean = {
        "schema_version": "theory_spec.v1",
        "case_id": "SMOKE_YU2026_G4_CLEAN",
        "constants": {"D_2d": 2.5e-8, "lx_m": 0.05, "ly_m": 0.10},
        "variables": {"h": {"unit": "h", "physical_bounds": [0.0, 24.0]}},
        "equations": [
            {
                "eq_id": "eq26_matched",
                "output_unit": "%",
                "physical_bounds": [0.0, 3.0],
                "experiment_geometry": "cylinder_3d",
                "model_geometry": "cylinder_3d",
                "time_integration": {"scheme": "CN", "dt_s": 300.0},
                "oracle_ref": {
                    "func": "newman_2d_3d_diffusion",
                    "kwargs": {"diffusivity_2d": 2.5e-8, "lx_m": 0.05, "ly_m": 0.10, "hours": [0.0, 1.0, 3.0]},
                },
            }
        ],
    }
    assert audit_diffusion_calibration_warnings(spec_clean) == []
    res_clean = evaluate_theory_spec(spec_clean)
    assert res_clean["ok"] is True and res_clean["warnings"] == []


def test_codex_redteam_5_counterexamples_closed(tmp_path: Path) -> None:
    """Regression locks for all 5 heterogeneous Codex red-team counterexamples."""
    import math
    from itasca_geolab.bricks.theory_eval import audit_diffusion_calibration_warnings
    from itasca_geolab.closeout.audit_gallery_builder import build_audit_gallery_html
    from itasca_geolab.closeout.audit_gallery_gate import evaluate_audit_gallery_closeout, find_stale_done_figure_backrefs
    from itasca_geolab.code.rea151_linter import find_rea151_violations

    # RT-1: table_wrap_overflows=[] + table_wrap_count=0 without table_wrap_max_overflow_px must VETO
    img = _write_png(tmp_path / "rt.png")
    shot_d = _write_png(tmp_path / "rt_1440.png")
    shot_m = _write_png(tmp_path / "rt_390.png")
    spec = {"case_id": "SMOKE_RT1", "title": "RT1", "figures": [_base_fig("fig05", "Fig. 5", img, done=True)]}
    build_audit_gallery_html(
        spec,
        output_html=tmp_path / "outputs" / "audit_gallery.html",
        emit_manifest=tmp_path / "outputs" / "audit_gallery_manifest.json",
        playwright_receipt={
            "1440x900": {"horizontal_overflow_px": 0, "table_wrap_overflows": [], "table_wrap_count": 0, "console_errors": 0, "page_errors": 0, "screenshot": str(shot_d)},
            "390x844": {"horizontal_overflow_px": 0, "table_wrap_overflows": [], "table_wrap_count": 0, "console_errors": 0, "page_errors": 0, "screenshot": str(shot_m)},
        },
        verification_receipt={"status": "PASS", "fail_count": 0},
    )
    g1 = evaluate_audit_gallery_closeout(tmp_path, require_present=True)
    assert g1["ok"] is False
    assert any("playwright_table_wrap_overflow_missing" in v for v in g1["violations"])
    assert any("playwright_table_wrap_coverage_insufficient" in v for v in g1["violations"])

    # RT-2: newline or inline HTML tag between '留待' and 'Fig. 10' must STILL be caught
    hits_nl = find_stale_done_figure_backrefs(
        {"fig04": "2D/3D 标定留待\nFig. 10 验证"},
        [{"fig_id": "fig10", "label": "Fig. 10", "done": True}],
    )
    assert len(hits_nl) == 1 and hits_nl[0]["target_done_fig_id"] == "fig10"

    # RT-3: read-only c.prop('pb_kn') inside strength-only loop must NOT suppress warning
    py_read_k = (
        "import itasca as it\n"
        "for c in it.contact.list('ball-ball'):\n"
        "    c.set_prop('pb_coh', 1.0e6)\n"
        "    k = c.prop('pb_kn')\n"
    )
    assert any(v["rule"] == "PFC9_PB_STRENGTH_ONLY_NO_STIFFNESS" for v in find_rea151_violations(py_read_k, filename="rk.py"))

    # RT-4: string literal containing '# intentional_strength_only' must NOT grant file-wide exemption
    py_str_ex = (
        "note = '# intentional_strength_only'\n"
        "import itasca as it\n"
        "for c in it.contact.list('ball-ball'):\n"
        "    c.set_prop('pb_coh', 1.0e6)\n"
    )
    assert any(v["rule"] == "PFC9_PB_STRENGTH_ONLY_NO_STIFFNESS" for v in find_rea151_violations(py_str_ex, filename="se.py"))

    # RT-5: cylinder_3d BE lag must use cylindrical Bessel eigenvalue (lambda1*dt = 0.2075 >= 0.15 -> WARN)
    d_cyl = 0.1 / (((math.pi / 0.05) ** 2 + (math.pi / 0.10) ** 2) * 300.0)
    spec_cyl = {
        "constants": {"D": d_cyl, "lx_m": 0.05, "ly_m": 0.10},
        "equations": [{
            "eq_id": "cyl_be",
            "model_geometry": "cylinder_3d",
            "experiment_geometry": "cylinder_3d",
            "time_integration": {"scheme": "BE", "dt_s": 300.0},
        }],
    }
    w_cyl = audit_diffusion_calibration_warnings(spec_cyl)
    assert any(w["code"] == "DIFFUSION_COARSE_BE_STEP_LAG" and w["metrics"]["lambda1_dt"] > 0.20 for w in w_cyl)
