"""Fallback loaders for Wave M1 postprocess (energy_history.csv -> energies.json dict)."""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any


def _flt(row: dict[str, str], *keys: str) -> float:
    low = {k.strip().lower(): v for k, v in row.items() if k}
    for k in keys:
        raw = low.get(k.lower())
        if raw is not None and str(raw).strip() != "":
            try:
                return float(raw)
            except ValueError:
                continue
    return 0.0


def load_energies_doc_with_csv_fallback(src_dir: Path, energies_p: Path) -> dict[str, Any]:
    if energies_p.is_file():
        return dict(json.loads(energies_p.read_text(encoding="utf-8")))
    csv_p = src_dir / "energy_history.csv"
    if not csv_p.is_file():
        raise FileNotFoundError(f"energies.json not found in {src_dir}")
    last_row: dict[str, str] | None = None
    with csv_p.open("r", encoding="utf-8", errors="replace", newline="") as fh:
        for row in csv.DictReader(fh):
            last_row = row
    if not last_row:
        raise FileNotFoundError(f"energies.json not found and energy_history.csv empty in {src_dir}")
    e_bound = _flt(last_row, "energy_boundary", "e_boundary", "eb", "e_bound", "boundary")
    e_strain = _flt(last_row, "energy_strain", "e_strain", "es", "strain")
    e_pb = _flt(last_row, "energy_pbstrain", "e_pbstrain", "epb", "pbstrain")
    e_kin = _flt(last_row, "energy_kinetic", "e_kinetic", "ek", "kinetic")
    e_slip = _flt(last_row, "energy_slip", "e_slip", "slip")
    e_damp = _flt(last_row, "energy_damp", "e_damp", "damp")
    e_dash = _flt(last_row, "energy_dashpot", "e_dashpot", "dashpot")
    return {
        "energy_boundary": e_bound,
        "energy_strain": e_strain + e_pb,
        "energy_kinetic": e_kin,
        "energy_slip": e_slip,
        "energy_damp": e_damp,
        "energy_dashpot": e_dash,
        "source": "energy_history_csv_fallback",
    }
