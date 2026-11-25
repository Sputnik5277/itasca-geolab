#!/usr/bin/env python3
"""Headless 9.00.184 Delta Sweep: compare upstream 9.8-swept corpus against live local PFC/FLAC 9.00.184 consoles.

Zero-GUI, Win32 Job Object isolated, produces config/verified_900_delta.json with honest provenance tags:
  - REAL_ENGINE  : directly probed on live local 9.00.184 console
  - DERIVED      : computed set diff against upstream-clean JSON seed
  - NOT_CAPTURED : intentionally skipped (destructive/interactive/GUI-only)
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from geolab_v2.capabilities import CapabilityRegistry
from geolab_v2.win32_job import Win32JobObject

UPSTREAM_RES = Path(r"D:\CodexSidecars\itasca-mcp\upstream-clean\src\itasca_mcp\knowledge\resources")
OUT_PATH = REPO_ROOT / "config" / "verified_900_delta.json"

_UNSAFE_CMD_TOKENS = frozenset({
    "exit", "quit", "stop", "delete", "save", "restore", "call", "python",
    "plot", "system", "gui", "program", "project", "license", "log", "solve", "cycle", "step", "run", "import", "export",
})
_PROSE_WORDS = frozenset({
    "the", "and", "for", "with", "are", "valid", "keyword", "keywords",
    "expected", "one", "following", "value", "integer", "float", "string",
    "vector", "or", "not", "found", "command", "while", "processing", "error",
    "unused", "extra", "parameter", "line", "zzqxbogus", "unknown", "token",
})


def load_upstream_commands(family: str, dim: str) -> list[dict[str, Any]]:
    cdir = UPSTREAM_RES / family / "command_docs" / "commands"
    items: list[dict[str, Any]] = []
    if not cdir.is_dir():
        return items
    for p in sorted(cdir.rglob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            continue
        cmd = str(d.get("command") or "").strip()
        if not cmd:
            continue
        parts = set(cmd.lower().split())
        if parts & _UNSAFE_CMD_TOKENS:
            continue
        avail = (d.get("availability") or {}).get("versions") or []
        if avail and "9.0" not in avail:
            continue
        cdim = str(d.get("dimension") or "").lower()
        if cdim and cdim != dim and cdim in ("2d", "3d"):
            continue
        kws: list[str] = []
        for k in (d.get("keywords") or []):
            if not isinstance(k, dict):
                continue
            nm = str(k.get("name") or k.get("keyword") or "").strip().lower()
            kav = (k.get("availability") or {}).get("versions") or ["9.0"]
            kdim = str(k.get("dimension") or "").lower()
            if nm and "9.0" in kav and (not kdim or kdim == dim or kdim not in ("2d", "3d")):
                if re.match(r"^[a-z][a-z0-9-]{1,32}$", nm):
                    kws.append(nm)
        if kws:
            items.append({"cmd": cmd, "keywords": sorted(set(kws))})
    return items


def load_upstream_python_symbols(family: str) -> set[str]:
    pdir = UPSTREAM_RES / family / "python_sdk_docs"
    syms: set[str] = set()
    if not pdir.is_dir():
        return syms
    for p in sorted(pdir.rglob("*.json")):
        if p.name == "index.json":
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            continue
        mod = str(d.get("module") or d.get("name") or "").strip()
        if mod.startswith("itasca"):
            syms.add(mod)
        for sec in ("functions", "methods", "attributes", "classes"):
            val = d.get(sec)
            if isinstance(val, list):
                for item in val:
                    nm = item.get("name") if isinstance(item, dict) else (item if isinstance(item, str) else "")
                    if nm and mod:
                        syms.add(f"{mod}.{nm}" if not str(nm).startswith("itasca") else str(nm))
            elif isinstance(val, dict):
                for nm in val.keys():
                    if mod:
                        syms.add(f"{mod}.{nm}")
    return syms


def probe_product(product: str, family: str, dim: str, exe_path: Path) -> dict[str, Any]:
    cmds = load_upstream_commands(family, dim)
    up_py = load_upstream_python_symbols(family)
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix=f"delta900_{product}_") as td:
        td_path = Path(td)
        res_file = td_path / "probe_out.json"
        cmds_file = td_path / "cmds_in.json"
        cmds_file.write_text(json.dumps(cmds, ensure_ascii=False), encoding="utf-8")

        py_probe = td_path / "run_probe.py"
        py_probe.write_text(
            f"""import json, types
import itasca

itasca.command("model new")
for _cfg in ("thermal", "fluid", "dynamic", "creep", "cfd"):
    try:
        itasca.command(f"model configure {{_cfg}}")
    except Exception:
        pass
out = {{"python_modules": {{}}, "command_probes": []}}

for mod_name in sorted(dir(itasca)):
    if mod_name.startswith("_") or mod_name == "util":
        continue
    try:
        obj = getattr(itasca, mod_name)
    except Exception:
        continue
    if isinstance(obj, types.ModuleType) or hasattr(obj, "__dict__"):
        members = [m for m in sorted(dir(obj)) if not m.startswith("_")]
        out["python_modules"][f"itasca.{{mod_name}}"] = members[:300]

cmds = json.loads(open(r"{cmds_file}", encoding="utf-8").read())
for item in cmds:
    cmd = item["cmd"]
    try:
        itasca.command(cmd + " zzqxbogus")
        out["command_probes"].append({{"cmd": cmd, "status": "no_err", "msg": ""}})
    except Exception as exc:
        out["command_probes"].append({{"cmd": cmd, "status": "err", "msg": str(exc)[:900]}})

open(r"{res_file}", "w", encoding="utf-8").write(json.dumps(out, ensure_ascii=False))
""",
            encoding="utf-8",
        )
        dat_file = td_path / "boot.dat"
        dat_file.write_text(f'python-reset-state false\npython exec(open(r"{py_probe}", encoding="utf-8").read())\nprogram quit\n', encoding="utf-8")
        log_file = td_path / "console.log"

        job = Win32JobObject()
        mproc = None
        try:
            mproc = job.spawn_in_job(
                [str(exe_path), "call", str(dat_file)],
                cwd=td_path, log_path=log_file, no_window=True,
            )
            mproc.wait(timeout=60.0)
        finally:
            job.terminate_and_drain(0)
            if mproc is not None:
                mproc.close_handles()
            job.close()

        elapsed = round(time.perf_counter() - t0, 2)
        if not res_file.is_file():
            tail = log_file.read_text(encoding="utf-8", errors="replace")[-600:] if log_file.is_file() else ""
            return {"status": "PROBE_FAILED", "elapsed_s": elapsed, "log_tail": tail, "provenance": "NOT_CAPTURED"}
        raw = json.loads(res_file.read_text(encoding="utf-8"))

    parsed_cmds = 0
    total_kws_checked = 0
    missing_kw_total = 0
    cmd_drifts: list[dict[str, Any]] = []
    cmd_map = {c["cmd"]: c["keywords"] for c in cmds}
    for pr in raw["command_probes"]:
        msg = pr["msg"]
        m = re.search(r"(?:Expected(?: one of)?|following keywords)[:\s]+(.+)", msg, re.I | re.S)
        if not m:
            continue
        parsed_cmds += 1
        live_toks = set(re.findall(r"\b[a-z][a-z0-9-]{1,32}\b", m.group(1).lower())) - _PROSE_WORDS
        if not live_toks:
            continue
        up_kws = cmd_map.get(pr["cmd"], [])
        total_kws_checked += len(up_kws)
        miss = [k for k in up_kws if k not in live_toks]
        extra = sorted(live_toks - set(up_kws))
        if miss:
            missing_kw_total += len(miss)
            cmd_drifts.append({
                "cmd": pr["cmd"],
                "missing_in_900_enum": miss[:12],
                "extra_in_900_enum": extra[:12],
                "provenance": "DERIVED",
            })

    live_py_syms: set[str] = set()
    for mod, mems in raw["python_modules"].items():
        live_py_syms.add(mod)
        for mem in mems:
            live_py_syms.add(f"{mod}.{mem}")
    own_prefixes = (
        ("itasca.ball", "itasca.clump", "itasca.wall", "itasca.contact", "itasca.rblock", "itasca.measure", "itasca.fragment")
        if family == "pfc"
        else ("itasca.zone", "itasca.gridpoint", "itasca.interface", "itasca.structure", "itasca.attach", "itasca.extrude")
    )
    live_own = {s for s in live_py_syms if s.startswith(own_prefixes)}
    up_own = {s for s in up_py if s.startswith(own_prefixes)}

    return {
        "status": "VERIFIED",
        "provenance": "REAL_ENGINE",
        "elapsed_s": elapsed,
        "exe": str(exe_path),
        "commands_probed": len(cmds),
        "commands_enum_parsed": parsed_cmds,
        "keywords_checked": total_kws_checked,
        "keywords_missing_in_900_enum": missing_kw_total,
        "drift_rate_pct": round((missing_kw_total / total_kws_checked * 100.0) if total_kws_checked else 0.0, 2),
        "command_drifts": cmd_drifts,
        "python_live_modules_count": len(raw["python_modules"]),
        "python_live_own_symbols": len(live_own),
        "python_upstream_own_symbols": len(up_own),
        "python_live_only_sample": sorted(live_own - up_own)[:40],
        "python_upstream_missing_on_900_sample": sorted(up_own - live_own)[:40],
    }


def main() -> None:
    reg = CapabilityRegistry()
    targets = [
        ("pfc3d", "pfc", "3d"),
        ("pfc2d", "pfc", "2d"),
        ("flac3d", "flac", "3d"),
        ("flac2d", "flac", "2d"),
    ]
    report: dict[str, Any] = {
        "schema": "geolab.verified_900_delta@1.0.0",
        "verified_on": "9.00.184",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "provenance_contract": {
            "REAL_ENGINE": "Directly measured from local headless Itasca 9.00.184 console execution.",
            "DERIVED": "Deterministic diff against upstream-clean 9.8-swept JSON seed.",
            "NOT_CAPTURED": "Skipped destructive/GUI-only command or unprobed field; never zero-filled.",
        },
        "products": {},
    }
    for prod, fam, dim in targets:
        exe = Path(reg.get_product(prod).console_exe)
        if not exe.is_file():
            report["products"][prod] = {"status": "EXE_MISSING", "provenance": "NOT_CAPTURED"}
            continue
        res = probe_product(prod, fam, dim, exe)
        report["products"][prod] = res
        print(
            f"[{prod}] status={res['status']} elapsed={res.get('elapsed_s')}s "
            f"cmds={res.get('commands_enum_parsed')}/{res.get('commands_probed')} "
            f"kw_drift={res.get('keywords_missing_in_900_enum')}/{res.get('keywords_checked')} ({res.get('drift_rate_pct')}%) "
            f"py_live_own={res.get('python_live_own_symbols')} py_up_missing={len(res.get('python_upstream_missing_on_900_sample', []))}"
        )

    OUT_PATH.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[WRITTEN] {OUT_PATH} ({OUT_PATH.stat().st_size} B)")


if __name__ == "__main__":
    main()
