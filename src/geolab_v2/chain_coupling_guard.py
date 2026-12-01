"""Full M1-M7 inter-module chained-coupling evaluator & controlled auto-writeback policy (<=120L)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .rsi_live_hook import is_non_formal_case_id


def _is_non_empty_artifact(p: Path) -> bool:
    if not p.is_file():
        return False
    try:
        st = p.stat()
        if st.st_size < 4:
            return False
        head = p.read_text(encoding="utf-8", errors="ignore")[:64].strip()
        return head not in ("", "{}", "[]", "null")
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
    """Evaluate M1->M7 chained-coupling non-empty artifact continuity across all 7 modules."""
    cdir = Path(case_dir)
    out = cdir / "outputs"
    ev = cdir / "evidence"
    stages: list[dict[str, Any]] = [
        {
            "module": "M1_contract_and_ocr",
            "ok": _is_non_empty_artifact(cdir / "run_contract.json") or _is_non_empty_artifact(out / "paper_extraction.json"),
            "artifacts": [p.name for p in (cdir / "run_contract.json", out / "paper_extraction.json") if _is_non_empty_artifact(p)],
        },
        {
            "module": "M2_theory_and_knowledge",
            "ok": _is_non_empty_artifact(out / "theory" / "theory_spec.json") or _is_non_empty_artifact(cdir / "run_contract.json"),
            "artifacts": [str(p.relative_to(cdir)) for p in (out / "theory" / "theory_spec.json",) if _is_non_empty_artifact(p)],
        },
        {
            "module": "M3_assemble_and_rea151",
            "ok": any(d.is_dir() and any(d.rglob("*")) for d in (out / "code", out / "sim", out / "sim_track_b")),
            "artifacts": [d.name for d in (out / "code", out / "sim", out / "sim_track_b") if d.is_dir() and any(d.rglob("*"))],
        },
        {
            "module": "M4_monitor_and_timing",
            "ok": _is_non_empty_artifact(ev / "timing-ledger.jsonl") or _is_non_empty_artifact(out / "v2_manifest.json"),
            "artifacts": [p.name for p in (ev / "timing-ledger.jsonl", out / "v2_manifest.json") if _is_non_empty_artifact(p)],
        },
        {
            "module": "M5_plot_and_quality_gates",
            "ok": _is_non_empty_artifact(out / "plot_execution_receipt.json") or ((out / "plots").is_dir() and any((out / "plots").glob("*.png"))),
            "artifacts": [p.name for p in (out / "plot_execution_receipt.json", out / "plot_plan.json") if _is_non_empty_artifact(p)],
        },
        {
            "module": "M6_auditor_and_rsi",
            "ok": _is_non_empty_artifact(ev / "auditor_verdict.json") or _is_non_empty_artifact(ev / "verifier-heartbeat.jsonl"),
            "artifacts": [p.name for p in (ev / "auditor_verdict.json", ev / "verifier-heartbeat.jsonl") if _is_non_empty_artifact(p)],
        },
        {
            "module": "M7_closeout_and_gallery",
            "ok": _is_non_empty_artifact(ev / "autoloop-closeout.json") or _is_non_empty_artifact(out / "audit_gallery_manifest.json"),
            "artifacts": [p.name for p in (ev / "autoloop-closeout.json", out / "audit_gallery_manifest.json") if _is_non_empty_artifact(p)],
        },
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
