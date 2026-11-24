"""Offline and live UDEC 7.0 ConPTY driver + MCP tool tests."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import subprocess
import threading
import time
from typing import Any

import pytest

from itasca_personal import server as personal_server
from itasca_personal.udec_conpty import (
    DEFAULT_UDEC_CONSOLE_EXE,
    UdecConptySession,
    UdecSafetyError,
    WAIT_OBJECT_0,
    parse_log_delta,
    run_udec_batch_call,
    validate_udec_commands,
)


def _is_pid_running(pid: int) -> bool:
    r = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return str(pid) in r.stdout


class _FakeConptyBackend:
    """In-memory Win32 ConPTY backend recording exact teardown & terminate calls."""

    def __init__(self, *, hang_on_execute: bool = False) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.hang_on_execute = hang_on_execute
        self.alive = True
        self.log_path: Path | None = None
        self._pipe_chunks: list[bytes] = [b"fake-conpty-banner\r\nudec> "]
        self._out_r_closed = False
        self._proc_exited = threading.Event()

    def create_pipe(self) -> tuple[str, str]:
        idx = len(self.calls)
        pair = (f"pipe_r_{idx}", f"pipe_w_{idx}")
        self.calls.append(("create_pipe", pair))
        return pair

    def create_pseudo_console(self, cols: int, rows: int, h_in_r: Any, h_out_w: Any) -> str:
        self.calls.append(("create_pseudo_console", (cols, rows, h_in_r, h_out_w)))
        return "h_pc_1"

    def init_attr_list(self, h_pc: Any) -> str:
        self.calls.append(("init_attr_list", h_pc))
        return "attr_buf_1"

    def delete_attr_list(self, attr_buf: Any) -> None:
        self.calls.append(("delete_attr_list", attr_buf))

    def create_process(self, cmd_line: str, work_dir: str | None, attr_buf: Any) -> tuple[str, str, int]:
        self.calls.append(("create_process", cmd_line))
        return "h_proc_1", "h_thread_1", 999999

    def read_file(self, handle: Any, size: int = 8192) -> tuple[bytes, int]:
        if self._out_r_closed:
            return b"", 6
        if self._pipe_chunks:
            return self._pipe_chunks.pop(0), 0
        self._proc_exited.wait(timeout=0.05)
        if self._out_r_closed or not self.alive:
            return b"", 109
        return b"", 0

    def write_file(self, handle: Any, data: bytes) -> int:
        text = data.decode("utf-8", errors="replace")
        self.calls.append(("write_file", text))
        for line in text.splitlines():
            if line.startswith("program log-file '"):
                p = line.split("'", 2)[1]
                self.log_path = Path(p)
                self._pipe_chunks.append(f"udec>{line}\r\nudec> ".encode("utf-8"))
            elif line.strip() == "program log on" and self.log_path is not None:
                if not self.log_path.exists():
                    self.log_path.write_text("header\n", encoding="utf-8")
                self._pipe_chunks.append(b"udec>program log on\r\nudec> ")
            elif line.strip() == "program log off":
                self._pipe_chunks.append(b"udec>program log off\r\nudec> ")
            elif line.startswith("['__UDEC_OPEN_"):
                sent = line.strip()[2:-2]
                self._pipe_chunks.append(f"udec>{line}\r\n{sent}\r\nudec> ".encode("utf-8"))
            elif line.startswith("['__UDEC_SYNC_") and not self.hang_on_execute:
                sent = line.strip()[2:-2]
                if self.log_path is not None:
                    with open(self.log_path, "a", encoding="utf-8") as fp:
                        fp.write(f"udec>{line}\n{sent}\n")
                self._pipe_chunks.append(f"udec>{line}\r\n{sent}\r\nudec> ".encode("utf-8"))
            elif line.strip() == "quit" and not self.hang_on_execute:
                self.alive = False
                self._proc_exited.set()
            elif not (self.hang_on_execute and line.strip() == "loop forever"):
                self._pipe_chunks.append(f"udec>{line}\r\nudec> ".encode("utf-8"))
        return len(data)

    def cancel_io_ex(self, handle: Any) -> bool:
        self.calls.append(("cancel_io_ex", handle))
        self._proc_exited.set()
        return True

    def wait_process(self, h_proc: Any, timeout_ms: int) -> int:
        return WAIT_OBJECT_0 if not self.alive else 0x00000102

    def get_exit_code(self, h_proc: Any) -> int:
        return 0 if not self.hang_on_execute else 1

    def terminate_process(self, h_proc: Any, code: int = 1) -> bool:
        self.calls.append(("terminate_process", (h_proc, code)))
        self.alive = False
        self._proc_exited.set()
        return True

    def close_handle(self, handle: Any) -> None:
        self.calls.append(("close_handle", handle))
        if handle == "pipe_r_1":
            self._out_r_closed = True
            self._proc_exited.set()

    def close_pseudo_console(self, h_pc: Any) -> None:
        self.calls.append(("close_pseudo_console", h_pc))


def test_validate_udec_commands_guardrails() -> None:
    with pytest.raises(UdecSafetyError, match="0xC0000409"):
        validate_udec_commands("model new\nprogram load module 'python'\n")
    with pytest.raises(UdecSafetyError, match="0xC0000409"):
        validate_udec_commands("program load module python")
    with pytest.raises(UdecSafetyError, match="PLOT"):
        validate_udec_commands("model new\nplot create view1\n")
    with pytest.raises(UdecSafetyError, match="PLOT"):
        validate_udec_commands("giicplot show")
    with pytest.raises(UdecSafetyError, match="not be empty"):
        validate_udec_commands("   \n  ")

    # Comments mentioning blocked keywords must pass, and normal commands must pass.
    validate_udec_commands(
        "; program load module 'python' is forbidden\n"
        "; plot is forbidden headless\n"
        "model new\n"
        "block create polygon 0 0 0 1 1 1 1 0\n"
    )


def test_parse_log_delta_ignores_echo_and_captures_errors() -> None:
    sent = "__UDEC_SYNC_abc123__"
    partial = f"udec>model new\nudec>['{sent}']\n"
    done, _, _ = parse_log_delta(partial, sent)
    assert done is False

    full = (
        "udec>bad_cmd\r\n"
        "*** Bad conversion of parameter number 1 (bad_cmd).\r\n"
        "udec>fish define x\r\n777\r\n"
        f"udec>['{sent}']\r\n"
        f"{sent}\r\n"
    )
    done, clean, errs = parse_log_delta(full, sent)
    assert done is True
    assert sent not in clean
    assert "777" in clean
    assert len(errs) == 1 and errs[0].startswith("*** Bad conversion")


def test_conpty_teardown_order_and_timeout_terminate_mock(tmp_path: Path) -> None:
    fake = _FakeConptyBackend(hang_on_execute=False)
    sess = UdecConptySession(work_dir=tmp_path, backend=fake)
    boot = sess.open(timeout_s=2.0)
    assert boot["ok"] is True
    res = sess.execute("model new", timeout_s=2.0)
    assert res["ok"] is True
    closed = sess.close(grace_timeout_s=1.0)
    assert closed["exit_code"] == 0

    names = [(c[0], c[1]) for c in fake.calls]
    idx_cancel = names.index(("cancel_io_ex", "pipe_r_1"))
    idx_close_out = names.index(("close_handle", "pipe_r_1"))
    idx_close_pc = names.index(("close_pseudo_console", "h_pc_1"))
    assert idx_cancel < idx_close_out < idx_close_pc

    # Timeout path must invoke TerminateProcess.
    fake_hang = _FakeConptyBackend(hang_on_execute=True)
    sess2 = UdecConptySession(work_dir=tmp_path, backend=fake_hang)
    sess2.open(timeout_s=2.0)
    timeout_res = sess2.execute("loop forever", timeout_s=0.1)
    assert timeout_res["ok"] is False
    assert timeout_res["timed_out"] is True
    assert timeout_res["terminated_forcibly"] is True
    assert any(c[0] == "terminate_process" for c in fake_hang.calls)


def test_udec_mcp_tool_registered_with_annotations() -> None:
    tools = {t.name: t for t in asyncio.run(personal_server.mcp.list_tools())}
    assert "itasca_udec_conpty" in tools
    tool = tools["itasca_udec_conpty"]
    assert tool.annotations.readOnlyHint is False
    assert tool.annotations.destructiveHint is True
    assert tool.annotations.openWorldHint is False


_LIVE_REASON = "Requires Windows host with UDEC 7.00 console executable"
_HAVE_LIVE_UDEC = os.name == "nt" and DEFAULT_UDEC_CONSOLE_EXE.is_file()


@pytest.mark.skipif(not _HAVE_LIVE_UDEC, reason=_LIVE_REASON)
def test_live_conpty_lifecycle_and_error_recovery(tmp_path: Path) -> None:
    sess = UdecConptySession(work_dir=tmp_path)
    boot = sess.open(timeout_s=20.0)
    assert boot["ok"] is True
    pid = int(boot["pid"])
    assert _is_pid_running(pid)

    try:
        r1 = sess.execute(
            "model new\n"
            "block tolerance corner-round-length 0.05\n"
            "block create polygon 0 0 0 10 10 10 10 0\n"
            "fish define u_live_check\n"
            "  u_live_check = 123 + 456\n"
            "end\n"
            "[u_live_check]",
            timeout_s=20.0,
        )
        assert r1["ok"] is True
        assert "579" in r1["output"]

        # Trigger command error and verify in-place recovery without restart.
        r_err = sess.execute("intentional_bad_cmd_test", timeout_s=15.0)
        assert r_err["ok"] is False
        assert any(e.startswith("***") for e in r_err["errors"])

        r_rec = sess.execute(
            "fish define conpty_live_ok\n"
            "  conpty_live_ok = 700 + 77\n"
            "end\n"
            "[conpty_live_ok]",
            timeout_s=15.0,
        )
        assert r_rec["ok"] is True
        assert "777" in r_rec["output"]

        # Re-run `model new` while model is dirty -> must auto-confirm Discard(d) cleanly.
        r_reset = sess.execute("model new\n[11 + 22]", timeout_s=15.0)
        assert r_reset["ok"] is True
        assert "33" in r_reset["output"]
    finally:
        closed = sess.close(grace_timeout_s=5.0)

    assert closed["exit_code"] == 0
    assert closed["terminated_forcibly"] is False
    time.sleep(0.2)
    assert not _is_pid_running(pid)


@pytest.mark.skipif(not _HAVE_LIVE_UDEC, reason=_LIVE_REASON)
def test_live_conpty_large_output_gt_150kb_no_deadlock(tmp_path: Path) -> None:
    sess = UdecConptySession(work_dir=tmp_path)
    sess.open(timeout_s=20.0)
    try:
        res = sess.execute(
            "model new\n"
            "fish define _big_emit\n"
            "  local i = 0\n"
            "  loop i (1, 2600)\n"
            "    local _ = io.out('ROW_' + string(i) + '_PAYLOAD_0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF')\n"
            "  end_loop\n"
            "end\n"
            "[_big_emit]",
            timeout_s=45.0,
        )
        assert res["ok"] is True
        assert len(res["output"].encode("utf-8")) > 150_000
        assert res["drained_bytes"] > 100_000
        assert "ROW_2600_PAYLOAD_" in res["output"]
    finally:
        closed = sess.close(grace_timeout_s=5.0)
    assert closed["exit_code"] == 0


@pytest.mark.skipif(not _HAVE_LIVE_UDEC, reason=_LIVE_REASON)
def test_live_conpty_timeout_terminate_leaves_zero_pid(tmp_path: Path) -> None:
    sess = UdecConptySession(work_dir=tmp_path)
    boot = sess.open(timeout_s=20.0)
    pid = int(boot["pid"])
    res = sess.execute(
        "model new\n"
        "fish define _slow_spin\n"
        "  local k = 0\n"
        "  local acc = 0\n"
        "  loop k (1, 150000000)\n"
        "    acc = acc + k\n"
        "  end_loop\n"
        "  _slow_spin = acc\n"
        "end\n"
        "[_slow_spin]",
        timeout_s=0.4,
    )
    assert res["ok"] is False
    assert res["timed_out"] is True
    assert res["terminated_forcibly"] is True
    time.sleep(0.25)
    assert not _is_pid_running(pid)


@pytest.mark.skipif(not _HAVE_LIVE_UDEC, reason=_LIVE_REASON)
def test_live_batch_call_and_mcp_tool_roundtrip(tmp_path: Path) -> None:
    batch = run_udec_batch_call(
        "model new\nfish define _b\n  _b = 123 + 456\nend\n[_b]",
        timeout_s=20.0,
        work_dir=tmp_path,
    )
    assert batch["ok"] is True
    assert batch["returncode"] == 0
    assert "579" in batch["stdout"]

    async def _roundtrip() -> dict[str, Any]:
        sid = "pytest-mcp-rt"
        r_open = json.loads(
            (await personal_server.mcp.call_tool(
                "itasca_udec_conpty",
                {"action": "open", "session_id": sid, "work_dir": str(tmp_path)},
            )).content[0].text
        )
        assert r_open["ok"] is True
        r_exec = json.loads(
            (await personal_server.mcp.call_tool(
                "itasca_udec_conpty",
                {"action": "execute", "session_id": sid, "commands": "model new\n[40 + 2]"},
            )).content[0].text
        )
        assert r_exec["ok"] is True and "42" in r_exec["output"]
        r_stat = json.loads(
            (await personal_server.mcp.call_tool(
                "itasca_udec_conpty",
                {"action": "status", "session_id": sid},
            )).content[0].text
        )
        assert r_stat["alive"] is True
        r_close = json.loads(
            (await personal_server.mcp.call_tool(
                "itasca_udec_conpty",
                {"action": "close", "session_id": sid},
            )).content[0].text
        )
        return r_close

    closed = asyncio.run(_roundtrip())
    assert closed["exit_code"] == 0
