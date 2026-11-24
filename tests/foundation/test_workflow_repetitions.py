"""Finite repetition uses existing task budgets and independent review receipts."""

import pytest

from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.workflow_delivery_journal import WorkflowContinuationLimits
from agent_rocko.workflow_repetitions import validate_repeat
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _until, _accepted, _clear, _stop, APPROVED_COUNTS


def create(scenario, runtime, *, count=2, interval=1, show_tasks=False):
    return scenario.controller.create(workflow_id=scenario.workflow_id, owner_capsule_id='rocko',
        workloads=scenario.workloads, policy={'max_workers': 2, 'task_list_requested': show_tasks}, command_id='create-series',
        repeat={'count': count, 'interval_seconds': interval},
        _continuation={'origin': {'kind': 'manual_workflow', 'command_id': 'series-task'}})


def test_series_runs_serially_with_one_dispatch_slot_and_one_owner_return(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1)
    create(scenario, runtime, show_tasks=True)
    # Observe completion delivery without spending a provider call; every child
    # still executes the real fixture worker + reviewer pipeline.
    monkeypatch.setattr(runtime.delivery, 'start', lambda: None)
    try:
        runtime.start()
        runtime.submit(scenario.workflow_id, 'series-run')
        _accepted(runtime, scenario.workflow_id)
        state = scenario.controller._journal(scenario.workflow_id).snapshot()
        children = runtime.repetitions.children(state)
        assert len(children) == 2
        assert scenario.counts() == APPROVED_COUNTS + APPROVED_COUNTS
        root = runtime.delivery.journal.validate_workflow(state['config'])
        assert len(root['workflows']) == 3 and not root['turns']
        for child in children:
            assert runtime.completion(child['workflow_id'])['status'] == 'accepted'
            assert runtime.delivery.deliver_one(child['workflow_id']) is None
        assert scenario.controller.read(scenario.workflow_id)['repeat']['completed'] == 2
        assert all(task['status'] == 'completed' for task in scenario.controller.read(scenario.workflow_id)['task_list'])
        runtime.submit(scenario.workflow_id, 'series-run')
        _stop(runtime)
        assert scenario.counts() == APPROVED_COUNTS + APPROVED_COUNTS
        _clear(scenario.broker)
    finally:
        runtime.stop(timeout_seconds=10)


def test_series_pause_restart_cancel_between_runs_has_no_new_effects(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1)
    create(scenario, runtime, interval=30)
    monkeypatch.setattr(runtime.delivery, 'start', lambda: None)
    restarted = None
    try:
        runtime.start()
        runtime.submit(scenario.workflow_id, 'series-run')
        first = runtime.repetitions.child_id(scenario.workflow_id, 1)
        _accepted(runtime, first)
        _until(lambda: runtime.completion_owner_released(first))
        runtime.control(scenario.workflow_id, 'pause', 'pause-series')
        _stop(runtime)
        restarted = BoundedWorkflowRuntime(scenario.controller, max_active=1)
        monkeypatch.setattr(restarted.delivery, 'start', lambda: None)
        restarted.start()
        assert not restarted._eligible(scenario.workflow_id)
        restarted.control(scenario.workflow_id, 'cancel', 'cancel-series')
        assert _until(lambda: restarted.completion(scenario.workflow_id))['status'] == 'cancelled'
        _stop(restarted)
        assert scenario.counts() == APPROVED_COUNTS
        assert scenario.controller._journal(runtime.repetitions.child_id(scenario.workflow_id, 2))._read() is None
        _clear(scenario.broker)
    finally:
        runtime.stop(timeout_seconds=10)
        if restarted:
            restarted.stop(timeout_seconds=10)


def test_series_exhausted_budget_blocks_without_fresh_root_or_extra_work(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1,
        continuation_limits=WorkflowContinuationLimits(max_workflows=2))
    create(scenario, runtime)
    monkeypatch.setattr(runtime.delivery, 'start', lambda: None)
    # Source309c: each accepted workflow extends its request's caps by 4, so with growth on, the first accepted run
    # lifts the limit of 2 and the series completes. This test is about a budget that is used up, which growth does
    # not rescue (the 64 ceiling, a root past its expiry), so growth is held off, as test_request_caps_grow does.
    monkeypatch.setattr(scenario.controller, '_extend_root', lambda config, kind, index=None: None)
    try:
        runtime.start()
        runtime.submit(scenario.workflow_id, 'series-run')
        result = _until(lambda: runtime.completion(scenario.workflow_id))
        assert result['status'] == 'blocked'
        assert result['reason'] == 'descendant_workflow_limit'
        _stop(runtime)
        assert scenario.counts() == APPROVED_COUNTS
        root = runtime.delivery.journal.validate_workflow(scenario.controller._journal(scenario.workflow_id).snapshot()['config'])
        assert len(root['workflows']) == 2
        _clear(scenario.broker)
    finally:
        runtime.stop(timeout_seconds=10)


@pytest.mark.parametrize('repeat', [True, {}, {'count': True, 'interval_seconds': 1},
    {'count': 9, 'interval_seconds': 1}, {'count': 2, 'interval_seconds': 0},
    {'count': 2, 'interval_seconds': 1, 'forever': True}])
def test_repeat_limits(repeat):
    with pytest.raises(ValueError, match='repeat requires'):
        validate_repeat(repeat)


def test_repeat_api_and_discovery_keep_legacy_contracts_and_authority(tmp_path):
    from agent_rocko.mediated_application_services import _typed_request
    from .test_orchestration_workflow_services import _registry, _invoke, _create, _ok, MANAGE
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry = _registry(scenario, runtime)
    request = _create(scenario, notify_owner=True)
    request['repeat'] = {'count': 2, 'interval_seconds': 1}
    for repeat, notify in [(None, True), (request['repeat'], False)]:
        assert _invoke(registry, MANAGE, {**request, 'repeat': repeat, 'notify_owner': notify}).status == 400
        assert scenario.controller._journal(scenario.workflow_id)._read() is None
    value = _ok(_invoke(registry, MANAGE, request))
    assert value['workflow']['repeat']['count'] == 2
    # Direct run of a prepared series cannot invent its durable dispatch intent.
    assert scenario.run()['status'] == 'ready'
    assert not scenario.counts()
    assert not runtime.repetitions.children(scenario.controller._journal(scenario.workflow_id).snapshot())
    with pytest.raises((ValueError, RuntimeError)):
        create(scenario, runtime, count=3)
    for version in range(1, 17):
        assert 'repeat' not in _typed_request('application.orchestrators.create_workflow', discovery_version=version)['schema']['properties']
    assert _typed_request('application.orchestrators.create_workflow', discovery_version=17)['schema']['properties']['repeat']['additionalProperties'] is False
    _clear(scenario.broker)


def test_series_resumes_created_child_without_duplicate_reservation(tmp_path, monkeypatch):
    from agent_rocko.harness_event_store import HarnessExecutionLeaseUnavailable
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1)
    create(scenario, runtime)
    monkeypatch.setattr(runtime.delivery, 'start', lambda: None)
    original = scenario.controller.create
    interrupted = []
    def uncertain(**kwargs):
        value = original(**kwargs)
        if kwargs.get('_repeat_parent') and not interrupted:
            interrupted.append(kwargs['workflow_id'])
            raise HarnessExecutionLeaseUnavailable('interrupted after child creation')
        return value
    monkeypatch.setattr(scenario.controller, 'create', uncertain)
    try:
        runtime.start()
        runtime.submit(scenario.workflow_id, 'series-run')
        # Recovery and interval dispatch each use the existing five-second
        # directory sweep. This bound includes both sweeps without tight polling.
        result = _until(lambda: runtime.completion(scenario.workflow_id), timeout=20)
        assert result['status'] == 'accepted', (result, runtime.snapshot())
        _stop(runtime)
        assert len(interrupted) == 1
        assert scenario.counts() == APPROVED_COUNTS + APPROVED_COUNTS
        root = runtime.delivery.journal.validate_workflow(scenario.controller._journal(scenario.workflow_id).snapshot()['config'])
        assert len(root['workflows']) == 3
        _clear(scenario.broker)
    finally:
        runtime.stop(timeout_seconds=10)


def test_nested_series_returns_once_and_preserves_all_run_evidence(tmp_path, monkeypatch):
    from .test_nested_workflow import _NestedScenario
    scenario = _NestedScenario(tmp_path)
    original = scenario.controller.create
    def with_series(**kwargs):
        if kwargs['workflow_id'] == 'child-workflow':
            kwargs['repeat'] = {'count': 2, 'interval_seconds': 1}
        return original(**kwargs)
    monkeypatch.setattr(scenario.controller, 'create', with_series)
    try:
        scenario.start()
        result = scenario.done()
        assert result['state'] == 'delivered', (result, scenario.runtime.snapshot())
        assert scenario.controller.read('parent-workflow')['status'] == 'accepted', scenario.controller.read('parent-workflow')
        assert scenario.calls['child'] == scenario.calls['child-review'] == 2
        assert scenario.calls['parent'] == scenario.calls['continuation'] == scenario.calls['parent-review'] == 1
        _stop(scenario.runtime)
        _clear(scenario.broker)
    finally:
        scenario.runtime.stop(timeout_seconds=10)


def test_series_cancel_during_work_waits_for_cleanup_and_does_not_repeat(tmp_path, monkeypatch):
    import threading
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1)
    create(scenario, runtime)
    monkeypatch.setattr(runtime.delivery, 'start', lambda: None)
    entered, release = threading.Event(), threading.Event()
    execute = scenario.worker.execute
    def held(request, **kwargs):
        entered.set()
        assert release.wait(10)
        return execute(request, **kwargs)
    monkeypatch.setattr(scenario.worker, 'execute', held)
    try:
        runtime.start()
        runtime.submit(scenario.workflow_id, 'series-run')
        assert entered.wait(5)
        runtime.control(scenario.workflow_id, 'cancel', 'cancel-active-series')
        assert runtime.completion(scenario.workflow_id) is None
        release.set()
        assert _until(lambda: runtime.completion(scenario.workflow_id))['status'] == 'cancelled'
        assert scenario.controller._journal(runtime.repetitions.child_id(scenario.workflow_id, 2))._read() is None
        _stop(runtime)
        _clear(scenario.broker)
    finally:
        release.set()
        runtime.stop(timeout_seconds=10)


def test_series_deadline_is_original_creation_deadline_not_renewed_per_run(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    create(scenario, runtime)
    state = scenario.controller._journal(scenario.workflow_id).snapshot()
    deadline = state['created_at_ns'] + state['config']['policy']['deadline_seconds'] * 1_000_000_000
    assert runtime.nested.deadline(state['config']) == deadline
    monkeypatch.setattr(runtime.nested, 'clock', lambda: deadline + 1)
    monkeypatch.setattr(runtime.delivery, 'start', lambda: None)
    try:
        runtime.start()
        runtime.submit(scenario.workflow_id, 'series-run')
        completion = _until(lambda: runtime.completion(scenario.workflow_id))
        assert completion['status'] == 'blocked' and completion['reason'] == 'workflow_deadline'
        assert not scenario.counts()
        assert len(runtime.delivery.journal.validate_workflow(state['config'])['workflows']) == 1
        _stop(runtime)
        _clear(scenario.broker)
    finally:
        runtime.stop(timeout_seconds=10)


def test_public_pause_targets_series_and_cannot_be_silently_undone(tmp_path):
    from .test_orchestration_workflow_services import _registry, _invoke, _ok, MANAGE
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    create(scenario, runtime)
    parent = scenario.controller._journal(scenario.workflow_id).snapshot()
    child = runtime.repetitions.child_id(scenario.workflow_id, 1)
    scenario.controller.create(workflow_id=child, owner_capsule_id='rocko', workloads=scenario.workloads,
        policy=parent['config']['policy'], command_id=child,
        _continuation={'root_id': parent['config']['completion_delivery']['root_id']},
        _repeat_parent={'workflow_id': scenario.workflow_id, 'index': 1})
    registry = _registry(scenario, runtime)
    response = _invoke(registry, MANAGE, {'action': 'control_workflow', 'workflow_id': child,
        'control': 'pause', 'command_id': 'pause-run'})
    assert response.status == 400 and 'series' in response.error_message
    assert scenario.controller._journal(child).snapshot()['desired_control'] == 'active'
    _ok(_invoke(registry, MANAGE, {'action': 'control_workflow', 'workflow_id': scenario.workflow_id,
        'control': 'pause', 'command_id': 'pause-series'}))
    assert scenario.controller._journal(child).snapshot()['desired_control'] == 'paused'
    _clear(scenario.broker)
