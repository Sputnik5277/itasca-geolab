"""Block 3 lazy facade unifying SHA-pinned plot/composition/verification modules."""
from __future__ import annotations

import importlib

__all__ = [
    "case_render",
    "gui_plot",
    "native_3d_plot",
    "native_plot_layout",
    "native_plot_verification",
    "official_plots",
    "plot_backend",
    "plot_composition",
    "plot_style_contract",
    "render_scope",
    "semantic_selection",
    "softbonded_plot",
    "user_figure_engine_script",
]


def __getattr__(name: str):
    if name in __all__:
        return importlib.import_module(f"..{name}", __package__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
