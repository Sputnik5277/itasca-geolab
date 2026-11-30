#!/usr/bin/env python3
"""Auto-discovering 0-mock parallel fast-rail CI for itasca-geolab (LPT bin-packing + AST node-split + --tier fast).

Any brand-new `tests/test_*.py` added in the future is AUTOMATICALLY included without editing this script.
"""
from __future__ import annotations

import argparse
import ast
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TIMINGS_CACHE = ROOT / ".pytest_cache" / "fast_ci_timings.json"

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

# Empirical cold-start seed weights (seconds) used when no cache exists yet; refreshed automatically on every --tier all run.
_SEED_WEIGHTS: dict[str, float] = {
    "tests/test_doc_tools_merged.py": 14.8,
    "tests/test_gui_layout_dpi.py": 4.2,
    "tests/test_udec_conpty.py": 8.7,
    "tests/test_v2_pipeline_and_rsi_loop.py": 7.7,
    "tests/test_finalized_3plus7_plot_specs.py": 6.2,
    "tests/test_m4_roadmap_ir.py": 5.5,
    "tests/test_native_recipes_golden_regression.py": 4.6,
    "tests/test_codex_geolab_hardening.py": 4.5,
    "tests/test_bilevel_reflexive_loop.py": 4.1,
    "tests/test_s3_coal_dfn_and_plot_routing.py": 4.0,
    "tests/test_p0_bleedstop_regressions.py": 3.9,
    "tests/test_cases_bucket_validation.py": 3.8,
    "tests/test_batch_scheduler_ablation.py": 3.7,
    "tests/test_boost8_cross_verify.py": 3.4,
    "tests/test_theory_workbench_and_plot_router.py": 3.2,
    "tests/test_cases_docs_source.py": 2.7,
    "tests/test_s3_s4_hardening.py": 2.3,
    "tests/test_postprocess_presets_continuity.py": 2.2,
    "tests/test_wave_m1_mcp_runner.py": 2.0,
    "tests/test_stage3_redteam_invariants.py": 1.8,
}

# Heavy files split into AST-discovered test node chunks so no single file caps wall-clock above <10s.
_SPLIT_CHUNKS: dict[str, int] = {
    "tests/test_doc_tools_merged.py": 5,
    "tests/test_m4_roadmap_ir.py": 2,
    "tests/test_udec_conpty.py": 2,
    "tests/test_v2_pipeline_and_rsi_loop.py": 2,
}

_PASSED_RE = re.compile(r"(\d+)\s+passed")
_FAILED_RE = re.compile(r"(\d+)\s+(?:failed|error)")
_SKIPPED_RE = re.compile(r"(\d+)\s+skipped")
_DUR_RE = re.compile(r"^\s*([0-9]+\.[0-9]+)s\s+(?:call|setup|teardown)\s+(\S+)", re.M)


def discover_fast_suites(tests_dir: Path | None = None) -> list[str]:
    """Return all tests/test_*.py except frozen legacy/slow exclusions (auto-includes all future new tests)."""
    tdir = tests_dir or (ROOT / "tests")
    return [
        f"tests/{p.name}"
        for p in sorted(tdir.glob("test_*.py"))
        if p.name not in LEGACY_OR_SLOW_EXCLUSIONS
    ]


def _load_weights() -> dict[str, float]:
    weights = dict(_SEED_WEIGHTS)
    if TIMINGS_CACHE.is_file():
        try:
            cached = json.loads(TIMINGS_CACHE.read_text(encoding="utf-8"))
            if isinstance(cached, dict):
                for k, v in cached.items():
                    if isinstance(k, str) and isinstance(v, (int, float)) and v >= 0:
                        weights[k] = float(v)
        except Exception:
            pass
    return weights


def _save_weights(file_totals: dict[str, float]) -> None:
    if not file_totals:
        return
    try:
        TIMINGS_CACHE.parent.mkdir(parents=True, exist_ok=True)
        merged = _load_weights()
        for k, v in file_totals.items():
            merged[k] = round(v, 3)
        TIMINGS_CACHE.write_text(json.dumps(merged, indent=2, sort_keys=True), encoding="utf-8")
    except Exception:
        pass


def _ast_split_nodes(rel_path: str, n_chunks: int) -> list[list[str]]:
    """Split top-level test functions/classes of a slow file into n_chunks balanced nodeid lists (0-mock)."""
    fp = ROOT / rel_path
    if not fp.is_file() or n_chunks <= 1:
        return [[rel_path]]
    try:
        tree = ast.parse(fp.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return [[rel_path]]
    nodes: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            nodes.append(f"{rel_path}::{node.name}")
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            nodes.append(f"{rel_path}::{node.name}")
    if len(nodes) < n_chunks:
        return [[rel_path]]
    chunks: list[list[str]] = [[] for _ in range(n_chunks)]
    for i, nid in enumerate(nodes):
        chunks[i % n_chunks].append(nid)
    return [c for c in chunks if c]


def build_lpt_shards(suites: list[str], workers: int, weights: dict[str, float], enable_split: bool = True) -> list[list[str]]:
    """Longest-Processing-Time-first bin packing across isolated worker shards."""
    units: list[tuple[float, list[str]]] = []
    for s in suites:
        w = weights.get(s, 0.25)
        chunks = _SPLIT_CHUNKS.get(s, 1) if enable_split else 1
        if chunks > 1:
            split_lists = _ast_split_nodes(s, chunks)
            per_w = max(0.25, w / len(split_lists))
            for sub in split_lists:
                units.append((per_w, sub))
        else:
            units.append((w, [s]))
    units.sort(key=lambda item: item[0], reverse=True)
    shard_loads = [0.0] * workers
    shards: list[list[str]] = [[] for _ in range(workers)]
    for w, targets in units:
        idx = min(range(workers), key=lambda i: shard_loads[i])
        shards[idx].extend(targets)
        shard_loads[idx] += w
    # Keep heaviest shards first so thread pool submits them immediately
    paired = sorted(zip(shard_loads, shards), key=lambda x: x[0], reverse=True)
    return [sh for _, sh in paired if sh]


def _run_shard(idx: int, shard_targets: list[str], tmp_root: Path, durations: int, collect_timings: bool) -> tuple[int, int, float, str]:
    shard_dir = tmp_root / f"shard_{idx}"
    shard_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["ITASCA_DUAL_HOST_LOCK_PATH"] = str(shard_dir / "active_owner.lock")
    env.setdefault("MPLBACKEND", "Agg")
    dur_arg = ["--durations", "0"] if collect_timings else (["--durations", str(durations)] if durations > 0 else [])
    cmd = [
        sys.executable, "-m", "pytest", "-q",
        "-m", "not legacy_fork and not live_port and not slow",
        "--basetemp", str(shard_dir / "basetemp"),
        *dur_arg,
        *shard_targets,
    ]
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    dt = time.perf_counter() - t0
    return idx, proc.returncode, dt, (proc.stdout + proc.stderr)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="itasca-geolab zero-mock LPT parallel fast-rail CI")
    cpu = os.cpu_count() or 8
    default_w = min(20, max(4, cpu - 4))
    ap.add_argument("--workers", type=int, default=default_w, help=f"Parallel pytest shard workers (default {default_w})")
    ap.add_argument("--serial", action="store_true", help="Run all suites in a single sequential pytest process")
    ap.add_argument("--tier", choices=("all", "fast"), default="all", help="all: all suites (<10s); fast: pure-logic <0.5s suites (<2s)")
    ap.add_argument("--fast-threshold", type=float, default=0.15, help="Max per-file duration (s) included in --tier fast")
    ap.add_argument("--durations", type=int, default=0, help="Show top N slowest test durations globally")
    ap.add_argument("--update-timings", action="store_true", help="Refresh .pytest_cache/fast_ci_timings.json after run")
    args = ap.parse_args(argv)

    all_suites = discover_fast_suites()
    weights = _load_weights()
    if args.tier == "fast":
        suites = [s for s in all_suites if weights.get(s, 0.25) < args.fast_threshold]
    else:
        suites = all_suites

    eff_w = min(int(args.workers), 8) if (args.tier == "fast" and args.workers == default_w) else int(args.workers)
    workers = 1 if args.serial else max(1, min(eff_w, len(suites)))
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
            print(f"[fast-ci] running {len(suites)} suites (tier={args.tier}, serial)...")
            rc = subprocess.run(cmd, cwd=str(ROOT), env=env).returncode
            print(f"[fast-ci] completed in {time.perf_counter() - t0:.2f}s (workers=1, rc={rc})")
            return rc
        finally:
            shutil.rmtree(tmp_root, ignore_errors=True)

    shards = build_lpt_shards(suites, workers, weights, enable_split=(args.tier == "all"))
    need_timings = bool(args.update_timings or args.durations > 0 or (args.tier == "all" and not TIMINGS_CACHE.is_file()))
    print(f"[fast-ci] running {len(suites)} suites (tier={args.tier}) across {len(shards)} LPT workers (0-mock)...")

    tmp_root = Path(tempfile.mkdtemp(prefix="geolab_fast_ci_par_"))
    total_passed = total_failed = total_skipped = 0
    overall_rc = 0
    failed_outputs: list[tuple[int, str]] = []
    file_totals: dict[str, float] = {}
    all_durs: list[tuple[float, str]] = []
    shard_dts: list[float] = []
    try:
        with ThreadPoolExecutor(max_workers=len(shards)) as ex:
            futs = [ex.submit(_run_shard, i, sh, tmp_root, args.durations, need_timings) for i, sh in enumerate(shards)]
            for fut in as_completed(futs):
                idx, rc, dt, out = fut.result()
                shard_dts.append(dt)
                p_m, f_m, s_m = _PASSED_RE.findall(out), _FAILED_RE.findall(out), _SKIPPED_RE.findall(out)
                p_n = int(p_m[-1]) if p_m else 0
                f_n = int(f_m[-1]) if f_m else 0
                s_n = int(s_m[-1]) if s_m else 0
                total_passed += p_n
                total_failed += f_n
                total_skipped += s_n
                if need_timings:
                    for sec_s, nodeid in _DUR_RE.findall(out):
                        sec = float(sec_s)
                        fp = nodeid.split("::")[0]
                        file_totals[fp] = file_totals.get(fp, 0.0) + sec
                        all_durs.append((sec, nodeid))
                if rc != 0:
                    overall_rc = rc
                    failed_outputs.append((idx, out))
                print(f"  [shard {idx:2d}] rc={rc} items={len(shards[idx]):2d} passed={p_n:3d} skipped={s_n} failed={f_n} ({dt:.2f}s)")
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)

    wall = time.perf_counter() - t0
    if need_timings and overall_rc == 0 and args.tier == "all":
        _save_weights(file_totals)
    if args.durations > 0 and all_durs:
        all_durs.sort(reverse=True)
        print(f"\n=== TOP {args.durations} SLOWEST TESTS ===")
        for sec, nid in all_durs[:args.durations]:
            print(f"  {sec:6.2f}s  {nid}")
    for idx, out in failed_outputs:
        print(f"\n=== SHARD {idx} FAILURE OUTPUT ===\n{out[-3000:]}")
    skew = f"shard {min(shard_dts):.2f}s..{max(shard_dts):.2f}s" if shard_dts else "n/a"
    print(f"[fast-ci] TOTAL: {len(suites)} suites (tier={args.tier}), {total_passed} passed, {total_skipped} skipped, {total_failed} failed in {wall:.2f}s ({skew}, workers={len(shards)}, rc={overall_rc})")
    return overall_rc


if __name__ == "__main__":
    raise SystemExit(main())
