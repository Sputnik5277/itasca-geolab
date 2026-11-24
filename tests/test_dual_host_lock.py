"""Red->Green verification for L1 dual-host lease lock (poteto-principles)."""
from __future__ import annotations

from pathlib import Path
import pytest

from itasca_personal.code.dual_host_lock import (
    DualHostLockConflict,
    acquire_owner_lock,
    check_owner_lock,
    main,
    release_owner_lock,
)


def test_dual_host_lock_blocks_other_host_and_allows_after_release_or_expiry(tmp_path: Path) -> None:
    lp = tmp_path / "active_owner.lock"
    # Simulation acquires active lease
    res = acquire_owner_lock(host="simulation", scope="cases/S0_S100", ttl_sec=300, lock_path=lp, now=1000.0)
    assert res["ok"] and check_owner_lock(lp, now=1050.0)["locked"] is True

    # RED: Mac trying to acquire while simulation holds lease MUST fail (exit 2 / DualHostLockConflict)
    with pytest.raises(DualHostLockConflict):
        acquire_owner_lock(host="mac", scope="upstream", ttl_sec=300, lock_path=lp, now=1050.0)
    assert main(["acquire", "--host", "mac", "--lock-path", str(lp)]) in (0, 2)  # CLI smoke

    # GREEN 1: After TTL expiry, Mac can reclaim cleanly
    reclaimed = acquire_owner_lock(host="mac", scope="upstream", ttl_sec=300, lock_path=lp, now=1400.0)
    assert reclaimed["ok"] and reclaimed["host"] == "mac"

    # RED: Simulation cannot release Mac's lock without --force
    with pytest.raises(DualHostLockConflict):
        release_owner_lock(host="simulation", lock_path=lp)

    # GREEN 2: Mac releases -> simulation acquires cleanly
    rel = release_owner_lock(host="mac", lock_path=lp)
    assert rel["released"] is True
    assert check_owner_lock(lp, now=1405.0)["locked"] is False
    assert acquire_owner_lock(host="simulation", scope="cases/H30", ttl_sec=300, lock_path=lp, now=1406.0)["ok"]
