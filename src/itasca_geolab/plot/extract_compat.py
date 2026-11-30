"""Shared dual-schema extract compatibility helpers & plot provenance utilities."""
from __future__ import annotations

import csv
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping

import numpy as np


def _match_condition_record(cid: str, records: list[dict[str, Any]]) -> dict[str, Any] | None:
    cl = cid.lower()
    merged: dict[str, Any] = {}
    for rec in records:
        cand_ids = [str(rec.get(k) or "").strip().lower() for k in ("id", "condition_id", "state_label", "trial") if rec.get(k)]
        exact = cl in cand_ids
        prefix = any(c and (cl.startswith(c + "_") or cl == c) for c in cand_ids)
        if exact or prefix:
            for k, v in rec.items():
                if v is not None and (k not in merged or merged[k] is None):
                    merged[k] = v
    return merged or None


def load_case_context(case_dir: Path | None) -> dict[str, Any]:
    """Load real geometry, condition moisture/lab targets, and triage table from outputs JSONs."""
    if case_dir is None:
        return {"geometry": {}, "conditions": [], "triage": []}
    cdir = Path(case_dir)
    geom: dict[str, Any] = {}
    conds_by_id: list[dict[str, Any]] = []
    triage: list[dict[str, Any]] = []
    for name in ("results_summary.json", "paper_extraction.json"):
        fp = cdir / "outputs" / name
        if not fp.is_file():
            continue
        try:
            doc = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(doc.get("geometry"), dict):
            for k, v in doc["geometry"].items():
                if v is not None:
                    geom[k] = v
        if doc.get("loading_mode") and not geom.get("loading_mode"):
            geom["loading_mode"] = doc["loading_mode"]
        for key in ("conditions", "condition_matrix"):
            if isinstance(doc.get(key), list):
                for item in doc[key]:
                    if isinstance(item, dict):
                        conds_by_id.append(item)
        if not triage and isinstance(doc.get("figure_triage_table"), list):
            triage = [x for x in doc["figure_triage_table"] if isinstance(x, dict)]
    return {"geometry": geom, "conditions": conds_by_id, "triage": triage}


def load_condition_metrics(
    sub: Path,
    cid: str,
    meta: Mapping[str, Any] | None = None,
    *,
    case_dir: Path | None = None,
) -> dict[str, Any]:
    """Load metrics_{cid}.json or metrics.json + preload.json + case_dir SSOT context."""
    raw: dict[str, Any] = {}
    for mp in (sub / "preload.json", sub / "metrics.json", sub / f"metrics_{cid}.json"):
        if mp.is_file():
            try:
                data = json.loads(mp.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    raw.update(data)
            except Exception:
                pass
    eff_cdir = case_dir
    if eff_cdir is None and sub.parent.name == "extract" and sub.parent.parent.name == "outputs":
        eff_cdir = sub.parent.parent.parent
    ctx = load_case_context(eff_cdir)
    ctx_rec = _match_condition_record(cid, ctx["conditions"])

    m = dict(raw)
    w_val = raw.get("omega_pct")
    if w_val is None and meta:
        w_val = meta.get("omega_pct")
    if w_val is None and ctx_rec is not None:
        w_val = ctx_rec.get("w_pct", ctx_rec.get("moisture_pct", ctx_rec.get("omega_pct")))
    m["omega_pct"] = float(w_val) if w_val is not None else 0.0

    pk = raw.get("peak_sigma_t_mpa", raw.get("bts_MPa", raw.get("ucs_mpa")))
    if pk is not None:
        m["peak_sigma_t_mpa"] = float(pk)

    exp_pk = raw.get("target_sigma_t_mpa")
    if exp_pk is None and meta:
        exp_pk = meta.get("target_sigma_t_mpa")
    if exp_pk is None and ctx_rec is not None:
        exp_pk = ctx_rec.get("lab_mean_MPa", ctx_rec.get("lab_mpa", ctx_rec.get("target_sigma_t_mpa")))
    if exp_pk is not None:
        m["target_sigma_t_mpa"] = float(exp_pk)

    if raw.get("n_balls") is None and raw.get("n_particle") is not None:
        m["n_balls"] = int(raw["n_particle"])
    m.setdefault("sj_broken", int(raw.get("sj_broken", 0) or 0))
    m.setdefault("sj_broken_pct", float(raw.get("sj_broken_pct", 0.0) or 0.0))
    if raw.get("crack_total") is None and raw.get("m4_crack_total") is not None:
        m["crack_total"] = int(raw["m4_crack_total"])
    prepeak_pct: float | None = None
    if raw.get("ek_eb_max_prepeak_pct") is not None:
        prepeak_pct = float(raw["ek_eb_max_prepeak_pct"])
    elif raw.get("ek_eb_max_prepeak") is not None:
        prepeak_pct = float(raw["ek_eb_max_prepeak"]) * 100.0
    elif raw.get("ek_eb_boundary_final_pct") is not None:
        prepeak_pct = float(raw["ek_eb_boundary_final_pct"])
    elif raw.get("peak_Ek_over_Eelastic") is not None:
        prepeak_pct = float(raw["peak_Ek_over_Eelastic"]) * 100.0
    if prepeak_pct is not None:
        m["ek_eb_prepeak_pct"] = prepeak_pct
        m["ek_eb_boundary_final_pct"] = prepeak_pct
    if raw.get("ek_eb_ratio") is not None:
        m["ek_eb_postpeak_final_pct"] = float(raw["ek_eb_ratio"]) * 100.0
    return m


def load_stress_strain_compat(
    sub: Path,
    metrics: Mapping[str, Any] | None = None,
    *,
    diam_m: float | None = None,
    thick_m: float | None = None,
    height_m: float | None = None,
    loading_mode: str | None = None,
    case_dir: Path | None = None,
) -> dict[str, np.ndarray] | None:
    """Read stress_strain_table.csv or load_energy.csv using true geometry without artificial rescaling."""
    ss_p = sub / "stress_strain_table.csv"
    if ss_p.is_file():
        steps, stress, strain, ctot, cten, cshr = [], [], [], [], [], []
        with ss_p.open("r", encoding="utf-8", errors="ignore") as fh:
            for r in csv.DictReader(fh):
                try:
                    steps.append(float(r.get("step", len(steps))))
                    strain.append(float(r["axial_strain"]))
                    stress.append(float(r["axial_stress_mpa"]))
                    ctot.append(float(r.get("crack_total", 0.0)))
                    cten.append(float(r.get("crack_tension", 0.0)))
                    cshr.append(float(r.get("crack_shear", 0.0)))
                except (KeyError, TypeError, ValueError):
                    continue
        if len(strain) >= 2:
            return {
                "step": np.asarray(steps, dtype=float),
                "strain": np.asarray(strain, dtype=float),
                "stress_mpa": np.asarray(stress, dtype=float),
                "crack_total": np.asarray(ctot, dtype=float),
                "crack_tension": np.asarray(cten, dtype=float),
                "crack_shear": np.asarray(cshr, dtype=float),
            }

    le_p = sub / "load_energy.csv"
    if not le_p.is_file():
        return None
    steps, disp, load, ctot, cten, cshr = [], [], [], [], [], []
    with le_p.open("r", encoding="utf-8", errors="ignore") as fh:
        for r in csv.DictReader(fh):
            try:
                steps.append(float(r.get("cycle", r.get("step", len(steps)))))
                disp.append(float(r["displacement_m"]))
                load.append(float(r["load_N"]))
                ctot.append(float(r.get("cracks", r.get("crack_total", 0.0))))
                cten.append(float(r.get("tensile_cracks", r.get("crack_tension", 0.0))))
                cshr.append(float(r.get("shear_cracks", r.get("crack_shear", 0.0))))
            except (KeyError, TypeError, ValueError):
                continue
    if len(disp) < 2:
        return None

    eff_cdir = case_dir
    if eff_cdir is None and sub.parent.name == "extract" and sub.parent.parent.name == "outputs":
        eff_cdir = sub.parent.parent.parent
    geom = load_case_context(eff_cdir)["geometry"]
    d_val = float(diam_m if diam_m is not None else geom.get("diameter_m", 0.050))
    t_val = float(thick_m if thick_m is not None else geom.get("thickness_m", 0.025))
    h_val = float(height_m if height_m is not None else geom.get("height_m", 0.100))
    mode = str(loading_mode or geom.get("loading_mode") or "brazilian").strip().lower()

    load_arr = np.asarray(load, dtype=float)
    disp_arr = np.asarray(disp, dtype=float)
    if mode in ("ucs", "triaxial", "axial", "compression"):
        area = math.pi * ((d_val * 0.5) ** 2)
        sig = load_arr / max(area, 1e-12) / 1e6
        strain = disp_arr / max(h_val, 1e-9)
    else:
        sig = load_arr * (2.0 / max(math.pi * d_val * t_val, 1e-12)) / 1e6
        strain = disp_arr / max(d_val, 1e-9)

    return {
        "step": np.asarray(steps, dtype=float),
        "strain": strain,
        "stress_mpa": sig,
        "crack_total": np.asarray(ctot, dtype=float),
        "crack_tension": np.asarray(cten, dtype=float),
        "crack_shear": np.asarray(cshr, dtype=float),
    }


def find_native_panel_png(case_dir: Path, sub: Path, cid: str, kind: str) -> Path | None:
    """Resolve native displacement/cracks PNG across gui_cells and extract subfolder."""
    gui_dir = case_dir / "outputs" / "plots" / "gui_cells"
    cands = [gui_dir / f"{cid}_{kind}_frameless.png"]
    if kind == "disp":
        cands.extend([sub / "native_displacement.png", gui_dir / f"{cid}_displacement_frameless.png"])
    elif kind == "cracks":
        cands.extend([sub / "native_cracks.png", sub / "native_cracks_red_blue.png"])
    for p in cands:
        if p.is_file() and p.stat().st_size > 0:
            return p
    return None


def has_valid_extract_data(sub: Path) -> bool:
    """Return True if folder has valid >=2 data rows in CSV or non-empty ae/cracks."""
    for fn in ("stress_strain_table.csv", "load_energy.csv"):
        fp = sub / fn
        if fp.is_file():
            try:
                with fp.open("r", encoding="utf-8", errors="ignore") as fh:
                    if sum(1 for _ in fh) >= 3:
                        return True
            except Exception:
                pass
    for fn in ("ae_events.csv", "cracks_dfn.csv"):
        fp = sub / fn
        if fp.is_file() and fp.stat().st_size > 128:
            return True
    return False


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_prior_verified_shas(receipt_path: Path) -> set[str]:
    if not receipt_path.is_file():
        return set()
    try:
        doc = json.loads(receipt_path.read_text(encoding="utf-8"))
        return {
            str(r.get("sha256") or "")
            for r in (doc.get("receipts") or [])
            if isinstance(r, dict) and r.get("status") == "rendered" and r.get("sha256")
        }
    except Exception:
        return set()



def load_load_energy_channels(sub: Path) -> dict[str, np.ndarray] | None:
    """Read displacement_m, load_N, Ebond_J, cracks, precip_cracks, growth_cracks from load_energy.csv."""
    le_p = sub / "load_energy.csv"
    if not le_p.is_file():
        return None
    disp, load, ebond, cr, pr = [], [], [], [], []
    with le_p.open("r", encoding="utf-8", errors="ignore") as fh:
        for r in csv.DictReader(fh):
            try:
                disp.append(float(r["displacement_m"]) * 1000.0)
                load.append(float(r["load_N"]) / 1000.0)
                ebond.append(float(r.get("Ebond_J", 0.0)))
                c_tot = float(r.get("cracks", r.get("crack_total", 0.0)))
                p_cnt = float(r.get("precip_cracks", 0.0))
                cr.append(c_tot)
                pr.append(p_cnt)
            except (KeyError, TypeError, ValueError):
                continue
    if len(disp) < 2:
        return None
    cr_a = np.asarray(cr, dtype=float)
    pr_a = np.asarray(pr, dtype=float)
    return {
        "disp_mm": np.asarray(disp, dtype=float),
        "load_kn": np.asarray(load, dtype=float),
        "ebond_j": np.asarray(ebond, dtype=float),
        "cracks": cr_a,
        "precip_cracks": pr_a,
        "growth_cracks": np.maximum(cr_a - pr_a, 0.0),
    }
