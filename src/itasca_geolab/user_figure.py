"""Backward-compatible shim forwarding to itasca_geolab.plot.{figure_spec,figure_render}."""
from __future__ import annotations

from .plot import figure_render as _render
from .plot import figure_spec as _spec
from .plot.figure_spec import *  # noqa: F403
from .plot.figure_render import (
    _after_engine,
    _engine,
    _three_reports,
    _verify_project_and_native,
    register,
    render,
)


def __getattr__(name: str):
    if hasattr(_render, name):
        return getattr(_render, name)
    if hasattr(_spec, name):
        return getattr(_spec, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
