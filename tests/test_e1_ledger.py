"""Isolated E1 ledger tests; worker mode uses only dedicated subprocesses."""

from __future__ import annotations

import ctypes
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread
from typing import Any, cast
from uuid import uuid4

_SOURCE = Path(__file__).parents[1] / "src"
_WORKER_RECEIPTS: dict[int, tuple[Path, dict[str, Any]]] = {}


def _path_identity(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _runtime_identity() -> dict[str, Any]:
    # Observe the DLL already loaded by sqlite3; never preload or replace one.
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
    kernel.GetModuleHandleW.restype = ctypes.c_void_p
    kernel.GetModuleFileNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint]
    kernel.GetModuleFileNameW.restype = ctypes.c_uint
    handle = kernel.GetModuleHandleW("sqlite3.dll")
    filename = ctypes.create_unicode_buffer(32768)
    assert handle and kernel.GetModuleFileNameW(handle, filename, len(filename))
    with sqlite3.connect(":memory:") as connection:
        version, source_id = connection.execute("SELECT sqlite_version(), sqlite_source_id()").fetchone()
    assert version == sqlite3.sqlite_version
    return {
        "pid": os.getpid(),
        "executable": sys.executable,
        "base_executable": cast(str, cast(Any, sys)._base_executable),
        "python": sys.version,
        "sqlite_version": version,
        "sqlite_source_id": source_id,
        "actual_loaded_dll": filename.value,
        "test_root_before_import": os.environ["ITASCA_E1_TEST_ROOT"],
    }


# This must precede importing the new package, including in worker processes.
_IS_WORKER = len(sys.argv) > 1 and sys.argv[1] == "--e1-ledger-worker"
_IMPORT_ROOT = None if _IS_WORKER else tempfile.TemporaryDirectory(prefix="e1-ledger-import-")
os.environ["ITASCA_E1_TEST_ROOT"] = sys.argv[3] if _IS_WORKER else str(_IMPORT_ROOT.name)  # type: ignore[union-attr]

if _IS_WORKER:
    # Consume this one startup line in _start, preserving each business protocol.
    print(json.dumps({"kind": "e1-worker-runtime", **_runtime_identity()}), flush=True)

if _IS_WORKER and sys.argv[2] == "import_only":
    from unittest.mock import patch

    def _forbidden_import_io(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("import/construction performed storage IO")

    with (
        patch.object(Path, "lstat", _forbidden_import_io),
        patch.object(Path, "mkdir", _forbidden_import_io),
        patch.object(sqlite3, "connect", _forbidden_import_io),
    ):
        from itasca_personal import ledger as initial_ledger

        assert _path_identity(str(initial_ledger.__file__)) == _path_identity(
            str(_SOURCE / "itasca_personal/ledger.py")
        )
        assert initial_ledger.data_root() == Path(sys.argv[3])
        assert initial_ledger.Ledger().root == Path(sys.argv[3])
        assert initial_ledger.get_ledger().root == Path(sys.argv[3])
    print("NO_STORAGE_IO", flush=True)
    raise SystemExit(0)

from itasca_personal import ledger  # noqa: E402

if _IS_WORKER:
    assert _path_identity(str(ledger.__file__)) == _path_identity(str(_SOURCE / "itasca_personal/ledger.py"))


def _event(**changes: Any) -> dict[str, Any]:
    event = {
        "event_id": str(uuid4()),
        "execution_id": str(uuid4()),
        "process_instance_id": str(uuid4()),
        "session_id": None,
        "endpoint_key": "http://127.0.0.1:19011",
        "event_type": "call_intent",
        "occurred_at": "2026-11-02T00:00:00+00:00",
        "payload": {"task_id": "123456"},
    }
    event.update(changes)
    return event


def _worker(mode: str, root: Path, identity: str) -> None:
    store = ledger.get_ledger()
    if mode == "append":
        process_id = str(uuid4())
        print("READY", flush=True)
        assert sys.stdin.readline().strip() == "GO"
        committed = []
        for index in range(6):
            committed.append(
                store.append(
                    _event(
                        process_instance_id=process_id,
                        endpoint_key=f"test://worker/{identity}",
                        payload={"task_id": "123456", "worker": identity, "index": index},
                    )
                )
            )
        print(json.dumps(committed), flush=True)
    elif mode == "lock":
        connection = sqlite3.connect(root / "e1-ledger.sqlite3", isolation_level=None)
        connection.execute("BEGIN IMMEDIATE")
        print("LOCKED", flush=True)
        sys.stdin.readline()
        connection.rollback()
        connection.close()
    elif mode in {"before_commit", "after_commit"}:
        event = json.loads(identity)
        if mode == "before_commit":
            from unittest.mock import patch

            original_connect = sqlite3.connect

            class BarrierConnection(sqlite3.Connection):
                def execute(self, sql: str, parameters: Any = (), /) -> sqlite3.Cursor:
                    if sql == "COMMIT":
                        print("BEFORE_COMMIT", flush=True)
                        Event().wait()  # stdin EOF must never release the crash barrier.
                    return super().execute(sql, parameters)

            def connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
                return original_connect(*args, **kwargs, factory=BarrierConnection)

            with patch.object(sqlite3, "connect", connect):
                stored = store.append(event)
        else:
            stored = store.append(event)
        print("COMMITTED " + stored["event_id"], flush=True)
        sys.stdin.readline()
    else:
        raise AssertionError(mode)


if _IS_WORKER:
    _worker(sys.argv[2], Path(sys.argv[3]), sys.argv[4])
    raise SystemExit(0)

import pytest  # noqa: E402


def _start(mode: str, root: Path, identity: str = "") -> subprocess.Popen[str]:
    environment = dict(os.environ)
    environment["ITASCA_E1_TEST_ROOT"] = str(root)
    environment["PYTHONPATH"] = str(_SOURCE)
    parent_runtime = _runtime_identity()
    base_executable = str(parent_runtime["base_executable"])
    worker = subprocess.Popen(
        [base_executable, str(Path(__file__)), "--e1-ledger-worker", mode, str(root), identity],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=environment,
    )
    try:
        runtime = json.loads(_line(worker, stop_on_timeout=False))
        assert runtime["kind"] == "e1-worker-runtime"
        assert runtime["pid"] == worker.pid, "Popen must identify the actual Python worker, not a launcher"
        assert _path_identity(runtime["executable"]) == _path_identity(base_executable)
        assert _path_identity(runtime["base_executable"]) == _path_identity(base_executable)
        assert runtime["test_root_before_import"] == str(root)
        for key in ("python", "sqlite_version", "sqlite_source_id"):
            assert runtime[key] == parent_runtime[key], f"Parent/worker runtime mismatch: {key}"
        assert _path_identity(runtime["actual_loaded_dll"]) == _path_identity(parent_runtime["actual_loaded_dll"])
        receipt = {"mode": mode, "popen_pid": worker.pid, "parent_runtime": parent_runtime, "worker_runtime": runtime}
        root.parent.mkdir(parents=True, exist_ok=True)
        receipt_path = root.parent / f"e1-worker-runtime-{uuid4()}.json"
        receipt_path.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
        _WORKER_RECEIPTS[worker.pid] = (receipt_path, receipt)
        return worker
    except BaseException:
        # A failed handshake remains a failed test; clean up only this dedicated
        # direct-base process without assuming a launcher PID owns its children.
        if worker.poll() is None:
            worker.kill()
        worker.wait(timeout=10)
        worker.communicate(timeout=10)
        raise


def _line(worker: subprocess.Popen[str], *, stop_on_timeout: bool = True) -> str:
    assert worker.stdout is not None
    # READY/COMMIT messages are causal barriers, never timing guesses.
    lines: Queue[str] = Queue()
    output = worker.stdout
    Thread(target=lambda: lines.put(output.readline()), daemon=True).start()
    try:
        return lines.get(timeout=10).strip()
    except Empty:
        if stop_on_timeout:
            _stop(worker)
        raise AssertionError("dedicated worker failed to reach its barrier") from None


def _stop(worker: subprocess.Popen[str]) -> None:
    import _winapi

    receipt_path, receipt = _WORKER_RECEIPTS[worker.pid]
    assert receipt["worker_runtime"]["pid"] == worker.pid
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetProcessId.argtypes = [ctypes.c_void_p]
    kernel.GetProcessId.restype = ctypes.c_uint
    handle = int(cast(Any, worker)._handle)
    assert kernel.GetProcessId(handle) == worker.pid
    kill_requested = worker.poll() is None
    if kill_requested:
        worker.kill()
    # Windows termination is asynchronous. Confirm process exit before
    # communicate() can close stdin and accidentally release a readline barrier.
    returncode = worker.wait(timeout=10)
    state = _winapi.WaitForSingleObject(handle, 0)
    exit_code = _winapi.GetExitCodeProcess(handle)
    assert state == 0, "Actual Python worker must be signaled before crash recovery"
    assert exit_code == returncode
    if "termination" not in receipt:
        receipt["termination"] = {
            "actual_python_pid": worker.pid,
            "process_handle_pid": kernel.GetProcessId(handle),
            "kill_requested": kill_requested,
            "returncode": returncode,
            "WaitForSingleObject": state,
            "GetExitCodeProcess": exit_code,
        }
        receipt_path.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    worker.communicate(timeout=10)


def test_import_and_factories_do_not_touch_storage(tmp_path: Path) -> None:
    root = tmp_path / "uncreated"
    worker = _start("import_only", root)
    try:
        stdout, stderr = worker.communicate(timeout=10)
        assert worker.returncode == 0, stderr
        assert stdout.strip() == "NO_STORAGE_IO"
        assert not root.exists()
    finally:
        _stop(worker)


def test_missing_queries_do_not_create_storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "missing" / "ledger"
    monkeypatch.setenv("ITASCA_E1_TEST_ROOT", str(root))
    assert ledger.get_ledger().find(str(uuid4())) == []
    assert ledger.get_ledger().find_task("test://endpoint", "123456") == []
    assert not root.parent.exists()


def test_query_cannot_create_database_removed_after_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = ledger.Ledger(tmp_path)
    baseline = store.append(_event())
    database = tmp_path / "e1-ledger.sqlite3"
    original_connect = sqlite3.connect

    def remove_before_connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        assert args[0] == database.as_uri() + "?mode=rw"
        assert kwargs["uri"] is True
        database.unlink()
        return cast(sqlite3.Connection, original_connect(*args, **kwargs))

    monkeypatch.setattr(sqlite3, "connect", remove_before_connect)
    with pytest.raises(sqlite3.OperationalError, match="unable to open"):
        store.find(baseline["execution_id"])
    assert not database.exists()


def test_append_idempotency_conflict_and_append_only(tmp_path: Path) -> None:
    store = ledger.Ledger(tmp_path)
    event = _event(payload={"b": 2, "task_id": "123456", "a": 1})
    first = store.append(event)
    assert store.append({**event, "payload": {"a": 1, "task_id": "123456", "b": 2}}) == first
    assert first["seq"] == 1 and first["recorded_at"]
    assert store.find(event["execution_id"]) == [first]
    for conflicting in ({**event, "payload": {"different": True}}, {**event, "endpoint_key": "other"}):
        with pytest.raises(ledger.EventConflictError):
            store.append(conflicting)
    connection = sqlite3.connect(tmp_path / "e1-ledger.sqlite3")
    try:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert connection.execute("SELECT version FROM schema_version").fetchall() == [(1,)]
        for sql in ("UPDATE events SET event_type='changed'", "DELETE FROM events"):
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                connection.execute(sql)
    finally:
        connection.close()
    assert store.find(event["execution_id"]) == [first]


def test_same_task_id_keeps_endpoint_execution_and_process_identity(tmp_path: Path) -> None:
    store = ledger.Ledger(tmp_path)
    events = [_event(endpoint_key=endpoint) for endpoint in ("test://a", "test://b", "test://a")]
    stored = [store.append(event) for event in events]
    assert store.find_task("test://a", "123456") == [stored[0], stored[2]]
    assert store.find_task("test://b", "123456") == [stored[1]]
    assert len({event["execution_id"] for event in stored}) == 3
    assert len({event["process_instance_id"] for event in stored}) == 3


def test_four_independent_processes_initialize_and_commit(tmp_path: Path) -> None:
    root = tmp_path / "shared" / "ledger"
    workers = [_start("append", root, str(index)) for index in range(4)]
    committed = []
    try:
        assert [_line(worker) for worker in workers] == ["READY"] * 4
        for worker in workers:
            assert worker.stdin is not None
            worker.stdin.write("GO\n")
            worker.stdin.flush()
        for worker in workers:
            stdout, stderr = worker.communicate(timeout=15)
            assert worker.returncode == 0, stderr
            committed.extend(json.loads(stdout))
    finally:
        for worker in workers:
            _stop(worker)
    store = ledger.Ledger(root)
    reread = [event for index in range(4) for event in store.find_task(f"test://worker/{index}", "123456")]
    assert len(reread) == len(committed) == 24
    assert {event["event_id"] for event in reread} == {event["event_id"] for event in committed}
    assert sorted(event["seq"] for event in reread) == list(range(1, 25))
    for index in range(4):
        batch = store.find_task(f"test://worker/{index}", "123456")
        assert [event["payload"]["index"] for event in batch] == list(range(6))
        assert len({event["process_instance_id"] for event in batch}) == 1
    assert len({event["process_instance_id"] for event in reread}) == 4
    with sqlite3.connect(root / "e1-ledger.sqlite3") as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


@pytest.mark.parametrize("phase", ["before_commit", "after_commit"])
def test_worker_crash_commit_boundary(tmp_path: Path, phase: str) -> None:
    store = ledger.Ledger(tmp_path)
    baseline = store.append(_event())
    event = _event()
    worker = _start(phase, tmp_path, json.dumps(event))
    try:
        marker = _line(worker)
        expected = "BEFORE_COMMIT" if phase == "before_commit" else "COMMITTED " + event["event_id"]
        assert marker == expected
        _stop(worker)
        try:
            observed = store.find(event["execution_id"])
        except sqlite3.Error as error:
            details = {
                "phase": phase,
                "worker_returncode": worker.returncode,
                "sqlite_errorcode": getattr(error, "sqlite_errorcode", None),
                "sqlite_errorname": getattr(error, "sqlite_errorname", None),
                "message": str(error),
                "files": {path.name: path.stat().st_size for path in tmp_path.iterdir()},
            }
            # First-read crash recovery is a strict requirement here. Preserve
            # extended diagnostics and fail visibly; a successful later read
            # must not turn this first-read failure into a passing regression.
            (tmp_path / "first-recovery-read-error.json").write_text(json.dumps(details, indent=2), encoding="utf-8")
            raise AssertionError(json.dumps(details)) from error
        assert len(observed) == (0 if phase == "before_commit" else 1)
        if observed:
            assert observed[0]["event_type"] == "call_intent"
            assert observed[0]["payload"] == event["payload"]
        assert store.find(baseline["execution_id"]) == [baseline]
        # Recovery only reads/records observations; no execution interface exists.
        recovery = store.append(_event(event_type="recovery_observation", payload={"state": "UNKNOWN"}))
        assert store.find(recovery["execution_id"]) == [recovery]
    finally:
        _stop(worker)


def test_writer_lock_timeout_is_raised_without_fallback(tmp_path: Path) -> None:
    store = ledger.Ledger(tmp_path)
    baseline = store.append(_event())
    worker = _start("lock", tmp_path)
    try:
        assert _line(worker) == "LOCKED"
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            store.append(_event())
        assert store.find(baseline["execution_id"]) == [baseline]
    finally:
        _stop(worker)


@pytest.mark.parametrize("failure", ["busy_then_success", "busy_expired", "other_error"])
def test_wal_initialization_retry_has_a_shared_budget(failure: str, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [0.0]
    attempts = []

    class FakeConnection:
        def execute(self, sql: str) -> FakeConnection:
            if sql == "PRAGMA journal_mode=WAL":
                attempts.append(sql)
                if failure == "busy_expired":
                    clock[0] += 0.250
                if failure != "busy_then_success" or len(attempts) == 1:
                    message = "disk I/O error" if failure == "other_error" else "database is locked"
                    raise sqlite3.OperationalError(message)
            return self

        def fetchone(self) -> tuple[str]:
            return ("wal",)

    def advance(seconds: float) -> None:
        clock[0] += seconds

    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", advance)
    connection = cast(sqlite3.Connection, FakeConnection())
    if failure == "busy_then_success":
        ledger._enable_wal(connection)
        assert len(attempts) == 2 and clock[0] == 0.005
    else:
        with pytest.raises(sqlite3.OperationalError):
            ledger._enable_wal(connection)
        assert len(attempts) == 1
        assert clock[0] <= 0.250


def test_corrupt_database_is_not_replaced(tmp_path: Path) -> None:
    database = tmp_path / "e1-ledger.sqlite3"
    original = b"deliberately invalid sqlite database"
    database.write_bytes(original)
    with pytest.raises(sqlite3.DatabaseError):
        ledger.Ledger(tmp_path).find(str(uuid4()))
    assert database.read_bytes() == original
    with pytest.raises(sqlite3.DatabaseError):
        ledger.Ledger(tmp_path).append(_event())
    assert database.read_bytes() == original


def test_permission_error_is_propagated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def denied(*args: Any, **kwargs: Any) -> Any:
        raise PermissionError("injected storage permission denial")

    monkeypatch.setattr(Path, "mkdir", denied)
    with pytest.raises(PermissionError):
        ledger.Ledger(tmp_path / "uncreated").append(_event())


def test_sqlite_disk_full_rolls_back_without_losing_prior_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = ledger.Ledger(tmp_path)
    baseline = store.append(_event())
    original_connect = sqlite3.connect

    def limited_connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        connection = original_connect(*args, **kwargs)
        pages = connection.execute("PRAGMA page_count").fetchone()[0]
        connection.execute(f"PRAGMA max_page_count={pages}")
        return cast(sqlite3.Connection, connection)

    monkeypatch.setattr(sqlite3, "connect", limited_connect)
    failed = _event(payload={"large": "x" * 100_000})
    with pytest.raises(sqlite3.OperationalError, match="full"):
        store.append(failed)
    assert store.find(failed["execution_id"]) == []
    assert store.find(baseline["execution_id"]) == [baseline]


@pytest.mark.parametrize(
    "root",
    [
        "E:/sensitive/file",
        "e:/sensitive",
        "C:/safe/../escape",
        "\\\\server\\share\\ledger",
        "//server/share/ledger",
        "relative/ledger",
        "C:/safe/file:stream",
    ],
)
def test_lexical_rejection_happens_before_any_filesystem_probe(root: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("rejected target was probed")

    monkeypatch.setattr(Path, "lstat", forbidden)
    with pytest.raises(ValueError):
        ledger.validate_storage_root(Path(root), create=True)


def test_reparse_parent_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    target = tmp_path / "junction" / "ledger"
    original_lstat = Path.lstat

    def fake_lstat(path: Path) -> Any:
        if path == target.parent:
            return SimpleNamespace(st_mode=0o40755, st_file_attributes=0x400)
        return original_lstat(path)

    monkeypatch.setattr(Path, "lstat", fake_lstat)
    with pytest.raises(ValueError, match="reparse"):
        ledger.validate_storage_root(target, create=True)
    assert not target.exists()


def test_opaque_script_path_is_never_probed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    original_lstat = Path.lstat

    def guarded_lstat(path: Path) -> os.stat_result:
        if str(path).lower().startswith("e:"):
            raise AssertionError("opaque source was probed")
        return original_lstat(path)

    monkeypatch.setattr(Path, "lstat", guarded_lstat)
    event = _event(payload={"script_path": "E:/protected/source/model.dat", "task_id": "123456"})
    store = ledger.Ledger(tmp_path)
    assert store.append(event)["payload"] == event["payload"]
    assert store.find(event["execution_id"])[0]["payload"] == event["payload"]


def test_schema_mismatch_is_not_overwritten(tmp_path: Path) -> None:
    store = ledger.Ledger(tmp_path)
    store.append(_event())
    with sqlite3.connect(tmp_path / "e1-ledger.sqlite3") as connection:
        connection.execute("UPDATE schema_version SET version=99")
    with pytest.raises(ValueError, match="schema_version"):
        store.append(_event())
    with pytest.raises(ValueError, match="schema_version"):
        store.find(str(uuid4()))
