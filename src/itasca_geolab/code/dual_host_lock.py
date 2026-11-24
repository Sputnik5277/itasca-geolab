"""L1 Cross-Host Lease Lock preventing simultaneous Mac SSH and Simulation AGY writes (poteto-principles)."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import os
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterator

DEFAULT_LOCK_PATH = Path(r"D:\CodexSidecars\itasca-mcp\_state\active_owner.lock")
_MUTEX_STALE_SEC = 10.0
_MUTEX_WAIT_SEC = 3.0


class DualHostLockConflict(RuntimeError):
    """Raised when another host or conflicting concrete scope holds an active lease, or lock is corrupt."""


def _read_lock(lock_path: Path) -> dict[str, Any] | None:
    if not lock_path.is_file():
        return None
    try:
        raw = lock_path.read_text(encoding="utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict):
            return {"_corrupt": True, "error": f"expected JSON object, got {type(data).__name__}"}
        return data
    except Exception as exc:
        return {"_corrupt": True, "error": f"{type(exc).__name__}: {exc}"}


def resolve_lock_path(lock_path: str | Path | None = None) -> Path:
    """Resolve active_owner.lock path, honoring ITASCA_DUAL_HOST_LOCK_PATH override."""
    if lock_path is not None:
        return Path(lock_path)
    env_p = os.environ.get("ITASCA_DUAL_HOST_LOCK_PATH", "").strip()
    return Path(env_p) if env_p else DEFAULT_LOCK_PATH


_THREAD_LOCKS_GUARD = threading.Lock()
_THREAD_LOCKS: dict[str, threading.Lock] = {}


def _get_thread_lock(lock_path: Path) -> threading.Lock:
    key = str(lock_path.resolve()).lower()
    with _THREAD_LOCKS_GUARD:
        lk = _THREAD_LOCKS.get(key)
        if lk is None:
            lk = threading.Lock()
            _THREAD_LOCKS[key] = lk
        return lk


@contextmanager
def _atomic_lock_mutex(lock_path: Path) -> Iterator[None]:
    """Cross-thread + cross-process atomic mutex (Windows NTFS delete-pending safe)."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    mtx = lock_path.parent / f"{lock_path.name}.mtx"
    with _get_thread_lock(lock_path):
        deadline = time.monotonic() + _MUTEX_WAIT_SEC
        acquired = False
        while True:
            try:
                fd = os.open(str(mtx), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, f"{os.getpid()}:{time.time():.6f}\n".encode("ascii"))
                finally:
                    os.close(fd)
                acquired = True
                break
            except (FileExistsError, PermissionError):
                # Windows NTFS raises PermissionError (STATUS_DELETE_PENDING) during concurrent unlink.
                try:
                    age = time.time() - mtx.stat().st_mtime
                    if age > _MUTEX_STALE_SEC:
                        mtx.unlink(missing_ok=True)
                        continue
                except FileNotFoundError:
                    continue
                except OSError:
                    pass
                if time.monotonic() >= deadline:
                    raise DualHostLockConflict(f"Timed out waiting for atomic lock mutex '{mtx}'.")
                time.sleep(0.005)
        try:
            yield
        finally:
            if acquired:
                try:
                    mtx.unlink(missing_ok=True)
                except OSError:
                    pass


def _atomic_write_json(lock_path: Path, payload: dict[str, Any]) -> None:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = lock_path.parent / f".{lock_path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
    content = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    try:
        tmp.write_text(content, encoding="utf-8", newline="\n")
        os.replace(str(tmp), str(lock_path))
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def check_owner_lock(lock_path: str | Path | None = None, *, now: float | None = None) -> dict[str, Any]:
    lp = resolve_lock_path(lock_path)
    ts = float(time.time() if now is None else now)
    data = _read_lock(lp)
    if not data:
        return {"locked": False, "corrupt": False, "owner": None, "expired": False, "lock_path": str(lp)}
    if data.get("_corrupt"):
        return {
            "locked": True,
            "corrupt": True,
            "owner": "<corrupt>",
            "scope": None,
            "expired": False,
            "error": data.get("error"),
            "lock_path": str(lp),
        }
    expired = ts >= float(data.get("expires_at", 0.0))
    return {
        "locked": not expired,
        "corrupt": False,
        "owner": data.get("host"),
        "scope": data.get("scope"),
        "expired": expired,
        "data": data,
        "lock_path": str(lp),
    }


_GENERIC_CHOKEPOINT_PREFIXES = (
    "runtime", "upstream", "console_batch", "gui_job", "udec_conpty",
    "case_closeout", "personal_reindex", "module_runtime", "execute_", "test_", "dummy_",
)


def _is_concrete_case_scope(scope: str | None) -> bool:
    s = (scope or "").strip()
    if not s:
        return False
    low = s.lower()
    return not any(low == p or low.startswith(p + ":") for p in _GENERIC_CHOKEPOINT_PREFIXES)


def _check_conflict(cur: dict[str, Any], *, eff_host: str, scope: str, action: str) -> None:
    if cur.get("corrupt"):
        raise DualHostLockConflict(
            f"Corrupt dual-host lock file at '{cur['lock_path']}' ({cur.get('error')}); "
            "fail-closed — inspect and run 'release --force' explicitly to recover."
        )
    if cur["locked"] and cur["owner"]:
        if cur["owner"] != eff_host:
            raise DualHostLockConflict(
                f"Dual-host lock held by '{cur['owner']}' (scope={cur.get('scope')}); "
                f"host '{eff_host}' blocked at {action} '{scope}'."
            )
        cur_scope = str(cur.get("scope") or "").strip()
        req_scope = str(scope or "").strip()
        if _is_concrete_case_scope(cur_scope) and _is_concrete_case_scope(req_scope) and cur_scope != req_scope:
            raise DualHostLockConflict(
                f"Same-host cross-scope lock conflict on '{eff_host}': active scope='{cur_scope}' "
                f"blocks conflicting scope='{req_scope}'."
            )


def assert_host_lock_available(
    *,
    host: str | None = None,
    scope: str = "runtime",
    lock_path: str | Path | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Complete-mediation runtime guard: fail-closed on corrupt lock, cross-host, or same-host cross-scope conflict."""
    eff_host = (host or os.environ.get("ITASCA_HOST_ID") or "simulation").strip() or "simulation"
    cur = check_owner_lock(lock_path, now=now)
    _check_conflict(cur, eff_host=eff_host, scope=scope, action="runtime chokepoint")
    return cur


def acquire_owner_lock(
    *,
    host: str,
    scope: str = "upstream",
    ttl_sec: int = 600,
    lock_path: str | Path | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    lp = resolve_lock_path(lock_path)
    with _atomic_lock_mutex(lp):
        ts = float(time.time() if now is None else now)
        cur = check_owner_lock(lp, now=ts)
        _check_conflict(cur, eff_host=host, scope=scope, action="acquire")
        payload = {
            "host": host,
            "scope": scope,
            "pid": os.getpid(),
            "acquired_at": ts,
            "ttl_sec": int(ttl_sec),
            "expires_at": ts + int(ttl_sec),
        }
        _atomic_write_json(lp, payload)
        return {"ok": True, **payload, "lock_path": str(lp)}


def release_owner_lock(*, host: str, lock_path: str | Path | None = None, force: bool = False) -> dict[str, Any]:
    lp = resolve_lock_path(lock_path)
    with _atomic_lock_mutex(lp):
        cur = _read_lock(lp)
        if not cur:
            return {"ok": True, "released": False, "reason": "not_locked"}
        if cur.get("_corrupt"):
            if not force:
                raise DualHostLockConflict(
                    f"Cannot release corrupt lock '{lp}' without force=True ({cur.get('error')})."
                )
            lp.unlink(missing_ok=True)
            return {"ok": True, "released": True, "previous_owner": "<corrupt>"}
        if not force and cur.get("host") != host:
            raise DualHostLockConflict(f"Cannot release lock owned by '{cur.get('host')}' from host '{host}'.")
        lp.unlink(missing_ok=True)
        return {"ok": True, "released": True, "previous_owner": cur.get("host")}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Itasca-MCP dual-host lease lock CLI")
    ap.add_argument("action", choices=["check", "acquire", "release"])
    ap.add_argument("--host", default="simulation")
    ap.add_argument("--scope", default="upstream")
    ap.add_argument("--ttl", type=int, default=600)
    ap.add_argument("--lock-path", default=str(DEFAULT_LOCK_PATH))
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.action == "check":
            res = check_owner_lock(a.lock_path)
        elif a.action == "acquire":
            res = acquire_owner_lock(host=a.host, scope=a.scope, ttl_sec=a.ttl, lock_path=a.lock_path)
        else:
            res = release_owner_lock(host=a.host, lock_path=a.lock_path, force=a.force)
        print(json.dumps(res, ensure_ascii=False))
        return 0
    except DualHostLockConflict as exc:
        sys.stderr.write(f"[dual_host_lock] CONFLICT: {exc}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
