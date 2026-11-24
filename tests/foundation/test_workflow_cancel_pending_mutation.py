"""Saved cancel intent survives the operation's short mutation lock."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import time

import pytest

from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisor
from .test_orchestration_workflow import _Scenario


@pytest.mark.parametrize("contentions", [1, 2])
def test_cancel_precommit_contention_is_pending_then_reconciled_without_new_work(tmp_path, monkeypatch, contentions):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create(max_workers=1)
    entered, release = Event(), Event()
    reply = scenario.worker.reply
    owners = []
    native_run = RecursiveOperationSupervisor.run
    native_control = scenario.fabric.control_operation
    commands = []

    def capture(self, **kwargs):
        owners.append(self)
        return native_run(self, **kwargs)

    def in_flight(document):
        entered.set()
        assert release.wait(10), 'test must release its worker'
        return reply(document)

    def contend_once(**kwargs):
        commands.append(dict(kwargs))
        if len(commands) <= contentions:
            authority = scenario.fabric._operation_authority(kwargs['operation_id'])
            with authority.event_store.acquire_execution_lease(authority.stream_id):
                return native_control(**kwargs)
        return native_control(**kwargs)

    monkeypatch.setattr(RecursiveOperationSupervisor, 'run', capture)
    monkeypatch.setattr(scenario.fabric, 'control_operation', contend_once)
    scenario.worker.reply = in_flight
    controller = OrchestrationWorkflowController(scenario.fabric)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(scenario.run)
        try:
            assert entered.wait(5)
            pending = controller.control(workflow_id=scenario.workflow_id,
                action='cancel', command_id='user-cancel')
            assert pending['desired_control'] == 'cancelled'
            assert pending['status'] == 'stopping'
            assert pending['resource_status'] != 'clear'
            assert len(scenario.worker.requests) == 1
            assert not scenario.reviewer.requests
            if contentions == 2:
                # Exact same saved user intent retries after a longer clash.
                settled = controller.control(workflow_id=scenario.workflow_id,
                    action='cancel', command_id='user-cancel')
                assert settled['status'] == 'stopping'
        finally:
            release.set()
            future.result(timeout=10)
            assert all(owner.wait_for_drain(timeout=10) for owner in owners)
    final = controller.run(workflow_id=scenario.workflow_id, run_id='settle-saved-cancel')
    assert final['status'] == 'cancelled'
    assert final['resource_status'] == 'clear'
    assert len(scenario.worker.requests) == 1
    assert not scenario.reviewer.requests
    # The original supervisor may also commit its observed cancellation before
    # the public control retries. Either path must yield a real native terminal.
    assert commands
    assert final['rounds'][-1]['operation_status'] == 'cancelled'
    assert all(command == commands[0] for command in commands)
    assert scenario.broker.snapshot()['active_count'] == 0


def test_cancel_retries_same_command_when_contention_clears_during_tick(tmp_path, monkeypatch):
    from agent_rocko.orchestration_workflow_plan import make_context

    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    controller = scenario.controller
    journal = controller._journal(scenario.workflow_id)
    config = journal.snapshot()['config']
    controller._prepare(journal, 0, config['original_workloads'], make_context(
        scenario.workflow_id, 0, config['original_workloads'], {}, [],
        context_version=config['context_version']))
    entry = journal.snapshot()['rounds'][0]
    assert controller._ensure_operation(journal, config, entry, None) is None
    # Crash boundary: workflow stop intent is durable; native commit is not.
    journal.control('cancel', command_id='one-user-stop')
    authority = scenario.fabric._operation_authority(entry['operation_id'])
    native_control = scenario.fabric.control_operation
    calls = []

    def two_clashes(**kwargs):
        calls.append(dict(kwargs))
        if len(calls) <= 2:
            with authority.event_store.acquire_execution_lease(authority.stream_id):
                return native_control(**kwargs)
        return native_control(**kwargs)

    monkeypatch.setattr(scenario.fabric, 'control_operation', two_clashes)
    final = controller.run(workflow_id=scenario.workflow_id, run_id='resume-stop')
    assert final['status'] == 'cancelled' and final['resource_status'] == 'clear'
    assert journal.snapshot()['status'] == 'cancelled'
    assert journal.snapshot()['reason'] == 'user_cancelled'
    assert scenario.fabric.operation(entry['operation_id'])['operation']['status'] == 'cancelled'
    assert len(calls) == 3 and all(call == calls[0] for call in calls)
    assert not scenario.worker.requests and not scenario.reviewer.requests
    assert scenario.broker.snapshot()['active_count'] == 0


def test_runtime_recovers_pending_cancel_without_resubmission_or_admission(
        tmp_path, monkeypatch):
    """Clear resources do not prove that a prepared operation was cancelled."""
    import time
    from agent_rocko.orchestration_workflow_plan import make_context
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    from .test_orchestration_workflow_runtime import _until, _stop

    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    controller = scenario.controller
    journal = controller._journal(scenario.workflow_id)
    config = journal.snapshot()['config']
    assert controller._prepare(journal, 0, config['original_workloads'], make_context(
        scenario.workflow_id, 0, config['original_workloads'], {}, [],
        context_version=config['context_version']))
    entry = journal.snapshot()['rounds'][0]
    assert controller._ensure_operation(journal, config, entry, None) is None
    authority = scenario.fabric._operation_authority(entry['operation_id'])
    assert not scenario.worker.requests and not scenario.reviewer.requests
    assert controller.read(scenario.workflow_id)['resource_status'] == 'clear'
    journal.request_run('same-durable-run', command_id='one-run-request',
        requested_at_ns=time.time_ns())
    native_control = scenario.fabric.control_operation
    calls = []
    tick_seen = Event()
    restart_controller = OrchestrationWorkflowController(scenario.fabric)
    native_tick = restart_controller.run

    def recorded_control(**kwargs):
        calls.append(dict(kwargs))
        return native_control(**kwargs)

    def observed_tick(**kwargs):
        result = native_tick(**kwargs)
        tick_seen.set()
        return result

    monkeypatch.setattr(scenario.fabric, 'control_operation', recorded_control)
    monkeypatch.setattr(restart_controller, 'run', observed_tick)
    runtime = BoundedWorkflowRuntime(restart_controller, max_active=1)
    try:
        with authority.event_store.acquire_execution_lease(authority.stream_id):
            pending = controller.control(workflow_id=scenario.workflow_id,
                action='cancel', command_id='one-user-stop')
            assert pending['status'] == 'stopping'
            assert pending['resource_status'] == 'clear'
            runtime.start()
            assert tick_seen.wait(5), 'saved run must retry pending native control'
            assert runtime.completion(scenario.workflow_id) is None
            assert restart_controller.read(scenario.workflow_id)['status'] == 'stopping'
            assert scenario.fabric.operation(entry['operation_id'])['operation']['status'] not in {
                'cancelled', 'completed', 'failed'}
            assert not scenario.worker.requests and not scenario.reviewer.requests
        # No second user control or run request. The existing coordinator wakes
        # on its normal bounded tick after the exact mutation lock is released.
        completion = _until(lambda: runtime.completion(scenario.workflow_id))
        assert completion['status'] == 'cancelled'
        final = restart_controller.read(scenario.workflow_id)
        assert final['status'] == 'cancelled' and final['resource_status'] == 'clear'
        assert scenario.fabric.operation(entry['operation_id'])['operation']['status'] == 'cancelled'
        assert not scenario.worker.requests and not scenario.reviewer.requests
        assert len(calls) >= 3 and all(call == calls[0] for call in calls)
    finally:
        _stop(runtime)
    assert scenario.broker.snapshot()['active_count'] == 0


def test_pending_native_cancel_is_retried_while_the_worker_still_owns_resources(tmp_path, monkeypatch):
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    from .test_orchestration_workflow_runtime import _until, _stop

    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create(max_workers=1)
    entered, release, tick_seen = Event(), Event(), Event()
    reply = scenario.worker.reply
    native_control = scenario.fabric.control_operation
    commands = []

    def in_flight(document):
        entered.set()
        assert release.wait(20)
        return reply(document)

    def record_control(**kwargs):
        commands.append(dict(kwargs))
        return native_control(**kwargs)

    scenario.worker.reply = in_flight
    monkeypatch.setattr(scenario.fabric, 'control_operation', record_control)
    controller = OrchestrationWorkflowController(scenario.fabric)
    native_tick = controller.run

    def observed_tick(**kwargs):
        result = native_tick(**kwargs)
        tick_seen.set()
        return result

    monkeypatch.setattr(controller, 'run', observed_tick)
    runtime = BoundedWorkflowRuntime(controller, max_active=1)
    fail = runtime._failure
    def diagnostic_failure(workflow_id, error, **kwargs):
        import traceback
        (tmp_path / 'runtime-diagnostic.txt').write_text(''.join(traceback.format_exception(error)))
        return fail(workflow_id, error, **kwargs)
    monkeypatch.setattr(runtime, '_failure', diagnostic_failure)
    from agent_rocko.orchestration_workflow_plan import make_context
    journal = controller._journal(scenario.workflow_id)
    config = journal.snapshot()['config']
    controller._prepare(journal, 0, config['original_workloads'], make_context(
        scenario.workflow_id, 0, config['original_workloads'], {}, [],
        context_version=config['context_version']))
    entry = journal.snapshot()['rounds'][0]
    assert controller._ensure_operation(journal, config, entry, None) is None
    journal.request_run('same-owned-run', command_id='one-run-request',
        requested_at_ns=time.time_ns())
    operation_id = entry['operation_id']
    authority = scenario.fabric._operation_authority(operation_id)
    with ThreadPoolExecutor(max_workers=1) as pool:
        # A surviving native owner still holds its workload resources after the
        # workflow coordinator yielded. Restart must control, never replay it.
        future = pool.submit(scenario.fabric.run_operation, operation_id=operation_id,
            run_id='surviving-native-owner', max_workers=1, _workflow_id=scenario.workflow_id)
        try:
            assert entered.wait(5)
            with authority.event_store.acquire_execution_lease(authority.stream_id):
                pending = controller.control(workflow_id=scenario.workflow_id,
                    action='cancel', command_id='one-user-stop')
                assert pending['status'] == 'stopping' and pending['resource_status'] == 'active'
                runtime.start()
                assert tick_seen.wait(5), __import__('json').dumps(runtime.snapshot())
                assert runtime.completion(scenario.workflow_id) is None
                assert controller.read(scenario.workflow_id)['resource_status'] == 'active'
            _until(lambda: scenario.fabric.operation(operation_id)['operation']['status'] == 'cancelled', timeout=5)
            assert not release.is_set(), 'native stop must commit without waiting for worker exit'
            release.set()
            assert _until(lambda: runtime.completion(scenario.workflow_id))['status'] == 'cancelled'
            assert len(scenario.worker.requests) == 1 and not scenario.reviewer.requests
            assert all(command == commands[0] for command in commands)
        finally:
            release.set()
            future.result(timeout=10)
            _stop(runtime)
    assert scenario.broker.snapshot()['active_count'] == 0
