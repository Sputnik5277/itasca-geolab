#!/usr/bin/env python3
"""One-command atomic upstream absorption tool for itasca-geolab.

Workflow:
1. Acquire L1 dual-host lease lock (`sync_upstream`) to prevent colliding with live runs.
2. Optionally ``git fetch upstream`` in the clean upstream checkout (``--fetch``).
3. Stage and dry-run all DEP-3 patches from ``patches/itasca-mcp/series`` in an isolated
   temporary clone BEFORE touching the live ``upstream-clean`` working tree.
4. Only after 100% of patches succeed in staging, reset ``upstream-clean`` to
   ``upstream/main`` and replay patches with automatic rollback on unexpected failure.
5. Run ``tests/test_upstream_boundary_contract.py`` to verify zero boundary regressions.
"""
from __future__ import annotations

import argparse
import os
import pathlib
import subprocess
import sys
import tempfile

GEOLAB_ROOT = pathlib.Path(__file__).resolve().parents[1]
DEFAULT_UPSTREAM_CLEAN = pathlib.Path(r"D:\CodexSidecars\itasca-mcp\upstream-clean")

if str(GEOLAB_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(GEOLAB_ROOT / "src"))

from itasca_geolab.code.dual_host_lock import (  # noqa: E402
    DualHostLockConflict,
    acquire_owner_lock,
    release_owner_lock,
)


def run(cmd: list[str], cwd: pathlib.Path) -> str:
    r = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(f"Command failed ({r.returncode}): {cmd}\nSTDOUT:\n{r.stdout}\nSTDERR:\n{r.stderr}")
    return r.stdout.strip()


def _stage_verify_patches(up_dir: pathlib.Path, target_ref: str, pdir: pathlib.Path, series: list[str]) -> str:
    """Validate all DEP-3 patches in an isolated temporary clone so live upstream-clean stays untouched on conflict."""
    target_sha = run(["git", "rev-parse", target_ref], up_dir)
    with tempfile.TemporaryDirectory(prefix="itasca_sync_stage_") as td:
        stage_dir = pathlib.Path(td) / "stage"
        run(["git", "clone", "--quiet", "--no-checkout", str(up_dir), str(stage_dir)], up_dir)
        run(["git", "checkout", "--quiet", "--detach", target_sha], stage_dir)
        for pf in series:
            patch_path = pdir / pf
            run(["git", "apply", "--check", str(patch_path)], stage_dir)
            run(["git", "apply", str(patch_path)], stage_dir)
    return target_sha


def main() -> int:
    ap = argparse.ArgumentParser(description="Absorb upstream yusong652/itasca-mcp updates atomically.")
    ap.add_argument("--upstream-dir", type=pathlib.Path, default=DEFAULT_UPSTREAM_CLEAN)
    ap.add_argument("--fetch", action="store_true", help="Fetch latest upstream/main before syncing.")
    ap.add_argument("--skip-tests", action="store_true", help="Skip running boundary contract tests.")
    ap.add_argument("--lock-path", type=pathlib.Path, default=None, help="Optional override for dual-host lock path.")
    args = ap.parse_args()

    up_dir = args.upstream_dir
    host_id = (os.environ.get("ITASCA_HOST_ID") or "simulation").strip() or "simulation"
    lock_acquired = False
    try:
        acquire_owner_lock(host=host_id, scope="sync_upstream", ttl_sec=300, lock_path=args.lock_path)
        lock_acquired = True
    except DualHostLockConflict as exc:
        sys.stderr.write(f"[sync_upstream] BLOCKED BY DUAL-HOST LOCK: {exc}\n")
        return 2

    try:
        pre_sha = run(["git", "rev-parse", "HEAD"], up_dir)
        if args.fetch:
            print(f"[1/5] Fetching upstream in {up_dir} ...")
            run(["git", "fetch", "upstream"], up_dir)
        else:
            print(f"[1/5] Offline sync mode (using local upstream/main in {up_dir})")

        pdir = GEOLAB_ROOT / "patches" / "itasca-mcp"
        series = [l.strip() for l in (pdir / "series").read_text(encoding="utf-8").splitlines() if l.strip()]

        print(f"[2/5] Staging & pre-verifying {len(series)} DEP-3 patches in isolated clone ...")
        target_sha = _stage_verify_patches(up_dir, "upstream/main", pdir, series)
        print(f"      Staging 100% green on {target_sha[:8]}; live working tree untouched until commit point.")

        print(f"[3/5] Applying verified upstream/main ({target_sha[:8]}) + {len(series)} patches atomically ...")
        try:
            run(["git", "checkout", "--", "."], up_dir)
            run(["git", "clean", "-fd"], up_dir)
            run(["git", "reset", "--hard", target_sha], up_dir)
            for pf in series:
                run(["git", "apply", "--check", str(pdir / pf)], up_dir)
                run(["git", "apply", str(pdir / pf)], up_dir)
                print(f"      [OK] {pf}")
        except Exception:
            # Rollback live checkout to pre_sha clean state on any unexpected mid-apply error.
            try:
                run(["git", "checkout", "--", "."], up_dir)
                run(["git", "clean", "-fd"], up_dir)
                run(["git", "reset", "--hard", pre_sha], up_dir)
            except Exception:
                pass
            raise

        if not args.skip_tests:
            print("[4/5] Running upstream boundary contract tests ...")
            out = run([sys.executable, "-m", "pytest", "tests/test_upstream_boundary_contract.py", "-v"], GEOLAB_ROOT)
            print(out)
        print("[5/5] SYNC COMPLETE: upstream/main absorbed atomically with 0 conflicts.")
        return 0
    finally:
        if lock_acquired:
            try:
                release_owner_lock(host=host_id, lock_path=args.lock_path)
            except Exception:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
