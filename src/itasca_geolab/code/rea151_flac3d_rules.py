"""FLAC3D right-hand cylinder, state bitmask, zonearray ghost APIs, and CLI python exec semicolon rules."""
from __future__ import annotations

import re
from typing import Any


def find_flac3d_and_cli_violations(
    full_lower: str,
    code_lines: list[tuple[int, str]],
    *,
    ext: str,
) -> list[dict[str, Any]]:
    violations: list[dict[str, Any]] = []
    if ext in {".f3dat", ".dat", ".fis", ".py", ""}:
        for idx, line in code_lines:
            if re.search(r"\bzone\s+create\s+cylinder\b", line, re.IGNORECASE):
                pts = []
                for pk in range(4):
                    mp = re.search(
                        rf"\bpoint\s+{pk}\s*\(\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*,\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*,\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*\)",
                        line,
                        re.IGNORECASE,
                    )
                    if not mp:
                        break
                    pts.append((float(mp.group(1)), float(mp.group(2)), float(mp.group(3))))
                if len(pts) == 4:
                    p0, p1, p2, p3 = pts
                    v1 = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
                    v2 = (p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2])
                    v3 = (p3[0] - p0[0], p3[1] - p0[1], p3[2] - p0[2])
                    cx = v1[1] * v2[2] - v1[2] * v2[1]
                    cy = v1[2] * v2[0] - v1[0] * v2[2]
                    cz = v1[0] * v2[1] - v1[1] * v2[0]
                    det = cx * v3[0] + cy * v3[1] + cz * v3[2]
                    if det <= 1e-18:
                        violations.append({
                            "rule": "FLAC3D_CYLINDER_LEFTHANDED",
                            "severity": "CRITICAL",
                            "line": idx,
                            "content": line.strip()[:120],
                            "msg": f"FLAC3D 'zone create cylinder' 4-point triple product det={det:.3e} <= 0 (left-handed/coplanar), triggers Zone primitive error.",
                            "fix_action": "Swap point 1 and point 3 so ((p1-p0)x(p2-p0)).(p3-p0) > 0 (right-handed).",
                        })

    if ext == ".py":
        has_state_ctx = "state(" in full_lower or "zonearray" in full_lower
        has_za_ctx = "zonearray" in full_lower
        for idx, line in code_lines:
            if has_state_ctx and (
                re.search(r"\b(?:n_)?ten(?:sile)?\w*\s*=[^#\n]*&\s*(?:12|0x0*c)\b", line, re.IGNORECASE)
                or re.search(r"\b(?:n_)?shear\w*\s*=[^#\n]*&\s*(?:3|0x0*3)\b", line, re.IGNORECASE)
            ):
                violations.append({
                    "rule": "FLAC3D_ZONE_STATE_BITMASK_SWAP",
                    "severity": "CRITICAL",
                    "line": idx,
                    "content": line.strip()[:120],
                    "msg": "FLAC3D 9.0 zone.state bits are 1=shear-n, 2=tension-n, 4=shear-p, 8=tension-p; & 12 / & 3 swaps tension and shear.",
                    "fix_action": "Use (states & 5) != 0 for shear (1|4) and (states & 10) != 0 for tension (2|8).",
                })
            if has_za_ctx:
                m_ghost = re.search(r"\b(?:(?:itasca|it)\s*\.\s*zonearray|zonearray|za)\s*\.\s*(vol|stress_prin)\s*\(", line)
                if m_ghost:
                    bad_attr = m_ghost.group(1)
                    fix_to = "zonearray.volume()" if bad_attr == "vol" else "zonearray.stress_min() / stress_max()"
                    violations.append({
                        "rule": "FLAC3D_ZONEARRAY_GHOST_API",
                        "severity": "CRITICAL",
                        "line": idx,
                        "content": line.strip()[:120],
                        "msg": f"FLAC3D 9.0 Python API has no zonearray.{bad_attr}(), raises AttributeError.",
                        "fix_action": f"Replace with official API {fix_to}.",
                    })

    if ext in {".f3dat", ".p3dat", ".p2dat", ".3ddat", ".udat", ".dat", ""}:
        for idx, line in code_lines:
            if re.match(r"^\s*python\s+exec\b", line, re.IGNORECASE) and ";" in line:
                violations.append({
                    "rule": "ITASCA_PYTHON_EXEC_SEMICOLON",
                    "severity": "CRITICAL",
                    "line": idx,
                    "content": line.strip()[:120],
                    "msg": "Itasca 9.0 CLI splits `python exec` on semicolons `;` even inside quotes, causing SyntaxError: unterminated string literal.",
                    "fix_action": "Remove `;` from `python exec` single-line statements; use `python exec(open('D:/.../driver.py').read())` or `program call`.",
                })
    return violations
