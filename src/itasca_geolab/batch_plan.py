"""P2-A pure plans and a deliberately isolated, single-state-file backend.

No production index IO, reindexing, MCP registration or source-file access.
``initialize`` marks an empty scratch directory; subsequent operations require
that marker. This is NOT a transaction coordinator for production files.
Plan hashes detect inconsistent edits, not authenticate an untrusted author.
"""
from __future__ import annotations

from contextlib import contextmanager
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import tempfile
import time
import uuid

from . import config

PLAN_SCHEMA = "itasca-p2a-plan/1"
STATE_SCHEMA = "itasca-p2a-state/1"
MARKER_NAME = ".itasca-p2a-isolated"
MARKER_CONTENT = "itasca-p2a-isolated/1\n"


def _json(value):
    """Detach strict JSON values; reject coercions, nonfinite numbers and cycles."""
    active = set()

    def check(item):
        kind = type(item)
        if item is None or kind in (str, bool, int):
            return
        if kind is float and math.isfinite(item):
            return
        if kind not in (dict, list) or id(item) in active:
            raise ValueError("expected finite, acyclic JSON values")
        active.add(id(item))
        if kind is dict:
            for key, child in item.items():
                if type(key) is not str:
                    raise ValueError("JSON object keys must be strings")
                check(child)
        else:
            for child in item:
                check(child)
        active.remove(id(item))

    try:
        check(value)
        return json.loads(_canonical(value))
    except (RecursionError, UnicodeError, OverflowError) as exc:
        raise ValueError("invalid JSON") from exc


def _canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def _digest(value):
    return hashlib.sha256(_canonical(value).encode("ascii")).hexdigest()


def _identifier(value):
    if type(value) is not str or not value.strip():
        raise ValueError("IDs and keys must be nonempty strings")
    return value


def _ids(values):
    if type(values) is not list:
        raise ValueError("IDs must be a list of strings")
    for value in values:
        _identifier(value)
    if len(set(values)) != len(values):
        raise ValueError("duplicate ID")
    return sorted(values)


def _records(values):
    if type(values) is not list:
        raise ValueError("entries/candidates must be a list")
    result = {}
    for record in values:
        if type(record) is not dict:
            raise ValueError("record must be a JSON object with id")
        entry_id = _identifier(record.get("id"))
        if entry_id in result:
            raise ValueError("duplicate record ID")
        result[entry_id] = record
    return result


def _document(value):
    document = _json(value)
    if type(document) is not dict or "entries" not in document:
        raise ValueError("index document must be an object with entries")
    _records(document["entries"])
    return document


def _fingerprint(record):
    return _digest({"exists": record is not None, "record": record})


def plan_batch(base_document, manifest, candidates):
    """Return a detached deterministic plan; missing candidates never delete.

    Manifest has batch_id, idempotency_key, allowed_ids and optional delete_ids.
    diff covers only explicit candidates/deletions, sorted by id. None denotes
    absence in before/after. expected_before is a SHA-256 presence+record hash.
    intent_digest hashes just sorted desired records/absences, independent of
    the base, key, batch and whether a candidate is an add/update/unchanged.
    """
    base = _records(_document(base_document)["entries"])
    manifest = _json(manifest)
    if type(manifest) is not dict or not {
        "batch_id", "idempotency_key", "allowed_ids"
    } <= manifest.keys() or manifest.keys() - {
        "batch_id", "idempotency_key", "allowed_ids", "delete_ids"
    }:
        raise ValueError("invalid manifest fields")
    manifest = {
        "batch_id": _identifier(manifest["batch_id"]),
        "idempotency_key": _identifier(manifest["idempotency_key"]),
        "allowed_ids": _ids(manifest["allowed_ids"]),
        "delete_ids": _ids(manifest.get("delete_ids", [])),
    }
    records = _records(_json(candidates))
    deletes = set(manifest["delete_ids"])
    if deletes & records.keys():
        raise ValueError("an ID cannot be both candidate and deletion")
    if (deletes | records.keys()) - set(manifest["allowed_ids"]):
        raise ValueError("undeclared ID outside allowed_ids")
    diff = []
    for entry_id in sorted(deletes | records.keys()):
        before, after = base.get(entry_id), records.get(entry_id)
        if _fingerprint(before) == _fingerprint(after):
            action = "unchanged"
        elif after is None:
            action = "delete"
        elif before is None:
            action = "add"
        else:
            action = "update"
        diff.append(dict(id=entry_id, action=action, before=before, after=after,
                         expected_before=_fingerprint(before)))
    plan = dict(schema_version=PLAN_SCHEMA, manifest=manifest,
                candidates=[records[key] for key in sorted(records)], diff=diff,
                intent_digest=_digest([{"id": row["id"], "after": row["after"]}
                                       for row in diff]))
    plan["plan_id"] = _digest(plan)
    return plan


def _validate_plan(value):
    plan = _json(value)
    try:
        before = [row["before"] for row in plan["diff"] if row["before"] is not None]
        rebuilt = plan_batch({"entries": before}, plan["manifest"], plan["candidates"])
        if _canonical(plan) != _canonical(rebuilt):
            raise ValueError("plan integrity mismatch")
        return rebuilt
    except (KeyError, TypeError) as exc:
        raise ValueError("invalid plan structure") from exc


def _under(path, root):
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _plain_path(path):
    """Check every existing component, including Windows junction/reparse bits."""
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("symlink/junction/reparse paths are forbidden")
        if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
            raise ValueError("workspace requires ordinary directories/files")
        if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
            raise ValueError("hardlinked state/lock/marker is forbidden")


class IsolatedBatchStore:
    """Scratch-only index store. Pass a directory, never a state-file path.

    initialize accepts a new/empty directory below D:/CodexSidecars/work,
    D:/Codex待删除, or the OS temporary root, and writes the isolation marker.
    Lock files persist; OS byte/advisory locks are released on process death,
    so their existence alone is never interpreted as a stale owned lock.
    apply/rollback return conflict(reason=lock_timeout) on lock contention;
    initialize/snapshot raise TimeoutError. No locks are deleted or stolen.
    """

    def __init__(self, workspace, *, lock_timeout=5.0):
        raw = os.fspath(workspace)
        path = Path(raw)
        if (raw.startswith(("\\\\", "//")) or not path.is_absolute() or ".." in path.parts or "\x00" in raw
                or any(":" in part for part in path.parts[1:])):
            raise ValueError("workspace must be an absolute plain directory path")
        if path.suffix.casefold() in {".json", ".jsonl"} or path.name.casefold() in {"lock", ".lock"}:
            raise ValueError("pass a dedicated directory, not a file path")
        for part in path.parts[1:]:
            stem = part.split(".")[0].upper()
            if (part.rstrip(" .") != part or any(char in part for char in '<>"|?*')
                    or stem in {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
                    or stem in {f"COM{i}" for i in range(1, 10)}
                    or stem in {f"LPT{i}" for i in range(1, 10)}):
                raise ValueError("reserved or ambiguous workspace path")
        if type(lock_timeout) not in (int, float) or not math.isfinite(lock_timeout) or lock_timeout < 0:
            raise ValueError("invalid lock timeout")
        self.workspace = path
        self.lock_timeout = lock_timeout
        self._guard()

    @property
    def state_path(self):
        return self.workspace / "state.json"

    def _guard(self):
        path = self.workspace
        _plain_path(path)
        actual = path.resolve()
        protected = [config.BASE_DIR.parent,
                     Path("D:/CodexSidecars/itasca-mcp"), config.INDEX_PATH,
                     *config.APPROVED_ROOTS]
        for root in protected:
            root = Path(root).resolve()
            if _under(actual, root) or _under(root, actual):
                raise ValueError("workspace overlaps a production/protected root")
        scratch = (Path("D:/CodexSidecars/work"), Path("D:/Codex待删除"),
                   Path(tempfile.gettempdir()))
        if not any(actual != root.resolve() and _under(actual, root.resolve()) for root in scratch):
            raise ValueError("workspace must be in a nonproduction scratch root")
        if path.exists() and not path.is_dir():
            raise ValueError("workspace must be a directory")
        for name in (MARKER_NAME, "state.json", ".batch.lock"):
            child = path / name
            _plain_path(child)
            if child.exists() and not child.is_file():
                raise ValueError("marker/state/lock must be ordinary files")

    def _marked(self):
        self._guard()
        marker = self.workspace / MARKER_NAME
        if not marker.is_file() or marker.read_text(encoding="ascii") != MARKER_CONTENT:
            raise ValueError("workspace lacks the explicit P2-A isolation marker")

    @contextmanager
    def _lock(self):
        self._marked()
        path = self.workspace / ".batch.lock"
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        acquired = False
        try:
            self._marked()
            opened = os.fstat(descriptor)
            if (opened.st_dev, opened.st_ino) != (path.stat().st_dev, path.stat().st_ino):
                raise ValueError("lock file identity changed")
            deadline = time.monotonic() + self.lock_timeout
            while True:
                try:
                    os.lseek(descriptor, 0, os.SEEK_SET)
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    acquired = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("lock_timeout: existing lock not removed")
                    time.sleep(min(0.02, max(0, deadline - time.monotonic())))
            self._marked()
            yield
        finally:
            try:
                if acquired:
                    os.lseek(descriptor, 0, os.SEEK_SET)
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)

    def initialize(self, index_document):
        document = _document(index_document)
        self._guard()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self._guard()
        marker = self.workspace / MARKER_NAME
        if not marker.exists():
            if any(self.workspace.iterdir()):
                raise ValueError("initialize requires an empty scratch directory")
            try:
                with marker.open("x", encoding="ascii") as handle:
                    handle.write(MARKER_CONTENT)
            except FileExistsError:
                pass  # another initializer won; the lock decides state ownership
        with self._lock():
            if self.state_path.exists():
                raise ValueError("store already initialized; refusing replacement")
            self._write(dict(schema_version=STATE_SCHEMA, isolation=MARKER_CONTENT.strip(),
                             index=document, receipts={}, revision=0,
                             record_revisions={r["id"]: 0 for r in document["entries"]}))
        return {"status": "initialized", "revision": 0}

    def _read(self):
        self._marked()

        def object_pairs(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("duplicate JSON object key in state")
                result[key] = value
            return result

        try:
            with self.state_path.open(encoding="utf-8") as handle:
                state = _json(json.load(handle, object_pairs_hook=object_pairs))
            if (type(state) is not dict or state["schema_version"] != STATE_SCHEMA
                    or state["isolation"] != MARKER_CONTENT.strip()
                    or type(state["revision"]) is not int or state["revision"] < 0
                    or type(state["receipts"]) is not dict
                    or type(state["record_revisions"]) is not dict):
                raise ValueError("invalid isolated state schema")
            document = _document(state["index"])
            revisions = state["record_revisions"]
            if any(type(v) is not int or not 0 <= v <= state["revision"] for v in revisions.values()):
                raise ValueError("invalid record revisions")
            if set(_records(document["entries"])) - revisions.keys():
                raise ValueError("missing record revisions")
            for key, receipt in state["receipts"].items():
                plan = _validate_plan(receipt["plan"])
                changed = [row["id"] for row in plan["diff"] if row["action"] != "unchanged"]
                if (key != plan["manifest"]["idempotency_key"]
                        or receipt["batch_id"] != plan["manifest"]["batch_id"]
                        or receipt["intent_digest"] != plan["intent_digest"]
                        or receipt["status"] not in {"applied", "rolled_back"}
                        or receipt["entry_ids"] != changed
                        or set(receipt["applied_revisions"]) != set(changed)
                        or any(type(v) is not int or not 0 < v <= state["revision"]
                               for v in receipt["applied_revisions"].values())
                        or type(receipt["positions"]) is not dict
                        or set(receipt["positions"]) != {
                            row["id"] for row in plan["diff"]
                            if row["action"] != "unchanged" and row["before"] is not None}
                        or any(type(v) is not int or v < 0 for v in receipt["positions"].values())):
                    raise ValueError("invalid receipt")
            return state
        except (KeyError, TypeError, OSError, json.JSONDecodeError) as exc:
            raise ValueError("invalid or missing isolated state") from exc

    def _write(self, state):
        self._marked()
        temporary = self.workspace / (".state-" + uuid.uuid4().hex + ".tmp")
        # Exclusive create; a preexisting symlink can never be followed here.
        with temporary.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(_canonical(state))
            handle.flush()
            os.fsync(handle.fileno())
        self._marked()
        _plain_path(temporary)
        os.replace(temporary, self.state_path)  # sole commit point: index + receipt

    def snapshot(self):
        with self._lock():
            return copy.deepcopy(self._read()["index"])

    def apply(self, plan):
        plan = _validate_plan(plan)  # never trust caller-supplied diff or hashes
        try:
            with self._lock():
                state = self._read()
                manifest = plan["manifest"]
                key = manifest["idempotency_key"]
                receipt = state["receipts"].get(key)
                if receipt is not None:
                    if (receipt["intent_digest"] != plan["intent_digest"]
                            or receipt["batch_id"] != manifest["batch_id"]):
                        return dict(status="conflict", reason="idempotency_key_reused")
                    return dict(status=("already_applied" if receipt["status"] == "applied"
                                        else "rolled_back"), plan_id=receipt["plan"]["plan_id"])
                entries = state["index"]["entries"]
                current = _records(entries)
                conflicts = [row["id"] for row in plan["diff"]
                             if _fingerprint(current.get(row["id"])) != row["expected_before"]]
                if conflicts:
                    return dict(status="conflict", reason="before_mismatch", entry_ids=conflicts)
                changed = [row for row in plan["diff"] if row["action"] != "unchanged"]
                changes = {row["id"]: row["after"] for row in changed}
                positions = {row["id"]: i for i, row in enumerate(entries) if row["id"] in changes}
                state["index"]["entries"] = [changes.get(row["id"], row) for row in entries
                                              if row["id"] not in changes or changes[row["id"]] is not None]
                state["index"]["entries"].extend(row["after"] for row in changed
                                                  if row["after"] is not None and row["id"] not in current)
                state["revision"] += 1
                applied_revisions = {row["id"]: state["revision"] for row in changed}
                state["record_revisions"].update(applied_revisions)
                state["receipts"][key] = dict(
                    batch_id=manifest["batch_id"], intent_digest=plan["intent_digest"],
                    status="applied", plan=plan, entry_ids=list(changes),
                    applied_revisions=applied_revisions, positions=positions)
                self._write(state)
                return dict(status="applied", plan_id=plan["plan_id"],
                            entry_ids=list(changes), revision=state["revision"])
        except TimeoutError:
            return dict(status="conflict", reason="lock_timeout")

    def rollback(self, batch_id, idempotency_key):
        _identifier(batch_id)
        _identifier(idempotency_key)
        try:
            with self._lock():
                state = self._read()
                receipt = state["receipts"].get(idempotency_key)
                if receipt is None:
                    return dict(status="not_found")
                if receipt["batch_id"] != batch_id:
                    return dict(status="conflict", reason="batch_id_mismatch")
                if receipt["status"] == "rolled_back":
                    return dict(status="already_rolled_back")
                current = _records(state["index"]["entries"])
                changed = [row for row in receipt["plan"]["diff"] if row["action"] != "unchanged"]
                conflicts = [row["id"] for row in changed
                             if (_fingerprint(current.get(row["id"])) != _fingerprint(row["after"])
                                 or state["record_revisions"].get(row["id"])
                                 != receipt["applied_revisions"][row["id"]])]
                if conflicts:
                    return dict(status="conflict", reason="subsequent_record_change", entry_ids=conflicts)
                changes = {row["id"]: row["before"] for row in changed}
                entries = [changes.get(row["id"], row) for row in state["index"]["entries"]
                           if row["id"] not in changes or changes[row["id"]] is not None]
                deleted = [row for row in changed if row["action"] == "delete"]
                for row in sorted(deleted, key=lambda row: receipt["positions"][row["id"]]):
                    entries.insert(min(receipt["positions"][row["id"]], len(entries)), row["before"])
                state["index"]["entries"] = entries
                state["revision"] += 1
                state["record_revisions"].update({row["id"]: state["revision"] for row in changed})
                receipt["status"] = "rolled_back"
                receipt["rollback_revision"] = state["revision"]
                self._write(state)
                return dict(status="rolled_back", entry_ids=list(changes), revision=state["revision"])
        except TimeoutError:
            return dict(status="conflict", reason="lock_timeout")
