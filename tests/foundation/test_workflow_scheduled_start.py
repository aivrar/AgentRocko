"""Delayed work uses the existing journal, queue, authority and resource owner."""

import time
import threading
from types import SimpleNamespace

import pytest

from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.orchestration_workflow_journal import validate_start_time
from agent_rocko.mediated_application_services import _typed_request
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _accepted, _clear, _stop, _until, APPROVED_COUNTS
from .test_orchestration_workflow_services import _registry, _invoke, _ok, _create, _context, MANAGE


def test_scheduled_restart_pause_and_single_execution(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    workflow = scenario.workflow_id
    start = time.time_ns() // 1_000_000 + 5_000
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1)
    restarted = None
    try:
        runtime.start()
        response = runtime.submit(workflow, 'scheduled-run', not_before_at_ms=start)
        assert response['runtime']['dispatch_status'] == 'scheduled'
        assert response['workflow']['not_before_at_ms'] == start
        assert not runtime._eligible(workflow)
        runtime._drive(workflow, scenario.controller._journal(workflow),
                       SimpleNamespace(wake=threading.Event()))
        # Direct controller execution cannot bypass the saved start either.
        assert scenario.run()['status'] == 'ready'
        assert not scenario.counts()
        assert runtime.snapshot()['active_workflows'] == []
        _clear(scenario.broker)
        runtime.control(workflow, 'pause', 'pause-schedule')
        _stop(runtime)
        # A single five-second deadline keeps all authorities on the real clock.
        # No model sleeps or clock monkeypatch can weaken lease validation.
        restarted = BoundedWorkflowRuntime(scenario.controller, max_active=1)
        restarted.start()
        _until(lambda: time.time_ns() // 1_000_000 >= start, timeout=8)
        assert not restarted._eligible(workflow)
        assert not scenario.counts()
        restarted.control(workflow, 'resume', 'resume-schedule')
        completion = _accepted(restarted, workflow)
        # Same request is still exactly idempotent after completion.
        restarted.submit(workflow, 'scheduled-run', not_before_at_ms=start)
        assert restarted.completion(workflow) == completion
        _stop(restarted)
        assert scenario.counts() == APPROVED_COUNTS
        assert len(scenario.controller._journal(workflow).snapshot()['run_requests']) == 1
        _clear(scenario.broker)
    finally:
        runtime.stop(timeout_seconds=10)
        if restarted:
            restarted.stop(timeout_seconds=10)


def test_scheduled_cancel_does_not_call_models_and_time_cannot_be_changed(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    workflow = scenario.workflow_id
    runtime = BoundedWorkflowRuntime(scenario.controller)
    start = time.time_ns() // 1_000_000 + 60_000
    try:
        runtime.start()
        runtime.submit(workflow, 'once', not_before_at_ms=start)
        for run_id, when in [('once', None), ('once', start + 1), ('other', None)]:
            with pytest.raises(ValueError, match='start time'):
                runtime.submit(workflow, run_id, not_before_at_ms=when)
        runtime.control(workflow, 'cancel', 'cancel-schedule')
        assert _until(lambda: runtime.completion(workflow))['status'] == 'cancelled'
        _stop(runtime)
        assert not scenario.counts()
        assert not scenario.controller._journal(workflow).snapshot()['rounds']
        _clear(scenario.broker)
    finally:
        runtime.stop(timeout_seconds=10)


def test_scheduled_api_preserves_parent_deadline_and_capsule_authority(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry = _registry(scenario, runtime)
    _ok(_invoke(registry, MANAGE, _create(scenario, notify_owner=True)))
    journal = scenario.controller._journal(scenario.workflow_id)
    deadline = runtime.nested.deadline(journal.snapshot()['config'])
    payload = {'action': 'run_workflow', 'workflow_id': scenario.workflow_id,
               'run_id': 'timed', 'not_before_at_ms': (deadline + 999_999) // 1_000_000}
    try:
        runtime.start()
        assert _invoke(registry, MANAGE, payload).status == 400
        assert not journal.snapshot()['run_requests']
        payload['not_before_at_ms'] = time.time_ns() // 1_000_000 + 60_000
        assert _invoke(registry, MANAGE, payload, _context(principal='capsule/workflow-wa')).status != 200
        assert not journal.snapshot()['run_requests']
        result = _ok(_invoke(registry, MANAGE, payload))
        assert result['dispatch']['state'] == 'scheduled'
        assert runtime.nested.deadline(journal.snapshot()['config']) == deadline
        _stop(runtime)
        assert not scenario.counts()
        _clear(scenario.broker)
    finally:
        runtime.stop(timeout_seconds=10)


@pytest.mark.parametrize('value', [True, 0, -1, 1.5, '1700000000000', 253402300800000])
def test_invalid_start_time_is_rejected(value):
    with pytest.raises(ValueError, match='epoch millisecond'):
        validate_start_time(value)


def test_scheduled_tool_is_optional_and_only_new_discovery_exposes_it():
    for version in range(1, 9):
        old = _typed_request('application.orchestrators.run_workflow', 'capsule/rocko', discovery_version=version)
        assert 'not_before_at_ms' not in old['schema']['properties']
    current = _typed_request('application.orchestrators.run_workflow', 'capsule/rocko', discovery_version=9)
    assert current['schema']['properties']['not_before_at_ms']['type'] == 'integer'
    assert current['schema']['required'] == ['workflow_id', 'run_id']
    assert current['effect'] == 'coordination'
