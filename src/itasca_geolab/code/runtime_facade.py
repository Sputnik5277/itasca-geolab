"""Block 2 lazy facade unifying pinned GUI/Console/Module runtime modules without altering SHA-256 pins."""
from __future__ import annotations

import importlib

__all__ = [
    "granular_adapter",
    "gui_diag_recipes",
    "gui_job",
    "gui_workflow",
    "module_capabilities",
    "module_engine",
    "module_manifest",
    "module_runtime",
    "rocktesting_adapter",
    "softbonded_adapter",
    "softbonded_runtime",
    "stage_tools",
]


def __getattr__(name: str):
    if name in __all__:
        return importlib.import_module(f"..{name}", __package__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
