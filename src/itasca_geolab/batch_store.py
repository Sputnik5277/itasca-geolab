"""Schema2 index transactions. No constructor IO, MCP entry point or source IO.

Authorization is a trusted-caller execution gate, NOT user authentication.
All writers must share lock_factory and call recover_pending_locked before
writing. Backups are evidence only: recovery never restores a whole index.
File fsync + atomic replace cover process failures; power-loss durability of
directory entries depends on the host filesystem (especially on Windows).
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
import uuid

from . import batch_plan as bp
from . import config

JOURNAL_SCHEMA = "itasca-production-batch/2"
DERIVED_ROOT_FIELDS = ("collections", "generated_at", "_batch_revision", "_batch_record_revisions")


class RecoveryConflict(RuntimeError):
    """Ambiguous pending transaction; every cooperating writer must stop."""


def _path(value):
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts or str(value).startswith(("\\\\", "//")):
        raise ValueError("absolute local paths required")
    bp._plain_path(path)
    return path.resolve()


def _paths(index_path, state_dir):
    index, state = _path(index_path), _path(state_dir)
    if index == state or bp._under(index, state):
        raise ValueError("index must be outside transaction state")
    if any(bp._under(state, Path(root).resolve()) for root in config.APPROVED_ROOTS):
        raise ValueError("transaction state must be outside scanned roots")
    return index, state


def _decode(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result
    return bp._json(json.loads(raw.decode("utf-8-sig"), object_pairs_hook=pairs))


def _read_index(path):
    raw = path.read_bytes()
    doc = bp._document(_decode(raw))
    if doc.get("schema_version") != "2.0":
        raise ValueError("existing schema_version 2.0 index required")
    revision = doc.get("_batch_revision", 0)
    if type(revision) is not int or revision < 0:
        raise ValueError("invalid _batch_revision")
    revisions = doc.get("_batch_record_revisions", {})
    if (type(revisions) is not dict
            or any(type(key) is not str or not key.strip() or type(value) is not int
                   or not 0 <= value <= revision for key, value in revisions.items())):
        raise ValueError("invalid _batch_record_revisions")
    return raw, doc


def _bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def _file_digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _sync_dir(path):
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _atomic_replace(path, raw):
    # Intentionally retain a failed temporary file as fault evidence.
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    with os.fdopen(fd, "wb") as handle:
        handle.write(raw)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)
    _sync_dir(path.parent)


def _seal(journal):
    value = dict(journal)
    value.pop("journal_digest", None)
    value["journal_digest"] = bp._digest(value)
    return value


def _save_journal(path, journal):
    terminal = journal["status"] in {"committed", "aborted"}
    if terminal:
        _archive_destination(path)  # reject collisions before replacing root
    _atomic_replace(path, _bytes(_seal(journal)))
    if terminal:
        _archive_terminal(path, journal)


def _archive_destination(path):
    archive = path.parent / "archive"
    bp._plain_path(archive)
    destination = archive / path.name
    bp._plain_path(destination)
    if destination.exists():
        raise RecoveryConflict(f"root/archive journal name collision: {path.name}")
    return destination


def _archive_terminal(path, journal=None):
    """Caller holds shared lock and has validated terminal status; move bytes.

    The journal's exact-before backup goes with it. `_recover_locked` walks
    `_journals(..., include_archived=False)`, so a backup whose journal has been
    archived can never be read again - keeping it was pure leakage. Measured on
    2026-11-09: eleven such orphans, 1.1 GB each, 8.7 GB total, the oldest from
    2026-10-31. The earlier version said "no backup removal" because removing it
    was not needed for correctness; nobody noticed it was never removed at all.

    `journal` is optional only so a caller that cannot decode one keeps working;
    every caller in this module has it.
    """
    destination = _archive_destination(path)
    destination.parent.mkdir(exist_ok=True)
    # Same-filesystem atomic rename; no decode or serialization.
    os.replace(path, destination)
    _sync_dir(destination.parent)
    _sync_dir(path.parent)
    if journal is not None:
        name = (journal.get("backup") or {}).get("file")
        if name:
            backup = path.parent / name
            # Never follow a path out of the state directory, and never delete
            # anything unless it is the file this journal actually names.
            if backup.parent == path.parent:
                backup.unlink(missing_ok=True)


def _journals(index, state, include_archived=True):
    """Fully validate selected journals; the writer barrier passes False.

    Archive lookups retain historical idempotency. Root/archive same-name files
    always conflict, even if equal; neither copy is overwritten or discarded.
    """
    if not state.exists():
        return []
    results = []
    try:
        paths = sorted(state.glob("txn-*.json"))
        for path in paths:
            _archive_destination(path)
        if include_archived:
            archive = state / "archive"
            bp._plain_path(archive)
            paths += sorted(archive.glob("txn-*.json"))
        for path in paths:
            bp._plain_path(path)
            journal = _decode(path.read_bytes())
            if (journal != _seal(journal) or journal["schema"] != JOURNAL_SCHEMA
                    or journal["index_path"] != str(index)
                    or journal["status"] not in {"prepared", "committed", "aborted"}
                    or journal["operation"] not in {"apply", "rollback"}):
                raise ValueError("invalid journal identity/status")
            plan = bp._validate_plan(journal["plan"])
            if (journal["batch_id"] != plan["manifest"]["batch_id"]
                    or journal["plan_id"] != plan["plan_id"]
                    or not isinstance(journal["scope"], list)):
                raise ValueError("invalid journal plan binding")
            bp._identifier(journal["idempotency_key"])
            if (journal["operation"] == "apply"
                    and journal["idempotency_key"] != plan["manifest"]["idempotency_key"]):
                raise ValueError("invalid apply key binding")
            expected = [{"id": row["id"], "before": row["before"], "after": row["after"]}
                        for row in plan["diff"] if row["action"] != "unchanged"]
            if journal["operation"] == "rollback":
                expected = [{"id": row["id"], "before": row["after"], "after": row["before"]}
                            for row in expected]
            if journal["scope"] != expected:
                raise ValueError("journal scope differs from validated plan")
            scope_ids = {row["id"] for row in expected}
            for side in ("before", "after"):
                revisions = journal[f"{side}_record_revisions"]
                generation = journal["root_metadata_changes"]["_batch_revision"][side] or 0
                if (type(revisions) is not dict or revisions.keys() != scope_ids
                        or any(type(value) is not int or not 0 <= value <= generation
                               for value in revisions.values())):
                    raise ValueError("invalid journal record revisions")
            if any(value != journal["root_metadata_changes"]["_batch_revision"]["after"]
                   for value in journal["after_record_revisions"].values()):
                raise ValueError("journal revisions differ from transaction generation")
            if path.parent != state and journal["status"] == "prepared":
                raise ValueError("prepared journal must stay in active state root")
            results.append((path, journal))
    except (ValueError, KeyError, TypeError, OSError) as exc:
        raise RecoveryConflict(f"unreadable/inconsistent transaction journal: {exc}") from exc
    return results


def _authorize(batch_id, plan_id, authorization, required=True):
    if required and (not isinstance(authorization, dict)
                     or authorization.get("batch_id") != batch_id
                     or authorization.get("plan_id") != plan_id):
        raise PermissionError("explicit matching batch_id and plan_id authorization required")


def _matches(doc, scope, side, revisions=None):
    records = bp._records(doc["entries"])
    return all(bp._fingerprint(records.get(row["id"])) == bp._fingerprint(row[side])
               and (revisions is None or doc.get("_batch_record_revisions", {}).get(row["id"], 0)
                    == revisions[row["id"]])
               for row in scope)


def _recover_locked(index, state, authorization=None, required=False):
    journals = _journals(index, state, include_archived=False)
    pending = [(path, j) for path, j in journals if j["status"] == "prepared"]
    if len(pending) > 1:
        raise RecoveryConflict("multiple pending transactions for one index")
    # Preflight all authorization and scope decisions before any journal writes.
    decisions = []
    for _, journal in journals:
        _authorize(journal["batch_id"], journal["plan_id"], authorization, required)
    for path, journal in pending:
        try:
            raw, doc = _read_index(index)
        except (ValueError, OSError) as exc:
            raise RecoveryConflict("cannot read pending transaction index") from exc
        before = _matches(doc, journal["scope"], "before", journal["before_record_revisions"])
        after = _matches(doc, journal["scope"], "after", journal["after_record_revisions"])
        if before and after:
            # Empty/no-op scope is disambiguated by the exact index fingerprint.
            after = _file_digest(raw) == journal["after_file_digest"]
            before = _file_digest(raw) == journal["before_file_digest"]
        if after:
            status = "committed"
        elif before:
            status = "aborted"
        else:
            raise RecoveryConflict(f"scope changed/mixed: {journal['transaction_id']}")
        backup = state / journal["backup"]["file"]
        try:
            bp._plain_path(backup)
            backup_ok = backup.parent == state and _file_digest(backup.read_bytes()) == journal["before_file_digest"]
        except (OSError, ValueError):
            backup_ok = False
        if not backup_ok:
            raise RecoveryConflict("missing or inconsistent exact-before backup")
        decisions.append((path, journal, status))
    results = []
    # Old schema2 terminal roots and crashes after terminal-save are already
    # validated above. Preserve their exact bytes rather than reserializing.
    for path, journal in journals:
        if journal["status"] != "prepared":
            _archive_terminal(path, journal)
            results.append(_receipt(journal))
    for path, journal, status in decisions:
        journal["status"] = status
        journal["recovery"] = "scope_all_after" if status == "committed" else "scope_all_before_retry_same_plan"
        _save_journal(path, journal)
        results.append(_receipt(journal))
    return results


def recover_pending_locked(index_path, state_dir):
    """Trusted writer barrier. Caller ALREADY owns the shared index lock.

    Never acquires a lock or creates an absent state directory. May finalize
    active root journals only (including archiving validated terminal roots);
    never opens archived history or replaces an index. Ambiguity raises RecoveryConflict.
    Public store.recover additionally requires explicit plan authorization.
    """
    index, state = _paths(index_path, state_dir)
    return _recover_locked(index, state)


def _receipt(journal):
    return {key: journal[key] for key in (
        "status", "operation", "batch_id", "plan_id", "idempotency_key", "transaction_id"
    )} | {"root_metadata_changes": journal["root_metadata_changes"],
         "changed_ids": [row["id"] for row in journal["scope"] if row["before"] != row["after"]]}


class ProductionBatchStore:
    def __init__(self, index_path, state_dir, lock_factory, cache_invalidator=None,
                 authorization_required=True):
        self.index_path, self.state_dir = _paths(index_path, state_dir)
        if not authorization_required and self.index_path == Path(config.INDEX_PATH).resolve():
            raise ValueError("authorization cannot be disabled for the production index")
        if not callable(lock_factory):
            raise TypeError("lock_factory must return the shared index lock context")
        self.lock_factory = lock_factory
        self.cache_invalidator = cache_invalidator
        self.authorization_required = authorization_required

    def _invalidate(self):
        if self.cache_invalidator is not None:
            self.cache_invalidator()

    def _recover(self, authorization):
        result = _recover_locked(self.index_path, self.state_dir, authorization,
                                 self.authorization_required)
        if result:
            self._invalidate()
        return result

    def recover(self, authorization=None):
        # Missing auth must not even enter a potentially side-effecting lock.
        journals = _journals(self.index_path, self.state_dir)
        if self.authorization_required:
            if (not isinstance(authorization, dict)
                    or not isinstance(authorization.get("batch_id"), str)
                    or not authorization["batch_id"].strip()
                    or not isinstance(authorization.get("plan_id"), str)
                    or not authorization["plan_id"].strip()):
                raise PermissionError("explicit plan authorization required")
            if journals and not any(j["batch_id"] == authorization["batch_id"]
                                    and j["plan_id"] == authorization["plan_id"] for _, j in journals):
                raise PermissionError("authorization does not match a recorded plan")
            for path, journal in journals:
                if path.parent == self.state_dir:
                    _authorize(journal["batch_id"], journal["plan_id"], authorization)
        with self.lock_factory():
            result = self._recover(authorization)
            # A crash just after journal-commit can precede the original hook.
            if not result and journals:
                self._invalidate()
            return result

    def apply(self, plan, authorization=None):
        plan = bp._validate_plan(plan)
        manifest = plan["manifest"]
        _authorize(manifest["batch_id"], plan["plan_id"], authorization, self.authorization_required)
        with self.lock_factory():
            self._recover(authorization)
            journals = _journals(self.index_path, self.state_dir)
            for _, journal in journals:
                if (journal["idempotency_key"] == manifest["idempotency_key"]
                        and journal["operation"] != "apply"):
                    raise ValueError("idempotency key reused for different operation")
                if journal["operation"] != "apply":
                    continue
                same_key = journal["idempotency_key"] == manifest["idempotency_key"]
                same_batch = journal["batch_id"] == manifest["batch_id"]
                if same_key or same_batch:
                    if (not same_key or not same_batch
                            or journal["plan"]["intent_digest"] != plan["intent_digest"]):
                        raise ValueError("batch/key reused for different plan intent")
                    if journal["status"] == "committed":
                        rolled = any(j["operation"] == "rollback" and j["batch_id"] == manifest["batch_id"]
                                     and j["status"] == "committed" for _, j in journals)
                        return _receipt(journal) | {"idempotent": True, "rolled_back": rolled}
            scope = [{"id": r["id"], "before": r["before"], "after": r["after"]}
                     for r in plan["diff"] if r["action"] != "unchanged"]
            return self._execute(plan, "apply", manifest["idempotency_key"], scope)

    def rollback(self, batch_id, idempotency_key, authorization=None):
        if self.authorization_required and not isinstance(authorization, dict):
            raise PermissionError("explicit plan authorization required")
        bp._identifier(batch_id)
        bp._identifier(idempotency_key)
        # Read-only lookup before acquiring the shared lock, then repeat under lock.
        journals = _journals(self.index_path, self.state_dir)
        original = next((j for _, j in journals if j["operation"] == "apply" and j["batch_id"] == batch_id
                         and j["status"] == "committed"), None)
        if original is None:
            raise ValueError("no committed batch to rollback; recover first if pending")
        _authorize(batch_id, original["plan_id"], authorization, self.authorization_required)
        with self.lock_factory():
            self._recover(authorization)
            journals = _journals(self.index_path, self.state_dir)
            for _, j in journals:
                if j["idempotency_key"] == idempotency_key:
                    if j["operation"] != "rollback" or j["batch_id"] != batch_id:
                        raise ValueError("idempotency key reused for different intent")
                if j["operation"] == "rollback" and j["batch_id"] == batch_id and j["status"] == "committed":
                    if j["idempotency_key"] != idempotency_key:
                        raise ValueError("batch already rolled back under another key")
                    return _receipt(j) | {"idempotent": True}
            scope = [{"id": r["id"], "before": r["after"], "after": r["before"]}
                     for r in original["scope"]]
            return self._execute(original["plan"], "rollback", idempotency_key, scope,
                                 original["after_record_revisions"])

    def _execute(self, plan, operation, key, scope, expected_revisions=None):
        index, state = _paths(self.index_path, self.state_dir)
        raw, before = _read_index(index)
        preconditions = plan["diff"] if operation == "apply" else scope
        if not _matches(before, preconditions, "before", expected_revisions):
            raise RecoveryConflict(f"{operation} scope precondition changed")
        replacements = {row["id"]: row["after"] for row in scope}
        after = bp._json(before)
        after["entries"] = [replacements.pop(r["id"], r) for r in before["entries"]]
        after["entries"] = [r for r in after["entries"] if r is not None]
        after["entries"].extend(r for r in replacements.values() if r is not None)
        after["collections"] = dict(Counter(str(r.get("collection") or "unknown") for r in after["entries"]))
        after["generated_at"] = datetime.now(timezone.utc).isoformat()
        after["_batch_revision"] = before.get("_batch_revision", 0) + 1
        before_revisions = {row["id"]: before.get("_batch_record_revisions", {}).get(row["id"], 0)
                            for row in scope}
        after_revisions = {row["id"]: after["_batch_revision"] for row in scope}
        # Retain deletion tombstones and all batch-external record generations.
        after["_batch_record_revisions"] = {**before.get("_batch_record_revisions", {}), **after_revisions}
        after_raw = _bytes(after)
        transaction_id = uuid.uuid4().hex
        backup_name = f"before-{transaction_id}.json"
        journal = dict(schema=JOURNAL_SCHEMA, transaction_id=transaction_id,
                       index_path=str(index), operation=operation, status="prepared",
                       batch_id=plan["manifest"]["batch_id"], plan_id=plan["plan_id"],
                       idempotency_key=key, plan=plan, scope=scope,
                       before_record_revisions=before_revisions, after_record_revisions=after_revisions,
                       before_file_digest=_file_digest(raw), after_file_digest=_file_digest(after_raw),
                       before_scope_fingerprint=bp._digest([{ "id": r["id"], "record": r["before"]} for r in scope]),
                       after_scope_fingerprint=bp._digest([{ "id": r["id"], "record": r["after"]} for r in scope]),
                       before_root_fingerprint=bp._digest({k: v for k, v in before.items() if k != "entries"}),
                       after_root_fingerprint=bp._digest({k: v for k, v in after.items() if k != "entries"}),
                       backup={"file": backup_name, "index_path": str(index), "digest": _file_digest(raw)},
                       root_metadata_changes={k: {"before": before.get(k), "after": after[k]} for k in DERIVED_ROOT_FIELDS})
        state.mkdir(parents=True, exist_ok=True)
        _atomic_replace(state / backup_name, raw)
        journal_path = state / f"txn-{transaction_id}.json"
        _save_journal(journal_path, journal)
        if index.read_bytes() != raw:
            raise RecoveryConflict("index changed despite shared lock; refusing replacement")
        _atomic_replace(index, after_raw)
        _, current = _read_index(index)
        if not _matches(current, scope, "after", after_revisions):
            raise RecoveryConflict("target scope changed before commit acknowledgement")
        journal["status"] = "committed"
        _save_journal(journal_path, journal)
        self._invalidate()
        return _receipt(journal)
