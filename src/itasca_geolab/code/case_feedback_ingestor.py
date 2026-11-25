"""Pipe-3 Feedback Ingestor: distill verified case closeouts into own-library/parity-bricks/cases_feedback/."""
from __future__ import annotations

import datetime
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from ..bricks.pid_resolver import path_to_pid

DEFAULT_FEEDBACK_DIR = Path(r"D:\CodexSidecars\itasca-mcp\own-library\parity-bricks\cases_feedback")


def _atomic_write_json(path: Path, doc: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def ingest_case_to_parity_feedback(
    case_dir: str | Path,
    *,
    feedback_dir: str | Path = DEFAULT_FEEDBACK_DIR,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Read a closed case's evidence and upsert a Silver-filtered, idempotent feedback card."""
    from ..closeout.bronze_silver import classify_case_scripts
    from ..closeout.contrastive_distiller import (
        canonical_sha256,
        infer_case_product,
        infer_coupling_mode,
        validate_gold_promotion_guard,
    )
    cdir = Path(case_dir)
    rs_p = cdir / "outputs" / "results_summary.json"
    co_p = cdir / "evidence" / "autoloop-closeout.json"
    tl_p = cdir / "evidence" / "timing-ledger.jsonl"

    rs = json.loads(rs_p.read_text(encoding="utf-8", errors="replace")) if rs_p.is_file() else {}
    co = json.loads(co_p.read_text(encoding="utf-8", errors="replace")) if co_p.is_file() else {}
    if not isinstance(rs, dict):
        rs = {}
    if not isinstance(co, dict):
        co = {}
    case_id = str(rs.get("case_id") or co.get("case_id") or cdir.name)
    if not rs and not co:
        return {"ok": False, "reason": "missing_case_evidence", "case_id": case_id}
    slug = case_id.replace("-", "").upper()

    cls = classify_case_scripts(cdir, db_path=db_path)
    scripts = cls["silver_scripts"]
    bronze_scripts = cls["bronze_scripts"]
    silver_paths = [cdir / rel for rel in scripts if (cdir / rel).is_file()]

    plots = sorted(f.name for f in (cdir / "outputs" / "plots").glob("*.png")) if (cdir / "outputs" / "plots").is_dir() else []
    _ignore_mods = {"contracts", "__init__"}
    plot_mods: set[str] = set()
    mon_mods: set[str] = set()
    for fp in silver_paths:
        if fp.suffix.lower() == ".py":
            body = fp.read_text(encoding="utf-8", errors="replace")
            plot_mods.update(re.findall(r"itasca_(?:geolab|personal)\.plot\.([a-zA-Z0-9_]+)", body))
            mon_mods.update(re.findall(r"itasca_(?:geolab|personal)\.monitor\.([a-zA-Z0-9_]+)", body))
    for wsum_p in sorted(cdir.rglob("wave_m1_analysis_summary.json"))[:8]:
        try:
            wsum = json.loads(wsum_p.read_text(encoding="utf-8", errors="replace"))
            plot_mods.update(str(m) for m in (wsum.get("plot_modules_used") or []))
            mon_mods.update(str(m) for m in (wsum.get("monitor_modules_used") or []))
        except Exception:
            continue
    plot_mods -= _ignore_mods
    mon_mods -= _ignore_mods

    solve_s = 0.0
    timing_parse_errors = 0
    if tl_p.is_file():
        for ln in tl_p.read_text(encoding="utf-8", errors="replace").splitlines():
            if not ln.strip():
                continue
            try:
                o = json.loads(ln)
                solve_s += float(o.get("duration_sec") or (float(o.get("duration_ms") or 0.0) / 1000.0))
            except Exception:
                timing_parse_errors += 1

    software = infer_case_product(cdir, rs, co)
    coupling_mode = infer_coupling_mode(rs, co)
    study_preset = str(rs.get("study_preset") or co.get("study_preset") or "").strip()

    from ..core.io_guards import is_pytest_live_target_blocked

    fdir = Path(feedback_dir)
    out_card = fdir / f"CFC-{slug}.json"
    if is_pytest_live_target_blocked(out_card):
        return {"ok": False, "reason": "pytest_live_target_blocked", "case_id": case_id}
    prev_doc: dict[str, Any] = {}
    if out_card.is_file():
        try:
            loaded = json.loads(out_card.read_text(encoding="utf-8", errors="replace"))
            if isinstance(loaded, dict):
                prev_doc = loaded
        except Exception:
            prev_doc = {}

    card = {
        "schema": "case-feedback-card-v1",
        "case_id": case_id,
        "title": rs.get("title") or co.get("title") or cdir.name,
        "software": software,
        "coupling_mode": coupling_mode,
        "study_preset": study_preset,
        "sign_convention": rs.get("sign_convention", "ISRM_compression_positive"),
        "source_case_pid": path_to_pid(cdir),
        "known_good_scripts": scripts,
        "bronze_trial_scripts": bronze_scripts,
        "script_tiers": cls["tiers_by_script"],
        "plot_modules_used": sorted(plot_mods),
        "monitor_modules_used": sorted(mon_mods),
        "verified_plots": plots,
        "effective_solve_sec": round(solve_s, 2),
        "timing_ledger_parse_errors": timing_parse_errors,
        "key_metrics": {k: v for k, v in rs.items() if k not in ("branches", "plots") and isinstance(v, (int, float, str, bool))},
        "ingested_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }

    ok_guard, guard_errs = validate_gold_promotion_guard(card)
    if not ok_guard:
        return {"ok": False, "reason": "; ".join(guard_errs), "case_id": case_id}

    if prev_doc and canonical_sha256(prev_doc) == canonical_sha256(card):
        card["ingested_at_utc"] = str(prev_doc.get("ingested_at_utc") or card["ingested_at_utc"])
        card_sha = hashlib.sha256(out_card.read_bytes()).hexdigest()
        changed = False
    else:
        _atomic_write_json(out_card, card)
        card_sha = hashlib.sha256(out_card.read_bytes()).hexdigest()
        changed = True

    idx_entries = []
    for p in sorted(fdir.glob("CFC-*.json")):
        try:
            c = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            idx_entries.append({
                "case_id": c.get("case_id"),
                "title": c.get("title"),
                "software": c.get("software", "pfc3d"),
                "coupling_mode": c.get("coupling_mode"),
                "card_file": p.name,
                "effective_solve_sec": c.get("effective_solve_sec"),
                "n_plots": len(c.get("verified_plots") or []),
            })
        except Exception:
            continue
    idx_path = fdir / "index.json"
    idx_doc = {"count": len(idx_entries), "cards": idx_entries}
    idx_raw = json.dumps(idx_doc, ensure_ascii=False, indent=2)
    if not idx_path.is_file() or idx_path.read_text(encoding="utf-8", errors="replace") != idx_raw:
        idx_path.write_text(idx_raw, encoding="utf-8")

    return {
        "ok": True,
        "card_path": str(out_card),
        "case_id": case_id,
        "sha256": card_sha,
        "changed": changed,
        "silver_count": len(scripts),
        "bronze_count": len(bronze_scripts),
        "coupling_mode": coupling_mode,
        "indexed_total": len(idx_entries),
    }


def search_case_feedback(query: str, *, feedback_dir: str | Path = DEFAULT_FEEDBACK_DIR) -> list[dict[str, Any]]:
    """Retrieve matching past case feedback cards as reusable nutrients for the next MCP run."""
    fdir = Path(feedback_dir)
    if not fdir.is_dir():
        return []
    terms = [t.lower() for t in query.split() if t.strip()]
    hits = []
    for p in sorted(fdir.glob("CFC-*.json")):
        raw = p.read_text(encoding="utf-8", errors="replace")
        low = raw.lower()
        if all(t in low for t in terms):
            hits.append(json.loads(raw))
    return hits
