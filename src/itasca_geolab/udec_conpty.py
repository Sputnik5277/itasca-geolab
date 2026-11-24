"""Compatibility shim; canonical module lives at itasca_geolab.gui.udec_conpty."""
import sys as _sys
from .gui import udec_conpty as _canonical
_sys.modules[__name__] = _canonical
