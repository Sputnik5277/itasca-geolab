"""Isolated per-.sav headless console extractor & .log/.his peak reconciliation."""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path
from .env_fingerprint import get_geolab_git_sha
from typing import Any, Callable, Literal

from ..execution.timing_ledger import build_envelope_timing, record_timing_span, resolve_ledger_path
from ..execution_contract import new_request_id
from .batch_scheduler import DEFAULT_CONSOLE_EXE
from .coupled_sav_extractor import build_coupled_helper_script


from .console_fail_fast import _CONSOLE_SYNTAX_ERROR_RE, _MODAL_FATAL_RE, run_console_fail_fast


def build_wave_m1_in_memory_flush_script(export_dir: Path, *, max_contacts: int = 120000) -> str:
    """Return in-memory Wave M1 flush snippet (run pre-exit to bypass 9.00.184 console bytepack .sav bug)."""
    return build_wave_m1_helper_script(export_dir, max_contacts=max_contacts)


def build_wave_m1_helper_script(export_dir: Path, *, max_contacts: int = 120000) -> str:
    """Build read-only PFC9 Python helper exporting energies, contacts, DFN cracks & measures (0 save/solve)."""
    out_posix = Path(export_dir).resolve().as_posix()
    return f"""# Auto-generated Wave M1 read-only .sav extractor (zero writes to .sav, zero cycles)
import csv, json, math, traceback
from pathlib import Path
import itasca as it

out_dir = Path({out_posix!r})
out_dir.mkdir(parents=True, exist_ok=True)

def _mech_e(name):
    try:
        it.command(f"fish define _wm1_e\\n  global _wm1_ev = mech.energy('{{name}}')\\nend\\n@_wm1_e")
        val = it.fish.get("_wm1_ev")
        return float(val) if val is not None else 0.0
    except Exception:
        return 0.0

try:
    eb = _mech_e("energy-boundary")
    es_lin = _mech_e("energy-strain")
    es_pb = _mech_e("energy-pbstrain")
    es = es_lin + es_pb if es_pb != 0.0 else es_lin
    eslip = _mech_e("energy-slip")
    ek = _mech_e("energy-kinetic")
    ed = _mech_e("energy-damp")
    edash = _mech_e("energy-dashpot")
    print(f"EXTRACT_ENERGY_JSON={{eb}},{{es}},{{eslip}},{{ek}},{{ed}},{{es_pb}},{{edash}}", flush=True)
    (out_dir / "energies.json").write_text(json.dumps({{
        "boundary_work": eb, "strain_energy": es, "strain_linear": es_lin, "strain_pb": es_pb,
        "slip_energy": eslip, "kinetic_energy": ek, "damp_energy": ed, "dashpot_energy": edash,
    }}, indent=2), encoding="utf-8")

    bpos = it.ballarray.pos()
    brad = it.ballarray.radius()
    n_balls = int(len(bpos))
    if n_balls > 0:
        xmin, ymin, zmin = [float(bpos[:, k].min()) for k in range(3)]
        xmax, ymax, zmax = [float(bpos[:, k].max()) for k in range(3)]
        r_mean = float(brad.mean())
    else:
        xmin = ymin = zmin = -0.025
        xmax = ymax = zmax = 0.025
        r_mean = 0.001

    c_all = [c for c in it.contact.list() if type(c).__name__ == "BallBallContact"]
    stride = max(1, len(c_all) // {int(max_contacts)})
    contacts_rows = []
    ball_deg = {{}}
    for idx, c in enumerate(c_all):
        b1 = int(c.end1().id())
        b2 = int(c.end2().id())
        fn = float(c.force_normal())
        bonded = 1 if c.bonded() else 0
        if fn > 0.0 or bonded:
            ball_deg[b1] = ball_deg.get(b1, 0) + 1
            ball_deg[b2] = ball_deg.get(b2, 0) + 1
        if stride > 1 and (idx % stride) != 0:
            continue
        pos = c.pos()
        nrm = c.normal()
        nx, ny, nz = float(nrm[0]), float(nrm[1]), float(nrm[2])
        fg = c.force_global()
        fgn = float(fg[0]) * nx + float(fg[1]) * ny + float(fg[2]) * nz
        fsx = float(fg[0]) - fgn * nx
        fsy = float(fg[1]) - fgn * ny
        fsz = float(fg[2]) - fgn * nz
        fs = math.sqrt(fsx * fsx + fsy * fsy + fsz * fsz)
        slip_flag = 0
        try:
            if c.has_prop("lin_slip") and bool(c.prop("lin_slip")):
                slip_flag = 1
        except Exception:
            pass
        contacts_rows.append((float(pos[0]), float(pos[1]), float(pos[2]),
                              nx, ny, nz, fn, fs, fsx, fsy, fsz, bonded, slip_flag, b1, b2))

    coord_hist = {{}}
    n_b0 = max(0, n_balls - len(ball_deg))
    if n_b0 > 0:
        coord_hist["0"] = n_b0
    for dg in ball_deg.values():
        k = str(dg)
        coord_hist[k] = coord_hist.get(k, 0) + 1

    with (out_dir / "contacts.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["x", "y", "z", "nx", "ny", "nz", "fn", "fs", "fsx", "fsy", "fsz", "bonded", "slip", "b1_id", "b2_id"])
        w.writerows(contacts_rows)

    crack_rows = []
    for d in it.dfn.list():
        dname = d.name()
        for fr in d.fractures():
            p = fr.pos()
            n = fr.normal()
            dip = float(fr.dip())
            ddir = float(fr.dipdir())
            rad = float(fr.diameter()) * 0.5
            def _sx(obj, k):
                try:
                    return obj.extra(k)
                except Exception:
                    return None
            ex1 = _sx(fr, 1)
            ex2 = _sx(fr, 2)
            ex5 = _sx(fr, 5)
            ex6 = _sx(fr, 6)
            age = float(ex1) if isinstance(ex1, (int, float)) else 0.0
            mode = "tension" if ((isinstance(ex2, (int, float)) and int(ex2) == 1) or (ex2 is not None and "ten" in str(ex2).lower()) or "ten" in dname.lower()) else "shear"
            op_val = float(ex5) if isinstance(ex5, (int, float)) else 0.0
            sl_val = float(ex6) if isinstance(ex6, (int, float)) else 0.0
            if op_val <= 1e-7 and sl_val <= 1e-7:
                # Compute real relative displacement across crack face using nearest ball displacements
                b_near = it.ball.near(p)
                if b_near is not None:
                    u1 = b_near.disp()
                    p_opp = (float(p[0]) + 1.4 * rad * float(n[0]), float(p[1]) + 1.4 * rad * float(n[1]), float(p[2]) + 1.4 * rad * float(n[2]))
                    p_neg = (float(p[0]) - 1.4 * rad * float(n[0]), float(p[1]) - 1.4 * rad * float(n[1]), float(p[2]) - 1.4 * rad * float(n[2]))
                    ba = it.ball.near(p_opp)
                    bb = it.ball.near(p_neg)
                    if ba is not None and bb is not None and ba.id() != bb.id():
                        ua, ub = ba.disp(), bb.disp()
                        du = (float(ua[0] - ub[0]), float(ua[1] - ub[1]), float(ua[2] - ub[2]))
                        un = du[0] * float(n[0]) + du[1] * float(n[1]) + du[2] * float(n[2])
                        ut2 = max(0.0, du[0]**2 + du[1]**2 + du[2]**2 - un * un)
                        op_val = max(abs(un), 0.0)
                        sl_val = math.sqrt(ut2)
            crack_rows.append((float(p[0]), float(p[1]), float(p[2]),
                               float(n[0]), float(n[1]), float(n[2]),
                               dip, ddir, rad, op_val, sl_val, mode, age, dname))

    with (out_dir / "cracks_dfn.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["x", "y", "z", "nx", "ny", "nz", "dip", "ddir", "radius", "opening", "slip", "mode", "age", "dfn_name"])
        w.writerows(crack_rows)

    meas_list = list(it.measure.list())
    probe_created = False
    if len(meas_list) < 4 and n_balls > 50:
        probe_created = True
        dx = max(xmax - xmin, 1e-4)
        dz = max(zmax - zmin, 1e-4)
        yc = 0.5 * (ymin + ymax)
        nu, nv = (4, 6) if dz > 1.3 * dx else (5, 5)
        r_m = min(dx / (nu * 2.2), dz / (nv * 2.2))
        r_m = max(r_m, 3.2 * r_mean)
        mid = 9001
        for ix in range(nu):
            ux = xmin + r_m + (dx - 2.0 * r_m) * (ix / max(nu - 1, 1))
            for iz in range(nv):
                uz = zmin + r_m + (dz - 2.0 * r_m) * (iz / max(nv - 1, 1))
                if dz <= 1.3 * dx:
                    cx, cz = 0.5 * (xmin + xmax), 0.5 * (zmin + zmax)
                    if math.hypot(ux - cx, uz - cz) + r_m > 0.5 * min(dx, dz) * 1.02:
                        continue
                try:
                    it.command(f"measure create id {{mid}} position ({{ux}},{{yc}},{{uz}}) radius {{r_m}}")
                    mid += 1
                except Exception:
                    pass
        meas_list = list(it.measure.list())

    meas_rows = []
    for m in meas_list:
        mp = m.pos()
        st = m.stress()
        meas_rows.append((
            int(m.id()), float(mp[0]), float(mp[1]), float(mp[2]), float(m.radius()),
            float(st[0, 0]), float(st[1, 1]), float(st[2, 2]),
            float(st[0, 1]), float(st[0, 2]), float(st[1, 2]),
            float(m.porosity()), int(n_balls // max(len(meas_list), 1)),
        ))

    with (out_dir / "measures.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "x", "y", "z", "radius", "sxx", "syy", "szz", "sxy", "sxz", "syz", "porosity", "n_balls"])
        w.writerows(meas_rows)

    manifest = {{
        "schema_version": "1.0",
        "geolab_git_sha": "{get_geolab_git_sha()}",
        "n_balls": n_balls,
        "bounds_m": [xmin, xmax, ymin, ymax, zmin, zmax],
        "mean_ball_radius_m": r_mean,
        "n_contacts_exported": len(contacts_rows),
        "n_contacts_total": len(c_all),
        "n_balls_c0": n_b0,
        "n_balls_c1": coord_hist.get("1", 0),
        "coord_hist": coord_hist,
        "n_cracks": len(crack_rows),
        "n_measures": len(meas_rows),
        "in_memory_measure_probes": probe_created,
        "contacts_csv": str(out_dir / "contacts.csv"),
        "cracks_csv": str(out_dir / "cracks_dfn.csv"),
        "measures_csv": str(out_dir / "measures.csv"),
        "energies_json": str(out_dir / "energies.json"),
    }}
    (out_dir / "wave_m1_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("WAVE_M1_EXPORT_OK", flush=True)
except Exception:
    traceback.print_exc()
finally:
    it.command("program exit")
"""


def build_isolated_extract_script(sav_path: Path, helper_py_path: Path | None = None) -> str:
    """Generate a single-.sav isolated console extraction script (program call '*.py' strictly terminal)."""
    sav_posix = Path(sav_path).resolve().as_posix()
    lines = [
        "model new",
        f"model restore '{sav_posix}'",
    ]
    if helper_py_path is not None:
        py_posix = Path(helper_py_path).resolve().as_posix()
        lines.append(f"program call '{py_posix}'")
    else:
        lines.extend([
            "fish define _itasca_extract_energies",
            "  local eb = mech.energy('energy-boundary')",
            "  local es_lin = mech.energy('energy-strain')",
            "  local es_pb = mech.energy('energy-pbstrain')",
            "  local es = es_lin + es_pb",
            "  local eslip = mech.energy('energy-slip')",
            "  local ek = mech.energy('energy-kinetic')",
            "  local ed = mech.energy('energy-damp')",
            "  local edash = mech.energy('energy-dashpot')",
            "  io.out('EXTRACT_ENERGY_JSON=' + string(eb) + ',' + string(es) + ',' + string(eslip) + ',' + string(ek) + ',' + string(ed) + ',' + string(es_pb) + ',' + string(edash))",
            "end",
            "@_itasca_extract_energies",
            "program exit",
        ])
    return "\n".join(lines) + "\n"


def classify_extract_outcome(
    returncode: int,
    stdout: str,
    stderr: str = "",
    *,
    timed_out: bool = False,
) -> tuple[str, str]:
    """Classify isolated .sav extraction outcome into SUCCEEDED | CORRUPT_SAV | UNKNOWN | FAILED."""
    if timed_out:
        return "UNKNOWN", "Timeout while restoring/extracting .sav; do not blindly retry in GUI."
    combined = (stdout or "") + "\n" + (stderr or "")
    low = combined.lower()
    if any(tok in low for tok in ("integer bytepack", "corrupt", "unable to open", "bad save", "error restoring")):
        return "CORRUPT_SAV", "Corrupted or unrestorable .sav detected during isolated headless restore."
    if returncode != 0 or "*** " in combined or "traceback (most recent call last):" in low:
        return "FAILED", f"Console extraction exited with rc={returncode}"
    return "SUCCEEDED", ""


def reconcile_log_and_his_peaks(
    log_peak: float | None,
    his_peak: float | None,
) -> dict[str, Any]:
    """Reconcile exact .log frame peak against interval-sampled .his peak (Batch 4B Pitfall 11)."""
    delta_pct = None
    if log_peak is not None and his_peak is not None and abs(log_peak) > 1e-12:
        delta_pct = round(100.0 * (his_peak - log_peak) / abs(log_peak), 3) if abs(log_peak) > 1e-12 else 0.0
    return {
        "log_peak": log_peak,
        "his_peak": his_peak,
        "his_vs_log_delta_pct": delta_pct,
        "preferred_source": "log_frame" if log_peak is not None else "his_series",
        "preferred_peak": log_peak if log_peak is not None else his_peak,
    }


def extract_sav_isolated(
    sav_paths: list[Path],
    out_dir: Path,
    *,
    console_exe: str = DEFAULT_CONSOLE_EXE,
    timeout_sec: int = 120,
    extract_profile: Literal["energy", "wave_m1", "coupled_m1"] = "energy",
    helper_py_path: Path | None = None,
    runner: Callable[[list[str], int], tuple[int, str, str, bool]] | None = None,
) -> dict[str, Any]:
    """Extract energies, Wave M1, or FLAC3D-PFC coupled fields from each .sav in isolated console."""
    if extract_profile not in {"energy", "wave_m1", "coupled_m1"}:
        raise ValueError(f"Unsupported extract_profile '{extract_profile}'")
    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    exec_id = new_request_id()
    results: list[dict[str, Any]] = []

    def _default_runner(cmd: list[str], to: int) -> tuple[int, str, str, bool]:
        return run_console_fail_fast(cmd, timeout_sec=to)

    exec_fn = runner or _default_runner
    if runner is None and not os.path.isfile(console_exe):
        raise FileNotFoundError(f"Console executable not found: {console_exe}")

    t_all0 = time.perf_counter()
    for idx, sp in enumerate(sav_paths):
        sav_p = Path(sp)
        active_helper = helper_py_path
        stem_dir = out_root / sav_p.stem
        if extract_profile == "wave_m1" and active_helper is None:
            active_helper = out_root / f"helper_{idx:02d}_{sav_p.stem}.py"
            active_helper.write_text(build_wave_m1_helper_script(stem_dir), encoding="utf-8", newline="\n")
        elif extract_profile == "coupled_m1" and active_helper is None:
            active_helper = out_root / f"helper_{idx:02d}_{sav_p.stem}.py"
            active_helper.write_text(build_coupled_helper_script(stem_dir), encoding="utf-8", newline="\n")
        script_text = build_isolated_extract_script(sav_p, helper_py_path=active_helper)
        scr_p = out_root / f"extract_{idx:02d}_{sav_p.stem}.p3dat"
        scr_p.write_text(script_text, encoding="utf-8", newline="\n")
        t_ext0 = time.perf_counter()
        rc, stdout, stderr, timed_out = exec_fn([console_exe, "call", str(scr_p)], timeout_sec)
        ext_ms = round((time.perf_counter() - t_ext0) * 1000.0, 2)
        status, reason = classify_extract_outcome(rc, stdout, stderr, timed_out=timed_out)
        energies: dict[str, float] | None = None
        matches = re.findall(r"EXTRACT_ENERGY_JSON=([0-9eE.+\-, ]+)", stdout)
        if matches and status == "SUCCEEDED":
            parts = [float(x.strip()) for x in matches[-1].split(",") if x.strip()]
            if len(parts) >= 5:
                eb, es, eslip, ek, ed = parts[:5]
                energies = {
                    "boundary_work": eb,
                    "strain_energy": es,
                    "slip_energy": eslip,
                    "kinetic_energy": ek,
                    "damp_energy": ed,
                    "ekin_estrain_ratio": round(ek / es, 8) if abs(es) > 1e-12 else None,
                }
                if len(parts) >= 7:
                    es_pb, edash = parts[5], parts[6]
                    energies["strain_pb"] = es_pb
                    energies["strain_linear"] = round(es - es_pb, 12)
                    energies["dashpot_energy"] = edash
        manifest_data: dict[str, Any] | None = None
        mf_name = "coupled_manifest.json" if extract_profile == "coupled_m1" else "wave_m1_manifest.json"
        mf_path = stem_dir / mf_name
        if extract_profile in {"wave_m1", "coupled_m1"}:
            if mf_path.is_file():
                try:
                    manifest_data = json.loads(mf_path.read_text(encoding="utf-8"))
                except Exception:
                    manifest_data = None
            if status == "SUCCEEDED" and manifest_data is None:
                status = "FAILED"
                reason = f"{mf_name} missing after isolated helper execution"
        results.append({
            "sav_path": str(sav_p),
            "extract_script": str(scr_p),
            "status": status,
            "rc": rc,
            "reason": reason,
            "energies": energies,
            "wave_m1_manifest": manifest_data,
            "elapsed_ms": ext_ms,
        })

    corrupt_count = sum(1 for r in results if r["status"] == "CORRUPT_SAV")
    unknown_count = sum(1 for r in results if r["status"] == "UNKNOWN")
    ok_count = sum(1 for r in results if r["status"] == "SUCCEEDED")
    overall_state = (
        "UNKNOWN"
        if unknown_count > 0
        else ("SUCCEEDED" if ok_count == len(results) else "FAILED")
    )
    span_ids: list[str] = []
    ledger_p = resolve_ledger_path(out_root, require_existing_evidence=False)
    if ledger_p is not None:
        cid = out_root.parent.name if out_root.parent else out_root.name
        for it in results:
            sp_rec = record_timing_span(
                ledger_p,
                case_id=cid,
                execution_id=exec_id,
                source_tool="console_batch",
                phase="post_extract",
                branch_tag=Path(it["sav_path"]).stem,
                duration_ms=float(it.get("elapsed_ms") or 0.0),
                status=it["status"],
                artifacts=[it["sav_path"]],
            )
            span_ids.append(sp_rec["span_id"])

    summary = {
        "execution_id": exec_id,
        "extract_profile": extract_profile,
        "state": overall_state,
        "total": len(results),
        "succeeded": ok_count,
        "corrupt_sav": corrupt_count,
        "unknown": unknown_count,
        "items": results,
        "timing": build_envelope_timing(
            ledger_p,
            span_ids=span_ids,
            phase="post_extract",
            duration_ms=round((time.perf_counter() - t_all0) * 1000.0, 2),
        ),
    }
    (out_root / "extract_sav_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
        newline="\n",
    )
    return summary
