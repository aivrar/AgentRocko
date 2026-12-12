"""Owned completion recovery for cancellation without native run intent."""

import threading
from collections import Counter

from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import (
    _until, _stop, _clear, _completion_events,
)


def _assert_no_execution(scenario):
    state = scenario.controller._journal(scenario.workflow_id).snapshot()
    assert not state['run_requests']
    assert state['rounds'] == []
    assert scenario.counts() == Counter()
    _clear(scenario.broker)
    return state


def _cancelled_completion(runtime, scenario):
    completion = _until(lambda: runtime.completion(scenario.workflow_id))
    assert completion == {
        'schema_version': 1,
        'workflow_id': scenario.workflow_id,
        'owner_capsule_id': 'rocko',
        'status': 'cancelled',
        'reason': 'user_cancelled',
        'current_operation_id': None,
        'round_count': 0,
    }
    events = _completion_events(runtime, scenario.workflow_id)
    assert len(events) == 1
    assert events[0].payload == completion
    assert _assert_no_execution(scenario)['status'] == 'cancelled'
    return completion


def test_pre_run_cancel_active_runtime_completes_without_execution(tmp_path):
    scenario = _Scenario(tmp_path)
    scenario.create()
    runtime = BoundedWorkflowRuntime(scenario.controller)
    try:
        runtime.start()
        runtime.control(scenario.workflow_id, 'cancel', 'cancel-before-run')
        _cancelled_completion(runtime, scenario)
    finally:
        _stop(runtime)
    _assert_no_execution(scenario)


def test_pre_run_cancel_dormant_runtime_recovers_and_duplicate_is_immutable(tmp_path):
    scenario = _Scenario(tmp_path)
    scenario.create()
    dormant = BoundedWorkflowRuntime(scenario.controller)
    dormant.control(scenario.workflow_id, 'cancel', 'dormant-cancel')
    assert dormant.completion(scenario.workflow_id) is None
    assert _assert_no_execution(scenario)['status'] == 'cancelled'

    runtime = BoundedWorkflowRuntime(scenario.controller)
    try:
        runtime.start()
        expected = _cancelled_completion(runtime, scenario)
        before = _completion_events(runtime, scenario.workflow_id)
        runtime.control(scenario.workflow_id, 'cancel', 'dormant-cancel')
        runtime.control(scenario.workflow_id, 'cancel', 'duplicate-cancel')
        assert runtime.completion(scenario.workflow_id) == expected
    finally:
        _stop(runtime)

    restarted = BoundedWorkflowRuntime(scenario.controller)
    try:
        restarted.start()
        assert _cancelled_completion(restarted, scenario) == expected
    finally:
        _stop(restarted)
    assert _completion_events(restarted, scenario.workflow_id) == before
    _assert_no_execution(scenario)


def test_pre_run_pause_resume_discovery_never_executes_or_completes(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path)
    scenario.create()
    dormant = BoundedWorkflowRuntime(scenario.controller)
    dormant.control(scenario.workflow_id, 'pause', 'pause-before-run')
    assert scenario.controller.read(scenario.workflow_id)['status'] == 'paused'
    assert dormant.completion(scenario.workflow_id) is None
    dormant.control(scenario.workflow_id, 'resume', 'resume-before-run')

    runtime = BoundedWorkflowRuntime(scenario.controller)
    scanned = threading.Event()
    directory_page = runtime._directory_page

    def observe_page(after_stream_id, limit, required_event_type, **kwargs):
        page = directory_page(after_stream_id, limit, required_event_type, **kwargs)
        if required_event_type == 'workflow.control':
            assert any(item['workflow_id'] == scenario.workflow_id for item in page['items'])
            scanned.set()
        return page

    monkeypatch.setattr(runtime, '_directory_page', observe_page)
    try:
        runtime.start()
        _until(scanned.is_set)
        assert runtime._eligible(scenario.workflow_id) is False
        assert runtime.completion(scenario.workflow_id) is None
    finally:
        _stop(runtime)
    state = _assert_no_execution(scenario)
    assert state['status'] == 'ready'
    assert state['desired_control'] == 'active'
    assert not _completion_events(runtime, scenario.workflow_id)


def test_pre_run_cancel_completion_append_failure_recovers_on_restart(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path)
    scenario.create()
    runtime = BoundedWorkflowRuntime(scenario.controller)
    failed = threading.Event()
    append_command = runtime.store.append_command

    def reject_completion(**kwargs):
        if kwargs['command'].get('event_type') == 'workflow.completion':
            failed.set()
            raise OSError('controlled completion append failure')
        return append_command(**kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(runtime.store, 'append_command', reject_completion)
        try:
            runtime.start()
            runtime.control(scenario.workflow_id, 'cancel', 'cancel-append-failure')
            _until(failed.is_set)
        finally:
            _stop(runtime)
        assert runtime.completion(scenario.workflow_id) is None
        assert not _completion_events(runtime, scenario.workflow_id)
        assert _assert_no_execution(scenario)['status'] == 'cancelled'

    restarted = BoundedWorkflowRuntime(scenario.controller)
    try:
        restarted.start()
        _cancelled_completion(restarted, scenario)
    finally:
        _stop(restarted)
    _assert_no_execution(scenario)
