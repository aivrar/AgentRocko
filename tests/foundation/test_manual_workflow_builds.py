"""Manual build grants are local, durable, bounded, and fixed before execution."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationPrincipal
from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.task_build_authorization import TaskBuildAuthorization
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear
from .test_orchestration_workflow_services import _registry, _create, _invoke, _ok, _plain, _context, MANAGE, READ


def create_manual(scenario, runtime):
    registry = _registry(scenario, runtime)
    payload = _create(scenario, notify_owner=True)
    _ok(_invoke(registry, MANAGE, payload))
    return registry, payload


def grant_payload(workflow_id, maximum=1):
    return {'action': 'authorize_workflow_builds', 'workflow_id': workflow_id,
            'isolated_builds': {'max_candidates': maximum}}


@pytest.mark.parametrize('run_requested', [False, True])
def test_discarded_manual_plan_keeps_completion_without_unnecessary_model_turn(tmp_path, run_requested):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry, _ = create_manual(scenario, runtime)
    _ok(_invoke(registry, MANAGE, grant_payload(scenario.workflow_id)))
    journal = scenario.controller._journal(scenario.workflow_id)
    if run_requested:
        journal.request_run('queued-run', command_id='queued', requested_at_ns=1)
    runtime.control(scenario.workflow_id, 'cancel', 'discard')
    runtime._complete(journal)
    notice = runtime.completion_notice(scenario.workflow_id)
    assert notice.as_dict()['completion']['round_count'] == 0
    result = runtime.delivery.deliver_one(scenario.workflow_id)
    if run_requested:
        assert result['state'] == 'delivered'
        assert len(scenario.bootstrap_worker.requests) == 1
    else:
        assert result['state'] == 'cancelled'
        assert result['reason'] == 'unused_manual_workflow'
        assert not scenario.bootstrap_worker.requests
        assert not runtime.delivery.journal.validate_workflow(journal.snapshot()['config'])['turns']
    rebuilt = BoundedWorkflowRuntime(scenario.controller)
    assert rebuilt.delivery.deliver_one(scenario.workflow_id) == result
    assert rebuilt.completion_notice(scenario.workflow_id) == notice
    assert len(scenario.bootstrap_worker.requests) == int(run_requested)
    _clear(scenario.broker)


def test_manual_permission_is_explicit_exact_and_durable(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry, create = create_manual(scenario, runtime)
    authority = scenario.fabric.task_build_authority
    read = {'action': 'workflow_builds', 'workflow_id': scenario.workflow_id}
    assert _ok(_invoke(registry, READ, read))['build_authorization']['state'] == 'available'
    before = deepcopy(scenario.controller._journal(scenario.workflow_id).snapshot())
    payload = grant_payload(scenario.workflow_id)
    original = _plain(_ok(_invoke(registry, MANAGE, payload)))
    assert original['build_authorization'] == {'state': 'granted', 'max_candidates': 1, 'reserved_candidates': 0}
    assert _plain(_ok(_invoke(registry, MANAGE, payload))) == original
    assert _invoke(registry, MANAGE, grant_payload(scenario.workflow_id, 2)).status == 409
    _ok(_invoke(registry, MANAGE, create))
    assert scenario.controller._journal(scenario.workflow_id).snapshot() == before
    assert TaskBuildAuthorization(runtime).workflow_status(scenario.workflow_id)['state'] == 'granted'
    records = authority._records(scenario.fabric._chat_capsule('rocko'), authority._workflow_request(scenario.workflow_id))
    assert len(records) == 1 and records[0].payload['schema_version'] == 2
    assert not scenario.counts()
    _clear(scenario.broker)


@pytest.mark.parametrize('principal,remote', [('capsule/rocko', False), ('system', False), ('user', True)])
def test_model_system_and_remote_calls_cannot_grant_manual_builds(tmp_path, principal, remote):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry, _ = create_manual(scenario, runtime)
    result = _invoke(registry, MANAGE, grant_payload(scenario.workflow_id), _context(principal=principal, remote=remote))
    assert result.status == 403
    assert scenario.fabric.task_build_authority.workflow_status(scenario.workflow_id)['state'] == 'available'
    assert not scenario.counts()
    _clear(scenario.broker)


def test_manual_run_intent_prevents_late_grant_and_expiry_cannot_be_extended(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry, _ = create_manual(scenario, runtime)
    journal = scenario.controller._journal(scenario.workflow_id)
    journal.request_run('already-requested', command_id='run', requested_at_ns=1)
    assert _invoke(registry, MANAGE, grant_payload(scenario.workflow_id)).status == 409
    assert scenario.fabric.task_build_authority.workflow_status(scenario.workflow_id)['state'] == 'unavailable'
    assert not scenario.counts()

    other = _Scenario(tmp_path / 'expiry', mode='approved')
    other_runtime = BoundedWorkflowRuntime(other.controller)
    other_registry, _ = create_manual(other, other_runtime)
    payload = grant_payload(other.workflow_id)
    original = _ok(_invoke(other_registry, MANAGE, payload))
    authority = other.fabric.task_build_authority
    record = authority._records(other.fabric._chat_capsule('rocko'), authority._workflow_request(other.workflow_id))[0]
    monkeypatch.setattr('agent_rocko.task_build_authorization.time', SimpleNamespace(time_ns=lambda: record.payload['expires_at_ns']))
    replay = _ok(_invoke(other_registry, MANAGE, payload))
    assert replay['grant'] == original['grant']
    assert replay['build_authorization']['state'] == 'expired'
    _clear(scenario.broker)
    _clear(other.broker)


def test_legacy_manual_workflow_create_replay_keeps_its_root_and_gains_no_grant(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    from agent_rocko.workflow_delivery_origin import resolve_workflow_continuation
    payload = _create(scenario, notify_owner=True)
    continuation = resolve_workflow_continuation(runtime, _context(), owner_capsule_id='rocko', command_id=payload['command_id'])
    scenario.controller.create(workflow_id=scenario.workflow_id, owner_capsule_id='rocko',
        workloads=scenario.workloads, policy=payload['policy'], command_id=payload['command_id'], _continuation=continuation)
    before = scenario.controller._journal(scenario.workflow_id).snapshot()
    registry = _registry(scenario, runtime)
    _ok(_invoke(registry, MANAGE, payload))
    assert scenario.controller._journal(scenario.workflow_id).snapshot() == before
    with pytest.raises(MediatedToolPermissionDenied, match='new manual workflow'):
        scenario.fabric.task_build_authority.grant_workflow(
            ApplicationPrincipal.internal('user', ('orchestrators:manage',)),
            workflow_id=scenario.workflow_id, options={'max_candidates': 1})
    _clear(scenario.broker)
