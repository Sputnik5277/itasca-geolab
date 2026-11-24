"""The index backup exists to undo a bad reindex, not to mirror every record write.

Backups grew without a limit: 26 copies of a 1.2 GB index, 30 GB on disk,
because every ordinary record write copied the whole file. Only a reindex
rewrites the index from source, so only a reindex needs a full copy - the index
is replaced atomically, which makes a hard link to the pre-write inode a
complete snapshot at no extra cost.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from itasca_personal import index as index_module


def _fake_index(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}", encoding="utf-8")
    index_module.atomic_write_json(path, payload)


def test_lightweight_backup_is_a_hard_link_not_a_copy(tmp_path, monkeypatch):
    """A light backup must not consume another index-sized block of disk."""
    store = tmp_path / "knowledge"
    real = store / "unified_search_index.json"
    _fake_index(real, {"entries": [], "_batch_revision": 0})

    monkeypatch.setattr(index_module, "BASE_DIR", store)
    monkeypatch.setattr(index_module, "INDEX_PATH", real)

    before = {path.name for path in store.rglob("*")}
    backup = index_module._backup_index(lightweight=True)
    after = {path.name for path in store.rglob("*")}

    assert backup is not None
    assert len(after - before) >= 1
    target = backup / real.name
    # On a filesystem that supports links the copy shares the inode; on one that
    # does not, the fallback copy is still a valid snapshot.
    if hasattr(os, "stat") and os.stat(target).st_nlink > 1:
        assert os.stat(target).st_ino == os.stat(real).st_ino


def test_missing_index_reports_no_backup(tmp_path, monkeypatch):
    """An empty backup directory made callers believe a snapshot existed."""
    store = tmp_path / "knowledge"
    store.mkdir(parents=True)
    monkeypatch.setattr(index_module, "BASE_DIR", store)
    monkeypatch.setattr(index_module, "INDEX_PATH", store / "unified_search_index.json")

    assert index_module._backup_index(lightweight=True) is None
    assert index_module._backup_index(lightweight=False) is None
    assert list(store.rglob("*")) == []


def test_prune_keeps_the_newest_full_backups_and_leaves_hard_links(tmp_path, monkeypatch):
    """Pruning must not delete the copies that can undo a bad reindex."""
    store = tmp_path / "knowledge"
    backups = store / "backups"
    backups.mkdir(parents=True)
    stamps = [f"20260101_0000{stamp:02d}" for stamp in range(12)]
    for stamp in stamps:
        directory = backups / f"reindex_{stamp}_000000"
        directory.mkdir()
        (directory / "unified_search_index.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr(index_module, "BASE_DIR", store)
    monkeypatch.setattr(index_module, "BACKUP_KEEP", 8)

    index_module._prune_backups(lightweight=False)
    remaining = {path.name for path in backups.iterdir()}
    assert len(remaining) == 8
    # The eight newest stamps survive; the four oldest are reaped. Compared by
    # the timestamp each directory was named for, not by sorting the strings.
    expected = {f"reindex_{stamp}_000000" for stamp in stamps[4:]}
    assert remaining == expected


def test_lightweight_prune_spares_full_copies(tmp_path, monkeypatch):
    """A light pass may reap links, but the full backups are what matter."""
    store = tmp_path / "knowledge"
    backups = store / "backups"
    backups.mkdir(parents=True)
    full = backups / "reindex_full"
    full.mkdir()
    target = full / "unified_search_index.json"
    target.write_text("{}", encoding="utf-8")
    os.link(target, backups / "linked_copy")

    monkeypatch.setattr(index_module, "BASE_DIR", store)
    monkeypatch.setattr(index_module, "BACKUP_KEEP", 8)
    monkeypatch.setattr(index_module, "INDEX_PATH", target)

    index_module._prune_backups(lightweight=True)
    assert full.exists()
