#!/usr/bin/env python3
"""Itasca-GeoLab v2 Session 1 Streamable HTTP Supervisor Service (Decision 1A + 2A + 3A).

Features:
  - Hosts FastMCP Streamable HTTP (/mcp) with 7 core primitives + 4 progressive-disclosure resources
  - Enforces Host allowlist (DNS-rebinding 403 guard)
  - Constant-time Bearer Token verification (hmac.compare_digest) with hot-reloaded active + 24h previous grace rotation
  - Unauthenticated lightweight /health probe reporting real Windows Session ID & active key ID
  - Authenticated real text/event-stream SSE endpoint (/mcp/events?job_id=...) with Last-Event-ID SQLite WAL replay + keepalive
  - Clean Win32 Job Object drain on shutdown (0 zombie processes)
"""
from __future__ import annotations

import argparse
import asyncio
import atexit
import ctypes
from ctypes import wintypes
import hmac
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

os.environ.setdefault("MPLBACKEND", "Agg")

import uvicorn

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from geolab_v2.mcp_server import build_v2_server
from geolab_v2.capabilities import CapabilityRegistry
from geolab_v2.supervisor import OutOfProcessSupervisor

DEFAULT_ALLOWED_HOSTS = frozenset({
    "100.68.108.108",
    "simulation-pc",
    "127.0.0.1",
    "localhost",
})


def get_current_session_id() -> int:
    """Return Windows terminal services Session ID (1 = interactive desktop, 0 = services)."""
    if sys.platform != "win32":
        return -1
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        k32.ProcessIdToSessionId.restype = wintypes.BOOL
        sid = wintypes.DWORD(0)
        if k32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid)):
            return int(sid.value)
    except Exception:
        pass
    return -1


class HotReloadTokenStore:
    """Thread-safe mtime-cached Bearer token verifier supporting active + 24h previous grace key."""

    def __init__(self, token_path: Path) -> None:
        self.token_path = Path(token_path)
        self._lock = threading.Lock()
        self._mtime_ns: int = -1
        self._data: dict[str, Any] = {}

    def _reload_if_needed(self) -> dict[str, Any]:
        with self._lock:
            try:
                st = self.token_path.stat()
                if st.st_mtime_ns != self._mtime_ns:
                    self._data = json.loads(self.token_path.read_text(encoding="utf-8"))
                    self._mtime_ns = st.st_mtime_ns
            except Exception:
                pass
            return dict(self._data)

    @property
    def active_kid(self) -> str:
        return str(self._reload_if_needed().get("active_kid") or "uninitialized")

    def verify_header(self, auth_header: str, *, now: float | None = None) -> bool:
        if not auth_header or not auth_header.startswith("Bearer "):
            return False
        presented = auth_header[7:].strip().encode("utf-8")
        if not presented:
            return False
        data = self._reload_if_needed()
        active = str(data.get("active") or "").encode("utf-8")
        if active and hmac.compare_digest(presented, active):
            return True
        prev = str(data.get("previous") or "").encode("utf-8")
        prev_exp = float(data.get("previous_expires_at") or 0.0)
        ts = time.time() if now is None else float(now)
        if prev and ts <= prev_exp and hmac.compare_digest(presented, prev):
            return True
        return False


class V2SecurityAndSSEMiddleware:
    """Raw ASGI middleware preserving FastMCP lifespan while enforcing Host 403, Bearer 401, /health & /mcp/events SSE."""

    def __init__(
        self,
        app: Any,
        *,
        supervisor: OutOfProcessSupervisor,
        token_store: HotReloadTokenStore,
        allowed_hosts: frozenset[str] = DEFAULT_ALLOWED_HOSTS,
        mcp_server: Any = None,
    ) -> None:
        self.app = app
        self.supervisor = supervisor
        self.token_store = token_store
        self.allowed_hosts = allowed_hosts
        self.mcp_server = mcp_server

    @staticmethod
    def _get_header(scope: dict[str, Any], name: bytes) -> str:
        target = name.lower()
        for k, v in scope.get("headers") or ():
            if k.lower() == target:
                return v.decode("latin-1", "replace")
        return ""

    @staticmethod
    async def _send_json(send: Any, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        await send({
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json; charset=utf-8"),
                (b"content-length", str(len(body)).encode("ascii")),
                (b"cache-control", b"no-store"),
            ],
        })
        await send({"type": "http.response.body", "body": body, "more_body": False})

    async def _handle_sse_events(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        qs = parse_qs((scope.get("query_string") or b"").decode("utf-8", "replace"))
        job_id = (qs.get("job_id") or [""])[0]
        keepalive_s = max(1.0, float((qs.get("keepalive_s") or ["5.0"])[0]))
        max_duration_s = min(300.0, max(1.0, float((qs.get("max_duration_s") or ["120.0"])[0])))
        leid_hdr = self._get_header(scope, b"last-event-id")
        leid_raw = leid_hdr or (qs.get("last_event_id") or ["0"])[0]
        cursor = int(leid_raw) if str(leid_raw).isdigit() else 0

        await send({
            "type": "http.response.start",
            "status": 200,
            "headers": [
                (b"content-type", b"text/event-stream; charset=utf-8"),
                (b"cache-control", b"no-cache"),
                (b"x-accel-buffering", b"no"),
            ],
        })
        await send({
            "type": "http.response.body",
            "body": f": keepalive init ts={time.time():.3f}\n\n".encode("utf-8"),
            "more_body": True,
        })

        last_tx = time.perf_counter()
        deadline = time.perf_counter() + max_duration_s
        terminal_types = {"JOB_SUCCEEDED", "JOB_FAILED", "JOB_CANCELLED", "JOB_CRASHED"}
        try:
            while time.perf_counter() < deadline:
                evs = self.supervisor.ledger.get_events_since(
                    job_id=job_id or None, last_seq=cursor, limit=100
                )
                if evs:
                    for ev in evs:
                        cursor = max(cursor, int(ev["seq"]))
                        frame = (
                            f"id: {ev['seq']}\n"
                            f"event: {ev['event_type']}\n"
                            f"data: {json.dumps(ev, ensure_ascii=False, separators=(',', ':'))}\n\n"
                        ).encode("utf-8")
                        await send({"type": "http.response.body", "body": frame, "more_body": True})
                        last_tx = time.perf_counter()
                        if job_id and ev.get("event_type") in terminal_types:
                            await send({"type": "http.response.body", "body": b"", "more_body": False})
                            return
                else:
                    if time.perf_counter() - last_tx >= keepalive_s:
                        hb = f": keepalive ts={time.time():.3f}\n\n".encode("utf-8")
                        await send({"type": "http.response.body", "body": hb, "more_body": True})
                        last_tx = time.perf_counter()
                    await asyncio.sleep(0.05)
            await send({"type": "http.response.body", "body": b"", "more_body": False})
        except (BrokenPipeError, ConnectionResetError, asyncio.CancelledError):
            pass

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        host_hdr = self._get_header(scope, b"host").strip()
        if host_hdr.startswith("["):
            host_only = host_hdr.split("]", 1)[0].lstrip("[").lower()
        else:
            host_only = host_hdr.split(":")[0].lower()
        if host_only not in self.allowed_hosts:
            await self._send_json(
                send, 403,
                {"error": {"code": "TRANSPORT_AUTH_DENIED", "message": f"Invalid Host header: {host_only}"}},
            )
            return

        path = scope.get("path") or ""
        method = (scope.get("method") or "GET").upper()
        if path == "/health" and method == "GET":
            t_cnt = 7
            if self.mcp_server is not None:
                try:
                    t_cnt = len(await self.mcp_server.list_tools())
                except Exception:
                    t_cnt = 7
            await self._send_json(
                send, 200,
                {
                    "status": "ok",
                    "service": "itasca-geolab-v2-supervisor",
                    "transport": "streamable_http_v2",
                    "pid": os.getpid(),
                    "session_id": get_current_session_id(),
                    "active_kid": self.token_store.active_kid,
                    "tools_count": t_cnt,
                    "runtime_dir": str(self.supervisor.runtime_dir),
                    "server_epoch_ms": int(time.time() * 1000),
                },
            )
            return

        auth_hdr = self._get_header(scope, b"authorization")
        if not self.token_store.verify_header(auth_hdr):
            await self._send_json(
                send, 401,
                {"error": {"code": "TRANSPORT_AUTH_DENIED", "message": "Unauthorized Bearer token"}},
            )
            return

        if path == "/mcp/events" and method == "GET":
            await self._handle_sse_events(scope, receive, send)
            return

        await self.app(scope, receive, send)


def create_app(
    *,
    runtime_dir: Path,
    token_file: Path,
    capabilities_path: Path,
    allowed_hosts: frozenset[str] = DEFAULT_ALLOWED_HOSTS,
) -> tuple[V2SecurityAndSSEMiddleware, OutOfProcessSupervisor]:
    sup = OutOfProcessSupervisor(
        runtime_dir,
        registry=CapabilityRegistry(capabilities_path),
        gui_sidecar_port=0,
        keep_gui_warm=False,
        gui_idle_ttl_s=0.0,
    )
    mcp = build_v2_server(sup)
    inner = mcp.http_app(path="/mcp", transport="streamable-http")
    store = HotReloadTokenStore(token_file)
    wrapped = V2SecurityAndSSEMiddleware(
        inner, supervisor=sup, token_store=store, allowed_hosts=allowed_hosts, mcp_server=mcp
    )
    return wrapped, sup


def main() -> None:
    ap = argparse.ArgumentParser(description="Run Itasca-GeoLab v2 Streamable HTTP Supervisor (Session 1).")
    ap.add_argument("--host", default="100.68.108.108")
    ap.add_argument("--port", type=int, default=19080)
    ap.add_argument("--runtime-dir", type=Path, default=REPO_ROOT / "runtime" / "v2-supervisor")
    ap.add_argument("--token-file", type=Path, default=REPO_ROOT / "runtime" / "v2-auth-tokens.json")
    ap.add_argument("--capabilities", type=Path, default=REPO_ROOT / "config" / "engine_capabilities.json")
    a = ap.parse_args()

    if not a.token_file.is_file():
        raise SystemExit(f"Missing token file {a.token_file}; run scripts/rotate_v2_token.py first.")

    a.runtime_dir.mkdir(parents=True, exist_ok=True)
    log_path = a.runtime_dir / "supervisor-service.log"
    app, sup = create_app(
        runtime_dir=a.runtime_dir,
        token_file=a.token_file,
        capabilities_path=a.capabilities,
    )
    atexit.register(sup.shutdown)

    def _on_sig(signum, _frame):
        sup.shutdown()
        raise SystemExit(0)

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _on_sig)
        except Exception:
            pass

    sid = get_current_session_id()
    banner = (
        f"[{time.strftime('%Y-%m-%dT%H:%M:%S')}] GEOLAB_V2_SUPERVISOR_START "
        f"http://{a.host}:{a.port}/mcp pid={os.getpid()} session_id={sid} runtime={a.runtime_dir}\n"
    )
    with log_path.open("a", encoding="utf-8") as lf:
        lf.write(banner)
    print(banner, end="", flush=True)

    try:
        uvicorn.run(app, host=a.host, port=a.port, log_level="warning", access_log=False)
    finally:
        sup.shutdown()


if __name__ == "__main__":
    main()
