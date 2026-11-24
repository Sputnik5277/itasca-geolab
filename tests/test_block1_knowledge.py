"""Regression tests for Block 1 (itasca_personal.knowledge)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from itasca_personal import doc_resource, index as index_shim
from itasca_personal.knowledge import (
    KnowledgeQuery,
    KnowledgeResult,
    doc900_overlay,
    fts_store,
    indexer,
    search_knowledge,
)


def test_indexer_default_backup_keep_is_three() -> None:
    assert indexer.BACKUP_KEEP == 3
    assert index_shim.BACKUP_KEEP == 3


def test_fts_store_incremental_upsert_and_search(tmp_path: Path) -> None:
    db = tmp_path / "knowledge_fts_v2.sqlite3"
    fts_store.upsert_entry(
        {
            "id": "exp:1",
            "title": "FLAC3D Biot coupling large-strain off",
            "software": "flac3d",
            "version": "9.0",
            "collection": "experience-records",
            "kind": "note",
            "evidence_status": "runtime_evidence",
            "path": "notes/biot.md",
            "search_text": "FLAC3D 9.0 model large-strain off biot pore-pressure",
        },
        db_path=db,
    )
    st = fts_store.stats(db_path=db)
    assert st["exists"] is True and st["count"] == 1
    hits = fts_store.search_fts("biot large-strain", software="flac3d", db_path=db)
    assert len(hits) == 1
    assert hits[0]["id"] == "exp:1"


def test_doc900_overlay_six_domains_and_exclusions(tmp_path: Path) -> None:
    fake_roots = {}
    for dom in ("wad_wallzone", "pfc_thermal", "flac3d_doc", "common_dfn", "udec700_doc"):
        d = tmp_path / dom
        d.mkdir()
        (d / f"{dom}_sample.html").write_text(f"<html><body><h1>{dom}</h1><p>coupled freeze thaw fracture</p></body></html>", encoding="utf-8")
        fake_roots[dom] = d
    hfile = tmp_path / "state.h"
    hfile.write_text("virtual bool isThermalInUse() const = 0;", encoding="utf-8")
    fake_roots["sdk_state_h"] = hfile
    ex_m = tmp_path / "massflow"
    ex_m.mkdir()
    (ex_m / "mf.html").write_text("massflow freeze", encoding="utf-8")
    fake_roots["massflow"] = ex_m

    disc = doc900_overlay.discover_overlay_domains(fake_roots)
    assert set(disc.keys()) == {"wad_wallzone", "pfc_thermal", "flac3d_doc", "common_dfn", "udec700_doc", "sdk_state_h"}
    assert "massflow" not in disc

    hits = doc900_overlay.search_overlay("freeze isThermalInUse", roots=fake_roots)
    assert any(h["domain"] == "sdk_state_h" for h in hits)
    assert all(h["domain"] not in doc900_overlay.EXCLUDED_DOMAINS for h in hits)
    with pytest.raises(ValueError, match="excluded"):
        doc900_overlay.search_overlay("freeze", domain="massflow", roots=fake_roots)


def test_record_experience_skips_giant_json_rewrite(tmp_path: Path, monkeypatch) -> None:
    big_idx = tmp_path / "unified_search_index.json"
    big_idx.write_bytes(b"{}" + b" " * 51_000_000)
    monkeypatch.setattr(index_shim, "INDEX_PATH", big_idx)
    monkeypatch.setattr(index_shim, "BASE_DIR", tmp_path)
    monkeypatch.setattr(index_shim, "RECORDS_DIR", tmp_path / "records")
    monkeypatch.setattr(index_shim, "EXPERIENCE_LOG_PATH", tmp_path / "records" / "exp.jsonl")

    res = index_shim.record_experience(
        title="Skip 1GB rewrite test",
        content="Verified FTS5 + delta index write without rewriting 50MB+ monolith",
        software="flac3d",
        version="9.0",
        evidence_status="runtime_evidence",
    )
    assert Path(res["record_path"]).is_file()
    assert (tmp_path / "knowledge_fts_v2.sqlite3").is_file()
    assert (tmp_path / "records_delta_index.json").is_file()
    assert not (tmp_path / "backups").exists()


def test_search_knowledge_contract_and_shims(tmp_path: Path, monkeypatch) -> None:
    idx = tmp_path / "unified_search_index.json"
    idx.write_text(json.dumps({"entries": []}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(index_shim, "INDEX_PATH", idx)
    monkeypatch.setattr(index_shim, "BASE_DIR", tmp_path)
    res = search_knowledge(KnowledgeQuery(query="nonexistent_xyz", include_overlay_900=False))
    assert isinstance(res, KnowledgeResult)
    assert hasattr(doc_resource, "read_document")
