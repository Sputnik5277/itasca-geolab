"""Product-agnostic plot backend protocol definition.

The kernel never branches on concrete software products. All engine-specific
plot item keywords, color channels, legend capabilities and export operations
are encapsulated behind this interface.

Backend resolution
------------------
A recipe receives nothing but the engine object, so something has to turn that
object into "which product am I". ``backend_for_engine`` does it from several
independent signals and requires agreement between the ones that are available,
because each signal alone has a failure mode:

* an attribute on the engine object is the most direct, but nothing guarantees
  the embedded interpreter exposes one;
* the plugin registry keyed by port is authoritative when the caller knows the
  port, but a bare ``import itasca`` inside a render script does not;
* the ``itasca`` module's own identity is available in every engine process, but
  its exact spelling differs between product generations.

A single source that silently guesses is worse than no backend at all: the
recipe would then draw with another product's keyword set and the export would
look plausible while being wrong. So when the available signals disagree,
resolution returns ``None`` and the caller falls back to the product-neutral
command path rather than picking a winner.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class PlotBackend(Protocol):
    """One engine's plot capabilities. The kernel never branches on product."""

    name: str
    ports: tuple[int, ...]

    def item_keywords(self) -> dict[str, set[str]]:
        """Map of plot item family/type to valid command keywords."""
        ...

    def color_channels(self) -> dict[str, str]:
        """Map of plot item family/type to primary coloring channel."""
        ...

    def copy_source(self, role: str) -> str | None:
        """Resolve a logical plot role to an official plot name."""
        ...

    def legend_spec(self, item_type: str) -> set[str]:
        """Set of supported legend options for the given item type."""
        ...

    def export(self, engine: Any, plot: str, path: str, size: tuple[int, int]) -> None:
        """Export the specified plot view to disk with the target resolution."""
        ...


# ---------------------------------------------------------------------------
# Engine -> backend resolution
# ---------------------------------------------------------------------------

# Attribute names a host product's embedded interpreter may expose. Kept as a
# list because the spelling is a property of the product generation, not of this
# kernel, and a missing attribute is the normal case rather than an error.
#
# The alias table that maps a stated name onto a registered backend deliberately
# lives in the plugin package, not here: this module must not name any product.
_PRODUCT_ATTRS = ('product', 'software', 'program_name', 'app_name')


def _from_engine_attribute(engine: Any) -> str | None:
    """Name the engine object states about itself, if any.

    Returned verbatim (case-folded): whether that name corresponds to a backend
    is the registry's question, not this module's.
    """
    for attr in _PRODUCT_ATTRS:
        try:
            value = getattr(engine, attr, None)
        except Exception:  # noqa: BLE001 - a hostile __getattr__ is not fatal
            continue
        if isinstance(value, str) and value.strip():
            return value.strip().casefold()
    return None


def _from_itasca_module() -> list[str]:
    """Names the loaded ``itasca`` module implies, most specific first.

    The engine's own module is the one signal present in every engine process.
    It is read defensively: the attribute may be absent, may be a full version
    string, or may name the executable. A list is returned because the product
    name is not always the immediate parent directory - the module may live at
    ``<install>/<product>/itasca/__init__.py`` - and which of those names means
    anything is the registry's question, not this module's.
    """
    module = sys.modules.get('itasca')
    if module is None:
        return []
    names: list[str] = []
    for attr in _PRODUCT_ATTRS:
        try:
            value = getattr(module, attr, None)
        except Exception:  # noqa: BLE001
            continue
        if isinstance(value, str) and value.strip():
            names.append(value.strip().casefold())
    try:
        origin = getattr(module, '__file__', None)
    except Exception:  # noqa: BLE001
        origin = None
    if isinstance(origin, str):
        names.extend(parent.name.casefold() for parent in list(Path(origin).parents)[:4])
    return names


def _plugin_registry():
    """The plugin registry, loaded from either layout, or None.

    ``plugins/`` sits at the repository root while render scripts only put
    ``<repo>/src`` on ``sys.path``, so a plain ``import plugins`` fails inside the
    engine process. The package is therefore also reachable as
    ``itasca_geolab.plugins`` when it has been vendored, and this helper tries
    both without making either mandatory.
    """
    for module_name in ('plugins', 'itasca_geolab.plugins'):
        try:
            module = __import__(module_name, fromlist=['get_backend'])
        except Exception:  # noqa: BLE001 - absence is the normal case
            continue
        if hasattr(module, 'get_backend'):
            return module
    return _plugin_registry_from_repo_root()


def _plugin_registry_from_repo_root():
    """Load ``plugins/`` by path when only ``<repo>/src`` is on sys.path.

    This is the situation inside the engine: every ``render_*.py`` does
    ``sys.path.insert(0, '<repo>/src')`` and nothing else, so ``plugins`` at the
    repository root is unreachable by name. Loading it by file location keeps the
    package where its owner put it instead of relocating a directory that other
    tooling may already reference.

    Returns None outside a source checkout (an installed wheel has no repo root),
    which is correct: an installed deployment should vendor the plugins package
    rather than depend on the checkout layout.
    """
    import importlib.util

    candidate = Path(__file__).resolve().parents[2] / 'plugins' / '__init__.py'
    if not candidate.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location(
            'plugins', candidate, submodule_search_locations=[str(candidate.parent)])
        module = importlib.util.module_from_spec(spec)
        sys.modules.setdefault('plugins', module)
        spec.loader.exec_module(module)
    except Exception:  # noqa: BLE001 - a broken plugin tree must not break drawing
        sys.modules.pop('plugins', None)
        return None
    return module if hasattr(module, 'get_backend') else None


def backend_for_engine(engine: Any) -> Any | None:
    """The plot backend for this engine, or None when the product is unknown.

    Returns None rather than guessing. A wrong backend is worse than no backend:
    the recipe would issue another product's keyword set and produce a plausible
    but incorrect figure, whereas None falls back to the product-neutral command
    path every case used before this seam existed.
    """
    registry = _plugin_registry()
    if registry is None:
        return None

    stated = _from_engine_attribute(engine)
    if stated is not None:
        try:
            by_statement = registry.resolve(stated)
        except Exception:  # noqa: BLE001 - unregistered name is not an error
            by_statement = None
        # A stated product is authoritative. If the module disagrees with it,
        # refuse rather than pick a winner: a wrong backend draws with another
        # product's keyword set and the figure still looks plausible.
        if by_statement is not None:
            for implied in _from_itasca_module():
                try:
                    by_module = registry.resolve(implied)
                except Exception:  # noqa: BLE001
                    continue
                if by_module is not by_statement:
                    return None
                break
            return by_statement

    for implied in _from_itasca_module():
        try:
            return registry.resolve(implied)
        except Exception:  # noqa: BLE001
            continue

    # Nothing identified the product; a single registered backend is still
    # unambiguous, more than one is not.
    try:
        known = registry.list_backends()
    except Exception:  # noqa: BLE001
        return None
    return next(iter(known.values())) if len(known) == 1 else None
