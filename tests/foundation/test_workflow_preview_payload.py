"""A model can preview the same bounded multi-assignment input it can create."""
import json
import time

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import _registry


def _tool(services, version, principal='system'):
    catalog = application_service_tool_catalog(
        services, principal_id=principal, discovery_version=version)
    return default_mediated_tool_registry(
        application_tool_catalog=catalog, discovery_version=version,
    ).resolve('application.orchestrators.read', '1.0.0')


def _context(tmp_path):
    return MediatedToolContext(
        workspace_root=tmp_path, operation_id='preview', workload_id='preview',
        invocation_id='preview', lease_id='preview', fencing_token=1,
        started_at_ns=time.time_ns())


def test_multi_assignment_preview_reaches_real_service_without_running_or_creating(tmp_path):
    scenario = _Scenario(tmp_path)
    for spec in scenario.workloads:
        spec['prompt'] += ' Supplied public finding; propose a case, not an executed test.' * 25
    payload = {'action': 'workload_context', 'owner_capsule_id': 'rocko',
               'workloads': scenario.workloads, 'policy': {'max_workers': 2}}
    args = {'payload_json': json.dumps(payload)}
    assert 4096 < len(args['payload_json']) < 32768
    services = _registry(scenario)
    with pytest.raises(ValueError, match='too long'):
        _tool(services, 38).definition.validate_arguments(args)
    tool = _tool(services, 39)
    result = tool.handler(_context(tmp_path), tool.definition.validate_arguments(args))['result']
    assert result['provider_called'] is result['workflow_created'] is False
    assert result == scenario.controller.preview_context(
        owner_capsule_id='rocko', workloads=scenario.workloads, policy=payload['policy'])
    assert scenario.controller._journal(scenario.workflow_id)._read() is None
    assert scenario.worker.requests == scenario.reviewer.requests == []
    scenario.create()
    assert scenario.worker.requests == scenario.reviewer.requests == []


@pytest.mark.parametrize('body,reason', [('x' * 32769, 'too long'), ('\U0001f600' * 20000, 'byte limit')],
                         ids=['characters', 'utf8-bytes'])
def test_larger_preview_retains_character_and_encoded_byte_limits(tmp_path, body, reason):
    tool = _tool(_registry(_Scenario(tmp_path)), 39)
    with pytest.raises(ValueError, match=reason):
        tool.definition.validate_arguments({'payload_json': body})


def test_larger_preview_retains_capsule_visibility_and_read_only_effect(tmp_path):
    scenario = _Scenario(tmp_path)
    tool = _tool(_registry(scenario), 39, principal='capsule/private-observer')
    assert tool.definition.effect == 'read_only'
    assert not tool.definition.approval_required
    args = {'payload_json': json.dumps({'action': 'workload_context',
            'owner_capsule_id': 'rocko', 'workloads': scenario.workloads})}
    with pytest.raises(ApplicationServiceError, match='not authorized'):
        tool.handler(_context(tmp_path), tool.definition.validate_arguments(args))
    assert scenario.worker.requests == scenario.reviewer.requests == []
    assert scenario.controller._journal(scenario.workflow_id)._read() is None


@pytest.mark.parametrize('principal,live,resolve_expected', [
    ('capsule/rocko', False, False), ('capsule/rocko', True, True),
    ('capsule/workflow-wa', False, False), ('capsule/workflow-wa', True, False),
])
def test_authorized_capsule_preview_without_owned_origin_excludes_task_overhead(
        tmp_path, monkeypatch, principal, live, resolve_expected):
    from dataclasses import replace
    import agent_rocko.orchestrator_application_services as services
    from .test_orchestration_workflow_services import READ, _context as service_context, _invoke, _ok

    scenario = _Scenario(tmp_path)
    scenario.worker.context_tokens = 16384
    checked, resolved = [], []
    monkeypatch.setattr(scenario.fabric, 'require_capsule_permission', lambda **kw: checked.append(kw))
    real_resolve = services.resolve_workflow_continuation

    def resolve(*args, **kwargs):
        resolved.append(kwargs['owner_capsule_id'])
        return real_resolve(*args, **kwargs)

    monkeypatch.setattr(services, 'resolve_workflow_continuation', resolve)
    context = replace(service_context(principal=principal), operation_id='preview',
        mediated_workload_id='preview' if live else None,
        mediated_lease_id='preview-lease' if live else None,
        mediated_fencing_token=1 if live else None)
    result = _ok(_invoke(_registry(scenario), READ,
        {'action': 'workload_context', 'owner_capsule_id': 'rocko', 'workloads': scenario.workloads}, context))
    assert bool(resolved) is resolve_expected
    assert {r['capsule_id'] for r in checked} == {'rocko', *(s['capsule_id'] for s in scenario.workloads)}
    assert all(not r['evidence_capacity']['original_request_included']
               for r in result['workloads'] if r['status'] == 'estimated')
    assert scenario.worker.requests == scenario.reviewer.requests == []
    assert scenario.broker.snapshot()['active_count'] == 0
    assert scenario.controller._journal(scenario.workflow_id)._read() is None


def test_live_owned_preview_keeps_canonical_request_validation(tmp_path, monkeypatch):
    from dataclasses import replace
    import agent_rocko.orchestrator_application_services as services
    from .test_task_workspace_authorization import setup_task
    from .test_orchestration_workflow_services import READ, _context as service_context, _invoke, _ok

    env = setup_task(tmp_path, monkeypatch)
    env.worker.context_tokens = 16384
    config = env.controller._journal('workspace-task').snapshot()['config']
    monkeypatch.setattr(env.fabric, 'require_capsule_permission', lambda **kw: None)
    continuation = {'origin': config['original_request']['origin']}
    monkeypatch.setattr(services, 'resolve_workflow_continuation', lambda *args, **kw: continuation)
    # A preview runs creation's own assignment check, so a task-origin editing worker needs the same file_scopes the
    # created workflow carries (workflow_workspace_scopes.validate_assignments); the origin check below is the point.
    payload = {'action': 'workload_context', 'owner_capsule_id': 'owner', 'workloads': config['original_workloads'],
               'policy': {'file_scopes': config['policy']['file_scopes']}}
    context = replace(service_context(principal='capsule/owner'), operation_id='preview',
        mediated_workload_id='live', mediated_lease_id='preview-lease', mediated_fencing_token=1)
    row = _ok(_invoke(env.services, READ, payload, context))['workloads'][0]
    assert row['evidence_capacity']['original_request_included'] and row['evidence_capacity']['workspace_grant_included']
    continuation['origin'] = {**continuation['origin'], 'event_hash': '0' * 64}
    response = _invoke(env.services, READ, payload, context)
    assert not response.ok and 'canonical event differs' in response.error_message
    assert not env.worker.requests and not env.reviewer.requests and not env.native.calls
