"""Zero-recompute extract/ -> publication archetype adapters & PFC legend auto-cropper."""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Mapping

import numpy as np
from PIL import Image


PFC_CLEAT_FRACTURE_COLOR_LABELS: str = (
    "label 'bedding' active on color 'goldenrod' label 'Default=bedding' active on color 'goldenrod' "
    "label 'bedding_plane' active on color 'goldenrod' label 'Default=bedding_plane' active on color 'goldenrod' "
    "label 'face_cleat' active on color 'forestgreen' label 'Default=face_cleat' active on color 'forestgreen' "
    "label 'butt_cleat' active on color 'purple' label 'Default=butt_cleat' active on color 'purple' "
)

from .extract_compat import has_valid_extract_data, load_stress_strain_compat  # noqa: E402
from .par01_adapter import assert_no_duplicate_sha256_outputs  # noqa: E402,F401

def resolve_ae_events_csv(case_dir: Path, sub: Path, cid: str) -> Path | None:
    """Resolve AE events CSV across extract/<cid>, outputs/postprocess/<cid>, and probe_ae_events.csv."""
    for cand in (
        sub / "ae_events.csv",
        Path(case_dir) / "outputs" / "postprocess" / cid / "ae_events.csv",
        sub / "probe_ae_events.csv",
    ):
        if cand.is_file() and cand.stat().st_size > 0:
            return cand
    return None


EXTRACT_DRIVEN_TEMPLATES: frozenset[str] = frozenset({
    "FLOW-01", "STD-01", "PAR-01", "WAVE-M1", "TPL-05", "TPL-06", "MON-01", "MON-01-3D", "MON-04", "PUB-01",
})


def crop_pfc_legend_whitespace(
    png_path: str | Path,
    *,
    out_dir: str | Path | None = None,
    left_legend_frac: float = 0.26,
    pad_px: int = 12,
    white_thresh: int = 245,
) -> Path:
    """Detect and crop left 26% PFC GUI legend/whitespace band and tight-trim margins."""
    src = Path(png_path)
    im = Image.open(src).convert("RGB")
    arr = np.asarray(im)
    h, w, _ = arr.shape
    nonwhite = arr.min(axis=2) < white_thresh

    x_start = 0
    cut_x = int(round(w * max(0.0, min(0.45, left_legend_frac))))
    left_frac = float(nonwhite[:, :cut_x].mean()) if cut_x > 0 else 0.0
    body_frac = float(nonwhite[:, cut_x : int(w * 0.96)].mean()) if cut_x < w else 0.0
    name_low = src.name.lower()
    if cut_x > 0 and ("red_blue" in name_low or (left_frac < 0.14 and body_frac > max(0.06, left_frac * 1.6))):
        x_start = cut_x

    # Strip continuous black PFC plot outline frame lines & inner title banner inside viewport
    x_end, y_start, y_end = w, 0, h
    dark = arr.max(axis=2) < 90
    sub_dark = dark[:, x_start:]
    row_dark_frac = sub_dark.mean(axis=1)
    col_dark_frac = sub_dark.mean(axis=0)
    # Detect horizontal frame borders (top/bottom/title divider where >55% of row is black)
    h_lines = np.where(row_dark_frac > 0.55)[0]
    if len(h_lines):
        top_lines = h_lines[h_lines < int(h * 0.15)]
        bot_lines = h_lines[h_lines > int(h * 0.85)]
        if len(top_lines):
            y_start = int(top_lines[-1]) + 4
        if len(bot_lines):
            y_end = int(bot_lines[0]) - 4
    v_lines = np.where(col_dark_frac > 0.55)[0]
    if len(v_lines):
        left_v = v_lines[v_lines < int(sub_dark.shape[1] * 0.12)]
        right_v = v_lines[v_lines > int(sub_dark.shape[1] * 0.88)]
        if len(left_v):
            x_start = x_start + int(left_v[-1]) + 4
        if len(right_v):
            x_end = x_start + int(right_v[0]) - 4 - (int(left_v[-1]) + 4 if len(left_v) else 0)
    if x_end <= x_start + 32 or y_end <= y_start + 32:
        x_end, y_start, y_end = w, 0, h

    region = nonwhite[y_start:y_end, x_start:x_end]
    # Mask tiny corner XYZ gizmo if present at bottom-left (<14% width x bottom 16% height)
    rh, rw = region.shape
    clean_region = region.copy()
    if rw > 200 and rh > 200:
        clean_region[int(rh * 0.82):, :int(rw * 0.16)] = False
    ys, xs = np.where(clean_region)
    if len(xs) == 0 or len(ys) == 0:
        ys, xs = np.where(region)
    if len(xs) == 0 or len(ys) == 0:
        return src

    x0 = max(x_start, x_start + int(xs.min()) - pad_px)
    x1 = min(x_end, x_start + int(xs.max()) + 1 + pad_px)
    y0 = max(y_start, y_start + int(ys.min()) - pad_px)
    y1 = min(y_end, y_start + int(ys.max()) + 1 + pad_px)

    cropped = im.crop((x0, y0, x1, y1))
    dst_dir = Path(out_dir) if out_dir is not None else (src.parent / "_cropped")
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / f"{src.stem}_cropped.png"
    cropped.save(dst)
    return dst


def prefer_frameless_or_crop_panel(
    panel_path: str | Path,
    *,
    auto_crop_legend: bool = True,
    crop_dir: str | Path | None = None,
) -> str:
    """Prefer sibling frameless PNG when present; else auto-crop left legend block if enabled."""
    p = Path(panel_path)
    if not p.is_file():
        return str(p)
    low = p.name.lower()
    if "frameless" not in low:
        candidates = [
            p.with_name(p.name.replace("cracks_red_blue", "cracks_frameless")),
            p.with_name(p.name.replace("red_blue", "frameless")),
        ]
        for cand in candidates:
            if cand != p and cand.is_file() and cand.stat().st_size > 0:
                return str(cand)
    if auto_crop_legend and "frameless" not in low:
        return str(crop_pfc_legend_whitespace(p, out_dir=crop_dir))
    return str(p)


def discover_extract_conditions(
    case_dir: str | Path,
    extract_dir: str | Path | None = None,
) -> tuple[dict[str, Any], list[tuple[str, Path, dict[str, Any]]]]:
    """Discover ordered extract conditions from extract_manifest.json or folder scan."""
    cdir = Path(case_dir)
    ext = Path(extract_dir) if extract_dir is not None else (cdir / "outputs" / "extract")
    if not ext.is_dir():
        return {}, []

    manifest_p = ext / "extract_manifest.json"
    manifest: dict[str, Any] = {}
    out: list[tuple[str, Path, dict[str, Any]]] = []
    if manifest_p.is_file():
        try:
            manifest = json.loads(manifest_p.read_text(encoding="utf-8"))
        except Exception:
            manifest = {}
        conds = manifest.get("conditions")
        if isinstance(conds, dict):
            for cid, meta in conds.items():
                if not isinstance(meta, dict):
                    continue
                raw_ed = str(meta.get("extract_dir") or "").strip()
                cand = Path(raw_ed) if raw_ed else (ext / str(cid))
                if not cand.is_dir():
                    cand = ext / str(cid)
                if cand.is_dir():
                    out.append((str(cid), cand, meta))
            if out:
                return manifest, out

    def _cond_key(p: Path) -> tuple[int, str]:
        nl = p.name.lower()
        return (0 if "dry" in nl else (1 if "nat" in nl or "imb" in nl else (2 if "sat" in nl or "wet" in nl else 3)), nl)

    for sub in sorted((p for p in ext.iterdir() if p.is_dir() and not p.name.startswith("replay") and "smoke" not in p.name.lower()), key=_cond_key):
        if has_valid_extract_data(sub):
            out.append((sub.name, sub, {}))
    if not out and has_valid_extract_data(ext):
        out.append((cdir.name, ext, {}))
    return manifest, out


def _read_stress_strain_csv(path: Path) -> dict[str, np.ndarray]:
    steps, stress, strain, cracks = [], [], [], []
    with path.open("r", encoding="utf-8", errors="ignore") as f:
        for row in csv.DictReader(f):
            try:
                steps.append(float(row.get("step", len(steps))))
                stress.append(float(row.get("axial_stress_mpa", 0.0)))
                strain.append(float(row.get("axial_strain", 0.0)))
                cracks.append(float(row.get("crack_total", 0.0)))
            except (TypeError, ValueError):
                continue
    return {
        "step": np.asarray(steps, dtype=float),
        "stress_mpa": np.asarray(stress, dtype=float),
        "strain": np.asarray(strain, dtype=float),
        "crack_total": np.asarray(cracks, dtype=float),
    }


def _read_energy_history_csv(path: Path) -> np.ndarray | None:
    rows: list[list[float]] = []
    with path.open("r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            toks = line.strip().split()
            if len(toks) < 5:
                continue
            try:
                vals = [float(t) for t in toks[:6]]
                rows.append(vals)
            except ValueError:
                continue
    if len(rows) < 2:
        return None
    return np.asarray(rows, dtype=float)


def _load_ae_events_csv(path: Path) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8", errors="ignore") as f:
        for row in csv.DictReader(f):
            try:
                ev: dict[str, Any] = {
                    "x": float(row.get("x", 0.0)),
                    "y": float(row.get("y", 0.0)),
                    "z": float(row.get("z", 0.0)),
                    "tau_mean": float(row.get("tau_mean", 0.0)),
                    "m0": float(row.get("m0", 1e-6)),
                    "mw": float(row.get("mw", -7.0)),
                    "r_val": float(row.get("r_val", 0.0)),
                    "duration_s": float(row.get("duration_s", 0.0)),
                    "n_cracks": int(float(row.get("n_cracks", 1))),
                    "dominant_type": str(row.get("dominant_type", "tension")),
                }
                events.append(ev)
            except (TypeError, ValueError):
                continue
    return events


def _is_brazilian_preset(manifest: Mapping[str, Any], case_dir: Path) -> bool:
    blob = f"{manifest.get('study_preset') or ''} {manifest.get('preset') or ''} {manifest.get('loading_mode') or ''} {case_dir.name}".lower()
    if "brazilian" in blob or "bts" in blob:
        return True
    sp = Path(case_dir) / "outputs" / "results_summary.json"
    if sp.is_file():
        try:
            sdoc = json.loads(sp.read_text(encoding="utf-8", errors="replace"))
            sb = f"{sdoc.get('loading_mode','')} {sdoc.get('study_preset','')} {(sdoc.get('geometry') or {}).get('loading_mode','')}".lower()
            return ("brazilian" in sb) or ("bts" in sb)
        except Exception:
            pass
    return False


def render_archetype_from_extract(
    tid: str,
    case_dir: str | Path,
    out_png: Path,
    *,
    title: str = "",
    extract_dir: str | Path | None = None,
    p_spec: Mapping[str, Any] | None = None,
    paper_fig_id: str | None = None,
    observable: str | None = None,
    plots_dir: str | Path | None = None,
) -> tuple[Path, str] | None:
    """Data-driven auto-renderer for TPL-05/06, MON-01, MON-01-3D, MON-04 from outputs/extract/."""
    t_up = (tid or "").strip().upper()
    if t_up not in EXTRACT_DRIVEN_TEMPLATES:
        return None

    cdir = Path(case_dir)
    manifest, conds = discover_extract_conditions(cdir, extract_dir=extract_dir)
    if not conds:
        return None
    spec = dict(p_spec or {})
    if paper_fig_id and "paper_fig_id" not in spec:
        spec["paper_fig_id"] = paper_fig_id
    if observable and "observable" not in spec:
        spec["observable"] = observable
    eff_title = title or (" · ".join(x for x in (paper_fig_id, observable) if x) if (paper_fig_id or observable) else "")
    if t_up == "PUB-01":
        from .pub01_adapter import render_pub01_from_extract
        res_p = render_pub01_from_extract(cdir, out_png, conds=conds, plots_dir=Path(plots_dir) if plots_dir else None, title=eff_title, p_spec=spec, paper_fig_id=paper_fig_id, observable=observable)
        return (res_p, "pub01_adapter") if res_p is not None else None
    is_bts = _is_brazilian_preset(manifest, cdir)

    if t_up == "FLOW-01":
        from .std01_adapter import render_flow01_from_extract
        res_p = render_flow01_from_extract(cdir, out_png, conds=conds, title=title, p_spec=spec)
        return (res_p, "std01_adapter") if res_p is not None else None

    if t_up == "STD-01":
        from .std01_adapter import render_std01_fusion_from_extract
        res_p = render_std01_fusion_from_extract(cdir, out_png, conds=conds, title=title, p_spec=spec)
        return (res_p, "std01_adapter") if res_p is not None else None

    if t_up == "PAR-01":
        from .par01_adapter import render_par01_dynamic_from_extract
        res_p = render_par01_dynamic_from_extract(cdir, out_png, conds=conds, title=title, p_spec=spec)
        return (res_p, "par01_adapter") if res_p is not None else None

    if t_up in ("WAVE-M1", "WAVEM1"):
        from .wave_m1_composite import render_wavem1_3x5_from_extract
        res_p = render_wavem1_3x5_from_extract(cdir, out_png, conds=conds, title=title, p_spec=spec)
        return (res_p, "wave_m1_composite") if res_p is not None else None

    if t_up == "TPL-05":
        if len(conds) >= 2:
            from .matrix_adapters import render_tpl05_1x3_with_tensile_shear
            if render_tpl05_1x3_with_tensile_shear(cdir, out_png, conds=conds, title=title) is not None:
                return out_png, "matrix_adapters"
        from .paper_archetypes import render_tpl05_evolution_zoom_bar

        curves, bar_labels, bar_values = [], [], []
        for cid, sub, meta in conds:
            ss = load_stress_strain_compat(sub)
            if ss is None or len(ss["strain"]) < 2:
                continue
            eps_pct = ss["strain"] * 100.0
            cr = ss["crack_total"]
            sr = meta.get("sr_pct")
            lbl = f"{cid} (Sr={float(sr):.0f}%)" if sr is not None else cid
            curves.append({"label": lbl, "x": eps_pct, "y": cr})
            bar_labels.append(cid)
            early_idx = max(0, int(0.35 * (len(cr) - 1)))
            bar_values.append(float(cr[early_idx]) if cr[early_idx] > 0 else float(cr[-1]))
        if not curves:
            return None
        render_tpl05_evolution_zoom_bar(
            curves=curves,
            bar_labels=bar_labels,
            bar_values=bar_values,
            out_png=out_png,
            title=title or f"{cdir.name}: Microcrack Evolution & Early-Stage Comparison",
            bar_x_label=str(spec.get("bar_x_label") or "Condition"),
            bar_y_label=str(spec.get("bar_y_label") or "Microcrack Count"),
        )
        return out_png, "paper_archetypes"

    if t_up == "TPL-06":
        if len(conds) >= 2:
            from .matrix_adapters import render_tpl06_2x2_multicond
            if render_tpl06_2x2_multicond(cdir, out_png, conds=conds, title=title) is not None:
                return out_png, "matrix_adapters"
        from .paper_archetypes_energy import render_tpl06_energy_budget

        for cid, sub, _ in conds:
            en_p = sub / "probe_energy_budget.csv"
            if not en_p.is_file():
                continue
            arr = _read_energy_history_csv(en_p)
            if arr is None or arr.shape[1] < 5:
                continue
            steps = arr[:, 0]
            ss = load_stress_strain_compat(sub)
            if ss is not None:
                if len(ss["step"]) >= 2:
                    x_vals = np.interp(steps, ss["step"], ss["strain"] * 100.0)
                    x_lbl = "Axial Strain (%)"
                else:
                    x_vals = (steps - steps[0]) / max(steps[-1] - steps[0], 1.0) * 100.0
                    x_lbl = "Normalized Loading Progress (%)"
            else:
                x_vals = (steps - steps[0]) / max(steps[-1] - steps[0], 1.0) * 100.0
                x_lbl = "Normalized Loading Progress (%)"
            e_str = arr[:, 1]
            e_slp = arr[:, 2]
            e_kin = arr[:, 3]
            e_pb = arr[:, 4]
            e_dp = arr[:, 5] if arr.shape[1] >= 6 else np.zeros_like(e_str)
            e_tot = e_str + e_slp + e_kin + e_pb + e_dp
            curves = [
                {"key": "total", "label": "Total Energy", "x": x_vals, "y": e_tot},
                {"key": "strain", "label": "Linear Strain Energy", "x": x_vals, "y": e_str},
                {"key": "pb_strain", "label": "Bond Strain Energy", "x": x_vals, "y": e_pb},
                {"key": "slip", "label": "Frictional Slip Energy", "x": x_vals, "y": e_slp},
                {"key": "dashpot", "label": "Dashpot Dissipation", "x": x_vals, "y": e_dp},
                {"key": "kinetic", "label": "Kinetic Energy", "x": x_vals, "y": e_kin},
            ]
            render_tpl06_energy_budget(
                curves=curves,
                out_png=out_png,
                x_label=x_lbl,
                title=title or f"{cdir.name} ({cid}): Mechanical Energy Budget",
            )
            return out_png, "paper_archetypes"
        return None

    if t_up == "MON-01":
        from .ae_diagnostics_plot import build_ae_diagnostics_spec, render_ae_diagnostics_figure

        specs, stress_series = [], None
        for cid, sub, meta in conds:
            ae_p = resolve_ae_events_csv(cdir, sub, cid)
            if ae_p is None:
                continue
            evs = _load_ae_events_csv(ae_p)
            if len(evs) < 12:
                continue
            win = min(80, max(10, len(evs) // 4))
            stp = max(2, win // 4)
            sr = meta.get("sr_pct")
            lbl = f"{cid} (Sr={float(sr):.0f}%)" if sr is not None else cid
            specs.append(build_ae_diagnostics_spec(evs, case_label=lbl, window=win, step=stp))
            if stress_series is None:
                ss = load_stress_strain_compat(sub)
            else:
                ss = None
            if ss is not None:
                if len(ss["stress_mpa"]) >= 2:
                    taus = np.linspace(0.0, 1.0, len(ss["stress_mpa"]))
                    stress_series = (taus.tolist(), ss["stress_mpa"].tolist())
        if not specs:
            return None
        render_ae_diagnostics_figure(
            specs[0],
            compare_specs=specs[1:],
            out_png=out_png,
            suptitle=title or f"{cdir.name}: 3D Moment-Tensor AE Diagnostics & Rolling b-Value",
            stress_series=stress_series,
            log_m0=True,
        )
        return out_png, "ae_diagnostics_plot"

    if t_up == "MON-01-3D":
        from .ae_3d_bubble_plot import render_ae_3d_bubble_cylinder, render_ae_3d_evolution_board

        ae_rows: list[dict[str, Any]] = []
        all_m0: list[float] = []
        for cid, sub, meta in conds:
            ae_p = resolve_ae_events_csv(cdir, sub, cid)
            if ae_p is None:
                continue
            evs = _load_ae_events_csv(ae_p)
            if not evs:
                continue
            all_m0.extend(max(float(e["m0"]), 1e-12) for e in evs)
            row: dict[str, Any] = {"row_label": cid, "events": evs}
            ss = load_stress_strain_compat(sub)
            if ss is not None:
                if len(ss["stress_mpa"]) >= 2:
                    row["stress_tau"] = np.linspace(0.0, 1.0, len(ss["stress_mpa"])).tolist()
                    row["stress_mpa"] = ss["stress_mpa"].tolist()
            ae_rows.append(row)
        if not ae_rows:
            return None
        log_vals = np.log10(np.asarray(all_m0, dtype=float))
        lo = float(np.floor(np.percentile(log_vals, 5) * 2.0) / 2.0)
        hi = float(np.ceil(np.percentile(log_vals, 98) * 2.0) / 2.0)
        if hi <= lo + 0.5:
            hi = lo + 2.0
        radius_mm = float(spec.get("radius_mm", 25.0))
        height_mm = float(spec.get("height_mm", 25.0 if is_bts else 100.0))
        loading_mode = str(spec.get("loading_mode") or ("brazilian" if is_bts else "uniaxial"))
        if len(ae_rows) >= 2:
            from .matrix_adapters import render_mon01_3d_2xN
            render_mon01_3d_2xN(cdir, out_png, ae_rows=ae_rows, log_min=lo, log_max=hi, radius_mm=radius_mm, height_mm=height_mm, loading_mode=loading_mode, title=title)
            return out_png, "matrix_adapters"
        render_ae_3d_bubble_cylinder(
            ae_rows[0]["events"],
            out_png,
            title=title or f"{cdir.name} ({ae_rows[0]['row_label']}): 3D AE Energy Distribution",
            log_min=lo,
            log_max=hi,
            radius_mm=radius_mm,
            height_mm=height_mm,
            loading_mode=loading_mode,
        )
        return out_png, "ae_3d_bubble_plot"

    if t_up == "MON-04":
        if len(conds) >= 2:
            from .matrix_adapters import render_mon04_3xN_matrix
            if render_mon04_3xN_matrix(cdir, out_png, conds=conds, is_bts=is_bts, spec=spec, title=title) is not None:
                return out_png, "matrix_adapters"
        from .crack_aperture_kde import load_cracks_csv, render_crack_openslip_kde_figure

        for cid, sub, _ in conds:
            cr_p = sub / "cracks_dfn.csv"
            if not cr_p.is_file():
                continue
            cracks = load_cracks_csv(cr_p)
            if len(cracks) < 10:
                continue
            render_crack_openslip_kde_figure(
                cracks,
                out_png,
                case_label=title or f"{cdir.name} ({cid})",
                plane=str(spec.get("plane") or "xz"),
                outline_kind=str(spec.get("outline_kind") or ("circle" if is_bts else "rect")),
                outline_radius=float(spec.get("outline_radius", 0.025)) if is_bts else spec.get("outline_radius"),
            )
            return out_png, "crack_aperture_kde"
        return None

    return None
