"""Inbox inputs retain reviewed workflow authority across interruption and races."""
import time
import pytest

from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.workflow_inbox import validate_inbox
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _until, _clear, _stop, APPROVED_COUNTS


def setup(tmp_path, *, count=2):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1)
    scenario.fabric.grant_visibility(grant_id='inbox-sender', subject_capsule_id='rocko',
        grantee_kind='capsule', grantee_id='workflow-wa', scope_kind='capsule', scope_id='rocko',
        permissions=('send_messages',), expires_at_ns=None, command_id='inbox-grant')
    create(scenario, count=count)
    return scenario, runtime


def create(scenario, *, count=2, workflow_id=None):
    workflow_id = workflow_id or scenario.workflow_id
    return scenario.controller.create(workflow_id=workflow_id, owner_capsule_id='rocko',
        workloads=scenario.workloads, policy={'max_workers': 2}, command_id='create-' + workflow_id,
        repeat={'count': count, 'interval_seconds': 1, 'inbox': {
            'sender_capsule_id': 'workflow-wa', 'message_types': ['assignment'], 'after_sequence': 0}},
        _continuation={'origin': {'kind': 'manual_workflow', 'command_id': 'task-' + workflow_id}})


def message(scenario, name, *, kind='assignment', deadline=None):
    scenario.fabric.enqueue_message(message_id=name, sender_capsule_id='workflow-wa', recipient_capsule_id='rocko',
        message_type=kind, visibility='private', payload={'content': 'Input ' + name},
        deadline_at_ns=deadline, command_id='send-' + name)


def intent(scenario, workflow_id=None):
    journal = scenario.controller._journal(workflow_id or scenario.workflow_id)
    journal.request_run('run', command_id='run', requested_at_ns=time.time_ns())
    return journal


def test_two_inputs_get_separate_reviewed_runs_with_original_limits(tmp_path, monkeypatch):
    scenario, runtime = setup(tmp_path)
    message(scenario, 'one'); message(scenario, 'two')
    monkeypatch.setattr(runtime.delivery, 'start', lambda: None)
    try:
        runtime.start(); runtime.submit(scenario.workflow_id, 'run')
        result = _until(lambda: runtime.completion(scenario.workflow_id), timeout=20)
        assert result['status'] == 'accepted', (result, runtime.snapshot())
        _stop(runtime)
        assert scenario.counts() == APPROVED_COUNTS + APPROVED_COUNTS
        state = scenario.controller._journal(scenario.workflow_id).snapshot()
        assert [item['message']['message_id'] for item in state['inbox_inputs']] == ['one', 'two']
        for adapter in (scenario.worker, scenario.reviewer):
            assert {item['inbox_input']['message']['message_id'] for item in adapter.payloads} == {'one', 'two'}
            originals = {item['workload_id']: item for item in scenario.workloads}
            assert all(item['assignment'] == originals[item['assignment']['workload_id']] for item in adapter.payloads)
        assert all(item['original_workloads'] == scenario.workloads for item in scenario.reviewer.payloads)
        root = runtime.delivery.journal.validate_workflow(state['config'])
        assert len(root['workflows']) == 3
        assert scenario.controller.read(scenario.workflow_id)['repeat']['completed'] == 2
        mailbox = next(box for box in scenario.fabric.agent_graph.snapshot().mailboxes if box.owner_agent_id == 'rocko')
        assert [item.state for item in mailbox.messages if item.message_id in {'one', 'two'}] == ['acknowledged'] * 2
        _clear(scenario.broker)
    finally:
        runtime.stop(timeout_seconds=10)


@pytest.mark.parametrize('after', ['selection', 'delivered', 'acknowledged'])
def test_capture_recovers_each_interruption_without_duplicate_input(tmp_path, monkeypatch, after):
    scenario, runtime = setup(tmp_path, count=1)
    message(scenario, 'once'); journal = intent(scenario)
    inbox = runtime.repetitions.inbox
    transition = inbox._transition
    hit = []
    def interrupted(state, selected, target):
        if after == 'selection' and not hit:
            hit.append(target); raise RuntimeError('power interrupted')
        transition(state, selected, target)
        if target == after and not hit:
            hit.append(target); raise RuntimeError('power interrupted')
    monkeypatch.setattr(inbox, '_transition', interrupted)
    with pytest.raises(RuntimeError, match='power interrupted'):
        inbox.capture(journal, 1)
    restarted = BoundedWorkflowRuntime(scenario.controller, max_active=1)
    captured = restarted.repetitions.inbox.capture(journal, 1)
    assert captured == journal.snapshot()['inbox_inputs'][0]
    assert len(journal.snapshot()['inbox_inputs']) == 1
    assert restarted.repetitions.inbox.capture(journal, 1) == captured
    events = scenario.fabric.event_store.read_stream(scenario.fabric.agent_graph.stream_id)
    transitions = [event for event in events if event.event_type == 'agent_graph.mailbox_message_transitioned']
    assert [event.payload['state'] for event in transitions] == ['delivered', 'acknowledged']
    assert not scenario.counts(); _clear(scenario.broker)


def test_consumers_cannot_reuse_one_message_and_filters_skip_nonwork(tmp_path):
    scenario, runtime = setup(tmp_path, count=1)
    create(scenario, count=1, workflow_id='second-consumer')
    first = intent(scenario); second = intent(scenario, 'second-consumer')
    message(scenario, 'status-only', kind='status')
    message(scenario, 'one')
    assert runtime.repetitions.inbox.capture(first, 1)['message']['message_id'] == 'one'
    assert runtime.repetitions.inbox.capture(second, 1) is None
    assert not second.snapshot().get('inbox_inputs')
    assert not scenario.counts(); _clear(scenario.broker)


def test_waiting_pause_restart_cancel_holds_no_resources(tmp_path, monkeypatch):
    scenario, runtime = setup(tmp_path, count=1)
    monkeypatch.setattr(runtime.delivery, 'start', lambda: None)
    try:
        runtime.start(); runtime.submit(scenario.workflow_id, 'run')
        assert not runtime._eligible(scenario.workflow_id)
        runtime.control(scenario.workflow_id, 'pause', 'pause')
        _stop(runtime)
        message(scenario, 'late')
        restarted = BoundedWorkflowRuntime(scenario.controller, max_active=1)
        monkeypatch.setattr(restarted.delivery, 'start', lambda: None)
        try:
            restarted.start()
            assert not restarted._eligible(scenario.workflow_id)
            restarted.control(scenario.workflow_id, 'cancel', 'cancel')
            assert _until(lambda: restarted.completion(scenario.workflow_id))['status'] == 'cancelled'
            _stop(restarted)
            assert not scenario.counts(); _clear(scenario.broker)
        finally:
            restarted.stop(timeout_seconds=10)
    finally:
        runtime.stop(timeout_seconds=10)


@pytest.mark.parametrize('change', [{'message_types': ['control']}, {'message_types': []},
    {'message_types': ['assignment', 'assignment']}, {'after_sequence': True}, {'sender_capsule_id': '*'}])
def test_inbox_requires_explicit_bounded_filter(change):
    with pytest.raises(ValueError):
        validate_inbox({'sender_capsule_id': 'workflow-wa', 'message_types': ['assignment'], 'after_sequence': 0, **change})


@pytest.mark.parametrize('reason', ['revoked', 'context'])
def test_late_denial_blocks_before_provider_and_retains_input_evidence(tmp_path, monkeypatch, reason):
    scenario, runtime = setup(tmp_path, count=1)
    message(scenario, 'held')
    if reason == 'revoked':
        scenario.fabric.revoke_visibility(grant_id='inbox-sender', command_id='revoke-sender')
    else:
        scenario.worker.context_tokens = 512
    monkeypatch.setattr(runtime.delivery, 'start', lambda: None)
    try:
        runtime.start(); runtime.submit(scenario.workflow_id, 'run')
        result = _until(lambda: runtime.completion(scenario.workflow_id))
        assert result['status'] == 'blocked', (result, runtime.snapshot())
        assert result['reason'].startswith('series_input_unavailable:')
        _stop(runtime)
        assert not scenario.counts(); _clear(scenario.broker)
        state = scenario.controller._journal(scenario.workflow_id).snapshot()
        assert len(state.get('inbox_inputs', [])) == (0 if reason == 'revoked' else 1)
    finally:
        runtime.stop(timeout_seconds=10)


def test_inbox_discovery_is_versioned_and_create_requires_sender_grant(tmp_path):
    from agent_rocko.mediated_application_services import _typed_request
    scenario = _Scenario(tmp_path, mode='approved')
    BoundedWorkflowRuntime(scenario.controller)
    with pytest.raises(PermissionError):
        create(scenario, count=1)
    assert scenario.controller._journal(scenario.workflow_id)._read() is None
    for version in (17, 18):
        schema = _typed_request('application.orchestrators.create_workflow', discovery_version=version)['schema']
        assert 'inbox' not in schema['properties']['repeat']['properties']
    schema = _typed_request('application.orchestrators.create_workflow', discovery_version=19)['schema']
    assert schema['properties']['repeat']['properties']['count']['minimum'] == 1
    assert 'inbox' in schema['properties']['repeat']['properties']


def test_inbox_create_through_application_service_keeps_exact_policy(tmp_path):
    from .test_orchestration_workflow_services import _registry, _invoke, _ok, _create, _plain, MANAGE
    scenario, runtime = setup(tmp_path, count=1)
    policy = scenario.controller._journal(scenario.workflow_id).snapshot()['config']['repeat']
    payload = _create(scenario, workflow_id='api-inbox', notify_owner=True, repeat=policy)
    registry = _registry(scenario, runtime)
    result = _ok(_invoke(registry, MANAGE, payload))
    assert _plain(result['workflow']['repeat']) == {**policy, 'completed': 0, 'next_at_ms': None, 'runs': [], 'inputs': []}
    assert not result['workflow']['has_run_request']
    assert not scenario.counts(); _clear(scenario.broker)
