"""Compatibility shim; canonical module lives at itasca_geolab.gui.gui_plot."""
import sys as _sys
from .gui import gui_plot as _canonical
_sys.modules[__name__] = _canonical
