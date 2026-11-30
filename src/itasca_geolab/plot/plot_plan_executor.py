"""Execution bridge for plot_plan.v1: normalizes figure specs, resolves/renders PNGs, and writes receipts."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable, Mapping

from ..core.io_guards import atomic_write_json
from .extract_compat import file_sha256, load_prior_verified_shas
from .par01_adapter import assert_no_duplicate_sha256_outputs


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
    for k in ("figure_id", "fig_id", "paper_fig_id", "template_id"):
        v = str(fig.get(k) or "").strip()
        if v and v not in cand_tokens:
            cand_tokens.append(v)
        if k == "paper_fig_id" and v:
            compact = re.sub(r"[^a-z0-9]+", "", v.lower())
            if compact and compact not in cand_tokens:
                cand_tokens.append(compact)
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


def _discover_progressive_panel_paths(fig: Mapping[str, Any], png_files: list[Path]) -> list[Path]:
    """Auto-collect >=2 condition PNGs when a figure represents a progressive/matrix panel."""
    layer = str(fig.get("layer") or "")
    tid = str(fig.get("template_id") or "").upper()
    obs = f"{fig.get('observable') or ''} {fig.get('rule_id') or ''} {fig.get('title') or ''}".lower()
    is_matrix = (
        layer == "L2_template_suite"
        or tid in {"PUB-01", "TPL-01", "TPL-02", "MON-01-3D"}
        or any(tok in obs for tok in ("progressive", "gradient", "matrix", "evolution", "对比", "渐进", "演进"))
    )
    if not is_matrix:
        return []
    exclude_prefixes = ("flow-", "par-", "std-", "roadmap", "theory_")
    pool = [p for p in png_files if not p.stem.lower().startswith(exclude_prefixes) and not p.stem.lower().endswith("_grid")]
    if any(k in obs or tid in {"PUB-01", "MON-01-3D"} for k in ("crack", "failure", "pfc", "裂纹", "破坏")):
        hits = [p for p in pool if any(w in p.stem.lower() for w in ("crack", "failure", "pfc"))]
        if len(hits) >= 2:
            return hits[:8]
    if any(k in obs or tid in {"TPL-01", "TPL-02"} for k in ("flac", "sigma", "stress", "cutaway", "sr", "剖", "应力")):
        hits = [p for p in pool if any(w in p.stem.lower() for w in ("flac", "sigma", "cutaway", "phase1"))]
        if len(hits) >= 2:
            return hits[:8]
    return []


def _load_truetype_font(size: int, *, bold: bool = False) -> Any:
    """Resolve publication-grade TrueType font (Times New Roman / DejaVu Serif / Arial) for PIL text."""
    from PIL import ImageFont

    win_fonts = (
        ("C:/Windows/Fonts/timesbd.ttf", "C:/Windows/Fonts/arialbd.ttf")
        if bold
        else ("C:/Windows/Fonts/times.ttf", "C:/Windows/Fonts/arial.ttf")
    )
    unix_fonts = (
        ("/System/Library/Fonts/Supplemental/Times New Roman Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf")
        if bold
        else ("/System/Library/Fonts/Supplemental/Times New Roman.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf")
    )
    for fp in (*win_fonts, *unix_fonts):
        if Path(fp).is_file():
            try:
                return ImageFont.truetype(fp, size=size)
            except OSError:
                pass
    try:
        from matplotlib import font_manager

        prop = font_manager.FontProperties(family=["Times New Roman", "DejaVu Serif", "serif"], weight="bold" if bold else "normal")
        found = font_manager.findfont(prop, fallback_to_default=True)
        if found and Path(found).is_file():
            return ImageFont.truetype(found, size=size)
    except Exception:
        pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _stitch_panel_grid(
    panel_paths: list[str],
    out_png: Path,
    *,
    nrows: int = 1,
    ncols: int = 2,
    suptitle: str = "",
    panel_titles: list[str] | None = None,
    dpi: int = 200,
) -> Path:
    """Stitch multi-condition PNG panels into a clean publication grid using PIL TrueType fonts + _crop_nonwhite."""
    from PIL import Image, ImageDraw
    from .panel_grid import _crop_nonwhite

    imgs = [_crop_nonwhite(Image.open(p), pad=8) for p in panel_paths if Path(p).is_file()]
    if not imgs:
        raise FileNotFoundError("No valid panel_paths found for panel_grid stitch")
    cw = max(im.width for im in imgs)
    ch = max(im.height for im in imgs)
    title_sz = max(20, min(36, int(cw * 0.045)))
    cap_sz = max(16, min(26, int(cw * 0.034)))
    title_font = _load_truetype_font(title_sz, bold=True)
    cap_font = _load_truetype_font(cap_sz, bold=False)
    hdr_h = (title_sz + 26) if suptitle else 14
    cap_h = (cap_sz + 18) if panel_titles else 10
    pad = 16
    W = ncols * cw + (ncols + 1) * pad
    H = hdr_h + nrows * (ch + cap_h) + (nrows + 1) * pad
    canvas = Image.new("RGB", (W, H), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)
    if suptitle:
        tb = draw.textbbox((0, 0), suptitle, font=title_font)
        tw = tb[2] - tb[0]
        draw.text((max(pad, (W - tw) // 2), 12), suptitle, fill=(15, 23, 42), font=title_font)
    for idx, im in enumerate(imgs[: nrows * ncols]):
        r, c = divmod(idx, ncols)
        cell_x = pad + c * (cw + pad)
        x = cell_x + (cw - im.width) // 2
        y = hdr_h + pad + r * (ch + cap_h + pad)
        canvas.paste(im, (x, y))
        if panel_titles and idx < len(panel_titles):
            lbl = str(panel_titles[idx])
            lb = draw.textbbox((0, 0), lbl, font=cap_font)
            lw = lb[2] - lb[0]
            draw.text((max(cell_x, cell_x + (cw - lw) // 2), y + ch + 6), lbl, fill=(30, 41, 59), font=cap_font)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_png, dpi=(dpi, dpi))
    return out_png


def _render_via_paper_archetypes(
    tid: str,
    panel_paths: list[str],
    out_png: Path,
    *,
    nrows: int = 1,
    ncols: int = 2,
    suptitle: str = "",
    panel_titles: list[str] | None = None,
    p_spec: Mapping[str, Any] | None = None,
) -> tuple[Path, str]:
    """Dispatch TPL-01/TPL-02/PUB-01 to paper_archetypes.py; fall back to TrueType _stitch_panel_grid."""
    from . import paper_archetypes as pa

    t_up = (tid or "").strip().upper()
    valid_paths = [str(p) for p in panel_paths if Path(p).is_file()]
    labels = [
        str(panel_titles[i]) if (panel_titles and i < len(panel_titles)) else Path(p).stem
        for i, p in enumerate(valid_paths)
    ]
    cells = [{"path": p, "label": lbl} for p, lbl in zip(valid_paths, labels)]
    spec = p_spec or {}
    if t_up == "PUB-01":
        from .plot_archetype_adapters import prefer_frameless_or_crop_panel

        auto_crop = bool(spec.get("auto_crop_legend", True))
        crop_dir = out_png.parent / "_cropped"
        top_c = list(spec.get("top_cells") or [])
        bot_c = list(spec.get("bottom_cells") or [])
        if not top_c and not bot_c and len(cells) >= 4 and len(cells) % 2 == 0:
            half = len(cells) // 2
            top_c, bot_c = cells[:half], cells[half:]
        if top_c and bot_c and len(top_c) == len(bot_c):
            top_c = [{**c, "path": prefer_frameless_or_crop_panel(c["path"], auto_crop_legend=auto_crop, crop_dir=crop_dir)} for c in top_c]
            bot_c = [{**c, "path": prefer_frameless_or_crop_panel(c["path"], auto_crop_legend=auto_crop, crop_dir=crop_dir)} for c in bot_c]
            pa.render_pub01_dualrow_failure_matrix(
                top_cells=top_c,
                bottom_cells=bot_c,
                out_png=out_png,
                title=suptitle,
                row_labels=tuple(spec.get("row_labels") or ("Displacement", "Microcracks")),
                trim_whitespace=True,
            )
            return out_png, "paper_archetypes"
    if t_up == "TPL-01" and cells:
        pa.render_tpl01_time_series_grid(
            cells=cells,
            out_png=out_png,
            nrows=max(1, nrows),
            ncols=max(1, ncols),
            title=suptitle,
            shared_cbar=spec.get("shared_cbar"),
            cell_cbar=spec.get("cell_cbar"),
            trim_whitespace=True,
        )
        return out_png, "paper_archetypes"
    if t_up == "TPL-02" and cells:
        pa.render_tpl02_param_row_1xN(
            cells=cells,
            out_png=out_png,
            title=suptitle,
            cell_cbar=spec.get("cell_cbar"),
            trim_whitespace=True,
        )
        return out_png, "paper_archetypes"
    _stitch_panel_grid(
        panel_paths=valid_paths,
        out_png=out_png,
        nrows=nrows,
        ncols=ncols,
        suptitle=suptitle,
        panel_titles=labels if panel_titles else None,
        dpi=int(spec.get("dpi", 200)),
    )
    return out_png, "panel_grid"


def execute_plot_plan(
    case_dir: str | Path,
    *,
    plot_plan: Mapping[str, Any] | None = None,
    plots_dir: str | Path | None = None,
    dry_run: bool = False,
    write_receipt: bool = True,
    renderers: Mapping[str, Callable[[dict[str, Any], Path], str | Path | None]] | None = None,
    panel_specs: Mapping[str, Mapping[str, Any]] | None = None,
    extract_dir: str | Path | None = None,
    auto_crop_legend: bool = True,
    allow_unproven_existing: bool = False,
    force_overwrite: bool = False,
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
    rendered_cnt = existing_cnt = missing_cnt = gui_cnt = planned_cnt = adapter_rendered_cnt = unverified_existing_cnt = 0
    prior_shas = load_prior_verified_shas(cdir / 'outputs' / 'plot_execution_receipt.json')
    renderer_map = dict(renderers or {})
    panel_map = dict(panel_specs or {})

    for raw_fig in list(plan.get("figures") or []):
        if not isinstance(raw_fig, dict):
            continue
        fig = normalize_figure_item(dict(raw_fig))
        fid = fig.get("figure_id") or ""
        tid = str(fig.get("template_id") or "")
        slot = fig.get("slot") or "C"
        engine = fig.get("engine") or "matplotlib"

        p_spec = panel_map.get(fid) or panel_map.get(str(fig.get("paper_fig_id") or "")) or panel_map.get(tid)
        if p_spec is not None and not dry_run:
            pdir.mkdir(parents=True, exist_ok=True)
            out_name = str(p_spec.get("output_name") or f"{fid or tid or 'panel'}.png")
            out_p = Path(out_name) if Path(out_name).is_absolute() else (pdir / out_name)
            _, used_eng = _render_via_paper_archetypes(
                str(p_spec.get("archetype") or tid),
                list(p_spec.get("panel_paths") or []),
                out_p,
                nrows=int(p_spec.get("nrows", 1)),
                ncols=int(p_spec.get("ncols", max(1, len(p_spec.get("panel_paths") or [])))),
                suptitle=str(p_spec.get("suptitle") or fig.get("title") or fid),
                panel_titles=list(p_spec.get("panel_titles") or []) or None,
                p_spec={"auto_crop_legend": auto_crop_legend, **dict(p_spec)},
            )
            if out_p.is_file() and out_p.stat().st_size > 0:
                rendered_cnt += 1
                receipts.append({
                    "figure_id": fid,
                    "paper_fig_id": fig.get("paper_fig_id"),
                    "layer": fig.get("layer"),
                    "template_id": tid,
                    "slot": slot,
                    "engine": used_eng,
                    "status": "rendered",
                    "png_path": str(out_p),
                    "size_bytes": out_p.stat().st_size,
                    "sha256": file_sha256(out_p),
                })
                continue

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
                    "paper_fig_id": fig.get("paper_fig_id"),
                    "layer": fig.get("layer"),
                    "template_id": tid,
                    "slot": slot,
                    "engine": engine,
                    "status": "rendered",
                    "png_path": str(out_p),
                    "size_bytes": out_p.stat().st_size,
                    "sha256": file_sha256(out_p),
                })
                continue

        if not dry_run:
            from .plot_archetype_adapters import EXTRACT_DRIVEN_TEMPLATES, render_archetype_from_extract
            from .receipt_guard import should_preserve_verified_png
            _keep = should_preserve_verified_png(fig, pdir=pdir, png_files=png_files, prior_shas=prior_shas, match_fn=_match_existing_png, force_overwrite=force_overwrite)
            if _keep is None and tid.upper() in EXTRACT_DRIVEN_TEMPLATES:
                pdir.mkdir(parents=True, exist_ok=True)
                out_p = pdir / f"{fid or tid.lower()}.png"
                ad_res = render_archetype_from_extract(
                    tid, cdir, out_p, title=str(fig.get("title") or fig.get("paper_fig_id") or fid), extract_dir=extract_dir
                )
                if ad_res is not None and out_p.is_file() and out_p.stat().st_size > 0:
                    rendered_cnt += 1
                    adapter_rendered_cnt += 1
                    receipts.append({
                        "figure_id": fid, "paper_fig_id": fig.get("paper_fig_id"), "layer": fig.get("layer"),
                        "template_id": tid, "slot": slot, "engine": ad_res[1], "status": "rendered",
                        "png_path": str(out_p), "size_bytes": out_p.stat().st_size, "sha256": file_sha256(out_p), "adapter": "extract_auto",
                    })
                    continue
        matched = _match_existing_png(fig, png_files)
        if matched is None and not dry_run:
            auto_panels = _discover_progressive_panel_paths(fig, png_files)
            if len(auto_panels) >= 2:
                import math as _math
                pdir.mkdir(parents=True, exist_ok=True)
                out_p = pdir / f"{fid or tid or 'matrix'}_grid.png"
                ncols = min(4, max(2, len(auto_panels)))
                nrows = int(_math.ceil(len(auto_panels) / ncols))
                _, used_eng = _render_via_paper_archetypes(
                    tid,
                    [str(x) for x in auto_panels],
                    out_p,
                    nrows=nrows,
                    ncols=ncols,
                    suptitle=str(fig.get("paper_fig_id") or fig.get("title") or fid),
                    panel_titles=[x.stem for x in auto_panels],
                )
                if out_p.is_file() and out_p.stat().st_size > 0:
                    rendered_cnt += 1
                    receipts.append({
                        "figure_id": fid,
                        "paper_fig_id": fig.get("paper_fig_id"),
                        "layer": fig.get("layer"),
                        "template_id": tid,
                        "slot": slot,
                        "engine": used_eng,
                        "status": "rendered",
                        "png_path": str(out_p),
                        "size_bytes": out_p.stat().st_size,
                        "sha256": file_sha256(out_p),
                        "auto_stitched_count": len(auto_panels),
                    })
                    continue
        if matched is not None and matched.stat().st_size > 0:
            existing_cnt += 1
            m_sha = file_sha256(matched)
            is_proven = (m_sha in prior_shas) or (engine == "itasca_gui" and tid.upper() not in {"FLOW-01", "STD-01", "PAR-01", "WAVE-M1", "TPL-05", "TPL-06", "MON-01", "MON-01-3D", "MON-04"})
            if not is_proven:
                unverified_existing_cnt += 1
            receipts.append({
                "figure_id": fid, "paper_fig_id": fig.get("paper_fig_id"), "layer": fig.get("layer"),
                "template_id": tid, "slot": slot, "engine": engine, "status": "existing",
                "png_path": str(matched), "size_bytes": matched.stat().st_size, "sha256": m_sha,
                "provenance": "verified_gui_or_prior_receipt" if is_proven else "unverified_existing",
            })
        elif engine == "itasca_gui":
            gui_cnt += 1
            receipts.append({
                "figure_id": fid,
                "paper_fig_id": fig.get("paper_fig_id"),
                "layer": fig.get("layer"),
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
                "paper_fig_id": fig.get("paper_fig_id"),
                "layer": fig.get("layer"),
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
                "paper_fig_id": fig.get("paper_fig_id"),
                "layer": fig.get("layer"),
                "template_id": tid,
                "slot": slot,
                "engine": engine,
                "status": "missing_data",
                "png_path": None,
                "reason": f"No matching PNG in {pdir} and no custom renderer registered for {tid or fid}.",
            })

    l1_recs = [r for r in receipts if r.get("layer") == "L1_paper_1to1"]
    l1_delivered = [r for r in l1_recs if r.get("status") in ("rendered", "existing")]
    l1_missing = [str(r.get("paper_fig_id") or r.get("figure_id") or r.get("template_id")) for r in l1_recs if r.get("status") not in ("rendered", "existing")]
    l1_cov = round(100.0 * len(l1_delivered) / len(l1_recs), 1) if l1_recs else 100.0
    delivered_paths = [
        str(r["png_path"])
        for r in receipts
        if r.get("status") in ("rendered", "existing") and r.get("png_path")
    ]
    sha_chk = (
        {"ok": True, "duplicates": {}, "checked": 0}
        if dry_run
        else assert_no_duplicate_sha256_outputs(delivered_paths, raise_on_duplicate=False)
    )
    blocking_reasons: list[str] = []
    if not dry_run and write_receipt and not allow_unproven_existing:
        if unverified_existing_cnt > 0:
            blocking_reasons.append(f"EXISTING_PNG_BYPASS_DETECTED:count={unverified_existing_cnt}")
        ext_root = Path(extract_dir) if extract_dir else (cdir / "outputs" / "extract")
        has_curve_ext = ext_root.is_dir() and any(any(ext_root.rglob(fn)) for fn in ("stress_strain_table.csv", "load_energy.csv"))
        for r in receipts:
            if str(r.get("template_id") or "").upper() in ("FLOW-01", "STD-01", "PAR-01"):
                ok_core = (r.get("status") == "rendered") or (r.get("status") == "existing" and r.get("provenance") == "verified_gui_or_prior_receipt")
                if not ok_core and (has_curve_ext or r.get("status") == "existing"):
                    blocking_reasons.append(f"CORE_MANDATORY_UNRENDERED:{r.get('template_id')}")
    result: dict[str, Any] = {
        "ok": bool(sha_chk["ok"]) and (len(blocking_reasons) == 0),
        "blocking_reasons": blocking_reasons,
        "unverified_existing_count": unverified_existing_cnt,
        "duplicate_sha256_check": sha_chk,
        "l1_planned_count": len(l1_recs),
        "l1_delivered_count": len(l1_delivered),
        "l1_missing_paper_figs": l1_missing,
        "l1_1to1_coverage_pct": l1_cov,
        "schema_version": "plot_execution_receipt.v1",
        "case_id": str(plan.get("case_id") or cdir.name),
        "case_dir": str(cdir),
        "plot_plan_path": str(plan_path) if plan_path.is_file() else None,
        "plots_dir": str(pdir),
        "dry_run": bool(dry_run),
        "total_planned": len(receipts),
        "rendered_count": rendered_cnt,
        "adapter_rendered_count": adapter_rendered_cnt,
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
