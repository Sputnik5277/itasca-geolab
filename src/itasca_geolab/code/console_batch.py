"""Headless multi-process PFC3D 9.0 console batch orchestrator & MCP tool (`itasca_console_batch`).

Sliced for maintainability (<= 450 L):
- Scheduling & SHA256 resume: `code/batch_scheduler.py`
- Isolated per-.sav extraction: `code/sav_extractor.py`
- Full-lifecycle sub-phase timing spans + `envelope_v2` timing passthrough: `execution/timing_ledger.py`
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from ..envelope_v2 import build_v2
from .sav_extractor import run_console_fail_fast
from ..execution.timing_ledger import (
    build_envelope_timing,
    infer_phase_from_script,
    parse_log_stage_spans,
    record_timing_span,
    resolve_ledger_path,
)
from ..execution_contract import new_request_id
from .batch_scheduler import (  # noqa: F401
    DEFAULT_CONSOLE_EXE, DEFAULT_MAX_TOTAL_THREADS,
    _restore_default_threads,
    _wrap_script_with_threads,
    compute_script_fingerprint,
    estimate_script_weight,
    next_trial_dir,
    schedule_lpt_waves,
    should_skip_completed,
)
from .sav_extractor import (  # noqa: F401
    build_isolated_extract_script,
    classify_extract_outcome,
    extract_sav_isolated,
    reconcile_log_and_his_peaks,
)
from .console_fail_fast import detect_branch_retry_spin, detect_console_failure_reason


def run_batch(
    scripts: list[Path],
    *,
    console_exe: str = DEFAULT_CONSOLE_EXE,
    workers: int = 6,
    threads_per_worker: int = 2,
    restore_threads: int = 16,
    timeout_sec: int = 1800,
    heavy_timeout_sec: int = 3600,
    max_total_threads: int = DEFAULT_MAX_TOTAL_THREADS,
    auto_schedule: bool = True,
    fail_fast: bool = False,
    trials_dir: Path | None = None,
    telemetry_path: Path | None = None,
    previous_telemetry: dict[str, Any] | None = None,
    resume: bool = False,
    skip_preflight: bool = False,
) -> dict[str, Any]:
    if not scripts:
        raise ValueError("scripts list must not be empty")
    if not os.path.isfile(console_exe):
        raise FileNotFoundError(f"Console executable not found: {console_exe}")
    from .pfc_script_hygiene import admit_batch_scripts
    admit_batch_scripts(scripts, skip_preflight=skip_preflight)

    exec_id = new_request_id()
    run_dir = next_trial_dir(trials_dir) if trials_dir else Path(tempfile.mkdtemp(prefix="pfc_batch_"))
    run_dir.mkdir(parents=True, exist_ok=True)
    abort_event = threading.Event()
    t_wall0 = time.perf_counter()

    prev_map: dict[str, dict[str, Any]] = {}
    if resume and isinstance(previous_telemetry, dict):
        for job in previous_telemetry.get("jobs") or []:
            if isinstance(job, dict) and job.get("script"):
                prev_map[str(Path(job["script"]).resolve())] = job

    if auto_schedule:
        waves = schedule_lpt_waves(
            scripts,
            workers=workers,
            max_total_threads=max_total_threads,
            heavy_timeout_sec=max(timeout_sec, heavy_timeout_sec),
            light_timeout_sec=timeout_sec,
        )
    else:
        waves = [{
            "wave": 1,
            "wave_active": min(max(1, workers), len(scripts)),
            "threads": threads_per_worker,
            "timeout_sec": timeout_sec,
            "items": [{"orig_idx": i, "script": Path(s), **estimate_script_weight(Path(s))} for i, s in enumerate(scripts)],
        }]

    def _run_one(item: dict[str, Any], wave_no: int, job_threads: int, job_timeout: int) -> dict[str, Any]:
        idx = int(item["orig_idx"])
        scr: Path = Path(item["script"])
        sha = compute_script_fingerprint(scr) if scr.is_file() else ""
        prev_job = prev_map.get(str(scr.resolve()))
        if resume and should_skip_completed(prev_job, sha):
            return {
                "script": str(scr), "script_sha256": sha, "status": "SUCCEEDED", "rc": 0,
                "skipped": True, "resumed_from_cache": True, "elapsed_sec": 0.0,
                "wave": wave_no, "threads": job_threads, "is_heavy": item["is_heavy"], "weight": item["weight"],
            }
        if abort_event.is_set():
            return {
                "script": str(scr), "script_sha256": sha, "status": "INTERRUPTED", "rc": -1,
                "skipped": True, "elapsed_sec": 0.0, "wave": wave_no, "threads": job_threads,
                "is_heavy": item["is_heavy"], "weight": item["weight"],
            }
        wrapped = _wrap_script_with_threads(scr, run_dir, job_threads, job_idx=idx)
        log_file = run_dir / f"{idx:02d}_{scr.stem}.log"
        t0 = time.perf_counter()
        rc, status, err_tail = -1, "FAILED", ""
        rc, out_s, err_s, timed_out = run_console_fail_fast(
            [console_exe, "call", str(wrapped)], timeout_sec=job_timeout
        )
        if timed_out:
            status = "UNKNOWN"
            err_tail = f"Timeout after {job_timeout}s (status=UNKNOWN; inspect log before retrying)"
            log_file.write_text(out_s, encoding="utf-8")
        else:
            out_txt = out_s + ("\nSTDERR:\n" + err_s if err_s else "")
            log_file.write_text(out_txt, encoding="utf-8")
            if err_s in ("CORRUPT_SAV_MODAL_KILLED", "CONSOLE_SYNTAX_ERROR_KILLED") or err_s.startswith("CONSOLE_TRACEBACK_OR_ERROR:"):
                err_tail = err_s
            elif (reason := detect_console_failure_reason(out_txt)) is not None:
                rc = rc if rc != 0 else 2
                err_tail = reason
            status = "SUCCEEDED" if rc == 0 else "FAILED"
        dt = round(time.perf_counter() - t0, 3)
        if rc != 0 and fail_fast:
            abort_event.set()
        return {
            "script": str(scr), "script_sha256": sha, "status": status, "rc": rc,
            "skipped": False, "elapsed_sec": dt, "wave": wave_no, "threads": job_threads,
            "timeout_sec": job_timeout, "is_heavy": item["is_heavy"], "weight": item["weight"],
            "log": str(log_file), "error": err_tail,
        }

    records: list[dict[str, Any]] = []
    try:
        for w in waves:
            w_items = w["items"]
            with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(w_items))) as ex:
                futs = [ex.submit(_run_one, it, int(w["wave"]), int(w["threads"]), int(w["timeout_sec"])) for it in w_items]
                for fut in concurrent.futures.as_completed(futs):
                    records.append(fut.result())
    finally:
        _restore_default_threads(console_exe, restore_threads)

    wall_sec = round(time.perf_counter() - t_wall0, 3)
    records.sort(key=lambda r: r["script"])
    sum_job_sec = round(sum(r["elapsed_sec"] for r in records if not r["skipped"]), 3)
    ok_count = sum(1 for r in records if r["rc"] == 0 and (not r["skipped"] or r.get("resumed_from_cache")))
    unknown_count = sum(1 for r in records if r.get("status") == "UNKNOWN")
    speedup = round(sum_job_sec / wall_sec, 2) if wall_sec > 0 else 0.0
    overall_state = "UNKNOWN" if unknown_count > 0 else ("SUCCEEDED" if ok_count == len(scripts) else "FAILED")

    span_ids: list[str] = []
    ledger_p = resolve_ledger_path(run_dir, require_existing_evidence=False)
    if ledger_p is not None:
        cid = run_dir.parent.name if run_dir.parent else run_dir.name
        for r in records:
            log_txt = Path(r["log"]).read_text(encoding="utf-8", errors="replace") if r.get("log") and Path(r["log"]).is_file() else ""
            sub_spans = parse_log_stage_spans(
                log_txt,
                case_id=cid,
                source_tool="console_batch",
                branch_tag=Path(r["script"]).stem,
                total_elapsed_ms=float(r.get("elapsed_sec") or 0.0) * 1000.0,
                execution_id=exec_id,
                threads=r.get("threads"),
                wave=r.get("wave"),
                status=str(r.get("status") or ("SUCCEEDED" if r.get("rc") == 0 else "FAILED")),
                default_phase=infer_phase_from_script(r["script"], default="loading_solve"),
                artifacts=[r["log"]] if r.get("log") else [],
            )
            for sp_args in sub_spans:
                rec = record_timing_span(ledger_p, update_global_index=True, **sp_args)
                span_ids.append(rec["span_id"])

    timing_meta = build_envelope_timing(ledger_p, span_ids=span_ids, phase="loading_solve", duration_ms=wall_sec * 1000.0)
    telemetry = {
        "execution_id": exec_id, "state": overall_state, "workers": workers,
        "threads_per_worker": threads_per_worker, "auto_schedule": auto_schedule,
        "wave_count": len(waves), "budget": (waves[0].get("budget") if waves else None),
        "waves": [
            {"wave": w["wave"], "wave_active": w["wave_active"], "threads": w["threads"],
             "timeout_sec": w["timeout_sec"], "scripts": [str(it["script"]) for it in w["items"]]}
            for w in waves
        ],
        "total_scripts": len(scripts), "ok_count": ok_count, "unknown_count": unknown_count,
        "wall_sec": wall_sec, "sum_job_sec": sum_job_sec, "concurrency_speedup": speedup,
        "run_dir": str(run_dir), "jobs": records, "timing": timing_meta,
        "retry_spin_warning": detect_branch_retry_spin(scripts, trials_dir),
    }
    out_p = telemetry_path or (run_dir / "batch_telemetry.json")
    out_p.write_text(json.dumps(telemetry, ensure_ascii=False, indent=2), encoding="utf-8")
    return telemetry


def run_console_batch_action(
    *,
    action: str,
    scripts: list[str] | None = None,
    sav_paths: list[str] | None = None,
    out_dir: str | None = None,
    telemetry_path: str | None = None,
    workers: int = 6,
    max_total_threads: int = DEFAULT_MAX_TOTAL_THREADS,
    timeout_sec: int = 1800,
    heavy_timeout_sec: int = 3600,
    resume: bool = True,
    extract_profile: Literal["energy", "wave_m1", "coupled_m1"] = "energy",
    helper_py: str | None = None,
    extract_dir: str | None = None,
    extract_dirs: list[str] | None = None,
    case_labels: list[str] | None = None,
    study_preset: str | None = None,
    modules: list[str] | None = None,
    render_plots: bool = True,
    render_review_path: str | None = None,
    require_native_3c: bool = True,
    case_label: str = "case",
    plane: str = "xz",
    young_modulus: float = 10e9,
    poisson_ratio: float = 0.25,
    d_thresh: float = 0.008,
    dt_thresh: float = 0.05,
    runner: Any = None,
) -> dict[str, Any]:
    tool_name = "itasca_console_batch"
    exec_id = new_request_id()
    try:
        if action == "plan":
            if not scripts:
                raise ValueError("scripts list is required for action='plan'")
            waves = schedule_lpt_waves(
                [Path(s) for s in scripts], workers=workers, max_total_threads=max_total_threads,
                heavy_timeout_sec=heavy_timeout_sec, light_timeout_sec=timeout_sec,
            )
            serialized = [
                {
                    "wave": w["wave"], "wave_active": w["wave_active"], "threads": w["threads"],
                    "timeout_sec": w["timeout_sec"],
                    "scripts": [
                        {"path": str(it["script"]), "weight": it["weight"], "is_heavy": it["is_heavy"],
                         "sha256": compute_script_fingerprint(it["script"]) if it["script"].is_file() else None}
                        for it in w["items"]
                    ],
                }
                for w in waves
            ]
            return build_v2(
                tool_name, ok=True, state="SUCCEEDED", execution_id=exec_id,
                data={"wave_count": len(serialized), "waves": serialized},
                next_actions=["Review LPT waves and run via action='run'"],
            )

        if action == "status":
            if not telemetry_path or not Path(telemetry_path).is_file():
                raise FileNotFoundError(f"Telemetry file not found: {telemetry_path}")
            doc = json.loads(Path(telemetry_path).read_text(encoding="utf-8"))
            st = str(doc.get("state", "UNKNOWN"))
            if st not in {"NOT_APPLICABLE", "RUNNING", "SUCCEEDED", "FAILED", "INTERRUPTED", "UNKNOWN"}:
                st = "UNKNOWN"
            return build_v2(
                tool_name, ok=(st == "SUCCEEDED"), state=st, execution_id=doc.get("execution_id") or exec_id,
                data=doc, timing=doc.get("timing"),
                next_actions=["Inspect UNKNOWN/FAILED jobs before retrying"] if st != "SUCCEEDED" else ["Proceed to extract_sav or closeout"],
            )

        if action == "extract_sav":
            if not sav_paths or not out_dir:
                raise ValueError("sav_paths and out_dir are required for action='extract_sav'")
            res = extract_sav_isolated(
                [Path(p) for p in sav_paths],
                Path(out_dir),
                timeout_sec=min(timeout_sec, 600),
                extract_profile=extract_profile,
                helper_py_path=Path(helper_py) if helper_py else None,
                runner=runner,
            )
            st = res["state"]
            return build_v2(
                tool_name, ok=(st == "SUCCEEDED"), state=st, execution_id=res["execution_id"],
                data=res, timing=res.get("timing"),
                error=None if st == "SUCCEEDED" else {"code": "extract_sav_incomplete", "message": f"corrupt={res['corrupt_sav']}, unknown={res['unknown']}"},
                next_actions=["Inspect CORRUPT_SAV items (re-save clean base .sav) or read extract_sav_summary.json"],
            )

        if action == "analyze_wave_m1":
            if extract_dirs:
                from ..monitor.continuity_runner import run_wave_m1_continuity_suite
                res = run_wave_m1_continuity_suite(
                    extract_dirs=extract_dirs, out_dir=out_dir, case_labels=case_labels,
                    study_preset=study_preset or "moisture_diffusion_ucs", render_modules=modules,
                    render_plots=render_plots, render_review_path=render_review_path,
                    require_native_3c=require_native_3c, plane=plane,
                    young_modulus=young_modulus, poisson_ratio=poisson_ratio,
                    d_thresh=d_thresh, dt_thresh=dt_thresh,
                )
            else:
                if not extract_dir:
                    raise ValueError("extract_dir or extract_dirs is required for action='analyze_wave_m1'")
                from ..monitor.wave_m1_runner import run_wave_m1_analysis
                res = run_wave_m1_analysis(
                    extract_dir=extract_dir, out_dir=out_dir, modules=modules,
                    render_plots=render_plots, render_review_path=render_review_path,
                    require_native_3c=require_native_3c, case_label=case_label, plane=plane,
                    young_modulus=young_modulus, poisson_ratio=poisson_ratio,
                    d_thresh=d_thresh, dt_thresh=dt_thresh,
                )
            ok = bool(res.get("ok"))
            return build_v2(
                tool_name, ok=ok, state=str(res.get("state", "SUCCEEDED" if ok else "FAILED")),
                execution_id=str(res.get("execution_id") or exec_id),
                data=res, timing=res.get("timing"),
                error=None if ok else {"code": str(res.get("error_code", "wave_m1_error")), "message": str(res.get("error_message", "Wave M1 analysis failed"))},
                next_actions=["Inspect rendered PNGs via native read_file (5-point check)"] if ok and res.get("rendered_pngs") else ["Verify native 3c_2curve PASS before rendering Wave M1 plots" if not ok else "Read wave_m1_analysis_summary.json / ae_events.csv"],
            )

        if action == "run":
            if not scripts:
                raise ValueError("scripts list is required for action='run'")
            prev_doc = json.loads(Path(telemetry_path).read_text(encoding="utf-8")) if resume and telemetry_path and Path(telemetry_path).is_file() else None
            res = run_batch(
                [Path(s) for s in scripts], workers=workers, max_total_threads=max_total_threads,
                timeout_sec=timeout_sec, heavy_timeout_sec=heavy_timeout_sec,
                trials_dir=Path(out_dir) if out_dir else None,
                telemetry_path=Path(telemetry_path) if telemetry_path else None,
                previous_telemetry=prev_doc, resume=resume,
            )
            st = res["state"]
            return build_v2(
                tool_name, ok=(st == "SUCCEEDED"), state=st, execution_id=res["execution_id"],
                data=res, timing=res.get("timing"),
                error=None if st == "SUCCEEDED" else {"code": "batch_incomplete", "message": f"ok={res['ok_count']}/{res['total_scripts']}, unknown={res['unknown_count']}"},
                next_actions=["Run action='extract_sav' on output .sav files"] if st == "SUCCEEDED" else ["Inspect failed/UNKNOWN logs; do not blind-retry"],
            )

        raise ValueError(f"Unsupported action '{action}'")
    except Exception as exc:
        return build_v2(
            tool_name, ok=False, state="FAILED", execution_id=exec_id,
            error={"code": "console_batch_error", "message": str(exc)},
            next_actions=["Check script/sav paths and retry"],
        )


def register(mcp: FastMCP) -> None:
    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False,
        )
    )
    def itasca_console_batch(
        action: Literal["plan", "run", "status", "extract_sav", "analyze_wave_m1"] = Field(
            ...,
            description="Operation: 'plan' LPT wave schedule, 'run' headless batch with SHA256 resume, 'status' read telemetry, 'extract_sav' isolated per-.sav extraction, or 'analyze_wave_m1' deterministic AE/Wave-M1/Block-4 analysis & plotting.",
        ),
        scripts: list[str] | None = Field(
            None, description="action=plan|run: list of absolute .p3dat/.p3fis script paths to schedule or execute.",
        ),
        sav_paths: list[str] | None = Field(
            None, description="action=extract_sav: list of .sav paths to extract in isolated single-process headless consoles (never looped in GUI).",
        ),
        out_dir: str | None = Field(
            None, description="action=run|extract_sav: output directory for versioned trial logs or isolated extract_sav summaries.",
        ),
        telemetry_path: str | None = Field(
            None, description="action=status|run: path to batch_telemetry.json for reading status or SHA256-verified resume.",
        ),
        workers: int = Field(
            6, description="action=plan|run: maximum concurrent console workers per wave (default 6; heavy waves auto-capped).",
        ),
        max_total_threads: int = Field(
            0, description="action=plan|run: total host CPU thread budget (0=auto dynamic from CPU/RAM/active solvers; >0 explicit override).",
        ),
        timeout_sec: int = Field(
            1800, description="action=plan|run|extract_sav: per-job timeout in seconds for light scripts (timeouts report state=UNKNOWN).",
        ),
        heavy_timeout_sec: int = Field(
            3600, description="action=plan|run: per-job timeout in seconds for heavy Wave-1 scripts.",
        ),
        resume: bool = Field(
            True, description="action=run: skip prior SUCCEEDED jobs only when their script SHA256 matches identically.",
        ),
        extract_profile: Literal["energy", "wave_m1", "coupled_m1"] = Field(
            "energy", description="action=extract_sav: 'energy', 'wave_m1', or 'coupled_m1' (FLAC3D-PFC coupled).",
        ),
        helper_py: str | None = Field(
            None, description="action=extract_sav: optional absolute path to a custom read-only Python helper invoked via terminal program call.",
        ),
        extract_dir: str | None = Field(
            None, description="action=analyze_wave_m1: single-case directory produced by extract_sav(extract_profile='wave_m1'|'coupled_m1').",
        ),
        extract_dirs: list[str] | None = Field(
            None, description="action=analyze_wave_m1: ordered multi-case/multi-stage directories for background all-monitors + <=2 continuous comparison plots.",
        ),
        case_labels: list[str] | None = Field(
            None, description="action=analyze_wave_m1: labels matching extract_dirs (e.g. ['Dry','D=1e-8','D=1e-7']).",
        ),
        study_preset: str | None = Field(
            None, description="action=analyze_wave_m1: preset ('moisture_diffusion_ucs'|'triaxial_pillar_coupling'|'brazilian_fracture_indentation'|'slope_seepage_coupling').",
        ),
        modules: list[str] | None = Field(
            None, description="action=analyze_wave_m1: subset of ['ae','rose_3d','sff','energy','kde','stereonet','crosshair'] (default ['ae']).",
        ),
        render_plots: bool = Field(
            True, description="action=analyze_wave_m1: render 2400x1600 Wave M1 PNGs (guarded by native 3c PASS when require_native_3c=True).",
        ),
        render_review_path: str | None = Field(
            None, description="action=analyze_wave_m1: optional path to render-review.json verifying native 3c_2curve PASS.",
        ),
        require_native_3c: bool = Field(
            True, description="action=analyze_wave_m1: enforce verified native 3c_2curve PASS before rendering Wave M1 figures.",
        ),
        case_label: str = Field(
            "case", description="action=analyze_wave_m1: human-readable case label shown in summaries and figure titles.",
        ),
        plane: str = Field(
            "xz", description="action=analyze_wave_m1: 2D projection plane ('xz', 'xy', or 'yz') for KDE/crosshair/2D fabric stats.",
        ),
        young_modulus: float = Field(
            10e9, description="action=analyze_wave_m1: Young modulus (Pa) used for deterministic 3D moment tensor AE inversion.",
        ),
        poisson_ratio: float = Field(
            0.25, description="action=analyze_wave_m1: Poisson ratio used for deterministic 3D moment tensor AE inversion.",
        ),
        d_thresh: float = Field(
            0.008, description="action=analyze_wave_m1: spatial union-find clustering threshold (m) for AE crack grouping.",
        ),
        dt_thresh: float = Field(
            0.05, description="action=analyze_wave_m1: temporal union-find clustering threshold (s) for AE crack grouping.",
        ),
    ) -> dict[str, Any]:
        """Plan/run headless LPT PFC9 console batches, extract .sav snapshots, and run Wave M1 AE/fabric/energy analysis."""
        return run_console_batch_action(
            action=action, scripts=scripts, sav_paths=sav_paths, out_dir=out_dir,
            telemetry_path=telemetry_path, workers=workers, max_total_threads=max_total_threads,
            timeout_sec=timeout_sec, heavy_timeout_sec=heavy_timeout_sec, resume=resume,
            extract_profile=extract_profile, helper_py=helper_py, extract_dir=extract_dir, extract_dirs=extract_dirs, case_labels=case_labels, study_preset=study_preset,
            modules=modules, render_plots=render_plots, render_review_path=render_review_path,
            require_native_3c=require_native_3c, case_label=case_label, plane=plane,
            young_modulus=young_modulus, poisson_ratio=poisson_ratio,
            d_thresh=d_thresh, dt_thresh=dt_thresh,
        )


def main() -> int:
    ap = argparse.ArgumentParser(description="Headless multi-process PFC3D 9.0 console batch runner")
    ap.add_argument("scripts", nargs="+", help="Paths to .p3dat/.p3fis batch scripts")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--threads-per-worker", type=int, default=2)
    ap.add_argument("--restore-threads", type=int, default=16)
    ap.add_argument("--timeout", type=int, default=1800)
    ap.add_argument("--fail-fast", action="store_true")
    ap.add_argument("--trials-dir", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--console-exe", default=DEFAULT_CONSOLE_EXE)
    args = ap.parse_args()

    res = run_batch(
        [Path(s) for s in args.scripts], console_exe=args.console_exe, workers=args.workers,
        threads_per_worker=args.threads_per_worker, restore_threads=args.restore_threads,
        timeout_sec=args.timeout, fail_fast=args.fail_fast, trials_dir=args.trials_dir, telemetry_path=args.out,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["ok_count"] == res["total_scripts"] else 2
