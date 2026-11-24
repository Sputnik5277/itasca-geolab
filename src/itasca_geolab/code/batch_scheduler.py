"""Tier-1 LPT wave scheduler, dynamic host-aware thread budgeting, and SHA256 fingerprinting."""
from __future__ import annotations

import ctypes
import hashlib
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from .env_fingerprint import collect_env_fingerprint

DEFAULT_CONSOLE_EXE = r"D:\Program Files\Itasca\ItascaSoftware900\exe64\pfc3d900_console.exe"
DEFAULT_MAX_TOTAL_THREADS = 0  # 0 = auto dynamic budget (adapts to CPU cores, free RAM, active solvers)
MAX_HEAVY_CONCURRENCY = 4
MAX_THREADS_PER_WORKER = 8
RESERVED_FREE_MEM_GB = 8.0
MIN_GB_PER_HEAVY_WORKER = 3.0
_SOLVER_PROC_RE = re.compile(r"^(?:pfc|flac|3dec|udec)[a-z0-9_]*(?:console|gui)[a-z0-9_]*\.exe$", re.IGNORECASE)


def _avail_physical_mem_gb() -> float:
    """Zero-dependency free physical RAM probe (<1ms on Windows via GlobalMemoryStatusEx)."""
    if os.name == "nt":
        try:
            class _MemStat(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]
            st = _MemStat()
            st.dwLength = ctypes.sizeof(_MemStat)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return st.ullAvailPhys / (1024.0 ** 3)
        except Exception:
            pass
    try:
        pages = os.sysconf("SC_AVPHYS_PAGES")
        psize = os.sysconf("SC_PAGE_SIZE")
        if pages > 0 and psize > 0:
            return (pages * psize) / (1024.0 ** 3)
    except Exception:
        pass
    return 32.0


def _count_active_console_solvers() -> int:
    """Count running headless Itasca console solvers so concurrent batches yield CPU cores."""
    if os.name != "nt":
        return 0
    try:
        out = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3,
        ).stdout
        cnt = 0
        for ln in out.splitlines():
            parts = ln.split(",")
            if parts:
                exe_name = parts[0].strip().strip('"')
                if _SOLVER_PROC_RE.match(exe_name):
                    cnt += 1
        return cnt
    except Exception:
        return 0


def probe_host_resources() -> dict[str, Any]:
    """Read live logical CPU count, available physical RAM (GB), and active console solvers."""
    return {
        "logical_cores": int(os.cpu_count() or 16),
        "avail_mem_gb": round(_avail_physical_mem_gb(), 2),
        "active_solvers": int(_count_active_console_solvers()),
    }


def compute_dynamic_thread_budget(
    *,
    logical_cores: int | None = None,
    avail_mem_gb: float | None = None,
    active_solvers: int | None = None,
    max_sav_mb: float = 0.0,
    requested_max_threads: int = 0,
) -> dict[str, Any]:
    """Compute host-aware thread/concurrency budget (i9-13900K ablation: 4x8 heavy / 6x5 light when idle)."""
    if logical_cores is None or avail_mem_gb is None or active_solvers is None:
        live = probe_host_resources()
        logical_cores = live["logical_cores"] if logical_cores is None else logical_cores
        avail_mem_gb = live["avail_mem_gb"] if avail_mem_gb is None else avail_mem_gb
        active_solvers = live["active_solvers"] if active_solvers is None else active_solvers
    cores = max(2, int(logical_cores))
    free_gb = max(0.0, float(avail_mem_gb))
    active = max(0, int(active_solvers))
    mem_per_heavy = max(MIN_GB_PER_HEAVY_WORKER, (max(0.0, float(max_sav_mb)) / 100.0) * 3.0)
    mem_heavy_cap = max(1, int(max(0.0, free_gb - RESERVED_FREE_MEM_GB) // mem_per_heavy))
    if int(requested_max_threads or 0) > 0:
        total = int(requested_max_threads)
        mode = "explicit"
        heavy_cap = max(1, min(MAX_HEAVY_CONCURRENCY, total // 4, mem_heavy_cap))
    else:
        cpu_cap = max(8, min(32, cores))
        total = max(8, cpu_cap - active * 8)
        cpu_heavy_cap = max(1, min(MAX_HEAVY_CONCURRENCY, total // 8))
        heavy_cap = max(1, min(cpu_heavy_cap, mem_heavy_cap))
        mode = "auto"
    return {
        "mode": mode,
        "max_total_threads": total,
        "max_heavy_conc": heavy_cap,
        "max_threads_per_worker": MAX_THREADS_PER_WORKER,
        "logical_cores": cores,
        "avail_mem_gb": round(free_gb, 2),
        "active_solvers": active,
    }


_PROGRAM_CALL_RE = re.compile(r"^\s*program\s+call\s+(?:\'([^\']+)\'|\"([^\"]+)\"|([^\s;]+))", re.IGNORECASE)
_CFG_REF_RE = re.compile(r"[\'\"]([^\'\"]+\.json)[\'\"]", re.IGNORECASE)
_SCRIPT_EXTS = {".p3dat", ".p3fis", ".f3dat", ".f3fis", ".dat", ".fis"}


def collect_script_dependencies(script_path: Path, *, max_depth: int = 2) -> list[Path]:
    """Recursively collect entry script, `program call` children (<=max_depth), and sibling/referenced cfg.json."""
    root = Path(script_path).resolve()
    ordered: list[Path] = []
    seen: set[Path] = set()

    def _visit(cur: Path, depth: int) -> None:
        if cur in seen or not cur.is_file():
            return
        seen.add(cur)
        ordered.append(cur)
        if depth >= max_depth or cur.suffix.lower() not in _SCRIPT_EXTS:
            return
        try:
            text = cur.read_text(encoding="utf-8", errors="replace")
        except Exception:
            return
        sib_cfg = cur.parent / "cfg.json"
        if sib_cfg.is_file() and sib_cfg.resolve() not in seen:
            seen.add(sib_cfg.resolve())
            ordered.append(sib_cfg.resolve())
        for ln in text.splitlines():
            s = ln.lstrip()
            if not s or s.startswith(";"):
                continue
            m = _PROGRAM_CALL_RE.match(ln)
            if m:
                target = (m.group(1) or m.group(2) or m.group(3) or "").strip()
                if target:
                    cand = Path(target)
                    cand = cand.resolve() if cand.is_absolute() else (cur.parent / cand).resolve()
                    _visit(cand, depth + 1)
            for cm in _CFG_REF_RE.finditer(ln):
                cpath = Path(cm.group(1).strip())
                cpath = cpath.resolve() if cpath.is_absolute() else (cur.parent / cpath).resolve()
                if cpath.is_file() and cpath not in seen:
                    seen.add(cpath)
                    ordered.append(cpath)

    _visit(root, 0)
    return ordered


def compute_script_fingerprint(script_path: Path) -> str:
    """Return deterministic SHA256 hex digest covering entry script + `program call` children + cfg.json."""
    deps = collect_script_dependencies(Path(script_path), max_depth=2)
    if len(deps) <= 1:
        return hashlib.sha256(Path(script_path).read_bytes()).hexdigest()
    h = hashlib.sha256()
    root_dir = Path(script_path).resolve().parent
    for dep in deps:
        try:
            rel = dep.relative_to(root_dir).as_posix()
        except ValueError:
            rel = dep.as_posix()
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(hashlib.sha256(dep.read_bytes()).digest())
        h.update(b"\n")
    return h.hexdigest()


def should_skip_completed(prev_job: dict[str, Any] | None, current_sha256: str) -> bool:
    """Only skip a prior batch job if it succeeded AND its script SHA256 matches identically."""
    if not isinstance(prev_job, dict):
        return False
    status = str(prev_job.get("status", "")).upper()
    rc = prev_job.get("rc")
    prev_sha = prev_job.get("script_sha256")
    return (status == "SUCCEEDED" or (status == "" and rc == 0)) and bool(prev_sha) and prev_sha == current_sha256


def next_trial_dir(trials_root: Path) -> Path:
    """Create non-overwriting versioned v1, v2, ... trial directory."""
    trials_root.mkdir(parents=True, exist_ok=True)
    nums = [int(m.group(1)) for p in trials_root.iterdir() if p.is_dir() and (m := re.fullmatch(r"v(\d+)", p.name))]
    out = trials_root / f"v{(max(nums) + 1) if nums else 1}"
    out.mkdir(parents=True, exist_ok=False)
    return out


_PROG_THREADS_LINE_RE = re.compile(r"^\s*program\s+threads\s+\d+\b.*$", re.IGNORECASE)


def _wrap_script_with_threads(src: Path, dest_dir: Path, threads: int, *, job_idx: int | None = None) -> Path:
    """Write an isolated wrapper + sanitized copy stripping hardcoded `program threads` without basename races."""
    src_resolved = src.resolve()
    raw_lines = src_resolved.read_text(encoding="utf-8", errors="replace").splitlines()
    sanitized_lines = [
        f"; [batch_scheduler stripped hardcoded threads] {ln}"
        if (not ln.lstrip().startswith(";") and _PROG_THREADS_LINE_RE.match(ln))
        else ln
        for ln in raw_lines
    ]
    from .pfc_script_hygiene import write_p3dat_crlf

    dest_dir.mkdir(parents=True, exist_ok=True)
    prefix = f"{job_idx:02d}_" if job_idx is not None else ""
    body = dest_dir / f"{prefix}body_{src.name}"
    write_p3dat_crlf(body, "\n".join(sanitized_lines) + "\n")
    wrapper = dest_dir / f"{prefix}wrap_{src.stem}.p3dat"
    wrap_body = (
        "; [batch_scheduler wrapper]\n"
        "; #48 CRLF + 2-line comment buffer\n"
        f"program threads {threads}\n"
        f"program call '{body.resolve().as_posix()}'\n"
        "; #48 post-call buffer 1\n"
        "; #48 post-call buffer 2\n"
        "program exit\n"
    )
    write_p3dat_crlf(wrapper, wrap_body)
    return wrapper


def _restore_default_threads(exe: str, restore_threads: int) -> None:
    if restore_threads <= 0 or not os.path.isfile(exe):
        return
    with tempfile.TemporaryDirectory(prefix="pfc_restore_t_") as td:
        p = Path(td) / "restore_threads.p3dat"
        p.write_text(f"program threads {restore_threads}\nprogram exit\n", encoding="utf-8")
        subprocess.run(
            [exe, "call", str(p)],
            input="program exit\n",
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
        )


def estimate_script_weight(script_path: Path) -> dict[str, Any]:
    """Estimate computational weight and heaviness across entry script + `program call` children + cfg.json."""
    deps = collect_script_dependencies(Path(script_path), max_depth=2)
    if not deps:
        return {"weight": 1.0, "max_cycles": 0, "inline_gen": False, "sav_mb": 0.0, "is_heavy": False}
    raw_chunks: list[str] = []
    cfg_cycles: list[int] = []
    for dep in deps:
        try:
            txt = dep.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        if dep.suffix.lower() == ".json":
            for m in re.finditer(r'"(?:target_)?(?:max_)?(?:cycles?|steps?)"\s*:\s*(\d+)', txt, re.IGNORECASE):
                cfg_cycles.append(int(m.group(1)))
        else:
            raw_chunks.append(txt)
    if not raw_chunks and not cfg_cycles:
        return {"weight": 1.0, "max_cycles": 0, "inline_gen": False, "sav_mb": 0.0, "is_heavy": False}
    raw = "\n".join(raw_chunks)
    low = raw.lower()
    cycles = [int(m.group(1)) for m in re.finditer(r"\b(?:cycles?|steps?)\s+(\d+)", low)] + cfg_cycles
    max_cycles = max(cycles, default=0)
    inline_gen = bool(re.search(r"\b(?:ball|rblock|clump)\s+(?:distribute|generate)\b", low)) and not bool(
        re.search(r"\bmodel\s+restore\b", low)
    )
    sav_mb = 0.0
    for m in re.finditer(r"\bmodel\s+restore\s+['\"]([^'\"]+)['\"]", raw, re.IGNORECASE):
        sp = Path(m.group(1))
        if sp.is_file():
            sav_mb = max(sav_mb, sp.stat().st_size / (1024.0 * 1024.0))
    weight = max(1.0, max_cycles / 10000.0)
    if inline_gen:
        weight *= 2.5
    if sav_mb >= 40.0:
        weight += sav_mb / 15.0
    if re.search(r"\bdkt-cst\b|\bstructure\s+shell\b", low):
        weight *= 1.5
    is_heavy = bool(max_cycles >= 50000 or (inline_gen and max_cycles >= 20000) or sav_mb >= 45.0 or weight >= 10.0)
    return {"weight": round(weight, 3), "max_cycles": max_cycles, "inline_gen": inline_gen, "sav_mb": round(sav_mb, 2), "is_heavy": is_heavy}


def schedule_lpt_waves(
    scripts: list[Path],
    *,
    workers: int = 6,
    max_total_threads: int = DEFAULT_MAX_TOTAL_THREADS,
    heavy_timeout_sec: int = 3600,
    light_timeout_sec: int = 1800,
) -> list[dict[str, Any]]:
    """Tier-1 LPT scheduler with host-aware dynamic budget (max_total_threads<=0) and per-worker thread cap."""
    if not scripts:
        return []
    enriched = [{"orig_idx": idx, "script": Path(scr), **estimate_script_weight(Path(scr))} for idx, scr in enumerate(scripts)]
    enriched.sort(key=lambda item: (-float(item["weight"]), item["orig_idx"]))
    max_sav_mb = max((float(it.get("sav_mb") or 0.0) for it in enriched), default=0.0)
    budget = compute_dynamic_thread_budget(max_sav_mb=max_sav_mb, requested_max_threads=max_total_threads)
    eff_threads = int(budget["max_total_threads"])
    heavy_max_conc = int(budget["max_heavy_conc"])
    max_tpw = int(budget["max_threads_per_worker"])

    waves: list[dict[str, Any]] = []
    cursor, total = 0, len(enriched)
    while cursor < total:
        remaining = enriched[cursor:]
        lead_heavy = bool(remaining[0]["is_heavy"])
        cap = min(max(1, workers), heavy_max_conc) if lead_heavy else max(1, workers)
        chunk = remaining[:cap]
        if lead_heavy:
            heavy_chunk = [c for c in chunk if c["is_heavy"]]
            chunk = heavy_chunk if heavy_chunk else chunk[:1]
        wave_active = len(chunk)
        threads = min(max_tpw, max(2, eff_threads // wave_active))
        if any(c["is_heavy"] for c in chunk) and threads <= 2:
            chunk = chunk[:heavy_max_conc]
            wave_active = len(chunk)
            threads = min(max_tpw, max(4, eff_threads // max(1, wave_active)))
        timeout_sec = max(60, heavy_timeout_sec) if any(c["is_heavy"] for c in chunk) else max(60, light_timeout_sec)
        for it in chunk:
            it["env_fingerprint"] = collect_env_fingerprint(
                script_path=it["script"], effective_threads=threads,
            )
        waves.append({
            "wave": len(waves) + 1, "wave_active": wave_active, "threads": threads,
            "timeout_sec": timeout_sec, "items": chunk, "budget": budget,
        })
        cursor += wave_active
    return waves
