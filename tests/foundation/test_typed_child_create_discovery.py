"""Prefer existing task-budgeted child creation without broadening approvals."""
from dataclasses import replace

import pytest

from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.application_services import ApplicationServiceDefinition, ApplicationServiceRegistry
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import (
    MediatedToolApprovalRequired, MediatedToolExecutionError, MediatedToolPermissionDenied,
)
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from .test_orchestrator_run_approval_fallback import service_registry
from .test_mediated_application_services import _status
from .test_mediated_tool_execution import _executor
from .test_orchestrator_tool_preflight import environment

GENERIC = 'application.orchestrators.manage'
TYPED = 'application.orchestrators.create'
CHILD = dict(capsule_id='resource-reader', capsule_kind='worker',
             name='Resource reader', objective='Inspect current hardware.',
             capability_ids=[], can_create_children=False, command_id='create-reader')


def registry(calls, version=83, *, principal='capsule/rocko'):
    catalog = application_service_tool_catalog(service_registry(calls),
        principal_id=principal, discovery_version=version)
    return default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=version)


def generic_call(env, registry, payload):
    definition = registry._entries[GENERIC].definition
    return env.invocation('generic-create', tool_id=GENERIC, tool_version=definition.version,
                          arguments={'payload': {'action': 'create', 'origin': 'delegated',
                              'isolation_level': 'logical', **payload}})


@pytest.mark.parametrize('defaults', ({}, {'origin': 'delegated', 'isolation_level': 'logical'}))
def test_own_expressible_generic_create_is_rejected_before_approval(tmp_path, defaults):
    env, calls = environment(tmp_path), []
    tools = registry(calls)
    executor = _executor(env, tools)
    call = generic_call(env, tools, {**CHILD, 'parent_capsule_id': 'rocko', **defaults})
    with pytest.raises(MediatedToolExecutionError) as failure:
        executor.execute(call, env.binding)
    assert failure.value.code == 'invalid_arguments'
    assert 'application.orchestrators.create' in failure.value.failure_detail
    assert 'finite capsule budget' in failure.value.failure_detail
    assert failure.value.receipt.prepared_event_hash is None
    assert failure.value.receipt.approval_id is None and not calls
    assert [e.event_type for e in executor.events_for_invocation(call.invocation_id)] == ['mediated_tool.failed']


def test_typed_create_still_dispatches_as_coordination_with_fixed_parent(tmp_path):
    env, calls = environment(tmp_path), []
    tools = registry(calls)
    definition = tools._entries[TYPED].definition
    call = env.invocation('typed-create', tool_id=TYPED, tool_version=definition.version,
                          arguments=CHILD)
    result = _executor(env, tools).execute(call, env.binding)
    assert result.receipt.decision == 'allow' and result.receipt.approval_id is None
    assert len(calls) == 1
    assert calls[0][0].coordination_action == 'create'
    assert calls[0][1]['parent_capsule_id'] == 'rocko'
    assert calls[0][1]['capability_ids'] == []


@pytest.mark.parametrize('change', [{'parent_capsule_id': 'other-parent'},
                                  {'capability_ids': ['not-owned-capability']},
                                  {'origin': 'imported'}])
def test_nonexpressible_request_keeps_exact_approval_fallback(tmp_path, change):
    env, calls = environment(tmp_path), []
    tools = registry(calls)
    executor = _executor(env, tools)
    call = generic_call(env, tools, {**CHILD, 'parent_capsule_id': 'rocko', **change})
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(call, env.binding)
    assert not calls
    assert [e.event_type for e in executor.events_for_invocation(call.invocation_id)] == ['mediated_tool.approval_required']


def test_old_discovery_generic_create_retains_approval(tmp_path):
    env, calls = environment(tmp_path), []
    tools = registry(calls, 82)
    executor = _executor(env, tools)
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(generic_call(env, tools, {**CHILD, 'parent_capsule_id': 'rocko'}), env.binding)
    assert not calls


def test_absent_typed_tool_keeps_generic_fallback(tmp_path):
    env, calls = environment(tmp_path), []
    services = service_registry(calls)
    catalog = application_service_tool_catalog(services, principal_id='capsule/rocko', discovery_version=83)
    tools = MediatedToolRegistry()
    catalog.register_into(tools, excluded_tool_ids=frozenset({TYPED}))
    tools.seal()
    with pytest.raises(MediatedToolApprovalRequired):
        _executor(env, tools).execute(generic_call(env, tools,
            {**CHILD, 'parent_capsule_id': 'rocko'}), env.binding)
    assert not calls


def test_existing_role_authority_boundary_still_denies_typed_create(tmp_path):
    env, calls = environment(tmp_path), []
    tools = registry(calls)
    definition = tools._entries[TYPED].definition
    excluded = definition.required_authorities[0]
    binding = replace(env.binding, role=replace(env.binding.role,
        authorities=tuple(a for a in env.binding.role.authorities if a != excluded)))
    call = env.invocation('denied-create', tool_id=TYPED, tool_version=definition.version, arguments=CHILD)
    with pytest.raises(MediatedToolPermissionDenied):
        _executor(env, tools).execute(call, binding)
    assert not calls


@pytest.mark.parametrize('in_catalog', [False, True])
def test_large_catalog_guard_checks_explicit_capability_subset(tmp_path, in_catalog):
    env, calls = environment(tmp_path), []
    services = ApplicationServiceRegistry()
    for capability in ('orchestrators.manage', *(f'fixture.item{i:02d}' for i in range(65))):
        services.declare(ApplicationServiceDefinition(capability, 'Read-only boundary fixture.'))
        services.bind(capability, lambda c,p: calls.append((c,p)) or {},
                      lambda capability=capability: _status(capability))
    services.freeze()
    tools = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id='capsule/rocko', discovery_version=83), discovery_version=83)
    assert 'enum' not in tools._entries[TYPED].definition.argument_schema['properties']['capability_ids']['items']
    requested = 'fixture.item00' if in_catalog else 'not.in.catalog'
    call = generic_call(env, tools, {**CHILD, 'parent_capsule_id': 'rocko', 'capability_ids': [requested]})
    executor = _executor(env, tools)
    if in_catalog:
        with pytest.raises(MediatedToolExecutionError) as failure:
            executor.execute(call, env.binding)
        assert failure.value.code == 'invalid_arguments'
        assert 'finite capsule budget' in failure.value.failure_detail
    else:
        with pytest.raises(MediatedToolApprovalRequired):
            executor.execute(call, env.binding)
    assert not calls
