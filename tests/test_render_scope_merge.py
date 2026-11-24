"""Renderer-level tests for a scoped render.

A scoped render must leave a receipt that still covers every declared figure,
because closeout compares the export list against the manifest and rejects partial
coverage. That is what the carry-over logic is for, and it is what these tests pin.

The real ``granulometry`` recipe name is used (through a stand-in diag object),
so the router's own plumbing — manifest read, recipe import, RestoreOnly guard,
figure-id filtering — is exercised rather than simulated.
"""
import json
from pathlib import Path

import pytest

from itasca_personal import case_render as cr
from itasca_personal import render_scope
from itasca_personal.case_render import render_case


class _Engine:
    def __init__(self, cycle=7):
        self.commands = []
        self._cycle = cycle

    def command(self, text):
        self.commands.append(text)

    def cycle(self):
        return self._cycle


class _Diag:
    """Stand-in for gui_diag_recipes: only the name the router resolves matters."""

    def __init__(self):
        self.rendered = []

    def diag_granulometry_psd(self, it, source, target, title, out_png, chinese=True, stage=None):
        it.command("plot 'x' title text '%s'" % title)
        it.command("plot 'x' export bitmap filename '%s'" % out_png)
        self.rendered.append(out_png)


@pytest.fixture()
def granulometry_case(tmp_path, monkeypatch):
    """A one-stage, two-figure case built on the real granulometry recipe."""
    work = tmp_path / 'work'
    work.mkdir()
    (tmp_path / 'evidence').mkdir()
    (work / 'sample.sav').write_bytes(b'sample-sav')

    manifest = {
        'granulometry': {
            'stages': ['sample'],
            'figures': [
                {'id': 'sample-psd-en', 'stage': 'sample'},
                {'id': 'sample-psd-cn', 'stage': 'sample'},
            ],
        }
    }
    manifest_path = tmp_path / 'entrypoints.json'
    manifest_path.write_text(json.dumps(manifest), encoding='utf-8')

    real_path = cr.Path

    class Redirected(real_path):                     # noqa: N801 - mirrors pathlib
        def with_name(self, name):
            if name == 'case_entrypoints.json':
                return manifest_path
            return real_path.with_name(self, name)

    monkeypatch.setattr(cr, 'Path', Redirected)
    return tmp_path


def _receipt(case):
    return json.loads((case / 'evidence' / 'render-receipt.json').read_text(encoding='utf-8'))


def test_unscoped_render_exports_every_declared_figure(granulometry_case):
    case = granulometry_case
    diag = _Diag()
    render_case(_Engine(), diag, 'granulometry', case)
    receipt = _receipt(case)
    exports = [image for stage in receipt['stages'] for image in stage['exports']]
    assert len(exports) == 2
    assert receipt['status'] == 'completed'
    assert len(diag.rendered) == 2


def test_scoped_render_touches_only_the_scoped_figure_and_keeps_the_rest(granulometry_case):
    case = granulometry_case
    render_case(_Engine(), _Diag(), 'granulometry', case)
    before = _receipt(case)

    render_scope.write_scope(case, ['sample-psd-cn'])
    engine = _Engine()
    diag = _Diag()
    render_case(engine, diag, 'granulometry', case)

    exported = [c for c in engine.commands if 'export bitmap' in c]
    assert len(exported) == 1
    assert 'sample-psd-cn.png' in exported[0]
    assert len(diag.rendered) == 1

    after = _receipt(case)
    exports = [image for stage in after['stages'] for image in stage['exports']]
    assert len(exports) == 2
    assert before['stages'][0]['exports'] == after['stages'][0]['exports']


def test_scoped_render_archives_the_consumed_scope(granulometry_case):
    case = granulometry_case
    render_scope.write_scope(case, ['sample-psd-en'])
    render_case(_Engine(), _Diag(), 'granulometry', case)
    assert not render_scope.scope_path(case).exists()
    consumed = json.loads((case / 'evidence' / 'render-scope-consumed.json').read_text(encoding='utf-8'))
    assert consumed['requested'] == {'only': ['sample-psd-en']}
    assert consumed['consumed_ids'] == ['sample-psd-en']


def test_scoped_render_reports_state_unchanged(granulometry_case):
    case = granulometry_case
    render_scope.write_scope(case, ['sample-psd-en'])
    render_case(_Engine(), _Diag(), 'granulometry', case)
    receipt = _receipt(case)
    assert receipt['stages'][0]['state_unchanged'] is True
    assert receipt['stages'][0]['cycle_before'] == receipt['stages'][0]['cycle_after']
