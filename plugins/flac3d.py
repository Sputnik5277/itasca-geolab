"""FLAC3D plot and monitoring backend plugin.

Measured on FLAC3D 9.00 (2026-11-12, work/arena-20261112/kiro/artifacts/flac3d-stepb-verify):
  * itasca.history.get returns shape (N,2) for a zone history (history_read_evidence).
  * plot item family ``zone`` with ``contour displacement`` / ``contour stress-zz`` / ``legend title``.
Nothing else is declared. Do not add plot keywords that have not been run on a real engine.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from itasca_personal.monitor_backend import HistorySpec, build_history_read_script


class FLAC3D:
    """FLAC3D Plot and Monitor backend implementation (plot: zone only; history read: measured)."""

    name: str = "flac3d"
    ports: tuple[int, ...] = (9011,)
    history_read_evidence: str = (
        "measured: FLAC3D 9.00 GUI job c6fb13505f08 (work/arena-20261112/kiro/"
        "artifacts/flac3d-stepb-verify), zone history 'szz1' (zone history name "
        "'szz1' stress-zz position (0.5,0.5,0.5), history interval 1, model step "
        "10) read via itasca_history_read: shape (10,2), y_first=0.0, "
        "y_last=-46407.52800537266, data_sha256=7ee728e5365a878bcc4642253d6000d0"
        "7f5b39b9e55404086d70ffecbed9d04e matches "
        "in-engine itasca.history.get bit for bit; the engine script still "
        "verifies shape (N,2) at run time and fails closed otherwise"
    )

    def item_keywords(self) -> dict[str, set[str]]:
        """Map of plot item family to measured valid command keywords (FLAC3D 9.00)."""
        return {"zone": {"contour", "legend"}}

    def color_channels(self) -> dict[str, str]:
        """Map of plot item family to primary coloring channel (FLAC3D 9.00 measured)."""
        return {"zone": "contour"}

    def copy_source(self, role: str) -> str | None:
        """Resolve logical plot role to official plot name. Returns None until verified."""
        return None

    def legend_spec(self, item_type: str) -> set[str]:
        """Supported legend options for item type. Empty until verified."""
        return set()

    def export(self, engine: Any, plot: str, path: str, size: tuple[int, int] = (2400, 1600)) -> None:
        """Export bitmap plot."""
        engine.command(f"plot '{plot}' export bitmap filename '{path}' size {size[0]} {size[1]}")

    def declare(self, engine: Any, specs: list[HistorySpec]) -> list[str]:
        """Declare monitoring histories in FLAC3D engine.

        not wired to MCP tool in read-only phase (changes the in-memory history directory).
        """
        declared: list[str] = []
        for spec in specs:
            hid = f"hist_{spec.name}"
            if hasattr(engine, "command"):
                engine.command(f"history id '{hid}' zone stress ...")
            declared.append(hid)
        return declared

    def read(self, engine: Any, ids: list[str]) -> dict[str, list[float]]:
        """Legacy placeholder, returns empty lists. Real reads: read_existing_script."""
        return {hid: [] for hid in ids}

    def read_existing_script(self, names: list[str], x_name: str = "step") -> str:
        """Engine script that reads EXISTING histories via itasca.history.get (read-only)."""
        return build_history_read_script(names, x_name)

    def stop_criterion(self, kind: str, **params: Any) -> str:
        """Construct halt criterion command.

        not wired to MCP tool in read-only phase (solve control).
        """
        if kind == "cycle_limit":
            cycles = params.get("cycles", 1000)
            return f"model solve step {cycles}"
        if kind == "ratio_limit":
            ratio = params.get("ratio", 1e-5)
            return f"model solve ratio-average {ratio}"
        return f"; stop criterion {kind}"

    def export_csv(self, data: dict[str, list[float]], path: str, meta: dict[str, Any]) -> None:
        """Export time-series data to CSV with JSON companion."""
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            headers = list(data.keys())
            writer.writerow(headers)
            if headers:
                rows = zip(*(data[h] for h in headers))
                writer.writerows(rows)
        meta_p = p.with_suffix(".json")
        with open(meta_p, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2, ensure_ascii=False)


FLAC3DBackend = FLAC3D
