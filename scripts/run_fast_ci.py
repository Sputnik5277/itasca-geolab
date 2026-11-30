#!/usr/bin/env python3
"""Auto-discovering fast-rail regression gate for itasca-geolab (0-mock parallel sharding, zero live ports/FTS5 writes).

Any brand-new `tests/test_*.py` added in the future is AUTOMATICALLY included without editing this script.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Frozen pre-2026-11-25 non-fast/legacy test files (only allowed to shrink as legacy suites are migrated).
LEGACY_OR_SLOW_EXCLUSIONS: frozenset[str] = frozenset([
    "test_case_workflow.py",
    "test_case_workflow_queries.py",
    "test_cn_localisation_reporting.py",
    "test_doc_resource.py",
    "test_e1_ledger.py",
    "test_e2_results.py",
    "test_gui_job.py",
    "test_gui_job_dialog_wiring.py",
    "test_lumain_recurrence_fixes.py",
    "test_module_runtime.py",
    "test_monitor_tools.py",
    "test_p1_batch2_gates.py",
    "test_pack2_n1_n4_gates.py",
    "test_personal_migration.py",
    "test_plot_composition.py",
    "test_r3_self_harness.py",
    "test_s02_poteto_regression.py",
    "test_timing_ledger.py",
    "test_user_figure.py",
    "test_user_figure_composite.py",
    "test_user_figure_review_stub.py",
    "test_v02_option_a_polish.py",
    "test_v03b_plot_regressions.py",
    "test_wave1_reframe_fixes.py",
])

_PASSED_RE = re.compile(r"(\d+)\s+passed")
_FAILED_RE = re.compile(r"(\d+)\s+(?:failed|error)")
_SKIPPED_RE = re.compile(r"(\d+)\s+skipped")


def discover_fast_suites(tests_dir: Path | None = None) -> list[str]:
    """Return all tests/test_*.py except frozen legacy/slow exclusions (auto-includes all future new tests)."""
    tdir = tests_dir or (ROOT / "tests")
    return [
        f"tests/{p.name}"
        for p in sorted(tdir.glob("test_*.py"))
        if p.name not in LEGACY_OR_SLOW_EXCLUSIONS
    ]


def _run_shard(idx: int, shard_suites: list[str], tmp_root: Path, durations: int) -> tuple[int, int, float, str]:
    shard_dir = tmp_root / f"shard_{idx}"
    shard_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["ITASCA_DUAL_HOST_LOCK_PATH"] = str(shard_dir / "active_owner.lock")
    cmd = [
        sys.executable, "-m", "pytest", "-q",
        "-m", "not legacy_fork and not live_port and not slow",
        "--basetemp", str(shard_dir / "basetemp"),
        *(["--durations", str(durations)] if durations > 0 else []),
        *shard_suites,
    ]
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    dt = time.perf_counter() - t0
    return idx, proc.returncode, dt, (proc.stdout + proc.stderr)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="itasca-geolab zero-mock parallel fast-rail CI")
    default_w = min(12, max(1, (os.cpu_count() or 4) // 2))
    ap.add_argument("--workers", type=int, default=default_w, help=f"Parallel pytest shard workers (default {default_w})")
    ap.add_argument("--serial", action="store_true", help="Run all suites in a single sequential pytest process")
    ap.add_argument("--durations", type=int, default=0, help="Show top N slowest test durations per shard")
    args = ap.parse_args(argv)

    suites = discover_fast_suites()
    workers = 1 if args.serial else max(1, min(int(args.workers), len(suites)))
    t0 = time.perf_counter()

    if workers == 1:
        tmp_root = Path(tempfile.mkdtemp(prefix="geolab_fast_ci_serial_"))
        try:
            env = dict(os.environ)
            env.setdefault("ITASCA_DUAL_HOST_LOCK_PATH", str(tmp_root / "active_owner.lock"))
            cmd = [
                sys.executable, "-m", "pytest", "-q",
                "-m", "not legacy_fork and not live_port and not slow",
                *(["--durations", str(args.durations)] if args.durations > 0 else []),
                *suites,
            ]
            print(f"[fast-ci] running {len(suites)} auto-discovered test suites (serial)...")
            rc = subprocess.run(cmd, cwd=str(ROOT), env=env).returncode
            print(f"[fast-ci] completed in {time.perf_counter() - t0:.2f}s (workers=1, rc={rc})")
            return rc
        finally:
            shutil.rmtree(tmp_root, ignore_errors=True)

    # Round-robin shard distribution across isolated subprocess workers (0 mock; full real I/O & FTS5)
    shards: list[list[str]] = [[] for _ in range(workers)]
    for i, s in enumerate(suites):
        shards[i % workers].append(s)

    print(f"[fast-ci] running {len(suites)} auto-discovered test suites across {workers} isolated workers (0-mock)...")
    tmp_root = Path(tempfile.mkdtemp(prefix="geolab_fast_ci_par_"))
    total_passed = total_failed = total_skipped = 0
    overall_rc = 0
    failed_outputs: list[tuple[int, str]] = []
    try:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(_run_shard, i, sh, tmp_root, args.durations) for i, sh in enumerate(shards) if sh]
            for fut in as_completed(futs):
                idx, rc, dt, out = fut.result()
                p_m = _PASSED_RE.findall(out)
                f_m = _FAILED_RE.findall(out)
                s_m = _SKIPPED_RE.findall(out)
                p_n = int(p_m[-1]) if p_m else 0
                f_n = int(f_m[-1]) if f_m else 0
                s_n = int(s_m[-1]) if s_m else 0
                total_passed += p_n
                total_failed += f_n
                total_skipped += s_n
                if rc != 0:
                    overall_rc = rc
                    failed_outputs.append((idx, out))
                print(f"  [shard {idx}] rc={rc} suites={len(shards[idx])} passed={p_n} skipped={s_n} failed={f_n} ({dt:.2f}s)")
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)

    wall = time.perf_counter() - t0
    for idx, out in failed_outputs:
        print(f"\n=== SHARD {idx} FAILURE OUTPUT ===\n{out[-3000:]}")
    print(f"[fast-ci] TOTAL: {len(suites)} suites, {total_passed} passed, {total_skipped} skipped, {total_failed} failed in {wall:.2f}s (workers={workers}, rc={overall_rc})")
    return overall_rc


if __name__ == "__main__":
    raise SystemExit(main())
