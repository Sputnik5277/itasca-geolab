"""Regression tests for Block 5 (itasca_personal.history)."""
from __future__ import annotations

from pathlib import Path

from itasca_personal import errors as err_mod
from itasca_personal import index as index_shim
from itasca_personal import patterns as pat_mod
from itasca_personal.history import SUBSTORES, HistoryFacade, HistoryRecord, HistorySearch


def test_live_five_substores_inventory() -> None:
    assert len(SUBSTORES) == 5
    fac = HistoryFacade()
    inv = fac.inventory()
    assert set(inv.counts.keys()) == set(SUBSTORES)
    # Real records on simulation should be present and non-zero
    if Path(r"D:\CodexSidecars\itasca-mcp\local-overlay\knowledge\records").is_dir():
        assert inv.counts["errors"] >= 30
        assert inv.counts["patterns"] >= 100
        assert inv.counts["experiences"] >= 100
        assert inv.counts["code_history"] >= 60
        assert inv.counts["evolution_runs"] >= 60


def test_history_facade_writes_skip_giant_json_and_populate_fts5(tmp_path: Path, monkeypatch) -> None:
    big_idx = tmp_path / "unified_search_index.json"
    big_idx.write_bytes(b"{}" + b" " * 51_000_000)
    monkeypatch.setattr(index_shim, "INDEX_PATH", big_idx)
    monkeypatch.setattr(index_shim, "BASE_DIR", tmp_path)
    monkeypatch.setattr(index_shim, "RECORDS_DIR", tmp_path / "records")
    monkeypatch.setattr(index_shim, "EXPERIENCE_LOG_PATH", tmp_path / "records" / "experience_log.jsonl")
    monkeypatch.setattr(err_mod, "ERRORS_DIR", tmp_path / "records" / "errors")
    monkeypatch.setattr(err_mod, "ERROR_LOG_PATH", tmp_path / "records" / "errors" / "error_log.jsonl")
    monkeypatch.setattr(pat_mod, "PATTERNS_DIR", tmp_path / "records" / "patterns")
    monkeypatch.setattr(pat_mod, "PATTERN_LOG_PATH", tmp_path / "records" / "patterns" / "pattern_log.jsonl")

    fac = HistoryFacade(records_dir=tmp_path / "records")
    r_err = fac.write_record(
        HistoryRecord(
            substore="errors",
            title="FLAC3D large-strain omission",
            content="Missing model large-strain off in 9.00.184",
            software="flac3d",
            version="9.0",
            evidence_status="runtime_evidence",
        )
    )
    r_pat = fac.write_record(
        HistoryRecord(
            substore="patterns",
            title="Pit drainage 9.0 template",
            content="Verified excavation template",
            software="flac3d",
            version="9.0",
            evidence_status="runtime_evidence",
            extra={"sim_type": "seepage", "code": "model large-strain off"},
        )
    )
    assert Path(r_err["record_path"]).is_file()
    assert Path(r_pat.get("path") or r_pat.get("pattern_path")).is_file()
    assert (tmp_path / "knowledge_fts_v2.sqlite3").is_file()
    assert not (tmp_path / "backups").exists()
    sr = fac.search_records(HistorySearch(query="large-strain", substores=("errors", "patterns")))
    assert "errors" in sr["results"] and "patterns" in sr["results"]
