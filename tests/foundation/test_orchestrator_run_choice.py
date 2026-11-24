"""Generic workflow-run mistakes correct before approval without executing twice."""
from dataclasses import replace
import json

import pytest

from agent_rocko.corrective_tool_schema import corrective_tool_id
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import (
    MediatedToolApprovalRequired, MediatedToolExecutionError, MediatedToolPermissionDenied,
)
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_application_services import _specialist_service
from .test_mediated_context_rollover import _request
from .test_mediated_tool_execution import _executor, _turn_runner, _ScriptedProvider
from .test_orchestrator_tool_preflight import environment, registry_for, invocation


SOURCE = 'application.orchestrators.manage'
TARGET = 'application.orchestrators.run_workflow'
RUN = {'workflow_id': 'observed-workflow', 'run_id': 'one-exact-run'}
GENERIC = {'payload_json': json.dumps({'action': 'run_workflow', **RUN})}


def generic_call(env, registry, *, name='generic-run'):
    version = registry._entries[SOURCE].definition.version
    return invocation(env, GENERIC['payload_json'], version=version, name=name)


def test_new_generic_run_refuses_before_approval_or_preparation_and_replays(tmp_path):
    env, calls = environment(tmp_path), []
    registry = registry_for(47, calls)
    executor, call = _executor(env, registry), generic_call(env, registry)
    terminal_hashes = []
    for replayed in (False, True):
        with pytest.raises(MediatedToolExecutionError) as failure:
            executor.execute(call, env.binding)
        receipt = failure.value.receipt
        assert receipt.error_code == 'invalid_arguments' and receipt.decision == 'deny'
        assert receipt.prepared_event_hash is None and receipt.approval_id is None
        assert receipt.replayed is replayed and TARGET in failure.value.failure_detail
        terminal_hashes.append(receipt.terminal_event_hash)
    assert terminal_hashes[0] == terminal_hashes[1]
    assert [e.event_type for e in executor.events_for_invocation(call.invocation_id)] == ['mediated_tool.failed']
    assert calls == []


def test_old_generic_run_and_other_effects_still_require_exact_approval(tmp_path):
    env, calls = environment(tmp_path), []
    old = registry_for(46, calls)
    with pytest.raises(MediatedToolApprovalRequired):
        _executor(env, old).execute(generic_call(env, old, name='old-run'), env.binding)
    current = registry_for(47, calls)
    memory = invocation(env, json.dumps({'action': 'memory_save'}),
        version=current._entries[SOURCE].definition.version, name='memory-effect')
    with pytest.raises(MediatedToolApprovalRequired):
        _executor(env, current).execute(memory, env.binding)
    assert calls == []


@pytest.mark.parametrize('missing', [True, False])
def test_missing_or_more_privileged_target_never_redirects(tmp_path, monkeypatch, missing):
    from agent_rocko import mediated_application_services as service_tools
    original = service_tools._all_tool_projections
    def limited(*args, **kwargs):
        rows = original(*args, **kwargs)
        if missing:
            return tuple(row for row in rows if row[0].tool_id != TARGET)
        return tuple((replace(tool, argument_schema=tool.as_dict()['argument_schema'],
                              required_authorities=tuple(sorted((*tool.required_authorities, 'additional.permission')))), actions, action)
                     if tool.tool_id == TARGET else (tool, actions, action)
                     for tool, actions, action in rows)
    monkeypatch.setattr(service_tools, '_all_tool_projections', limited)
    env, calls = environment(tmp_path), []
    registry = registry_for(47, calls)
    with pytest.raises(MediatedToolApprovalRequired):
        _executor(env, registry).execute(generic_call(env, registry), env.binding)
    assert calls == []


def test_non_capsule_generic_run_keeps_approval(tmp_path):
    env, calls = environment(tmp_path), []
    services = _specialist_service('orchestrators.manage', calls)
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id='user', discovery_version=47), discovery_version=47)
    assert registry._entries[TARGET].definition.approval_required
    with pytest.raises(MediatedToolApprovalRequired):
        _executor(env, registry).execute(generic_call(env, registry), env.binding)
    assert calls == []


def test_correction_promotes_exact_typed_run_and_survives_interruption(tmp_path):
    env, calls = environment(tmp_path), []
    registry = registry_for(47, calls)
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('generic-attempt', 'application_orchestrators_manage', GENERIC),)),
        ('', (ModelToolCall('typed-attempt', 'application_orchestrators_run_workflow', RUN),)),
        ('Run requested.', ()),
    ])
    provider.context_tokens = 16384
    request = replace(_request('workflow-run-correction'), max_output_tokens=2048)
    runner, _ = _turn_runner(env, provider, registry)
    original = runner._context_messages
    def interrupt(base, messages, sha, turn, promoted, **kwargs):
        if turn == 2:
            assert promoted == {TARGET}
            raise RuntimeError('after durable input rejection')
        return original(base, messages, sha, turn, promoted, **kwargs)
    runner._context_messages = interrupt
    with pytest.raises(RuntimeError, match='after durable input rejection'):
        runner.run(request)
    assert len(provider.requests) == 1 and calls == []
    resumed, _ = _turn_runner(env, provider, registry)
    outcome = resumed.run(request)
    assert len(provider.requests) == 3
    assert outcome.tool_receipts[0].replayed and outcome.tool_receipts[0].decision == 'deny'
    assert outcome.tool_receipts[1].decision == 'allow'
    assert calls == [{'principal_id': 'capsule/rocko', 'payload': {'action': 'run_workflow', **RUN}}]
    advertised = next(tool for tool in provider.requests[1].tools if tool.name == 'application_orchestrators_run_workflow')
    assert advertised.as_dict()['parameters'] == registry.schema(TARGET, env.binding)['argument_schema']
    assert resumed.run(request).replayed and len(provider.requests) == 3 and len(calls) == 1


def test_schema_correction_keeps_old_sources_and_binding_authority(tmp_path):
    env, calls = environment(tmp_path), []
    registry = registry_for(47, calls)
    with pytest.raises(MediatedToolExecutionError) as failure:
        _executor(env, registry).execute(generic_call(env, registry), env.binding)
    receipt = failure.value.receipt
    assert corrective_tool_id(SOURCE, '1.4.0', GENERIC, receipt, {TARGET}) == TARGET
    assert corrective_tool_id(SOURCE, '1.4.0', GENERIC, receipt, set()) is None
    for version in ('1.2.0', '1.3.0', '1.5.0', '1.6.0'):
        assert corrective_tool_id(SOURCE, version, GENERIC, receipt, {TARGET}) is None
    restricted = replace(env, binding=replace(env.binding, role=replace(env.binding.role,
        authorities=tuple(a for a in env.binding.role.authorities if a != 'application.service.invoke'))))
    call = restricted.invocation('unauthorized-typed', tool_id=TARGET, arguments=RUN)
    with pytest.raises(MediatedToolPermissionDenied):
        _executor(restricted, registry).execute(call, restricted.binding)
    assert calls == []
