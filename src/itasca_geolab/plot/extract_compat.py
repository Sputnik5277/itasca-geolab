"""Shared dual-schema extract compatibility helpers & plot provenance utilities."""
from __future__ import annotations

import csv
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping

import numpy as np


def _infer_omega_pct(cid: str, meta: Mapping[str, Any] | None = None) -> float:
    if meta and meta.get("omega_pct") is not None:
        return float(meta["omega_pct"])
    low = cid.lower()
    if "dry" in low:
        return 0.0
    if "nat" in low or "imb" in low:
        return 50.0
    if "sat" in low or "wet" in low:
        return 100.0
    return 0.0


def load_condition_metrics(sub: Path, cid: str, meta: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Load metrics_{cid}.json or metrics.json + optional preload.json into a unified dict."""
    raw: dict[str, Any] = {}
    for mp in (sub / "preload.json", sub / "metrics.json", sub / f"metrics_{cid}.json"):
        if mp.is_file():
            try:
                data = json.loads(mp.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    raw.update(data)
            except Exception:
                pass
    m = dict(raw)
    m["omega_pct"] = float(raw.get("omega_pct") if raw.get("omega_pct") is not None else _infer_omega_pct(cid, meta))
    pk = raw.get("peak_sigma_t_mpa", raw.get("bts_MPa", raw.get("ucs_mpa")))
    if pk is not None:
        m["peak_sigma_t_mpa"] = float(pk)
    if raw.get("n_balls") is None and raw.get("n_particle") is not None:
        m["n_balls"] = int(raw["n_particle"])
    m.setdefault("sj_broken", int(raw.get("sj_broken", 0) or 0))
    m.setdefault("sj_broken_pct", float(raw.get("sj_broken_pct", 0.0) or 0.0))
    if raw.get("crack_total") is None and raw.get("m4_crack_total") is not None:
        m["crack_total"] = int(raw["m4_crack_total"])
    if raw.get("ek_eb_boundary_final_pct") is None and raw.get("peak_Ek_over_Eelastic") is not None:
        m["ek_eb_boundary_final_pct"] = float(raw["peak_Ek_over_Eelastic"]) * 100.0
    return m


def load_stress_strain_compat(
    sub: Path,
    metrics: Mapping[str, Any] | None = None,
    *,
    diam_m: float = 0.050,
    thick_m: float = 0.025,
) -> dict[str, np.ndarray] | None:
    """Read stress_strain_table.csv or fallback load_energy.csv into normalized arrays."""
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
    load_arr = np.asarray(load, dtype=float)
    bts_scale = 2.0 / (math.pi * diam_m * thick_m) / 1e6
    sig = load_arr * bts_scale
    pk_ref = (metrics or {}).get("peak_sigma_t_mpa", (metrics or {}).get("bts_MPa"))
    max_sig = float(np.max(sig)) if len(sig) else 0.0
    if pk_ref is not None and max_sig > 1e-9 and float(pk_ref) > 0.0:
        sig = sig * (float(pk_ref) / max_sig)
    return {
        "step": np.asarray(steps, dtype=float),
        "strain": np.asarray(disp, dtype=float) / max(diam_m, 1e-9),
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
                    cnt = sum(1 for _ in fh)
                if cnt >= 3:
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
