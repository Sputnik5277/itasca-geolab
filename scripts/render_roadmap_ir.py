#!/usr/bin/env python3
"""Render adaptive technical roadmap from paper_extraction.json into runtime/roadmaps/<case_id>/."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from geolab_v2.case_bridge import validate_case_id
from itasca_geolab.plot.roadmap_ir import build_ir_from_paper_extraction, load_roadmap_spec
from itasca_geolab.plot.roadmap_render import render_roadmap

CASES_ROOT = Path(r"D:\CodexSidecars\itasca-mcp\own-library\cases")
REPO_ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    ap = argparse.ArgumentParser(description="Render pure-Python cycle-aware roadmap IR.")
    ap.add_argument("--case-id", required=True)
    ap.add_argument("--spec", default=None, help="Optional custom roadmap_spec.json path.")
    ap.add_argument("--out-root", default=str(REPO_ROOT / "runtime" / "roadmaps"))
    args = ap.parse_args()

    cid = validate_case_id(args.case_id)
    case_dir = (CASES_ROOT / cid).resolve()
    if not case_dir.is_dir():
        raise FileNotFoundError(f"Case directory not found: {case_dir}")

    spec_p = Path(args.spec) if args.spec else (case_dir / "outputs" / "roadmap_spec.json")
    ir = load_roadmap_spec(spec_p) if spec_p.is_file() else None
    if ir is None:
        pe_p = case_dir / "outputs" / "paper_extraction.json"
        if not pe_p.is_file():
            raise FileNotFoundError(f"paper_extraction.json not found: {pe_p}")
        pe = json.loads(pe_p.read_text(encoding="utf-8", errors="replace"))
        ir = build_ir_from_paper_extraction(pe, cid)

    out_dir = Path(args.out_root).resolve() / cid
    manifest = render_roadmap(ir, out_dir)
    print(json.dumps(manifest, ensure_ascii=False))
    return 0 if manifest.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
