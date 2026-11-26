"""Execution bridge for plot_plan.v1: normalizes figure specs, resolves/renders PNGs, and writes receipts."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable, Mapping

from ..core.io_guards import atomic_write_json


def infer_figure_engine(slot_kind: str) -> str:
    """Infer rendering engine from plot slot kind (Slot A/B -> native Itasca GUI, Slot C/D -> matplotlib)."""
    return "itasca_gui" if str(slot_kind or "").strip().upper() in ("A", "B") else "matplotlib"


def normalize_figure_item(item: dict[str, Any]) -> dict[str, Any]:
    """Attach canonical figure_id / slot / engine compatibility keys without breaking fig_id / slot_kind."""
    fig_id = str(item.get("figure_id") or item.get("fig_id") or "").strip()
    slot = str(item.get("slot") or item.get("slot_kind") or "C").strip()
    engine = str(item.get("engine") or infer_figure_engine(slot)).strip()
    if fig_id:
        item["fig_id"] = fig_id
        item["figure_id"] = fig_id
    item["slot_kind"] = slot
    item["slot"] = slot
    item["engine"] = engine
    return item


def _match_existing_png(fig: Mapping[str, Any], png_files: list[Path]) -> Path | None:
    """Match a planned figure to an existing PNG on disk using token-boundary stem matching."""
    cand_tokens: list[str] = []
    for k in ("figure_id", "fig_id", "template_id"):
        v = str(fig.get(k) or "").strip()
        if v and v not in cand_tokens:
            cand_tokens.append(v)
    for tok in cand_tokens:
        t_low = tok.lower()
        pat = re.compile(rf"(?:^|[_\-\s.]){re.escape(t_low)}(?:$|[_\-\s.])")
        for p in png_files:
            stem = p.stem.lower()
            if stem == t_low or stem.startswith(t_low + "_") or stem.startswith(t_low + "-"):
                return p
        for p in png_files:
            if pat.search(p.stem.lower()):
                return p
    return None


def execute_plot_plan(
    case_dir: str | Path,
    *,
    plot_plan: Mapping[str, Any] | None = None,
    plots_dir: str | Path | None = None,
    dry_run: bool = False,
    write_receipt: bool = True,
    renderers: Mapping[str, Callable[[dict[str, Any], Path], str | Path | None]] | None = None,
) -> dict[str, Any]:
    """Read outputs/plot_plan.json (or explicit dict), execute/reconcile planned plots, and return receipts."""
    cdir = Path(case_dir)
    plan_path = cdir / "outputs" / "plot_plan.json"
    if plot_plan is not None:
        plan = dict(plot_plan)
    elif plan_path.is_file():
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
    else:
        raise FileNotFoundError(f"Missing plot_plan.json at {plan_path}")

    pdir = Path(plots_dir) if plots_dir is not None else (cdir / "outputs" / "plots")
    png_files: list[Path] = []
    for search_dir in (pdir, cdir / "outputs" / "postprocess", cdir / "outputs" / "theory" / "plots"):
        if search_dir.is_dir():
            png_files.extend(sorted(p for p in search_dir.glob("*.png") if p.is_file()))

    receipts: list[dict[str, Any]] = []
    rendered_cnt = existing_cnt = missing_cnt = gui_cnt = planned_cnt = 0
    renderer_map = dict(renderers or {})

    for raw_fig in list(plan.get("figures") or []):
        if not isinstance(raw_fig, dict):
            continue
        fig = normalize_figure_item(dict(raw_fig))
        fid = fig.get("figure_id") or ""
        tid = str(fig.get("template_id") or "")
        slot = fig.get("slot") or "C"
        engine = fig.get("engine") or "matplotlib"

        fn = renderer_map.get(fid) or renderer_map.get(tid)
        if fn is not None and not dry_run:
            pdir.mkdir(parents=True, exist_ok=True)
            out_res = fn(fig, pdir)
            out_p = Path(out_res) if out_res else None
            ok_file = bool(out_p and out_p.is_file() and out_p.stat().st_size > 0)
            if ok_file and out_p is not None:
                rendered_cnt += 1
                receipts.append({
                    "figure_id": fid,
                    "template_id": tid,
                    "slot": slot,
                    "engine": engine,
                    "status": "rendered",
                    "png_path": str(out_p),
                    "size_bytes": out_p.stat().st_size,
                })
                continue

        matched = _match_existing_png(fig, png_files)
        if matched is not None and matched.stat().st_size > 0:
            existing_cnt += 1
            receipts.append({
                "figure_id": fid,
                "template_id": tid,
                "slot": slot,
                "engine": engine,
                "status": "existing",
                "png_path": str(matched),
                "size_bytes": matched.stat().st_size,
            })
        elif engine == "itasca_gui":
            gui_cnt += 1
            receipts.append({
                "figure_id": fid,
                "template_id": tid,
                "slot": slot,
                "engine": engine,
                "status": "requires_gui_sidecar",
                "png_path": None,
                "reason": "Native 3D Slot A/B figure must be rendered via GUI sidecar driver.",
            })
        elif dry_run:
            planned_cnt += 1
            receipts.append({
                "figure_id": fid,
                "template_id": tid,
                "slot": slot,
                "engine": engine,
                "status": "planned",
                "png_path": None,
            })
        else:
            missing_cnt += 1
            receipts.append({
                "figure_id": fid,
                "template_id": tid,
                "slot": slot,
                "engine": engine,
                "status": "missing_data",
                "png_path": None,
                "reason": f"No matching PNG in {pdir} and no custom renderer registered for {tid or fid}.",
            })

    result: dict[str, Any] = {
        "ok": True,
        "schema_version": "plot_execution_receipt.v1",
        "case_id": str(plan.get("case_id") or cdir.name),
        "case_dir": str(cdir),
        "plot_plan_path": str(plan_path) if plan_path.is_file() else None,
        "plots_dir": str(pdir),
        "dry_run": bool(dry_run),
        "total_planned": len(receipts),
        "rendered_count": rendered_cnt,
        "existing_count": existing_cnt,
        "missing_count": missing_cnt,
        "requires_gui_count": gui_cnt,
        "planned_count": planned_cnt,
        "receipts": receipts,
    }
    if write_receipt and not dry_run:
        rec_path = cdir / "outputs" / "plot_execution_receipt.json"
        atomic_write_json(rec_path, result, idempotent=True, guard_live=False)
        result["receipt_path"] = str(rec_path)
    return result
