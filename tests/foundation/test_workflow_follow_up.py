"""Owner handoff guidance must not hide recovery or claim queued work is done."""

from copy import deepcopy
from dataclasses import replace
import threading

import pytest

from agent_rocko.orchestrator_application_services import _workflow_follow_up, _WorkflowReadObservations
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import (
    MANAGE, _context, _create, _invoke, _ok, _read, _registry, _run,
)
from .test_orchestration_workflow_runtime import _clear, _stop, _until


@pytest.fixture
def active():
    return {
        'workflow': {'workflow_id': 'work', 'owner_capsule_id': 'rocko',
                     'status': 'active', 'desired_control': 'active', 'has_run_request': True},
        'completion': None,
        'delivery': {'state': 'waiting_workflow', 'service': {'state': 'running'},
                     'remaining_automatic_turns': 3},
        'runtime': {'state': 'running', 'cleanup_workflows': []},
        'principal_id': 'capsule/rocko',
    }


def test_owner_can_yield_but_status_reads_remain_available(active):
    before = deepcopy(active)
    result = _workflow_follow_up(**active)
    assert result['action'] == 'await_notification'
    assert 'end this turn now' in result['guidance']
    assert 'explicit user status request' in result['guidance']
    assert 'This is not completion' in result['guidance']
    assert active == before


@pytest.mark.parametrize('group,key,value', [
    ('workflow', 'has_run_request', False),
    ('workflow', 'desired_control', 'paused'),
    ('workflow', 'status', 'cleanup_required'),
    ('runtime', 'state', 'stopped'),
    ('runtime', 'state', 'cleanup_required'),
    ('runtime', 'cleanup_workflows', ['work']),
    ('delivery', 'state', 'failed'),
    ('delivery', 'state', 'waiting_approval'),
    ('delivery', 'remaining_automatic_turns', 0),
    ('service', 'state', 'stopped'),
    ('service', 'state', 'retrying'),
])
def test_no_automatic_return_promise_when_work_or_delivery_needs_attention(active, group, key, value):
    target = active['delivery']['service'] if group == 'service' else active[group]
    target[key] = value
    assert _workflow_follow_up(**active)['action'] != 'await_notification'


def test_other_caller_and_legacy_workflow_are_not_promised_owner_notification(active):
    active['principal_id'] = 'capsule/another'
    assert _workflow_follow_up(**active)['action'] == 'report_state'
    active['principal_id'] = 'capsule/rocko'
    active['delivery'] = None
    assert _workflow_follow_up(**active)['action'] == 'report_state'


@pytest.mark.parametrize('status', ['accepted', 'blocked', 'cancelled'])
def test_terminal_evidence_is_available_even_during_delivery_or_after_service_stop(active, status):
    active['workflow']['status'] = status
    active['completion'] = {'status': status}
    active['delivery']['state'] = 'delivering'
    active['runtime']['state'] = 'stopped'
    assert _workflow_follow_up(**active)['action'] == 'inspect_results'


def test_service_handoff_read_and_completion_preserve_background_execution(tmp_path, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    original = _Scenario.worker_reply

    def held(self, document):
        entered.set()
        assert release.wait(20), 'test must release the worker'
        return original(self, document)

    monkeypatch.setattr(_Scenario, 'worker_reply', held)
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry = _registry(scenario, runtime)
    _ok(_invoke(registry, MANAGE, _create(scenario, notify_owner=True)))
    owner = replace(_context(principal='capsule/rocko'), operation_id='owner-turn',
                    mediated_workload_id='owner-work', mediated_lease_id='owner-lease',
                    mediated_fencing_token=1)
    assert _ok(_read(registry, scenario, owner))['follow_up']['action'] == 'not_started'
    try:
        runtime.start()
        # Operator submission does not promise notification to the operator.
        started = _ok(_run(registry, scenario))
        assert started['follow_up']['action'] == 'report_state'
        assert entered.wait(5)
        assert _ok(_read(registry, scenario, owner))['follow_up']['action'] == 'await_notification'
        # A new, explicit status request is still served, not blocked or cached.
        repeated = _ok(_read(registry, scenario, owner))
        assert repeated['workflow']['has_run_request']
        assert repeated['follow_up']['observation'] == 'workflow_snapshot_unchanged_in_this_turn'
        next_turn = replace(owner, mediated_workload_id='next-user-request')
        assert 'observation' not in _ok(_read(registry, scenario, next_turn))['follow_up']
        release.set()
        _until(lambda: runtime.completion(scenario.workflow_id))
        finished = _ok(_read(registry, scenario, owner))
        assert finished['follow_up']['action'] == 'inspect_results'
        assert finished['completion']['status'] == 'accepted'
        assert 'observation' not in finished['follow_up']
    finally:
        release.set()
        _stop(runtime)
    _clear(scenario.broker)


def test_workflow_observations_track_content_and_isolate_owned_turns():
    observations = _WorkflowReadObservations()
    context = replace(_context(principal='capsule/rocko'), operation_id='turn',
                      mediated_workload_id='work', mediated_lease_id='lease', mediated_fencing_token=1)
    workflow = {'workflow_id': 'flow', 'revision': 3, 'outputs': {}}
    assert not observations.repeated(context, workflow)
    assert observations.repeated(context, deepcopy(workflow))
    # A finished child changes progress even if the top-level revision is unchanged.
    changed = {**workflow, 'outputs': {'child': {'artifact': 'new-result'}}}
    assert not observations.repeated(context, changed)
    assert observations.repeated(context, changed)
    for other in (replace(context, operation_id='another-turn'),
                  replace(context, mediated_workload_id='another-work'),
                  replace(context, mediated_fencing_token=2),
                  replace(context, principal=_context(principal='capsule/other').principal)):
        assert not observations.repeated(other, changed)
    assert not observations.repeated(_context(principal='capsule/rocko'), changed)
    assert not observations.repeated(None, changed)
    assert len(observations._seen) == 5


def test_workflow_observations_are_bounded_and_reset_after_eviction():
    observations = _WorkflowReadObservations()
    context = replace(_context(principal='capsule/rocko'), operation_id='turn',
                      mediated_workload_id='work', mediated_lease_id='lease', mediated_fencing_token=1)
    for index in range(129):
        assert not observations.repeated(context, {'workflow_id': str(index)})
    assert len(observations._seen) == 128
    assert not observations.repeated(context, {'workflow_id': '0'})
    assert observations.repeated(context, {'workflow_id': '128'})
