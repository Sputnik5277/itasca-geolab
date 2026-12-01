"""M1 automated OCR Markdown -> paper_extraction.json extractor with provenance & discrepancy flags (<=195L)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

_FIG_RE = re.compile(r"(?:Fig(?:ure)?\.?\s*|图\s*)(\d+)", re.I)
_DIM_RE = re.compile(r"(?:Φ|Ø|diameter|直径)[^\d]{0,8}(\d+(?:\.\d+)?)\s*(?:mm|×|x)\s*(?:[×x]\s*(\d+(?:\.\d+)?)\s*mm)?", re.I)
_MPA_RE = re.compile(r"(\d+(?:\.\d+)?)\s*MPa", re.I)
_PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_NON_REPRO_FIG_RE = re.compile(r"\b(?:CT|SEM|XRD|EDS|NMR|MIP)\b|扫描电镜|电镜|显微|试验装置|试件照片|prepared\b.{0,24}\bspecimens|diagram of testing", re.I)


def extract_paper_from_ocr(
    *,
    case_id: str,
    ocr_md_path: Path,
    crops_dir: Path | None = None,
    out_json_path: Path | None = None,
) -> dict[str, Any]:
    if not ocr_md_path.is_file():
        return {"ok": False, "case_id": case_id, "error": f"OCR markdown not found: {ocr_md_path}"}
    lines = ocr_md_path.read_text(encoding="utf-8", errors="replace").splitlines()
    title = ""
    provenance: list[dict[str, Any]] = []
    fig_nums: dict[int, dict[str, Any]] = {}
    geometry_mm: list[float] = []
    strength_mentions: list[dict[str, Any]] = []
    discrepancy_candidates: list[dict[str, Any]] = []
    cond_labels: list[str] = []

    for idx, raw in enumerate(lines, 1):
        s = raw.strip()
        if not s:
            continue
        if not title and (s.startswith("# ") or len(s) >= 12):
            title = s.lstrip("# ").strip()[:180]
            provenance.append({"field": "title", "file": ocr_md_path.name, "line": idx, "raw": s[:140]})
        dm = _DIM_RE.search(s)
        if dm and not geometry_mm:
            d1 = float(dm.group(1))
            geometry_mm.append(d1)
            if dm.group(2):
                geometry_mm.append(float(dm.group(2)))
            provenance.append({"field": "geometry_mm", "file": ocr_md_path.name, "line": idx, "raw": s[:140]})
        for fm in _FIG_RE.finditer(s):
            fn = int(fm.group(1))
            if fn not in fig_nums:
                is_non_repro = bool(_NON_REPRO_FIG_RE.search(s))
                fig_nums[fn] = {
                    "paper_fig_id": f"Fig.{fn}",
                    "template_id": (
                        "SKIP_EXPERIMENTAL"
                        if is_non_repro
                        else ("PAR-01" if any(k in s.lower() for k in ("water", "含水", "对比", "compare")) else "STD-01")
                    ),
                    "observable": s[:100],
                    "status": "non_reproducible_experimental" if is_non_repro else "reproducible",
                    "paper_fig_spec": {"schema": "paper_fig_spec.v1", "source_line": idx},
                    "provenance": {"file": ocr_md_path.name, "line": idx},
                }
        if _MPA_RE.search(s) and any(k in s.lower() for k in ("tensile", "抗拉", "ucs", "peak", "峰值", "强度")):
            vals = [float(x) for x in _MPA_RE.findall(s)]
            strength_mentions.append({"line": idx, "values_mpa": vals[:6], "raw": s[:140]})
            if any(v > 500.0 or v < 0.05 for v in vals):
                discrepancy_candidates.append({
                    "line": idx,
                    "reason": "extreme_mpa_value_possible_ocr_typo",
                    "values": vals[:6],
                    "raw": s[:140],
                })
        for cname, cpat in (("Dry", r"\bdry\b|干燥"), ("Natural", r"\bnatural\b|自然"), ("Saturated", r"\bsaturated\b|饱水|饱和")):
            if re.search(cpat, s, re.I) and cname not in cond_labels:
                cond_labels.append(cname)
                provenance.append({"field": f"condition:{cname}", "file": ocr_md_path.name, "line": idx, "raw": s[:120]})
        if "±" in s and _PCT_RE.search(s):
            pcts = [float(x) for x in _PCT_RE.findall(s)]
            if any(v > 100.0 for v in pcts):
                discrepancy_candidates.append({
                    "line": idx,
                    "reason": "percentage_over_100_possible_ocr_typo",
                    "values": pcts[:6],
                    "raw": s[:140],
                })

    crops = sorted(p.name for p in crops_dir.glob("*") if p.is_file()) if (crops_dir and crops_dir.is_dir()) else []
    payload: dict[str, Any] = {
        "schema_version": "paper_extraction.v1",
        "case_id": case_id,
        "title": title or case_id,
        "geometry_mm": geometry_mm,
        "condition_matrix": {"water_state": {"levels": cond_labels}} if cond_labels else {},
        "strength_mentions": strength_mentions[:12],
        "figure_triage_table": [fig_nums[k] for k in sorted(fig_nums)][:20],
        "paper_crops": crops[:30],
        "provenance": provenance,
        "discrepancy_candidates": discrepancy_candidates,
        "needs_verifier_ocr_review": True,
    }
    if out_json_path is not None:
        out_json_path.parent.mkdir(parents=True, exist_ok=True)
        out_json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "ok": True,
        "case_id": case_id,
        "figure_count": len(payload["figure_triage_table"]),
        "discrepancy_count": len(discrepancy_candidates),
        "needs_verifier_ocr_review": True,
        "out_json_path": str(out_json_path) if out_json_path else None,
        "paper_extraction": payload,
    }
