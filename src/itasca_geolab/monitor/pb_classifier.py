"""Pure crack & intermediate-state anomaly classifier for Block 4 (Monitor)."""
from __future__ import annotations

import math
from numbers import Integral, Real
from typing import Any, Iterable

EVENT_KEYS = (
    "pb_bond_break_total",
    "pb_bond_break_tension",
    "pb_bond_break_shear",
    "pb_bond_break_unknown",
)


def classify_pb_event(model: str, payload: list[Any] | tuple[Any, ...]) -> dict[str, Any]:
    """Zero-based Python bond_break payload classification aligned with FISH entries(1..4)."""
    if model != "linearpbond":
        return {"accepted": False, "reason": "unsupported_contact_model", "model": model}
    mode = payload[1] if len(payload) > 1 else None
    if isinstance(mode, Integral) and not isinstance(mode, bool):
        category = "tension" if mode == 1 else ("shear" if mode == 2 else "unknown")
    else:
        category = "unknown"
    strength = payload[2] if len(payload) > 2 else None
    energy = payload[3] if len(payload) > 3 else None
    valid_s = isinstance(strength, Real) and not isinstance(strength, bool) and math.isfinite(float(strength)) and float(strength) >= 0
    valid_e = isinstance(energy, Real) and not isinstance(energy, bool) and math.isfinite(float(energy)) and float(energy) >= 0
    return {
        "accepted": True,
        "model": model,
        "mode_raw": mode,
        "category": category,
        "payload_length": len(payload),
        "failure_strength_pa": float(strength) if valid_s else None,
        "bond_strain_energy_j": float(energy) if valid_e else None,
    }


def summarize_crack_events(events: Iterable[dict[str, Any]]) -> dict[str, int]:
    """Aggregate classified PB events into deterministic crack counters."""
    counts = dict.fromkeys(EVENT_KEYS, 0)
    for ev in events:
        if not ev.get("accepted"):
            continue
        counts["pb_bond_break_total"] += 1
        cat = ev.get("category")
        if cat == "tension":
            counts["pb_bond_break_tension"] += 1
        elif cat == "shear":
            counts["pb_bond_break_shear"] += 1
        else:
            counts["pb_bond_break_unknown"] += 1
    return counts


def detect_intermediate_anomalies(
    *,
    live_refresh: bool,
    orphan_ball_cnt: int = 0,
    unbalanced_ratio: float | None = None,
) -> list[str]:
    """Flag runtime anomalies before loading or rendering continues."""
    anomalies: list[str] = []
    if not live_refresh:
        anomalies.append("GUI_AUTO_REFRESH_PAUSED: enable live model refresh before solve.")
    if orphan_ball_cnt > 0:
        anomalies.append(f"ORPHAN_BALLS_DETECTED: {orphan_ball_cnt} floating ball(s) with 0 contacts.")
    if unbalanced_ratio is not None and (not math.isfinite(unbalanced_ratio) or unbalanced_ratio > 0.1):
        anomalies.append(f"UNBALANCED_RATIO_HIGH: ratio={unbalanced_ratio}")
    return anomalies
