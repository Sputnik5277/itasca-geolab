"""Shared timing span normalization & log marker parsing helpers (extracted for <=500L budget)."""
from __future__ import annotations

import re
from typing import Any

VALID_PHASES = frozenset({
    "open_gui",
    "specimen_gen",
    "bonding_gate",
    "precond",
    "loading_solve",
    "post_extract",
    "plotting_render",
    "calibrate",
    "closeout_audit",
    "close_gui",
    "short_code",
    "other",
})

VALID_GEOLAB_MODULES: frozenset[str] = frozenset({"M1", "M2", "M3", "M4", "M5", "M6", "M7"})
_MODULE_STAGE_TO_GEOLAB: dict[str, str] = {
    "prompt": "M1",
    "prompts": "M1",
    "theory": "M2",
    "code": "M3",
    "verify": "M3",
    "assemble": "M3",
    "short_code": "M3",
    "monitor": "M4",
    "solve": "M4",
    "calibrate": "M4",
    "specimen_gen": "M4",
    "bonding_gate": "M4",
    "precond": "M4",
    "loading_solve": "M4",
    "open_gui": "M4",
    "close_gui": "M4",
    "plot": "M5",
    "render": "M5",
    "plot_plan": "M5",
    "plot_execute": "M5",
    "roadmap": "M5",
    "plotting_render": "M5",
    "history": "M6",
    "rsi": "M6",
    "post_processing": "M7",
    "post-processing": "M7",
    "postprocess": "M7",
    "post_extract": "M7",
    "closeout": "M7",
    "closeout_audit": "M7",
}


def normalize_geolab_module(geolab_module: str | None = None, module_stage: str | None = None) -> str | None:
    """Normalize a GeoLab module identifier (M1-M7) or legacy stage alias; returns None if invalid."""
    for raw in (geolab_module, module_stage):
        if raw is None:
            continue
        s = str(raw).strip()
        if not s:
            continue
        up = s.upper()
        if up in VALID_GEOLAB_MODULES:
            return up
        mapped = _MODULE_STAGE_TO_GEOLAB.get(s.lower())
        if mapped:
            return mapped
    return None


_TIMING_MARKER_RE = re.compile(
    r"ITASCA_TIMING_STAGE\|phase=([a-z0-9_]+)\|event=(start|end)(?:\|branch=([^|\r\n]+))?(?:\|wall_s=([0-9.eE+-]+))?",
    re.IGNORECASE,
)


def parse_log_stage_spans(
    log_text: str,
    *,
    case_id: str,
    source_tool: str,
    branch_tag: str,
    total_elapsed_ms: float,
    execution_id: str | None = None,
    threads: int | None = None,
    wave: int | None = None,
    status: str = "SUCCEEDED",
    default_phase: str = "loading_solve",
    artifacts: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Parse zero-intrusion ITASCA_TIMING_STAGE log markers into sub-phase spans (fallback to single inferred span)."""
    starts: dict[str, float] = {}
    parsed: list[dict[str, Any]] = []
    for m in _TIMING_MARKER_RE.finditer(log_text or ""):
        ph = m.group(1).lower()
        ev = m.group(2).lower()
        br = (m.group(3) or branch_tag).strip() or branch_tag
        ws = float(m.group(4)) if m.group(4) else None
        if ev == "start" and ws is not None:
            starts[ph] = ws
        elif ev == "end" and ph in starts and ws is not None:
            dur_ms = round(max(0.0, (ws - starts.pop(ph)) * 1000.0), 2)
            parsed.append({
                "phase": ph if ph in VALID_PHASES else "other",
                "branch_tag": br,
                "duration_ms": dur_ms,
                "breakdown": {"marker_source": "ITASCA_TIMING_STAGE"},
            })

    if not parsed:
        # Backward-compatible Batch 4B log anchor heuristic (e.g. SLEEVE_GATE_OK + loading solve)
        low = (log_text or "").lower()
        if "sleeve_gate_ok" in low and total_elapsed_ms > 0:
            parsed = [
                {"phase": "specimen_gen", "branch_tag": branch_tag, "duration_ms": round(total_elapsed_ms * 0.4, 2), "breakdown": {"marker_source": "anchor_estimate"}},
                {"phase": "bonding_gate", "branch_tag": branch_tag, "duration_ms": round(total_elapsed_ms * 0.1, 2), "breakdown": {"marker_source": "anchor_estimate"}},
                {"phase": "precond", "branch_tag": branch_tag, "duration_ms": round(total_elapsed_ms * 0.5, 2), "breakdown": {"marker_source": "anchor_estimate"}},
            ]
        else:
            parsed = [{
                "phase": default_phase if default_phase in VALID_PHASES else "loading_solve",
                "branch_tag": branch_tag,
                "duration_ms": round(max(0.0, float(total_elapsed_ms)), 2),
                "breakdown": {"marker_source": "script_level"},
            }]

    out: list[dict[str, Any]] = []
    for item in parsed:
        out.append({
            "case_id": case_id,
            "execution_id": execution_id,
            "source_tool": source_tool,
            "phase": item["phase"],
            "branch_tag": item["branch_tag"],
            "duration_ms": item["duration_ms"],
            "threads": threads,
            "wave": wave,
            "status": status,
            "artifacts": list(artifacts or []),
            "breakdown": item["breakdown"],
        })
    return out
