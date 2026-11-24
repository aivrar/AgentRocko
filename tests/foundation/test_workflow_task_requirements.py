"""Original user constraints survive model omissions, repair and reconstruction."""
import json
import sqlite3

import pytest

from agent_rocko.harness_event_store import (
    HarnessEventSpec, HarnessEventStoreIntegrityError, session_stream_id,
)
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear


def create_from_user(scenario, runtime, prompt):
    capsule = scenario.fabric._chat_capsule('rocko')
    stream = session_stream_id(capsule.session)
    scenario.fabric.event_store.append_command(
        command_id='requirements-user', command={'prompt': prompt},
        stream_id=stream, stream_kind='session', session=capsule.session,
        operation_id=None, correlation_id='requirements-user',
        events=(HarnessEventSpec('chat.user.message', {'content': prompt}),))
    event = scenario.fabric.event_store.read_correlation(stream, 'requirements-user')[-1]
    origin = dict(kind='user_message', stream_id=stream, event_id=event.event_id,
                  event_hash=event.event_hash, capsule_id='rocko')
    scenario.controller.create(workflow_id=scenario.workflow_id, owner_capsule_id='rocko',
        workloads=scenario.workloads, policy={'max_workers': 2}, command_id='requirements-create',
        _continuation={'origin': origin})
    return origin


def test_original_requirement_reaches_workers_and_reviewers_after_reconstruction(tmp_path):
    scenario = _Scenario(tmp_path)
    runtime = BoundedWorkflowRuntime(scenario.controller)
    prompt = ('Parse h/m/s; invalid input must raise ValueError, never a generic Exception.\n'
              + 'Supplied code data: **status** `value` <inert> — exact bytes.\n' * 300)
    assert len(prompt) > 4096  # The assignment ceiling must not truncate the root request.
    assert all('ValueError' not in s['prompt'] for s in scenario.workloads)
    origin = create_from_user(scenario, runtime, prompt)
    rebuilt = OrchestrationWorkflowController(scenario.fabric)
    rebuilt.delivery_journal = runtime.delivery.journal
    result = scenario.run(controller=rebuilt)
    assert result['status'] == 'accepted', result
    documents = scenario.worker.payloads + scenario.reviewer.payloads
    assert documents and {d['round_index'] for d in documents} == {0, 1}
    for document in documents:
        original = document.get('original_request')
        assert original is not None, 'Host dropped the original task; model assignments omitted ValueError'
        assert original['content'] == prompt
        assert original['origin'] == origin
        assert 'ValueError' not in document['assignment']['prompt']
    _clear(scenario.broker)


def test_followup_inherits_root_requirements_without_rewriting_assignments(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    prompt = 'The complete root task includes required empty-input ValueError tests.'
    create_from_user(scenario, runtime, prompt)
    config = scenario.controller._journal(scenario.workflow_id).snapshot()['config']
    root = runtime.delivery.journal.validate_workflow(config)
    scenario.controller.create(workflow_id='requirements-followup', owner_capsule_id='rocko',
        workloads=scenario.workloads, policy={'max_workers': 2}, command_id='followup-create',
        _continuation={'root_id': root['root_id']})
    result = scenario.controller.run(workflow_id='requirements-followup', run_id='followup-run')
    assert result['status'] == 'accepted', result
    for document in scenario.worker.payloads + scenario.reviewer.payloads:
        assert document.get('original_request', {}).get('content') == prompt
    followup = scenario.controller._journal('requirements-followup').snapshot()['config']
    assert followup['original_workloads'] == scenario.workloads
    assert json.dumps(followup).count(prompt) == 0, 'Persist a shared artifact reference, not repeated task text'
    _clear(scenario.broker)


def test_legacy_user_workflow_retains_exact_config_on_duplicate_create(tmp_path, monkeypatch):
    import agent_rocko.orchestration_workflow as module
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    with monkeypatch.context() as legacy:
        legacy.setattr(module, 'bind_task_request', lambda *_args: None)
        origin = create_from_user(scenario, runtime, 'Legacy input: ValueError required.')
    before = scenario.controller._journal(scenario.workflow_id).snapshot()['config']
    assert 'original_request' not in before
    scenario.controller.create(workflow_id=scenario.workflow_id, owner_capsule_id='rocko',
        workloads=scenario.workloads, policy={'max_workers': 2}, command_id='requirements-create',
        _continuation={'origin': origin})
    assert scenario.controller._journal(scenario.workflow_id).snapshot()['config'] == before
    assert scenario.run()['status'] == 'accepted'
    assert all('original_request' not in d for d in scenario.worker.payloads + scenario.reviewer.payloads)
    _clear(scenario.broker)


@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_corrupt_task_artifact_blocks_before_work_and_is_not_recreated(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    create_from_user(scenario, runtime, 'Original ValueError constraint.')
    config = scenario.controller._journal(scenario.workflow_id).snapshot()['config']
    target = scenario.fabric.artifact_store.root / config['original_request']['artifact']['relative_path']
    target.write_bytes(b'corrupted task content')
    result = scenario.run()
    assert result['status'] == 'blocked', result
    assert 'artifact' in result['reason']
    assert not scenario.worker.payloads and not scenario.reviewer.payloads
    assert target.read_bytes() == b'corrupted task content'
    _clear(scenario.broker)


@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_missing_task_artifact_blocks_before_work_without_recreating_evidence(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    create_from_user(scenario, runtime, 'Original ValueError constraint.')
    config = scenario.controller._journal(scenario.workflow_id).snapshot()['config']
    target = scenario.fabric.artifact_store.root / config['original_request']['artifact']['relative_path']
    assert target.resolve().is_relative_to(tmp_path.resolve())
    target.unlink()
    result = scenario.run()
    assert result['status'] == 'blocked', result
    assert not scenario.worker.payloads and not scenario.reviewer.payloads
    assert not target.exists()
    _clear(scenario.broker)


def test_exact_event_lookup_is_scoped_and_checks_payload_integrity(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    origin = create_from_user(scenario, runtime, 'Canonical task bytes.')
    store = scenario.fabric.event_store
    with monkeypatch.context() as bounded:
        bounded.setattr(store, 'read_stream', lambda *_a, **_k: pytest.fail('must use indexed event lookup'))
        event = store.read_event(origin['stream_id'], origin['event_id'])
        assert event.event_hash == origin['event_hash']
        assert store.read_event(origin['stream_id'], 'missing-event') is None
        assert store.read_event('missing-stream', origin['event_id']) is None
    connection = sqlite3.connect(store.database_path)
    try:
        connection.execute('UPDATE harness_events SET payload_json=? WHERE event_id=?',
                           (b'{"content":"forged"}', origin['event_id']))
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(HarnessEventStoreIntegrityError):
        store.read_event(origin['stream_id'], origin['event_id'])
    _clear(scenario.broker)


@pytest.mark.parametrize('field,value', [('event_hash', '0' * 64), ('event_id', 'missing-event'),
                                      ('stream_id', 'missing-stream'), ('capsule_id', 'workflow-wa')])
def test_crossed_or_forged_origin_cannot_create_work(tmp_path, field, value):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    origin = create_from_user(scenario, runtime, 'Exact canonical origin.')
    with pytest.raises((ValueError, PermissionError, RuntimeError)):
        scenario.controller.create(workflow_id='forged-origin', owner_capsule_id='rocko',
            workloads=scenario.workloads, policy={}, command_id='forged-create',
            _continuation={'origin': {**origin, field: value}})
    assert scenario.controller._journal('forged-origin')._read() is None
    assert not scenario.worker.payloads and not scenario.reviewer.payloads
    _clear(scenario.broker)
