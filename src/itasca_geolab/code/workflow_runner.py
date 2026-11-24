"""Durable pre-dispatch policy for the registered local case entrypoints.

This is a workflow guard, not a sandbox for arbitrary hostile Python. Canonical
case scripts and their declared helpers are pinned in a reviewed manifest.
"""
from __future__ import annotations

import ast
import functools
import hashlib
import inspect
import json
import os
import re
import shlex
import sqlite3
from pathlib import Path

from itasca_geolab.contracts import build_error

from ..messages import next_action_for_workflow
from ..render_scope import ScopeError, read_scope, select_figures


import sys as _sys


def _cw_var(name: str, default):
    mod = _sys.modules.get("itasca_geolab.case_workflow")
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    return default


def _cw_call(name: str, fallback, *args, **kwargs):
    mod = _sys.modules.get("itasca_geolab.case_workflow")
    fn = getattr(mod, name, None) if mod is not None else None
    if fn is not None and fn is not fallback:
        return fn(*args, **kwargs)
    return fallback(*args, **kwargs)

MANIFEST = Path(__file__).resolve().parent.parent / "case_entrypoints.json"
STATE = Path("D:/CodexSidecars/itasca-mcp/local-overlay/knowledge/records/autoloop.sqlite3")


class WorkflowError(ValueError):
    pass


# Every plot export format the engine offers (verified against the 9.0 command
# reference, 'plot export', on 2026-11-07). Blocking only 'bitmap' left a real
# hole: 'plot x export svg filename ...' passed the guard and still wrote a
# presentation artifact from an unregistered entry.
EXPORT_FORMATS = frozenset({
    "bitmap", "csv", "datafile", "dxf", "pdf", "postscript", "svg", "print",
})


# Port -> product, matching mcp.json. Used to refuse a case entry that belongs to
# another engine BEFORE the bridge is contacted: on 2026-08 a PFC2D case was
# submitted to the PFC3D bridge, whose 'model restore' answered "Data format error
# on restore (integer bytepack)" and shut the GUI down mid-render.
BRIDGE_PORTS = {9011: "flac3d", 9012: "pfc3d", 9013: "3dec", 9014: "pfc2d"}


def _own_product() -> str | None:
    """This MCP server's product, derived from its own bridge URL."""
    import os
    from urllib.parse import urlparse
    url = os.getenv("ITASCA_MCP_BRIDGE_URL", "")
    try:
        port = urlparse(url).port
    except ValueError:
        return None
    return BRIDGE_PORTS.get(port)


def _check_product(case: str, spec: dict) -> None:
    """Refuse a case whose declared product is not the engine this server drives.

    An unresolvable identity does not silently pass: if the server cannot say
    which product it is, the mismatch cannot be ruled out, so the gate reports
    the requirement instead of pretending the check succeeded.
    """
    declared = spec.get("product")
    if not declared:
        raise WorkflowError(
            f"Case {case} has no 'product' in case_entrypoints.json; add it from the SAV header")
    own = _own_product()
    if own is None:
        raise WorkflowError(
            f"Case {case} targets {declared}, but this MCP server's product is unknown "
            "(ITASCA_MCP_BRIDGE_URL missing or unrecognised)")
    if own != declared:
        raise WorkflowError(
            f"Case {case} targets {declared}, but this MCP server drives {own}; "
            f"submit it to the matching itasca-{declared} server")


def _is_formal_plot_write(words: list[str]) -> bool:
    """True when a tokenized plot command writes presentation output.

    Two ways qualify: modifying an existing item ('item modify', which is how a
    recipe shapes the figure) and exporting in ANY format. Both belong to a
    registered render entry, never to an ad-hoc execute_code call.
    """
    for start in (1, 2):
        pair = words[start:start + 2]
        if pair == ["item", "modify"]:
            return True
        if len(pair) == 2 and pair[0] == "export" and pair[1] in EXPORT_FORMATS:
            return True
    return False


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def catalog() -> dict:
    return json.loads(_cw_var('MANIFEST', MANIFEST).read_text(encoding="utf-8"))


def _repair_schema(db):
    db.execute("CREATE TABLE IF NOT EXISTS repair_authorizations (case_id TEXT PRIMARY KEY, repair_id TEXT UNIQUE NOT NULL, authorization_ref TEXT NOT NULL, reason TEXT NOT NULL, scope TEXT NOT NULL, figures TEXT NOT NULL, reviewed_pins TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
    # Append-only trail of every authorization decision. `repair_authorizations`
    # holds one row per case and is overwritten on rebind/renew, so it cannot
    # answer "who authorised what, when, and did the reference resolve". This
    # table is never updated or deleted from.
    db.execute("CREATE TABLE IF NOT EXISTS authorization_log (id INTEGER PRIMARY KEY AUTOINCREMENT, case_id TEXT NOT NULL, repair_id TEXT NOT NULL, authorization_ref TEXT NOT NULL, ref_kind TEXT NOT NULL, action TEXT NOT NULL, reason TEXT NOT NULL, scope TEXT NOT NULL, recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
    # `legacy` marks the rows that predate reference resolution. They are real
    # approvals but their reference is a free string, so the ledger must not
    # present them as verified. New rows always carry a resolved kind.
    columns = {row[1] for row in db.execute("PRAGMA table_info(repair_authorizations)")}
    if 'ref_kind' not in columns:
        db.execute("ALTER TABLE repair_authorizations ADD COLUMN ref_kind TEXT NOT NULL DEFAULT 'legacy'")


def _snapshot_figures(spec, only=None):
    """Snapshot the declared figures, optionally restricted to a render scope.

    A scoped render reserves hops only for the figures it will actually redraw;
    that is the whole point of the scope, and it is what lets a case whose other
    figures are already at their TTL limit still be backfilled.
    """
    generations = {}
    figures = []
    for figure in select_figures(spec, only):
        sav = str(Path(spec["work"]) / (figure["stage"] + ".sav"))
        if sav not in generations:
            generations[sav] = digest(Path(sav))
        figures.append((figure["id"], generations[sav]))
    return figures


ALMA_DB = Path(os.environ.get(
    'ALMA_THREAD_DB',
    str(Path.home() / 'AppData' / 'Roaming' / 'Alma' / 'chat_threads.db')))


def _alma_object_exists(uri: str) -> bool:
    """Whether an ``alma://kind/id`` URI names a row that actually exists.

    Read-only, and deliberately narrow: it answers "is this a real object" and
    nothing else. An unknown kind, a missing database or a malformed URI all
    return False, because the caller's question is always the same - can this
    reference be trusted as evidence that someone outside this process decided
    something.
    """
    import sqlite3
    from urllib.parse import urlparse

    parsed = urlparse(uri)
    kind = (parsed.netloc or '').strip()
    ident = (parsed.path or '').strip('/').split('/')[0]
    if not kind or not ident:
        return False
    # kind -> (table, id column). Only the kinds that can plausibly carry an
    # owner decision are listed; adding one is a deliberate act.
    sources = {
        'snippet': ('reference_snippets', 'id'),
        'message': ('chat_messages', 'id'),
        'thread': ('chat_threads', 'id'),
    }
    if kind not in sources:
        return False
    table, column = sources[kind]
    alma_db = _cw_var('ALMA_DB', ALMA_DB)
    if not alma_db.is_file():
        return False
    try:
        with sqlite3.connect(f'file:{alma_db}?mode=ro', uri=True, timeout=10) as db:
            db.execute("PRAGMA busy_timeout=5000;")
            row = db.execute(f'SELECT 1 FROM {table} WHERE {column}=? LIMIT 1', (ident,)).fetchone()
        return row is not None
    except sqlite3.Error:
        return False


def _resolve_authorization_ref(ref: str) -> str:
    """Prove the authorization reference points at something that exists.

    Before this check, ``authorization_ref`` was a free string the caller typed.
    A probe on 2026-11-09 registered a renew with the reference
    ``TOTALLY-MADE-UP-NOBODY-SAID-THIS`` and the gate accepted it: the ledger
    recorded "the agent says the owner said so", which is a self-certifying
    boolean wearing a filename. Nine of the eleven live authorizations are such
    free strings; the two that are not point at a real document.

    A reference now has to resolve, in one of three ways:
      * an existing file, optionally with a ``#anchor`` fragment;
      * an ``alma://`` URI whose object the CLI can resolve;
      * a token minted by ``alma authorize`` (checked by the caller, not here).

    Returns a short description of how it resolved, for the audit log. Raises
    WorkflowError when nothing resolves, so a typo and a fabrication fail the
    same way.
    """
    text = ref.strip()
    if text.startswith('alma://'):
        # Resolve against Alma's own store rather than shelling out to `alma`.
        # The CLI is extracted to a per-process scratch directory
        # (~/.config/alma/scratch/cli-<pid>/alma) and is simply absent from the
        # PATH of an interpreter started by the MCP server, so a subprocess call
        # fails with WinError 2 and would reject a perfectly good reference.
        if not _alma_object_exists(text):
            raise WorkflowError(
                f'Authorization reference does not resolve to a live object: {text}')
        return 'alma-uri'
    candidate = text.split('#', 1)[0]
    if candidate and Path(candidate).is_file():
        return 'file' + ('#anchor' if '#' in text else '')
    raise WorkflowError(
        'Authorization reference must resolve: give an existing file path '
        '(optionally with #anchor) or an alma:// URI. '
        f'Got: {text}')


def authorize_repair(case: str, *, authorization_ref: str, reason: str, scope: str,
                     rebind: bool = False, renew: bool = False) -> dict:
    """Record the explicitly approved repair; never called by dispatch.

    The operator must supply the user's decision reference. Bind the approval to
    the exhausted figures, unchanged SAV content and reviewed implementation.
    Repeating the identical registration is idempotent, never a fresh budget.

    ``rebind`` re-points an existing repair at a corrected implementation. It
    exists because the repair is bound to the reviewed pins: fixing a bug in the
    recipe changes those pins, and without a re-bind the case would be frozen
    forever with no way to render (the old generation no longer matches and a new
    one cannot be registered).

    ``renew`` is the stronger form, used when the previous generation produced
    figures that were accepted but later found to be wrong in substance (for
    example a single-colour cable that cannot carry the contour the case is
    about). It starts a fresh TTL=2 allowance for the corrected generation. It
    requires a new authorization reference — the same reference cannot be reused
    to grant itself more budget — and it records the superseded repair so the
    history stays auditable. Without ``renew`` a re-bind carries the spent hops
    over, so the total per-figure allowance stays at TTL=2.
    """
    if not all(value.strip() for value in (authorization_ref, reason, scope)):
        raise WorkflowError("Repair requires an explicit authorization reference, reason and scope")
    # A reference that resolves is the only evidence the approval came from
    # outside this process. Checked before the case is even looked up, so a
    # fabricated reference fails the same way a typo does.
    ref_kind = _resolve_authorization_ref(authorization_ref)
    spec = catalog()[case]
    for name, expected in spec["pinned"].items():
        if digest(Path(name)) != expected:
            raise WorkflowError(f"Reviewed entry/helper changed: {name}")
    figures = json.dumps(_snapshot_figures(spec), sort_keys=True)
    pins = json.dumps(spec["pinned"], sort_keys=True)
    _cw_var('STATE', STATE).parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(_cw_var('STATE', STATE), timeout=30) as db:
        db.execute("PRAGMA journal_mode=WAL;")
        db.execute("PRAGMA busy_timeout=5000;")
        db.execute("CREATE TABLE IF NOT EXISTS attempts (case_id TEXT, figure TEXT, generation TEXT, hops INTEGER NOT NULL, PRIMARY KEY(case_id,figure,generation))")
        _repair_schema(db)
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT repair_id, authorization_ref, reason, scope, figures, reviewed_pins FROM repair_authorizations WHERE case_id=?", (case,)).fetchone()
        if existing:
            if existing[1:] == (authorization_ref, reason, scope, figures, pins):
                return {"case_id": case, "repair_id": existing[0],
                        "authorization_ref": authorization_ref, "ref_kind": ref_kind}
            if not (rebind or renew):
                raise WorkflowError("The single authorized repair already exists and cannot be replaced")
            if renew and existing[1] == authorization_ref:
                raise WorkflowError("A renewal needs a new authorization reference; the existing one cannot grant itself more budget")
            # Re-bind to the corrected implementation, carrying the spent hops over.
            previous_id = existing[0]
            new_id = hashlib.sha256((case + authorization_ref + figures + pins).encode()).hexdigest()
            spent = {}
            for figure, generation in json.loads(figures):
                old_generation = generation + ":repair:" + previous_id
                row = db.execute("SELECT hops FROM attempts WHERE case_id=? AND figure=? AND generation=?",
                                 (case, figure, old_generation)).fetchone()
                spent[figure] = row[0] if row else 0
            db.execute("UPDATE repair_authorizations SET repair_id=?, authorization_ref=?, reason=?, scope=?, figures=?, reviewed_pins=?, ref_kind=?, created_at=CURRENT_TIMESTAMP WHERE case_id=?",
                       (new_id, authorization_ref, reason, scope, figures, pins, ref_kind, case))
            if not renew:
                for figure, generation in json.loads(figures):
                    if spent.get(figure):
                        db.execute("INSERT INTO attempts VALUES (?,?,?,?) ON CONFLICT(case_id,figure,generation) DO UPDATE SET hops=excluded.hops",
                                   (case, figure, generation + ":repair:" + new_id, spent[figure]))
            db.execute("INSERT INTO authorization_log (case_id,repair_id,authorization_ref,ref_kind,action,reason,scope) VALUES (?,?,?,?,?,?,?)",
                       (case, new_id, authorization_ref, ref_kind, 'renew' if renew else 'rebind', reason, scope))
            return {"case_id": case, "repair_id": new_id, "authorization_ref": authorization_ref,
                    "ref_kind": ref_kind, "rebound_from": previous_id, "carried_hops": spent}
        for figure, generation in json.loads(figures):
            row = db.execute("SELECT hops FROM attempts WHERE case_id=? AND figure=? AND generation=?", (case, figure, generation)).fetchone()
            if not row or row[0] != 2:
                raise WorkflowError("Repair requires the original exhausted TTL=2 budget for every figure")
        repair_id = hashlib.sha256((case + authorization_ref + figures + pins).encode()).hexdigest()
        db.execute("INSERT INTO repair_authorizations (case_id,repair_id,authorization_ref,reason,scope,figures,reviewed_pins,ref_kind) VALUES (?,?,?,?,?,?,?,?)", (case, repair_id, authorization_ref, reason, scope, figures, pins, ref_kind))
        db.execute("INSERT INTO authorization_log (case_id,repair_id,authorization_ref,ref_kind,action,reason,scope) VALUES (?,?,?,?,?,?,?)",
                   (case, repair_id, authorization_ref, ref_kind, 'register', reason, scope))
        return {"case_id": case, "repair_id": repair_id, "authorization_ref": authorization_ref,
                "ref_kind": ref_kind}


def _repair_covers(repair, figures, reviewed_pins):
    """Whether an authorized repair still governs the figures about to be rendered.

    A scoped render covers a subset of the reviewed figures, so demanding an exact
    match against the full authorized list would make a case with an existing
    repair authorization impossible to backfill. The comparison is therefore made
    on the same subset of both sides: every figure in scope must have been part of
    the authorized set, with an unchanged generation, and the reviewed pins must
    still match exactly. Nothing outside the scope is silently blessed.
    """
    return _repair_mismatch(repair, figures, reviewed_pins) is None


def _repair_mismatch(repair, figures, reviewed_pins):
    """Why an authorized repair no longer covers this render, or None if it does.

    ``_repair_covers`` answers yes/no; this answers *what changed*. The answer
    matters because the two causes are not interchangeable and do not have the
    same fix:

      * ``pins_drifted`` - the reviewed implementation moved on after the
        authorization was recorded (a shared helper was edited). The figures and
        the SAVs still match; only the approval points at superseded bytes.
      * ``figures_changed`` - the declared figure set or a SAV generation moved.
        This needs a genuinely new authorization, not a re-bind.

    On 2026-11-09 ten cases were blocked by the first cause at once and the
    message named neither the cause nor the file, so it read like ten broken
    cases instead of one shared edit.
    """
    if repair[2] != json.dumps(reviewed_pins, sort_keys=True):
        try:
            authorized = json.loads(repair[2])
        except (ValueError, TypeError):
            return {"cause": "pins_unreadable"}
        if not isinstance(authorized, dict):
            return {"cause": "pins_unreadable"}
        changed = sorted(name for name in set(authorized) | set(reviewed_pins)
                         if authorized.get(name) != reviewed_pins.get(name))
        return {"cause": "pins_drifted", "files": changed}
    try:
        stored = dict((fid, gen) for fid, gen in json.loads(repair[1]))
    except (ValueError, TypeError):
        return {"cause": "figures_unreadable"}
    wanted = dict(figures)
    if all(stored.get(fid) == gen for fid, gen in wanted.items()):
        return None
    missing = sorted(fid for fid in wanted if fid not in stored)
    regenerated = sorted(fid for fid, gen in wanted.items()
                         if fid in stored and stored[fid] != gen)
    return {"cause": "figures_changed", "undeclared": missing,
            "regenerated": regenerated}


def _repair_mismatch_message(case, mismatch):
    """Turn a mismatch into an instruction, not just a verdict."""
    cause = mismatch["cause"]
    if cause == "pins_drifted":
        return (f"{case}: the authorized repair was bound to a superseded implementation; "
                f"changed since the approval: {', '.join(mismatch['files'])}. "
                f"The figures and SAVs are unchanged, so this needs a re-bind "
                f"through itasca_case_repair with a resolvable authorization "
                f"reference - not a new render budget.")
    if cause == "figures_changed":
        detail = []
        if mismatch.get("undeclared"):
            detail.append("newly declared: " + ", ".join(mismatch["undeclared"]))
        if mismatch.get("regenerated"):
            detail.append("regenerated SAV: " + ", ".join(mismatch["regenerated"]))
        return (f"{case}: the declared figures or their SAV generations changed since the "
                f"approval ({'; '.join(detail)}). A re-bind carries the spent hops and "
                f"cannot cover this; it needs a new authorization reference.")
    return f"{case}: the authorized repair is unreadable ({cause}); re-authorize it."


def _bm25_top3_references(query_text: str, limit: int = 3) -> list[dict]:
    """Query the local BM25 knowledge index and return top-N lightweight references."""
    cleaned = re.sub(r"[_/\\.\-]+", " ", query_text or "").strip()
    if not cleaned:
        return []
    try:
        from ..knowledge import fts_store as _fts
        if _fts.stats().get("count", 0) >= 50000:
            rows = _fts.search_fts(cleaned, limit=limit)
            if rows:
                return [
                    {
                        "entry_id": r.get("id"),
                        "title": r.get("title"),
                        "path": r.get("path") or "",
                        "score": round(float(r.get("score") or 0.0), 4),
                    }
                    for r in rows[:limit]
                ]
    except Exception:
        pass
    try:
        from .. import bm25, config, index

        idx_path = Path(config.INDEX_PATH)
        if not idx_path.is_file():
            return []
        bm25_idx = bm25.load_index(idx_path)
        scores = bm25_idx.score(cleaned)
        if not scores:
            return []
        if idx_path.resolve() == Path(index.INDEX_PATH).resolve():
            entries = list((index.load_index() or {}).get("entries") or [])
        else:
            entries = list((json.loads(idx_path.read_text(encoding="utf-8-sig")) or {}).get("entries") or [])
        ranked = sorted(scores.items(), key=lambda item: -float(item[1]))[:limit]
        refs: list[dict] = []
        for pos, score in ranked:
            if 0 <= pos < len(entries):
                entry = entries[pos]
                refs.append({
                    "entry_id": entry.get("id"),
                    "title": entry.get("title"),
                    "path": entry.get("local_path") or entry.get("source_path") or "",
                    "score": round(float(score), 4),
                })
        return refs
    except Exception:
        return []


def _classify_gate_rule(message: str) -> str:
    low = (message or "").lower()
    if "outer loop" in low:
        return "python_outer_loop"
    if "range axis keyword" in low:
        return "range_bare_axis"
    if "max-cycles" in low:
        return "invalid_solve_max_cycles"
    if "wall delete" in low:
        return "wall_delete_missing_walls"
    if "energy" in low:
        return "invalid_energy_api"
    if "deform emod" in low:
        return "missing_deform_emod"
    if "matplotlib" in low or "external plotting" in low or "splitdockwidget" in low:
        return "forbidden_external_plot"
    if "probe_" in low or "blind probe" in low:
        return "blind_probe_guard"
    if "chart-table" in low:
        return "chart_table_missing_import"
    return "workflow_guard"


def record_gate_event(
    event_kind: str,
    rule_name: str,
    detail: str,
    *,
    case_id: str | None = None,
    state: Path | None = None,
) -> None:
    """Persist fail-open deterministic gate interceptions and auto-BM25 injections."""
    import time as _time

    db_path = state or _cw_var('STATE', STATE)
    db = None
    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(db_path, timeout=10)
        db.execute("PRAGMA journal_mode=WAL;")
        db.execute("PRAGMA busy_timeout=5000;")
        db.execute(
            "CREATE TABLE IF NOT EXISTS gate_events ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "occurred_at TEXT NOT NULL, "
            "event_kind TEXT NOT NULL, "
            "rule_name TEXT NOT NULL, "
            "case_id TEXT, "
            "detail TEXT)"
        )
        db.execute(
            "INSERT INTO gate_events (occurred_at, event_kind, rule_name, case_id, detail) VALUES (?, ?, ?, ?, ?)",
            (_time.strftime("%Y-%m-%dT%H:%M:%S%z"), event_kind, rule_name, case_id, (detail or "")[:300]),
        )
        db.commit()
    except Exception as exc:
        import warnings as _warnings
        _warnings.warn(f"record_gate_event failed ({event_kind}/{rule_name}): {exc}", RuntimeWarning, stacklevel=2)
    finally:
        if db is not None:
            try:
                db.close()
            except Exception:
                pass


def _resolve_case_hint(script_arg: str | None) -> str | None:
    if not isinstance(script_arg, str) or not script_arg.strip():
        return None
    path = Path(script_arg)
    try:
        resolved = path.resolve()
        for cid, spec in catalog().items():
            for key in ("solve", "render", "work"):
                raw = spec.get(key)
                if raw:
                    base = Path(raw).resolve()
                    base_dir = base.parent if base.suffix else base
                    if resolved == base or base_dir in resolved.parents:
                        return cid
    except Exception:
        pass
    parts = [p for p in path.parts[:-1] if p and p.lower() not in {"scripts", "outputs", "evidence", "src"}]
    return parts[-1] if parts else path.parent.name


def summarize_gate_events(case_id: str | None = None, *, state: Path | None = None) -> dict:
    """Summarize automatic gate interceptions and BM25 injections for closeout behavior-delta proof."""
    db_path = state or _cw_var('STATE', STATE)
    empty = {"auto_bm25_injections": 0, "auto_gate_interceptions": 0, "unscoped_gate_interceptions": 0, "intercepted_rules": []}
    if not db_path.is_file():
        return empty
    db = None
    try:
        db = sqlite3.connect(db_path, timeout=10)
        db.execute("PRAGMA busy_timeout=5000;")
        exists = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='gate_events'"
        ).fetchone()
        if not exists:
            return empty
        if case_id:
            rows = db.execute(
                "SELECT event_kind, rule_name FROM gate_events WHERE case_id=?",
                (case_id,),
            ).fetchall()
            unscoped_cnt = db.execute(
                "SELECT COUNT(*) FROM gate_events WHERE case_id IS NULL AND event_kind='gate_interception'",
            ).fetchone()[0]
        else:
            rows = db.execute("SELECT event_kind, rule_name FROM gate_events").fetchall()
            unscoped_cnt = 0
        bm25_cnt = sum(1 for kind, _ in rows if kind == "bm25_injection")
        gate_rules = sorted({rule for kind, rule in rows if kind == "gate_interception"})
        gate_cnt = sum(1 for kind, _ in rows if kind == "gate_interception")
        return {
            "auto_bm25_injections": bm25_cnt,
            "auto_gate_interceptions": gate_cnt,
            "unscoped_gate_interceptions": int(unscoped_cnt),
            "intercepted_rules": gate_rules,
        }
    except Exception:
        return empty
    finally:
        if db is not None:
            try:
                db.close()
            except Exception:
                pass


DEFAULT_WORK_ROOT = Path("D:/CodexSidecars/work")
_BILINGUAL_WORK_TERMS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("柔性膜", "套筒", "sleeved", "sleeve", "membrane"), ("sleeve", "sleeved", "triaxial", "dk06")),
    (("三轴", "围压", "triaxial", "confining"), ("triaxial", "sleeved", "softbonded")),
    (("巴西劈裂", "劈裂", "割理", "brazilian", "cleat", "uts"), ("brazilian", "cleat", "splitting")),
    (("冻融", "冻胀", "补水", "freeze", "thaw", "dk04"), ("freeze", "thaw", "twophase", "s03")),
    (("单轴", "uniaxial", "ucs"), ("ucs", "rocktesting", "mode_b")),
    (("拉拔", "锚索", "pullout"), ("pullout", "shearpull")),
)


def _expand_work_tokens(query_text: str) -> list[str]:
    """Expand Chinese/English simulation terms into normalized search tokens."""
    raw = (query_text or "").lower()
    tokens = [t for t in re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]{2,}", raw) if len(t) >= 2]
    expanded = list(dict.fromkeys(tokens))
    for triggers, additions in _BILINGUAL_WORK_TERMS:
        if any(tr in raw for tr in triggers):
            for add in additions:
                if add not in expanded:
                    expanded.append(add)
    return expanded


def scan_work_history_assets(
    query_text: str,
    *,
    work_root: Path | None = None,
    limit: int = 5,
) -> list[dict[str, str]]:
    """Fallback gate scanner across D:/CodexSidecars/work for proven historical scripts on error/search."""
    roots: list[Path] = []
    if work_root is not None:
        roots.append(Path(work_root))
    else:
        own_cases = Path(r"D:\CodexSidecars\itasca-mcp\own-library\cases")
        if own_cases.is_dir():
            roots.append(own_cases)
        wr = _cw_var("DEFAULT_WORK_ROOT", DEFAULT_WORK_ROOT)
        roots.append(wr if isinstance(wr, Path) else Path(wr))
    roots = [r for r in roots if r.is_dir()]
    if not roots:
        return []
    tokens = _expand_work_tokens(query_text)
    if not tokens:
        return []
    scored: list[tuple[int, dict[str, str]]] = []
    exts = {".p3dat", ".f3dat", ".dat", ".p3fis", ".py"}
    dirs: list[Path] = []
    for rt in roots:
        try:
            dirs.extend(sorted(p for p in rt.iterdir() if p.is_dir() and not p.name.startswith(".")))
        except OSError:
            continue
    for cdir in dirs[:40]:
        cname = cdir.name.lower()
        base_score = sum(2 for tok in tokens if tok in cname)
        search_dirs = [cdir]
        scripts_sub = cdir / "scripts"
        if scripts_sub.is_dir():
            search_dirs.append(scripts_sub)
        for sdir in search_dirs:
            try:
                files = sorted(f for f in sdir.iterdir() if f.is_file() and f.suffix.lower() in exts)
            except OSError:
                continue
            for fp in files[:20]:
                fname = fp.name.lower()
                fscore = base_score + sum(3 for tok in tokens if tok in fname)
                if fscore > 0:
                    scored.append((
                        fscore,
                        {
                            "case_dir": cdir.name,
                            "script": fp.name,
                            "path": fp.as_posix(),
                        },
                    ))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["path"]))
    seen: set[str] = set()
    out: list[dict[str, str]] = []
    for _sc, item in scored:
        if item["path"] not in seen:
            seen.add(item["path"])
            out.append(item)
            if len(out) >= limit:
                break
    return out


def _search_error_refs(query_text: str, limit: int = 3) -> list[dict]:
    """Query known error records without ever masking the primary failure."""
    cleaned = re.sub(r"[_/\\.\-]+", " ", query_text or "").strip()
    if not cleaned:
        return []
    try:
        from ..errors import search_errors

        res = search_errors(cleaned[:160], limit=limit)
        return list(res.get("results") or [])[:limit]
    except Exception:
        return []


def reserve(case: str, figures: list[tuple[str, str]], state: Path | None = None, *, consume: bool = True, reviewed_pins: dict | None = None, single_repair: dict | None = None) -> list[dict]:
    """Commit all reservations atomically BEFORE any bridge connection/submission.

    A failed or uncertain submission consumes a hop; it is never auto-refunded.
    Snapshot content defines the base generation. Only a separately recorded
    authorization can select the single repair budget; dispatch cannot create it.
    """
    state = state or _cw_var('STATE', STATE)
    state.parent.mkdir(parents=True, exist_ok=True)
    bm25_query = " ".join([case, *(fig for fig, _ in figures)])
    bm25_refs = _bm25_top3_references(bm25_query, limit=3)
    with sqlite3.connect(state, timeout=30) as db:
        db.execute("PRAGMA journal_mode=WAL;")
        db.execute("PRAGMA busy_timeout=5000;")
        db.execute("CREATE TABLE IF NOT EXISTS attempts (case_id TEXT, figure TEXT, generation TEXT, hops INTEGER NOT NULL, PRIMARY KEY(case_id,figure,generation))")
        _repair_schema(db)
        db.execute("BEGIN IMMEDIATE")
        repair = db.execute("SELECT repair_id, figures, reviewed_pins, authorization_ref FROM repair_authorizations WHERE case_id=?", (case,)).fetchone() if reviewed_pins is not None else None
        if repair:
            mismatch = _repair_mismatch(repair, figures, reviewed_pins)
            if mismatch:
                raise WorkflowError(_repair_mismatch_message(case, mismatch))
        rows = []
        for figure, snapshot in figures:
            generation = snapshot + ":repair:" + repair[0] if repair else snapshot
            row = db.execute("SELECT hops FROM attempts WHERE case_id=? AND figure=? AND generation=?", (case, figure, generation)).fetchone()
            hops = row[0] if row else 0
            repair_limit = 2
            if single_repair:
                if (repair or single_repair.get("case") != case or single_repair.get("figure") != figure
                        or single_repair.get("generation") != generation or not single_repair.get("authorization_ref")
                        or not (single_repair.get("failed_task_id") or single_repair.get("rejected_task_id")) or hops < 2):
                    raise WorkflowError("Single repair does not match this exhausted original snapshot budget")
                repair_limit = 3
            if hops >= repair_limit:
                raise WorkflowError(f"TTL=2: third hop blocked for {case}/{figure}; snapshot={generation}")
            reservation = {"figure": figure, "generation": generation, "hop": hops + 1, "bm25_references": bm25_refs}
            if single_repair:
                reservation.update(repair_authorization_ref=single_repair["authorization_ref"],
                                   single_repair=True,
                                   repair_id=single_repair["repair_id"])
                task_field = "failed_task_id" if single_repair.get("failed_task_id") else "rejected_task_id"
                reservation[task_field] = single_repair[task_field]
            if repair:
                reservation.update(snapshot=snapshot, repair_id=repair[0], authorization_ref=repair[3])
            rows.append(reservation)
        for row in rows if consume else []:
            db.execute("INSERT INTO attempts VALUES (?,?,?,?) ON CONFLICT(case_id,figure,generation) DO UPDATE SET hops=excluded.hops", (case, row["figure"], row["generation"], row["hop"]))
        return rows




def guard_execution(func):
    signature = inspect.signature(func)

    @functools.wraps(func)
    async def wrapped(*args, **kwargs):
        bound = signature.bind(*args, **kwargs)
        try:
            from .dual_host_lock import DualHostLockConflict, assert_host_lock_available
            assert_host_lock_available(scope=func.__name__)
            from .preflight_gate import preflight as _pf
            admission = _cw_call('preflight', _pf, entry_script=bound.arguments.get("entry_script"), code=bound.arguments.get("code"))
        except (DualHostLockConflict, OSError, ValueError, SyntaxError, sqlite3.Error) as exc:
            message = str(exc)
            err_q = f"{bound.arguments.get('entry_script') or ''} {message}"
            work_assets = scan_work_history_assets(err_q)
            return build_error(
                "case_workflow_rejected",
                message,
                {
                    "dispatched": False,
                    # The gate used to answer all thirteen rejection reasons with
                    # {"dispatched": False} alone, so a pin drift and an exhausted
                    # render budget looked identical to the caller. Each branch now
                    # names the file or the authorization the caller must obtain.
                    "next_actions": next_action_for_workflow(message),
                    "error_references": _search_error_refs(message),
                    "work_history_assets": work_assets,
                },
            )
        try:
            result = await func(*args, **kwargs)
        except Exception as exc:
            err_refs = _search_error_refs(str(exc))
            work_assets = scan_work_history_assets(f"{bound.arguments.get('entry_script') or ''} {exc}")
            if err_refs and hasattr(exc, "add_note"):
                exc.add_note(f"search_errors: {json.dumps(err_refs, ensure_ascii=False)}")
            if work_assets and hasattr(exc, "add_note"):
                exc.add_note(f"work_history_assets: {json.dumps(work_assets, ensure_ascii=False)}")
            raise
        if isinstance(result, dict) and not result.get("ok"):
            err_block = result.get("error") or {}
            err_msg = str(err_block.get("message") or "")
            err_refs = _search_error_refs(err_msg)
            work_assets = scan_work_history_assets(f"{bound.arguments.get('entry_script') or ''} {err_msg}")
            if isinstance(err_block, dict):
                if err_refs:
                    err_block.setdefault("details", {})["error_references"] = err_refs
                if work_assets:
                    err_block.setdefault("details", {})["work_history_assets"] = work_assets
        if admission:
            target = result["data"] if result.get("ok") else result["error"].setdefault("details", {})
            target["case_workflow"] = admission
        return result

    return wrapped


def write_hybrid_progress(
    directory: Path,
    *,
    stage: str,
    sav_path: str | None = None,
    export_path: str | None = None,
    detail: str | None = None,
    extra: dict | None = None,
) -> Path:
    """Persist structured hybrid Console->SAV->GUI pipeline progress to progress.json."""
    import time as _time

    target_dir = Path(directory)
    target_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "pipeline": "console_sav_gui",
        "stage": stage,
        "sav_path": sav_path,
        "export_path": export_path,
        "detail": detail,
        "updated_at": _time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "extra": extra or {},
    }
    out = target_dir / "progress.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def build_hybrid_postsolve_commands(
    sav_path: str,
    *,
    plot_name: str = "MCP Live Model",
    preset: str | None = "3cloud",
    export_path: str | None = None,
    width: int = 2400,
    height: int = 1600,
    mode_b_kwargs: dict | None = None,
) -> list[str]:
    """Build native commands to restore a headless Console .sav in GUI and plot/export."""
    if not isinstance(sav_path, str) or not sav_path.strip() or any(c in sav_path for c in "'\"\r\n;"):
        raise WorkflowError("Unsafe or empty sav_path for hybrid post-solve plotting")
    sav = Path(sav_path)
    if sav.suffix.lower() != ".sav":
        raise WorkflowError("Hybrid post-solve plotting requires a .sav file")
    if not isinstance(plot_name, str) or not plot_name.strip() or any(c in plot_name for c in "'\"\r\n;"):
        raise WorkflowError("Unsafe plot_name for hybrid post-solve plotting")
    cmds = [f"model restore '{sav.as_posix()}'"]
    if preset == "3cloud":
        import importlib
        from .. import gui_plot
        importlib.reload(gui_plot)

        cmds.extend(gui_plot.build_live_3cloud_commands(plot_name=plot_name))
    elif preset == "mode_b":
        import importlib
        from .. import gui_plot
        importlib.reload(gui_plot)

        cmds.extend(gui_plot.build_mode_b_commands(plot_name=plot_name, **(mode_b_kwargs or {})))
    else:
        cmds.extend([f"plot '{plot_name}' current", f"plot '{plot_name}' show"])
    if export_path is not None:
        if not isinstance(export_path, str) or not export_path.strip() or any(c in export_path for c in "'\"\r\n;"):
            raise WorkflowError("Unsafe export_path for hybrid post-solve plotting")
        cmds.append(
            f"plot '{plot_name}' export bitmap filename '{Path(export_path).as_posix()}' size {int(width)} {int(height)}"
        )
    return cmds


def check_staged_assert_gate(script_text: str) -> None:
    """P9 gate: multi-stage scripts (>=2 model solve) must assert intermediate invariants."""
    solves = len(re.findall(r"\bmodel\s+solve\b", script_text, re.I))
    if solves >= 2 and not re.search(r"\bassert\b", script_text):
        raise WorkflowError(
            "P9 staged assert gate: multi-stage scripts (>=2 model solve) must include assert checks between stages."
        )


DEFAULT_SOLO_THREADS = 16
DEFAULT_BATCH_THREADS = 8


def recommend_threads(mode: str = "solo") -> int:
    """Return measured i9-13900K thread sweet spot (16 solo inflection, 8 per batch worker)."""
    return DEFAULT_BATCH_THREADS if (mode or "").strip().lower() == "batch" else DEFAULT_SOLO_THREADS


def inject_program_threads(commands: str, threads: int = 8) -> str:
    """Prepend 'program threads <N>' when absent so i9-13900K cores are locked cleanly."""
    if re.search(r"\bprogram\s+threads\b", commands, re.I):
        return commands
    return f"program threads {int(threads)}\n" + commands
