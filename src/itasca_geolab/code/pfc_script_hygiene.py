"""Lightweight script hygiene & physics-gauge helpers derived from V02 post-mortem lessons.

1. `write_p3dat_crlf`: prevents PFC3D 9.00.184 headless console from swallowing 6 bytes after
   `program call '...'` when scripts are written with Unix LF line endings.
2. `build_full_height_radial_gauge_fish`: generates a 5-ring x 8-octant (40 outer-surface balls)
   radial/volumetric strain gauge covering |z| <= 0.80*(H/2) so rock dilatancy turnaround is never
   missed by mid-height-only 8-ball sampling.
3. `build_flac3d_smooth_contour_cmd`: emits `method average` smooth nodal interpolation contour
   command (avoids blocky default `method constant` and invalid `continuous on` syntax in FLAC3D 9.0).
"""
from __future__ import annotations

import re
from pathlib import Path

_PROGRAM_CALL_RE = re.compile(r"^\s*program\s+call\b", re.IGNORECASE)


def normalize_p3dat_crlf(script_text: str) -> str:
    """Normalize .p3dat to CRLF and insert 2 comment padding lines after every `program call`."""
    raw_lines = script_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    n = len(raw_lines)
    for idx, line in enumerate(raw_lines):
        out.append(line)
        if _PROGRAM_CALL_RE.match(line):
            nxt1 = raw_lines[idx + 1].strip() if idx + 1 < n else ""
            nxt2 = raw_lines[idx + 2].strip() if idx + 2 < n else ""
            if not (nxt1.startswith(";") and nxt2.startswith(";")):
                out.append("; [hygiene] CRLF padding line 1 after program call (PFC3D 9.0 swallow guard)")
                out.append("; [hygiene] CRLF padding line 2 after program call (PFC3D 9.0 swallow guard)")
    return "\r\n".join(out) + ("\r\n" if out and out[-1] != "" else "")


def read_script_preserve_newlines(
    path: str | Path, *, encoding: str = "utf-8-sig", errors: str = "replace"
) -> str:
    """Read script text without universal-newline stripping so CRLF vs LF stays observable (#48)."""
    with open(path, "r", encoding=encoding, errors=errors, newline="") as fh:
        return fh.read()


def write_p3dat_crlf(path: str | Path, script_text: str) -> Path:
    """Write a .p3dat file strictly with Windows CRLF bytes and program-call comment padding."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(normalize_p3dat_crlf(script_text).encode("utf-8"))
    return p


def ensure_p3dat_crlf_file(path: str | Path) -> str:
    """Mutating admission: auto-normalize LF-only or mixed CRLF/LF .p3dat containing unpadded `program call` to CRLF."""
    p = Path(path)
    raw = read_script_preserve_newlines(p, encoding="utf-8", errors="replace")
    if p.suffix.lower() == ".p3dat":
        raw_lines = raw.splitlines(keepends=True)
        needs_fix = any(
            _PROGRAM_CALL_RE.match(ln)
            and not ln.endswith("\r\n")
            and (i + 1 < len(raw_lines) and raw_lines[i + 1].strip() and not raw_lines[i + 1].strip().startswith(";"))
            for i, ln in enumerate(raw_lines)
        )
        if needs_fix:
            write_p3dat_crlf(p, raw)
            return read_script_preserve_newlines(p, encoding="utf-8", errors="replace")
    return raw


def admit_batch_scripts(scripts: list[str], *, skip_preflight: bool = False) -> list[dict]:
    """Single batch admission chokepoint: dual-host lock + CRLF mutating pass + rea151 + bricks gate."""
    from .dual_host_lock import assert_host_lock_available
    assert_host_lock_available(scope="console_batch")
    warnings_out: list[dict] = []
    if skip_preflight:
        return warnings_out
    from .rea151_linter import find_rea151_violations
    from ..bricks.gate import audit_undeclared_production_script, enforce_parity_bricks_text
    from .batch_scheduler import collect_script_dependencies

    checked: set[Path] = set()
    for s in scripts:
        sp_root = Path(s)
        if not sp_root.is_file():
            continue
        dep_scripts = [
            d for d in collect_script_dependencies(sp_root, max_depth=2)
            if d.suffix.lower() in {".p3dat", ".p3fis", ".f3dat", ".f3fis", ".dat", ".fis"}
        ] or [sp_root.resolve()]
        for sp in dep_scripts:
            if sp in checked or not sp.is_file():
                continue
            checked.add(sp)
            txt = ensure_p3dat_crlf_file(sp)
            crit = [v for v in find_rea151_violations(txt, filename=sp.name) if v.get("severity") == "CRITICAL"]
            if crit:
                raise ValueError(f"PREFLIGHT_BLOCKED ({sp.name} L{crit[0].get('line', '?')}): {crit[0].get('rule')}: {crit[0].get('msg')}")
            if "@bricks:" in txt.lower() or "@papers:" in txt.lower():
                enforce_parity_bricks_text(txt, label=sp.name)
            else:
                w = audit_undeclared_production_script(txt, path=sp, label=sp.name)
                if w:
                    warnings_out.append(w)
    return warnings_out


def build_full_height_radial_gauge_fish(
    *,
    radius_m: float = 0.025,
    height_m: float = 0.100,
    z_span_ratio: float = 0.80,
    n_rings: int = 5,
    n_octants: int = 8,
    fish_fn_name: str = "init_full_height_radial_gauge",
) -> str:
    """Return PFC3D 9.0 FISH snippet registering n_rings x n_octants perimeter gauge balls."""
    z_max = 0.5 * height_m * min(max(z_span_ratio, 0.5), 0.90)
    r_inner = 0.84 * radius_m
    rings = [round(-z_max + 2.0 * z_max * k / max(n_rings - 1, 1), 6) for k in range(n_rings)]
    rings_str = ", ".join(str(v) for v in rings)
    return (
        f"; Full-height {n_rings}x{n_octants}={n_rings * n_octants} outer-surface gauge balls "
        f"(|z| <= {z_max * 1000:.1f} mm) for true volumetric dilatancy\r\n"
        f"fish define {fish_fn_name}\r\n"
        f"  global g_lat_balls = list\r\n"
        f"  global g_lat_r0 = list\r\n"
        f"  local z_targets = list({rings_str})\r\n"
        f"  local n_ang = {int(n_octants)}\r\n"
        f"  loop foreach local zt z_targets\r\n"
        f"    loop local ai (0, n_ang - 1)\r\n"
        f"      local th = 2.0 * math.pi * ai / n_ang\r\n"
        f"      local tx = {radius_m:.6f} * math.cos(th)\r\n"
        f"      local ty = {radius_m:.6f} * math.sin(th)\r\n"
        f"      local best_b = null\r\n"
        f"      local best_d = 1e9\r\n"
        f"      loop foreach local bp ball.list\r\n"
        f"        local px = ball.pos.x(bp)\r\n"
        f"        local py = ball.pos.y(bp)\r\n"
        f"        local pz = ball.pos.z(bp)\r\n"
        f"        local rr = math.sqrt(px*px + py*py)\r\n"
        f"        if rr >= {r_inner:.6f}\r\n"
        f"          local dd = (px - tx)^2 + (py - ty)^2 + (pz - zt)^2\r\n"
        f"          if dd < best_d\r\n"
        f"            best_d = dd\r\n"
        f"            best_b = bp\r\n"
        f"          endif\r\n"
        f"        endif\r\n"
        f"      endloop\r\n"
        f"      if best_b # null\r\n"
        f"        g_lat_balls = list.append(g_lat_balls, best_b)\r\n"
        f"        g_lat_r0 = list.append(g_lat_r0, math.sqrt(ball.pos.x(best_b)^2 + ball.pos.y(best_b)^2))\r\n"
        f"      endif\r\n"
        f"    endloop\r\n"
        f"  endloop\r\n"
        f"end\r\n"
    )


def build_flac3d_smooth_contour_cmd(
    plot_name: str,
    field_expr: str,
    *,
    vmin: float | None = None,
    vmax: float | None = None,
    intervals: int = 64,
    group_range: str | None = None,
) -> str:
    """Return FLAC3D 9.0 smooth continuous contour command using `method average` + 64 intervals."""
    parts = [f"plot '{plot_name}' item create zone active on contour {field_expr} method average"]
    if vmin is not None and vmax is not None and vmax > vmin:
        dx = (vmax - vmin) / max(int(intervals), 8)
        parts.append(f"ramp minimum {vmin:.6g} maximum {vmax:.6g} interval {dx:.6g}")
    if group_range:
        parts.append(f"range group '{group_range}'")
    return " ".join(parts)
