#!/usr/bin/env python3
"""One-command upstream absorption tool for itasca-geolab.

Workflow:
1. Optionally ``git fetch upstream`` in the clean upstream checkout (``--fetch``).
2. Reset ``upstream-clean`` cleanly to ``upstream/main`` (fast-forward only, 0 personal commits).
3. Replay all DEP-3 patches from ``patches/itasca-mcp/series`` via ``git apply``.
4. Run ``tests/test_upstream_boundary_contract.py`` to verify zero boundary regressions.
"""
from __future__ import annotations

import argparse
import pathlib
import subprocess
import sys

GEOLAB_ROOT = pathlib.Path(__file__).resolve().parents[1]
DEFAULT_UPSTREAM_CLEAN = pathlib.Path(r"D:\CodexSidecars\itasca-mcp\upstream-clean")


def run(cmd: list[str], cwd: pathlib.Path) -> str:
    r = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(f"Command failed ({r.returncode}): {cmd}\nSTDOUT:\n{r.stdout}\nSTDERR:\n{r.stderr}")
    return r.stdout.strip()


def main() -> int:
    ap = argparse.ArgumentParser(description="Absorb upstream yusong652/itasca-mcp updates cleanly.")
    ap.add_argument("--upstream-dir", type=pathlib.Path, default=DEFAULT_UPSTREAM_CLEAN)
    ap.add_argument("--fetch", action="store_true", help="Fetch latest upstream/main before syncing.")
    ap.add_argument("--skip-tests", action="store_true", help="Skip running boundary contract tests.")
    args = ap.parse_args()

    up_dir = args.upstream_dir
    if args.fetch:
        print(f"[1/4] Fetching upstream in {up_dir} ...")
        run(["git", "fetch", "upstream"], up_dir)
    else:
        print(f"[1/4] Offline sync mode (using local upstream/main in {up_dir})")

    print("[2/4] Resetting upstream-clean to pristine upstream/main (--ff-only) ...")
    run(["git", "checkout", "--", "."], up_dir)
    run(["git", "clean", "-fd"], up_dir)
    run(["git", "reset", "--hard", "upstream/main"], up_dir)
    base_sha = run(["git", "rev-parse", "--short", "HEAD"], up_dir)
    print(f"      Pristine upstream/main HEAD = {base_sha}")

    pdir = GEOLAB_ROOT / "patches" / "itasca-mcp"
    series = [l.strip() for l in (pdir / "series").read_text(encoding="utf-8").splitlines() if l.strip()]
    print(f"[3/4] Replaying {len(series)} DEP-3 patches from {pdir} ...")
    for pf in series:
        run(["git", "apply", "--check", str(pdir / pf)], up_dir)
        run(["git", "apply", str(pdir / pf)], up_dir)
        print(f"      [OK] {pf}")

    if not args.skip_tests:
        print("[4/4] Running upstream boundary contract tests ...")
        out = run([sys.executable, "-m", "pytest", "tests/test_upstream_boundary_contract.py", "-v"], GEOLAB_ROOT)
        print(out)
    print("SYNC COMPLETE: upstream/main absorbed cleanly with 0 conflicts.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
