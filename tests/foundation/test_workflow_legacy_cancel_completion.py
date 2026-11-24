"""An old premature completion cannot suppress an already-authorized stop."""
from threading import Event
import time

import pytest

from agent_rocko.harness_event_store import HarnessEventSpec
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.orchestration_workflow_plan import make_context
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime, _digest
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _until, _stop


def prepared_stop(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    journal = scenario.controller._journal(scenario.workflow_id)
    config = journal.snapshot()['config']
    scenario.controller._prepare(journal, 0, config['original_workloads'], make_context(
        scenario.workflow_id, 0, config['original_workloads'], {}, [], context_version=config['context_version']))
    entry = journal.snapshot()['rounds'][0]
    assert scenario.controller._ensure_operation(journal, config, entry, None) is None
    journal.request_run('durable-run', command_id='one-run', requested_at_ns=time.time_ns())
    journal.control('cancel', command_id='one-stop')
    return scenario, journal, scenario.fabric._operation_authority(entry['operation_id'])


@pytest.mark.parametrize('foreign', [False, True])
def test_restart_settles_stop_without_rewriting_old_completion(tmp_path, monkeypatch, foreign):
    scenario, journal, authority = prepared_stop(tmp_path)
    controller = OrchestrationWorkflowController(scenario.fabric)
    runtime = BoundedWorkflowRuntime(controller, max_active=1)
    public = controller.read(scenario.workflow_id)
    payload = {'schema_version': 1, 'workflow_id': scenario.workflow_id,
        'owner_capsule_id': public['owner_capsule_id'], 'status': 'cancelled',
        'reason': public['reason'], 'current_operation_id': public['current_operation_id'],
        'round_count': len(public['rounds'])}
    if foreign:
        payload['owner_capsule_id'] = 'unrelated-owner'
    operation_id, stream_id = runtime._completion_stream(journal)
    runtime.store.append_command(command_id='workflow-completion-' + _digest(scenario.workflow_id),
        command={'event_type': 'workflow.completion', 'payload': payload},
        stream_id=stream_id, stream_kind='operation', session=controller.session,
        operation_id=operation_id, correlation_id=journal.operation_id,
        events=(HarnessEventSpec('workflow.completion', payload),))
    original = runtime.store.read_stream(stream_id)
    control = scenario.fabric.control_operation
    attempted, calls = Event(), []

    def observed_control(**kwargs):
        calls.append(dict(kwargs)); attempted.set()
        return control(**kwargs)

    monkeypatch.setattr(scenario.fabric, 'control_operation', observed_control)
    try:
        with authority.event_store.acquire_execution_lease(authority.stream_id):
            with pytest.raises(ValueError, match='conflicting workflow completion'):
                runtime.completion(scenario.workflow_id)
            runtime.start()
            assert attempted.wait(3), 'completion validation must not prevent exact pending-stop cleanup'
            assert controller.read(scenario.workflow_id)['status'] == 'stopping'
            assert not scenario.worker.requests and not scenario.reviewer.requests
        _until(lambda: scenario.fabric.operation(public['current_operation_id'])['operation']['status'] == 'cancelled')
        assert controller.read(scenario.workflow_id)['resource_status'] == 'clear'
        if foreign:
            with pytest.raises(ValueError, match='conflicting workflow completion'):
                runtime.completion(scenario.workflow_id)
        else:
            assert _until(lambda: runtime.completion(scenario.workflow_id)) == payload
        assert runtime.store.read_stream(stream_id) == original
        assert calls and all(call == calls[0] for call in calls)
        assert not scenario.worker.requests and not scenario.reviewer.requests
    finally:
        _stop(runtime)
    assert scenario.broker.snapshot()['active_count'] == 0


def test_permanent_contention_reports_cleanup_failure_without_false_completion(tmp_path, monkeypatch):
    scenario, journal, authority = prepared_stop(tmp_path)
    monkeypatch.setattr('agent_rocko.orchestration_workflow_runtime._DRAIN_TIMEOUT_SECONDS', .2)
    runtime = BoundedWorkflowRuntime(OrchestrationWorkflowController(scenario.fabric), max_active=1)
    try:
        with authority.event_store.acquire_execution_lease(authority.stream_id):
            runtime.start()
            _until(lambda: runtime.snapshot()['state'] == 'cleanup_required')
            assert runtime.completion(scenario.workflow_id) is None
            assert scenario.controller.read(scenario.workflow_id)['status'] == 'stopping'
            assert scenario.fabric.operation(journal.snapshot()['rounds'][0]['operation_id'])['operation']['status'] not in {
                'cancelled', 'completed', 'failed'}
            assert not scenario.worker.requests and not scenario.reviewer.requests
    finally:
        runtime.stop(5)
