"""Zero-bypass run_contract.v1 guard, submit budget/circuit-breaker, and Gate 8 closeout check."""
from __future__ import annotations

import hashlib
import json
import math
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from . import case_bridge

CONTRACT_RULE_IDS: frozenset[str] = frozenset({
    "CONTRACT_SCHEMA_INVALID", "CONTRACT_BASELINE_TAMPERED", "CONTRACT_SUBCASE_OMITTED",
    "CONTRACT_GUARDRAIL_REGRESSION", "CONTRACT_BUDGET_EXCEEDED", "BUDGET_CIRCUIT_BREAKER",
})
_BUDGET_LOCK = threading.Lock()
_PASS_STATUSES = frozenset({"PASS", "SUCCEEDED", "OK", "COMPLETED"})

def is_non_bypassable_contract_rule(rule_id: str) -> bool:
    """Return True if rule_id is a zero-bypass contract or budget circuit-breaker rule."""
    return rule_id in CONTRACT_RULE_IDS or rule_id.startswith("CONTRACT_")

def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()

def canonical_contract_sha256(doc: dict[str, Any]) -> str:
    """Compute canonical SHA-256 of run_contract.v1 payload excluding contract_sha256."""
    body = {k: v for k, v in doc.items() if k != "contract_sha256"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()

def resolve_case_contract_dir(case_id: str = "", work_dir: Path | str | None = None, cases_root: Path | None = None) -> tuple[Path | None, Path | None, bool]:
    """Return (base_dir, contract_path, was_enrolled) for case_id/work_dir."""
    cands: list[Path] = []
    if (case_id or "").strip():
        try:
            cands.append(case_bridge.resolve_case_dir(case_id.strip(), cases_root=cases_root or case_bridge.DEFAULT_CASES_ROOT))
        except ValueError:
            pass
    if work_dir:
        cands.append(Path(work_dir))
    for base in cands:
        enrolled = (base / "evidence" / "contract_enrolled.flag").is_file() or (base / "outputs" / "contract_budget.json").is_file()
        for rel in ("run_contract.json", "outputs/run_contract.json"):
            if (cp := base / rel).is_file():
                flag = base / "evidence" / "contract_enrolled.flag"
                if not flag.exists():
                    flag.parent.mkdir(parents=True, exist_ok=True)
                    flag.write_text(case_id or base.name, encoding="utf-8")
                return base, cp, True
        if enrolled:
            return base, None, True
    return (cands[0] if cands else None), None, False

def _resolve_ref(base_dir: Path, contract_dir: Path, raw_p: str) -> Path:
    p = Path(raw_p)
    return p if p.is_absolute() else next((r / p for r in (contract_dir, base_dir) if (r / p).exists()), contract_dir / p)

def _budget_path(base_dir: Path) -> Path:
    out_dir = base_dir / "outputs"
    return (out_dir / "contract_budget.json") if out_dir.is_dir() else (base_dir / "contract_budget.json")

def load_budget_state(base_dir: Path, contract_doc: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """Load budget state; disk contract_budget.json takes precedence over inline fallback."""
    for bp in (_budget_path(base_dir), base_dir / "contract_budget.json"):
        if bp.is_file():
            try:
                data = json.loads(bp.read_text(encoding="utf-8", errors="replace"))
                if not isinstance(data, dict):
                    return {}, f"Corrupt budget ledger: {bp.name}"
                return data, None
            except Exception as exc:
                return {}, f"Unreadable budget ledger {bp.name}: {exc}"
    if isinstance(contract_doc.get("budget_state"), dict) and contract_doc["budget_state"]:
        return dict(contract_doc["budget_state"]), None
    return {"submits_used": 0, "wall_minutes": 0.0, "consecutive_non_improving": 0, "circuit_breaker_tripped": False}, None

def _copy_tree(pairs: list[tuple[Path, Path]]) -> list[str]:
    for src, dst in pairs:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    return [dst.name for _, dst in pairs]

def snapshot_best_verified(base_dir: Path, rel_paths: list[str] | tuple[str, ...] | None = None) -> dict[str, Any]:
    """Save verified outputs into outputs/snapshots/best_verified/ for one-step rollback."""
    snap_dir, out_dir = base_dir / "outputs" / "snapshots" / "best_verified", base_dir / "outputs"
    snap_dir.mkdir(parents=True, exist_ok=True)
    targets = [base_dir / rp for rp in rel_paths if (base_dir / rp).is_file()] if rel_paths else (
        ([out_dir / "results_summary.json"] if (out_dir / "results_summary.json").is_file() else [])
        + (sorted(out_dir.glob("metrics_*.json")) if out_dir.is_dir() else [])
    )
    pairs = [(s, snap_dir / (s.relative_to(out_dir) if out_dir in s.parents else Path(s.name))) for s in targets]
    return {"snapshot_dir": str(snap_dir), "files": _copy_tree(pairs)}

def restore_best_verified(base_dir: Path) -> dict[str, Any]:
    """Restore outputs/ from outputs/snapshots/best_verified/ and isolate unverified metrics_*."""
    snap_dir, out_dir = base_dir / "outputs" / "snapshots" / "best_verified", base_dir / "outputs"
    if not snap_dir.is_dir():
        return {"rollback_restored": False, "restored_files": []}
    snap_rels = {s.relative_to(snap_dir).as_posix() for s in snap_dir.rglob("*") if s.is_file()}
    if out_dir.is_dir():
        quarantine = base_dir / "outputs" / "snapshots" / f"quarantine_{int(time.time())}"
        for mp in sorted(out_dir.glob("metrics_*.json")):
            if mp.relative_to(out_dir).as_posix() not in snap_rels:
                quarantine.mkdir(parents=True, exist_ok=True)
                shutil.move(str(mp), str(quarantine / mp.name))
    pairs = [(snap_dir / r, out_dir / r) for r in sorted(snap_rels)]
    _copy_tree(pairs)
    return {"rollback_restored": bool(snap_rels), "restored_files": sorted(snap_rels)}

def _viol(rule_id: str, message: str, remediation: str) -> dict[str, Any]:
    return {"rule_id": rule_id, "severity": "CRITICAL", "line": 1, "message": message, "remediation": remediation}

def _validate_contract_integrity(contract_path: Path, base_dir: Path) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    try:
        doc = json.loads(contract_path.read_text(encoding="utf-8", errors="replace"))
    except Exception as exc:
        return None, [_viol("CONTRACT_SCHEMA_INVALID", f"Invalid run_contract.json: {exc}", "Fix JSON syntax.")]
    if not isinstance(doc, dict) or doc.get("schema_version") != "run_contract.v1" or any(
        req not in doc for req in ("case_id", "required_subcases", "guardrails", "budget")
    ):
        return None, [_viol("CONTRACT_SCHEMA_INVALID", "run_contract.json missing schema_version='run_contract.v1' or required keys.", "Regenerate via render_sim_kickoff.py --contract.")]
    _raw_sha = str(doc.get("contract_sha256") or "").strip().lower()
    if len(_raw_sha) != 64 or canonical_contract_sha256(doc) != _raw_sha: return doc, [_viol("CONTRACT_BASELINE_TAMPERED", "contract_sha256 missing or mismatch.", "Restore signed run_contract.json.")]
    fb = doc.get("frozen_baseline") if isinstance(doc.get("frozen_baseline"), dict) else {}
    pairs = [(str(fb[pk]), str(fb[sk])) for pk, sk in (("baseline_path", "baseline_sha256"), ("target_path", "target_sha256")) if fb.get(pk) and fb.get(sk)]
    pairs.extend((str(k), str(v)) for k, v in (fb.get("frozen_hashes") or {}).items() if k and v)
    for raw_p, exp_sha in pairs:
        rp = _resolve_ref(base_dir, contract_path.parent, raw_p)
        if not rp.is_file() or _sha256_file(rp).lower() != exp_sha.strip().lower(): return doc, [_viol("CONTRACT_BASELINE_TAMPERED", f"SHA-256 mismatch/missing: {raw_p}", "Restore frozen files.")]
    return doc, []

def _eval_budget(doc: dict[str, Any], base_dir: Path, *, for_submit: bool) -> list[dict[str, Any]]:
    bcfg = doc.get("budget") if isinstance(doc.get("budget"), dict) else {}
    st, err = load_budget_state(base_dir, doc)
    if err:
        return [_viol("CONTRACT_BASELINE_TAMPERED", err, "Restore contract_budget.json.")]
    used, max_sub = int(st.get("submits_used", 0) or 0), int(bcfg.get("max_submits", 6) or 6)
    max_wall, patience = float(bcfg.get("max_wall_minutes", 45.0) or 45.0), int(bcfg.get("no_progress_patience", 2) or 2)
    no_prog = int(st.get("consecutive_non_improving", 0) or 0)
    wall = float(st.get("wall_minutes", 0.0) or 0.0)
    if st.get("started_at"):
        wall = max(wall, max(0.0, (time.time() - float(st["started_at"])) / 60.0))
    if bool(st.get("circuit_breaker_tripped")) or no_prog >= patience:
        restore_best_verified(base_dir); return [_viol("BUDGET_CIRCUIT_BREAKER", f"BUDGET_CIRCUIT_BREAKER tripped (no_progress={no_prog}/{patience}).", "Restored best_verified/; stop.")]
    if ((used >= max_sub) if for_submit else (used > max_sub)) or wall > max_wall:
        restore_best_verified(base_dir); return [_viol("CONTRACT_BUDGET_EXCEEDED", f"Budget exceeded (submits={used}/{max_sub}, wall={wall:.1f}/{max_wall} min).", "Stop and inspect best_verified/.")]
    return []

def check_submit_contract(*, case_id: str = "", work_dir: Path | str | None = None, operation: str = "solve", source: str = "submit", cases_root: Path | None = None) -> list[dict[str, Any]]:
    """Submit-time contract integrity and budget/circuit-breaker guard (no-op if never enrolled)."""
    if operation != "solve" and not source.startswith("submit"):
        return []
    with _BUDGET_LOCK:
        base_dir, cp, enrolled = resolve_case_contract_dir(case_id=case_id, work_dir=work_dir, cases_root=cases_root)
        if not enrolled:
            return []
        if cp is None or base_dir is None:
            return [_viol("CONTRACT_BASELINE_TAMPERED", "Enrolled case lost run_contract.json (contract deletion blocked).", "Restore run_contract.json.")]
        doc, errs = _validate_contract_integrity(cp, base_dir)
        return errs if (errs or doc is None) else _eval_budget(doc, base_dir, for_submit=True)

def record_submit_usage(*, case_id: str = "", work_dir: Path | str | None = None, cases_root: Path | None = None, improved: bool | None = None) -> dict[str, Any]:
    """Atomically increment submit counter and progress patience in contract_budget.json."""
    with _BUDGET_LOCK:
        base_dir, cp, _ = resolve_case_contract_dir(case_id=case_id, work_dir=work_dir, cases_root=cases_root)
        if cp is None or base_dir is None:
            return {"recorded": False}
        doc = json.loads(cp.read_text(encoding="utf-8", errors="replace"))
        st, _ = load_budget_state(base_dir, doc)
        st.setdefault("started_at", time.time())
        st["submits_used"] = int(st.get("submits_used", 0) or 0) + 1
        if improved is not None:
            st["consecutive_non_improving"] = 0 if improved else (int(st.get("consecutive_non_improving", 0) or 0) + 1)
        if int(st.get("consecutive_non_improving", 0) or 0) >= int((doc.get("budget") or {}).get("no_progress_patience", 2) or 2):
            st["circuit_breaker_tripped"] = True
        bp = _budget_path(base_dir)
        bp.parent.mkdir(parents=True, exist_ok=True)
        bp.write_text(json.dumps(st, indent=2), encoding="utf-8")
        return {"recorded": True, **st}

def _check_guardrails_and_subcases(doc: dict[str, Any], base_dir: Path) -> list[dict[str, Any]]:
    errs: list[dict[str, Any]] = []
    sum_p = base_dir / "outputs" / "results_summary.json"
    sum_doc = json.loads(sum_p.read_text(encoding="utf-8", errors="replace")) if sum_p.is_file() else {}
    obs_subs: dict[str, str] = {}
    for val in (sum_doc.get("subcases"), sum_doc.get("cases")):
        if isinstance(val, dict):
            obs_subs.update({str(sk): str(sv.get("status", "PASS") if isinstance(sv, dict) else sv).upper() for sk, sv in val.items()})
        elif isinstance(val, list):
            for sk in val:
                obs_subs.setdefault(str(sk), "PASS")
    for mp in (base_dir / "outputs").glob("metrics_*.json") if (base_dir / "outputs").is_dir() else []:
        try:
            md = json.loads(mp.read_text(encoding="utf-8", errors="replace"))
            if isinstance(md, dict):
                obs_subs.setdefault(mp.stem.replace("metrics_", "", 1), str(md.get("status", "PASS")).upper())
        except Exception:
            pass
    missing = [s for s in (doc.get("required_subcases") or []) if obs_subs.get(s) not in _PASS_STATUSES]
    if missing:
        errs.append(_viol("CONTRACT_SUBCASE_OMITTED", f"Missing/non-passing workload subcases: {missing}", "Run all required_subcases."))
    obs_m = {k: v for src in (doc.get("observed_metrics"), sum_doc.get("guardrail_metrics"), sum_doc.get("metrics")) if isinstance(src, dict) for k, v in src.items()}
    for mname, rule in ((doc.get("guardrails") or {}).get("metrics") or {}).items():
        if not isinstance(rule, dict):
            continue
        if mname not in obs_m:
            errs.append(_viol("CONTRACT_GUARDRAIL_REGRESSION", f"Missing guardrail metric: {mname}", "Export guardrail metrics."))
            continue
        val = float(obs_m[mname])
        if not math.isfinite(val) or ("min" in rule and val < float(rule["min"])) or ("max" in rule and val > float(rule["max"])):
            errs.append(_viol("CONTRACT_GUARDRAIL_REGRESSION", f"Guardrail {mname}={val} violated {rule}", "Restore baseline."))
        elif "baseline" in rule and "max_regression_pct" in rule and float(rule["baseline"]) != 0.0:
            base, tol, d = float(rule["baseline"]), float(rule["max_regression_pct"]), str(rule.get("direction") or "abs").lower()
            pct = ((base - val) if d == "higher_better" else ((val - base) if d == "lower_better" else abs(val - base))) / abs(base) * 100.0
            if pct > tol:
                errs.append(_viol("CONTRACT_GUARDRAIL_REGRESSION", f"Guardrail {mname}={val} regressed {pct:.2f}% > {tol}%", "Restore baseline."))
    for pk, bad in (("ek_eb", lambda v: (not math.isfinite(v)) or v > 0.01), ("orphan_balls", lambda v: (not math.isfinite(v)) or v > 0), ("coord_number", lambda v: (not math.isfinite(v)) or v < 9.0), ("damage_initial", lambda v: (not math.isfinite(v)) or abs(v - 1.0) > 1e-9)):
        if pk in obs_m and bad(float(obs_m[pk])):
            errs.append(_viol("CONTRACT_GUARDRAIL_REGRESSION", f"Physics lock {pk}={obs_m[pk]} violated", "Restore physics locks."))
    return errs

def enforce_closeout_gate8(*, case_id: str, closeout_result: dict[str, Any], cases_root: Path | None = None) -> dict[str, Any]:
    """Gate 8 closeout verification against run_contract.v1; no-op when case never enrolled."""
    base_dir, cp, enrolled = resolve_case_contract_dir(case_id=case_id, cases_root=cases_root)
    if not enrolled:
        return closeout_result
    if cp is None or base_dir is None:
        errs = [_viol("CONTRACT_BASELINE_TAMPERED", "Enrolled case lost run_contract.json (contract deletion blocked).", "Restore run_contract.json.")]
    else:
        doc, errs = _validate_contract_integrity(cp, base_dir)
        if doc is not None and not errs:
            errs.extend(_eval_budget(doc, base_dir, for_submit=False))
            errs.extend(_check_guardrails_and_subcases(doc, base_dir))
    out = dict(closeout_result)
    if errs:
        rb = restore_best_verified(base_dir) if base_dir is not None else {}
        out["gate8_contract_check"] = {"checked": True, "status": "FAIL", "violations": errs, **rb}
        out["accepted"] = False
        out.setdefault("closeout_warnings", []).extend(e["message"] for e in errs)
        return out
    out["gate8_contract_check"] = {"checked": True, "status": "PASS", "case_id": case_id}
    return out
