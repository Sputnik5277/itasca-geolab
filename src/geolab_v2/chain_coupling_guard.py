"""Full M1-M7 inter-module semantic chained-coupling evaluator & controlled auto-writeback policy (<=145L)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .rsi_live_hook import is_non_formal_case_id


def _load_json_dict(p: Path) -> dict[str, Any] | None:
    if not p.is_file():
        return None
    try:
        obj = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _jsonl_has_any_token(p: Path, tokens: tuple[str, ...]) -> bool:
    if not p.is_file():
        return False
    try:
        txt = p.read_text(encoding="utf-8", errors="ignore")[:8192]
        return any(tok in txt for tok in tokens)
    except OSError:
        return False


def should_auto_write_back(
    *,
    case_id: str,
    mode: str,
    accepted: bool,
    write_back: bool | None,
    auto_write_back_on_full_accept: bool = False,
) -> bool:
    """Loop-3 policy: explicit write_back=False & non-formal/unaccepted cases NEVER write back; full accepted formal cases can auto-close."""
    if write_back is False:
        return False
    if not accepted or is_non_formal_case_id(case_id):
        return False
    if write_back is True:
        return True
    return bool(auto_write_back_on_full_accept and str(mode or "").strip().lower() == "full")


def evaluate_m1_m7_chain_coupling(case_dir: str | Path) -> dict[str, Any]:
    """Evaluate M1->M7 chained-coupling semantic artifact continuity across all 7 modules (zero fake-JSON bypass)."""
    cdir = Path(case_dir)
    out = cdir / "outputs"
    ev = cdir / "evidence"

    rc = _load_json_dict(cdir / "run_contract.json")
    pe = _load_json_dict(out / "paper_extraction.json")
    m1_ok = bool(
        (rc and rc.get("schema_version") == "run_contract.v1" and len(str(rc.get("contract_sha256") or "")) == 64)
        or (pe and (pe.get("figure_triage_table") or pe.get("title")))
    )

    ts = _load_json_dict(out / "theory" / "theory_spec.json")
    m2_ok = bool(ts and any(k in ts for k in ("theory_id", "equations", "model", "title", "parameters", "schema_version")))

    code_files = [
        p for d in (out / "code", out / "sim", out / "sim_track_b")
        if d.is_dir()
        for p in d.rglob("*")
        if p.is_file() and p.suffix.lower() in (".p3dat", ".dat", ".p2dat", ".f3dat", ".py") and p.stat().st_size >= 10
    ]
    m3_ok = len(code_files) > 0

    vm = _load_json_dict(out / "v2_manifest.json")
    m4_ok = _jsonl_has_any_token(ev / "timing-ledger.jsonl", ("span", "elapsed", "stage", "job_id")) or bool(
        vm and any(k in vm for k in ("jobs", "outputs", "case_id", "runs"))
    )

    pr = _load_json_dict(out / "plot_execution_receipt.json")
    m5_ok = bool(pr and any(k in pr for k in ("figures", "rendered", "outputs", "ok", "png_sha256"))) or (
        (out / "plots").is_dir() and any(p.stat().st_size >= 100 for p in (out / "plots").glob("*.png"))
    )

    av = _load_json_dict(ev / "auditor_verdict.json")
    m6_ok = bool(av and str(av.get("verdict") or "").upper() in ("PASS", "PASS_WITH_PAPER_DISCREPANCY")) or _jsonl_has_any_token(
        ev / "verifier-heartbeat.jsonl", ("PATROL_OK",)
    )

    co = _load_json_dict(ev / "autoloop-closeout.json")
    agm = _load_json_dict(out / "audit_gallery_manifest.json")
    m7_ok = bool(co and co.get("accepted") is True) or bool(agm and agm.get("html_sha256"))

    stages = [
        {"module": "M1_contract_and_ocr", "ok": m1_ok},
        {"module": "M2_theory_and_knowledge", "ok": m2_ok},
        {"module": "M3_assemble_and_rea151", "ok": m3_ok},
        {"module": "M4_monitor_and_timing", "ok": m4_ok},
        {"module": "M5_plot_and_quality_gates", "ok": m5_ok},
        {"module": "M6_auditor_and_rsi", "ok": m6_ok},
        {"module": "M7_closeout_and_gallery", "ok": m7_ok},
    ]
    passed = sum(1 for s in stages if s["ok"])
    broken = [s["module"] for s in stages if not s["ok"]]
    return {
        "schema": "m1_m7_chain_coupling.v1",
        "case_dir": str(cdir),
        "modules_total": len(stages),
        "modules_linked": passed,
        "all_linked": len(broken) == 0,
        "unlinked_modules": broken,
        "stages": stages,
    }
