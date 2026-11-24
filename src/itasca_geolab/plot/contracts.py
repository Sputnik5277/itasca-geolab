"""Typed contracts for Block 3 (Plot & Visual Verification Gates)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class PlotRequest:
    slot_kind: str  # "A"|"B"|"C"|"D" or "ball"|"fracture"|"chart_table"|"zone"|"wall"
    entities: list[str] = field(default_factory=list)
    units: str = "Pa"
    isrm_sign: str = "compression_positive"
    dpi: int = 150
    orphan_ball_cnt: int = 0
    headless_udec: bool = False
    raw_commands: str = ""
    title: str = ""
    keep_plot: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PlotArtifact:
    png_path: str
    sha256: str
    dims: tuple[int, int]
    orphan_ball_cnt: int = 0
    visual_checklist_5: list[str] = field(
        default_factory=lambda: [
            "title_clear_no_truncation",
            "legend_no_overlap",
            "axis_unit_size_14",
            "isrm_compression_positive",
            "real_rendered_pixels",
        ]
    )
    project_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
