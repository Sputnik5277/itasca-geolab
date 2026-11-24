"""Regression tests for Block 6 (itasca_personal.closeout & server feature map)."""
from __future__ import annotations

import json
from pathlib import Path

from itasca_personal import case_closeout, errors as err_mod, incident as inc_mod, index as index_shim, patterns as pat_mod, server
from itasca_personal.closeout import CloseoutBundle, CloseoutInput, run_closeout_bundle


def test_server_exposes_six_module_feature_map() -> None:
    assert "Six-Module Architecture (lu/main):" in server.mcp.instructions
    for b in ("knowledge", "code", "plot", "monitor", "history", "closeout"):
        assert f"itasca_geolab.{b}" in server.mcp.instructions


def test_closeout_bundle_pass_and_fail_bidirectional_writeback(tmp_path: Path, monkeypatch) -> None:
    big_idx = tmp_path / "unified_search_index.json"
    big_idx.write_bytes(b"{}" + b" " * 51_000_000)
    monkeypatch.setattr(index_shim, "INDEX_PATH", big_idx)
    monkeypatch.setattr(index_shim, "BASE_DIR", tmp_path)
    monkeypatch.setattr(index_shim, "RECORDS_DIR", tmp_path / "records")
    monkeypatch.setattr(err_mod, "ERRORS_DIR", tmp_path / "records" / "errors")
    monkeypatch.setattr(err_mod, "ERROR_LOG_PATH", tmp_path / "records" / "errors" / "error_log.jsonl")
    monkeypatch.setattr(pat_mod, "PATTERNS_DIR", tmp_path / "records" / "patterns")
    monkeypatch.setattr(pat_mod, "PATTERN_LOG_PATH", tmp_path / "records" / "patterns" / "pattern_log.jsonl")
    monkeypatch.setattr(inc_mod, "LEDGER_PATH", tmp_path / "evolution_ledger.jsonl")

    # 1. PASS case_dir -> writes verified pattern
    cdir = tmp_path / "own_ok"
    (cdir / "outputs" / "plots").mkdir(parents=True)
    (cdir / "evidence").mkdir(parents=True)
    (cdir / "outputs" / "results_summary.json").write_text(json.dumps({"ok": True}), encoding="utf-8")
    import struct, zlib
    def _mk_valid_png(w: int = 800, h: int = 600) -> bytes:
        def _c(t: bytes, d: bytes) -> bytes:
            x = t + d
            return struct.pack(">I", len(d)) + x + struct.pack(">I", zlib.crc32(x) & 0xFFFFFFFF)
        ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
        row_a = b"\x00" + b"\x20\x40\x60" * w
        row_b = b"\x00" + b"\xd0\x80\x30" * w
        idat = zlib.compress((row_a + row_b) * (h // 2))
        return b"\x89PNG\r\n\x1a\n" + _c(b"IHDR", ihdr) + _c(b"IDAT", idat) + _c(b"IEND", b"")
    (cdir / "outputs" / "plots" / "fig1.png").write_bytes(_mk_valid_png())
    (cdir / "outputs" / "plots" / "fig1.p3prj").write_text("prj", encoding="utf-8")
    (cdir / "evidence" / "autoloop-closeout.json").write_text("{}", encoding="utf-8")

    b_pass = run_closeout_bundle(CloseoutInput(case_dir=str(cdir), product="flac3d", version="9.0"))
    assert isinstance(b_pass, CloseoutBundle)
    assert b_pass.verdict == "PASS"
    assert b_pass.writeback_receipts[0].status == "PASS_PATTERN"
    assert Path(b_pass.writeback_receipts[0].record_path).is_file()

    # 2. FAIL case_dir (missing outputs) -> writes error record
    bad_dir = tmp_path / "own_fail"
    bad_dir.mkdir()
    b_fail = run_closeout_bundle(CloseoutInput(case_dir=str(bad_dir), product="flac3d", version="9.0"))
    assert b_fail.verdict == "FAIL"
    assert any(r.status == "FAIL_ERROR" for r in b_fail.writeback_receipts)
    assert hasattr(case_closeout, "register")


def test_server_instructions_embed_sim_verifier_and_16t_protocol() -> None:
    """Block 6 / MCP entrypoint must retain Layer-1 sim-verifier & 16-thread rules."""
    import itasca_personal.server as srv

    instr = srv.mcp.instructions or ""
    for token in (
        "sim-verifier",
        "conversationId",
        "sim_verifier_gate.py",
        "program threads 16",
        "itasca-mcp-ops",
    ):
        assert token in instr, f"Missing Layer-1 protocol token in mcp.instructions: {token}"
