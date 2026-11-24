"""Pipe-3 Feedback Ingestor: distill verified case closeouts into own-library/parity-bricks/cases_feedback/ (<=160L)."""
from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any

from ..bricks.pid_resolver import path_to_pid

DEFAULT_FEEDBACK_DIR = Path(r"D:\CodexSidecars\itasca-mcp\own-library\parity-bricks\cases_feedback")


def ingest_case_to_parity_feedback(
    case_dir: str | Path,
    *,
    feedback_dir: str | Path = DEFAULT_FEEDBACK_DIR,
) -> dict[str, Any]:
    """Read a closed case's results_summary + autoloop-closeout + scripts and upsert a reusable feedback card."""
    cdir = Path(case_dir)
    rs_p = cdir / "outputs" / "results_summary.json"
    co_p = cdir / "evidence" / "autoloop-closeout.json"
    tl_p = cdir / "evidence" / "timing-ledger.jsonl"

    rs = json.loads(rs_p.read_text(encoding="utf-8", errors="replace")) if rs_p.is_file() else {}
    co = json.loads(co_p.read_text(encoding="utf-8", errors="replace")) if co_p.is_file() else {}
    case_id = str((rs.get("case_id") if isinstance(rs, dict) else None) or (co.get("case_id") if isinstance(co, dict) else None) or cdir.name)
    if (not isinstance(rs, dict) or not rs) and (not isinstance(co, dict) or not co):
        return {"ok": False, "reason": "missing_case_evidence", "case_id": case_id}
    slug = case_id.replace("-", "").upper()

    import re as _re
    script_exts = (".p3dat", ".f3dat", ".p3fis", ".fis", ".py")
    script_paths: list[Path] = [f for f in cdir.glob("*") if f.is_file() and f.suffix.lower() in script_exts]
    sdir = cdir / "scripts"
    if sdir.is_dir():
        script_paths.extend(
            f for f in sdir.rglob("*")
            if f.is_file() and "__pycache__" not in f.parts and f.suffix.lower() in script_exts
        )
    scripts = sorted({f.relative_to(cdir).as_posix() for f in script_paths})
    plots = sorted(f.name for f in (cdir / "outputs" / "plots").glob("*.png")) if (cdir / "outputs" / "plots").is_dir() else []
    _ignore_mods = {"contracts", "__init__"}
    plot_mods: set[str] = set()
    mon_mods: set[str] = set()
    for fp in script_paths:
        if fp.suffix.lower() == ".py":
            body = fp.read_text(encoding="utf-8", errors="replace")
            plot_mods.update(_re.findall(r"itasca_(?:geolab|personal)\.plot\.([a-zA-Z0-9_]+)", body))
            mon_mods.update(_re.findall(r"itasca_(?:geolab|personal)\.monitor\.([a-zA-Z0-9_]+)", body))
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

    card = {
        "schema": "case-feedback-card-v1",
        "case_id": case_id,
        "title": rs.get("title") or co.get("title") or cdir.name,
        "coupling_mode": rs.get("coupling_mode") or co.get("coupling_mode") or "unknown",
        "sign_convention": rs.get("sign_convention", "ISRM_compression_positive"),
        "source_case_pid": path_to_pid(cdir),
        "known_good_scripts": scripts,
        "plot_modules_used": sorted(plot_mods),
        "monitor_modules_used": sorted(mon_mods),
        "verified_plots": plots,
        "effective_solve_sec": round(solve_s, 2),
        "timing_ledger_parse_errors": timing_parse_errors,
        "key_metrics": {k: v for k, v in rs.items() if k not in ("branches", "plots") and not isinstance(v, (list, dict))},
        "ingested_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }

    fdir = Path(feedback_dir)
    fdir.mkdir(parents=True, exist_ok=True)
    out_card = fdir / f"CFC-{slug}.json"
    out_card.write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")

    # Rebuild lightweight index for instant next-case retrieval
    idx_entries = []
    for p in sorted(fdir.glob("CFC-*.json")):
        try:
            c = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            idx_entries.append({
                "case_id": c.get("case_id"),
                "title": c.get("title"),
                "coupling_mode": c.get("coupling_mode"),
                "card_file": p.name,
                "effective_solve_sec": c.get("effective_solve_sec"),
                "n_plots": len(c.get("verified_plots") or []),
            })
        except Exception:
            continue
    (fdir / "index.json").write_text(json.dumps({"count": len(idx_entries), "cards": idx_entries}, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "card_path": str(out_card), "case_id": case_id, "indexed_total": len(idx_entries)}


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
