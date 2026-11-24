"""PFC2D plot and monitoring backend plugin.

Encapsulates measured behavioral facts on PFC2D 9.00.184:
- plot '<t>' title text '<s>' on a plot without title is accepted but does not alter pixels
  (Localisation must use item modify <i> legend title text '<s>' family 'Microsoft YaHei' size N)
- official the system plot only draws balls (unbonded / parallel_bonded / flatjoint identical)
- official Rock Testing has only ucs.dat + tension.dat (no Brazilian test)
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from itasca_personal.monitor_backend import HistorySpec, build_history_read_script


class PFC2D:
    """PFC2D Plot and Monitor backend implementation."""

    name: str = "pfc2d"
    ports: tuple[int, ...] = (9014,)
    history_read_evidence: str = (
        'measured: itasca.history.get(name) rows [cycle, value] in a PFC2D 9.00'
        ' run (work/itasca-pfc2d-e1run-20261104/.../stress_strain.csv, 3355 row'
        's, written by run_ucs.py from history.get(n)[i,0]/[i,1]); signature do'
        'cumented in pfc/python_sdk_docs/modules/history/module.json'
    )

    def item_keywords(self) -> dict[str, set[str]]:
        """Map of plot item family to measured valid command keywords in PFC2D."""
        return {
            "structure-cable": {"contour", "grout-stress", "active", "legend"},
            "structure-hybrid": {
                "force-axial",
                "stress-axial",
                "grout-stress",
                "grout-confinement",
                "displacement",
                "velocity",
                "property",
                "labels",
                "labels-maximum",
                "active",
                "legend",
            },
            "ball": {"color-by", "numeric-attribute", "color-options", "range", "group", "active", "legend"},
            "clump": {"color-by", "numeric-attribute", "color-options", "range", "group", "active", "legend"},
            "wall": {"color-by", "numeric-attribute", "color-options", "range", "group", "active", "legend"},
            "contact": {"color-by", "numeric-attribute", "color-options", "range", "group", "active", "legend"},
            "chart-history": {"reversed-x", "reversed-y", "vs", "active", "axis-x", "axis-y"},
        }

    def color_channels(self) -> dict[str, str]:
        """Map of plot item family to primary coloring channel."""
        return {
            "structure-cable": "contour",
            "structure-hybrid": "contour",
            "ball": "color-by",
            "clump": "color-by",
            "wall": "color-by",
            "contact": "color-by",
            "chart-history": "none",
        }

    def copy_source(self, role: str) -> str | None:
        """Resolve logical plot role to official Plot name in PFC2D cases."""
        mapping: dict[str, str] = {
            "rocktesting": "the system",
            "rocktesting2d": "the system",
            "the_system": "the system",
            "system": "the system",
        }
        return mapping.get(role)

    def legend_spec(self, item_type: str) -> set[str]:
        """Supported legend options for the given item type."""
        if item_type == "structure-cable":
            return {"active", "title"}
        if item_type == "structure-hybrid":
            return {"active", "title", "labels", "labels-maximum"}
        if item_type in {"ball", "clump", "wall", "contact"}:
            return {"active", "title", "count", "named", "scaled", "labels", "labels-maximum", "family", "size"}
        return {"active", "title"}

    # =========================================================================
    # High-level Built-in Plot Assembly Methods (沉淀自老案例最佳实践)
    # =========================================================================

    def prepare_canvas(self, engine: Any, target: str, source_role: str = "system") -> str:
        """Prepare an official-inherited canvas: white background, right legend placement."""
        official_plot = self.copy_source(source_role) or "the system"
        try:
            engine.command(f"plot '{target}' delete")
        except Exception:
            pass
        engine.command(f"plot '{official_plot}' copy '{target}'")
        engine.command(f"plot '{target}' background 'white'")
        engine.command(f"plot '{target}' legend active true placement right")
        return target

    def apply_legend_title(self, engine: Any, plot: str, item_index: int, title: str, size: int = 40) -> None:
        """Set legend title using Microsoft YaHei font to ensure pixel-level rendering difference."""
        engine.command(
            f"plot '{plot}' item modify {item_index} legend active on title text '{title}' family 'Microsoft YaHei' size {size}"
        )

    def add_fracture_overlay(
        self, engine: Any, plot: str, color_by: str = "dfn name", title: str = "破裂裂纹 DFN"
    ) -> int:
        """Add DFN fracture overlay with standardized YaHei legend styling."""
        engine.command(f"plot '{plot}' item create fracture color-by text-attribute '{color_by}'")
        engine.command(
            f"plot '{plot}' item modify 2 legend active on title text '{title}' family 'Microsoft YaHei' size 34"
        )
        return 2

    def compose_history_chart(
        self,
        engine: Any,
        plot: str,
        hist_x: str,
        hist_y: str,
        label_x: str,
        label_y: str,
        reversed_x: bool = False,
        reversed_y: bool = False,
    ) -> None:
        """Compose a full-viewport history chart, closing the ball layer."""
        engine.command(f"plot '{plot}' item modify 1 active off")
        rev_flags = f"{'reversed-x on ' if reversed_x else ''}{'reversed-y on ' if reversed_y else ''}"
        engine.command(f"plot '{plot}' item create chart-history {rev_flags}history '{hist_y}' vs '{hist_x}'")
        engine.command(f"plot '{plot}' item modify 2 axis-x label '{label_x}'")
        engine.command(f"plot '{plot}' item modify 2 axis-y label '{label_y}'")
        engine.command(f"plot '{plot}' item modify 2 legend active on")

    def export(self, engine: Any, plot: str, path: str, size: tuple[int, int] = (2400, 1600)) -> None:
        """Export bitmap plot."""
        engine.command(f"plot '{plot}' export bitmap filename '{path}' size {size[0]} {size[1]}")

    def declare(self, engine: Any, specs: list[HistorySpec]) -> list[str]:
        """Declare monitoring histories in PFC2D engine.

        not wired to MCP tool in read-only phase (changes the in-memory history directory).
        """
        declared: list[str] = []
        for spec in specs:
            hid = f"hist_{spec.name}"
            if hasattr(engine, "command"):
                engine.command(f"history id '{hid}' mechanical-cycle")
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
            return f"model solve cycle {cycles}"
        if kind == "ratio_limit":
            ratio = params.get("ratio", 1e-5)
            return f"model solve ratio-average {ratio}"
        if kind == "peak_drop":
            drop = params.get("drop_ratio", 0.8)
            return f"; fish halt on peak drop below {drop}"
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


PFC2DBackend = PFC2D
