"""Production checkpoints share existing workflow root limits and expiry."""
import pytest

from agent_rocko.workflow_delivery_journal import WorkflowContinuationExhausted
from .test_workflow_delivery_journal import _journal, _enroll, ORIGIN

IDENTITY = dict(production_id='story', owner_capsule_id='rocko', request_sha256='a'*64)


def test_production_and_workflow_share_count_and_turn_limits_without_new_root(tmp_path):
    journal = _journal(tmp_path, max_workflows=2, max_automatic_turns=2)
    workflow = _enroll(journal)
    intent = journal.reserve_production(IDENTITY, root_id=workflow['completion_delivery']['root_id'])
    with pytest.raises(WorkflowContinuationExhausted, match='descendant_workflow_limit'):
        journal.reserve_production({**IDENTITY, 'production_id':'another'}, root_id=intent['root_id'])
    journal.reserve_turn(workflow, 'workflow-notice')
    first = journal.reserve_production_turn(IDENTITY, intent, 'occurrence-one', 'stage-one')
    assert journal.reserve_production_turn(IDENTITY, intent, 'occurrence-one', 'stage-one') == first
    with pytest.raises(WorkflowContinuationExhausted, match='automatic_turn_limit'):
        journal.reserve_production_turn(IDENTITY, intent, 'occurrence-two', 'stage-two')
    with pytest.raises(ValueError, match='turn changed'):
        journal.reserve_production_turn(IDENTITY, intent, 'occurrence-one', 'different-request')


def test_original_expiry_and_binding_survive_reopen_and_changed_reservations(tmp_path):
    journal = _journal(tmp_path, lifetime_seconds=1)
    intent = journal.reserve_production(IDENTITY, origin=ORIGIN)
    original = journal.root(intent['root_id'])
    with pytest.raises(ValueError, match='reservation changed'):
        journal.reserve_production({**IDENTITY, 'request_sha256':'b'*64}, root_id=intent['root_id'])
    journal.clock = lambda: original['expires_at_ns']
    assert journal.reserve_production(IDENTITY, root_id=intent['root_id']) == intent
    with pytest.raises(WorkflowContinuationExhausted, match='lifetime_exhausted'):
        journal.reserve_production_turn(IDENTITY, intent, 'occurrence', 'notice')
    assert journal.root(intent['root_id'])['expires_at_ns'] == original['expires_at_ns']
