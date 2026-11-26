"""Unified case results summary aggregator with Pareto <=30% / analytical <=2% dual-track validation."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from ..core.io_guards import atomic_write_json


def _assert_finite_tree(obj: Any, path: str = "summary") -> None:
    if isinstance(obj, float):
        if not math.isfinite(obj):
            raise ValueError(f"Non-finite float at {path}: {obj!r}")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _assert_finite_tree(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            _assert_finite_tree(item, f"{path}[{idx}]")


def _extract_condition_metrics(doc: dict[str, Any], source_rel: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if isinstance(doc.get("conditions"), list):
        for item in doc["conditions"]:
            if isinstance(item, dict):
                rows.append({**item, "_source": source_rel})
        return rows
    if isinstance(doc.get("cases"), dict):
        for cid, item in doc["cases"].items():
            if isinstance(item, dict):
                rows.append({"condition_id": cid, **item, "_source": source_rel})
        return rows
    if any(k in doc for k in ("condition_id", "branch_id", "ucs_mpa", "peak_ucs_mpa", "peak_stress_mpa", "young_gpa", "elastic_modulus_gpa")):
        rows.append({**doc, "_source": source_rel})
    return rows


def aggregate_case_summary(
    case_dir: str | Path,
    *,
    pareto_tol_pct: float = 30.0,
    analytical_tol_pct: float = 2.0,
    write_output: bool = True,
) -> dict[str, Any]:
    """Scan metrics_*.json / summary_*.json / phase*_summary.json and build unified results_summary.json."""
    cdir = Path(case_dir)
    out_root = cdir / "outputs"
    candidates: list[Path] = []
    for pat in ("**/summary_*.json", "**/metrics_*.json", "**/phase*_summary.json"):
        if out_root.is_dir():
            for fp in sorted(out_root.glob(pat)):
                if fp.is_file() and fp.name != "results_summary.json" and fp not in candidates:
                    candidates.append(fp)

    conditions: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    sources_used: list[str] = []
    for fp in candidates:
        try:
            raw = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
        except Exception as exc:
            raise ValueError(f"Unreadable metrics JSON {fp}: {exc}") from exc
        if not isinstance(raw, dict):
            continue
        _assert_finite_tree(raw, fp.name)
        rel = fp.relative_to(cdir).as_posix()
        extracted = _extract_condition_metrics(raw, rel)
        if extracted:
            sources_used.append(rel)
        for row in extracted:
            cid = str(row.get("condition_id") or row.get("branch_id") or row.get("case_id") or "").strip()
            dedup_key = f"{rel.split('/')[1] if '/' in rel else ''}:{cid}" if cid else f"{rel}:{len(conditions)}"
            if dedup_key not in seen_ids:
                seen_ids.add(dedup_key)
                conditions.append(row)

    ucs_errs = [abs(float(r[k])) for r in conditions for k in ("ucs_err_pct", "ucs_rel_err_pct") if r.get(k) is not None]
    e_errs = [abs(float(r[k])) for r in conditions for k in ("e_err_pct", "e_rel_err_pct") if r.get(k) is not None]
    gen_errs = [abs(float(r["rel_err_pct"])) for r in conditions if r.get("rel_err_pct") is not None]
    all_errs = ucs_errs + e_errs + gen_errs

    max_ucs_err = round(max(ucs_errs), 4) if ucs_errs else None
    max_e_err = round(max(e_errs), 4) if e_errs else None
    max_err = round(max(all_errs), 4) if all_errs else None

    ucs_vals = [float(r[k]) for r in conditions for k in ("ucs_mpa", "peak_ucs_mpa", "peak_stress_mpa") if r.get(k) is not None]
    e_vals = [float(r[k]) for r in conditions for k in ("young_gpa", "elastic_modulus_gpa") if r.get(k) is not None]
    analytical_errs = [abs(float(r["analytical_err_pct"])) for r in conditions if r.get("analytical_err_pct") is not None]

    summary: dict[str, Any] = {
        "schema_version": "results_summary.v2",
        "case_id": cdir.name,
        "status": "PASS" if (not conditions or max_err is None or max_err <= float(pareto_tol_pct)) else "FAIL",
        "n_conditions": len(conditions),
        "sources_used": sources_used,
        "conditions": conditions,
        "peak_stress_mpa": round(max(ucs_vals), 4) if ucs_vals else None,
        "young_gpa": round(max(e_vals), 4) if e_vals else None,
        "max_ucs_rel_err_pct": max_ucs_err,
        "max_e_rel_err_pct": max_e_err,
        "max_rel_err_pct": max_err,
        "pareto_tolerance_pct": float(pareto_tol_pct),
        "analytical_tolerance_pct": float(analytical_tol_pct),
        "pareto_pass": (max_err is None or max_err <= float(pareto_tol_pct)),
        "analytical_pass": (not analytical_errs or max(analytical_errs) <= float(analytical_tol_pct)),
    }
    _assert_finite_tree(summary, "aggregated_summary")
    if write_output:
        out_p = out_root / "results_summary.json"
        atomic_write_json(out_p, summary, idempotent=True, guard_live=False)
        summary["results_summary_path"] = str(out_p)
    return summary
