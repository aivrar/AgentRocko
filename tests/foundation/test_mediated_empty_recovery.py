"""One new model turn after a known-empty response, without repeating effects."""
import pytest

from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_tool_execution import _environment, _fixture_registry, _ScriptedProvider, _turn_runner


def request():
    return ModelRequest('empty-recovery', (ModelMessage('user', 'Read once and report the saved result.'),),
                        max_output_tokens=512, stream=False)


def test_empty_response_continues_from_saved_effect_and_reconstructs(tmp_path):
    env, calls = _environment(tmp_path), []
    registry = _fixture_registry(lambda _context, args: calls.append(args['value']) or {'value': args['value']})
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('read-once', 'fixture_operation', {'value': 1}),)),
        ('', ()), ('Read result: 1.', ()),
    ])
    runner, _ = _turn_runner(env, provider, registry, max_turns=3)
    progress = []
    result = runner.run(request(), on_stream_event=progress.append)
    assert result.final_result.content == 'Read result: 1.' and calls == [1]
    assert len(provider.requests) == 3
    assert any('Host recovery:' in message.content for message in provider.requests[-1].messages)
    assert any(event.activity and event.activity['activity_id'] == 'empty-response-2' for event in progress)
    events = runner._events(request().request_id)
    restarted, _ = _turn_runner(env, provider, registry, max_turns=3)
    assert restarted.run(request()).final_result == result.final_result
    assert restarted._events(request().request_id) == events
    assert len(provider.requests) == 3 and calls == [1]


@pytest.mark.parametrize('max_turns, expected_calls', [(1, 1), (4, 2)])
def test_recovery_stops_at_its_single_retry_or_existing_turn_limit(tmp_path, max_turns, expected_calls):
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [('', ()), ('', ())])
    for _ in range(2):
        runner, _ = _turn_runner(env, provider, max_turns=max_turns)
        with pytest.raises(ModelProviderError) as error:
            runner.run(request())
        assert error.value.code == 'empty_response'
    assert len(provider.requests) == expected_calls


def test_existing_policy_without_recovery_allowance_never_starts_a_new_turn(tmp_path, monkeypatch):
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [('', ())])
    legacy, _ = _turn_runner(env, provider)
    append = legacy._append

    def old_policy(*args, **kwargs):
        if kwargs['event_type'] == 'mediated_model_turn.context_policy':
            kwargs['payload'] = {k:v for k,v in kwargs['payload'].items() if k != 'empty_response_retries'}
        return append(*args, **kwargs)

    monkeypatch.setattr(legacy, '_append', old_policy)
    with pytest.raises(ModelProviderError, match='without visible content'):
        legacy.run(request())
    before = legacy._events(request().request_id)
    restarted, _ = _turn_runner(env, provider)
    with pytest.raises(ModelProviderError, match='without visible content'):
        restarted.run(request())
    assert len(provider.requests) == 1 and restarted._events(request().request_id) == before
