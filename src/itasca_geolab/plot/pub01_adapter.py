"""Extract/plot-driven PUB-01 dual-row failure matrix adapter (Displacement top + Microcracks bottom)."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence


def _collect_pub01_cells(
    cdir: Path,
    pdir: Path,
    conds: Sequence[tuple[str, Path, Mapping[str, Any]]],
    spec: Mapping[str, Any],
    auto_crop_legend: bool,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    from .plot_archetype_adapters import prefer_frameless_or_crop_panel

    crop_dir = pdir / "_cropped"
    top_c = list(spec.get("top_cells") or [])
    bot_c = list(spec.get("bottom_cells") or [])
    if top_c and bot_c and len(top_c) == len(bot_c):
        return (
            [{**c, "path": prefer_frameless_or_crop_panel(c["path"], auto_crop_legend=auto_crop_legend, crop_dir=crop_dir)} for c in top_c],
            [{**c, "path": prefer_frameless_or_crop_panel(c["path"], auto_crop_legend=auto_crop_legend, crop_dir=crop_dir)} for c in bot_c],
        )

    if not pdir.is_dir():
        return [], []
    exclude_prefixes = ("flow-", "par-", "std-", "pub-", "tpl-", "mon-", "wave-", "roadmap", "theory_")
    gui_dir = pdir / "gui_cells"
    cand_pngs: list[Path] = []
    if gui_dir.is_dir():
        cand_pngs.extend(sorted(gui_dir.glob("*.png")))
    cand_pngs.extend(sorted(pdir.glob("*.png")))
    pngs = [
        p for p in cand_pngs
        if not p.stem.lower().startswith(exclude_prefixes) and not p.stem.lower().endswith("_grid")
    ]
    disp_pool = [p for p in pngs if any(k in p.stem.lower() for k in ("disp", "u_mag", "displacement", "stress", "sigma"))]
    crack_pool = [p for p in pngs if any(k in p.stem.lower() for k in ("crack", "failure", "damage"))]
    if not disp_pool or not crack_pool:
        return [], []

    paired_top: list[dict[str, str]] = []
    paired_bot: list[dict[str, str]] = []
    for cid, _, meta in conds:
        cid_low = cid.lower()
        d_hit = next((p for p in disp_pool if cid_low in p.stem.lower()), None)
        c_hit = next((p for p in crack_pool if cid_low in p.stem.lower()), None)
        if d_hit and c_hit:
            from .extract_compat import load_condition_metrics
            cm = load_condition_metrics(cdir / "outputs" / "extract" / cid, cid, meta)
            w_v, pk_v, sr = cm.get("omega_pct"), cm.get("peak_stress_mpa"), meta.get("sr_pct")
            lbl = f"{cid} (w={float(w_v):.2f}%)" if w_v is not None else (f"{cid} (Sr={float(sr):.0f}%)" if sr is not None else cid)
            if pk_v is not None and float(pk_v) > 0:
                lbl += f"\n{float(pk_v):.3f} MPa"
            paired_top.append({"path": prefer_frameless_or_crop_panel(d_hit, auto_crop_legend=auto_crop_legend, crop_dir=crop_dir), "label": lbl})
            paired_bot.append({"path": prefer_frameless_or_crop_panel(c_hit, auto_crop_legend=auto_crop_legend, crop_dir=crop_dir), "label": lbl})

    if len(paired_top) >= 2:
        return paired_top[:6], paired_bot[:6]
    n = min(len(disp_pool), len(crack_pool), 6)
    if n >= 2:
        return (
            [{"path": prefer_frameless_or_crop_panel(p, auto_crop_legend=auto_crop_legend, crop_dir=crop_dir), "label": p.stem} for p in disp_pool[:n]],
            [{"path": prefer_frameless_or_crop_panel(p, auto_crop_legend=auto_crop_legend, crop_dir=crop_dir), "label": p.stem} for p in crack_pool[:n]],
        )
    return [], []


def render_pub01_from_extract(
    case_dir: Path,
    out_png: Path,
    *,
    conds: Sequence[tuple[str, Path, Mapping[str, Any]]],
    plots_dir: Path | None = None,
    title: str = "",
    p_spec: Mapping[str, Any] | None = None,
    paper_fig_id: str | None = None,
    observable: str | None = None,
) -> Path | None:
    """Render PUB-01 2xN displacement+microcrack matrix from p_spec or case_dir/plots + extract conds."""
    from .paper_archetypes import render_pub01_dualrow_failure_matrix

    spec = dict(p_spec or {})
    pdir = Path(plots_dir) if plots_dir is not None else (Path(case_dir) / "outputs" / "plots")
    auto_crop = bool(spec.get("auto_crop_legend", True))
    top_c, bot_c = _collect_pub01_cells(Path(case_dir), pdir, conds, spec, auto_crop)
    if not top_c or len(top_c) != len(bot_c):
        return None
    eff_title = title or " · ".join(x for x in (paper_fig_id, observable) if x) or f"{Path(case_dir).name}: PUB-01 Dual-Row Failure Evolution"
    render_pub01_dualrow_failure_matrix(
        top_cells=top_c,
        bottom_cells=bot_c,
        out_png=out_png,
        title=eff_title,
        row_labels=tuple(spec.get("row_labels") or ("位移云图\n|u| (P98)", "裂纹演化\n(红张/蓝剪)")),
        col_titles=[c.get("label", "") for c in top_c],
        trim_whitespace=True,
    )
    return out_png if out_png.is_file() and out_png.stat().st_size > 0 else None
