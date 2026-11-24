"""Compatibility shim; canonical module lives at itasca_geolab.gui.gui_job."""
import sys as _sys
from .gui import gui_job as _canonical
_sys.modules[__name__] = _canonical
