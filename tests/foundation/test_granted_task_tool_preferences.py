"""A canonical workspace task can plan without cold schema rediscovery."""
from dataclasses import replace

import pytest

from agent_rocko.application_services import ApplicationServiceRegistry
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import (
    default_mediated_tool_registry, tool_discovery_version_for_binding,
)
from agent_rocko.mediated_context_rollover import POLICY_EVENT
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from .test_chat_tool_preferences import compose
from .test_mediated_application_services import _specialist_service, _status
from .test_mediated_tool_execution import _environment, _ScriptedProvider
from .test_task_workspace_authorization import setup_task
from .test_orchestrator_fabric import _ToolExecutor


PLANNING = ('application.workspaces.files', 'application.workspaces.file',
            'application.models.fleet', 'application.orchestrators.create',
            'application.orchestrators.read', 'application.orchestrators.create_workflow',
            'application.orchestrators.run_workflow')


def test_exact_task_grant_primes_planning_without_mutation_or_cross_request_leak(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    before = env.auth._records(env.owner, 'task')
    assert env.fabric._chat_tool_preferences(env.owner, 'task') == PLANNING
    assert env.fabric._chat_tool_preferences(env.owner, 'ungranted-request') == ()
    assert env.fabric._chat_tool_preferences(env.fabric._retained_capsule('worker'), 'task') == ()
    assert env.auth._records(env.owner, 'task') == before
    assert not env.worker.requests and not env.reviewer.requests and not env.native.calls


def test_plain_chat_keeps_recent_tools_and_granted_preferences_are_bounded(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    recent = tuple('fixture.' + str(i) for i in range(12))
    monkeypatch.setattr(env.fabric, '_recent_chat_tool_ids', lambda *_: recent)
    assert env.fabric._chat_tool_preferences(env.owner, 'plain-chat') == recent
    assert env.fabric._chat_tool_preferences(env.owner, 'task') == PLANNING + recent[:5]


def test_real_chat_composition_saves_only_visible_task_preferences(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    env.worker.responses = [('Ready to inspect the granted task.', ())]
    env.worker.context_tokens = 131072
    monkeypatch.setattr(env.worker, 'execute', _ToolExecutor.execute.__get__(env.worker))
    from .test_task_workspace_authorization import PROMPT, USER, OPTIONS
    env.auth.grant(USER, capsule_id='owner', request_id='fresh-task', prompt=PROMPT, options=OPTIONS)
    before = env.auth._records(env.owner, 'fresh-task')
    env.fabric.chat(capsule_id='owner', request_id='fresh-task', prompt=PROMPT)
    operation_id, _, _ = env.fabric._chat_tool_operation_ids('owner', 'fresh-task')
    markers = env.fabric.event_store.read_stream_events_by_type(
        env.fabric._operation_authority(operation_id).stream_id, POLICY_EVENT)
    assert len(markers) == 1
    # This owner has only workspace capabilities, not workflow management.
    assert markers[0].payload['preferred_tool_ids'] == ['application.workspaces.files', 'application.workspaces.file']
    assert len(env.worker.requests) == 1 and not env.native.calls
    assert env.auth._records(env.owner, 'fresh-task') == before


@pytest.mark.parametrize('context_tokens,allow_management', [(131072, True), (16384, True), (131072, False)])
def test_current_planning_schemas_fit_or_degrade_under_real_scope_and_context(tmp_path, context_tokens, allow_management):
    env = _environment(tmp_path)
    env = replace(env, binding=default_harness_routing_policy().bind(
        'chat', env.binding.route, core_system_prompt='Core'))
    version = tool_discovery_version_for_binding(env.binding)
    services = ApplicationServiceRegistry()
    capabilities = ['orchestrators.read', 'models.fleet', 'workspaces.read']
    if allow_management:
        capabilities.append('orchestrators.manage')
    for capability in capabilities:
        definition = _specialist_service(capability, []).definition(capability)
        services.declare(definition)
        services.bind(capability, lambda _context, payload: payload,
                      lambda cap=capability: _status(cap))
    services.freeze()
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id='capsule/rocko', discovery_version=version), discovery_version=version,
        include_model_discovery=True)
    provider = _ScriptedProvider(env.binding.route, [('Ready to plan.', ())])
    provider.context_tokens = context_tokens
    runner = compose(env, provider, registry, lambda: PLANNING).runner
    runner.run(ModelRequest('granted-plan', (ModelMessage('user',
        'Fix the output safety bug in this preserved helper and get independent review.'),),
        max_output_tokens=2048, stream=False))
    request = provider.requests[0]
    names = {tool.name for tool in request.tools}
    if context_tokens == 131072 and allow_management:
        assert {name.replace('.', '_') for name in PLANNING[:5]} <= names
    if not allow_management:
        assert not {'application_orchestrators_create', 'application_orchestrators_create_workflow',
                    'application_orchestrators_run_workflow'} & names
    assert estimate_http_context_tokens(encode_http_model_request(provider.route, request),
                                        request.max_output_tokens) <= context_tokens
    assert len(request.tools) <= runner._context_tool_limit(context_tokens)
    assert len(provider.requests) == 1
