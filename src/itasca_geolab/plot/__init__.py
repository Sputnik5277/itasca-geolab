"""Block 3: Slot A-D Plotting, Composition, Wave M1 Scientific Plots & Visual Verification Gates."""
from __future__ import annotations

import importlib

from . import (
    ae_diagnostics_plot,
    contact_rose_3d_plot,
    contact_rose_plot,
    contracts,
    crack_aperture_kde,
    figure_render,
    figure_spec,
    sff_anisotropy_plot,
    slot_validator,
    stereonet_dfn,
)
from .contracts import PlotArtifact, PlotRequest
from .slot_validator import validate_plot_request

__all__ = [
    "PlotArtifact",
    "PlotRequest",
    "ae_3d_bubble_plot",
    "ae_diagnostics_plot",
    "composition_facade",
    "contact_rose_3d_plot",
    "contact_rose_plot",
    "contracts",
    "crack_aperture_kde",
    "figure_render",
    "figure_spec",
    "sff_anisotropy_plot",
    "slot_validator",
    "stereonet_dfn",
    "validate_plot_request",
]


def __getattr__(name: str):
    if name in ("ae_3d_bubble_plot", "composition_facade", "flow_archetypes", "native_gui_curve", "paper_archetypes", "roadmap_ir", "roadmap_layout", "roadmap_render"):
        return importlib.import_module(f".{name}", __package__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
