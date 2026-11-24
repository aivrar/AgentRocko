"""Discovering several large schemas must not exhaust a small model's next turn."""
from dataclasses import replace

import pytest

from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_execution import MediatedToolRegistry
from agent_rocko.model_context_budget import CountedRequestBudget
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_tool_execution import _environment, _fixture_registry, _ScriptedProvider, _turn_runner


def setup(tmp_path):
    env = _environment(tmp_path)
    registry = MediatedToolRegistry()
    baseline = default_mediated_tool_registry(include_model_discovery=True)
    for row in baseline.manifest(env.binding)['tools']:
        if row['tool_id'] not in {'tool.schema', 'tool.catalog_page'}:
            continue
        entry = baseline.resolve(row['tool_id'], row['version'])
        registry.register(entry.definition, entry.handler)
    template = _fixture_registry(lambda _ctx, args: args).resolve('fixture.operation', '1.0.0')
    ids = tuple('fixture.large_' + str(i) for i in range(6))
    for tool in ids:
        registry.register(replace(template.definition, tool_id=tool, description='Evidence schema. ' * 230,
            argument_schema=template.definition.as_dict()['argument_schema']), template.handler)
    registry.seal()
    provider = _ScriptedProvider(env.binding.route, [])
    provider.context_tokens = 8192
    runner, _ = _turn_runner(env, provider, registry)
    request = ModelRequest('schema-page', (ModelMessage('user', 'Continue the requested work.'),), max_output_tokens=2048)
    return runner, provider, request, ids


@pytest.mark.parametrize('counted', [False, True])
def test_many_discovered_tools_are_paged_without_losing_required_authority(tmp_path, counted):
    runner, provider, request, ids = setup(tmp_path)
    runner.required_tool_ids = ids[:1]
    messages = request.messages
    promoted = set(ids)
    with pytest.raises(ModelProviderError, match='context budget'):
        runner._turn_catalog(request, messages, promoted, context_version=35)
    budget = None
    if counted:
        provider.supports_prompt_token_count = True
        provider.measure_prompt_tokens = lambda req, **_: len(encode_http_model_request(provider.route, req)) // 2
        budget = CountedRequestBudget(provider)
    definitions, bindings, visible = runner._turn_catalog(request, messages, promoted,
        context_version=36, counted_budget=budget)
    selected = set(visible['advertised_tool_ids'])
    assert {'tool.schema', 'tool.catalog_page', ids[0]} <= selected
    assert selected.intersection(ids) and set(ids) - selected
    assert set(visible['deferred_known_tool_ids']) == set(ids) - selected
    assert set(bindings) == {tool.name for tool in definitions}
    final = replace(request, messages=messages, tools=definitions)
    assert budget.fits(final) if counted else estimate_http_context_tokens(
        encode_http_model_request(provider.route, final), final.max_output_tokens) <= provider.context_tokens
    assert final.max_output_tokens == 2048 and not provider.requests
    if counted:
        assert visible['backtracked_schema_count'] > 0
        assert visible['schema_fit_candidate_count'] <= 7
        assert visible['native_counter_call_count'] <= 8
    hint = next(tool.description for tool in definitions if tool.name == 'tool_schema')
    assert 'Not callable this turn' in hint
    assert all(tool_id in hint for tool_id in visible['deferred_known_tool_ids'])


def test_previous_call_schemas_remain_required_for_template_compatibility(tmp_path):
    runner, _, request, ids = setup(tmp_path)
    messages = request.messages
    for i, tool in enumerate(ids):
        messages += (ModelMessage('assistant', '', (ModelToolCall('prior-' + str(i), tool.replace('.', '_'), {'value': 1}),)),
                     ModelMessage('tool', '{"status":"succeeded"}', tool_call_id='prior-' + str(i)))
    for version in (35, 36):
        with pytest.raises(ModelProviderError, match='context budget'):
            runner._turn_catalog(request, messages, set(), context_version=version)


def test_required_large_schema_set_still_fails_closed(tmp_path):
    runner, _, request, ids = setup(tmp_path)
    runner.required_tool_ids = ids
    with pytest.raises(ModelProviderError, match='context budget'):
        runner._turn_catalog(request, request.messages, set(ids), context_version=36)


def test_unknown_promotion_cannot_hide_outside_the_routed_catalog(tmp_path):
    runner, _, request, _ = setup(tmp_path)
    with pytest.raises(Exception, match='outside the exact routed catalog'):
        runner._turn_catalog(request, request.messages, {'unrouted.effect'}, context_version=36)


def test_counted_page_replays_identically_when_optional_counter_becomes_unavailable(tmp_path):
    runner, provider, request, ids = setup(tmp_path)
    provider.supports_prompt_token_count = True
    provider.measure_prompt_tokens = lambda req, **_: len(encode_http_model_request(provider.route, req)) // 2
    budget = CountedRequestBudget(provider)
    first = runner._turn_catalog(request, request.messages, set(ids), context_version=36, counted_budget=budget)
    provider.supports_prompt_token_count = False
    def unexpected(*args, **kwargs):
        raise AssertionError('Saved page replay must not call the live counter')
    provider.measure_prompt_tokens = unexpected
    replay = CountedRequestBudget(provider, replay_counts=budget.recorded_counts,
                                  replay_overflow=budget.recorded_overflow)
    second = runner._turn_catalog(request, request.messages, set(ids), context_version=36, counted_budget=replay)
    assert first[:2] == second[:2]
    first_visibility, second_visibility = dict(first[2]), dict(second[2])
    assert first_visibility.pop('native_counter_call_count') > 0
    assert second_visibility.pop('native_counter_call_count') == 0
    assert first_visibility == second_visibility
    assert encode_http_model_request(provider.route, replace(request, tools=first[0])) == encode_http_model_request(
        provider.route, replace(request, tools=second[0]))


def test_call_to_deferred_tool_fails_before_effect_instead_of_looping(tmp_path, monkeypatch):
    runner, provider, request, ids = setup(tmp_path)
    page = runner._turn_catalog
    def discovered(base, messages, promoted, **kwargs):
        return page(base, messages, promoted | set(ids), **kwargs)
    monkeypatch.setattr(runner, '_turn_catalog', discovered)
    provider.responses = [('', (ModelToolCall('hidden', 'fixture_large_5', {'value': 1}),))]
    with pytest.raises(ModelProviderError, match='outside the exact mediated catalog'):
        runner.run(request)
    assert len(provider.requests) == 1
    assert 'fixture_large_5' not in {tool.name for tool in provider.requests[0].tools}
    assert not any(event.event_type == 'mediated_tool.prepared' for event in runner._events(request.request_id))
