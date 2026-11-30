"""Read-only plot receipt integrity verification and verified-PNG overwrite protection."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Mapping

from .extract_compat import file_sha256
from .par01_adapter import assert_no_duplicate_sha256_outputs


def load_verified_receipt_index(receipt_path: Path) -> dict[str, dict[str, str]]:
    """Index plot_execution_receipt.json entries by figure_id -> {sha256, png_path, status}."""
    if not receipt_path.is_file():
        return {}
    try:
        doc = json.loads(receipt_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    out: dict[str, dict[str, str]] = {}
    for rec in doc.get("receipts") or []:
        if not isinstance(rec, dict):
            continue
        fid = str(rec.get("figure_id") or "").strip()
        sha = str(rec.get("sha256") or "").strip().lower()
        pstr = str(rec.get("png_path") or "").strip()
        st = str(rec.get("status") or "").strip()
        if fid and sha:
            out[fid] = {"sha256": sha, "png_path": pstr, "status": st}
    return out


def should_preserve_verified_png(
    fig: Mapping[str, Any],
    *,
    pdir: Path,
    png_files: list[Path],
    prior_shas: set[str],
    match_fn: Callable[[Mapping[str, Any], list[Path]], Path | None],
    force_overwrite: bool = False,
) -> Path | None:
    """Return existing verified PNG path if extract_auto must NOT overwrite it."""
    if force_overwrite:
        return None
    fid = str(fig.get("figure_id") or "").strip()
    cand = (pdir / f"{fid}.png") if fid else None
    if cand is None or not (cand.is_file() and cand.stat().st_size > 0):
        cand = match_fn(fig, png_files)
    if cand is None or not (cand.is_file() and cand.stat().st_size > 0):
        return None
    if prior_shas and file_sha256(cand) in prior_shas:
        return cand
    if str(fig.get("engine") or "").strip() == "itasca_gui":
        return cand
    return None


def verify_plot_plan_receipt_readonly(case_dir: str | Path) -> dict[str, Any]:
    """Strictly read-only reconciliation of plot_plan.json + plot_execution_receipt.json vs disk PNGs."""
    from .plot_plan_executor import _match_existing_png, normalize_figure_item

    cdir = Path(case_dir)
    plan_p = cdir / "outputs" / "plot_plan.json"
    if not plan_p.is_file():
        return {
            "has_plan": False, "planned": 0, "matched": 0, "missing": [],
            "l1_planned_count": 0, "l1_delivered_count": 0, "l1_missing_paper_figs": [],
            "l1_1to1_coverage_pct": 100.0, "sha_mismatches": [], "warnings": [],
        }

    plan = json.loads(plan_p.read_text(encoding="utf-8"))
    pdir = cdir / "outputs" / "plots"
    png_files: list[Path] = []
    for sdir in (pdir, cdir / "outputs" / "postprocess", cdir / "outputs" / "theory" / "plots"):
        if sdir.is_dir():
            png_files.extend(sorted(p for p in sdir.glob("*.png") if p.is_file()))

    rec_idx = load_verified_receipt_index(cdir / "outputs" / "plot_execution_receipt.json")
    missing: list[str] = []
    l1_missing: list[str] = []
    sha_mismatches: list[str] = []
    warnings: list[str] = []
    delivered_paths: list[str] = []
    planned = matched = l1_planned = l1_delivered = 0

    for raw_fig in list(plan.get("figures") or []):
        if not isinstance(raw_fig, dict):
            continue
        fig = normalize_figure_item(dict(raw_fig))
        planned += 1
        fid = str(fig.get("figure_id") or "")
        tid = str(fig.get("template_id") or "")
        is_l1 = fig.get("layer") == "L1_paper_1to1"
        if is_l1:
            l1_planned += 1
        label = f"{fid}({tid})" if tid else fid
        rec_info = rec_idx.get(fid)
        cand: Path | None = None
        if rec_info and rec_info.get("png_path"):
            rp = Path(rec_info["png_path"])
            if rp.is_file() and rp.stat().st_size > 0:
                cand = rp
        if cand is None:
            cand = _match_existing_png(fig, png_files)
        if cand is not None and cand.is_file() and cand.stat().st_size > 0:
            matched += 1
            if is_l1:
                l1_delivered += 1
            delivered_paths.append(str(cand))
            if rec_info and rec_info.get("sha256"):
                actual_sha = file_sha256(cand).lower()
                if actual_sha != rec_info["sha256"]:
                    msg = f"PLOT_RECEIPT_SHA_MISMATCH:{fid}:expected={rec_info['sha256'][:12]}:actual={actual_sha[:12]}"
                    sha_mismatches.append(msg)
                    warnings.append(msg)
        else:
            missing.append(label)
            warnings.append(f"plot_plan_missing_figure:{label}: status=missing")
            if is_l1:
                l1_missing.append(str(fig.get("paper_fig_id") or fid or tid))

    sha_chk = assert_no_duplicate_sha256_outputs(delivered_paths, raise_on_duplicate=False)
    if not sha_chk.get("ok", True):
        warnings.append(f"PLOT_DUPLICATE_SHA256:{len(sha_chk.get('duplicates') or {})}")
    l1_cov = round(100.0 * l1_delivered / l1_planned, 1) if l1_planned else 100.0
    return {
        "has_plan": True, "planned": planned, "matched": matched, "missing": missing,
        "l1_planned_count": l1_planned, "l1_delivered_count": l1_delivered,
        "l1_missing_paper_figs": l1_missing, "l1_1to1_coverage_pct": l1_cov,
        "sha_mismatches": sha_mismatches, "duplicate_sha256_check": sha_chk, "warnings": warnings,
    }
