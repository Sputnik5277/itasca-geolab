"""Gate-level tests for a scoped render.

The point of a scope is that the reserved hop set matches the work set. If the
gate still reserved every declared figure, a case whose other figures are already
at their TTL limit could never be backfilled, which is exactly the situation the
whole feature exists to fix. These tests exercise the real preflight, not a stub.
"""
import json
import sqlite3

import pytest

from itasca_personal import case_workflow as policy
from itasca_personal import render_scope


def _case(tmp_path, stage_count=2):
    work = tmp_path / 'work'
    work.mkdir()
    (tmp_path / 'evidence').mkdir()
    figures = []
    for index in range(stage_count):
        stage = 's%d' % index
        (work / (stage + '.sav')).write_bytes(('sav-%d' % index).encode())
        figures.append({'id': stage + '-p-en', 'stage': stage})
        figures.append({'id': stage + '-p-cn', 'stage': stage})
    return work, figures


def _manifest(tmp_path, monkeypatch, work, figures):
    render = tmp_path / 'render_probe.py'
    render.write_text('from itasca_personal import gui_diag_recipes\nrender_case()\n')
    # 'product' is mandatory: preflight refuses a case that does not declare which
    # engine it belongs to. The fixture is a pfc3d case served by the 9012 bridge.
    monkeypatch.setenv('ITASCA_MCP_BRIDGE_URL', 'http://127.0.0.1:9012')
    spec = {
        'probe': {
            'solve': str(tmp_path / 'solve_probe.py'),
            'render': str(render),
            'work': str(work),
            'product': 'pfc3d',
            'pinned': {str(render): policy.digest(render)},
            'figures': figures,
        }
    }
    manifest = tmp_path / 'entries.json'
    manifest.write_text(json.dumps(spec), encoding='utf-8')
    monkeypatch.setattr(policy, 'MANIFEST', manifest)
    monkeypatch.setattr(policy, 'STATE', tmp_path / 'ttl.sqlite3')
    return spec, render


def _reserve(render, consume=True):
    return policy.preflight(entry_script=str(render), reserve_hops=consume)


def _hops(tmp_path, figure):
    with sqlite3.connect(tmp_path / 'ttl.sqlite3') as db:
        row = db.execute(
            "SELECT hops FROM attempts WHERE case_id='probe' AND figure=?", (figure,)
        ).fetchone()
    return row[0] if row else 0


def test_preflight_without_scope_reserves_every_declared_figure(tmp_path, monkeypatch):
    work, figures = _case(tmp_path)
    _, render = _manifest(tmp_path, monkeypatch, work, figures)
    admission = _reserve(render, consume=False)
    assert admission['scope'] is None
    assert len(admission['reservations']) == len(figures)


def test_preflight_with_scope_reserves_only_the_scoped_figures(tmp_path, monkeypatch):
    work, figures = _case(tmp_path)
    _, render = _manifest(tmp_path, monkeypatch, work, figures)
    render_scope.write_scope(tmp_path, ['s0-p-en', 's1-p-cn'])
    admission = _reserve(render, consume=False)
    assert admission['scope'] == ['s0-p-en', 's1-p-cn']
    assert [row['figure'] for row in admission['reservations']] == ['s0-p-en', 's1-p-cn']


def test_preflight_rejects_an_unknown_scoped_id(tmp_path, monkeypatch):
    work, figures = _case(tmp_path)
    _, render = _manifest(tmp_path, monkeypatch, work, figures)
    render_scope.write_scope(tmp_path, ['does-not-exist'])
    with pytest.raises(render_scope.ScopeError):
        _reserve(render, consume=False)


def test_exhausted_out_of_scope_figure_does_not_block_a_scoped_render(tmp_path, monkeypatch):
    """The whole point: an out-of-scope figure at its limit must not block.

    Steps: spend both hops on one figure through scoped renders, then show that a
    full render is refused while a scoped render of a different figure proceeds.
    """
    work, figures = _case(tmp_path)
    _, render = _manifest(tmp_path, monkeypatch, work, figures)

    render_scope.write_scope(tmp_path, ['s0-p-cn'])
    _reserve(render, consume=True)
    _reserve(render, consume=True)
    assert _hops(tmp_path, 's0-p-cn') == 2
    assert _hops(tmp_path, 's1-p-en') == 0

    # A full render is refused, because the exhausted figure is in its set.
    render_scope.clear_scope(tmp_path)
    with pytest.raises(policy.WorkflowError) as full:
        _reserve(render, consume=True)
    assert 'third hop blocked' in str(full.value)

    # A scoped render of a still-fresh figure goes through.
    render_scope.write_scope(tmp_path, ['s1-p-en'])
    admission = _reserve(render, consume=True)
    assert [row['figure'] for row in admission['reservations']] == ['s1-p-en']
    assert _hops(tmp_path, 's1-p-en') == 1


def test_scoped_render_still_respects_its_own_figure_limit(tmp_path, monkeypatch):
    work, figures = _case(tmp_path)
    _, render = _manifest(tmp_path, monkeypatch, work, figures)
    render_scope.write_scope(tmp_path, ['s1-p-en'])
    _reserve(render, consume=True)
    _reserve(render, consume=True)
    with pytest.raises(policy.WorkflowError) as excinfo:
        _reserve(render, consume=True)
    assert 's1-p-en' in str(excinfo.value)


def test_inherited_exports_are_normalised_so_a_file_cannot_be_listed_twice():
    """A row inherited from another spelling must not be appended a second time.

    softbonded's receipt ended up with 64 entries for 54 PNGs: a repaired receipt
    carried the forward-slash spelling and the renderer appended the backslash
    spelling of the same file. String comparison saw two; Path.as_posix() sees one.
    """
    from itasca_personal.case_render import _export_key

    forward = 'D:/w/e/a.png'
    back = 'D:' + chr(92) + 'w' + chr(92) + 'e' + chr(92) + 'a.png'
    assert _export_key(forward) == _export_key(back)
    inherited = [_export_key(back)]
    target = _export_key(forward)
    assert target in inherited, 'the same file must not be appended twice'
