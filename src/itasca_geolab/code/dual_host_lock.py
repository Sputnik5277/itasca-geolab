"""L1 Cross-Host Lease Lock preventing simultaneous Mac SSH and Simulation AGY writes (poteto-principles)."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

DEFAULT_LOCK_PATH = Path(r"D:\CodexSidecars\itasca-mcp\_state\active_owner.lock")


class DualHostLockConflict(RuntimeError):
    """Raised when another host currently holds an active non-expired lease."""


def _read_lock(lock_path: Path) -> dict[str, Any] | None:
    if not lock_path.is_file():
        return None
    try:
        return json.loads(lock_path.read_text(encoding="utf-8"))
    except Exception:
        return None


def resolve_lock_path(lock_path: str | Path | None = None) -> Path:
    """Resolve active_owner.lock path, honoring ITASCA_DUAL_HOST_LOCK_PATH override."""
    if lock_path is not None:
        return Path(lock_path)
    env_p = os.environ.get("ITASCA_DUAL_HOST_LOCK_PATH", "").strip()
    return Path(env_p) if env_p else DEFAULT_LOCK_PATH


def check_owner_lock(lock_path: str | Path | None = None, *, now: float | None = None) -> dict[str, Any]:
    lp = resolve_lock_path(lock_path)
    ts = float(time.time() if now is None else now)
    data = _read_lock(lp)
    if not data:
        return {"locked": False, "owner": None, "expired": False, "lock_path": str(lp)}
    expired = ts >= float(data.get("expires_at", 0.0))
    return {"locked": not expired, "owner": data.get("host"), "scope": data.get("scope"), "expired": expired, "data": data, "lock_path": str(lp)}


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


def assert_host_lock_available(
    *,
    host: str | None = None,
    scope: str = "runtime",
    lock_path: str | Path | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Complete-mediation runtime guard: fail-closed on cross-host OR same-host concrete cross-scope conflict."""
    eff_host = (host or os.environ.get("ITASCA_HOST_ID") or "simulation").strip() or "simulation"
    cur = check_owner_lock(lock_path, now=now)
    if cur["locked"] and cur["owner"]:
        if cur["owner"] != eff_host:
            raise DualHostLockConflict(
                f"Dual-host lock held by '{cur['owner']}' (scope={cur.get('scope')}); "
                f"host '{eff_host}' blocked at runtime chokepoint '{scope}'."
            )
        cur_scope = str(cur.get("scope") or "").strip()
        req_scope = str(scope or "").strip()
        if _is_concrete_case_scope(cur_scope) and _is_concrete_case_scope(req_scope) and cur_scope != req_scope:
            raise DualHostLockConflict(
                f"Same-host cross-scope lock conflict on '{eff_host}': active scope='{cur_scope}' "
                f"blocks conflicting scope='{req_scope}'."
            )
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
    ts = float(time.time() if now is None else now)
    cur = check_owner_lock(lp, now=ts)
    if cur["locked"] and cur["owner"] and cur["owner"] != host:
        raise DualHostLockConflict(
            f"Dual-host lock held by '{cur['owner']}' (scope={cur.get('scope')}); host '{host}' blocked to prevent collision."
        )
    lp.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "host": host,
        "scope": scope,
        "pid": os.getpid(),
        "acquired_at": ts,
        "ttl_sec": int(ttl_sec),
        "expires_at": ts + int(ttl_sec),
    }
    lp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return {"ok": True, **payload, "lock_path": str(lp)}


def release_owner_lock(*, host: str, lock_path: str | Path | None = None, force: bool = False) -> dict[str, Any]:
    lp = resolve_lock_path(lock_path)
    cur = _read_lock(lp)
    if not cur:
        return {"ok": True, "released": False, "reason": "not_locked"}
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
