"""Pack 5 FTS5 v2 regression suite: SQL pushdown filters, CJK upsert, split-brain & retirement guards."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from itasca_personal import index as index_shim
from itasca_personal.knowledge import fts_store, search as search_mod
from itasca_personal.knowledge.contracts import KnowledgeQuery


def test_cjk_unspaced_upsert_is_searchable(tmp_path: Path) -> None:
    """Bug 3: runtime upsert_entry must apply CJK bigram tokenization matching search_fts."""
    db = tmp_path / "knowledge_fts_v2.sqlite3"
    fts_store.upsert_entry(
        {
            "id": "CJK-1",
            "title": "含水弱化煤岩单轴压缩试验",
            "software": "pfc3d",
            "version": "9.0",
            "kind": "experience",
            "evidence_status": "runtime_evidence",
            "path": "C:/cjk1.md",
            "search_text": "含水弱化煤岩单轴压缩强度衰减规律与巴西劈裂标定",
        },
        db_path=db,
    )
    hits_a = fts_store.search_fts("含水弱化", db_path=db, limit=5)
    hits_b = fts_store.search_fts("单轴压缩", db_path=db, limit=5)
    assert any(h["id"] == "CJK-1" for h in hits_a), f"Missed CJK query 含水弱化: {hits_a}"
    assert any(h["id"] == "CJK-1" for h in hits_b), f"Missed CJK query 单轴压缩: {hits_b}"


def test_sql_pushdown_filters_version_family_confidence_probe_udec(tmp_path: Path) -> None:
    """Bug 2: SQL pushdown must filter version/family/confidence/probe/udec BEFORE LIMIT."""
    db = tmp_path / "knowledge_fts_v2.sqlite3"
    rows = []
    # 60 UDEC rows that match query "triaxial" so post-LIMIT Python filtering would starve PFC3D hits
    for i in range(60):
        rows.append({
            "id": f"UDEC-{i}",
            "title": f"triaxial joint block {i}",
            "software": "UDEC" if i % 2 == 0 else "udec",
            "version": "7.0",
            "kind": "command",
            "evidence_status": "verified",
            "version_confidence": "high",
            "path": f"C:/udec_{i}.dat",
            "search_text": "triaxial compression joint shear normal stiffness",
        })
    rows.extend([
        {
            "id": "PFC-900-PATCH",
            "title": "triaxial servo calibration",
            "software": "pfc3d",
            "version": "9.00.184",
            "kind": "pattern",
            "evidence_status": "verified",
            "version_confidence": "high",
            "path": "C:/pfc9.p3dat",
            "search_text": "triaxial compression servo calibration",
        },
        {
            "id": "PFC-700",
            "title": "triaxial legacy 7.0",
            "software": "pfc3d",
            "version": "7.00.156",
            "kind": "pattern",
            "evidence_status": "verified",
            "version_confidence": "medium",
            "path": "C:/pfc7.p3dat",
            "search_text": "triaxial compression legacy",
        },
        {
            "id": "PFC-UNK",
            "title": "triaxial unknown version",
            "software": "pfc3d",
            "version": "",
            "kind": "pattern",
            "evidence_status": "verified",
            "version_confidence": "low",
            "path": "C:/pfc_unk.p3dat",
            "search_text": "triaxial compression note",
        },
        {
            "id": "PFC-PROBE",
            "title": "tool probe triaxial",
            "software": "pfc3d",
            "version": "9.0",
            "kind": "pattern",
            "collection": "probe",
            "record_role": "tool_probe",
            "evidence_status": "verified",
            "version_confidence": "high",
            "path": "C:/records/patterns/tool_probe_triaxial.md",
            "search_text": "triaxial tool probe verification",
            "tags": ["probe", "tool_probe"],
        },
    ])
    fts_store.bulk_upsert(rows, db_path=db)

    # 1. exclude_udec + product_version=9.0 matches 9.00.184 and excludes UDEC/7.0/unknown/probe
    h_v9 = fts_store.search_fts(
        "triaxial",
        product_version="9.0",
        exclude_udec=True,
        exclude_probes=True,
        include_unknown_version=False,
        limit=10,
        db_path=db,
    )
    assert [h["id"] for h in h_v9] == ["PFC-900-PATCH"], h_v9

    # 2. version_family alias 6_7 matches 7.00.156
    h_fam = fts_store.search_fts(
        "triaxial",
        version_family="6_7",
        exclude_udec=True,
        include_unknown_version=False,
        limit=10,
        db_path=db,
    )
    assert [h["id"] for h in h_fam] == ["PFC-700"], h_fam

    # 3. min_version_confidence=high excludes medium/low
    h_conf = fts_store.search_fts(
        "triaxial",
        exclude_udec=True,
        exclude_probes=True,
        min_version_confidence="high",
        limit=10,
        db_path=db,
    )
    assert [h["id"] for h in h_conf] == ["PFC-900-PATCH"], h_conf

    # 4. Bug 5: blank version never forged as "9.0"
    h_unk = fts_store.search_fts("triaxial unknown", exclude_udec=True, limit=10, db_path=db)
    unk_hit = next(h for h in h_unk if h["id"] == "PFC-UNK")
    assert unk_hit["version"] == "unknown", unk_hit


def test_indexer_writes_v2_no_split_brain_and_no_json_resurrection(tmp_path: Path, monkeypatch) -> None:
    """Bug 1 & Bug 6: indexer writes to DEFAULT_FTS_DB_PATH.name (v2) and does not resurrect retired JSON."""
    idx_path = tmp_path / "unified_search_index.json"  # intentionally absent (retired)
    v2_db = tmp_path / fts_store.DEFAULT_FTS_DB_PATH.name
    fts_store.ensure_schema(v2_db)

    monkeypatch.setattr(index_shim, "INDEX_PATH", idx_path)
    monkeypatch.setattr(index_shim, "BASE_DIR", tmp_path)
    monkeypatch.setattr(index_shim, "RECORDS_DIR", tmp_path / "records")
    monkeypatch.setattr(index_shim, "EXPERIENCE_LOG_PATH", tmp_path / "records" / "exp.jsonl")
    monkeypatch.setattr(fts_store, "DEFAULT_FTS_DB_PATH", v2_db)
    monkeypatch.setattr(search_mod, "INDEX_PATH", idx_path)

    res = index_shim.record_experience(
        title="含水软化经验写入测试",
        content="验证单库写入与退休JSON防复活",
        software="pfc3d",
        version="9.0",
        evidence_status="runtime_evidence",
    )
    assert v2_db.is_file()
    assert not (tmp_path / "knowledge_fts.sqlite3").exists(), "Must not split-brain write legacy v1 DB"
    assert not idx_path.exists(), "Must not resurrect retired unified_search_index.json"
    got = fts_store.get_entry_by_id(res["entry_id"], db_path=v2_db)
    assert got is not None and got["title"] == "含水软化经验写入测试"

    # Zero-hit search & missing find_entry must NOT crash or load absent JSON
    s_empty = search_mod.search("nonexistent_token_zz999", product_version="9.0")
    assert s_empty["backend"] == "sqlite_fts5_unified"
    assert s_empty["entries"] == []
    assert search_mod.find_entry("missing-id-999") is None


def test_search_knowledge_never_leaks_filtered_udec_or_wrong_version(tmp_path: Path, monkeypatch) -> None:
    """Bug 4: search_knowledge must not bypass include_udec/product_version/evidence_status via raw search_fts."""
    idx_path = tmp_path / "unified_search_index.json"
    v2_db = tmp_path / "knowledge_fts_v2.sqlite3"
    fts_store.bulk_upsert([
        {
            "id": "OK-9",
            "title": "brazilian split tensile verified",
            "software": "pfc3d",
            "version": "9.0",
            "kind": "pattern",
            "evidence_status": "verified",
            "version_confidence": "high",
            "path": "C:/ok9.p3dat",
            "search_text": "brazilian split tensile verified pfc3d",
        },
        {
            "id": "LEAK-UDEC",
            "title": "brazilian split udec",
            "software": "udec",
            "version": "7.0",
            "kind": "pattern",
            "evidence_status": "unverified",
            "version_confidence": "low",
            "path": "C:/leak_udec.dat",
            "search_text": "brazilian split tensile udec",
        },
        {
            "id": "LEAK-V5",
            "title": "brazilian split legacy 5.0",
            "software": "pfc3d",
            "version": "5.0",
            "kind": "pattern",
            "evidence_status": "verified",
            "version_confidence": "high",
            "path": "C:/leak_v5.dat",
            "search_text": "brazilian split tensile legacy",
        },
    ], db_path=v2_db)
    monkeypatch.setattr(index_shim, "INDEX_PATH", idx_path)
    monkeypatch.setattr(search_mod, "INDEX_PATH", idx_path)
    monkeypatch.setattr(fts_store, "DEFAULT_FTS_DB_PATH", v2_db)

    kr = search_mod.search_knowledge(
        KnowledgeQuery(
            query="brazilian split",
            software="pfc3d",
            product_version="9.0",
            evidence_status="verified",
            include_udec=False,
            include_overlay_900=False,
            limit=10,
        )
    )
    ids = [h.id for h in kr.hits]
    assert ids == ["OK-9"], f"Leaked filtered hits: {ids}"


def test_backfill_legacy_schema_adds_and_populates_filter_columns(tmp_path: Path) -> None:
    """In-place schema migration adds version_norm/version_family/version_confidence/is_probe safely."""
    db = tmp_path / "legacy_v2.sqlite3"
    con = sqlite3.connect(str(db), timeout=15.0)
    con.execute("PRAGMA busy_timeout=5000;")
    con.execute(
        """
        CREATE TABLE entries_meta (
            id TEXT PRIMARY KEY, title TEXT, software TEXT, version TEXT,
            collection TEXT, kind TEXT, evidence_status TEXT, path TEXT,
            updated_at TEXT, payload_json TEXT
        )
        """
    )
    con.execute(
        "CREATE VIRTUAL TABLE entries_fts USING fts5(id UNINDEXED, title, software, version, collection, kind, path, search_text)"
    )
    pj = json.dumps({"id": "L1", "version": "9.00.184", "version_confidence": "high", "title": "legacy row"})
    con.execute(
        "INSERT INTO entries_meta VALUES ('L1','legacy row','pfc3d','9.00.184','manual','cmd','verified','C:/l1.md','',?)",
        (pj,),
    )
    con.execute("INSERT INTO entries_fts VALUES ('L1','legacy row','pfc3d','9.00.184','manual','cmd','C:/l1.md','legacy row')")
    con.commit()
    con.close()

    stats_res = fts_store.backfill_filter_columns(db_path=db)
    assert stats_res["updated"] >= 1
    hits = fts_store.search_fts("legacy row", product_version="9.0", version_family="unified_9", min_version_confidence="high", db_path=db)
    assert [h["id"] for h in hits] == ["L1"]


def test_code_history_mark_best_does_not_resurrect_retired_json(tmp_path: Path, monkeypatch) -> None:
    """Tail 1 guard: code_history._refresh_best_entry must not resurrect retired unified_search_index.json."""
    from itasca_personal import code_history as ch_mod

    retired_idx = tmp_path / "unified_search_index.json"  # intentionally absent
    monkeypatch.setattr(index_shim, "INDEX_PATH", retired_idx)
    monkeypatch.setattr(index_shim, "BASE_DIR", tmp_path)
    called = []
    monkeypatch.setattr(index_shim, "load_index", lambda: (called.append(1), {"entries": []})[1])
    ch_mod._refresh_best_entry(tmp_path, "code_history:pfc3d:demo", "v001.py")
    assert called == [], "code_history._refresh_best_entry must skip load_index when JSON is retired"
    assert not retired_idx.exists()
