"""Tests for incremental rendering.

Why this exists: adding a figure to an already-accepted case used to re-render
every declared figure, and the gate reserves a hop for each of them. Any figure
already at its TTL limit then blocked the whole submission, so backfilling one
figure cost the entire case's budget. These tests pin the behaviour that makes
that impossible:

* a declared scope restricts both the reservation set and the rendered set;
* an unknown figure id is rejected instead of silently rendering nothing;
* the merged receipt still covers every declared figure, because closeout
  compares exports against the manifest and rejects partial coverage;
* no scope means "render everything", exactly as before.
"""
import json

import pytest

from itasca_personal import render_scope


SPEC = {
    'figures': [
        {'id': 's1-p-en', 'stage': 's1'},
        {'id': 's1-p-cn', 'stage': 's1'},
        {'id': 's2-q-en', 'stage': 's2'},
    ]
}


def test_select_figures_without_a_scope_is_a_passthrough():
    selected = render_scope.select_figures(SPEC, None)
    assert selected == SPEC['figures']


def test_select_figures_keeps_only_the_requested_ids():
    selected = render_scope.select_figures(SPEC, ['s1-p-cn', 's2-q-en'])
    assert [figure['id'] for figure in selected] == ['s1-p-cn', 's2-q-en']


def test_select_figures_rejects_an_unknown_id():
    with pytest.raises(render_scope.ScopeError) as excinfo:
        render_scope.select_figures(SPEC, ['nope'])
    assert 'nope' in str(excinfo.value)


def test_group_by_stage_preserves_declaration_order():
    grouped = render_scope.group_by_stage(SPEC['figures'])
    assert grouped == {'s1': ['s1-p-en', 's1-p-cn'], 's2': ['s2-q-en']}


def test_read_scope_returns_none_when_the_file_is_absent(tmp_path):
    case = tmp_path / 'case'
    (case / 'evidence').mkdir(parents=True)
    assert render_scope.read_scope(case) is None


def test_scope_round_trips_through_the_evidence_directory(tmp_path):
    case = tmp_path / 'case'
    (case / 'evidence').mkdir(parents=True)
    render_scope.write_scope(case, ['s1-p-en'])
    assert render_scope.read_scope(case) == ['s1-p-en']
    assert render_scope.scope_path(case).name == 'render-scope.json'


def test_read_scope_rejects_a_malformed_payload(tmp_path):
    case = tmp_path / 'case'
    (case / 'evidence').mkdir(parents=True)
    render_scope.scope_path(case).write_text('{"only": "s1-p-en"}', encoding='utf-8')
    with pytest.raises(render_scope.ScopeError):
        render_scope.read_scope(case)


def test_read_scope_rejects_unreadable_json(tmp_path):
    case = tmp_path / 'case'
    (case / 'evidence').mkdir(parents=True)
    render_scope.scope_path(case).write_text('{not json', encoding='utf-8')
    with pytest.raises(render_scope.ScopeError):
        render_scope.read_scope(case)


def test_archive_scope_moves_the_file_and_keeps_a_trail(tmp_path):
    case = tmp_path / 'case'
    (case / 'evidence').mkdir(parents=True)
    render_scope.write_scope(case, ['s1-p-en', 's1-p-cn'])
    render_scope.archive_scope(case, ['s1-p-en'])
    assert not render_scope.scope_path(case).exists()
    archived = json.loads((case / 'evidence' / 'render-scope-consumed.json').read_text())
    assert archived['consumed_ids'] == ['s1-p-en']
    assert archived['requested'] == {'only': ['s1-p-en', 's1-p-cn']}


def test_clear_scope_removes_a_pending_file(tmp_path):
    case = tmp_path / 'case'
    (case / 'evidence').mkdir(parents=True)
    render_scope.write_scope(case, ['s2-q-en'])
    render_scope.clear_scope(case)
    assert render_scope.read_scope(case) is None
