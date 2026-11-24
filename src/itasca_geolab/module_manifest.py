"""Compatibility shim; canonical module lives at itasca_geolab.modules.module_manifest."""
import sys as _sys
from .modules import module_manifest as _canonical
_sys.modules[__name__] = _canonical
