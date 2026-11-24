"""The human-review gate must be a real gate, not a comment.

These tests exist because the previous ledger stopped at CANDIDATE: a machine
could write a lesson and nothing distinguished "noticed" from "approved".
"""
import json

import pytest

from itasca_personal import incident


@pytest.fixture
def ledger(tmp_path):
    return tmp_path / 'ledger.jsonl'


def _record(ledger, **over):
    payload = dict(case_id='probe', trigger_type='gui_command_syntax',
                   problem='color-options dropped color-by', machine_action='recorded the form')
    payload.update(over)
    return incident.record_incident(path=ledger, **payload)


def test_machine_lands_in_candidate_only(ledger):
    row = _record(ledger)
    assert row['status'] == 'CANDIDATE'
    assert row['review'] is None
    assert row['incident_id'].startswith('inc-')


def test_machine_cannot_self_promote(ledger):
    """record_incident has no state argument; that is the whole point."""
    row = _record(ledger)
    assert incident.current_state(row['incident_id'], ledger) == 'CANDIDATE'
    # There is no keyword to pass a state in.
    with pytest.raises(TypeError):
        incident.record_incident(case_id='x', trigger_type='t', problem='p',
                                 machine_action='a', status='ADOPTED', path=ledger)


def test_promote_requires_reviewer_and_decision(ledger):
    row = _record(ledger)
    with pytest.raises(incident.IncidentError, match='reviewer'):
        incident.promote(incident_id=row['incident_id'], state='ADOPTED',
                         reviewer='  ', decision='ok', evaluation_case='x', path=ledger)
    with pytest.raises(incident.IncidentError, match='decision'):
        incident.promote(incident_id=row['incident_id'], state='ADOPTED',
                         reviewer='lulu', decision='', evaluation_case='x', path=ledger)


def test_adopt_requires_an_evaluation_case(ledger):
    """'It looked reasonable' is not evidence."""
    row = _record(ledger)
    with pytest.raises(incident.IncidentError, match='evaluation_case'):
        incident.promote(incident_id=row['incident_id'], state='ADOPTED',
                         reviewer='lulu', decision='worth teaching', path=ledger)


def test_reviewed_then_adopted_is_allowed(ledger):
    row = _record(ledger)
    ident = row['incident_id']
    incident.promote(incident_id=ident, state='REVIEWED', reviewer='lulu',
                     decision='needs a narrower rule', path=ledger)
    assert incident.current_state(ident, ledger) == 'REVIEWED'
    incident.promote(incident_id=ident, state='ADOPTED', reviewer='lulu',
                     decision='narrowed and approved',
                     evaluation_case='tests/test_case_workflow.py::test_keyword_matrix', path=ledger)
    assert incident.current_state(ident, ledger) == 'ADOPTED'


def test_rejected_is_a_real_outcome(ledger):
    """A declined rule must be recorded, or the same bad idea returns."""
    row = _record(ledger)
    incident.promote(incident_id=row['incident_id'], state='REJECTED',
                     reviewer='lulu', decision='the engine already rejects this; no rule needed',
                     path=ledger)
    assert incident.current_state(row['incident_id'], ledger) == 'REJECTED'


def test_terminal_states_cannot_move(ledger):
    row = _record(ledger)
    ident = row['incident_id']
    incident.promote(incident_id=ident, state='REJECTED', reviewer='lulu',
                     decision='declined', path=ledger)
    with pytest.raises(incident.IncidentError, match='illegal transition'):
        incident.promote(incident_id=ident, state='ADOPTED', reviewer='lulu',
                         decision='changed my mind', evaluation_case='x', path=ledger)


def test_cannot_skip_straight_to_reviewed_from_nowhere(ledger):
    with pytest.raises(incident.IncidentError, match='unknown incident'):
        incident.promote(incident_id='inc-doesnotexist', state='ADOPTED',
                         reviewer='lulu', decision='x', evaluation_case='y', path=ledger)


def test_ledger_stays_append_only(ledger):
    """A promotion must not rewrite the original row."""
    row = _record(ledger)
    original = ledger.read_text(encoding='utf-8')
    incident.promote(incident_id=row['incident_id'], state='ADOPTED', reviewer='lulu',
                     decision='approved', evaluation_case='some::test', path=ledger)
    after = ledger.read_text(encoding='utf-8')
    assert after.startswith(original), 'the original line must be untouched'
    assert after.count('\n') == 2


def test_pending_review_surfaces_the_queue(ledger):
    a = _record(ledger, problem='first')
    b = _record(ledger, problem='second')
    incident.promote(incident_id=a['incident_id'], state='ADOPTED', reviewer='lulu',
                     decision='ok', evaluation_case='t::x', path=ledger)
    waiting = incident.pending_review(ledger)
    assert [r['incident_id'] for r in waiting] == [b['incident_id']]


def test_truncated_tail_does_not_break_reads(ledger):
    row = _record(ledger)
    with ledger.open('a', encoding='utf-8') as stream:
        stream.write('{"incident_id": "inc-broken", "status":')  # truncated
    assert incident.current_state(row['incident_id'], ledger) == 'CANDIDATE'


def test_legacy_writer_cannot_forge_a_promotion(ledger, monkeypatch):
    """The old signature accepted any status; that hole is closed."""
    from itasca_personal import gui_diag_recipes as diag
    monkeypatch.setattr(incident, 'LEDGER_PATH', ledger)
    with pytest.raises(ValueError, match='CANDIDATE'):
        diag.log_evolution_event('probe', 't', 1, 'p', 'a', status='ADOPTED')


def test_legacy_writer_delegates_to_the_lifecycle(ledger, monkeypatch):
    from itasca_personal import gui_diag_recipes as diag
    monkeypatch.setattr(incident, 'LEDGER_PATH', ledger)
    row = diag.log_evolution_event('probe', 'gui_command_syntax', 2,
                                   'color-options dropped color-by', 'recorded')
    assert row['status'] == 'CANDIDATE'
    assert row['incident_id'].startswith('inc-')
    assert incident.current_state(row['incident_id'], ledger) == 'CANDIDATE'
