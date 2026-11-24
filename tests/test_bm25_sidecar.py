"""The BM25 sidecar must be fast, self-invalidating and never fatal.

The unified index is 1.1 GB with 91,462 entries: json.load costs ~6 s and
BM25Index.build ~16 s, so every cold MCP process used to spend ~23 s before its
first search. The sidecar brings that to ~0.9 s.

The tests below use a tiny index, so they check the mechanics, not the timing.
"""
import json
import os
import pickle
from pathlib import Path

import pytest

from itasca_personal import bm25


def _entries():
    return [
        {'id': 'e1', 'title': '锚索着色', 'kind': 'note', 'search_text': 'contour grout-stress'},
        {'id': 'e2', 'title': 'uniaxial compression', 'kind': 'note', 'search_text': 'ucs peak'},
        {'id': 'e3', 'title': 'tunnel excavation', 'kind': 'note', 'search_text': 'excavate'},
    ]


@pytest.fixture
def index_file(tmp_path):
    path = tmp_path / 'unified_search_index.json'
    path.write_text(json.dumps({'entries': _entries()}), encoding='utf-8')
    return path


def _sidecar(path):
    return bm25._sidecar_path(path)


def _sidecar_signature(path):
    """The source signature the sidecar recorded when it was written."""
    with path.open('rb') as handle:
        return pickle.load(handle)['source_signature']


def test_first_load_builds_and_writes_the_sidecar(index_file):
    bm25.invalidate()
    built = bm25.load_index(index_file)
    assert built.entry_count == 3
    assert _sidecar(index_file).is_file(), 'cold load must persist the sidecar'


def test_second_load_hits_the_sidecar_without_parsing_json(index_file, monkeypatch):
    bm25.invalidate()
    bm25.load_index(index_file)                     # writes sidecar
    bm25.invalidate()                               # simulate a new process

    real_open = Path.open

    def forbidden(self, *args, **kwargs):
        if self.name == 'unified_search_index.json':
            raise AssertionError('sidecar hit must not re-read the JSON index')
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, 'open', forbidden)
    loaded = bm25.load_index(index_file)
    assert loaded.entry_count == 3


def test_sidecar_and_rebuild_score_identically(index_file):
    bm25.invalidate()
    rebuilt = bm25.load_index(index_file)
    bm25.invalidate()
    from_sidecar = bm25.load_index(index_file)
    assert from_sidecar.vocab_size == rebuilt.vocab_size
    assert from_sidecar.entry_count == rebuilt.entry_count
    assert from_sidecar.score('锚索着色') == rebuilt.score('锚索着色')


def test_touching_the_index_invalidates_the_sidecar(index_file):
    """A rewritten sidecar must be distinguishable from the stale one.

    Comparing st_mtime_ns is not a reliable signal on Windows: NTFS timestamps
    are coarse enough that a rebuild in the same tick lands on the same value,
    which made this test fail intermittently with 'assert A != A' (~1 run in 40)
    while nothing was wrong with the code under test. Read the source signature
    the sidecar records - that is the fact the invalidation actually depends on.
    """
    bm25.invalidate()
    bm25.load_index(index_file)
    old = _sidecar_signature(_sidecar(index_file))
    stat = index_file.stat()
    os.utime(index_file, (stat.st_atime, stat.st_mtime + 2))
    bm25.invalidate()
    bm25.load_index(index_file)                     # must rebuild + rewrite
    new = _sidecar_signature(_sidecar(index_file))
    assert new != old, 'rebuilt sidecar still carries the previous source signature'


def test_corrupt_sidecar_is_ignored_not_fatal(index_file):
    bm25.invalidate()
    bm25.load_index(index_file)
    _sidecar(index_file).write_bytes(b'not a pickle')
    bm25.invalidate()
    loaded = bm25.load_index(index_file)            # rebuilds, does not raise
    assert loaded.entry_count == 3


def test_sidecar_with_a_foreign_signature_is_ignored(index_file):
    bm25.invalidate()
    bm25.load_index(index_file)
    payload_path = _sidecar(index_file)
    with payload_path.open('rb') as handle:
        payload = pickle.load(handle)
    payload['source_signature'] = ('wrong', 'signature', 0, 0, 0)
    payload_path.write_bytes(pickle.dumps(payload, protocol=5))
    bm25.invalidate()
    loaded = bm25.load_index(index_file)
    assert loaded.entry_count == 3


def test_sidecar_with_an_old_version_is_ignored(index_file):
    bm25.invalidate()
    bm25.load_index(index_file)
    payload_path = _sidecar(index_file)
    with payload_path.open('rb') as handle:
        payload = pickle.load(handle)
    payload['version'] = bm25.SIDECAR_VERSION - 1
    payload_path.write_bytes(pickle.dumps(payload, protocol=5))
    bm25.invalidate()
    loaded = bm25.load_index(index_file)
    assert loaded.entry_count == 3


def test_sidecar_write_failure_does_not_break_the_query(index_file, monkeypatch):
    def boom(*args, **kwargs):
        raise OSError('disk full')

    monkeypatch.setattr(bm25, '_write_sidecar', boom)
    bm25.invalidate()
    built = bm25.load_index(index_file)
    assert built.entry_count == 3
