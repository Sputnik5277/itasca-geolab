"""Tests for dynamic host-aware batch scheduling and batch_scheduler bug fixes (i9-13900K ablation)."""
from __future__ import annotations

from pathlib import Path

from itasca_personal.code import batch_scheduler as bs


def test_wrap_script_with_job_idx_prevents_same_basename_overwrite(tmp_path: Path) -> None:
    """Bug B1: scripts with identical basename in different dirs must not overwrite each other."""
    d_a = tmp_path / "branch_a"
    d_b = tmp_path / "branch_b"
    d_a.mkdir(); d_b.mkdir()
    sa = d_a / "run.p3dat"
    sb = d_b / "run.p3dat"
    sa.write_text("program threads 16\n; branch A\nmodel new\n", encoding="utf-8")
    sb.write_text("program threads 16\n; branch B\nmodel new\n", encoding="utf-8")
    dest = tmp_path / "trial_v1"
    dest.mkdir()

    wa = bs._wrap_script_with_threads(sa, dest, 8, job_idx=0)
    wb = bs._wrap_script_with_threads(sb, dest, 8, job_idx=1)
    assert wa != wb
    assert "; branch A" in (dest / "00_body_run.p3dat").read_text(encoding="utf-8")
    assert "; branch B" in (dest / "01_body_run.p3dat").read_text(encoding="utf-8")


def test_short_heavy_timeout_is_respected(tmp_path: Path) -> None:
    """Bug B4: explicit heavy_timeout_sec < 3600 must not be silently forced to 3600."""
    heavy = tmp_path / "heavy.p3dat"
    heavy.write_text("model new\nmodel cycle 80000\n", encoding="utf-8")
    waves = bs.schedule_lpt_waves([heavy], workers=4, max_total_threads=24, heavy_timeout_sec=300)
    assert waves[0]["timeout_sec"] == 300


def test_dynamic_budget_idle_busy_low_mem_and_explicit_override(tmp_path: Path) -> None:
    """Dynamic budget adapts to 32t idle (4x8 / 6x5), active solver yield, low-mem OOM guard, and explicit cap."""
    # 1. Idle i9-13900K (32t, 42 GB free, 0 active solvers) -> 32t, heavy_conc=4, tpw<=8
    b_idle = bs.compute_dynamic_thread_budget(logical_cores=32, avail_mem_gb=42.0, active_solvers=0)
    assert b_idle["max_total_threads"] == 32
    assert b_idle["max_heavy_conc"] == 4
    assert b_idle["max_threads_per_worker"] == 8

    # 2. 1 active solver running in another window -> yields 8t (24t, heavy_conc=3)
    b_busy = bs.compute_dynamic_thread_budget(logical_cores=32, avail_mem_gb=28.0, active_solvers=1)
    assert b_busy["max_total_threads"] == 24
    assert b_busy["max_heavy_conc"] == 3

    # 3. Low free memory (14 GB free, 3 GB/heavy) -> mem guard caps heavy_conc <= 2
    b_low = bs.compute_dynamic_thread_budget(logical_cores=32, avail_mem_gb=14.0, active_solvers=0)
    assert b_low["max_heavy_conc"] == 2

    # 4. Schedule 4 heavy jobs on idle 32t -> 1 wave 4x8; 1 heavy job -> capped at 1x8 (not 32t!)
    heavies = []
    for i in range(4):
        p = tmp_path / f"h{i}.p3dat"
        p.write_text("model new\nmodel cycle 80000\n", encoding="utf-8")
        heavies.append(p)
    w4 = bs.schedule_lpt_waves(heavies, workers=6, max_total_threads=32)
    assert len(w4) == 1 and w4[0]["wave_active"] == 4 and w4[0]["threads"] == 8

    w1 = bs.schedule_lpt_waves(heavies[:1], workers=6, max_total_threads=32)
    assert len(w1) == 1 and w1[0]["wave_active"] == 1 and w1[0]["threads"] == 8

    # 5. 6 light jobs on 32t -> 6x5 (30t total)
    lights = []
    for i in range(6):
        p = tmp_path / f"l{i}.p3dat"
        p.write_text("model new\nmodel cycle 2000\n", encoding="utf-8")
        lights.append(p)
    w6 = bs.schedule_lpt_waves(lights, workers=6, max_total_threads=32)
    assert len(w6) == 1 and w6[0]["wave_active"] == 6 and w6[0]["threads"] == 5

    # 6. Explicit max_total_threads=16 overrides auto
    w_exp = bs.schedule_lpt_waves(heavies[:2], workers=6, max_total_threads=16)
    assert w_exp[0]["wave_active"] == 2 and w_exp[0]["threads"] == 8


def test_probe_host_resources_live_fast() -> None:
    """Live host resource probe returns valid cores/RAM/active_solvers without external deps."""
    info = bs.probe_host_resources()
    assert info["logical_cores"] >= 1
    assert info["avail_mem_gb"] > 0.5
    assert info["active_solvers"] >= 0
