"""Smaller optional catalogs retain exact task text, explicit tools and old runs."""
from dataclasses import replace

import pytest

from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.application_services import ApplicationServiceDefinition, ApplicationServiceRegistry
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from .test_mediated_application_services import _status
from .test_mediated_context_rollover import _request
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner


def composed(tmp_path, context):
    env = _environment(tmp_path)
    binding = default_harness_routing_policy().bind('chat',
        env.binding.route, core_system_prompt='Core')
    env = replace(env, binding=binding)
    services = ApplicationServiceRegistry()
    for capability in ('self_build.manage', 'orchestrators.manage'):
        services.declare(ApplicationServiceDefinition(capability, 'Fixture service', required_scopes=('fixture:read',)))
        services.bind(capability, lambda *_: {}, lambda name=capability: _status(name))
    services.freeze()
    registry = default_mediated_tool_registry(include_model_discovery=True, discovery_version=4,
        application_tool_catalog=application_service_tool_catalog(
            services, principal_id='capsule/rocko', discovery_version=4))
    provider = _ScriptedProvider(binding.route, [('Finished.', ())])
    provider.context_tokens = context
    runner, _ = _turn_runner(env, provider, registry)
    return runner, provider


@pytest.mark.parametrize('context', [8192, 16384, 131072])
def test_optional_page_preserves_small_routes_and_explicit_tool_access(tmp_path, context):
    runner, provider = composed(tmp_path, context)
    request = _request('page-efficiency')
    old, _, before = runner._turn_catalog(request, request.messages, set(), context_version=10)
    new, _, after = runner._turn_catalog(request, request.messages, set(), context_version=11)
    assert after['schema_bytes'] <= 24 * 1024
    if context <= 16384:
        assert old == new and before == after
    else:
        assert after['schema_bytes'] < before['schema_bytes']
        missing = set(before['advertised_tool_ids']) - set(after['advertised_tool_ids'])
        assert missing
        # Discovery/promotion makes an omitted schema usable on the next turn.
        chosen = next(iter(sorted(missing)))
        _, _, promoted = runner._turn_catalog(request, request.messages, {chosen}, context_version=11)
        assert chosen in promoted['advertised_tool_ids']
    assert not provider.requests


def test_required_schemas_can_exceed_optional_page(tmp_path):
    runner, _ = composed(tmp_path, 131072)
    request = _request('required-schema')
    _, _, old = runner._turn_catalog(request, request.messages, set(), context_version=10)
    required = set(old['advertised_tool_ids'])
    _, _, visible = runner._turn_catalog(request, request.messages, required, context_version=11)
    assert required <= set(visible['advertised_tool_ids'])
    assert visible['schema_bytes'] > visible['optional_schema_target_bytes']
    assert visible['schema_bytes'] <= visible['schema_budget_bytes']


@pytest.mark.parametrize('version', [10, 11])
def test_saved_policy_replay_and_exact_user_constraints(tmp_path, monkeypatch, version):
    monkeypatch.setattr('agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION', version)
    runner, provider = composed(tmp_path, 131072)
    request = _request('exact-task')
    result = runner.run(request)
    assert result.final_result.content == 'Finished.'
    dispatched = provider.requests[0]
    limits = dispatched.messages[-1]  # Feedback version 5 sends the host limits as their own last message.
    assert limits.content.startswith('Host execution limits:')
    assert dispatched.messages[1:-1] == request.messages[1:]
    assert request.messages[0].content in dispatched.messages[0].content
    assert ('discover or recall only missing information' in limits.content) == (version == 11)
    monkeypatch.setattr('agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION', 11)
    assert runner.run(request).replayed
    assert len(provider.requests) == 1
