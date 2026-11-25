"""Lightweight SQLite FTS5 unified store (Pack 5: SQL pushdown filters + CJK bigrams)."""
from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from ..config import KNOWLEDGE_DIR, RECORDS_DIR
from ..patterns import is_tool_probe
from ..version_profiles import (
    normalize_family_filter,
    normalize_version,
    version_family as classify_version_family,
    version_key,
    version_matches,
    version_preference_rank,
)

DEFAULT_FTS_DB_PATH = KNOWLEDGE_DIR / "knowledge_fts_v2.sqlite3"
_LIVE_PRODUCTION_FTS_PATH = DEFAULT_FTS_DB_PATH.resolve()
_CONF_LEVELS = {"none": 0, "unknown": 0, "": 0, "low": 1, "medium": 2, "high": 3, "any": 0}
_CONF_ALLOWED = {1: ("low", "medium", "high"), 2: ("medium", "high"), 3: ("high",)}
_FILTER_COLS = (
    ("version_norm", "TEXT"),
    ("version_family", "TEXT"),
    ("version_confidence", "TEXT"),
    ("is_probe", "INTEGER"),
)
_FTS_COMMON_STOP = frozenset({"the", "and", "for", "with", "on", "of", "in"})


def resolve_fts_db_path(base_dir: Path | None = None) -> Path:
    """Resolve the active FTS5 DB filename relative to base_dir (prevents v1/v2 split-brain)."""
    return DEFAULT_FTS_DB_PATH if base_dir is None else (Path(base_dir) / DEFAULT_FTS_DB_PATH.name)


def _canonical_major_minor(version: str | None) -> str:
    norm = normalize_version(version)
    if not norm:
        return ""
    key = version_key(norm)
    return f"{key[0]}.{key[1]}" if len(key) >= 2 else ""


def _entry_filter_fields(entry: dict[str, Any]) -> tuple[str, str, str, int]:
    ver = str(entry.get("version") or "").strip() or "unknown"
    return (
        _canonical_major_minor(ver),
        classify_version_family(ver),
        str(entry.get("version_confidence") or "").strip().casefold(),
        1 if is_tool_probe(entry) else 0,
    )


class _ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            return super().__exit__(exc_type, exc_val, exc_tb)
        finally:
            self.close()


def _connect(db_path: Path | None = None) -> sqlite3.Connection:
    target = Path(db_path) if db_path else DEFAULT_FTS_DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=15.0, factory=_ClosingConnection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


def _connect_ro(db_path: Path | None = None) -> sqlite3.Connection:
    target = Path(db_path) if db_path else DEFAULT_FTS_DB_PATH
    uri = f"file:{target.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=15.0, factory=_ClosingConnection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def _ensure_filter_columns(conn: sqlite3.Connection) -> bool:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(entries_meta)").fetchall()}
    added = False
    for col_name, col_type in _FILTER_COLS:
        if col_name not in cols:
            conn.execute(f"ALTER TABLE entries_meta ADD COLUMN {col_name} {col_type}")
            added = True
    conn.execute("CREATE INDEX IF NOT EXISTS idx_meta_sw_kind ON entries_meta(lower(software), lower(kind))")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_meta_ver_fam ON entries_meta(version_family, version_norm)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_meta_sw_vf ON entries_meta(lower(software), version_family)")
    return added


def ensure_schema(db_path: Path | None = None) -> Path:
    target = Path(db_path) if db_path else DEFAULT_FTS_DB_PATH
    with _connect(target) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS entries_meta ("
            "id TEXT PRIMARY KEY, title TEXT, software TEXT, version TEXT, "
            "collection TEXT, kind TEXT, evidence_status TEXT, path TEXT, "
            "updated_at TEXT, payload_json TEXT, version_norm TEXT, "
            "version_family TEXT, version_confidence TEXT, is_probe INTEGER)"
        )
        _ensure_filter_columns(conn)
        conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5("
            "id UNINDEXED, title, software, version, collection, kind, path, search_text)"
        )
        conn.commit()
    return target


def backfill_filter_columns(db_path: Path | None = None, *, force: bool = False, batch_size: int = 4000) -> dict[str, int]:
    """Idempotently backfill version_norm/version_family/version_confidence/is_probe in-place."""
    target = ensure_schema(db_path)
    updated = 0
    where = "" if force else (
        "WHERE version_norm IS NULL OR version_family IS NULL "
        "OR version_confidence IS NULL OR is_probe IS NULL"
    )
    with _connect(target) as conn:
        cur = conn.execute(
            f"SELECT id, title, version, collection, kind, path, payload_json FROM entries_meta {where}"
        )
        pending: list[tuple[str, str, str, int, str]] = []
        while True:
            rows = cur.fetchmany(batch_size)
            if not rows:
                break
            for r in rows:
                payload: dict[str, Any] = {}
                try:
                    loaded = json.loads(r["payload_json"] or "{}")
                    if isinstance(loaded, dict):
                        payload = loaded
                except Exception:
                    pass
                v_norm, v_fam, v_conf, is_prb = _entry_filter_fields({
                    "id": r["id"], "title": r["title"] or "",
                    "version": r["version"] or payload.get("version") or "unknown",
                    "collection": r["collection"] or payload.get("collection") or "",
                    "kind": r["kind"] or payload.get("kind") or "",
                    "path": r["path"] or payload.get("path") or "",
                    "version_confidence": payload.get("version_confidence") or "",
                    "record_role": payload.get("record_role") or "",
                    "meta": payload.get("meta") or {},
                })
                pending.append((v_norm, v_fam, v_conf, is_prb, r["id"]))
            conn.executemany(
                "UPDATE entries_meta SET version_norm=?, version_family=?, version_confidence=?, is_probe=? WHERE id=?",
                pending,
            )
            updated += len(pending)
            pending.clear()
        conn.commit()
        total = int(conn.execute("SELECT COUNT(*) FROM entries_meta").fetchone()[0])
    return {"updated": updated, "total": total}


def _upsert_one(conn: sqlite3.Connection, entry: dict[str, Any]) -> None:
    from ..bricks.engine import _cjk_bigram_tokens

    eid = str(entry.get("id") or "")
    if not eid:
        return
    title = str(entry.get("title") or "")
    software = str(entry.get("software") or entry.get("product") or "unknown")
    version = str(entry.get("version") or "").strip() or "unknown"
    collection = str(entry.get("collection") or "unknown")
    kind = str(entry.get("kind") or "")
    ev = str(entry.get("evidence_status") or "unknown")
    path = str(entry.get("path") or entry.get("local_path") or "")
    search_text = str(entry.get("search_text") or entry.get("text") or title)
    v_norm, v_fam, v_conf, is_prb = _entry_filter_fields({**entry, "version": version})
    now_s = datetime.now(timezone.utc).isoformat(timespec="seconds")
    payload = json.dumps({k: v for k, v in entry.items() if k != "search_text"}, ensure_ascii=False)
    conn.execute(
        "INSERT INTO entries_meta ("
        "id, title, software, version, collection, kind, evidence_status, path, updated_at, payload_json, "
        "version_norm, version_family, version_confidence, is_probe"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET "
        "title=excluded.title, software=excluded.software, version=excluded.version, "
        "collection=excluded.collection, kind=excluded.kind, evidence_status=excluded.evidence_status, "
        "path=excluded.path, updated_at=excluded.updated_at, payload_json=excluded.payload_json, "
        "version_norm=excluded.version_norm, version_family=excluded.version_family, "
        "version_confidence=excluded.version_confidence, is_probe=excluded.is_probe",
        (eid, title, software, version, collection, kind, ev, path, now_s, payload, v_norm, v_fam, v_conf, is_prb),
    )
    conn.execute("DELETE FROM entries_fts WHERE id = ?", (eid,))
    conn.execute(
        "INSERT INTO entries_fts (id, title, software, version, collection, kind, path, search_text) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (eid, _cjk_bigram_tokens(title), software, version, collection, kind, path, _cjk_bigram_tokens(search_text[:24000])[:48000]),
    )


def _is_live_db_under_pytest(db_path: Path | None) -> bool:
    """Prevent pytest runs from mutating the live production FTS5 store."""
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    target = Path(db_path) if db_path else DEFAULT_FTS_DB_PATH
    try:
        return target.resolve() == _LIVE_PRODUCTION_FTS_PATH
    except OSError:
        return target == _LIVE_PRODUCTION_FTS_PATH


def upsert_entry(entry: dict[str, Any], db_path: Path | None = None) -> Path:
    if _is_live_db_under_pytest(db_path):
        return Path(db_path) if db_path else DEFAULT_FTS_DB_PATH
    target = ensure_schema(db_path)
    with _connect(target) as conn:
        _upsert_one(conn, entry)
        conn.commit()
    return target


def bulk_upsert(entries: Iterable[dict[str, Any]], db_path: Path | None = None) -> int:
    if _is_live_db_under_pytest(db_path):
        return 0
    target = ensure_schema(db_path)
    count = 0
    with _connect(target) as conn:
        for entry in entries:
            if isinstance(entry, dict) and entry.get("id"):
                _upsert_one(conn, entry)
                count += 1
        conn.commit()
    return count


_CJK_STOP_SPLIT_RE = re.compile(r"[的了和与在中对及下上是为]|怎么|如何|什么|进行|研究|分析|模拟")


def _extract_fts_tokens(raw: str) -> list[str]:
    out: list[str] = []
    for seg in re.findall(r"[a-zA-Z0-9_.+#-]+|[一-鿿]+", raw or ""):
        if re.fullmatch(r"[一-鿿]+", seg):
            for sub in _CJK_STOP_SPLIT_RE.split(seg):
                if len(sub) < 2:
                    continue
                if len(sub) <= 3:
                    out.append(sub)
                    if len(sub) == 3:
                        out.extend([sub[:2], sub[1:]])
                else:
                    out.extend(sub[i : i + 2] for i in range(0, len(sub) - 1, 2))
                    out.extend(sub[i : i + 2] for i in range(1, len(sub) - 1, 2))
        elif len(seg.strip("-")) >= 2:
            out.append(seg)
    return list(dict.fromkeys(out))[:24]


def _sanitize_fts_query(raw: str, *, mode: str = "or") -> str:
    tokens = _extract_fts_tokens(raw)
    if not tokens:
        return ""
    if mode == "and":
        return " AND ".join(f'"{t}"' for t in tokens[:6])
    distinct = [t for t in tokens if t.lower() not in _FTS_COMMON_STOP]
    return " OR ".join(f'"{t}"' for t in (distinct or tokens)[:20])


def get_entry_by_id(entry_id: str, db_path: Path | None = None) -> dict[str, Any] | None:
    """O(1) primary-key lookup in entries_meta (avoids loading 1.17 GB unified JSON)."""
    target = Path(db_path) if db_path else DEFAULT_FTS_DB_PATH
    if not entry_id or not target.is_file():
        return None
    with _connect_ro(target) as conn:
        row = conn.execute(
            "SELECT id, title, software, version, collection, kind, evidence_status, path, updated_at, payload_json "
            "FROM entries_meta WHERE id = ? LIMIT 1",
            (str(entry_id),),
        ).fetchone()
    if row is None:
        return None
    base: dict[str, Any] = {}
    try:
        loaded = json.loads(row["payload_json"] or "{}")
        if isinstance(loaded, dict):
            base.update(loaded)
    except Exception:
        pass
    for col in ("id", "title", "software", "collection", "kind", "evidence_status"):
        base.setdefault(col, row[col])
    base.setdefault("version", row["version"] or "unknown")
    if row["path"]:
        base.setdefault("path", row["path"])
        base.setdefault("local_path", row["path"])
    return base


def search_fts(
    query: str,
    *,
    software: str | None = None,
    softwares: Iterable[str] | None = None,
    kind: str | None = None,
    evidence_status: str | None = None,
    product_version: str | None = None,
    version_family: str | None = None,
    include_unknown_version: bool | None = None,
    min_version_confidence: str = "any",
    prefer_version: str | None = None,
    exclude_udec: bool = False,
    exclude_probes: bool = False,
    limit: int = 10,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    target = Path(db_path) if db_path else DEFAULT_FTS_DB_PATH
    if not target.is_file() or not _extract_fts_tokens(query):
        return []
    lim = max(1, min(int(limit), 50))
    wanted_version = normalize_version(product_version) if product_version else None
    wanted_family = normalize_family_filter(version_family) if version_family else None
    if include_unknown_version is None:
        include_unknown_version = wanted_family == "unknown" or not (wanted_version or wanted_family)
    min_conf = _CONF_LEVELS.get((min_version_confidence or "any").casefold(), 0)
    sw_list = sorted({s.strip().lower() for s in (softwares or []) if s and s.strip()})
    if not sw_list and software and software.strip():
        sw_list = [software.strip().lower()]

    base_sql = (
        "SELECT m.id, m.title, m.software, m.version, m.collection, m.kind, "
        "m.evidence_status, m.path, m.version_family, m.version_confidence, "
        "bm25(entries_fts, 0.0, 5.0, 1.0, 0.5, 1.0, 1.0, 2.0, 1.0) AS rank "
        "FROM entries_fts JOIN entries_meta m ON m.id = entries_fts.id "
        "WHERE entries_fts MATCH ? "
    )
    filters, f_params = "", []
    if len(sw_list) == 1:
        filters += "AND lower(m.software) = ? "
        f_params.append(sw_list[0])
    elif len(sw_list) > 1:
        filters += f"AND lower(m.software) IN ({','.join('?' for _ in sw_list)}) "
        f_params.extend(sw_list)
    if exclude_udec:
        filters += "AND lower(COALESCE(m.software, '')) != 'udec' "
    if exclude_probes:
        filters += "AND COALESCE(m.is_probe, 0) = 0 "
    if kind:
        filters += "AND lower(m.kind) = ? "
        f_params.append(kind.strip().lower())
    if evidence_status:
        filters += "AND lower(COALESCE(m.evidence_status, '')) = ? "
        f_params.append(evidence_status.strip().lower())
    if not include_unknown_version:
        filters += "AND COALESCE(m.version_family, 'unknown') != 'unknown' "
    if wanted_family:
        filters += "AND COALESCE(m.version_family, 'unknown') = ? "
        f_params.append(wanted_family)
    if wanted_version:
        v_mm = _canonical_major_minor(wanted_version)
        if v_mm:
            filters += "AND m.version_norm = ? "
            f_params.append(v_mm)
    if min_conf in _CONF_ALLOWED:
        allowed = _CONF_ALLOWED[min_conf]
        filters += f"AND lower(COALESCE(m.version_confidence, '')) IN ({','.join('?' for _ in allowed)}) "
        f_params.extend(allowed)

    fetch_lim = min(lim * 4, 200) if (prefer_version or (wanted_version and len(version_key(wanted_version)) >= 3)) else lim
    full_sql = base_sql + filters + "ORDER BY rank ASC LIMIT ?"
    and_expr = _sanitize_fts_query(query, mode="and")
    or_expr = _sanitize_fts_query(query, mode="or")
    def _run_q(conn: sqlite3.Connection):
        r1 = conn.execute(full_sql, [and_expr, *f_params, fetch_lim]).fetchall() if and_expr else []
        if len(r1) < min(3, lim) and or_expr and or_expr != and_expr:
            r2 = conn.execute(full_sql, [or_expr, *f_params, fetch_lim]).fetchall()
            seen = {r["id"] for r in r1}
            r1 = (list(r1) + [r for r in r2 if r["id"] not in seen])[:fetch_lim]
        return r1
    try:
        with _connect_ro(target) as conn:
            rows = _run_q(conn)
    except sqlite3.OperationalError as exc:
        if "no such column" in str(exc).lower() and not _is_live_db_under_pytest(target):
            ensure_schema(target)
            with _connect_ro(target) as conn:
                rows = _run_q(conn)
        else:
            raise

    out: list[dict[str, Any]] = []
    for r in rows:
        ver_str = str(r["version"] or "").strip() or "unknown"
        if wanted_version and not version_matches(ver_str, wanted_version):
            continue
        out.append({
            "id": r["id"], "title": r["title"], "software": r["software"] or "unknown",
            "version": ver_str, "version_family": r["version_family"] or classify_version_family(ver_str),
            "version_confidence": r["version_confidence"] or "", "collection": r["collection"],
            "kind": r["kind"], "evidence_status": r["evidence_status"], "path": r["path"],
            "score": round(abs(float(r["rank"] or 0.0)) + 1.0, 4), "backend": "sqlite_fts5",
        })
    if prefer_version and out:
        pref_norm = normalize_version(prefer_version)
        out.sort(key=lambda item: (-version_preference_rank(item["version"], pref_norm), -item["score"]))
    return out[:lim]


def stats(db_path: Path | None = None) -> dict[str, Any]:
    target = Path(db_path) if db_path else DEFAULT_FTS_DB_PATH
    if not target.is_file():
        return {"exists": False, "path": str(target), "count": 0}
    with _connect_ro(target) as conn:
        row = conn.execute("SELECT COUNT(*) AS cnt FROM entries_meta").fetchone()
    return {"exists": True, "path": str(target), "count": int(row["cnt"]) if row else 0}


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    meta, end_idx = {}, None
    for idx in range(1, min(len(lines), 60)):
        ln = lines[idx]
        if ln.strip() == "---":
            end_idx = idx
            break
        if ":" in ln:
            k, v = ln.split(":", 1)
            meta[k.strip()] = v.strip().strip('"' + "'")
    return meta, ("\n".join(lines[end_idx + 1 :]) if end_idx is not None else text)


def _first_heading(body: str, fallback: str) -> str:
    for ln in body.splitlines():
        s = ln.strip()
        if s.startswith("#") and s.lstrip("#").strip():
            return s.lstrip("#").strip()[:180]
    return fallback


def seed_from_records(records_dir: Path | None = None, db_path: Path | None = None) -> dict[str, int]:
    """Idempotently seed SQLite FTS5 from errors, experiences, patterns, and code_history."""
    rdir = Path(records_dir) if records_dir else RECORDS_DIR
    target = Path(db_path) if db_path else DEFAULT_FTS_DB_PATH
    entries: list[dict[str, Any]] = []
    counts = {"errors": 0, "experiences": 0, "patterns": 0, "code_history": 0}
    for sub, coll, kind, default_ev in (
        ("errors", "error-records", "error", "runtime_evidence"),
        ("experiences", "experience-records", "experience", "runtime_evidence"),
    ):
        sdir = rdir / sub
        if sdir.is_dir():
            for p in sorted(sdir.rglob("*.md")):
                raw = p.read_text(encoding="utf-8", errors="replace")
                meta, body = _parse_frontmatter(raw)
                entries.append({
                    "id": meta.get("id") or f"{kind}:{p.stem}", "title": meta.get("title") or _first_heading(body, p.stem),
                    "software": meta.get("software") or "unknown", "version": meta.get("version") or "unknown",
                    "collection": coll, "kind": kind, "evidence_status": meta.get("evidence_status") or default_ev,
                    "path": str(p), "search_text": raw[:16000],
                })
                counts[sub] += 1
    pdir = rdir / "patterns"
    if pdir.is_dir():
        for p in sorted(pdir.rglob("*.md")):
            raw = p.read_text(encoding="utf-8", errors="replace")
            meta, body = _parse_frontmatter(raw)
            rel = p.relative_to(pdir).parts
            sw = meta.get("software") or (rel[0] if len(rel) > 1 else "unknown")
            entries.append({
                "id": meta.get("id") or f"pattern:{sw}:{p.stem}", "title": meta.get("title") or _first_heading(body, p.stem),
                "software": sw, "version": meta.get("version") or meta.get("product_version") or "unknown",
                "collection": "pattern-records", "kind": "pattern",
                "evidence_status": meta.get("evidence_status") or "curated_pattern",
                "path": str(p), "search_text": raw[:16000],
            })
            counts["patterns"] += 1
    ch_dir = rdir / "code_history"
    if ch_dir.is_dir():
        for p in sorted(ch_dir.rglob("history.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                continue
            session = str(data.get("session") or p.parent.name)
            rel = p.relative_to(ch_dir).parts
            sw = str(data.get("software") or (rel[0] if len(rel) > 1 else "unknown"))
            snips = [f"{v.get('file', '')} {v.get('label', '')} {v.get('notes', '')}" for v in (data.get("versions") or []) if isinstance(v, dict)]
            entries.append({
                "id": f"code_history:{sw}:{session}", "title": session, "software": sw,
                "version": str(data.get("product_version") or "unknown"), "collection": "code-history",
                "kind": "code_history", "evidence_status": "runtime_evidence", "path": str(p),
                "search_text": (f"{session} {sw} " + " ".join(snips))[:16000],
            })
            counts["code_history"] += 1
    total = bulk_upsert(entries, db_path=target)
    return {**counts, "seeded_total": total, "db_count": stats(target)["count"]}
