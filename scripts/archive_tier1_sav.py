#!/usr/bin/env python3
"""Reversible Tier-1 .sav cache archiver for own-library/cases/ (DRY-RUN by default; active cases protected)."""
from __future__ import annotations

import argparse
import datetime
import json
import shutil
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

DEFAULT_CASES_ROOT = Path(r"D:\CodexSidecars\itasca-mcp\own-library\cases")
DEFAULT_TRASH_ROOT = Path(r"D:\CodexSidecars\trash")
PROTECTED_ACTIVE_CASES = frozenset({
    "V02_Ding2026_JRMGE_Imbibition",
    "V03a_Zhu2025_Water_BTS",
    "V03b_Han2022_Coal_Water_BTS",
    "S03_PFC3D_Freeze_Thaw_Damage",
})
TIER1_EXTS = frozenset({".sav", ".f3sav", ".p3sav"})


def scan_candidates(cases_root: Path) -> dict:
    du = shutil.disk_usage(str(cases_root))
    protected_mb = 0.0
    candidates: list[dict] = []
    for c in sorted(cases_root.iterdir()):
        if not c.is_dir():
            continue
        has_crate = (c / "ro-crate-metadata.json").is_file()
        has_lock = (c / "outputs" / "metrics_lock.json").is_file()
        savs = [f for f in sorted(c.rglob("*")) if f.is_file() and f.suffix.lower() in TIER1_EXTS]
        mb = sum(f.stat().st_size for f in savs) / 1e6
        if c.name in PROTECTED_ACTIVE_CASES:
            protected_mb += mb
            continue
        if savs and has_crate and has_lock:
            candidates.append({
                "case": c.name,
                "files": [str(f) for f in savs],
                "file_count": len(savs),
                "size_mb": round(mb, 2),
            })
    return {
        "disk_free_gb": round(du.free / 1e9, 1),
        "protected_active_cases": sorted(PROTECTED_ACTIVE_CASES),
        "protected_sav_gb": round(protected_mb / 1000.0, 2),
        "archivable_benchmark_cases": len(candidates),
        "archivable_sav_gb": round(sum(x["size_mb"] for x in candidates) / 1000.0, 2),
        "candidates": candidates,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Reversible Tier-1 .sav cache archiver (dry-run by default)")
    ap.add_argument("--cases-root", default=str(DEFAULT_CASES_ROOT))
    ap.add_argument("--trash-root", default=str(DEFAULT_TRASH_ROOT))
    ap.add_argument("--execute", action="store_true", help="Actually move benchmark .sav files into trash archive with tombstone")
    args = ap.parse_args()

    cases_root = Path(args.cases_root)
    report = scan_candidates(cases_root)
    if not args.execute:
        print(json.dumps({"mode": "DRY_RUN_NO_FILES_MOVED", **report}, ensure_ascii=False, indent=2))
        return 0

    stamp = datetime.datetime.now().strftime("%Y%m%d")
    dest_root = Path(args.trash_root) / f"{stamp}-sav-tier1-archive"
    moved = []
    for item in report["candidates"]:
        cdir = cases_root / item["case"]
        tomb_entries = []
        for raw in item["files"]:
            src = Path(raw)
            rel = src.relative_to(cdir)
            dst = dest_root / item["case"] / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            tomb_entries.append({"rel_path": rel.as_posix(), "archived_to": str(dst)})
        tomb = cdir / "outputs" / "tier1_sav_tombstone.json"
        tomb.write_text(json.dumps({
            "schema_version": "1.0",
            "archived_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "archived_files": tomb_entries,
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        moved.append({"case": item["case"], "moved_files": len(tomb_entries), "size_mb": item["size_mb"]})
    print(json.dumps({"mode": "EXECUTED_REVERSIBLE_MOVE", "archive_dir": str(dest_root), "moved": moved}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
