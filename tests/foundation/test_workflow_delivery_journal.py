from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

import pytest

from agent_rocko.harness_event_store import HarnessEventStore, HarnessExecutionLeaseUnavailable
from agent_rocko.workflow_delivery_journal import (
    WorkflowContinuationExhausted, WorkflowContinuationLimits, WorkflowDeliveryJournal,
)
from .test_model_harness_runtime import _session


def _journal(tmp_path, **limits):
    store = HarnessEventStore(tmp_path / 'events.sqlite3')
    return WorkflowDeliveryJournal(store, _session(), clock=lambda: 1_000_000_000,
                                   limits=WorkflowContinuationLimits(**limits))


def _config(name='work'):
    return {'workflow_id': name, 'owner_capsule_id': 'rocko', 'assignment': 'bounded work'}


ORIGIN = {'kind': 'manual_workflow', 'command_id': 'user-task'}


def _enroll(journal, name='work', **origin):
    config = _config(name)
    config['completion_delivery'] = journal.reserve_workflow(config, **(origin or {'origin': ORIGIN}))
    return config


def test_replay_restart_and_changed_config(tmp_path):
    journal = _journal(tmp_path)
    config = _enroll(journal)
    root_id = config['completion_delivery']['root_id']
    journal.reserve_turn(config, 'notice')
    saved = journal.root(root_id)
    restarted = WorkflowDeliveryJournal(journal.store, journal.session, clock=journal.clock)
    assert _enroll(restarted) == config
    assert restarted.reserve_turn(config, 'notice') == saved
    assert restarted.root(root_id) == saved
    changed = deepcopy(config)
    changed['assignment'] = 'changed work'
    with pytest.raises(ValueError, match='differs'):
        restarted.reserve_turn(changed, 'notice')
    with pytest.raises(ValueError, match='identity changed'):
        restarted.reserve_turn(config, 'another-notice')


def test_reservation_before_creation_survives_restart_and_is_not_refunded(tmp_path):
    journal = _journal(tmp_path, max_workflows=1)
    intent = journal.reserve_workflow(_config(), origin=ORIGIN)
    restarted = WorkflowDeliveryJournal(journal.store, journal.session, clock=journal.clock)
    assert restarted.reserve_workflow(_config(), origin=ORIGIN) == intent
    with pytest.raises(WorkflowContinuationExhausted, match='workflow_limit'):
        restarted.reserve_workflow(_config('replacement'), root_id=intent['root_id'])


def test_successors_share_workflow_and_parent_turn_limits(tmp_path):
    journal = _journal(tmp_path, max_workflows=3, max_automatic_turns=2)
    first = _enroll(journal)
    root_id = first['completion_delivery']['root_id']
    second = _enroll(journal, 'successor', root_id=root_id)
    third = _enroll(journal, 'sibling', root_id=root_id)
    journal.reserve_turn(first, 'notice-one')
    journal.reserve_turn(second, 'notice-two')
    with pytest.raises(WorkflowContinuationExhausted, match='automatic_turn_limit'):
        journal.reserve_turn(third, 'notice-three')
    with pytest.raises(WorkflowContinuationExhausted, match='workflow_limit'):
        _enroll(journal, 'escape', root_id=root_id)
    assert len(journal.root(root_id)['turns']) == 2


def test_concurrent_siblings_cannot_overbook_last_slot(tmp_path):
    journal = _journal(tmp_path, max_workflows=2)
    first = _enroll(journal)
    root_id = first['completion_delivery']['root_id']

    def reserve(name):
        try:
            _enroll(journal, name, root_id=root_id)
            return 'reserved'
        except (HarnessExecutionLeaseUnavailable, WorkflowContinuationExhausted):
            return 'denied'

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(reserve, ['a', 'b', 'c', 'd']))
    assert outcomes.count('reserved') == 1
    assert len(journal.root(root_id)['workflows']) == 2


def test_expired_root_allows_only_identity_reconciliation(tmp_path):
    journal = _journal(tmp_path, lifetime_seconds=1)
    config = _enroll(journal)
    root_id = config['completion_delivery']['root_id']
    journal.clock = lambda: 2_000_000_000
    assert _enroll(journal) == config
    with pytest.raises(WorkflowContinuationExhausted, match='lifetime'):
        journal.reserve_turn(config, 'notice')
    with pytest.raises(WorkflowContinuationExhausted, match='lifetime'):
        _enroll(journal, 'late', root_id=root_id)


def test_unknown_root_cannot_be_minted_by_descendant(tmp_path):
    journal = _journal(tmp_path)
    with pytest.raises(ValueError, match='inherited.*missing'):
        journal.reserve_workflow(_config(), root_id='invented-root')
    with pytest.raises(ValueError, match='untrusted'):
        journal.reserve_workflow(_config(), origin={'kind': 'model_reply'})


def test_team_creation_uses_the_same_root_and_cannot_exceed_its_limit(tmp_path):
    journal = _journal(tmp_path, max_capsules=2)
    worker = {'capsule_id': 'worker', 'objective': 'bounded work'}
    journal.reserve_capsule(worker, origin=ORIGIN)
    journal.reserve_capsule(worker, origin=ORIGIN)
    config = _enroll(journal)
    root_id = config['completion_delivery']['root_id']
    journal.reserve_capsule({'capsule_id': 'reviewer'}, root_id=root_id)
    with pytest.raises(WorkflowContinuationExhausted, match='capsule_limit'):
        journal.reserve_capsule({'capsule_id': 'extra'}, root_id=root_id)
    with pytest.raises(ValueError, match='reservation changed'):
        journal.reserve_capsule({**worker, 'objective': 'other work'}, root_id=root_id)
    assert set(journal.root(root_id)['capsules']) == {'worker', 'reviewer'}


def test_delivery_receipts_are_bounded_idempotent_and_terminal(tmp_path):
    journal = _journal(tmp_path)
    pending = journal.update_delivery('work', 'notice', 'pending')
    assert journal.update_delivery('work', 'notice', 'pending') == pending
    deferred = journal.update_delivery('work', 'notice', 'deferred', reason='session_busy',
                                       deferrals=1, next_attempt_at_ns=3_000_000_000)
    assert deferred['revision'] == 2
    with pytest.raises(ValueError, match='request changed'):
        journal.update_delivery('work', 'other-notice', 'delivering')
    done = journal.update_delivery('work', 'notice', 'delivered')
    assert journal.delivery('work') == done
    with pytest.raises(ValueError, match='terminal'):
        journal.update_delivery('work', 'notice', 'delivering')


@pytest.mark.parametrize('limits', [dict(max_workflows=True), dict(max_workflows=65),
                                   dict(max_automatic_turns=0), dict(max_deferrals=65),
                                   dict(lifetime_seconds=86401)])
def test_limits_reject_unbounded_or_malformed_values(limits):
    with pytest.raises(ValueError):
        WorkflowContinuationLimits(**limits)
