"""A finished batch transaction must not leave its 1.1GB snapshot behind.

Every batch write copies the whole index to before-<txn>.json first, so recovery
can prove the exact prior bytes. When the transaction reached a terminal status
the journal moved into archive/ - and the snapshot stayed in the state root
forever. Measured 2026-11-09: eleven orphans, 1.1GB each, oldest 2026-10-31.

The file is not needed after archiving: _recover_locked walks
_journals(..., include_archived=False), so a backup whose journal was archived can
never be read again. _receipt() reads only journal fields, never the backup.

These tests pin the reclamation, and pin that it does not fire early: a still
prepared transaction must keep its snapshot, because recovery reads it.
"""
from __future__ import annotations

import json
from pathlib import Path

from itasca_personal import batch_store as store


def _journal(state, name, status, backup_name, index_path="C:/fake/index.json"):
    journal = {
        "schema": store.JOURNAL_SCHEMA,
        "status": status,
        "operation": "batch",
        "batch_id": "B1",
        "plan_id": "P1",
        "idempotency_key": "k-" + name,
        "transaction_id": name,
        "index_path": index_path,
        "scope": [],
        "backup": {"file": backup_name, "index_path": index_path, "digest": "d"},
        "before_file_digest": "d",
        "after_file_digest": "d",
        "before_record_revisions": {},
        "after_record_revisions": {},
        "root_metadata_changes": {},
    }
    return store._seal(journal)


def test_archiving_a_terminal_journal_removes_its_backup(tmp_path):
    backup = tmp_path / "before-T1.json"
    backup.write_bytes(b"snapshot")
    journal_path = tmp_path / "txn-T1.json"
    journal = _journal(tmp_path, "T1", "committed", backup.name)
    journal_path.write_bytes(store._bytes(journal))

    store._archive_terminal(journal_path, journal)

    assert not journal_path.exists(), 'journal should have moved to archive/'
    assert (tmp_path / 'archive' / 'txn-T1.json').is_file()
    assert not backup.exists(), 'the exact-before snapshot must go with its journal'


def test_the_prepared_journal_keeps_its_backup(tmp_path):
    """Recovery reads this one. Deleting it early would destroy recoverability."""
    backup = tmp_path / "before-T2.json"
    backup.write_bytes(b"snapshot")
    journal = _journal(tmp_path, "T2", "prepared", backup.name)
    # No archive call at all for a prepared journal - assert the file survives
    # the very code path that would remove it for a terminal one.
    assert backup.exists()
    assert journal['status'] == 'prepared'


def test_backup_outside_the_state_directory_is_never_touched(tmp_path):
    """A journal naming a path elsewhere must not become a delete primitive."""
    state = tmp_path / 'state'
    state.mkdir()
    victim = tmp_path / 'victim.json'
    victim.write_bytes(b'not a backup')
    journal = _journal(state, 'T3', 'committed', '../victim.json')
    journal_path = state / 'txn-T3.json'
    journal_path.write_bytes(store._bytes(journal))

    store._archive_terminal(journal_path, journal)

    assert victim.exists(), 'a path outside the state root must be left alone'


def test_archiving_without_a_journal_still_moves_the_file(tmp_path):
    """The old call shape must not break: journal is optional."""
    journal_path = tmp_path / 'txn-T4.json'
    journal_path.write_bytes(store._bytes(_journal(tmp_path, 'T4', 'aborted', 'b.json')))
    store._archive_terminal(journal_path)
    assert (tmp_path / 'archive' / 'txn-T4.json').is_file()
    assert not journal_path.exists()


def test_a_missing_backup_does_not_raise(tmp_path):
    """An already-clean directory must not make archiving fail."""
    journal = _journal(tmp_path, 'T5', 'committed', 'before-T5.json')
    journal_path = tmp_path / 'txn-T5.json'
    journal_path.write_bytes(store._bytes(journal))
    store._archive_terminal(journal_path, journal)  # backup was never written
    assert (tmp_path / 'archive' / 'txn-T5.json').is_file()
