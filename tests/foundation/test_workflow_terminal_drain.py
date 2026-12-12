"""Terminal cancellation waits for its real supervisor before publishing completion."""
import json
import threading
import time

import pytest

from agent_rocko import orchestration_workflow_runtime as runtime_module
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import (
    _block_worker, _clear, _completion_events, _requested, _until,
)


@pytest.mark.parametrize('deadline', [False, True])
def test_terminal_drain_delivers_once_without_restarting_work(
    tmp_path, monkeypatch, deadline,
):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    runtime = BoundedWorkflowRuntime(scenario.controller)
    entered, release, calls = _block_worker(monkeypatch, scenario)
    draining_wait = threading.Event()
    real_job = runtime_module._Job

    class Wake(threading.Event):
        def wait(self, timeout=None):
            public = scenario.controller.read(scenario.workflow_id)
            if (public['rounds'] and
                    public['rounds'][-1]['supervisor_status'] in {'draining', 'busy'}):
                draining_wait.set()
            return super().wait(timeout)

    def fake_job(*args, **kwargs):
        job = real_job(*args, **kwargs)
        job.wake = Wake()
        return job

    monkeypatch.setattr(runtime_module, '_Job', fake_job)
    class Deadline(threading.Event):
        reason = 'workflow_deadline'

    signal = Deadline()
    if deadline:
        monkeypatch.setattr(runtime.nested, 'cancellation', lambda *_: signal)
    try:
        runtime.start()
        runtime.submit(scenario.workflow_id, 'drain-run')
        assert entered.wait(5)
        # A deadline and an explicit Cancel share supervisor draining, but retain
        # their distinct durable terminal outcomes.
        if deadline:
            signal.set()
        else:
            scenario.control('cancel')
        _until(lambda: draining_wait.is_set() or runtime.snapshot()['state'] == 'cleanup_required')
        public = scenario.controller.read(scenario.workflow_id)
        assert draining_wait.is_set(), json.dumps({
            'status': public['status'], 'resources': public['resource_status'],
            'rounds': public['rounds'], 'runtime': runtime.snapshot(),
        })
        assert runtime.snapshot()['state'] != 'cleanup_required'
        assert runtime.completion(scenario.workflow_id) is None
        assert calls
        before = len(calls)
        release.set()
        completion = _until(lambda: runtime.completion(scenario.workflow_id))
        assert completion['status'] == ('blocked' if deadline else 'cancelled')
        public = scenario.controller.read(scenario.workflow_id)
        assert public['resource_status'] == 'clear'
        if deadline:
            assert public['reason'] == 'workflow_deadline'
        assert len(calls) == before
        assert not scenario.reviewer.requests
        assert len(_completion_events(runtime, scenario.workflow_id)) == 1
        assert runtime.stop(timeout_seconds=10)['clean']
        _clear(scenario.broker)
    finally:
        release.set()
        runtime.stop(timeout_seconds=10)


@pytest.mark.parametrize('resource_status,supervisor_status', [
    ('cleanup_required', 'draining'), ('active', 'cleanup_failed'),
    ('active', None),
])
def test_uncertain_cleanup_is_not_given_a_drain_grace(
    tmp_path, monkeypatch, resource_status, supervisor_status,
):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    journal = _requested(scenario, scenario.workflow_id)
    scenario.run()
    runtime = BoundedWorkflowRuntime(scenario.controller)
    read = scenario.controller.read

    def projected(workflow_id):
        result = read(workflow_id)
        result['status'] = 'cleanup_required'
        result['resource_status'] = resource_status
        result['rounds'][-1]['supervisor_status'] = supervisor_status
        return result

    monkeypatch.setattr(scenario.controller, 'read', projected)
    # The real run path must not be re-entered when cleanup evidence is bad.
    monkeypatch.setattr(scenario.controller, 'run', lambda **_: projected(scenario.workflow_id))
    # Source310b: a `cleanup_required` reading is read again until the drain deadline, then raises as before. The
    # other two readings still get no wait at all.
    monkeypatch.setattr(runtime_module, '_DRAIN_TIMEOUT_SECONDS', .3)
    started = time.monotonic()
    with pytest.raises(runtime_module.WorkflowRuntimeCleanupRequired):
        runtime._drive(scenario.workflow_id, journal, runtime_module._Job())
    waited = time.monotonic() - started
    assert waited >= .3 if resource_status == 'cleanup_required' else waited < .25


@pytest.mark.parametrize('supervisor_status', ['draining', 'busy'])
def test_stuck_drain_is_bounded_and_never_reenters_execution(
    tmp_path, monkeypatch, supervisor_status,
):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    journal = _requested(scenario, scenario.workflow_id)
    scenario.run()
    runtime = BoundedWorkflowRuntime(scenario.controller)
    read = scenario.controller.read
    clock = [0.0]
    waits = []

    def projected(workflow_id):
        result = read(workflow_id)
        result['status'] = 'cleanup_required'
        result['resource_status'] = 'active'
        result['rounds'][-1]['supervisor_status'] = supervisor_status
        return result

    class Wake(threading.Event):
        def wait(self, timeout=None):
            waits.append(timeout)
            clock[0] += timeout
            return False

    def forbidden(**_):
        pytest.fail('A draining supervisor must never be re-entered')

    monkeypatch.setattr(scenario.controller, 'read', projected)
    monkeypatch.setattr(scenario.controller, 'run', forbidden)
    monkeypatch.setattr(runtime_module.time, 'monotonic', lambda: clock[0])
    with pytest.raises(runtime_module.WorkflowRuntimeCleanupRequired):
        runtime._drive(scenario.workflow_id, journal, runtime_module._Job(wake=Wake()))
    assert sum(waits) == 30
    assert max(waits) <= 1
    assert runtime.completion(scenario.workflow_id) is None
