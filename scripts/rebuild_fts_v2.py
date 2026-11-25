#!/usr/bin/env python3
"""Safe cold-backup + isolated rebuild + atomic swap for knowledge_fts_v2.sqlite3.

Fixes:
  1. Re-indexes all existing 104,676 rows using ordered deduplicated CJK 2-grams (fixes 696-doc high-codepoint blindness)
  2. Ingests upstream-clean 1,805 structured official JSON docs (collection='upstream-official-9')
  3. Ingests 3 exclusive PFC support plot-item JSONs + 3,029 local FISH manual HTMLs
  4. Ingests missing installed local 9.00.184 product HTMLs (pfc/flac3d/3dec/massflow/mpm/wad) & UDEC 7.00 HTMLs
  5. Ingests config/verified_900_delta.json if present
  6. Runs mechanical recall gates before atomic os.replace()
"""
from __future__ import annotations

import hashlib
import html as html_lib
import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from itasca_geolab.bricks.engine import _cjk_bigram_tokens
from itasca_geolab.knowledge.fts_store import DEFAULT_FTS_DB_PATH, _entry_filter_fields

BACKUP_DIR = Path(r"D:\CodexSidecars\itasca-mcp\trash\backup-20261125-fts5")
UPSTREAM_RES = Path(r"D:\CodexSidecars\itasca-mcp\upstream-clean\src\itasca_mcp\knowledge\resources")
CORPUS_RES = REPO_ROOT / "src" / "itasca_geolab" / "corpus" / "resources"
DOC900_ROOT = Path(r"D:\Program Files\Itasca\ItascaSoftware900\exe64\doc")
UDEC700_DOC = Path(r"D:\Program Files\Itasca\UDEC700\exe64\doc")
DELTA_JSON = REPO_ROOT / "config" / "verified_900_delta.json"

_SCRIPT_STYLE_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.I | re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_H1_RE = re.compile(r"<h1[^>]*>(.*?)</h1>", re.I | re.S)
_WS_RE = re.compile(r"\s+")


def strip_html(raw: str) -> tuple[str, str]:
    tm = _H1_RE.search(raw) or _TITLE_RE.search(raw)
    title = _WS_RE.sub(" ", html_lib.unescape(_TAG_RE.sub(" ", tm.group(1)))).strip() if tm else ""
    body = _SCRIPT_STYLE_RE.sub(" ", raw)
    body = html_lib.unescape(_TAG_RE.sub(" ", body))
    body = _WS_RE.sub(" ", body).strip()
    return title[:180], body


def create_empty_db(db_path: Path) -> sqlite3.Connection:
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.execute("PRAGMA page_size=4096;")
    conn.execute("PRAGMA journal_mode=OFF;")
    conn.execute("PRAGMA synchronous=OFF;")
    conn.execute("PRAGMA temp_store=MEMORY;")
    conn.execute("PRAGMA cache_size=-131072;")
    conn.execute(
        "CREATE TABLE entries_meta ("
        "id TEXT PRIMARY KEY, title TEXT, software TEXT, version TEXT, "
        "collection TEXT, kind TEXT, evidence_status TEXT, path TEXT, "
        "updated_at TEXT, payload_json TEXT, version_norm TEXT, "
        "version_family TEXT, version_confidence TEXT, is_probe INTEGER)"
    )
    conn.execute(
        "CREATE VIRTUAL TABLE entries_fts USING fts5("
        "id UNINDEXED, title, software, version, collection, kind, path, search_text, "
        "tokenize='unicode61')"
    )
    return conn


def insert_batch(conn: sqlite3.Connection, meta_rows: list[tuple], fts_rows: list[tuple]) -> None:
    if not meta_rows:
        return
    conn.executemany(
        "INSERT OR REPLACE INTO entries_meta "
        "(id, title, software, version, collection, kind, evidence_status, path, updated_at, payload_json, "
        "version_norm, version_family, version_confidence, is_probe) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        meta_rows,
    )
    conn.executemany(
        "INSERT INTO entries_fts (id, title, software, version, collection, kind, path, search_text) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        fts_rows,
    )
    meta_rows.clear()
    fts_rows.clear()


def make_rows(entry: dict[str, Any], now_s: str) -> tuple[tuple, tuple]:
    eid = str(entry["id"])
    title = str(entry.get("title") or "")[:240]
    sw = str(entry.get("software") or "unknown")
    ver = str(entry.get("version") or "unknown")
    coll = str(entry.get("collection") or "unknown")
    kind = str(entry.get("kind") or "")
    ev = str(entry.get("evidence_status") or "unknown")
    pth = str(entry.get("path") or "")
    raw_st = str(entry.get("search_text") or title)
    v_norm, v_fam, v_conf, is_prb = _entry_filter_fields({**entry, "version": ver})
    payload_str = entry.get("_payload_json_raw")
    if payload_str is None:
        payload_str = json.dumps({k: v for k, v in entry.items() if k not in ("search_text", "_payload_json_raw")}, ensure_ascii=False)
    idx_title = _cjk_bigram_tokens(title)
    idx_text = _cjk_bigram_tokens(raw_st[:24000])[:48000]
    return (
        (eid, title, sw, ver, coll, kind, ev, pth, now_s, payload_str, v_norm, v_fam, v_conf, is_prb),
        (eid, idx_title, sw, ver, coll, kind, pth, idx_text),
    )


def extract_clean_existing_text(title: str, pth: str, old_c7: str, payload_json: str) -> str:
    # If file exists locally and is a readable text/markdown/html doc, re-read clean body for formerly truncated rows
    if old_c7 and len(old_c7) >= 15990 and pth:
        fp = Path(pth)
        try:
            if fp.is_file() and fp.stat().st_size <= 512_000 and fp.suffix.lower() in (".md", ".txt", ".dat", ".p3dat", ".f3dat", ".fis", ".py", ".json", ".html", ".htm"):
                raw = fp.read_text(encoding="utf-8", errors="ignore")
                if fp.suffix.lower() in (".html", ".htm"):
                    _, body = strip_html(raw)
                    return f"{title}\n{body}"[:24000]
                return f"{title}\n{raw}"[:24000]
        except OSError:
            pass
    # Strip legacy sorted-bigram suffix if appended after newline
    base = old_c7.split("\n__CJK2G__\n", 1)[0] if old_c7 else ""
    if base:
        # Legacy rows ended with "\n<space-separated sorted CJK grams>"; keep original text if clearly separated
        lines = base.rsplit("\n", 1)
        if len(lines) == 2 and len(lines[1]) > 200 and re.fullmatch(r"[\u4e00-\u9fff ]+", lines[1][:120]):
            base = lines[0]
    return base or title


def run_rebuild() -> None:
    t0 = time.perf_counter()
    live_db = DEFAULT_FTS_DB_PATH
    assert live_db.is_file(), f"Live DB missing: {live_db}"

    # 1. Online consistent cold backup via SQLite backup API
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    bak_path = BACKUP_DIR / f"knowledge_fts_v2_{time.strftime('%Y%m%d_%H%M%S')}.sqlite3.bak"
    src_ro = sqlite3.connect(f"file:{live_db.resolve().as_posix()}?mode=ro", uri=True, timeout=30.0)
    dst_bak = sqlite3.connect(str(bak_path))
    with dst_bak:
        src_ro.backup(dst_bak)
    dst_bak.close()
    print(f"[BACKUP] Cold backup written: {bak_path} ({bak_path.stat().st_size / 1048576:.1f} MB)")

    tmp_db = live_db.parent / "knowledge_fts_v2.sqlite3.rebuilding"
    new_conn = create_empty_db(tmp_db)
    now_s = datetime.now(timezone.utc).isoformat(timespec="seconds")
    meta_batch: list[tuple] = []
    fts_batch: list[tuple] = []
    seen_ids: set[str] = set()

    # 2. Migrate & re-index all existing rows (fixes 696-doc truncation blindness)
    old_count = 0
    re_read_trunc = 0
    cur = src_ro.execute(
        "SELECT m.id, m.title, m.software, m.version, m.collection, m.kind, m.evidence_status, "
        "m.path, m.updated_at, m.payload_json, m.version_norm, m.version_family, m.version_confidence, m.is_probe, c.c7 "
        "FROM entries_meta m LEFT JOIN entries_fts_content c ON c.c0 = m.id"
    )
    for row in cur:
        eid, title, sw, ver, coll, kind, ev, pth, upd, pjson, vnorm, vfam, vconf, isprb, c7 = row
        seen_ids.add(eid)
        if c7 and len(c7) >= 15990:
            re_read_trunc += 1
        clean_st = extract_clean_existing_text(title or "", pth or "", c7 or "", pjson or "")
        idx_title = _cjk_bigram_tokens(title or "")
        idx_text = _cjk_bigram_tokens(clean_st[:24000])[:48000]
        meta_batch.append((eid, title, sw, ver, coll, kind, ev, pth, upd or now_s, pjson, vnorm, vfam, vconf, isprb))
        fts_batch.append((eid, idx_title, sw, ver, coll, kind, pth, idx_text))
        old_count += 1
        if len(meta_batch) >= 2000:
            insert_batch(new_conn, meta_batch, fts_batch)
    insert_batch(new_conn, meta_batch, fts_batch)
    src_ro.close()
    print(f"[STAGE 1] Re-indexed existing rows: {old_count} (formerly truncated refreshed: {re_read_trunc}) in {time.perf_counter()-t0:.1f}s")

    # 3. Ingest upstream-clean 1,805 structured official JSON docs
    up_added = 0
    if UPSTREAM_RES.is_dir():
        for p in sorted(UPSTREAM_RES.rglob("*.json")):
            rel = p.relative_to(UPSTREAM_RES).parts
            prod = rel[0] if rel else "common"
            sw = "common" if prod == "_common" else prod
            kind_dir = rel[1] if len(rel) > 1 else "reference"
            kind = {"command_docs": "command", "fish_docs": "fish", "python_sdk_docs": "python_api", "references": "reference"}.get(kind_dir, kind_dir)
            rel_key = "/".join(rel)
            eid = f"upstream_official_9:{rel_key}"
            if eid in seen_ids:
                continue
            raw_txt = p.read_text(encoding="utf-8", errors="ignore")
            try:
                doc = json.loads(raw_txt)
            except Exception:
                continue
            title = str(doc.get("command") or doc.get("title") or doc.get("name") or doc.get("module") or p.stem) if isinstance(doc, dict) else p.stem
            entry = {
                "id": eid, "title": f"[{sw.upper()} 9.0 {kind}] {title}", "software": sw,
                "version": "9.0", "version_confidence": "high",
                "collection": "upstream-official-9", "kind": kind,
                "evidence_status": "documented_upstream_official", "path": str(p),
                "search_text": f"{title} {sw} {kind} {raw_txt[:22000]}",
                "_payload_json_raw": raw_txt[:48000],
            }
            mr, fr = make_rows(entry, now_s)
            meta_batch.append(mr); fts_batch.append(fr); seen_ids.add(eid); up_added += 1
            if len(meta_batch) >= 1000:
                insert_batch(new_conn, meta_batch, fts_batch)
    insert_batch(new_conn, meta_batch, fts_batch)
    print(f"[STAGE 2] Ingested upstream-clean official JSONs: {up_added}")

    # 4. Ingest 3 exclusive PFC plot-item JSONs + 3,029 FISH HTML manuals
    corpus_added = 0
    pfc_plot_dir = CORPUS_RES / "pfc" / "references" / "plot-items"
    if pfc_plot_dir.is_dir():
        for p in sorted(pfc_plot_dir.glob("*.json")):
            eid = f"geolab_official_overlay:pfc/plot-items/{p.stem}"
            raw_txt = p.read_text(encoding="utf-8", errors="ignore")
            entry = {
                "id": eid, "title": f"[PFC 9.0 plot-item] {p.stem}", "software": "pfc",
                "version": "9.0", "version_confidence": "high",
                "collection": "geolab-official-overlay", "kind": "plot_item",
                "evidence_status": "verified_local_overlay", "path": str(p),
                "search_text": f"{p.stem} pfc plot item {raw_txt[:20000]}",
                "_payload_json_raw": raw_txt[:48000],
            }
            mr, fr = make_rows(entry, now_s)
            meta_batch.append(mr); fts_batch.append(fr); seen_ids.add(eid); corpus_added += 1

    fish_html_dir = CORPUS_RES / "_common" / "fish_docs" / "manual"
    if fish_html_dir.is_dir():
        for p in sorted(fish_html_dir.glob("*.html")):
            eid = f"geolab_fish_manual_9:{p.stem}"
            if eid in seen_ids:
                continue
            raw_html = p.read_text(encoding="utf-8", errors="ignore")
            title, body = strip_html(raw_html)
            entry = {
                "id": eid, "title": title or p.stem, "software": "common",
                "version": "9.0", "version_confidence": "high",
                "collection": "geolab-fish-manual-9", "kind": "fish_manual",
                "evidence_status": "documented_local_900", "path": str(p),
                "search_text": f"{p.stem} {title} {body[:20000]}",
            }
            mr, fr = make_rows(entry, now_s)
            meta_batch.append(mr); fts_batch.append(fr); seen_ids.add(eid); corpus_added += 1
            if len(meta_batch) >= 1000:
                insert_batch(new_conn, meta_batch, fts_batch)
    insert_batch(new_conn, meta_batch, fts_batch)
    print(f"[STAGE 3] Ingested corpus PFC plot-items + FISH manual HTMLs: {corpus_added}")

    # 5. Ingest missing installed 9.00.184 product HTMLs (pfc/flac3d/3dec/massflow/mpm/wad) & UDEC 7.00 HTMLs
    doc900_added = 0
    for sub, sw in (("pfc", "pfc"), ("flac3d", "flac3d"), ("3dec", "3dec"), ("massflow", "massflow"), ("mpm", "mpm"), ("wad", "pfc")):
        sdir = DOC900_ROOT / sub
        if not sdir.is_dir():
            continue
        for p in sorted(sdir.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in (".html", ".htm"):
                continue
            rel = str(p.relative_to(DOC900_ROOT)).replace("\\", "/")
            h = hashlib.sha1(rel.encode("utf-8")).hexdigest()[:12]
            eid = f"installed_doc900:{sub}:{h}"
            if eid in seen_ids:
                continue
            title, body = strip_html(p.read_text(encoding="utf-8", errors="ignore"))
            entry = {
                "id": eid, "title": title or p.stem, "software": sw,
                "version": "9.00.184", "version_confidence": "high",
                "collection": "installed-doc-900", "kind": "manual",
                "evidence_status": "documented_local_900", "path": str(p),
                "search_text": f"{rel} {title} {body[:20000]}",
            }
            mr, fr = make_rows(entry, now_s)
            meta_batch.append(mr); fts_batch.append(fr); seen_ids.add(eid); doc900_added += 1
            if len(meta_batch) >= 1000:
                insert_batch(new_conn, meta_batch, fts_batch)
    insert_batch(new_conn, meta_batch, fts_batch)

    udec_added = 0
    if UDEC700_DOC.is_dir():
        for p in sorted(UDEC700_DOC.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in (".html", ".htm"):
                continue
            rel = str(p.relative_to(UDEC700_DOC)).replace("\\", "/")
            h = hashlib.sha1(rel.encode("utf-8")).hexdigest()[:12]
            eid = f"installed_udec700:{h}"
            if eid in seen_ids:
                continue
            title, body = strip_html(p.read_text(encoding="utf-8", errors="ignore"))
            entry = {
                "id": eid, "title": title or p.stem, "software": "udec",
                "version": "7.00", "version_confidence": "high",
                "collection": "installed-doc-udec700", "kind": "manual",
                "evidence_status": "documented_local_700", "path": str(p),
                "search_text": f"{rel} {title} {body[:20000]}",
            }
            mr, fr = make_rows(entry, now_s)
            meta_batch.append(mr); fts_batch.append(fr); seen_ids.add(eid); udec_added += 1
            if len(meta_batch) >= 1000:
                insert_batch(new_conn, meta_batch, fts_batch)
    insert_batch(new_conn, meta_batch, fts_batch)

    # 6. Ingest verified_900_delta.json if present
    delta_added = 0
    if DELTA_JSON.is_file():
        d_raw = DELTA_JSON.read_text(encoding="utf-8", errors="ignore")
        d_obj = json.loads(d_raw)
        for prod, pinfo in (d_obj.get("products") or {}).items():
            eid = f"verified_900_delta:{prod}"
            entry = {
                "id": eid, "title": f"[9.00.184 Verified Delta] {prod.upper()} live command & Python API parity",
                "software": prod, "version": "9.00.184", "version_confidence": "high",
                "collection": "geolab-verified-900-delta", "kind": "delta_audit",
                "evidence_status": "runtime_evidence", "path": str(DELTA_JSON),
                "search_text": f"{prod} 9.00.184 delta sweep {json.dumps(pinfo, ensure_ascii=False)[:22000]}",
                "_payload_json_raw": json.dumps(pinfo, ensure_ascii=False)[:48000],
            }
            mr, fr = make_rows(entry, now_s)
            meta_batch.append(mr); fts_batch.append(fr); seen_ids.add(eid); delta_added += 1
        insert_batch(new_conn, meta_batch, fts_batch)
    print(f"[STAGE 4] Ingested installed 9.00 HTMLs: {doc900_added}, UDEC 7.00 HTMLs: {udec_added}, 9.00 delta: {delta_added}")

    # Create secondary indexes + optimize FTS5 + switch back to WAL
    new_conn.execute("CREATE INDEX idx_meta_sw_kind ON entries_meta(lower(software), lower(kind))")
    new_conn.execute("CREATE INDEX idx_meta_ver_fam ON entries_meta(version_family, version_norm)")
    new_conn.execute("CREATE INDEX idx_meta_sw_vf ON entries_meta(lower(software), version_family)")
    new_conn.execute("INSERT INTO entries_fts(entries_fts) VALUES('optimize')")
    new_conn.commit()
    new_conn.execute("PRAGMA journal_mode=WAL;")
    new_conn.execute("PRAGMA synchronous=NORMAL;")
    new_conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")

    # 7. Mechanical acceptance gates BEFORE atomic swap!
    total = int(new_conn.execute("SELECT COUNT(*) FROM entries_meta").fetchone()[0])
    assert total >= old_count + 9000, f"Unexpected low total: {total} vs old {old_count}"
    for doc_id, must_words in (
        ("personal:obsidian-itasca:b60d5ae66469", ("软化", "围岩", "本构", "界面", "参数", "屈服", "塑性")),
        ("personal:obsidian-itasca:a151a3c20a34", ("粘结", "滑移", "围岩", "本构", "界面", "塑性")),
    ):
        for w in must_words:
            h = int(new_conn.execute("SELECT COUNT(*) FROM entries_fts WHERE id=? AND entries_fts MATCH ?", (doc_id, f'"{w}"')).fetchone()[0])
            assert h == 1, f"GATE FAIL: {doc_id} still blind to {w!r}"
    for coll in ("upstream-official-9", "geolab-fish-manual-9", "installed-doc-900", "installed-doc-udec700"):
        c = int(new_conn.execute("SELECT COUNT(*) FROM entries_meta WHERE collection=?", (coll,)).fetchone()[0])
        assert c > 0, f"GATE FAIL: collection {coll} is empty"
    new_conn.close()

    old_mb = live_db.stat().st_size / 1048576.0
    new_mb = tmp_db.stat().st_size / 1048576.0
    print(f"[GATES PASS] total_rows={old_count} -> {total} (+{total-old_count}) | size={old_mb:.1f} MB -> {new_mb:.1f} MB | elapsed={time.perf_counter()-t0:.1f}s")

    # 8. Atomic swap (remove stale wal/shm sidecars if any)
    for side in (live_db.with_name(live_db.name + "-wal"), live_db.with_name(live_db.name + "-shm")):
        if side.exists():
            try:
                side.unlink()
            except OSError:
                pass
    for side in (tmp_db.with_name(tmp_db.name + "-wal"), tmp_db.with_name(tmp_db.name + "-shm")):
        if side.exists():
            try:
                side.unlink()
            except OSError:
                pass
    os.replace(tmp_db, live_db)
    print(f"[SWAPPED] Live FTS5 DB atomically replaced: {live_db}")


if __name__ == "__main__":
    run_rebuild()
