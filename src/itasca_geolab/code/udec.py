"""Block 2 UDEC ConPTY & batch driver facade plus recursive call/REA-151 safety guard."""
from __future__ import annotations

import re
from pathlib import Path

from .. import udec_conpty, udec_tools

_RE_UDEC_CALL = re.compile(
    r"""^\s*(?:program\s+)?call\s+(?:'([^']+)'|"([^"]+)"|([^\s;]+))""".strip(),
    re.IGNORECASE,
)
_MAX_CALL_DEPTH = 8


def validate_udec_call_targets_and_rea151(
    commands: str,
    *,
    allow_plot: bool = False,
    work_dir: str | Path | None = None,
    _visited: set[Path] | None = None,
    _depth: int = 0,
) -> None:
    """Run REA-151 CRITICAL gate on UDEC commands and recursively inspect local `call` script targets."""
    from itasca_geolab.gui.udec_conpty import UdecSafetyError, validate_udec_commands
    from itasca_geolab.code.rea151_linter import find_rea151_violations

    if _depth > _MAX_CALL_DEPTH:
        raise UdecSafetyError(f"UDEC `call` nesting exceeded max depth {_MAX_CALL_DEPTH}.")

    crit = [
        v for v in find_rea151_violations(commands, filename="udec_inline.udat")
        if v.get("severity") == "CRITICAL"
    ]
    if crit:
        first = crit[0]
        raise UdecSafetyError(
            f"PREFLIGHT_BLOCKED (udec L{first.get('line', '?')}): {first.get('rule')}: {first.get('msg')}"
        )

    visited = _visited if _visited is not None else set()
    base_dir = Path(work_dir) if work_dir else None

    for lineno, raw_line in enumerate(commands.splitlines(), start=1):
        code = raw_line.split(";", 1)[0].strip()
        if not code:
            continue
        m = _RE_UDEC_CALL.match(code)
        if not m:
            continue
        raw_target = (m.group(1) or m.group(2) or m.group(3) or "").strip()
        if not raw_target:
            continue
        cand = Path(raw_target)
        if not cand.is_absolute() and base_dir is not None:
            cand = base_dir / cand
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if not resolved.is_file() or resolved in visited:
            continue
        visited.add(resolved)
        try:
            target_text = resolved.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise UdecSafetyError(f"Line {lineno}: failed to read called UDEC script '{resolved}': {exc}") from exc
        if not target_text.strip():
            continue
        validate_udec_commands(
            target_text,
            allow_plot=allow_plot,
            work_dir=resolved.parent,
            _visited=visited,
            _depth=_depth + 1,
        )


__all__ = ["udec_conpty", "udec_tools", "validate_udec_call_targets_and_rea151"]
