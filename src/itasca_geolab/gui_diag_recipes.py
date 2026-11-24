"""Compatibility shim; canonical module lives at itasca_geolab.gui.gui_diag_recipes."""
import sys as _sys
from .gui import gui_diag_recipes as _canonical
_sys.modules[__name__] = _canonical
