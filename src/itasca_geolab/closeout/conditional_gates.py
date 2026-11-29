"""Artifact-driven conditional closeout gates (Yu2026 physics, local gradient convergence, midline interface)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .gradient_convergence_gate import (
    evaluate_local_gradient_convergence,
    evaluate_midline_interface_integrity,
)
from .yu2026_physics_gates import REQUIRED_ENERGY_7CH, evaluate_yu2026_physics_closeout


def _load_json_dict(path: Path, warnings: list[str]) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        warnings.append(f"corrupt_gate_artifact:{path.name}:{exc}")
        return {"_corrupt_error": str(exc)}
    if not isinstance(raw, dict):
        warnings.append(f"invalid_gate_artifact:{path.name}:expected_json_object")
        return {"_corrupt_error": "expected_json_object"}
    return raw


def run_conditional_physics_and_gradient_gates(
    case_dir: Path,
    summary_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run Yu2026 physics / gradient convergence / midline gates automatically when their artifacts exist."""
    summary = summary_data if isinstance(summary_data, dict) else {}
    out_dir = case_dir / "outputs"
    warnings: list[str] = []
    blockers: list[str] = []
    result: dict[str, Any] = {"checked": False, "ok": True, "vetoed": False}

    # 1. Yu2026 physics closeout gate (triggered by yu2026_physics_metrics.json, summary key, or full energies.json)
    yu_payload = _load_json_dict(out_dir / "yu2026_physics_metrics.json", warnings)
    if yu_payload is None and isinstance(summary.get("yu2026_physics_metrics"), dict):
        yu_payload = dict(summary["yu2026_physics_metrics"])
    if yu_payload is None:
        en_raw = _load_json_dict(out_dir / "energies.json", warnings)
        if en_raw is not None:
            if "_corrupt_error" in en_raw:
                yu_payload = en_raw
            elif any(k in en_raw for k in ("pre_load_audit", "quasi_static", "balance_check")):
                yu_payload = dict(en_raw)
                if "energy_7ch" not in yu_payload and all(k in en_raw for k in REQUIRED_ENERGY_7CH):
                    yu_payload["energy_7ch"] = {k: en_raw[k] for k in REQUIRED_ENERGY_7CH}
            elif any(k in summary for k in ("pre_load_audit", "quasi_static", "balance_check")):
                yu_payload = {
                    "pre_load_audit": summary.get("pre_load_audit"),
                    "quasi_static": summary.get("quasi_static"),
                    "balance_check": summary.get("balance_check"),
                    "energy_7ch": en_raw.get("energy_7ch") if isinstance(en_raw.get("energy_7ch"), dict) else en_raw,
                }
    if yu_payload is not None:
        result["checked"] = True
        if "_corrupt_error" in yu_payload:
            yu_res = {"ok": False, "blockers": [f"CORRUPT_YU2026_PHYSICS_ARTIFACT:{yu_payload['_corrupt_error']}"], "checks": {}}
        else:
            yu_res = evaluate_yu2026_physics_closeout(yu_payload)
        result["yu2026_physics"] = yu_res
        if not yu_res.get("ok"):
            blockers.extend(f"yu2026_physics:{b}" for b in (yu_res.get("blockers") or ["FAILED"]))

    # 2. Local gradient convergence gate (triggered by gradient_convergence.json or summary key)
    grad_payload = _load_json_dict(out_dir / "gradient_convergence.json", warnings)
    if grad_payload is None and isinstance(summary.get("gradient_convergence"), dict):
        grad_payload = dict(summary["gradient_convergence"])
    if grad_payload is not None:
        result["checked"] = True
        if "_corrupt_error" in grad_payload:
            grad_res = {"all_converged": False, "violations": [f"CORRUPT_GRADIENT_ARTIFACT:{grad_payload['_corrupt_error']}"]}
        else:
            grad_res = evaluate_local_gradient_convergence(
                grad_payload.get("coarse_metrics") or {},
                grad_payload.get("fine_metrics") or {},
                global_tol_pct=float(grad_payload.get("global_tol_pct", 2.0)),
                local_tol_pct=float(grad_payload.get("local_tol_pct", 10.0)),
            )
        result["gradient_convergence"] = grad_res
        if not grad_res.get("all_converged"):
            blockers.extend(f"gradient_convergence:{v}" for v in (grad_res.get("violations") or ["FAILED"]))

    # 3. Midline interface integrity gate (triggered by midline_interface.json or summary key)
    mid_payload = _load_json_dict(out_dir / "midline_interface.json", warnings)
    if mid_payload is None and isinstance(summary.get("midline_interface"), dict):
        mid_payload = dict(summary["midline_interface"])
    if mid_payload is not None:
        result["checked"] = True
        if "_corrupt_error" in mid_payload:
            mid_res = {"ok": False, "violations": [f"CORRUPT_MIDLINE_ARTIFACT:{mid_payload['_corrupt_error']}"]}
        else:
            mid_res = evaluate_midline_interface_integrity(
                r_mm=mid_payload.get("r_mm") or [],
                sigma1_mpa=mid_payload.get("sigma1_mpa") or [],
                r_front_mm=mid_payload.get("r_front_mm"),
                is_uniform_wet=bool(mid_payload.get("is_uniform_wet", False)),
            )
        result["midline_interface"] = mid_res
        if not mid_res.get("ok"):
            blockers.extend(f"midline_interface:{v}" for v in (mid_res.get("violations") or ["FAILED"]))

    result["warnings"] = warnings
    result["blockers"] = blockers
    if blockers:
        result["ok"] = False
        result["vetoed"] = True
    return result
