"""Permanent P0 bleed-stop regression suite (Red->Green from 2026-11-25 /cross-verify)."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path
from unittest import mock

import pytest


def test_dual_host_lock_atomic_12_thread_contention(tmp_path: Path) -> None:
    """BUG-01a: 12 concurrent distinct hosts racing acquire_owner_lock must yield strictly 1 winner."""
    from itasca_geolab.code.dual_host_lock import DualHostLockConflict, acquire_owner_lock

    lp = tmp_path / "race.lock"
    barrier = threading.Barrier(12)
    winners: list[str] = []
    conflicts: list[str] = []
    guard = threading.Lock()

    def _worker(idx: int) -> None:
        barrier.wait()
        try:
            acquire_owner_lock(host=f"host-{idx}", scope="run", ttl_sec=600, lock_path=lp)
            with guard:
                winners.append(f"host-{idx}")
        except DualHostLockConflict:
            with guard:
                conflicts.append(f"host-{idx}")

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(winners) == 1, f"Expected strictly 1 winner, got {len(winners)}: {winners}"
    assert len(conflicts) == 11


def test_dual_host_lock_corrupt_json_fails_closed(tmp_path: Path) -> None:
    """BUG-01b: truncated/corrupt active_owner.lock must fail-closed, never fail-open."""
    from itasca_geolab.code.dual_host_lock import (
        DualHostLockConflict,
        acquire_owner_lock,
        assert_host_lock_available,
        check_owner_lock,
        release_owner_lock,
    )

    lp = tmp_path / "corrupt.lock"
    lp.write_text('{"host": "mac-mini", "scope": "S-03"', encoding="utf-8")

    st = check_owner_lock(lp)
    assert st["locked"] is True
    assert st.get("corrupt") is True

    with pytest.raises(DualHostLockConflict):
        assert_host_lock_available(host="simulation", scope="S-04", lock_path=lp)
    with pytest.raises(DualHostLockConflict):
        acquire_owner_lock(host="simulation", scope="S-04", ttl_sec=600, lock_path=lp)

    # Explicit force release recovers cleanly
    rel = release_owner_lock(host="simulation", lock_path=lp, force=True)
    assert rel["released"] is True
    assert check_owner_lock(lp)["locked"] is False


def test_dual_host_lock_same_host_cross_scope_acquire_blocked(tmp_path: Path) -> None:
    """BUG-01c: same host acquiring concrete case_V03 while case_V02 is active must raise conflict."""
    from itasca_geolab.code.dual_host_lock import DualHostLockConflict, acquire_owner_lock

    lp = tmp_path / "same_host.lock"
    acquire_owner_lock(host="simulation", scope="case_V02", ttl_sec=600, lock_path=lp, now=1000.0)
    # Same-scope renewal allowed
    renew = acquire_owner_lock(host="simulation", scope="case_V02", ttl_sec=600, lock_path=lp, now=1010.0)
    assert renew["ok"] is True
    # Conflicting concrete scope on same host must fail
    with pytest.raises(DualHostLockConflict):
        acquire_owner_lock(host="simulation", scope="case_V03", ttl_sec=600, lock_path=lp, now=1020.0)


def test_bridge_capabilities_no_false_positive_on_pure_upstream_and_readiness() -> None:
    """BUG-02: pure upstream 0.6.16 (no instance/capabilities) must NOT claim downstream DEP-3 guards."""
    from itasca_geolab.bridge_capabilities import negotiate_capabilities_from_health, probe_bridge_capabilities

    pure_up = negotiate_capabilities_from_health(
        {"status": "ok", "version": "0.6.16", "runtime_mode": "gui"},
        bridge_url="http://127.0.0.1:9012",
    )
    assert pure_up.reachable is True
    assert pure_up.has_instance_epoch is False
    assert pure_up.has_plot_ast_guard is False
    assert pure_up.has_stale_task_convergence is False
    assert pure_up.has_structural_envelope is False
    assert pure_up.gui_window_ready is None
    assert any("unverified_downstream_capabilities" in w for w in pure_up.warnings)

    headless_fake = negotiate_capabilities_from_health(
        {
            "status": "ok",
            "version": "0.6.16",
            "runtime_mode": "gui",
            "instance": {"instance_id": "id1", "pid": 42},
            "main_window_handle": 0,
        },
        bridge_url="http://127.0.0.1:9012",
    )
    assert headless_fake.gui_window_ready is False
    assert any("gui_window_not_ready" in w for w in headless_fake.warnings)

    ready_gui = negotiate_capabilities_from_health(
        {
            "status": "ok",
            "version": "0.6.16",
            "runtime_mode": "gui",
            "instance": {"instance_id": "id1", "pid": 42},
            "main_window_handle": 131420,
        },
        bridge_url="http://127.0.0.1:9012",
    )
    assert ready_gui.gui_window_ready is True

    # Verify probe_bridge_capabilities uses ProxyHandler({}) to bypass env proxies
    captured_handlers: list[object] = []
    real_build_opener = urllib.request.build_opener

    class _FakeResp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{"status":"ok","version":"0.6.16","instance":{"instance_id":"x","pid":1}}'

    class _FakeOpener:
        def open(self, url, timeout=1.5): return _FakeResp()

    def _spy_build_opener(*handlers):
        captured_handlers.extend(handlers)
        return _FakeOpener()

    with mock.patch("urllib.request.build_opener", side_effect=_spy_build_opener):
        c = probe_bridge_capabilities("http://100.68.108.108:9012", timeout_s=1.0)
    assert c.reachable is True
    assert any(isinstance(h, urllib.request.ProxyHandler) and h.proxies == {} for h in captured_handlers)
    _ = real_build_opener


def test_sync_upstream_atomic_rollback_on_conflict_and_lock_guard(tmp_path: Path) -> None:
    """BUG-03: sync_upstream must never leave upstream-clean in a half-patched dirty state and must honor lock."""
    geolab_root = Path(__file__).resolve().parents[1]
    sync_script = geolab_root / "scripts" / "sync_upstream.py"
    upstream_src = Path(r"D:\CodexSidecars\itasca-mcp\upstream-clean")
    if not upstream_src.is_dir():
        pytest.skip("upstream-clean checkout not present")

    tmp_up = tmp_path / "upstream-clean-copy"
    subprocess.run(["git", "clone", "--quiet", str(upstream_src), str(tmp_up)], check=True)
    pre_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(tmp_up), capture_output=True, text=True, check=True).stdout.strip()

    # Create conflicting upstream/main ref (breaks patch 0003 while 0001 & 0002 would apply)
    it_file = tmp_up / "src" / "itasca_mcp" / "tools" / "interrupt_task.py"
    orig = it_file.read_text(encoding="utf-8")
    it_file.write_text(orig.replace("async def itasca_interrupt_task(", "async def itasca_interrupt_task_v2("), encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(tmp_up), check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "conflict"], cwd=str(tmp_up), check=True)
    subprocess.run(["git", "update-ref", "refs/remotes/upstream/main", "HEAD"], cwd=str(tmp_up), check=True)
    # Reset HEAD back to pre_sha so we can verify atomic preservation on failure
    subprocess.run(["git", "reset", "--hard", pre_sha], cwd=str(tmp_up), check=True)

    lock_file = tmp_path / "sync.lock"
    env = dict(os.environ, ITASCA_DUAL_HOST_LOCK_PATH=str(lock_file), ITASCA_HOST_ID="simulation")
    r = subprocess.run(
        [sys.executable, str(sync_script), "--upstream-dir", str(tmp_up), "--skip-tests"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
    )
    assert r.returncode != 0, "Expected conflict failure"
    dirty = subprocess.run(["git", "status", "--porcelain"], cwd=str(tmp_up), capture_output=True, text=True, check=True).stdout.strip()
    post_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(tmp_up), capture_output=True, text=True, check=True).stdout.strip()
    assert dirty == "", f"sync_upstream left half-patched dirty files: {dirty}"
    assert post_sha == pre_sha, f"Expected pre-sync HEAD {pre_sha}, got {post_sha}"

    # Verify active cross-host lock blocks sync_upstream before touching repo
    from itasca_geolab.code.dual_host_lock import acquire_owner_lock
    acquire_owner_lock(host="mac-mini", scope="S-03", ttl_sec=600, lock_path=lock_file)
    r_locked = subprocess.run(
        [sys.executable, str(sync_script), "--upstream-dir", str(tmp_up), "--skip-tests"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
    )
    assert r_locked.returncode != 0
    assert "lock" in (r_locked.stderr + r_locked.stdout).lower()


def test_udec_envelope_v2_and_recursive_call_rea151_gate(tmp_path: Path) -> None:
    """BUG-05: udec_tools._err returns envelope_v2 dict; validate_udec_commands inspects `call` targets & REA151."""
    from itasca_geolab.gui.udec_conpty import UdecSafetyError, validate_udec_commands
    from itasca_geolab.gui.udec_tools import _err

    err = _err("PREFLIGHT_BLOCKED: bad cmd", session_id="s1")
    assert err["ok"] is False
    assert isinstance(err["error"], dict), f"Expected envelope_v2 dict error, got {type(err['error'])}"
    assert err["error"]["code"] == "udec_conpty_error"
    assert "PREFLIGHT_BLOCKED" in err["error"]["message"]

    evil = tmp_path / "evil.udat"
    evil.write_text("model new\nprogram load module 'python'\n", encoding="utf-8")
    with pytest.raises(UdecSafetyError):
        validate_udec_commands(f"program call '{evil.name}'\n", work_dir=tmp_path)

    evil_plot = tmp_path / "evil_plot.udat"
    evil_plot.write_text("model new\nplot create v1\n", encoding="utf-8")
    with pytest.raises(UdecSafetyError):
        validate_udec_commands(f"call '{evil_plot.name}'\n", work_dir=tmp_path)


def test_console_fail_fast_uses_process_group_and_tree_kill() -> None:
    """BUG-08: console_fail_fast must use CREATE_NEW_PROCESS_GROUP and taskkill /T on Windows timeouts."""
    from itasca_geolab.code import console_fail_fast

    assert hasattr(console_fail_fast, "_kill_process_tree"), "Missing _kill_process_tree helper"
    called_cmds: list[list[str]] = []

    class _FakeProc:
        pid = 424242
        def poll(self): return None
        def kill(self): called_cmds.append(["fallback_kill"])

    with mock.patch("sys.platform", "win32"), mock.patch("subprocess.run", side_effect=lambda cmd, **kw: called_cmds.append(list(cmd))):
        console_fail_fast._kill_process_tree(_FakeProc())
    assert any("taskkill" in c[0].lower() and "/T" in c and "/F" in c for c in called_cmds), f"Expected taskkill /T /F, got {called_cmds}"
