#!/usr/bin/env python3
"""Cold-backup and run idempotent bi-level closeout backfill for V01..V04 (Decision 2A: S02-S17 untouched)."""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from geolab_v2.capabilities import CapabilityRegistry
from geolab_v2.case_bridge import _update_closeout_receipt_file, resolve_case_dir, run_v2_case_closeout
from geolab_v2.lineage_events import emit_lineage_event
from geolab_v2.knowledge_port import KnowledgePort
from itasca_geolab.closeout.asset_packager import package_case_research_object
from itasca_geolab.closeout.contracts import CloseoutInput
from itasca_geolab.closeout.writeback import emit_closeout_writeback
from itasca_geolab.code.env_fingerprint import collect_env_fingerprint
from itasca_geolab.knowledge import fts_store

OWN_LIB = Path(r"D:\CodexSidecars\itasca-mcp\own-library")
PB_ROOT = OWN_LIB / "parity-bricks"
BACKUP_DIR = Path(r"D:\CodexSidecars\backup\2026-11-26-bilevel-backfill")

TARGET_CASES = (
    ("V01_Yu2026_FVMDEM_UCS", "pre_v2_direct"),
    ("V02_Ding2026_JRMGE_Imbibition", "full"),
    ("V03a_Zhu2025_Water_BTS", "full"),
    ("V03b_Han2022_Coal_Water_BTS", "headless_numeric"),
    ("V04_Shi2024_SciRep_WaterPillar", "headless_numeric"),
)


def _snapshot_hashes() -> dict[str, str]:
    out: dict[str, str] = {}
    for sub in ("presets", "errata", "contrast", "monitor_priors", "cases_feedback"):
        d = PB_ROOT / sub
        if d.is_dir():
            for f in sorted(d.glob("*.json")):
                out[f"{sub}/{f.name}"] = hashlib.sha256(f.read_bytes()).hexdigest()
    v04_co = resolve_case_dir("V04_Shi2024_SciRep_WaterPillar") / "evidence" / "autoloop-closeout.json"
    if v04_co.is_file():
        out["V04/autoloop-closeout.json"] = hashlib.sha256(v04_co.read_bytes()).hexdigest()
    return out


def main() -> int:
    # 1. Cold backup (idempotent if backup dir doesn't exist yet)
    if not BACKUP_DIR.exists():
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        pb_bak = BACKUP_DIR / "parity-bricks"
        for sub in ("cases_feedback", "falsifications", "papers", "sim", "theory", "compositions", "schemas"):
            src = PB_ROOT / sub
            if src.is_dir():
                shutil.copytree(src, pb_bak / sub)
        cases_bak = BACKUP_DIR / "cases_closeout"
        cases_bak.mkdir(parents=True, exist_ok=True)
        for cid, _ in TARGET_CASES:
            cdir = resolve_case_dir(cid)
            co = cdir / "evidence" / "autoloop-closeout.json"
            if co.is_file():
                shutil.copy2(co, cases_bak / f"{cid}.autoloop-closeout.json")
        print(f"[backup] Cold backup created at {BACKUP_DIR}")
    else:
        print(f"[backup] Existing cold backup preserved at {BACKUP_DIR}")

    def _dedup_closeout_lineage_events(cdir_p: Path) -> None:
        ev_p = cdir_p / "evidence" / "lineage-events.jsonl"
        if not ev_p.is_file():
            return
        rows: list[dict] = []
        for ln in ev_p.read_text(encoding="utf-8", errors="replace").splitlines():
            if not ln.strip():
                continue
            try:
                rows.append(json.loads(ln))
            except Exception:
                continue
        non_closeout = [e for e in rows if e.get("event_type") != "CLOSEOUT_CONSOLIDATED"]
        closeouts = [e for e in rows if e.get("event_type") == "CLOSEOUT_CONSOLIDATED"]
        if len(closeouts) > 1:
            kept = non_closeout + [closeouts[-1]]
            tmp_ev = ev_p.with_suffix(".jsonl.tmp")
            tmp_ev.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in kept) + "\n", encoding="utf-8")
            tmp_ev.replace(ev_p)

    # 2. Run idempotent backfill on V01..V04
    for cid, mode in TARGET_CASES:
        cdir = resolve_case_dir(cid)
        _dedup_closeout_lineage_events(cdir)
        if mode == "pre_v2_direct":
            rs = json.loads((cdir / "outputs" / "results_summary.json").read_text(encoding="utf-8"))
            co = json.loads((cdir / "evidence" / "autoloop-closeout.json").read_text(encoding="utf-8"))
            pe_p = cdir / "outputs" / "paper_extraction.json"
            pe = json.loads(pe_p.read_text(encoding="utf-8")) if pe_p.is_file() else {}
            req = CloseoutInput(
                case_id=cid,
                case_dir=str(cdir),
                product=str(rs.get("product") or "pfc3d"),
                version="9.0",
                write_back=True,
            )
            receipts = emit_closeout_writeback(
                req,
                verdict="PASS",
                summary_text=f"Bi-level backfill for pre-v2 accepted case {cid}",
                assertions={"accepted": True, "case_dir": str(cdir), "mode": "pre_v2_direct"},
            )
            derived_ids_set: set[str] = set()
            for r in receipts:
                if "SKIP" in r.status or "ERROR" in r.status:
                    continue
                for rid in (getattr(r, "record_ids", None) or (str(r.record_id).split(",") if r.record_id else [])):
                    s = str(rid).strip()
                    if s:
                        derived_ids_set.add(s)
            derived_ids = sorted(derived_ids_set)
            ef = collect_env_fingerprint(solver_product=req.product)
            resolved_paper_id = str(rs.get("paper_id") or pe.get("paper_id") or co.get("paper_id") or "").strip() or None
            pkg = package_case_research_object(
                cdir, verdict="PASS", env_fingerprint=ef,
                paper_id=resolved_paper_id,
                used_assets=[], derived_assets=derived_ids,
            )
            if pkg.get("ok"):
                for r in receipts:
                    if r.module_id == "M7" and r.substore == "postprocess_ro_crate":
                        r.status = "PACKAGED_RO_CRATE"
                        r.record_id = f"ROCRATE-{cdir.name}"
                        r.record_ids = [f"ROCRATE-{cdir.name}"]
                        r.record_path = pkg.get("ro_crate_path")
                        r.tier = "SILVER"
                        r.sha256 = pkg.get("ro_crate_sha256") or pkg.get("metrics_lock_sha256")
                        r.skip_reason = None
            t_id = str(co.get("closeout_trace_id") or f"backfill-{cid}")
            emit_lineage_event(
                event_type="CLOSEOUT_CONSOLIDATED",
                payload={"verdict": "PASS", "used_assets": [], "derived_assets": derived_ids, "ro_crate_sha256": pkg.get("ro_crate_sha256")},
                trace_id=t_id,
                case_id=cid,
                case_dir=cdir,
                event_id=f"closeout:{cid}:{t_id}",
            )
            _update_closeout_receipt_file(
                cdir / "evidence" / "autoloop-closeout.json",
                receipts_dicts=[r.to_dict() for r in receipts],
                pkg=pkg,
                resolved_trace_id=t_id,
            )
            print(f"[backfill] {cid} ({mode}): accepted=True, modules={sorted({r.module_id for r in receipts})}")
        else:
            res = run_v2_case_closeout(cid, mode=mode, write_back=True, require_render_review=False)
            if not res.get("accepted"):
                print(f"[ERROR] {cid} failed: {res}")
                return 1
            mods = sorted({r.get("module_id") for r in (res.get("writeback_receipts") or [])})
            print(f"[backfill] {cid} ({mode}): accepted=True, modules={mods}, fed_into={len((res.get('lineage_receipt') or {}).get('fed_into') or [])}")

    # 3. 2nd consecutive V04 run -> assert 0 byte diff across pools
    snap1 = _snapshot_hashes()
    res2 = run_v2_case_closeout("V04_Shi2024_SciRep_WaterPillar", mode="headless_numeric", write_back=True, require_render_review=False)
    assert res2.get("accepted") is True
    snap2 = _snapshot_hashes()
    diffs = [k for k in sorted(set(snap1) | set(snap2)) if snap1.get(k) != snap2.get(k)]
    print(f"[idempotency] V04 2nd run diff count = {len(diffs)} ({diffs})")
    if diffs:
        return 2

    # 4. Verify live 115k+ KnowledgePort.query()
    kport = KnowledgePort(CapabilityRegistry())
    for prod in ("flac3d", None):
        qres = kport.query("Shi 2024 Kozeny-Carman 煤柱渗透率", product=prod, limit=8)
        top3 = [h["id"] for h in qres["fts_hits"][:3]]
        print(f"[fts-live] product={prod!r} total_rows={qres['fts_total_rows']} top3={top3}")
        if "ERRATA-V04-DISC-03" not in top3:
            print(f"[ERROR] ERRATA-V04-DISC-03 missing from Top-3 for product={prod!r}!")
            return 3
    doc = fts_store.get_entry_by_id("ERRATA-V04-DISC-03")
    print(f"[errata-doc] id={doc.get('id')} doi={doc.get('doi')} forbidden={doc.get('forbidden_nominal_formula')!r} corrected={doc.get('corrected_formula')!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
