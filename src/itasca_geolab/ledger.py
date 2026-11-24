"""Lazy, local-only SQLite event storage for the E1 observation ledger.

This module never sends or replays execution requests. Storage failures belong
to the caller's audit policy and are deliberately allowed to propagate.
"""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import time
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from typing import Any
from uuid import UUID

_DEFAULT_ROOT = "D:/CodexSidecars/itasca-mcp/local-overlay/history/ledger"
_DATABASE_NAME = "e1-ledger.sqlite3"
_SCHEMA_VERSION = 1
_EVENT_FIELDS = (
    "event_id",
    "execution_id",
    "process_instance_id",
    "session_id",
    "endpoint_key",
    "event_type",
    "occurred_at",
)


class EventConflictError(ValueError):
    """An event ID was reused with different persistent content."""


def data_root() -> Path:
    """Read the current override without touching the filesystem."""
    return Path(os.environ.get("ITASCA_E1_TEST_ROOT", _DEFAULT_ROOT))


def _checked_stat(path: Path) -> os.stat_result | None:
    try:
        result = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(result.st_mode) or getattr(result, "st_file_attributes", 0) & 0x400:
        raise ValueError("E1 storage cannot traverse symlinks, junctions or reparse points")
    return result


def validate_storage_root(root: Path, *, create: bool = False) -> Path:
    """Validate a local absolute C/D directory, checking lexical policy first.

    No resolve/stat/read is performed for rejected drive, UNC or traversal
    inputs. Parent checking assumes a trusted local user; it does not claim to
    defeat malicious concurrent replacement by that same user.
    """
    windows_path = PureWindowsPath(str(root))
    if (
        not windows_path.is_absolute()
        or windows_path.drive.upper() not in {"C:", "D:"}
        or ".." in windows_path.parts
        or str(root).startswith(("\\\\", "//"))
        or any(":" in part for part in windows_path.parts[1:])
    ):
        raise ValueError("E1 storage requires a local absolute C: or D: path without traversal")
    if os.name != "nt":
        raise ValueError("E1 storage is supported only on the configured Windows host")
    checked_root = Path(windows_path)
    for candidate in (*reversed(checked_root.parents), checked_root):
        result = _checked_stat(candidate)
        if result is None and create:
            try:
                candidate.mkdir()
            except FileExistsError:
                pass  # A concurrent initializer must still pass the checks below.
            result = _checked_stat(candidate)
        if result is not None and not stat.S_ISDIR(result.st_mode):
            raise ValueError("E1 storage parent is not a directory")
    return checked_root


def _normalize_event(event: dict[str, Any]) -> tuple[list[Any], str]:
    values: list[Any] = []
    for field in _EVENT_FIELDS:
        value = event[field]
        if field == "session_id" and value is None:
            values.append(value)
            continue
        if not isinstance(value, str) or not value:
            raise ValueError(f"{field} must be a nonempty string")
        if field in {"event_id", "execution_id", "process_instance_id"}:
            parsed = UUID(value)
            if parsed.version != 4 or str(parsed) != value:
                raise ValueError(f"{field} must be a complete canonical UUID4")
        values.append(value)
    if not isinstance(event["payload"], dict):
        raise ValueError("payload must be a JSON object")
    payload_json = json.dumps(
        event["payload"], sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )
    return values, payload_json


def _event_from_row(row: sqlite3.Row) -> dict[str, Any]:
    event = {key: row[key] for key in ("seq", *_EVENT_FIELDS, "recorded_at")}
    event["payload"] = json.loads(row["payload_json"])
    return event


def _check_schema(connection: sqlite3.Connection) -> None:
    rows = connection.execute("SELECT version FROM schema_version").fetchall()
    if len(rows) != 1 or rows[0][0] != _SCHEMA_VERSION:
        raise ValueError("Unsupported E1 ledger schema_version")


def _initialize_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        "CREATE TABLE IF NOT EXISTS schema_version "
        "(singleton INTEGER PRIMARY KEY CHECK(singleton=1), version INTEGER NOT NULL)"
    )
    connection.execute("INSERT OR IGNORE INTO schema_version(singleton, version) VALUES (1, ?)", (_SCHEMA_VERSION,))
    _check_schema(connection)
    connection.execute(
        "CREATE TABLE IF NOT EXISTS events ("
        "seq INTEGER PRIMARY KEY, event_id TEXT NOT NULL UNIQUE, execution_id TEXT NOT NULL, "
        "process_instance_id TEXT NOT NULL, session_id TEXT, endpoint_key TEXT NOT NULL, "
        "event_type TEXT NOT NULL, occurred_at TEXT NOT NULL, recorded_at TEXT NOT NULL, payload_json TEXT NOT NULL)"
    )
    connection.execute("CREATE INDEX IF NOT EXISTS events_execution_id ON events(execution_id, seq)")
    connection.execute("CREATE INDEX IF NOT EXISTS events_endpoint_key ON events(endpoint_key, seq)")
    for operation in ("UPDATE", "DELETE"):
        connection.execute(
            f"CREATE TRIGGER IF NOT EXISTS events_no_{operation.lower()} BEFORE {operation} ON events "
            "BEGIN SELECT RAISE(ABORT, 'E1 events are append-only'); END"
        )


def _enable_wal(connection: sqlite3.Connection) -> None:
    # Concurrent first-open journal mode conversion can return SQLITE_BUSY
    # without invoking SQLite's busy handler. Retry only this setup operation,
    # sharing a 250ms lock-wait budget; never retry an event transaction.
    deadline = time.monotonic() + 0.250
    last_error: sqlite3.OperationalError | None = None
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            assert last_error is not None
            raise last_error
        connection.execute(f"PRAGMA busy_timeout={max(1, int(remaining * 1000))}")
        try:
            mode = connection.execute("PRAGMA journal_mode=WAL").fetchone()
        except sqlite3.OperationalError as error:
            code = getattr(error, "sqlite_errorcode", None)
            is_busy = code is not None and code & 0xFF in {5, 6}
            if code is None:  # Python 3.10 does not expose sqlite_errorcode.
                is_busy = str(error) in {"database is locked", "database table is locked"}
            remaining = deadline - time.monotonic()
            if not is_busy or remaining <= 0.005:
                raise
            last_error = error
            time.sleep(0.005)
            continue
        if mode is None or str(mode[0]).lower() != "wal":
            raise RuntimeError("E1 ledger requires SQLite WAL support")
        connection.execute("PRAGMA busy_timeout=250")
        return


class Ledger:
    """A lightweight handle; construction performs no filesystem operations."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = data_root() if root is None else Path(root)

    def append(self, event: dict[str, Any]) -> dict[str, Any]:
        values, payload_json = _normalize_event(event)
        root = validate_storage_root(self.root, create=True)
        database = root / _DATABASE_NAME
        result = _checked_stat(database)
        if result is not None and not stat.S_ISREG(result.st_mode):
            raise ValueError("E1 database is not a regular file")
        for suffix in ("-wal", "-shm"):
            _checked_stat(root / (_DATABASE_NAME + suffix))
        connection = sqlite3.connect(database, timeout=0.250, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            _enable_wal(connection)
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute("BEGIN IMMEDIATE")
            _initialize_schema(connection)
            existing = connection.execute("SELECT * FROM events WHERE event_id=?", (values[0],)).fetchone()
            if existing is not None:
                if [existing[field] for field in _EVENT_FIELDS] != values or existing["payload_json"] != payload_json:
                    raise EventConflictError("event_id already exists with different content")
                stored = _event_from_row(existing)
            else:
                recorded_at = datetime.now(timezone.utc).isoformat()
                connection.execute(
                    "INSERT INTO events (event_id, execution_id, process_instance_id, session_id, "
                    "endpoint_key, event_type, occurred_at, recorded_at, payload_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (*values, recorded_at, payload_json),
                )
                row = connection.execute("SELECT * FROM events WHERE event_id=?", (values[0],)).fetchone()
                assert row is not None
                stored = _event_from_row(row)
            connection.execute("COMMIT")
            return stored
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()

    def _find(self, column: str, value: str) -> list[dict[str, Any]]:
        root = validate_storage_root(self.root)
        database = root / _DATABASE_NAME
        result = _checked_stat(database)
        if result is None:
            return []
        if not stat.S_ISREG(result.st_mode):
            raise ValueError("E1 database is not a regular file")
        for suffix in ("-wal", "-shm"):
            _checked_stat(root / (_DATABASE_NAME + suffix))
        # Read SQL may require SQLite's own WAL recovery/sidecar maintenance
        # after a crashed writer. mode=rw permits that, while unlike the default
        # mode=rwc it cannot create a missing database. No schema is initialized.
        connection = sqlite3.connect(database.as_uri() + "?mode=rw", uri=True, timeout=0.250, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA busy_timeout=250")
            _check_schema(connection)
            return [
                _event_from_row(row)
                for row in connection.execute(f"SELECT * FROM events WHERE {column}=? ORDER BY seq", (value,))
            ]
        finally:
            connection.close()

    def find(self, execution_id: str) -> list[dict[str, Any]]:
        return self._find("execution_id", execution_id)

    def find_task(self, endpoint_key: str, task_id: str) -> list[dict[str, Any]]:
        return [
            event for event in self._find("endpoint_key", endpoint_key) if event["payload"].get("task_id") == task_id
        ]


def get_ledger() -> Ledger:
    """Return a fresh lazy handle, respecting the current root override."""
    return Ledger()
