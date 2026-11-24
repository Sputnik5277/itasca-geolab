"""Product plugin registry for plot and monitoring backends."""
from __future__ import annotations

from typing import Any

from . import flac3d, pfc2d, pfc3d
from .flac3d import FLAC3D
from .pfc2d import PFC2D
from .pfc3d import PFC3D

_PLUGINS: dict[str, Any] = {}
_PORT_MAP: dict[int, Any] = {}

# Names a host product may report about itself that do not equal a registered
# backend name. This table belongs here rather than in the kernel: the kernel
# must not name any product, and which aliases exist is a property of the
# products, not of the drawing layer.
_ALIASES: dict[str, str] = {
    "pfc": "pfc3d",      # ambiguous alone; only reached when nothing else says
    "flac": "flac3d",
}


def register_backend(backend: Any) -> None:
    """Register a backend instance in the global registry."""
    _PLUGINS[backend.name] = backend
    for port in getattr(backend, "ports", ()):
        _PORT_MAP[port] = backend


def resolve(name: str) -> Any:
    """Look up a backend by a name a host product reported about itself.

    Accepts a registered name or a known alias. Raises KeyError for anything
    else, so an unrecognised product falls back instead of being guessed at.
    """
    key = name.strip().casefold()
    key = _ALIASES.get(key, key)
    return get_backend(key)


def get_backend(name: str) -> Any:
    """Look up a registered backend by product name."""
    if name not in _PLUGINS:
        raise KeyError(f"No backend registered for product '{name}'")
    return _PLUGINS[name]


def get_backend_for_port(port: int) -> Any | None:
    """Look up a registered backend by bridge port."""
    return _PORT_MAP.get(port)


def list_backends() -> dict[str, Any]:
    """Return all registered backend instances."""
    return dict(_PLUGINS)


# Register default engine backends
for _cls in (PFC3D, PFC2D, FLAC3D):
    register_backend(_cls())

__all__ = [
    "FLAC3D",
    "PFC2D",
    "PFC3D",
    "flac3d",
    "get_backend",
    "get_backend_for_port",
    "list_backends",
    "pfc2d",
    "pfc3d",
    "register_backend",
    "resolve",
]
