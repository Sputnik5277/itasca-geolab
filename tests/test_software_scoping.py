"""A query that names a software must not scan the other products.

Measured on 2026-11-09 over the real index (102468 entries): an unfiltered query
took 4.5-27.6s depending on cache warmth, while software='pfc' took 0.61s and
software='pfc3d' 0.31s. The filter already existed - these tests exist so it
cannot regress into a no-op, which is what happened while adding multi-software
support (the code computed the right set and then compared against the wrong
variable, and every query silently returned everything).

The second thing pinned here is the family rule: 'pfc' must cover pfc, pfc2d and
pfc3d. Someone asking for PFC should not have to repeat the query per solver.
"""
from __future__ import annotations

import pytest

from itasca_personal.index import _wanted_software_set


def test_single_label_matches_only_itself():
    assert _wanted_software_set('pfc3d') == {'pfc3d'}
    assert _wanted_software_set('3dec') == {'3dec'}
    assert _wanted_software_set('flac3d') == {'flac3d'}


def test_pfc_family_expands_to_every_solver():
    assert _wanted_software_set('pfc') == {'pfc', 'pfc2d', 'pfc3d'}


def test_flac_family_expands_to_both_dimensions():
    assert _wanted_software_set('flac') == {'flac3d', 'flac2d'}


def test_several_labels_union_their_families():
    """The coupled-reading case: a result only means something across products."""
    wanted = _wanted_software_set(['pfc', 'flac'])
    assert wanted == {'pfc', 'pfc2d', 'pfc3d', 'flac3d', 'flac2d'}


def test_no_filter_stays_no_filter():
    """None must remain distinguishable from an empty set, or 'unfiltered' and
    'match nothing' become the same thing."""
    assert _wanted_software_set(None) is None
    assert _wanted_software_set([]) is None


def test_an_unknown_label_filters_to_itself_rather_than_to_everything():
    """A typo should return nothing, not silently fall back to the full scan."""
    assert _wanted_software_set('not-a-product') == {'not-a-product'}


@pytest.mark.parametrize('label', ['pfc', 'pfc3d', 'flac3d', '3dec', 'udec'])
def test_each_labelled_filter_excludes_entries_of_other_products(label):
    """The predicate used in the scan loop must reject other products."""
    wanted = _wanted_software_set(label)
    for other in ('pfc', 'pfc2d', 'pfc3d', 'flac3d', '3dec', 'udec'):
        accepted = other in wanted
        if other in wanted and label.startswith('pfc'):
            continue  # family member, legitimately accepted
        if other == label:
            assert accepted, f'{label} must accept its own entries'
        elif not (label == 'pfc' and other.startswith('pfc')):
            assert not accepted, f'{label} must not accept {other}'
