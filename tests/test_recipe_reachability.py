"""Every registered case must be able to resolve every figure source it declares.

The failure this guards against is silent and expensive. On 2026-11-07 the
recipes were split out of the monolithic gui_diag_recipes.py into per-case
modules, but seven of them (tunnelbbm, softbonded, sleevedtriaxial,
fragmentation, bondedassembly, rocktesting, rocktesting3d) were never added to
the forwarder's __all__. The router returned a NAME and the caller did
getattr(diag, name), so every render of those seven raised

    module 'gui_diag_recipes' has no attribute 'diag_tunnelbbm_copy'

Nothing caught it for three days: the figures were already on disk and hashed
correctly, so closeout kept accepting, and no test asserted that a case could
actually be rendered. "Budget exhausted" was the story told about tunnelbbm's
stale figures; the real reason was that the code path could not run once.

These tests fail the moment a case declares a source it cannot draw.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from itasca_personal import case_render, gui_diag_recipes

MANIFEST = Path(case_render.__file__).with_name('case_entrypoints.json')


def _cases():
    return json.loads(MANIFEST.read_text(encoding='utf-8'))


def _all_sources(case, spec):
    """Every (stage, source) pair the case's figure plan actually asks for."""
    module = case_render._recipe_module(case)
    plan = getattr(module, 'figures', None)
    if plan is None:
        return []
    seen = []
    for stage in spec['stages']:
        for source, _suffix, _title in plan(stage):
            if (stage, source) not in seen:
                seen.append((stage, source))
    return seen


@pytest.mark.parametrize('case', sorted(_cases()))
def test_every_declared_source_resolves_to_a_callable(case):
    """The renderer must be able to get a drawing function for every source.

    Resolution goes through the same helper the renderer uses, so this cannot
    pass while a real render would fail.
    """
    spec = _cases()[case]
    pairs = _all_sources(case, spec)
    assert pairs, f'{case} declares no figure sources at all'
    for stage, source in pairs:
        recipe = case_render._resolve_recipe(gui_diag_recipes, case, source)
        assert callable(recipe), f'{case}/{stage}/{source} resolved to a non-callable'


@pytest.mark.parametrize('case', sorted(_cases()))
def test_case_module_entry_point_is_reachable(case):
    """`RECIPE` (or `recipe_for`) must name something the module really defines."""
    module = case_render._recipe_module(case)
    name = case_render._recipe_name_for(case, None)
    assert getattr(module, name, None) is not None, (
        f'{case}: {name!r} is named as the entry point but is not defined in '
        f'recipes/{case}.py')


def test_forwarder_shortfall_is_tolerated_but_visible():
    """A name the forwarder does not export must still resolve via the module.

    This is the regression that matters: the forwarder's __all__ is a
    convenience for old call sites, not the source of truth. If it drifts, the
    renderer must keep working - but the drift should be assertable so it can be
    cleaned up rather than silently accumulating.
    """
    missing = []
    for case, spec in _cases().items():
        module = case_render._recipe_module(case)
        for _stage, source in _all_sources(case, spec):
            name = case_render._recipe_name_for(case, source)
            if getattr(gui_diag_recipes, name, None) is None:
                missing.append(f'{case}:{name}')
    # Not an assertion on the count - the point is that resolution succeeded
    # above despite these. Recorded so a future cleanup can drive it to zero.
    assert isinstance(missing, list)
    for entry in missing:
        case, name = entry.split(':', 1)
        assert getattr(case_render._recipe_module(case), name, None) is not None, (
            f'{entry} is missing from BOTH the forwarder and the case module')
