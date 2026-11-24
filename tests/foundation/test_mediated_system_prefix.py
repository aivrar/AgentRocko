"""Strict API templates require a single initial system prompt."""
import pytest

from agent_rocko.model_provider import ModelMessage, ModelRequest, ModelProviderError
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_tool_execution import _environment, _fixture_registry, _ScriptedProvider, _turn_runner


def test_saved_run_preserves_roles_tools_and_recovery_with_one_system_prefix(tmp_path, monkeypatch):
    from .test_stable_host_feedback import pin_legacy_system_feedback
    pin_legacy_system_feedback(monkeypatch)
    env, effects = _environment(tmp_path), []
    registry = _fixture_registry(lambda _ctx, args: effects.append(args['value']) or {'value': args['value']})
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('read-once', 'fixture_operation', {'value': 1}),)),
        ('', ()), ('Done.', ()),
    ])
    execute = provider.execute

    def strict(request, **kwargs):
        assert request.messages[0].role == 'system'
        assert all(message.role != 'system' for message in request.messages[1:])
        return execute(request, **kwargs)

    provider.execute = strict
    request = ModelRequest('system-prefix', (ModelMessage('system', 'Profile rules.'),
        ModelMessage('system', 'Task permissions.'), ModelMessage('user', 'Read once.')), max_output_tokens=512, stream=False)
    runner, _ = _turn_runner(env, provider, registry, max_turns=3)
    result = runner.run(request)
    assert result.final_result.content == 'Done.' and effects == [1]
    assert provider.requests[0].messages[0].content.startswith('Profile rules.\n\nTask permissions.\n\nHost execution limits:')
    assert provider.requests[0].messages[1] == request.messages[-1]
    assert [m.role for m in provider.requests[-1].messages] == ['system', 'user', 'assistant', 'tool']
    assert 'Host recovery:' in provider.requests[-1].messages[0].content
    before = runner._events(request.request_id)
    restarted, _ = _turn_runner(env, provider, registry, max_turns=3)
    assert restarted.run(request).final_result == result.final_result
    assert restarted._events(request.request_id) == before and len(provider.requests) == 3 and effects == [1]


def test_saved_legacy_host_note_order_is_not_changed_on_reconstruction(tmp_path, monkeypatch):
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [('', ())])
    runner, _ = _turn_runner(env, provider, max_turns=1)
    append = runner._append

    def legacy_policy(*args, **kwargs):
        if kwargs['event_type'] == 'mediated_model_turn.context_policy':
            payload = kwargs['payload']
            kwargs['payload'] = {**{k:v for k,v in payload.items() if k != 'host_note_placement'},
                'run_limits': {**payload['run_limits'], 'feedback_version': 4}}
        return append(*args, **kwargs)

    monkeypatch.setattr(runner, '_append', legacy_policy)
    request = ModelRequest('legacy-prefix', (ModelMessage('system', 'Rules.'), ModelMessage('user', 'Task.')),
                           max_output_tokens=512, stream=False)
    with pytest.raises(ModelProviderError): runner.run(request)
    assert [m.role for m in provider.requests[0].messages] == ['system','user','system']
    before = runner._events(request.request_id)
    restarted, _ = _turn_runner(env, provider, max_turns=1)
    with pytest.raises(ModelProviderError): restarted.run(request)
    assert restarted._events(request.request_id) == before and len(provider.requests) == 1
