"""Wave 1 /reframe + /cross-verify permanent regression invariants (B1, B4, B5)."""
from __future__ import annotations

from pathlib import Path

from itasca_personal import server as personal_server
from itasca_personal.code import pfc_script_hygiene as hygiene
from itasca_personal.code import preflight_gate
from itasca_personal.code.rea151_linter import find_rea151_violations
from itasca_personal.code.rule_catalog import RULE_CATALOG, export_rule_catalog


def test_b1_crlf_preserved_when_reading_p3dat(tmp_path: Path) -> None:
    """Valid CRLF .p3dat with program call must NOT trigger false-positive #48 LF_SWALLOW."""
    crlf_p3 = tmp_path / "valid_crlf.p3dat"
    crlf_p3.write_bytes(b"program threads 8\r\nmodel new\r\nprogram call 'sub.p3fis'\r\nmodel cycle 1\r\n")

    # Preserving reader must keep CRLF intact
    raw_txt = hygiene.read_script_preserve_newlines(crlf_p3)
    assert "\r\n" in raw_txt
    viols = find_rea151_violations(raw_txt, filename=crlf_p3.name)
    assert not any(v["rule"] == "PFC9_PROGRAM_CALL_LF_SWALLOW" for v in viols), viols

    # Unix LF-only file MUST be detected by #48 when read verbatim
    lf_p3 = tmp_path / "broken_lf.p3dat"
    lf_p3.write_bytes(b"program threads 8\nmodel new\nprogram call 'sub.p3fis'\nmodel cycle 1\n")
    lf_txt = hygiene.read_script_preserve_newlines(lf_p3)
    lf_viols = find_rea151_violations(lf_txt, filename=lf_p3.name)
    assert any(v["rule"] == "PFC9_PROGRAM_CALL_LF_SWALLOW" for v in lf_viols), lf_viols


def test_b1_mutating_admission_normalizes_lf_p3dat_on_disk(tmp_path: Path) -> None:
    """ensure_p3dat_crlf_file auto-normalizes LF-only program-call .p3dat to CRLF + 2 comment padding lines."""
    lf_p3 = tmp_path / "auto_fix_lf.p3dat"
    lf_p3.write_bytes(b"program threads 8\nmodel new\nprogram call 'sub.p3fis'\nmodel cycle 1\n")

    normalized_txt = hygiene.ensure_p3dat_crlf_file(lf_p3)
    on_disk = lf_p3.read_bytes()
    assert b"\r\n" in on_disk
    assert b"[hygiene] CRLF padding line 1" in on_disk
    assert b"[hygiene] CRLF padding line 2" in on_disk
    viols = find_rea151_violations(normalized_txt, filename=lf_p3.name)
    assert not any(v["rule"] == "PFC9_PROGRAM_CALL_LF_SWALLOW" for v in viols), viols


def test_b1_preflight_gate_uses_newline_preserving_read() -> None:
    """preflight_gate.py must preserve CRLF when reading entry_script from disk."""
    src = Path(preflight_gate.__file__).read_text(encoding="utf-8")
    assert "read_script_preserve_newlines" in src or 'newline=""' in src


def test_b4_server_instructions_free_of_stale_contradictions() -> None:
    """server.py mcp.instructions must stay aligned with lu/main >= e0bf7505 (51 rules, FTS5 v2, console_batch)."""
    instr = personal_server.mcp.instructions or ""
    for stale in (
        "1.22GB BM25",
        "48 条静态门禁",
        "read-only `sim-verifier`",
        "27-rule `inspect_simulation_script.py`",
        "scripts/run_pfc9_console_batch.py",
    ):
        assert stale not in instr, f"Stale contradictory instruction still present: {stale}"
    for required in (
        "104k SQLite FTS5 v2",
        "57 条静态门禁",
        "57-rule `rea151_linter.py`",
        "itasca_console_batch",
    ):
        assert required in instr, f"Missing aligned instruction token: {required}"


def test_b5_rule_catalog_full_51_dual_end_mac_aliases() -> None:
    """All 51 rules in code/rule_catalog.py must map to a non-empty Mac alias (51/51 parity)."""
    exported = export_rule_catalog()
    assert exported["rule_count"] == 57
    missing_aliases = [r["rule"] for r in RULE_CATALOG if not r.get("mac_alias")]
    assert missing_aliases == [], f"Rules missing mac_alias in rule_catalog.py: {missing_aliases}"
