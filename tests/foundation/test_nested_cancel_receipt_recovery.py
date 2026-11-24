"""An invalid child delivery receipt cannot suppress the parent's saved stop."""
from threading import Event

import pytest

from agent_rocko.harness_event_store import HarnessEventSpec
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime, _digest
from .test_nested_workflow import _NestedScenario
from .test_orchestration_workflow_runtime import _until, _stop


def test_terminal_child_receipt_conflict_does_not_suppress_parent_native_stop(tmp_path, monkeypatch):
    scenario = _NestedScenario(tmp_path)
    complete = scenario.runtime._complete

    def delay_child_receipt(journal):
        if journal.snapshot()['workflow_id'] != 'child-workflow':
            return complete(journal)

    monkeypatch.setattr(scenario.runtime, '_complete', delay_child_receipt)
    try:
        scenario.start()
        _until(lambda: (scenario.controller._journal('child-workflow')._read() or {}).get('status') == 'accepted')
        _until(lambda: scenario.controller.read('child-workflow')['resource_status'] == 'clear')
    finally:
        _stop(scenario.runtime)
    parent = scenario.controller._journal('parent-workflow')
    child = scenario.controller._journal('child-workflow')
    operation_id = parent.snapshot()['rounds'][-1]['operation_id']
    assert scenario.fabric.operation(operation_id)['operation']['status'] not in {'completed', 'failed', 'cancelled'}
    assert scenario.runtime.completion('child-workflow') is None
    payload = scenario.runtime._completion_material(child)
    assert payload is not None
    payload['owner_capsule_id'] = 'foreign-owner'
    completion_operation, stream = scenario.runtime._completion_stream(child)
    scenario.runtime.store.append_command(command_id='workflow-completion-' + _digest('child-workflow'),
        command={'event_type': 'workflow.completion', 'payload': payload}, stream_id=stream,
        stream_kind='operation', session=scenario.controller.session, operation_id=completion_operation,
        correlation_id=child.operation_id, events=(HarnessEventSpec('workflow.completion', payload),))
    original = scenario.runtime.store.read_stream(stream)
    before_calls = scenario.calls.copy()
    parent.control('cancel', command_id='one-parent-stop')
    controller = OrchestrationWorkflowController(scenario.fabric)
    runtime = BoundedWorkflowRuntime(controller, max_active=1)
    observed = Event()
    original_control = scenario.fabric.control_operation

    def control(**kwargs):
        if kwargs['operation_id'] == operation_id:
            observed.set()
        return original_control(**kwargs)

    monkeypatch.setattr(scenario.fabric, 'control_operation', control)
    try:
        runtime.start()
        assert observed.wait(3), 'parent stop must be attempted despite its child receipt conflict'
        _until(lambda: scenario.fabric.operation(operation_id)['operation']['status'] == 'cancelled')
        with pytest.raises(ValueError, match='conflicting workflow completion'):
            runtime.completion('child-workflow')
        assert runtime.completion('parent-workflow') is None
        assert runtime.store.read_stream(stream) == original
        assert scenario.calls == before_calls
    finally:
        _stop(runtime)
