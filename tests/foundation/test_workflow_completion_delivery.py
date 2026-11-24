import threading
from dataclasses import replace

import pytest

from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime, _digest
from agent_rocko.workflow_delivery_journal import WorkflowContinuationLimits
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.workflow_delivery_origin import resolve_workflow_continuation
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _until, _clear, _stop, _requested
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric
from agent_rocko.model_provider import ModelToolCall


def test_two_parent_deliveries_overlap_with_bounded_threads_and_join_on_stop(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    delivery = runtime.delivery
    entered = []
    guard = threading.Lock()
    both_started = threading.Event()

    def blocked(workflow_id, *, cancellation):
        with guard:
            entered.append(workflow_id)
            if len(entered) == 2:
                both_started.set()
        assert cancellation.wait(5), 'Stop must cancel both active parent turns'

    monkeypatch.setattr(delivery, '_scan', lambda: False)
    monkeypatch.setattr(delivery, 'deliver_one', blocked)
    for name in ('parent-one', 'parent-two', 'parent-three'):
        delivery.enqueue(name)
    try:
        delivery.start()
        assert both_started.wait(3), delivery.snapshot()
        snapshot = delivery.snapshot()
        assert len(snapshot['active_workflow_ids']) == 2
        assert snapshot['pending_count'] == 1
        assert snapshot['thread_count'] == 3  # Dispatcher plus two bounded turns.
    finally:
        snapshot = delivery.stop()
    assert snapshot['thread_count'] == 0
    assert entered == ['parent-one', 'parent-two']


def _create(scenario, runtime, name=None, **origin):
    return scenario.controller.create(
        workflow_id=name or scenario.workflow_id, owner_capsule_id='rocko',
        workloads=scenario.workloads, policy={'max_workers': 2},
        command_id='create-' + (name or scenario.workflow_id),
        _continuation=origin or {'origin': {'kind': 'manual_workflow', 'command_id': 'user-task'}},
    )


def _done(runtime, workflow_id):
    return _until(lambda: (state if (state := runtime.delivery.journal.delivery(workflow_id))
                           and state['state'] in {'delivered', 'failed', 'blocked',
                                                   'indeterminate', 'cancelled'} else None), timeout=30)


def test_owned_completion_calls_main_once_after_children_exit_and_restart(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _create(scenario, runtime)
    observed = []
    provider = scenario.bootstrap_worker
    execute = provider.execute

    def inspect(request, **kwargs):
        assert runtime.completion_owner_released(scenario.workflow_id)
        assert runtime.controller.read(scenario.workflow_id)['resource_status'] == 'clear'
        observed.append(request)
        return execute(request, **kwargs)

    monkeypatch.setattr(provider, 'execute', inspect)
    try:
        runtime.start()
        runtime.submit(scenario.workflow_id, 'run-one')
        state = _done(runtime, scenario.workflow_id)
        assert state['state'] == 'delivered', state
        assert len(observed) == 1
        notice = runtime.completion_notice(scenario.workflow_id)
        assert any(notice.content in m.content for m in observed[0].messages)
        assert not scenario.controller.read(scenario.workflow_id)['task_list']
        _stop(runtime)
        _clear(scenario.broker)
        runtime.start()
        assert runtime.delivery.deliver_one(scenario.workflow_id) == state
        assert len(observed) == 1
    finally:
        _stop(runtime)
    _clear(scenario.broker)


def test_a_completion_notice_moves_an_idle_stale_rocko_to_the_installed_routing_with_no_press(tmp_path):
    from .test_workflow_policy_preflight import _append, _stale_policy
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _create(scenario, runtime)
    harness = scenario.fabric.harness.runtime
    rocko = scenario.fabric._chat_capsule('rocko').session
    harness._ensure_session(rocko)
    _append(harness, rocko, 'routing.policy.bound', _stale_policy(harness))  # AR updated; Rocko idle on the old policy.
    with pytest.raises(Exception):
        harness.validate_session_policy_compatibility(rocko)
    try:
        runtime.start()
        runtime.submit(scenario.workflow_id, 'run-stale-owner')
        state = _done(runtime, scenario.workflow_id)
        assert state['state'] == 'delivered', state  # No Update model routing press, no typed message.
        harness.validate_session_policy_compatibility(rocko)
    finally:
        _stop(runtime)
    _clear(scenario.broker)


def test_legacy_completed_workflows_are_never_enrolled(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _requested(scenario, scenario.workflow_id)
    try:
        runtime.start()
        _until(lambda: runtime.completion(scenario.workflow_id))
        assert runtime.delivery.deliver_one(scenario.workflow_id) is None
        assert runtime.delivery.journal.delivery(scenario.workflow_id) is None
        assert scenario.bootstrap_worker.requests == []
        with pytest.raises(ValueError, match='no completion delivery intent'):
            _create(scenario, runtime)
    finally:
        _stop(runtime)


def _completed_without_delivery(scenario, runtime):
    _create(scenario, runtime)
    scenario.run()
    journal = scenario.controller._journal(scenario.workflow_id)
    runtime._complete(journal)
    return journal


def _plain(scenario, name, **origin):
    # No failure recovery, so a failed stage blocks with its own reason, not a model-recovery one.
    return scenario.controller.create(
        workflow_id=name, owner_capsule_id='rocko', workloads=scenario.workloads,
        policy={'max_workers': 2, 'failure_recovery': None}, command_id='create-' + name,
        _continuation=origin or {'origin': {'kind': 'manual_workflow', 'command_id': 'user-task'}})


def _blocked_try(scenario, runtime, name, recovery=False, **origin):
    if recovery:
        _create(scenario, runtime, name, **origin)
    else:
        _plain(scenario, name, **origin)
    outcome = scenario.controller.run(workflow_id=name, run_id='run-' + name)
    assert outcome['status'] == 'blocked', outcome
    return outcome


def _fail_workers(scenario, code='transport_error'):
    from agent_rocko.model_provider import ModelProviderError
    def fail(_document):
        raise ModelProviderError(code, 'provider execution did not complete')
    scenario.worker.reply = fail


def test_a_request_stops_after_two_workflows_blocked_the_same_way(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _fail_workers(scenario)
    try:
        for name in ('first-try', 'second-try'):
            assert _blocked_try(scenario, runtime, name)['reason'].startswith('workload_execution_failed:')
        with pytest.raises(ValueError, match=r'repeated_failure: the last 2 workflows .*workload_execution_failed; '
                                             r'failed work: .*executor_error'):
            _plain(scenario, 'third-try')
        with pytest.raises(KeyError):
            scenario.controller.read('third-try')
        # Another request (a new user message) starts again.
        _plain(scenario, 'new-request', origin={'kind': 'manual_workflow', 'command_id': 'another-task'})
    finally:
        _clear(scenario.broker)


def _fail_only(scenario, workload_id, reply):
    from agent_rocko.model_provider import ModelProviderError
    def fail(document):
        if document["assignment"]["workload_id"] == workload_id:
            raise ModelProviderError('transport_error', 'provider execution did not complete')
        return reply(document)
    scenario.worker.reply = fail


def test_a_workflow_that_got_further_the_same_way_is_progress_but_a_swing_back_is_not(tmp_path):
    # Source144, from P135L: v1 failed before anything completed; v2 failed the same way one stage later.
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    reply = scenario.worker.reply
    try:
        _fail_workers(scenario)
        first = _blocked_try(scenario, runtime, 'first-try')  # wa and wb fail; nothing completes.
        _fail_only(scenario, 'wa', reply)
        second = _blocked_try(scenario, runtime, 'second-try')  # wa fails; wb and its reviewer complete.
        assert first['reason'].split(':')[0] == second['reason'].split(':')[0] == 'workload_execution_failed'
        _plain(scenario, 'third-try')  # Got further the same way: allowed.
        _fail_workers(scenario)
        assert scenario.controller.run(workflow_id='third-try', run_id='run-third-try')['status'] == 'blocked'
        with pytest.raises(ValueError, match=r'repeated_failure: the last 2 workflows .*no further than the ones '
                                             r'before it'):
            _plain(scenario, 'fourth-try')  # Back to nothing completed: no progress, so stop.
    finally:
        _clear(scenario.broker)


def test_workflows_blocked_by_model_or_route_trouble_do_not_stop_the_request(tmp_path, monkeypatch):
    from agent_rocko.orchestrator_fabric import ModelRouteExecutionUnavailable
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _fail_workers(scenario)
    def no_backup(*args, **kwargs):  # Route trouble in the recovery step itself (Source167 refuses the plain retry).
        raise ModelRouteExecutionUnavailable('route_missing', 'no backup route is free')
    monkeypatch.setattr(scenario.controller, '_assess', no_backup)
    try:
        for name in ('first-try', 'second-try'):
            # With recovery on, a failed model call that recovery can't take blocks as model trouble.
            reason = _blocked_try(scenario, runtime, name, recovery=True)['reason']
            assert reason.startswith('model_recovery_blocked:'), reason
        # The same model trouble twice: get in line, don't stop (auditor 094449 item 3).
        _create(scenario, runtime, 'third-try')
        assert scenario.controller.read('third-try')['workflow_id'] == 'third-try'
        # A third time the same way on an unchanged pool: stop with the real reason (auditor 115000, Source140).
        assert scenario.controller.run(workflow_id='third-try', run_id='run-third-try')['status'] == 'blocked'
        with pytest.raises(ValueError, match=r'repeated_failure: the last 3 workflows .*model_recovery_blocked:.*'
                                             r'The model routes kept failing the same way'):
            _create(scenario, runtime, 'fourth-try')
        with pytest.raises(KeyError):
            scenario.controller.read('fourth-try')
    finally:
        _clear(scenario.broker)


@pytest.mark.parametrize('between', ['accepted', 'other_failure'])
def test_a_success_or_a_different_failure_lets_the_request_go_on(tmp_path, between):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    reply = scenario.worker.reply
    try:
        _fail_workers(scenario)
        _blocked_try(scenario, runtime, 'first-try')
        if between == 'accepted':
            scenario.worker.reply = reply
            _plain(scenario, 'second-try')
            assert scenario.controller.run(workflow_id='second-try', run_id='run-second')['status'] == 'accepted'
        else:
            _fail_workers(scenario, 'task_timeout')
            assert _blocked_try(scenario, runtime, 'second-try')['reason'].startswith('workload_task_timeout:')
        # The same failure as the first again: only one of the last two, so the request goes on.
        _fail_workers(scenario)
        assert _blocked_try(scenario, runtime, 'third-try')['reason'].startswith('workload_execution_failed:')
        _plain(scenario, 'fourth-try')
        assert scenario.controller.read('fourth-try')['workflow_id'] == 'fourth-try'
    finally:
        _clear(scenario.broker)


def test_legacy_workflow_does_not_acquire_delivery_job_lease(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    runtime = BoundedWorkflowRuntime(scenario.controller)
    operation_id, _ = runtime.delivery.journal._stream('delivery', scenario.workflow_id)
    with runtime.store.acquire_execution_lease(operation_id + '-job'):
        assert runtime.delivery.deliver_one(scenario.workflow_id) is None
    assert runtime.delivery.journal.delivery(scenario.workflow_id) is None
    assert scenario.bootstrap_worker.requests == []
    _clear(scenario.broker)


def test_completion_writer_job_lock_prevents_parent_start(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    journal = _completed_without_delivery(scenario, runtime)
    with runtime.store.acquire_execution_lease('workflow-job-' + _digest(journal.stream_id)[:32]):
        assert runtime.delivery.deliver_one(scenario.workflow_id) is None
        assert scenario.bootstrap_worker.requests == []
    assert runtime.delivery.deliver_one(scenario.workflow_id)['state'] == 'delivered'
    assert len(scenario.bootstrap_worker.requests) == 1
    _clear(scenario.broker)


def test_busy_session_defers_without_model_and_reuses_reservation(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _completed_without_delivery(scenario, runtime)
    capsule = scenario.fabric._chat_capsule('rocko')
    with runtime.store.acquire_execution_lease(session_stream_id(capsule.session)):
        deferred = runtime.delivery.deliver_one(scenario.workflow_id)
    assert deferred['state'] == 'deferred'
    assert deferred['reason'] == 'session_busy'
    assert scenario.bootstrap_worker.requests == []
    runtime.delivery.clock = lambda: deferred['next_attempt_at_ns'] + 1
    result = runtime.delivery.deliver_one(scenario.workflow_id)
    assert result['state'] == 'delivered', result
    config = scenario.controller._journal(scenario.workflow_id).snapshot()['config']
    root = runtime.delivery.journal.validate_workflow(config)
    assert len(root['turns']) == 1
    assert len(scenario.bootstrap_worker.requests) == 1
    _clear(scenario.broker)


def test_completion_result_survives_delivery_receipt_write_failure(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _completed_without_delivery(scenario, runtime)
    update = runtime.delivery.journal.update_delivery

    def fail_once(workflow_id, request_id, state, **kwargs):
        if state == 'delivered':
            raise OSError('fixture lost delivery receipt')
        return update(workflow_id, request_id, state, **kwargs)

    monkeypatch.setattr(runtime.delivery.journal, 'update_delivery', fail_once)
    with pytest.raises(OSError):
        runtime.delivery.deliver_one(scenario.workflow_id)
    assert len(scenario.bootstrap_worker.requests) == 1
    monkeypatch.setattr(runtime.delivery.journal, 'update_delivery', update)
    assert runtime.delivery.deliver_one(scenario.workflow_id)['state'] == 'delivered'
    assert len(scenario.bootstrap_worker.requests) == 1
    _clear(scenario.broker)


def test_unfinished_canonical_start_is_not_replayed(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _completed_without_delivery(scenario, runtime)
    # Lose the process after real admission and canonical start, before its model
    # callback. The runtime writes no terminal record for a process-level exit.
    class ProcessLost(BaseException):
        pass

    monkeypatch.setattr(scenario.bootstrap_worker, 'execute',
                        lambda *a, **k: (_ for _ in ()).throw(ProcessLost()))
    with pytest.raises(ProcessLost):
        runtime.delivery.deliver_one(scenario.workflow_id)
    result = runtime.delivery.deliver_one(scenario.workflow_id)
    assert result['state'] in {'indeterminate', 'failed'}, result
    assert scenario.bootstrap_worker.requests == []
    _clear(scenario.broker)


def _execution_context(scenario, request):
    operation_id, workload_id, _ = scenario.fabric._chat_tool_operation_ids('rocko', request.request_id)
    graph = scenario.fabric._operation_authority(operation_id).snapshot()
    workload, = graph.workloads
    return ApplicationServiceContext(
        request_id='tool/current-invocation',
        principal=ApplicationPrincipal.internal('capsule/rocko', ('orchestrators:manage',)),
        operation_id=operation_id, mediated_workload_id=workload_id,
        mediated_lease_id=workload.lease_id, mediated_fencing_token=workload.fencing_token,
    )


@pytest.mark.parametrize('turn_limit,expected_calls', [(1, 2), (2, 2)])
def test_parent_creates_successor_with_same_root_without_deadlock_or_budget_reset(
        tmp_path, monkeypatch, turn_limit, expected_calls):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller, continuation_limits=
                                    WorkflowContinuationLimits(max_automatic_turns=turn_limit))
    _create(scenario, runtime)
    original = scenario.bootstrap_worker.execute
    calls = []

    def execute(request, **kwargs):
        calls.append(request.request_id)
        context = _execution_context(scenario, request)
        continuation = resolve_workflow_continuation(
            runtime, context, owner_capsule_id='rocko', command_id='successor-create')
        first_config = scenario.controller._journal(scenario.workflow_id).snapshot()['config']
        assert continuation == {'root_id': first_config['completion_delivery']['root_id']}
        for forged in (replace(context, mediated_fencing_token=context.mediated_fencing_token + 1),
                       replace(context, mediated_lease_id='foreign-lease'),
                       replace(context, mediated_workload_id='foreign-workload')):
            with pytest.raises(PermissionError):
                resolve_workflow_continuation(runtime, forged, owner_capsule_id='rocko',
                                              command_id='forged-create')
        if len(calls) == 1:
            _create(scenario, runtime, name='successor', **continuation)
            runtime.submit('successor', 'run-successor')
        return original(request, **kwargs)

    monkeypatch.setattr(scenario.bootstrap_worker, 'execute', execute)
    try:
        runtime.start()
        runtime.submit(scenario.workflow_id, 'run-parent-work')
        assert _done(runtime, scenario.workflow_id)['state'] == 'delivered'
        result = _done(runtime, 'successor')
        # Source309c: the parent was accepted, which adds two automatic turns to the request, so the successor's
        # result is delivered even from a limit of one. The count is still one shared count, never reset.
        assert result['state'] == 'delivered', result
        assert len(calls) == expected_calls
        root = runtime.delivery.journal.validate_workflow(scenario.controller._journal('successor').snapshot()['config'])
        assert len(root['turns']) == 2 and root['limits']['max_automatic_turns'] == turn_limit + 4
    finally:
        _stop(runtime)
    _clear(scenario.broker)


def test_stop_cancels_and_joins_active_parent_without_replay(tmp_path, monkeypatch):
    from agent_rocko.model_provider import ModelExecutionCancelled
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _create(scenario, runtime)
    entered = threading.Event()
    exited = threading.Event()

    def execute(request, *, cancellation, **kwargs):
        entered.set()
        deadline = threading.Event()
        for _ in range(100):
            if cancellation.is_set():
                exited.set()
                raise ModelExecutionCancelled()
            deadline.wait(.05)
        raise AssertionError('delivery cancellation did not arrive')

    monkeypatch.setattr(scenario.bootstrap_worker, 'execute', execute)
    try:
        runtime.start()
        runtime.submit(scenario.workflow_id, 'run-parent')
        assert entered.wait(10)
        stopped = _stop(runtime)
        assert exited.is_set()
        assert stopped['delivery']['thread_count'] == 0
        assert runtime.delivery.journal.delivery(scenario.workflow_id)['state'] == 'indeterminate'
        assert runtime.delivery.journal.delivery(scenario.workflow_id)['reason'] == 'host_interrupted'
    finally:
        _stop(runtime)
    _clear(scenario.broker)


def _paused_scenario(tmp_path):
    worker = _ToolExecutor((
        ('Discovering the exact effect.', (ModelToolCall('fixture-schema', 'tool_schema',
            {'tool_id': 'application.fixture.write'}),)),
        ('Inspecting the result.', (ModelToolCall('call-notice', 'application_fixture_write',
                                                {'payload': {'value': 7}}),)),
        ('Completion handled.', ()),
    ))
    services_fabric, _, calls = _mediated_chat_fabric(tmp_path / 'services', worker)
    scenario = _Scenario(tmp_path / 'scenario', mode='approved')
    from .test_recommendations_kept import answers_reminders  # Source312a: the lead never decides here.
    answers_reminders(worker)
    scenario.fabric.harness.runtime.worker = worker
    scenario.fabric.reconcile_capabilities(services_fabric._application_services, refresh_source=False)
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _completed_without_delivery(scenario, runtime)
    paused = runtime.delivery.deliver_one(scenario.workflow_id)
    assert paused['state'] == 'waiting_approval', paused
    assert calls == []
    return scenario, runtime, worker, calls, paused['request_id']


def test_notification_approval_resumes_owned_job_and_returns_result(tmp_path):
    import time
    scenario, runtime, worker, calls, request_id = _paused_scenario(tmp_path)
    try:
        transcript = scenario.fabric.transcript(capsule_id='rocko')
        turn, = transcript['turns']
        assert turn['user'] is None
        assert turn['notification']['workflow_id'] == scenario.workflow_id
        assert turn['status'] == 'waiting_approval'
        pending, = scenario.fabric.chat_tool_control(
            capsule_id='rocko', request_id=request_id, action='pending')['pending']
        scenario.fabric.chat_tool_control(
            capsule_id='rocko', request_id=request_id, action='approve',
            invocation_id=pending['invocation']['invocation_id'],
            expected_invocation_sha256=pending['invocation_sha256'],
            approval_id='approved-notification', approved_by='user',
            expires_at_ns=time.time_ns() + 30_000_000_000,
        )
        runtime.start()
        response = runtime.delivery.request_resume(scenario.workflow_id,
                                                   capsule_id='rocko', request_id=request_id)
        assert response['status'] == 'resume_requested'
        assert _done(runtime, scenario.workflow_id)['state'] == 'delivered'
        assert len(worker.requests) == 3
        assert calls == [{'principal_id': 'capsule/rocko', 'payload': {'value': 7}}]
        final, = scenario.fabric.transcript(capsule_id='rocko')['turns']
        assert final['user'] is None
        assert final['assistant']['content'].startswith('Completion handled.\n\nHost record for this turn: ')
        assert final['notification'] == turn['notification']
    finally:
        scenario.fabric.cancel_chat(capsule_id='rocko', request_id=request_id)
        _stop(runtime)
    _clear(scenario.broker)


def test_paused_notification_cancel_is_reconciled_without_model_replay(tmp_path):
    scenario, runtime, worker, calls, request_id = _paused_scenario(tmp_path)
    scenario.fabric.cancel_chat(capsule_id='rocko', request_id=request_id)
    result = runtime.delivery.deliver_one(scenario.workflow_id)
    assert result['state'] == 'cancelled'
    assert len(worker.requests) == 2
    assert calls == []
    _clear(scenario.broker)


def test_real_user_turn_supplies_canonical_origin_to_model_calls(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
    worker = _ToolExecutor((('Read status.', (ModelToolCall('health', 'application_system_health',
                                                         {'payload': {}}),)),
                            ('Done.', ()), ('Done.', ())))  # Source313a: a look-only turn is told once, so the answer is sent again.
    fabric, broker, _ = _mediated_chat_fabric(tmp_path, worker)
    runtime = BoundedWorkflowRuntime(OrchestrationWorkflowController(fabric))
    scenario = SimpleNamespace(fabric=fabric)
    origins = []
    execute = worker.execute

    def inspect(request, **kwargs):
        # The provider sees a mediated model-round ID; the tool context and
        # resource graph retain the original enclosing chat request identity.
        context = _execution_context(scenario, SimpleNamespace(request_id='real-user-task'))
        origins.append(resolve_workflow_continuation(runtime, context, owner_capsule_id='rocko',
                                                     command_id='workflow-create'))
        return execute(request, **kwargs)

    monkeypatch.setattr(worker, 'execute', inspect)
    fabric.chat(capsule_id='rocko', request_id='real-user-task', prompt='Read status.')
    assert len(origins) == 3
    assert origins[0] == origins[1] == origins[2]
    user = next(e for e in fabric.event_store.read_correlation(
        session_stream_id(fabric._chat_capsule('rocko').session), 'real-user-task')
                if e.event_type == 'chat.user.message')
    assert origins[0]['origin']['event_hash'] == user.event_hash
    assert origins[0]['origin']['kind'] == 'user_message'
    _clear(broker)


def test_main_tools_create_run_and_receive_reviewed_work_without_coordination_approvals(tmp_path):
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    from agent_rocko.application_services import build_application_service_registry
    scenario = _Scenario(tmp_path, mode='approved')
    worker = _ToolExecutor((
        ('Load the workflow creation schema.', (ModelToolCall('workflow-schema',
            'tool_schema', {'tool_id': 'application.orchestrators.create_workflow'}),)),
        ('Preparing the team work.', (ModelToolCall('create-workflow',
            'application_orchestrators_create_workflow', {
                'workflow_id': scenario.workflow_id, 'workloads': scenario.workloads,
                'policy': {'max_workers': 2}, 'command_id': 'main-create',
            }),)),
        ('Load the dispatch schema.', (ModelToolCall('run-schema', 'tool_schema',
            {'tool_id': 'application.orchestrators.run_workflow'}),)),
        ('Starting the team.', (ModelToolCall('run-workflow',
            'application_orchestrators_run_workflow', {
                'workflow_id': scenario.workflow_id, 'run_id': 'main-run',
            }),)),
        ('The team is working.', ()),
        ('The team finished and its work passed review.', ()),
    ))
    from .test_recommendations_kept import answers_reminders  # Source312a: the lead never decides here.
    answers_reminders(worker)
    scenario.fabric.harness.runtime.worker = worker
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(
        scenario.fabric, workflow_runtime=runtime))
    scenario.fabric.reconcile_capabilities(registry, refresh_source=False)
    try:
        runtime.start()
        outcome = scenario.fabric.chat(capsule_id='rocko', request_id='main-user-task',
                                       prompt='Have the team do the bounded assignments and review them.')
        assert outcome['status'] == 'completed', outcome
        result = _done(runtime, scenario.workflow_id)
        assert result['state'] == 'delivered', result
        turns = scenario.fabric.transcript(capsule_id='rocko')['turns']
        assert len(turns) == 2
        assert turns[0]['user']['content'].startswith('Have the team')
        assert turns[1]['user'] is None
        assert turns[1]['assistant']['content'].startswith(
            'The team finished and its work passed review.\n\nHost record for this turn: ')
        assert len(worker.requests) == 6
        assert all(turn['status'] == 'completed' for turn in turns)
        events = scenario.fabric.event_store.read_stream(
            session_stream_id(scenario.fabric._chat_capsule('rocko').session))
        assert not any(event.event_type == 'model.execution.paused' for event in events)
        config = scenario.controller._journal(scenario.workflow_id).snapshot()['config']
        root = runtime.delivery.journal.validate_workflow(config)
        assert root['origin']['kind'] == 'user_message'
        assert len(root['workflows']) == len(root['turns']) == 1
    finally:
        _stop(runtime)
    _clear(scenario.broker)


def test_mixed_history_pages_do_not_skip_interleaved_inputs(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _completed_without_delivery(scenario, runtime)
    notice = runtime.completion_notice(scenario.workflow_id)
    capsule = scenario.fabric._chat_capsule('rocko')
    stream = session_stream_id(capsule.session)
    # Canonical input records alone represent queued work. Their late status
    # events exercise paging without launching providers or inventing results.
    inputs = [('user-before', 'chat.user.message', 'first'),
              (notice.request_id, 'chat.notification.message', notice.content),
              ('user-after', 'chat.user.message', 'latest')]
    saved = []
    for request_id, kind, content in inputs:
        receipt = runtime.store.append_command(
            command_id='input-' + request_id, command={'input': request_id},
            stream_id=stream, stream_kind='session', session=capsule.session, operation_id=None,
            correlation_id=request_id, events=(HarnessEventSpec(kind, {'content': content}),))
        saved.append(runtime.store.read_correlation(stream, request_id)[0])
    runtime.store.append_command(command_id='late-first-status', command={'status': 'late'},
        stream_id=stream, stream_kind='session', session=capsule.session, operation_id=None,
        correlation_id='user-before', events=(HarnessEventSpec('chat.turn.failed', {'reason': 'fixture'}),))
    latest = scenario.fabric.transcript(capsule_id='rocko', limit=2)
    assert [t['request_id'] for t in latest['turns']] == [notice.request_id, 'user-after']
    assert latest['has_older']
    older = scenario.fabric.transcript(capsule_id='rocko', limit=2,
                                      before_sequence=latest['older_before_sequence'])
    assert [t['request_id'] for t in older['turns']] == ['user-before']
    first = scenario.fabric.transcript(capsule_id='rocko', limit=1,
                                      after_sequence=saved[0].sequence - 1)
    assert first['newer_after_sequence'] == saved[1].sequence - 1
    second = scenario.fabric.transcript(capsule_id='rocko', limit=1,
                                       after_sequence=first['newer_after_sequence'])
    assert second['turns'][0]['request_id'] == notice.request_id
    assert second['turns'][0]['user'] is None
    assert second['newer_after_sequence'] == saved[2].sequence - 1
    last = scenario.fabric.transcript(capsule_id='rocko', limit=1,
                                     after_sequence=second['newer_after_sequence'])
    assert last['turns'][0]['request_id'] == 'user-after'
