"""Transparent compatibility alias forwarding ``itasca_personal.*`` to ``itasca_geolab.*`` (CV-12).

Preserves 100% compatibility for legacy tutorial scripts, ``.sav`` recovery scripts,
and ``python -m itasca_personal.server`` entrypoints without duplicating code or
triggering Python 3.14 ``__package__ != __spec__.parent`` warnings.
"""
from __future__ import annotations

import importlib
import importlib.abc
import importlib.machinery
import importlib.util
import sys


class _AliasLoader(importlib.abc.InspectLoader):
    def __init__(self, target_name: str, real_spec) -> None:
        self.target_name = target_name
        self.real_spec = real_spec

    def create_module(self, spec):
        mod = importlib.import_module(self.target_name)
        return mod

    def exec_module(self, module) -> None:
        # Restore the canonical itasca_geolab __spec__ so relative imports inside
        # itasca_geolab never see __package__ != __spec__.parent.
        module.__spec__ = self.real_spec

    def get_code(self, fullname: str):
        loader = self.real_spec.loader
        if hasattr(loader, "get_code"):
            return loader.get_code(self.target_name)
        return None

    def get_source(self, fullname: str):
        loader = self.real_spec.loader
        if hasattr(loader, "get_source"):
            return loader.get_source(self.target_name)
        return None

    def get_filename(self, fullname: str):
        loader = self.real_spec.loader
        if hasattr(loader, "get_filename"):
            return loader.get_filename(self.target_name)
        return self.real_spec.origin

    def is_package(self, fullname: str) -> bool:
        return self.real_spec.submodule_search_locations is not None


class _AliasFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname: str, path=None, target=None):
        if fullname == "itasca_personal" or fullname.startswith("itasca_personal."):
            mapped = "itasca_geolab" + fullname[len("itasca_personal"):]
            real_spec = importlib.util.find_spec(mapped)
            if real_spec is None:
                return None
            is_pkg = real_spec.submodule_search_locations is not None
            spec = importlib.machinery.ModuleSpec(
                fullname,
                _AliasLoader(mapped, real_spec),
                origin=real_spec.origin,
                is_package=is_pkg,
            )
            if is_pkg:
                spec.submodule_search_locations = list(real_spec.submodule_search_locations)
            return spec
        return None


if not any(isinstance(f, _AliasFinder) for f in sys.meta_path):
    sys.meta_path.insert(0, _AliasFinder())

_target = importlib.import_module("itasca_geolab")
__all__ = getattr(_target, "__all__", [])
__version__ = getattr(_target, "__version__", "0.1.0")
__path__ = list(getattr(_target, "__path__", []))


def __getattr__(name: str):
    return getattr(_target, name)
