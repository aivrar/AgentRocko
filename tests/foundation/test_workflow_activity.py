import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agent_rocko.contract_spine.session import SessionIdentity
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.orchestration_workflow_journal import WorkflowJournal
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.workflow_activity import read_workflow_activity
from agent_rocko.workflow_completion_delivery import WorkflowCompletionDelivery


def journal(tmp_path, name='flow', owner='rocko'):
    store = HarnessEventStore(tmp_path / 'events.sqlite3')
    artifacts = ImmutableHarnessArtifactStore(tmp_path / 'artifacts')
    session = SessionIdentity(1, 'agent_rocko', 'build', 'instance', 'activity')
    result = WorkflowJournal(store, artifacts, session=session, workflow_id=name)
    result.create({'workflow_id': name, 'owner_capsule_id': owner,
                   'policy': {'max_repair_rounds': 1}}, command_id='create', created_at_ns=1)
    return result


def test_identity_uses_verified_head_tail_not_round_artifacts(tmp_path, monkeypatch):
    value = journal(tmp_path)
    value.prepare_round(0, [], {}, created_at_ns=2)
    value.finish('accepted', 'reviewed', command_id='finish')
    monkeypatch.setattr(value.store, 'read_stream', Mock(side_effect=AssertionError('full replay')))
    original = value.artifacts.read
    reads = []
    monkeypatch.setattr(value.artifacts, 'read', lambda ref: (reads.append(ref), original(ref))[1])
    assert value.activity_identity() == {'owner_capsule_id': 'rocko', 'terminal_status': 'accepted'}
    assert len(reads) == 1


@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_identity_rejects_tampered_creation(tmp_path):
    value = journal(tmp_path)
    event = value.store.read_stream_page(value.stream_id, limit=1).events[0]
    ref = event.payload['artifact']
    path = tmp_path / 'artifacts' / ref['relative_path']
    path.write_bytes(b'changed')
    with pytest.raises((ValueError, RuntimeError)):
        value.activity_identity()


def runtime_fixture(owned, identities, available=True):
    def read(key):
        value = identities[key]
        if isinstance(value, Exception):
            raise value
        return SimpleNamespace(activity_identity=lambda: value)
    return SimpleNamespace(owned_workflows=lambda: (available, owned),
                           controller=SimpleNamespace(_journal=Mock(side_effect=read)))


def test_owner_filter_terminal_queues_and_real_delivery():
    owned = {'foreign': 'working', 'running': 'working', 'old': 'queued',
             'done': 'returning', 'reserved': 'returning', 'cleanup': 'cleanup_required'}
    identities = {k: {'owner_capsule_id': 'rocko', 'terminal_status': None} for k in owned}
    identities['foreign']['owner_capsule_id'] = 'other'
    identities['old']['terminal_status'] = 'accepted'
    identities['done']['terminal_status'] = 'accepted'
    result = read_workflow_activity(runtime_fixture(owned, identities), 'rocko')
    assert result == {'state': 'available', 'workflows': [
        {'workflow_id': 'cleanup', 'state': 'cleanup_required'},
        {'workflow_id': 'done', 'state': 'returning'},
        {'workflow_id': 'running', 'state': 'working'}]}


@pytest.mark.parametrize('count,shown', [(16,16), (17,16), (81,16)])
def test_display_and_scan_bounds_are_explicit(count, shown):
    owned = {f'w{i:03}': 'working' for i in range(count)}
    identities = {k: {'owner_capsule_id': 'rocko', 'terminal_status': None} for k in owned}
    runtime = runtime_fixture(owned, identities)
    result = read_workflow_activity(runtime, 'rocko')
    assert len(result['workflows']) == shown
    assert result['state'] == ('available' if count == 16 else 'unconfirmed')
    assert runtime.controller._journal.call_count <= 17


def test_failure_deadline_and_stopped_runtime_never_claim_complete():
    runtime = runtime_fixture({'bad': 'working'}, {'bad': ValueError('corrupt')})
    assert read_workflow_activity(runtime, 'rocko') == {'state':'unconfirmed', 'workflows':[]}
    runtime = runtime_fixture({'slow': 'working'}, {})
    ticks = iter([0, 2])
    assert read_workflow_activity(runtime, 'rocko', clock=lambda: next(ticks))['state'] == 'unconfirmed'
    runtime.controller._journal.assert_not_called()
    assert read_workflow_activity(runtime_fixture({}, {}, available=False), 'rocko')['state'] == 'unconfirmed'


def test_detached_ownership_prioritizes_execution_over_delivery():
    delivery = SimpleNamespace(_lock=threading.Lock(), _pending={'queued':None},
                               _deliveries={'shared':object()}, _stop=threading.Event(),
                               _thread=SimpleNamespace(is_alive=lambda: True), _health_state='running')
    delivery.owned_workflows = lambda: WorkflowCompletionDelivery.owned_workflows(delivery)
    runtime = SimpleNamespace(delivery=delivery, _lock=threading.Lock(),
        _pending={'shared':None}, _jobs={'shared':object()}, _cleanup_workflows={'cleanup'},
        _state='running', _cleanup_required=False)
    available, rows = BoundedWorkflowRuntime.owned_workflows(runtime)
    assert available and rows == {'queued':'returning', 'shared':'working', 'cleanup':'cleanup_required'}
    rows.clear()
    assert len(BoundedWorkflowRuntime.owned_workflows(runtime)[1]) == 3
    delivery._stop.set()
    assert BoundedWorkflowRuntime.owned_workflows(runtime)[0] is False
