"""The parsed-document sidecar must be fast, self-invalidating and non-fatal."""
import json
import os
import pickle

import pytest

from itasca_personal import index as pidx


@pytest.fixture
def index_file(tmp_path, monkeypatch):
    path = tmp_path / 'unified_search_index.json'
    path.write_text(json.dumps({'entries': [{'id': 'e1', 'title': 'alpha'},
                                            {'id': 'e2', 'title': 'beta'}]}), encoding='utf-8')
    monkeypatch.setattr(pidx, 'INDEX_PATH', path)
    pidx._INDEX_CACHE['stamp'] = None
    pidx._INDEX_CACHE['document'] = None
    return path


def _sidecar(path):
    return path.with_name(path.name + pidx.DOCUMENT_SIDECAR_SUFFIX)


def _clear_memory():
    pidx._INDEX_CACHE['stamp'] = None
    pidx._INDEX_CACHE['document'] = None


def test_cold_load_parses_json_and_writes_the_sidecar(index_file):
    _clear_memory()
    doc = pidx.load_index()
    assert [e['id'] for e in doc['entries']] == ['e1', 'e2']
    assert _sidecar(index_file).is_file()


def test_warm_process_load_avoids_json(index_file, monkeypatch):
    _clear_memory()
    pidx.load_index()
    _clear_memory()

    real_open = type(index_file).open

    def forbidden(self, *args, **kwargs):
        if self.name == 'unified_search_index.json':
            raise AssertionError('sidecar hit must not re-parse the JSON')
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(type(index_file), 'open', forbidden)
    doc = pidx.load_index()
    assert [e['id'] for e in doc['entries']] == ['e1', 'e2']


def test_sidecar_and_json_produce_the_same_document(index_file):
    _clear_memory()
    from_json = pidx.load_index()
    _clear_memory()
    from_sidecar = pidx.load_index()
    assert from_json == from_sidecar


def test_touching_the_index_invalidates_the_sidecar(index_file):
    """The sidecar must record the index signature it was built from.

    Checking the recorded stamp, not the sidecar's own mtime: on Windows a
    rewrite can land in the same timestamp tick, which makes an mtime assertion
    flaky for the wrong reason.
    """
    _clear_memory()
    pidx.load_index()
    path = _sidecar(index_file)
    with path.open('rb') as handle:
        stale_stamp = tuple(pickle.load(handle)['source_stamp'])

    stat = index_file.stat()
    os.utime(index_file, (stat.st_atime, stat.st_mtime + 2))
    _clear_memory()
    pidx.load_index()

    with path.open('rb') as handle:
        fresh_stamp = tuple(pickle.load(handle)['source_stamp'])
    assert fresh_stamp != stale_stamp, 'the sidecar must be rebuilt for the new index'
    fresh = index_file.stat()
    assert fresh_stamp == (fresh.st_dev, fresh.st_ino, fresh.st_mtime_ns,
                           fresh.st_ctime_ns, fresh.st_size)


def test_corrupt_sidecar_falls_back_to_json(index_file):
    _clear_memory()
    pidx.load_index()
    _sidecar(index_file).write_bytes(b'garbage')
    _clear_memory()
    doc = pidx.load_index()
    assert len(doc['entries']) == 2


def test_sidecar_with_foreign_signature_is_ignored(index_file):
    _clear_memory()
    pidx.load_index()
    path = _sidecar(index_file)
    with path.open('rb') as handle:
        payload = pickle.load(handle)
    payload['source_stamp'] = (1, 2, 3, 4, 5)
    path.write_bytes(pickle.dumps(payload, protocol=5))
    _clear_memory()
    doc = pidx.load_index()
    assert len(doc['entries']) == 2


def test_sidecar_write_failure_does_not_break_the_load(index_file, monkeypatch):
    def boom(*args, **kwargs):
        raise OSError('read-only')

    monkeypatch.setattr(pidx, '_write_document_sidecar', boom)
    _clear_memory()
    doc = pidx.load_index()
    assert len(doc['entries']) == 2


def test_missing_index_still_returns_an_empty_document(tmp_path, monkeypatch):
    missing = tmp_path / 'nope.json'
    monkeypatch.setattr(pidx, 'INDEX_PATH', missing)
    _clear_memory()
    doc = pidx.load_index()
    assert doc['entries'] == []
    assert not _sidecar(missing).exists()
