"""Native workflow integration tests through the application service registry."""

from collections import Counter
from collections.abc import Mapping
from copy import deepcopy
import threading
import time

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.orchestrator_application_services import (
    build_orchestrator_application_service_bindings,
)

from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear, _stop, _until


READ = 'orchestrators.read'
MANAGE = 'orchestrators.manage'


def _context(*, principal='user', cancel=None, deadline=None, remote=False):
    scopes = ('orchestrators:manage', 'orchestrators:read')
    identity = (
        ApplicationPrincipal(principal, 'http', scopes, True, True)
        if remote else ApplicationPrincipal.internal(principal, scopes)
    )
    return ApplicationServiceContext(
        request_id='workflow-api-test', principal=identity,
        cancel_event=cancel, deadline_monotonic_ns=deadline,
    )


def _registry(scenario, runtime=None):
    return build_application_service_registry(
        build_orchestrator_application_service_bindings(
            scenario.fabric, workflow_runtime=runtime,
        )
    )


def _invoke(registry, service, payload, context=None):
    return registry.invoke(service, context or _context(), payload)


def _ok(response):
    assert response.status == 200, response.error_code
    assert response.error_code is None
    return response.result


def _plain(value):
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _create(scenario, **overrides):
    return {
        'action': 'create_workflow', 'workflow_id': scenario.workflow_id,
        'owner_capsule_id': 'rocko', 'workloads': deepcopy(scenario.workloads),
        'policy': {'max_workers': 2, 'task_list_requested': False},
        'command_id': 'api-create', **overrides,
    }


def _journal(scenario):
    return deepcopy(scenario.controller._journal(scenario.workflow_id).snapshot())


def _read(registry, scenario, context=None):
    return _invoke(registry, READ, {
        'action': 'workflow', 'workflow_id': scenario.workflow_id,
    }, context)


def _run(registry, scenario, context=None, run_id='api-run'):
    return _invoke(registry, MANAGE, {
        'action': 'run_workflow', 'workflow_id': scenario.workflow_id,
        'run_id': run_id,
    }, context)


def _control(registry, scenario, control, context=None):
    return _invoke(registry, MANAGE, {
        'action': 'control_workflow', 'workflow_id': scenario.workflow_id,
        'control': control, 'command_id': 'api-' + control,
    }, context)


def test_create_read_exact_replay_and_requested_task_list(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry = _registry(scenario, runtime)
    payload = _create(scenario)
    original = deepcopy(payload)
    created = _ok(_invoke(registry, MANAGE, payload))
    assert payload == original
    assert created['completion'] is None
    assert created['dispatch'] == {'state': 'prepared', 'active': False}
    assert not created['workflow']['task_list']
    with pytest.raises(TypeError):
        created['workflow']['status'] = 'changed'

    before = _journal(scenario)
    assert _ok(_invoke(registry, MANAGE, payload)) == created
    assert _journal(scenario) == before
    changed = deepcopy(payload)
    changed['workloads'][0]['prompt'] = 'A different bounded assignment.'
    rejected = _invoke(registry, MANAGE, changed)
    assert rejected.status == 400
    assert rejected.error_code == 'orchestrators.manage.invalid_request'
    assert _journal(scenario) == before
    assert _ok(_read(registry, scenario))['workflow'] == created['workflow']

    second = _create(
        scenario, workflow_id='workflow-with-task-list',
        command_id='api-create-second',
        policy={'max_workers': 2, 'task_list_requested': True},
    )
    assert _ok(_invoke(registry, MANAGE, second))['workflow']['task_list']
    assert scenario.counts() == Counter()
    assert runtime.snapshot()['active_count'] == 0
    _clear(scenario.broker)


def test_default_binding_stays_cold_and_rejects_foreign_runtime(tmp_path):
    scenario = _Scenario(tmp_path / 'first', mode='approved')
    scenario.create()
    threads = set(threading.enumerate())
    registry = _registry(scenario)
    _ok(_read(registry, scenario))
    assert set(threading.enumerate()) <= threads  # Nothing new starts; an idle log-sync thread may retire.
    before = _journal(scenario)
    assert _run(registry, scenario).status == 409
    assert _journal(scenario) == before
    assert set(threading.enumerate()) <= threads
    assert scenario.counts() == Counter()
    _clear(scenario.broker)

    other = _Scenario(tmp_path / 'second', mode='approved')
    with pytest.raises(ValueError, match='different fabric'):
        build_orchestrator_application_service_bindings(
            scenario.fabric,
            workflow_runtime=BoundedWorkflowRuntime(other.controller),
        )


def test_async_owned_run_duplicate_and_http_disconnect(tmp_path, monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    cancelled = threading.Event()
    original = _Scenario.worker_reply

    def held(self, document):
        entered.set()
        assert release.wait(10), 'worker release deadline expired'
        return original(self, document)

    monkeypatch.setattr(_Scenario, 'worker_reply', held)
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry = _registry(scenario, runtime)
    try:
        runtime.start()
        started = time.monotonic()
        accepted = _ok(_run(
            registry, scenario, _context(cancel=cancelled, remote=True),
        ))
        assert time.monotonic() - started < 2
        assert not release.is_set()
        assert accepted['completion'] is None
        assert accepted['dispatch']['state'] in {'queued', 'active'}
        assert entered.wait(5)
        requests = _journal(scenario)['run_requests']
        assert requests
        duplicate = _ok(_run(registry, scenario))
        assert duplicate['completion'] is None
        assert _journal(scenario)['run_requests'] == requests
        cancelled.set()
        release.set()
        receipt = _plain(_until(lambda: runtime.completion(scenario.workflow_id)))
    finally:
        release.set()
        stopped = _stop(runtime)
    assert stopped['active_count'] == stopped['pending_count'] == 0
    assert scenario.counts() == Counter(wa=1, wb=1, ra=1, rb=1)
    persisted = _ok(_read(registry, scenario))
    assert _plain(persisted['completion']) == receipt
    assert _plain(runtime.completion(scenario.workflow_id)) == receipt
    assert persisted['workflow']['status'] == 'accepted'
    assert set(persisted['dispatch']) == {'state', 'active'}
    assert persisted['dispatch']['active'] is False
    assert _journal(scenario)['run_requests'] == requests
    _clear(scenario.broker)


@pytest.mark.parametrize('expired,expected_status', [(False, 409), (True, 408)])
def test_preflight_cancellation_leaves_no_intent(tmp_path, expired, expected_status):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry = _registry(scenario, runtime)
    cancelled = threading.Event()
    cancelled.set()
    context = _context(cancel=None if expired else cancelled,
                       deadline=1 if expired else None)
    before = _journal(scenario)
    assert not before['run_requests']
    try:
        runtime.start()
        response = _run(registry, scenario, context)
        assert response.status == expected_status
        if expired:
            assert response.error_code
        else:
            assert response.error_code == 'capability.cancelled'
        assert _journal(scenario) == before
        assert scenario.counts() == Counter()
    finally:
        _stop(runtime)
    _clear(scenario.broker)


def test_pause_prevents_new_run_and_cancel_is_explicit(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry = _registry(scenario, runtime)
    try:
        runtime.start()
        _ok(_control(registry, scenario, 'pause'))
        paused = _journal(scenario)
        rejected = _run(registry, scenario)
        assert rejected.status == 400
        assert rejected.error_code == 'orchestrators.manage.invalid_request'
        assert _journal(scenario)['run_requests'] == paused['run_requests']
        cancelled = _ok(_control(registry, scenario, 'cancel'))
        assert cancelled['workflow']['status'] == 'cancelled'
        terminal = _journal(scenario)
        assert terminal != paused
        assert terminal['run_requests'] == paused['run_requests']
        replay = _ok(_run(registry, scenario, run_id='after-cancel'))
        assert replay['workflow']['status'] == 'cancelled'
        assert _journal(scenario)['run_requests'] == terminal['run_requests']
        assert scenario.counts() == Counter()
    finally:
        _stop(runtime)
    _clear(scenario.broker)


def test_read_denial_precedes_projection_and_completion(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry = _registry(scenario, runtime)
    checks = []

    def deny(**kwargs):
        checks.append(kwargs)
        raise PermissionError('No content permission')

    def forbidden(*args, **kwargs):
        pytest.fail('Denied read reached projection or completion')

    monkeypatch.setattr(scenario.fabric, 'require_capsule_permission', deny)
    monkeypatch.setattr(scenario.controller, '_projection', forbidden)
    monkeypatch.setattr(runtime, 'completion', forbidden)
    assert _read(registry, scenario).status == 403
    assert checks == [{'principal_id': 'user', 'capsule_id': 'rocko',
                       'permission': 'read_content'}]


def test_workflow_directory_partial_final_page_counts_failed_stream(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry = _registry(scenario, runtime)
    calls = []

    def page(**kwargs):
        calls.append(kwargs)
        return {
            'items': [], 'failed_count': 1,
            'next_cursor': 'last-stream', 'has_more': False,
            'incomplete': True,
        }

    monkeypatch.setattr(runtime, 'newest_page', page)
    result = _ok(_invoke(registry, READ, {
        'action': 'workflows', 'capsule_id': 'rocko',
        'cursor': 'prior-stream', 'limit': 1,
    }))
    assert calls == [{'cursor': 'prior-stream', 'limit': 1, 'owner_capsule_id': 'rocko'}]
    assert _plain(result) == {
        'capsule_id': 'rocko', 'workflows': [],
        'next_cursor': 'last-stream', 'has_more': False,
        'scanned_count': 1, 'incomplete': True, 'failed_count': 1,
    }


def test_directory_summary_boundary_and_bounded_refill(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry = _registry(scenario, runtime)
    calls = []
    checks = []

    def summary_only(**kwargs):
        checks.append(kwargs)
        if kwargs['capsule_id'] != 'rocko' or kwargs['permission'] != 'receive_summary':
            raise PermissionError('Summary permission only')

    def page(**kwargs):
        calls.append(kwargs)
        if len(calls) == 2:
            return {'items': [], 'next_cursor': None, 'has_more': False}
        return {
            'items': [
                {'workflow_id': 'visible', 'owner_capsule_id': 'rocko'},
                {'workflow_id': 'hidden', 'owner_capsule_id': 'foreign-owner'},
            ],
            'next_cursor': 'next-stream', 'has_more': True,
        }

    monkeypatch.setattr(scenario.fabric, 'require_capsule_permission', summary_only)
    monkeypatch.setattr(runtime, 'newest_page', page)
    result = _ok(_invoke(registry, READ, {
        'action': 'workflows', 'capsule_id': 'rocko',
        'cursor': 'a-prior-stream', 'limit': 2,
    }))
    assert calls == [{'cursor': 'a-prior-stream', 'limit': 2, 'owner_capsule_id': 'rocko'},
                     {'cursor': 'next-stream', 'limit': 1, 'owner_capsule_id': 'rocko'}]
    assert checks == [{'principal_id': 'user', 'capsule_id': 'rocko',
                       'permission': 'receive_summary'}] * 3
    assert _plain(result) == {
        'capsule_id': 'rocko',
        'workflows': [{'workflow_id': 'visible', 'owner_capsule_id': 'rocko'}],
        'next_cursor': None, 'has_more': False, 'scanned_count': 2,
        'incomplete': False, 'failed_count': 0,
    }
    assert _invoke(registry, READ, {
        'action': 'workflows', 'capsule_id': 'foreign-owner',
    }).status == 403
    assert len(calls) == 2


def test_native_directory_cursor_advances_without_starting_runtime(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry = _registry(scenario, runtime)
    initial = runtime.snapshot()
    cursor = None
    cursors = set()
    found = []
    for _ in range(64):
        payload = {'action': 'workflows', 'capsule_id': 'rocko', 'limit': 1}
        if cursor is not None:
            payload['cursor'] = cursor
        page = _ok(_invoke(registry, READ, payload))
        assert 0 <= page['scanned_count'] <= 1
        assert all(row['owner_capsule_id'] == 'rocko' for row in page['workflows'])
        found.extend(row['workflow_id'] for row in page['workflows'])
        assert 'active_workflows' not in page
        if not page['has_more']:
            break
        cursor = page['next_cursor']
        assert cursor and cursor not in cursors
        cursors.add(cursor)
    else:
        pytest.fail('Native directory exceeded bounded pagination')
    assert found == [scenario.workflow_id]
    assert runtime.snapshot() == initial
    assert scenario.counts() == Counter()
    _clear(scenario.broker)


def test_managed_capsule_cannot_mutate_outside_branch(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.fabric.create_capsule(
        capsule_id='branch-a', parent_capsule_id='rocko',
        capsule_kind='sub_orchestrator', origin='delegated', name='branch-a',
        objective='Manage only this branch.', isolation_level='logical',
        project_ids=(), capability_ids=(MANAGE,), can_create_children=True,
        max_descendant_depth=2, command_id='create-branch-a',
    )
    scenario.create()
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry = _registry(scenario, runtime)
    context = _context(principal='capsule/branch-a')
    original_permission = scenario.fabric.require_capsule_permission

    def permitted_read(**kwargs):
        # Isolate management authority with an explicit content-permission spy.
        # The real management authority check remains intact.
        if kwargs == {'principal_id': 'capsule/branch-a', 'capsule_id': 'rocko',
                      'permission': 'read_content'}:
            return None
        return original_permission(**kwargs)

    monkeypatch.setattr(scenario.fabric, 'require_capsule_permission', permitted_read)
    _ok(_read(registry, scenario, context))
    before = _journal(scenario)
    for payload in (
        _create(scenario),
        {'action': 'run_workflow', 'workflow_id': scenario.workflow_id,
         'run_id': 'cross-branch-run'},
        {'action': 'control_workflow', 'workflow_id': scenario.workflow_id,
         'control': 'cancel', 'command_id': 'cross-branch-cancel'},
    ):
        response = _invoke(registry, MANAGE, payload, context)
        assert response.status == 403
        assert response.error_code == 'orchestrators.manage.permission_denied'
        assert _journal(scenario) == before
    assert scenario.counts() == Counter()
    _clear(scenario.broker)


def test_capabilities_advertise_native_workflow_actions(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    registry = _registry(scenario)
    read_capabilities = _ok(_invoke(registry, READ, {'action': 'capabilities'}))
    assert {'workflow', 'workflows'} <= set(read_capabilities['actions'])
    manage_capabilities = _ok(_invoke(registry, MANAGE, {'action': 'capabilities'}))
    assert {'create_workflow', 'run_workflow', 'control_workflow'} <= set(
        manage_capabilities['actions']
    )
    assert scenario.counts() == Counter()


@pytest.mark.parametrize('service,payload', [
    (READ, {'action': 'workflow', 'workflow_id': ''}),
    (READ, {'action': 'workflow', 'workflow_id': 'x' * 129}),
    (READ, {'action': 'workflow', 'workflow_id': '../invalid'}),
    (READ, {'action': 'workflow', 'workflow_id': 'workflow-under-test', 'extra': 1}),
    (READ, {'action': 'workflows', 'capsule_id': 'rocko', 'limit': 0}),
    (READ, {'action': 'workflows', 'capsule_id': 'rocko', 'limit': 33}),
    (READ, {'action': 'workflows', 'capsule_id': 'rocko', 'limit': True}),
    (READ, {'action': 'workflows', 'capsule_id': 'rocko', 'cursor': 7}),
    (MANAGE, {'action': 'run_workflow', 'workflow_id': 'workflow-under-test', 'run_id': ''}),
    (MANAGE, {'action': 'run_workflow', 'workflow_id': 'workflow-under-test', 'run_id': 'x' * 129}),
    (MANAGE, {'action': 'run_workflow', 'workflow_id': 'workflow-under-test', 'run_id': 'run', 'extra': True}),
    (MANAGE, {'action': 'control_workflow', 'workflow_id': 'workflow-under-test', 'control': 'destroy', 'command_id': 'bad-control'}),
])
def test_invalid_requests_leave_journal_unchanged(tmp_path, service, payload):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    registry = _registry(scenario)
    before = _journal(scenario)
    assert _invoke(registry, service, payload).status == 400
    assert _journal(scenario) == before
    assert scenario.counts() == Counter()


@pytest.mark.parametrize('policy', [
    {'max_workers': 0}, {'max_workers': 17}, {'max_workers': True},
    {'max_repair_rounds': -1}, {'max_repair_rounds': 5},
    {'deadline_seconds': 29}, {'deadline_seconds': 7201},
    {'task_list_requested': 1}, {'unknown_policy': True},
])
def test_invalid_policy_leaves_journal_unchanged(tmp_path, policy):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    registry = _registry(scenario)
    before = _journal(scenario)
    assert _invoke(registry, MANAGE, _create(scenario, policy=policy)).status == 400
    assert _journal(scenario) == before
    assert scenario.counts() == Counter()


def _completed_api_fixture(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    prepared = scenario.controller.read(scenario.workflow_id)
    scenario.run()
    runtime = BoundedWorkflowRuntime(scenario.controller)
    journal = scenario.controller._journal(scenario.workflow_id)
    runtime._complete(journal)
    completion = _plain(runtime.completion(scenario.workflow_id))
    assert completion['status'] == 'accepted'
    assert scenario.counts() == Counter(wa=1, wb=1, ra=1, rb=1)
    _, stream_id = runtime._completion_stream(journal)
    events = tuple(runtime.store.read_stream(stream_id))
    assert len(events) == 1
    assert events[0].event_type == 'workflow.completion'
    _clear(scenario.broker)
    return scenario, runtime, prepared, completion, stream_id, events


def _assert_coherent_api_completion(response, completion):
    public = response['workflow']
    assert _plain(response['completion']) == completion
    assert public['status'] == 'accepted'
    assert public['resource_status'] == 'clear'
    assert response['artifact_store'] == 'harness'
    assert response['current_round_read'] == {
        'capability_id': READ,
        'request': {
            'action': 'operation',
            'operation_id': completion['current_operation_id'],
        },
    }
    assert {
        'schema_version': public['schema_version'],
        'workflow_id': public['workflow_id'],
        'owner_capsule_id': public['owner_capsule_id'],
        'status': public['status'],
        'reason': public['reason'],
        'current_operation_id': public['current_operation_id'],
        'round_count': len(public['rounds']),
    } == completion
    assert set(response['dispatch']) == {'state', 'active'}
    assert response['dispatch']['active'] is False


def test_workflow_read_refreshes_stale_projection_once(tmp_path, monkeypatch):
    scenario, runtime, prepared, completion, stream_id, events = (
        _completed_api_fixture(tmp_path)
    )
    registry = _registry(scenario, runtime)
    before = _journal(scenario)
    prepared_before = _plain(prepared)
    real_read = scenario.controller.read
    reads = []

    def stale_first(workflow_id):
        reads.append(workflow_id)
        if len(reads) == 1:
            return prepared
        return real_read(workflow_id)

    monkeypatch.setattr(scenario.controller, 'read', stale_first)
    response = _ok(_read(registry, scenario))
    _assert_coherent_api_completion(response, completion)
    # Initial public projection, then one refresh. Completion validates its
    # own verified snapshot without another public read.
    assert reads == [scenario.workflow_id] * 2
    saved_response = _plain(response)
    with pytest.raises(TypeError):
        response['workflow']['status'] = 'ready'

    reads.clear()
    monkeypatch.setattr(scenario.controller, 'read', lambda workflow_id: (
        reads.append(workflow_id) or real_read(workflow_id)
    ))
    cached = _ok(_read(registry, scenario))
    _assert_coherent_api_completion(cached, completion)
    # An already matching projection needs no additional refresh.
    assert reads == [scenario.workflow_id]
    assert _plain(cached) == saved_response
    # Follow the host-provided read through the same permission-checked service.
    target = response['current_round_read']
    operation = _ok(_invoke(registry, target['capability_id'], _plain(target['request'])))
    assert operation['operation']['operation_id'] == completion['current_operation_id']
    assert operation['output_pages']
    assert all(page['artifact_store'] == 'harness' for page in operation['output_pages'].values())
    assert _plain(response) == saved_response
    assert _plain(prepared) == prepared_before
    assert _journal(scenario) == before
    assert tuple(runtime.store.read_stream(stream_id)) == events
    assert scenario.counts() == Counter(wa=1, wb=1, ra=1, rb=1)
    _clear(scenario.broker)


def test_controlled_stale_submit_projection_refreshes_without_execution(
    tmp_path, monkeypatch,
):
    scenario, runtime, prepared, completion, stream_id, events = (
        _completed_api_fixture(tmp_path)
    )
    registry = _registry(scenario, runtime)
    before = _journal(scenario)
    prepared_before = _plain(prepared)
    real_read = scenario.controller.read
    reads = []
    submissions = []

    def controlled_submit(workflow_id, run_id, *, not_before_at_ms, wait_for_message):
        submissions.append((workflow_id, run_id, not_before_at_ms, wait_for_message))
        return {'workflow': prepared, 'runtime': runtime.snapshot()}

    def counted_read(workflow_id):
        reads.append(workflow_id)
        return real_read(workflow_id)

    monkeypatch.setattr(runtime, 'submit', controlled_submit)
    monkeypatch.setattr(scenario.controller, 'read', counted_read)
    response = _ok(_run(registry, scenario, run_id='stale-submit'))
    _assert_coherent_api_completion(response, completion)
    assert submissions == [(scenario.workflow_id, 'stale-submit', None, None)]
    # Completion validates its own snapshot before one public refresh.
    assert reads == [scenario.workflow_id]
    assert _plain(prepared) == prepared_before
    assert _journal(scenario) == before
    assert tuple(runtime.store.read_stream(stream_id)) == events
    assert scenario.counts() == Counter(wa=1, wb=1, ra=1, rb=1)
    _clear(scenario.broker)


def test_workflow_read_rejects_projection_still_conflicting_after_refresh(
    tmp_path, monkeypatch,
):
    scenario, runtime, prepared, completion, stream_id, events = (
        _completed_api_fixture(tmp_path)
    )
    registry = _registry(scenario, runtime)
    before = _journal(scenario)
    real_read = scenario.controller.read
    inconsistent = _plain(real_read(scenario.workflow_id))
    inconsistent['reason'] = 'Injected projection disagreement'
    assert inconsistent['reason'] != completion['reason']
    reads = []

    def conflicting_refresh(workflow_id):
        reads.append(workflow_id)
        if len(reads) == 1:
            return prepared
        # Completion uses the real projection directly; only the public API
        # reads are replaced here to exercise a still-conflicting refresh.
        assert len(reads) == 2, 'Unexpected repeated projection refresh'
        return inconsistent

    monkeypatch.setattr(scenario.controller, 'read', conflicting_refresh)
    response = _read(registry, scenario)
    assert response.status == 409
    assert response.error_code == 'orchestrators.workflow_conflict'
    assert reads == [scenario.workflow_id] * 2
    assert _journal(scenario) == before
    assert tuple(runtime.store.read_stream(stream_id)) == events
    assert scenario.counts() == Counter(wa=1, wb=1, ra=1, rb=1)
    _clear(scenario.broker)


def test_ready_workflow_without_completion_does_not_reread(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry = _registry(scenario, runtime)
    before = _journal(scenario)
    real_read = scenario.controller.read
    prepared = _plain(real_read(scenario.workflow_id))
    reads = []

    def counted_read(workflow_id):
        reads.append(workflow_id)
        return real_read(workflow_id)

    monkeypatch.setattr(scenario.controller, 'read', counted_read)
    response = _ok(_read(registry, scenario))
    assert response['completion'] is None
    assert _plain(response['workflow']) == prepared
    assert response['workflow']['status'] == 'ready'
    assert response['artifact_store'] == 'harness'
    assert response['current_round_read'] is None
    assert reads == [scenario.workflow_id]
    assert set(response['dispatch']) == {'state', 'active'}
    assert response['dispatch']['active'] is False
    assert _journal(scenario) == before
    assert scenario.counts() == Counter()
    _clear(scenario.broker)
