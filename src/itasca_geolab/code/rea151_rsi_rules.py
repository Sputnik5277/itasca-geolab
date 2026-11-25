"""RSI-promoted static lint rules (#55-#57) imported by rea151_linter.py (keeps linter <= 940L cap)."""
from __future__ import annotations

import re
from typing import Any


def find_rsi_promoted_violations(
    full_lower: str,
    code_lines: list[tuple[int, str]],
) -> list[dict[str, Any]]:
    """Return violations for high-frequency RSI errors promoted into static gates (#55-#57)."""
    violations: list[dict[str, Any]] = []

    # #55: `plot view projection orthographic` -> ValueError: Unused extra parameter (orthographic)
    for ln, c in code_lines:
        _c_unquoted = re.sub(r"'[^']*'|\"[^\"]*\"", "''", c)
        if re.search(r"\bplot\b[^\n;]*\b(?:view|projection)\b[^\n;]*\borthographic\b", _c_unquoted, re.IGNORECASE):
            violations.append({
                "rule": "PFC9_PLOT_VIEW_ORTHOGRAPHIC_EXTRA",
                "severity": "CRITICAL",
                "line": ln,
                "content": c.strip()[:120],
                "msg": "Itasca 9.0 rejects 'orthographic' in plot view projection (ValueError: Unused extra parameter).",
                "fix_action": "Replace 'orthographic' with 'parallel' (or 'perspective') in plot view projection.",
            })

    # #56: `chart-history` right after `model restore` without solve/cycle exports blank 1e301 grid
    if (
        re.search(r"\bmodel\s+restore\b", full_lower)
        and re.search(r"\bchart-history\b", full_lower)
        and not re.search(r"\b(?:model\s+(?:solve|cycle)|chart-table)\b", full_lower)
    ):
        violations.append({
            "rule": "PFC9_RESTORE_CHART_HISTORY_EMPTY",
            "severity": "WARNING",
            "line": 1,
            "content": "model restore + chart-history without solve/cycle or chart-table",
            "msg": "'model restore' clears in-memory history buffers; static 'chart-history' exports a blank 1e301 grid.",
            "fix_action": "Export .tab data during solve and plot with 'table import' + 'chart-table' after restore.",
        })

    # #57: PFC3D `lin_mode 1` swallows freeze-thaw water-ball radius expansion force
    if (
        re.search(r"\blin_mode\s+1\b", full_lower)
        and re.search(r"(?:freeze|thaw|ice|water[^\n]{0,40}expan|radius\s+multiply|ball\.radius\s*=)", full_lower)
        and "rgap" not in full_lower
    ):
        violations.append({
            "rule": "PFC9_FREEZE_THAW_LIN_MODE_ONE",
            "severity": "WARNING",
            "line": 1,
            "content": "lin_mode 1 inside freeze-thaw / radius-expansion script without rgap",
            "msg": "PFC3D incremental 'lin_mode 1' ignores contact overlap from water-ball radius expansion (0 cracks).",
            "fix_action": "Use reference gap ('rgap') or switch expansion contacts to absolute 'lin_mode 0' per S-03 template.",
        })

    return violations
