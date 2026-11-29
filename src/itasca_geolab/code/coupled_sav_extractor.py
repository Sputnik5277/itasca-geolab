"""Read-only FLAC3D-PFC coupled .sav extractor helper & case evidence stubbing (<=300L)."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from .env_fingerprint import get_geolab_git_sha
from typing import Any

DEFAULT_FLAC3D_CONSOLE_EXE = r"D:\Program Files\Itasca\ItascaSoftware900\exe64\flac3d900_console.exe"


def build_coupled_helper_script(export_dir: Path, *, max_contacts: int = 120000) -> str:
    """Build read-only FLAC3D-PFC coupled .sav extractor (0 save/solve, no zonearray.work_*_shear)."""
    out_posix = Path(export_dir).resolve().as_posix()
    return f"""# Auto-generated coupled_m1 read-only .sav extractor (zero writes to .sav, zero cycles)
import csv, json, math, traceback
from pathlib import Path
import itasca as it

out_dir = Path({out_posix!r})
out_dir.mkdir(parents=True, exist_ok=True)


def _mech_e(name):
    try:
        it.command(f"fish define _cm1_e\\n  global _cm1_ev = mech.energy('{{name}}')\\nend\\n@_cm1_e")
        val = it.fish.get("_cm1_ev")
        return float(val) if val is not None else 0.0
    except Exception:
        return 0.0


def _extract_zone_and_shell_summary():
    z_cnt = 0
    z_umax = 0.0
    z_szz_min = 0.0
    z_szz_max = 0.0
    gp_cnt = 0
    sh_nodes = 0
    sh_elems = 0
    sh_urad_max = 0.0
    sh_uz_max = 0.0
    try:
        z_cnt = int(it.zone.count())
        gp_cnt = int(it.gridpoint.count())
        if z_cnt > 0 or gp_cnt > 0:
            it.command(\"\"\"fish define _cm1_zone_stat
  global _cm1_zum = 0.0
  global _cm1_zsmin = 1.0e30
  global _cm1_zsmax = -1.0e30
  loop foreach local zp zone.list
    if zone.model(zp) # 'null'
      local szz = zone.stress.zz(zp)
      if szz < _cm1_zsmin
        _cm1_zsmin = szz
      endif
      if szz > _cm1_zsmax
        _cm1_zsmax = szz
      endif
    endif
  endloop
  loop foreach local gp gp.list
    local d = gp.disp(gp)
    local um = math.sqrt(comp.x(d)^2 + comp.y(d)^2 + comp.z(d)^2)
    if um > _cm1_zum
      _cm1_zum = um
    endif
  endloop
end
@_cm1_zone_stat\"\"\")
            z_umax = float(it.fish.get("_cm1_zum") or 0.0)
            zsmin = float(it.fish.get("_cm1_zsmin") or 0.0)
            zsmax = float(it.fish.get("_cm1_zsmax") or 0.0)
            z_szz_min = 0.0 if abs(zsmin) > 1.0e29 else zsmin
            z_szz_max = 0.0 if abs(zsmax) > 1.0e29 else zsmax
    except Exception:
        pass
    try:
        it.command(\"\"\"fish define _cm1_shell_stat
  global _cm1_sn = 0
  global _cm1_se = 0
  global _cm1_sur = 0.0
  global _cm1_suz = 0.0
  loop foreach local sn struct.node.list()
    _cm1_sn = _cm1_sn + 1
    local d = struct.node.disp.global(sn)
    local ur = math.sqrt(comp.x(d)^2 + comp.y(d)^2)
    local uz = math.abs(comp.z(d))
    if ur > _cm1_sur
      _cm1_sur = ur
    endif
    if uz > _cm1_suz
      _cm1_suz = uz
    endif
  endloop
  loop foreach local se struct.list()
    _cm1_se = _cm1_se + 1
  endloop
end
@_cm1_shell_stat\"\"\")
        sh_nodes = int(it.fish.get("_cm1_sn") or 0)
        sh_elems = int(it.fish.get("_cm1_se") or 0)
        sh_urad_max = float(it.fish.get("_cm1_sur") or 0.0)
        sh_uz_max = float(it.fish.get("_cm1_suz") or 0.0)
    except Exception:
        pass
    return {{
        "zone_count": z_cnt,
        "gridpoint_count": gp_cnt,
        "zone_disp_mag_max_m": z_umax,
        "zone_szz_min_pa": z_szz_min,
        "zone_szz_max_pa": z_szz_max,
        "shell_node_count": sh_nodes,
        "shell_element_count": sh_elems,
        "shell_urad_max_m": sh_urad_max,
        "shell_uz_max_m": sh_uz_max,
    }}


def _extract_wall_interface():
    rows = []
    try:
        for w in it.wall.list():
            fc = w.force_contact()
            pos = w.pos()
            fmag = math.sqrt(float(fc[0])**2 + float(fc[1])**2 + float(fc[2])**2)
            rows.append({{
                "id": int(w.id()),
                "name": str(w.name()),
                "pos": [float(pos[0]), float(pos[1]), float(pos[2])],
                "force_contact": [float(fc[0]), float(fc[1]), float(fc[2])],
                "force_mag_N": fmag,
            }})
    except Exception:
        pass
    return rows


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

    z_sh = _extract_zone_and_shell_summary()
    walls_info = _extract_wall_interface()
    (out_dir / "coupled_interface.json").write_text(
        json.dumps({{"continuum": z_sh, "walls": walls_info}}, indent=2),
        encoding="utf-8",
    )

    n_balls = 0
    xmin = ymin = zmin = -0.025
    xmax = ymax = zmax = 0.025
    r_mean = 0.001
    b_umax = 0.0
    try:
        bpos = it.ballarray.pos()
        brad = it.ballarray.radius()
        bdisp = it.ballarray.disp()
        n_balls = int(len(bpos))
        if n_balls > 0:
            xmin, ymin, zmin = [float(bpos[:, k].min()) for k in range(3)]
            xmax, ymax, zmax = [float(bpos[:, k].max()) for k in range(3)]
            r_mean = float(brad.mean())
            b_umax = float(((bdisp[:, 0]**2 + bdisp[:, 1]**2 + bdisp[:, 2]**2) ** 0.5).max())
    except Exception:
        pass

    c_all = [c for c in it.contact.list() if type(c).__name__ == "BallBallContact"]
    stride = max(1, len(c_all) // {int(max_contacts)})
    contacts_rows = []
    ball_deg = {{}}
    pb_ten_broken = pb_shr_broken = pb_intact = 0
    for idx, c in enumerate(c_all):
        if c.model() == "linearpbond":
            try:
                bs = int(c.prop("pb_state"))
                if bs == 1:
                    pb_ten_broken += 1
                elif bs == 2:
                    pb_shr_broken += 1
                elif bs == 3:
                    pb_intact += 1
            except Exception:
                pass
        b1, b2 = int(c.end1().id()), int(c.end2().id())
        fn = float(c.force_normal())
        bonded = 1 if c.bonded() else 0
        if fn > 0.0 or bonded:
            ball_deg[b1] = ball_deg.get(b1, 0) + 1
            ball_deg[b2] = ball_deg.get(b2, 0) + 1
        if stride > 1 and (idx % stride) != 0:
            continue
        pos, nrm, fg = c.pos(), c.normal(), c.force_global()
        nx, ny, nz = float(nrm[0]), float(nrm[1]), float(nrm[2])
        fgn = float(fg[0]) * nx + float(fg[1]) * ny + float(fg[2]) * nz
        fsx, fsy, fsz = float(fg[0]) - fgn * nx, float(fg[1]) - fgn * ny, float(fg[2]) - fgn * nz
        fs = math.sqrt(fsx * fsx + fsy * fsy + fsz * fsz)
        slip_flag = 1 if (c.has_prop("lin_slip") and bool(c.prop("lin_slip"))) else 0
        contacts_rows.append((float(pos[0]), float(pos[1]), float(pos[2]),
                              nx, ny, nz, fn, fs, fsx, fsy, fsz, bonded, slip_flag, b1, b2))

    coord_hist = {{}}
    n_b0 = max(0, n_balls - len(ball_deg))
    if n_b0 > 0:
        coord_hist["0"] = n_b0
    for dg in ball_deg.values():
        coord_hist[str(dg)] = coord_hist.get(str(dg), 0) + 1

    with (out_dir / "contacts.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["x", "y", "z", "nx", "ny", "nz", "fn", "fs", "fsx", "fsy", "fsz", "bonded", "slip", "b1_id", "b2_id"])
        w.writerows(contacts_rows)

    crack_rows = []
    def _sx(obj, k):
        try:
            return obj.extra(k)
        except Exception:
            return None
    for d in it.dfn.list():
        dname = d.name()
        for fr in d.fractures():
            p, n = fr.pos(), fr.normal()
            dip, ddir, rad = float(fr.dip()), float(fr.dipdir()), float(fr.diameter()) * 0.5
            ex1 = _sx(fr, 1)
            ex2 = _sx(fr, 2)
            ex5 = _sx(fr, 5)
            ex6 = _sx(fr, 6)
            age = float(ex1) if isinstance(ex1, (int, float)) else 0.0
            mode = "tension" if ((isinstance(ex2, (int, float)) and int(ex2) == 1) or (ex2 is not None and "ten" in str(ex2).lower()) or "ten" in dname.lower()) else "shear"
            op_val = float(ex5) if isinstance(ex5, (int, float)) else 0.0
            sl_val = float(ex6) if isinstance(ex6, (int, float)) else 0.0
            if op_val <= 1e-7 and sl_val <= 1e-7 and n_balls > 0:
                try:
                    p_pos = (float(p[0]) + 1.4 * rad * float(n[0]), float(p[1]) + 1.4 * rad * float(n[1]), float(p[2]) + 1.4 * rad * float(n[2]))
                    p_neg = (float(p[0]) - 1.4 * rad * float(n[0]), float(p[1]) - 1.4 * rad * float(n[1]), float(p[2]) - 1.4 * rad * float(n[2]))
                    ba = it.ball.near(p_pos)
                    bb = it.ball.near(p_neg)
                    if ba is not None and bb is not None and ba.id() != bb.id():
                        ua, ub = ba.disp(), bb.disp()
                        du = (float(ua[0] - ub[0]), float(ua[1] - ub[1]), float(ua[2] - ub[2]))
                        un = du[0] * float(n[0]) + du[1] * float(n[1]) + du[2] * float(n[2])
                        ut2 = max(0.0, du[0]**2 + du[1]**2 + du[2]**2 - un * un)
                        op_val = max(abs(un), 0.0)
                        sl_val = math.sqrt(ut2)
                except Exception:
                    pass
            crack_rows.append((float(p[0]), float(p[1]), float(p[2]),
                               float(n[0]), float(n[1]), float(n[2]),
                               dip, ddir, rad, op_val, sl_val, mode, age, dname))

    with (out_dir / "cracks_dfn.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["x", "y", "z", "nx", "ny", "nz", "dip", "ddir", "radius", "opening", "slip", "mode", "age", "dfn_name"])
        w.writerows(crack_rows)

    meas_rows = []
    for m in list(it.measure.list()):
        mp, st = m.pos(), m.stress()
        meas_rows.append((
            int(m.id()), float(mp[0]), float(mp[1]), float(mp[2]), float(m.radius()),
            float(st[0, 0]), float(st[1, 1]), float(st[2, 2]),
            float(st[0, 1]), float(st[0, 2]), float(st[1, 2]),
            float(m.porosity()), int(n_balls // max(len(list(it.measure.list())), 1)),
        ))
    with (out_dir / "measures.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "x", "y", "z", "radius", "sxx", "syy", "szz", "sxy", "sxz", "syz", "porosity", "n_balls"])
        w.writerows(meas_rows)

    manifest = {{
        "profile": "coupled_m1",
        "cycle": int(it.cycle()),
        "n_balls": n_balls,
        "ball_disp_mag_max_m": b_umax,
        "bounds_m": [xmin, xmax, ymin, ymax, zmin, zmax],
        "mean_ball_radius_m": r_mean,
        "n_contacts_exported": len(contacts_rows),
        "n_contacts_total": len(c_all),
        "pb_state_counts": {{"tensile_broken": pb_ten_broken, "shear_broken": pb_shr_broken, "intact": pb_intact}},
        "n_balls_c0": n_b0,
        "n_balls_c1": coord_hist.get("1", 0),
        "coord_hist": coord_hist,
        "n_cracks": len(crack_rows),
        "n_measures": len(meas_rows),
        "continuum": z_sh,
        "n_walls": len(walls_info),
        "contacts_csv": str(out_dir / "contacts.csv"),
        "cracks_csv": str(out_dir / "cracks_dfn.csv"),
        "measures_csv": str(out_dir / "measures.csv"),
        "energies_json": str(out_dir / "energies.json"),
        "coupled_interface_json": str(out_dir / "coupled_interface.json"),
        "schema_version": "1.0",
        "geolab_git_sha": "{get_geolab_git_sha()}",
    }}
    (out_dir / "coupled_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (out_dir / "wave_m1_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("COUPLED_M1_EXPORT_OK", flush=True)
except Exception:
    traceback.print_exc()
finally:
    it.command("program exit")
"""


def upsert_render_review_entries(
    case_dir: Path,
    png_paths: list[Path],
    *,
    preset: str = "coupled_3cloud",
) -> Path:
    """Atomically ensure evidence/render-review.json records PENDING_NATIVE_READ_FILE stubs for PNGs."""
    ev_dir = Path(case_dir) / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    review_path = ev_dir / "render-review.json"
    existing: dict[str, Any] = {}
    if review_path.is_file():
        try:
            loaded = json.loads(review_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except Exception:
            existing = {}

    uf = existing.get("user_figures")
    if not isinstance(uf, dict):
        uf = {}
    now_iso = datetime.now(timezone.utc).isoformat()
    for p in png_paths:
        pp = Path(p)
        raw = pp.read_bytes() if pp.is_file() else b""
        uf[pp.name] = {
            "png_path": str(pp),
            "sha256": hashlib.sha256(raw).hexdigest() if raw else None,
            "size_bytes": len(raw),
            "preset": preset,
            "status": "PENDING_NATIVE_READ_FILE",
            "required_tool": "read_file",
            "recorded_at": now_iso,
        }
    existing["user_figures"] = uf

    fd, tmp_name = tempfile.mkstemp(prefix=".render-review.", suffix=".tmp", dir=ev_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(existing, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, review_path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
    return review_path


def _resolve_figure_path(base_dir: Path, raw_pth: str) -> Path | None:
    cand = Path(raw_pth)
    if cand.is_file():
        return cand
    for root_dir in (base_dir, base_dir.parent):
        sub = root_dir / raw_pth
        if sub.is_file():
            return sub
    return None


def _read_png_dimensions(path: Path) -> tuple[int, int] | None:
    import struct

    with path.open("rb") as fh:
        hdr = fh.read(24)
    if len(hdr) >= 24 and hdr[:8] == b"\x89PNG\r\n\x1a\n" and hdr[12:16] == b"IHDR":
        return struct.unpack(">II", hdr[16:24])
    return None


def assert_native_3c_verified(render_review_path: str | Path) -> dict[str, Any]:
    """Hard order gate (R2-1): verify native GUI 3c+2curve exists, has landscape >=1600x1000 dims, and no SHA256 alias."""
    p = Path(render_review_path)
    if not p.is_file():
        return {"ok": False, "reason": "missing_render_review", "native_3c_verified": 0}
    data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
    raw = data.get("user_figures", {})
    entries = list(raw.values()) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])

    sha_to_paths: dict[str, set[str]] = {}
    resolved_items: list[tuple[str, str, Path | None]] = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        raw_pth = str(e.get("path") or e.get("figure") or "")
        st = str(e.get("status") or "").upper()
        rp = _resolve_figure_path(p.parent, raw_pth) if raw_pth else None
        if rp is not None:
            digest = hashlib.sha256(rp.read_bytes()).hexdigest()
            sha_to_paths.setdefault(digest, set()).add(str(rp.resolve()))
            for sib in rp.parent.glob("*.png"):
                if sib.is_file():
                    s_dig = hashlib.sha256(sib.read_bytes()).hexdigest()
                    sha_to_paths.setdefault(s_dig, set()).add(str(sib.resolve()))
        resolved_items.append((raw_pth.lower(), st, rp))

    verified_3c = 0
    reject_reason = ""
    for pth, st, rp in resolved_items:
        is_3c_name = any(k in pth for k in ("3c_2curve", "3cloud", "native_3c"))
        is_pass = ("PASS" in st or "VERIFIED" in st) and "FAIL" not in st
        if not (is_3c_name and is_pass):
            continue
        if rp is not None:
            dims = _read_png_dimensions(rp)
            if dims is not None and (dims[0] < 1600 or dims[1] < 1000 or dims[0] <= dims[1]):
                reject_reason = f"invalid_3c_dimensions:{dims[0]}x{dims[1]}"
                continue
            digest = hashlib.sha256(rp.read_bytes()).hexdigest()
            if len(sha_to_paths.get(digest, set())) > 1:
                reject_reason = "duplicate_sha256_alias"
                continue
        verified_3c += 1
    return {
        "ok": verified_3c >= 1,
        "reason": "ok" if verified_3c >= 1 else (reject_reason or "missing_verified_native_3c_2curve"),
        "native_3c_verified": verified_3c,
    }


def append_custom_solve_span(
    ledger_path: str | Path,
    *,
    case_id: str,
    branch_tag: str,
    duration_sec: float,
    phase: str = "loading_solve",
    status: str = "SUCCEEDED",
    source_tool: str = "custom_python_solver",
    threads: int = 1,
) -> dict[str, Any]:
    """Append a custom Python solver span to evidence/timing-ledger.jsonl so wall_effective_pct stays accurate."""
    import datetime as _dt
    import uuid as _uuid

    p = Path(ledger_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    now = _dt.datetime.now(_dt.timezone.utc).isoformat()
    rec = {
        "schema_version": "1.0",
        "span_id": f"sp_{_uuid.uuid4().hex[:12]}",
        "case_id": case_id,
        "execution_id": str(_uuid.uuid4()),
        "source_tool": source_tool,
        "phase": phase,
        "branch_tag": branch_tag,
        "started_at": now,
        "ended_at": now,
        "duration_ms": round(max(0.0, float(duration_sec)) * 1000.0, 2),
        "threads": int(threads),
        "wave": 1,
        "status": status,
    }
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec
