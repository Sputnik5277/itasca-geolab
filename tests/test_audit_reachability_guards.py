"""Regression guards for 2026-11-24 Full-Chain Reachability & Safe-Rail Audit (G1-G11)."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import struct
import zlib
from pathlib import Path

import pytest


def _make_solid_png(width: int, height: int, rgb: tuple[int, int, int] = (0, 0, 0)) -> bytes:
    def _chunk(ctype: bytes, data: bytes) -> bytes:
        c = ctype + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    row = b"\x00" + bytes(rgb) * width
    idat = zlib.compress(row * height)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def test_g1_thin_shell_dependencies_weight_fingerprint_and_preflight(tmp_path: Path) -> None:
    from itasca_personal.code.batch_scheduler import (
        collect_script_dependencies,
        compute_script_fingerprint,
        estimate_script_weight,
    )
    from itasca_personal.code.pfc_script_hygiene import admit_batch_scripts

    child = tmp_path / "heavy_child.p3dat"
    cfg = tmp_path / "cfg.json"
    shell = tmp_path / "thin_shell.p3dat"
    child.write_bytes(
        b"; c1\r\n; c2\r\nmodel new\r\n"
        b"ball distribute porosity 0.35 radius 0.001 0.002\r\n"
        b"model solve ratio-average 1e-5 cycles 500000 and\r\n"
    )
    cfg.write_text(json.dumps({"cycles": 500000, "E": 10e9}), encoding="utf-8")
    shell.write_bytes(b"; wrapper 1\r\n; wrapper 2\r\nprogram call 'heavy_child.p3dat'\r\n")

    deps = collect_script_dependencies(shell, max_depth=2)
    assert child.resolve() in deps
    assert cfg.resolve() in deps

    w = estimate_script_weight(shell)
    assert w["is_heavy"] is True
    assert w["max_cycles"] >= 500000

    fp1 = compute_script_fingerprint(shell)
    cfg.write_text(json.dumps({"cycles": 999999, "E": 99e9}), encoding="utf-8")
    fp2 = compute_script_fingerprint(shell)
    assert fp1 != fp2, "Editing cfg.json must invalidate script SHA256 fingerprint"

    child.write_bytes(
        b"; c1\r\n; c2\r\nmodel new\r\n"
        b"model solve ratio-average 1e-5 cycles 999999 and\r\n"
    )
    fp3 = compute_script_fingerprint(shell)
    assert fp2 != fp3, "Editing program-call child script must invalidate SHA256 fingerprint"

    with pytest.raises(ValueError, match="PREFLIGHT_BLOCKED"):
        admit_batch_scripts([shell], skip_preflight=False)


def test_g2_console_fail_fast_detects_python_traceback() -> None:
    from itasca_personal.code.console_fail_fast import detect_console_failure_reason

    fake_stdout = (
        "PFC3D 9.00\n"
        "Traceback (most recent call last):\n"
        '  File "run.py", line 12, in <module>\n'
        "NameError: name 'missing_var' is not defined\n"
        "program exit\n"
    )
    reason = detect_console_failure_reason(fake_stdout)
    assert reason is not None
    assert "Traceback" in reason or "NameError" in reason
    assert detect_console_failure_reason("PFC3D 9.00\nCycle 1000 complete\nprogram exit\n") is None


def test_g3_dynamic_budget_counts_gui_solvers_and_clamps_explicit_mem() -> None:
    from itasca_personal.code.batch_scheduler import _SOLVER_PROC_RE, compute_dynamic_thread_budget

    assert _SOLVER_PROC_RE.match("pfc3d900_gui.exe") is not None
    assert _SOLVER_PROC_RE.match("flac3d900_gui.exe") is not None
    assert _SOLVER_PROC_RE.match("pfc3d900_console.exe") is not None

    b = compute_dynamic_thread_budget(
        logical_cores=32, avail_mem_gb=9.0, active_solvers=2, requested_max_threads=32
    )
    assert b["max_heavy_conc"] == 1, f"explicit mode must still honor mem_heavy_cap: {b}"


def test_g9_wrap_script_with_threads_has_crlf_and_comment_padding(tmp_path: Path) -> None:
    from itasca_personal.code.batch_scheduler import _wrap_script_with_threads

    src = tmp_path / "sample.p3dat"
    src.write_bytes(b"model new\nball create radius 1\n")
    run_dir = tmp_path / "run"
    wrapped = _wrap_script_with_threads(src, run_dir, 6, job_idx=0)
    raw = wrapped.read_bytes()
    assert b"\r\n" in raw
    assert b"\n" not in raw.replace(b"\r\n", b"")
    lines = raw.decode("utf-8").splitlines()
    assert lines[0].startswith(";") and lines[1].startswith(";"), f"Missing #48 2-line padding: {lines[:3]}"


def test_g8_dual_host_lock_blocks_same_host_cross_scope(tmp_path: Path) -> None:
    from itasca_personal.code.dual_host_lock import (
        DualHostLockConflict,
        acquire_owner_lock,
        assert_host_lock_available,
    )

    lf = tmp_path / "active_owner.lock"
    acquire_owner_lock(host="simulation", scope="V02_imbibition", lock_path=lf)
    # Same host + same scope allowed
    assert_host_lock_available(host="simulation", scope="V02_imbibition", lock_path=lf)
    # Same host + different concrete scope must conflict
    with pytest.raises(DualHostLockConflict):
        assert_host_lock_available(host="simulation", scope="V03_bts", lock_path=lf)


def test_g11_rea151_linter_blocks_wall_delete_and_bare_range_z() -> None:
    from itasca_personal.code.rea151_linter import find_rea151_violations
    from itasca_personal.code.rule_catalog import RULE_CATALOG

    assert len(RULE_CATALOG) >= 53
    v1 = find_rea151_violations("; c1\r\n; c2\r\nwall delete range position-z 0 1\r\n", filename="a.p3dat")
    assert any(v["rule"] == "PFC9_WALL_DELETE_NO_WALLS" and v["severity"] == "CRITICAL" for v in v1)
    v1_ok = find_rea151_violations("; c1\r\n; c2\r\nwall delete walls range position-z 0 1\r\n", filename="a.p3dat")
    assert not any(v["rule"] == "PFC9_WALL_DELETE_NO_WALLS" for v in v1_ok)

    v2 = find_rea151_violations("; c1\r\n; c2\r\nball group 'top' range z 0.05 0.1\r\n", filename="a.p3dat")
    assert any(v["rule"] == "PFC9_RANGE_BARE_AXIS" and v["severity"] == "CRITICAL" for v in v2)
    v2_ok = find_rea151_violations("; c1\r\n; c2\r\nball group 'top' range position-z 0.05 0.1\r\n", filename="a.p3dat")
    assert not any(v["rule"] == "PFC9_RANGE_BARE_AXIS" for v in v2_ok)


def test_g5_visual_closeout_rejects_1x1_and_solid_black_png_and_chinese_stress(tmp_path: Path) -> None:
    from itasca_personal.closeout.assertions import closeout_own_case
    from itasca_personal.gui.gui_plot import build_mode_b_commands
    from itasca_personal.plot.contracts import PlotRequest
    from itasca_personal.plot.slot_validator import validate_plot_request

    # Chinese stress entity must trigger ISRM check
    verdict = validate_plot_request(PlotRequest(slot_kind="C", entities=["轴向应力"], isrm_sign="tension_positive"))
    assert verdict["ok"] is False

    # Mode B Chinese titles must be size 14 Microsoft YaHei (not size 8 Arial)
    cmds = "\n".join(build_mode_b_commands(stress_tab="t1", crack_total_tab="t2"))
    assert "size 8 family 'Arial'" not in cmds
    assert "size 14 family 'Microsoft YaHei'" in cmds

    # 1x1 black PNG must be rejected by closeout_own_case even with forged review
    cdir = tmp_path / "FAKE_CASE"
    (cdir / "outputs" / "plots").mkdir(parents=True)
    (cdir / "evidence").mkdir(parents=True)
    png_b = _make_solid_png(1, 1, (0, 0, 0))
    (cdir / "outputs" / "plots" / "fake.png").write_bytes(png_b)
    (cdir / "outputs" / "plots" / "fake.p3prj").write_text("x", encoding="utf-8")
    (cdir / "outputs" / "results_summary.json").write_text(json.dumps({"case_id": "F"}), encoding="utf-8")
    (cdir / "evidence" / "autoloop-closeout.json").write_text(json.dumps({"case_id": "F", "status": "PASS"}), encoding="utf-8")
    sha = hashlib.sha256(png_b).hexdigest()
    (cdir / "evidence" / "render-review.json").write_text(
        json.dumps({"user_figures": {"fake.png": {"status": "approved", "sha256": sha}}}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="resolution|dimension|monochrome|blank|sanity"):
        closeout_own_case(cdir, require_render_review=True)

    # 800x600 solid-purple PNG must ALSO be rejected as blank/monochrome
    purple_b = _make_solid_png(800, 600, (128, 0, 128))
    (cdir / "outputs" / "plots" / "fake.png").write_bytes(purple_b)
    sha2 = hashlib.sha256(purple_b).hexdigest()
    (cdir / "evidence" / "render-review.json").write_text(
        json.dumps({"user_figures": {"fake.png": {"status": "approved", "sha256": sha2}}}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="monochrome|blank|sanity"):
        closeout_own_case(cdir, require_render_review=True)


def test_g7_fts5_surfaces_sqlite_error_and_preserves_domain_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    from itasca_personal.knowledge import fts_store, search as ksearch

    assert "c++" in fts_store._sanitize_fts_query("c++").lower()
    assert "ball" in fts_store._sanitize_fts_query("ball create").lower()

    def _boom(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(ksearch, "search_fts", _boom)
    out = ksearch.search("linearpbond", limit=3)
    summary = out.get("summary") or {}
    assert summary.get("fts5_warning"), f"Expected visible fts5_warning on SQLite failure: {summary}"
    assert "fts5" in str(summary.get("fallback_reason") or out.get("fallback_reason") or "").lower()


def test_g4_preflight_surfaces_undeclared_bricks_and_templates_are_clean(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from itasca_personal.bricks.gate import ParityBrickGateError, audit_undeclared_production_script
    from itasca_personal.code.rea151_linter import find_rea151_violations

    case_dir = tmp_path / "own-library" / "cases" / "V99_Test"
    case_dir.mkdir(parents=True)
    child = case_dir / "child_solve.p3dat"
    shell = case_dir / "run_shell.p3dat"
    child.write_bytes(b"; c1\r\n; c2\r\nmodel solve cycles 1000\r\n")
    shell.write_bytes(b"; c1\r\n; c2\r\nprogram call 'child_solve.p3dat'\r\n")

    monkeypatch.setenv("ITASCA_REQUIRE_BRICKS_DECLARATION", "1")
    with pytest.raises(ParityBrickGateError):
        audit_undeclared_production_script(shell.read_text("utf-8"), path=shell)

    tpl_dir = Path(r"D:\CodexSidecars\itasca-mcp\own-library\templates")
    if tpl_dir.is_dir():
        for tf in sorted(tpl_dir.glob("template_pfc9_*.p3dat")):
            raw = tf.read_bytes()
            assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b""), f"{tf.name} not CRLF"
            viols = find_rea151_violations(raw.decode("utf-8"), filename=tf.name)
            assert viols == [], f"{tf.name} has lint violations: {viols}"
