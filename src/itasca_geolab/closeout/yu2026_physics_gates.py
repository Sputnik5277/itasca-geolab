"""Fail-closed Yu2026 physics closeout gates (reseat_diff, quasi-static Ek/Es, 7-ch energy, balance)."""
from __future__ import annotations

import math
from typing import Any

REQUIRED_ENERGY_7CH: tuple[str, ...] = (
    "boundary_work",
    "strain_linear",
    "strain_pb",
    "slip_energy",
    "dashpot_energy",
    "damp_energy",
    "kinetic_energy",
)


def _finite_float(val: Any) -> float | None:
    if isinstance(val, bool) or val is None:
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def evaluate_yu2026_physics_closeout(
    metrics: dict[str, Any],
    *,
    max_ek_over_es_pct: float = 1.0,
    peak_rel_tol: float = 1e-4,
    require_all_7_channels: bool = True,
) -> dict[str, Any]:
    """Fail-closed verification of Yu2026 redlines #5/#8/#9 for PFC cyclic/uniaxial simulations."""
    blockers: list[str] = []
    checks: dict[str, Any] = {}
    if not isinstance(metrics, dict) or not metrics:
        return {"ok": False, "blockers": ["EMPTY_OR_INVALID_METRICS_PAYLOAD"], "checks": {}}

    # 1. Pre-load reseat_diff == 0 (Redline #5)
    pre = metrics.get("pre_load_audit")
    if not isinstance(pre, dict) or "reseat_diff" not in pre:
        blockers.append("PRE_LOAD_MISSING_RESEAT_DIFF")
        checks["reseat_ok"] = False
    else:
        rd = _finite_float(pre.get("reseat_diff"))
        if rd is None or rd != 0.0:
            blockers.append(f"RESEAT_CRACK_DRIFT: reseat_diff={pre.get('reseat_diff')!r} (must be 0)")
            checks["reseat_ok"] = False
        else:
            checks["reseat_ok"] = True

    # 2. Pre-peak quasi-static Ek/Es < limit (Redline #8)
    qs = metrics.get("quasi_static")
    ek_pct: float | None = None
    if isinstance(qs, dict):
        if "max_ek_over_es_pct" in qs:
            ek_pct = _finite_float(qs.get("max_ek_over_es_pct"))
        elif "ekin_estrain_pct" in qs:
            ek_pct = _finite_float(qs.get("ekin_estrain_pct"))
        elif "max_ek_over_es_prepeak" in qs:
            r = _finite_float(qs.get("max_ek_over_es_prepeak"))
            ek_pct = None if r is None else (r * 100.0)
    if ek_pct is None or ek_pct < 0.0:
        blockers.append("QUASI_STATIC_MISSING_OR_INVALID_EK_ES")
        checks["quasi_static_ok"] = False
    elif ek_pct >= float(max_ek_over_es_pct):
        blockers.append(
            f"QUASI_STATIC_VIOLATION: Ek/Es={ek_pct:.4f}% >= {float(max_ek_over_es_pct):.4f}%"
        )
        checks["quasi_static_ok"] = False
    else:
        checks["quasi_static_ok"] = True
        checks["max_ek_over_es_pct"] = ek_pct

    # 3. 7-channel PFC energy completeness (Redline #9)
    en = metrics.get("energy_7ch")
    if require_all_7_channels:
        if not isinstance(en, dict):
            blockers.append("ENERGY_7CH_MISSING_DICT")
            checks["energy_7ch_ok"] = False
        else:
            missing = [k for k in REQUIRED_ENERGY_7CH if k not in en]
            non_finite = [k for k in REQUIRED_ENERGY_7CH if k in en and _finite_float(en[k]) is None]
            if missing:
                blockers.append(f"ENERGY_7CH_MISSING_CHANNELS: {','.join(missing)}")
            if non_finite:
                blockers.append(f"ENERGY_7CH_NON_FINITE: {','.join(non_finite)}")
            checks["energy_7ch_ok"] = (not missing and not non_finite)
    else:
        checks["energy_7ch_ok"] = True

    # 4. Zero-error balance: peak_mpa & crack counts (Redline #8)
    bal = metrics.get("balance_check")
    if not isinstance(bal, dict):
        blockers.append("BALANCE_CHECK_MISSING")
        checks["balance_ok"] = False
    else:
        bal_ok = True
        pk_csv = _finite_float(bal.get("peak_mpa_csv"))
        pk_sum = _finite_float(bal.get("peak_mpa_summary"))
        if pk_csv is None or pk_sum is None or pk_csv <= 0.0:
            blockers.append("BALANCE_PEAK_MPA_INVALID")
            bal_ok = False
        else:
            rel_err = abs(pk_csv - pk_sum) / max(abs(pk_csv), 1e-12)
            checks["peak_rel_err"] = rel_err
            if rel_err > float(peak_rel_tol):
                blockers.append(f"BALANCE_PEAK_MISMATCH: csv={pk_csv} vs summary={pk_sum} (rel={rel_err:.2e})")
                bal_ok = False

        nf_csv = _finite_float(bal.get("Nf_csv_end"))
        nf_len = _finite_float(bal.get("Nf_cracks_len"))
        if nf_csv is None or nf_len is None or nf_csv < 0.0 or int(nf_csv) != nf_csv or int(nf_len) != nf_len:
            blockers.append("BALANCE_NF_INVALID")
            bal_ok = False
        elif int(nf_csv) != int(nf_len):
            blockers.append(f"BALANCE_NF_MISMATCH: csv_end={int(nf_csv)} vs cracks_len={int(nf_len)}")
            bal_ok = False
        elif "pair_sum" in bal and bal["pair_sum"] is not None:
            ps = _finite_float(bal["pair_sum"])
            if ps is None or int(ps) != int(nf_csv):
                blockers.append(f"BALANCE_PAIR_SUM_MISMATCH: pair_sum={bal['pair_sum']!r} vs Nf={int(nf_csv)}")
                bal_ok = False
        checks["balance_ok"] = bal_ok

    return {"ok": len(blockers) == 0, "blockers": blockers, "checks": checks}
