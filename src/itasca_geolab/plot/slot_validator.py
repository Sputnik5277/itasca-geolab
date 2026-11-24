"""Slot A-D, 0-orphan-ball, ISRM sign & headless PLOT guard for Block 3."""
from __future__ import annotations

import re
from typing import Any

from .contracts import PlotRequest

VALID_SLOT_KINDS = frozenset({
    "A", "B", "C", "D",
    "ball", "fracture", "chart_table", "wall", "contact", "clump", "zone", "contour",
})


def validate_plot_request(req: PlotRequest) -> dict[str, Any]:
    """Enforce Block 3 physical plotting invariants before sending commands to GUI/engine."""
    errors: list[str] = []
    if req.slot_kind not in VALID_SLOT_KINDS:
        errors.append(f"Unsupported slot_kind={req.slot_kind!r}; expected one of {sorted(VALID_SLOT_KINDS)}")
    if req.orphan_ball_cnt > 0:
        errors.append(
            f"Orphan ball gate blocked render: orphan_ball_cnt={req.orphan_ball_cnt} > 0 "
            "(delete free balls before loading/plotting)."
        )
    if req.headless_udec and re.search(r"\bplot\s+(?:create|export|item|bitmap|current|show)\b", req.raw_commands, re.I):
        errors.append("UDEC headless PLOT commands are forbidden (blocks/hangs console).")
    ent_text = " ".join(req.entities).lower()
    if req.slot_kind in {"C", "chart_table"} and any(k in ent_text for k in ("stress", "应力", "sigma", "σ")):
        if req.isrm_sign not in {"compression_positive", "tension_positive"}:
            errors.append(f"Invalid isrm_sign={req.isrm_sign!r} for stress curve.")
        if "scale-y" not in (req.raw_commands or "").lower() and req.isrm_sign != "compression_positive":
            errors.append("Stress chart_table requires ISRM compression_positive calibration or scale-y -1.0.")
    if req.dpi < 72:
        errors.append(f"DPI {req.dpi} below minimum 72.")
    return {"ok": len(errors) == 0, "errors": errors, "slot_kind": req.slot_kind}
