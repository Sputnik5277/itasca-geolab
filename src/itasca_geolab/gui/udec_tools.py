"""MCP tool registration for headless UDEC 7.0 ConPTY REPL & batch runner."""

from __future__ import annotations

import atexit
import threading
from typing import Any

from fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from .udec_conpty import UdecConptySession, UdecSafetyError, run_udec_batch_call

_SESSIONS_LOCK = threading.Lock()
_SESSIONS: dict[str, UdecConptySession] = {}


def _cleanup_all_sessions() -> None:
    with _SESSIONS_LOCK:
        sessions = list(_SESSIONS.values())
        _SESSIONS.clear()
    for sess in sessions:
        try:
            sess.close()
        except Exception:
            pass


atexit.register(_cleanup_all_sessions)


def _err(cause: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "error": cause, **extra}


def register(mcp: FastMCP) -> None:
    """Register the consolidated `itasca_udec_conpty` MCP tool on `mcp`."""

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=True,
            idempotentHint=False,
            openWorldHint=False,
        )
    )
    def itasca_udec_conpty(
        action: str = Field(
            ...,
            description=(
                "UDEC 7.0 headless driver action. Allowed: "
                "'open' (start persistent Win32 ConPTY REPL), "
                "'execute' (run commands with sentinel sync & error recovery), "
                "'status' (inspect session state & drained bytes), "
                "'close' (quit+d graceful teardown or TerminateProcess), "
                "'batch_call' (stateless udec700_console.exe call runner)."
            ),
        ),
        commands: str = Field(
            default="",
            description="UDEC command block or FISH snippet for 'execute' or 'batch_call'.",
        ),
        session_id: str = Field(
            default="default",
            description="Persistent ConPTY session key (default: 'default').",
        ),
        timeout_s: float = Field(
            default=60.0,
            description="Timeout in seconds for open/execute/close/batch_call.",
        ),
        work_dir: str = Field(
            default="",
            description="Optional working directory for UDEC session logs and .sav outputs.",
        ),
        udec_exe: str = Field(
            default="",
            description="Optional override path to udec700_console.exe.",
        ),
    ) -> dict[str, Any]:
        """Drive headless UDEC 7.00 via zero-dependency Win32 ConPTY REPL or batch `call`.

        Replaces legacy FISH `socket.open` bridges and blocks fatal `program load module 'python'`
        (0xC0000409) as well as headless `PLOT` commands.
        """
        act = (action or "").strip().lower()
        sid = (session_id or "default").strip() or "default"
        wdir = work_dir.strip() or None
        exe = udec_exe.strip() or None

        try:
            if act in {"open", "execute", "batch_call"}:
                from ..code.dual_host_lock import assert_host_lock_available
                assert_host_lock_available(scope=f"udec_conpty:{act}")
            if act == "open":
                with _SESSIONS_LOCK:
                    old = _SESSIONS.get(sid)
                    if old is not None and old.is_alive():
                        return {"ok": True, "already_open": True, "session_id": sid, **old.status()}
                    sess = UdecConptySession(udec_exe=exe, work_dir=wdir)
                    info = sess.open(timeout_s=timeout_s)
                    _SESSIONS[sid] = sess
                return {"session_id": sid, **info}

            if act == "execute":
                with _SESSIONS_LOCK:
                    sess = _SESSIONS.get(sid)
                if sess is None or not sess.is_alive():
                    return _err(f"UDEC ConPTY session '{sid}' is not open or not alive.", session_id=sid)
                res = sess.execute(commands, timeout_s=timeout_s)
                if res.get("timed_out") or not sess.is_alive():
                    with _SESSIONS_LOCK:
                        _SESSIONS.pop(sid, None)
                return {"session_id": sid, **res}

            if act == "status":
                with _SESSIONS_LOCK:
                    sess = _SESSIONS.get(sid)
                if sess is None:
                    return {"ok": True, "session_id": sid, "opened": False, "alive": False}
                return {"session_id": sid, **sess.status()}

            if act == "close":
                with _SESSIONS_LOCK:
                    sess = _SESSIONS.pop(sid, None)
                if sess is None:
                    return {"ok": True, "session_id": sid, "already_closed": True}
                return {"session_id": sid, **sess.close(grace_timeout_s=min(float(timeout_s), 15.0))}

            if act == "batch_call":
                from ..code.rea151_linter import find_rea151_violations
                crit = [v for v in find_rea151_violations(commands or "", filename="udec_batch.uddat") if v.get("severity") == "CRITICAL"]
                if crit:
                    return _err(
                        f"PREFLIGHT_BLOCKED (udec_batch L{crit[0].get('line', '?')}): {crit[0].get('rule')}: {crit[0].get('msg')}",
                        session_id=sid,
                        action=act,
                    )
                return run_udec_batch_call(
                    commands,
                    udec_exe=exe,
                    timeout_s=timeout_s,
                    work_dir=wdir,
                )

            return _err(
                f"Unknown action '{action}'. Allowed: open, execute, status, close, batch_call.",
                allowed_actions=["open", "execute", "status", "close", "batch_call"],
            )
        except (UdecSafetyError, FileNotFoundError, TimeoutError, RuntimeError, OSError) as exc:
            return _err(f"{type(exc).__name__}: {exc}", session_id=sid, action=act)
