"""A discovered schema survives until use, then can leave archived context."""
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.agent_graph_contracts import AgentCapsule
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.model_provider import ModelMessage, ModelProviderError
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.orchestrator_fabric import OrchestratorFabric
from .test_mediated_context_rollover import _request
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner
from .test_mediated_application_services import _specialist_service


@pytest.mark.parametrize('version', [5, 6, 7])
@pytest.mark.parametrize('fails', [False, True])
def test_schema_is_pinned_until_completed_attempt_and_replay_has_same_lifetime(tmp_path, monkeypatch, version, fails):
    monkeypatch.setattr('agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION', version)
    env = _environment(tmp_path)
    if not fails:
        (env.root / 'lifetime-fixture.txt').write_text('exact file', encoding='utf-8')
    registry = default_mediated_tool_registry(include_model_discovery=True, discovery_version=4)
    schema = ModelToolCall('discover', 'tool_schema', {'tool_id': 'repository.file_hash'})
    use = ModelToolCall('hash', 'repository_file_hash', {'path': 'lifetime-fixture.txt'})
    rediscover = ModelToolCall('rediscover', 'tool_schema', {'tool_id': 'repository.file_hash'})
    provider = _ScriptedProvider(env.binding.route,
        [('', (schema,)), ('', (use,)), ('', (rediscover,)), ('Finished.', ())])
    provider.context_tokens = 16384
    request = _request('promotion-lifetime')
    class InterruptedBeforeNextTurn(RuntimeError):
        pass
    def run_and_capture(*, interrupt=False):
        runner, _ = _turn_runner(env, provider, registry)
        calls = []
        original = runner._context_messages
        def capture(base, messages, sha, turn, promoted, **kwargs):
            calls.append((turn, set(promoted)))
            if interrupt and turn == 3:
                raise InterruptedBeforeNextTurn()
            return original(base, messages, sha, turn, promoted, **kwargs)
        runner._context_messages = capture
        if interrupt:
            with pytest.raises(InterruptedBeforeNextTurn):
                runner.run(request)
            return None, calls
        return runner.run(request), calls
    _, partial = run_and_capture(interrupt=True)
    outcome, first = run_and_capture()
    target = {'repository.file_hash'}
    assert first == [(1, set()), (2, target), (3, target if version == 5 else set()), (4, target)]
    assert partial == first[:3]
    assert outcome.tool_receipts[1].status == ('failed' if fails else 'succeeded')
    replay, second = run_and_capture()
    assert replay.replayed and second == [] and len(provider.requests) == 4


def capsule():
    return AgentCapsule(1, 'graph', 'author', SessionIdentity(1, 'agent_rocko', 'build', 'instance', 'session'),
        'sub_orchestrator', 'delegated', 'rocko', 'Author', 'Implement exact user request', 'active',
        'logical', 1, 1, 1, None, (), ('self_build.manage',), False, 0)


def test_leaf_prompt_retains_authority_and_scope_without_workflow_dispatch_instructions(monkeypatch):
    host = SimpleNamespace(_application_services=object())
    # The fixture host has no capsule graph; the session_isolation field is covered by its own tests.
    monkeypatch.setattr('agent_rocko.session_isolation.isolation_status',
                        lambda fabric, capsule_id: {'schema_version': 1, 'session_state': 'private'})
    leaf = capsule()
    text = OrchestratorFabric._capsule_system_context(host, leaf)
    assert 'create_workflow' not in text and 'run_workflow' not in text
    assert 'current user steering takes precedence' in text
    assert 'exact durable approval' in text and 'actual receipts' in text
    contract = json.loads(text.splitlines()[-1])
    assert contract['objective'] == leaf.objective and contract['capability_ids'] == list(leaf.capability_ids)
    assert not contract['can_create_children'] and contract['max_descendant_depth'] == 0
    for coordinator in (replace(leaf, can_create_children=True, max_descendant_depth=1),
                        replace(leaf, capability_ids=('orchestrators.manage',))):
        full = OrchestratorFabric._capsule_system_context(host, coordinator)
        assert 'create_workflow' in full and 'run_workflow' in full
        assert len(text) + 900 < len(full)


def test_coding_skill_discovers_only_needed_missing_schema_without_widening_authority():
    policy = default_harness_routing_policy()
    skill = policy.skill_map['repository.self-build']
    # Check the relevant contract, not unrelated later routing version bumps.
    assert 'discover only the next needed schema when absent' in skill.instructions
    assert 'original user task grant' in skill.instructions
    assert 'independent H4 checks' in skill.instructions


@pytest.mark.parametrize('version,context,fits', [(5, 16384, False), (6, 16384, True), (6, 8192, False), (7, 16384, True), (7, 8192, False)])
def test_required_schemas_can_exceed_optional_target_but_never_real_capacity(tmp_path, version, context, fits):
    env = _environment(tmp_path)
    binding = default_harness_routing_policy().bind('operation.repository-self-build.worker',
        env.binding.route, core_system_prompt='Core')
    env = replace(env, binding=binding)
    registry = default_mediated_tool_registry(include_model_discovery=True, discovery_version=4,
        application_tool_catalog=application_service_tool_catalog(
            _specialist_service('self_build.manage', []), principal_id='capsule/author', discovery_version=4))
    provider = _ScriptedProvider(binding.route, [])
    provider.context_tokens = context
    runner, _ = _turn_runner(env, provider, registry)
    request = replace(_request('schema-target'), messages=(ModelMessage('system', 'x' * 12000),),
                      max_output_tokens=2048)
    promoted = {'application.self_build.propose', 'application.self_build.prepare'}
    if not fits:
        with pytest.raises(ModelProviderError) as caught:
            runner._turn_catalog(request, request.messages, promoted, context_version=version)
        assert caught.value.code == 'context_budget_exhausted'
    else:
        definitions, _, visibility = runner._turn_catalog(request, request.messages, promoted, context_version=version)
        raw = encode_http_model_request(provider.route, replace(request, tools=definitions))
        assert estimate_http_context_tokens(raw, request.max_output_tokens) <= context
        assert visibility['schema_bytes'] > visibility['optional_schema_target_bytes']
        assert visibility['schema_bytes'] <= visibility['schema_budget_bytes']
        assert promoted <= set(visibility['advertised_tool_ids'])
    assert not provider.requests
