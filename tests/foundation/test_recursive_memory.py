"""Saved context at the real borrowed-dispatch, review and nested-resume boundaries."""
import hashlib
import json

import pytest

from agent_rocko.harness_context import MEMORY_RECALL_INPUT_BYTES
from agent_rocko.harness_event_store import operation_stream_id
from agent_rocko.model_harness_runtime import ModelHarnessRuntimeError
from .test_capsule_memory import save
from .test_recursive_operation_request_identity import _governed_runtime, _arguments
from .test_model_harness_runtime import _session
from .test_orchestration_workflow import _Scenario
from .test_nested_workflow import _NestedScenario
from .test_orchestration_workflow_runtime import _stop, _clear


def _text(request):
    return '\n'.join(message.content for message in request.messages if message.role == 'user')


def test_borrowed_memory_is_frozen_for_restart_replay_and_identity(tmp_path):
    runtime, broker = _governed_runtime(tmp_path)
    captured = json.dumps({'schema_version': 1, 'instruction_authority': False,
        'records': [{'memory_id': 'fact', 'revision': 1, 'excerpt': 'FROZEN-CONTEXT'}]})
    args = _arguments('memory-operation')
    resource = runtime.recursive_resource_request(**args, owner_capsule_id='worker-one',
        submitted_at_ns=1000, additional_input_bytes=MEMORY_RECALL_INPUT_BYTES)
    receipt = broker.admit(resource, now_ns=1001).receipt
    assert receipt is not None
    try:
        result = runtime.execute_borrowed_role(_session(), **args, receipt=receipt, recall_memory=lambda: captured)
        assert not result.replayed and 'FROZEN-CONTEXT' in _text(runtime.worker.requests[0])
        saved = runtime.store.read_correlation(operation_stream_id(_session(), args['operation_id']), 'recursive-model/audit/1')
        assert next(e.payload['memory_context'] for e in saved if e.event_type == 'recursive.model.accepted') == captured
        restarted, _ = _governed_runtime(tmp_path)
        def forbidden(): raise AssertionError('Replay must not refresh memory')
        replay = restarted.execute_borrowed_role(_session(), **args, receipt=receipt, recall_memory=forbidden)
        assert replay.replayed and replay.result == result.result and not restarted.worker.requests
        with pytest.raises(ModelHarnessRuntimeError, match='identity conflicts'):
            restarted.execute_borrowed_role(_session(), **{**args, 'prompt': 'Changed assignment'}, receipt=receipt, recall_memory=forbidden)
    finally:
        broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
            owner_instance_id='worker-one', operation_id=args['operation_id'], now_ns=1005, reason='finished')
    assert not broker.active_leases()


@pytest.mark.parametrize('failure', ['denied', 'oversized'])
def test_recall_failure_does_not_start_provider_or_accept_input(tmp_path, failure):
    runtime, broker = _governed_runtime(tmp_path)
    args = _arguments('invalid-memory')
    resource = runtime.recursive_resource_request(**args, owner_capsule_id='worker-one', submitted_at_ns=1000)
    receipt = broker.admit(resource, now_ns=1001).receipt
    def invalid():
        if failure == 'denied': raise PermissionError('source revoked')
        return 'x' * 4097
    try:
        with pytest.raises((PermissionError, ValueError)):
            runtime.execute_borrowed_role(_session(), **args, receipt=receipt, recall_memory=invalid)
        assert not runtime.worker.requests
        assert not runtime.store.read_correlation(operation_stream_id(_session(), args['operation_id']), 'recursive-model/audit/1')
    finally:
        broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
            owner_instance_id='worker-one', operation_id=args['operation_id'], now_ns=1005, reason='finished')
    assert not broker.active_leases()


def test_workflow_workers_and_reviewers_receive_only_enabled_own_memory(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved', create_capsules=False)
    fabric = scenario.fabric
    save(fabric.memory, content='PRIVATE-PARENT', attributes={'recall_mode': 'pinned'})
    for spec in scenario.workloads:
        scope = spec['capsule_id']
        fabric.create_capsule(capsule_id=scope, parent_capsule_id='rocko', capsule_kind=spec['role'],
            origin='delegated', name=scope, objective='Scoped saved context', isolation_level='logical',
            project_ids=(), capability_ids=('history.read',) if spec['workload_id'] != 'wb' else (),
            can_create_children=False, max_descendant_depth=0, command_id='create-' + scope,
            model_route_ref='model-route:' + spec['role'])
        save(fabric.memory, capsule_id=scope, command_id='memory-' + scope,
            content='PRIVATE-' + scope, attributes={'recall_mode': 'pinned'})
    scenario.create()
    result = scenario.run()
    assert result['status'] == 'accepted'
    scenario.assert_persisted(result)
    for adapter in (scenario.worker, scenario.reviewer):
        for request, document in zip(adapter.requests, adapter.payloads):
            wid = document['assignment']['workload_id']
            text = _text(request)
            assert 'PRIVATE-PARENT' not in text
            for spec in scenario.workloads:
                marker = 'PRIVATE-' + spec['capsule_id']
                assert (marker in text) == (spec['workload_id'] == wid and wid != 'wb')
    assert not scenario.broker.active_leases()


def test_nested_parent_retains_captured_memory_after_source_edit(tmp_path):
    scenario = _NestedScenario(tmp_path, memory=True)
    save(scenario.fabric.memory, capsule_id='nested-parent', content='NESTED-MEMORY-ONE',
        attributes={'recall_mode': 'pinned'})
    original = scenario.worker.execute
    def edit_after_capture(request, **kwargs):
        if not scenario.calls['parent'] and not request.request_id.startswith('workflow-completion-'):
            save(scenario.fabric.memory, capsule_id='nested-parent', expected_revision=1,
                command_id='edit-parent-memory', content='NESTED-MEMORY-TWO')
        return original(request, **kwargs)
    scenario.worker.execute = edit_after_capture
    scenario.start()
    try:
        done = scenario.done()
        assert done['state'] == 'delivered', done
        assert scenario.calls['parent'] == scenario.calls['continuation'] == 1
        captured = [r for r in scenario.inputs if 'NESTED-MEMORY-ONE' in _text(r)]
        assert len(captured) == 2
        assert all('NESTED-MEMORY-TWO' not in _text(r) for r in captured)
    finally:
        _stop(scenario.runtime)
    _clear(scenario.broker)


def test_legacy_continuation_hash_and_accepted_attempt_never_gain_memory(tmp_path):
    from agent_rocko.workflow_completion_notice import WorkflowTaskContinuation
    value = dict(suspension_evidence_sha256='a'*64, original_request_sha256='b'*64,
        prompt='Original task', routing_phase='operation.repository-analysis.worker', max_output_tokens=64)
    canonical = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
    assert WorkflowTaskContinuation(**value).sha256() == hashlib.sha256(canonical.encode()).hexdigest()
    runtime, broker = _governed_runtime(tmp_path)
    args = _arguments('legacy-no-memory')
    resource = runtime.recursive_resource_request(**args, owner_capsule_id='worker-one', submitted_at_ns=1000)
    receipt = broker.admit(resource, now_ns=1001).receipt
    try:
        runtime.execute_borrowed_role(_session(), **args, receipt=receipt)
        def forbidden(): raise AssertionError('Do not add memory to a pre-existing accepted attempt')
        replay = runtime.execute_borrowed_role(_session(), **args, receipt=receipt, recall_memory=forbidden)
        assert replay.replayed and len(runtime.worker.requests) == 1
        assert 'Saved memory' not in _text(runtime.worker.requests[0])
    finally:
        broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
            owner_instance_id='worker-one', operation_id=args['operation_id'], now_ns=1005, reason='finished')
