"""Source260: a discovered tool keeps room in the next request; old history is paged out first, not the tool.

tool.schema answers from the default registry only, so these fixture tools are promoted by putting them in the run's own
promoted set instead of a lookup. A real task can't hit that limit: in production tool.schema and every real tool share
one registry. The budget and projection code under test is the real one.
"""
from dataclasses import replace

import pytest

from agent_rocko.mediated_context_rollover import ROLLOVER_EVENT, encoded as context_encoded
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_execution import MediatedToolRegistry
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_tool_execution import _environment, _fixture_registry, _ScriptedProvider, _turn_runner

CONTEXT = 8192
BULK_WORDS = 330  # about 3 KB per bulky result
BULKY_CALLS = 3
DISCOVERED = {'fixture.large_0'}


def _setup(tmp_path, monkeypatch, version, responses, *, context_tokens=CONTEXT, exact=True):
    monkeypatch.setattr('agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION', version)
    env = _environment(tmp_path)
    registry = MediatedToolRegistry()
    baseline = default_mediated_tool_registry(include_model_discovery=True)
    for row in baseline.manifest(env.binding)['tools']:
        if row['tool_id'] in {'tool.schema', 'tool.catalog_page'}:
            entry = baseline.resolve(row['tool_id'], row['version'])
            registry.register(entry.definition, entry.handler)
    template = _fixture_registry(lambda _ctx, args: args).resolve('fixture.operation', '1.0.0')
    schema = template.definition.as_dict()['argument_schema']
    effects = []
    for i in range(6):
        registry.register(replace(template.definition, tool_id='fixture.large_' + str(i),
            description='Evidence schema. ' * 230, argument_schema=schema),
            lambda _ctx, args: effects.append(args['value']) or args)
    registry.register(replace(template.definition, tool_id='fixture.bulky', description='Bulky evidence.',
                              argument_schema=schema), lambda _ctx, args: {'text': 'evidence ' * BULK_WORDS})
    registry.seal()
    provider = _ScriptedProvider(env.binding.route, responses)
    provider.context_tokens = context_tokens
    runner, _ = _turn_runner(env, provider, registry, max_turns=12)
    # tool.schema answers from the default catalog only, so these fixture tools can't be looked up. Stand in for that
    # lookup: from turn 2, the run's own promoted set (the set tool.schema adds to) holds the discovered tool.
    original = runner._context_messages
    def discovered(base, messages, sha, turn, promoted, **kwargs):
        if turn >= 2:
            promoted.update(DISCOVERED)
        if not exact:  # A run with task sources sends no exact catalog page (_turn's exact_context_first).
            kwargs['exact_catalog_options'] = None
        return original(base, messages, sha, turn, promoted, **kwargs)
    runner._context_messages = discovered
    request = ModelRequest('schema-room', (ModelMessage('user', 'Gather the evidence, then use the large tool.'),),
                           max_output_tokens=2048)
    return env, provider, runner, request, effects


def _script(bulky=BULKY_CALLS):
    return [('', (ModelToolCall('first', 'fixture_bulky', {'value': 2}),)),
            *[('', (ModelToolCall('bulk-' + str(i), 'fixture_bulky', {'value': 1}),)) for i in range(bulky)],
            ('', (ModelToolCall('use', 'fixture_large_0', {'value': 3}),)),
            ('done', ())]


def _advertised(request):
    return {tool.name for tool in request.tools}


def test_v39_drops_the_discovered_tool_while_history_keeps_its_schema(tmp_path, monkeypatch):
    _, provider, runner, request, effects = _setup(tmp_path, monkeypatch, 39, _script())
    with pytest.raises(Exception, match='outside the exact mediated catalog'):
        runner.run(request)
    assert 'fixture_large_0' not in _advertised(provider.requests[-1]) and effects == []


def test_v40_pages_old_history_out_so_the_discovered_tool_stays_callable(tmp_path, monkeypatch):
    _, provider, runner, request, effects = _setup(tmp_path, monkeypatch, 40, _script())
    outcome = runner.run(request)
    assert effects == [3] and outcome.tool_call_count == BULKY_CALLS + 2
    using = provider.requests[-2]
    assert 'fixture_large_0' in _advertised(using)
    assert any(event.event_type == ROLLOVER_EVENT for event in runner._events(request.request_id))
    for sent in provider.requests:
        assert estimate_http_context_tokens(encode_http_model_request(provider.route, sent),
                                            sent.max_output_tokens) <= provider.context_tokens
    assert runner.run(request).replayed and len(provider.requests) == BULKY_CALLS + 3


def test_v40_without_pressure_sends_history_exactly(tmp_path, monkeypatch):
    _, provider, runner, request, effects = _setup(tmp_path, monkeypatch, 40, _script(bulky=0))
    runner.run(request)
    assert effects == [3]
    assert not any(event.event_type == ROLLOVER_EVENT for event in runner._events(request.request_id))


def test_too_many_discoveries_for_the_context_keep_the_v36_paging(tmp_path, monkeypatch):
    _, provider, runner, request, _ = _setup(tmp_path, monkeypatch, 40, [])
    ids = {'fixture.large_' + str(i) for i in range(6)}
    assert runner._promoted_message_budget(request, request.messages, ids, context_version=40,
                                           host_note=None, counted_budget=None) is None
    one = runner._promoted_message_budget(request, request.messages, {'fixture.large_0'}, context_version=40,
                                          host_note=None, counted_budget=None)
    plain = runner._context_message_budget(request, request.messages, {'fixture.large_0'}, context_version=40)
    assert one is not None and 3500 < plain - one < 5000


def test_v40_without_an_exact_catalog_page_also_pages_instead_of_dropping(tmp_path, monkeypatch):
    _, provider, runner, request, effects = _setup(tmp_path, monkeypatch, 40, _script(), exact=False)
    runner.run(request)
    assert effects == [3] and 'fixture_large_0' in _advertised(provider.requests[-2])


def test_a_history_that_cannot_page_small_enough_keeps_the_v36_paging(tmp_path, monkeypatch):
    _, provider, runner, request, _ = _setup(tmp_path, monkeypatch, 40, [])
    one = runner._promoted_message_budget(request, request.messages, DISCOVERED, context_version=40,
                                          host_note=None, counted_budget=None)
    big = replace(request, messages=(ModelMessage('user', 'x' * (one + 1000)),))
    plain = runner._context_message_budget(big, big.messages, DISCOVERED, context_version=40)
    assert len(context_encoded([m.as_dict() for m in big.messages])) < plain  # It fits without the reservation,
    assert runner._promoted_message_budget(big, big.messages, DISCOVERED, context_version=40,
                                           host_note=None, counted_budget=None) is None  # not beside it.
