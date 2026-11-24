"""Changing host status must not invalidate the stable task prefix or rank tools."""
from dataclasses import replace
import json
import pytest

from agent_rocko.mediated_model_tools import MediatedModelToolTurnIndeterminate
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_tool_execution import _environment, _fixture_registry, _ScriptedProvider, _turn_runner
from .test_leading_tool_schema_page import setup


def test_status_changes_after_exact_source_without_changing_system_or_replaying_effects(tmp_path):
    env, effects = _environment(tmp_path), []
    source = 'exact source line\n' * 100
    registry = _fixture_registry(lambda _ctx, args: effects.append(args['value']) or {'source': source})
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('read-once', 'fixture_operation', {'value': 1}),)),
        ('', ()), ('Done.', ()),
    ])
    request = ModelRequest('status-tail', (ModelMessage('system', 'Profile rules.'),
        ModelMessage('system', 'Task permissions.'), ModelMessage('user', 'Read once.')),
        max_output_tokens=512, stream=False)
    runner, _ = _turn_runner(env, provider, registry, max_turns=3)
    result = runner.run(request)
    assert result.final_result.content == 'Done.' and effects == [1]
    for turn, sent in enumerate(provider.requests, 1):
        assert sent.messages[0] == ModelMessage('system', 'Profile rules.\n\nTask permissions.')
        assert sent.messages[1] == request.messages[-1]
        assert sent.messages[-1].role == 'user'
        assert 'not a new user request' in sent.messages[-1].content
        assert f'Model turn {turn} of 3' in sent.messages[-1].content
        assert all(m.role != 'system' for m in sent.messages[1:])
    # The transient note is replaced, never inserted into durable task history.
    last = provider.requests[-1].messages
    assert [m.role for m in last] == ['system', 'user', 'assistant', 'tool', 'user']
    assert source == json.loads(last[-2].content)['result']['source']
    assert 'Return a final answer without tool calls' in last[-1].content
    assert 'Host recovery:' in last[-1].content
    assert not provider.requests[-1].tools
    assert provider.requests[1].messages[:-1] == provider.requests[2].messages[:-1]
    history = runner._events(request.request_id)
    policy = next(e for e in history if e.event_type == 'mediated_model_turn.context_policy')
    assert policy.payload['host_note_placement'] == 'tail_status'
    restarted, _ = _turn_runner(env, provider, registry, max_turns=8)
    assert restarted.run(request).final_result == result.final_result
    assert restarted._events(request.request_id) == history
    assert len(provider.requests) == 3 and effects == [1]


def test_real_lead_ranks_original_user_request_not_appended_status(tmp_path):
    runner, provider, request = setup(tmp_path, context=32768, discovery=66)
    request = replace(request, messages=(ModelMessage('user', 'Read workspace files.'),))
    runner.run(request)
    sent = provider.requests[0]
    assert sent.messages[-1].content.startswith('Host execution limits:')
    assert sent.messages[-1].role == 'user'
    names = {t.name for t in sent.tools}
    assert 'application_workspaces_read' in names
    assert 'application_comfy_manage' not in names


@pytest.mark.parametrize('placement,feedback', [
    ('unknown', 5), ('system_prefix', 5), ('tail_status', 4), (None, 5),
])
def test_inconsistent_saved_placement_refuses_before_any_call(tmp_path, monkeypatch, placement, feedback):
    runner, provider, request = setup(tmp_path, context=32768, discovery=66)
    append = runner._append

    def changed(*args, **kwargs):
        if kwargs['event_type'] == 'mediated_model_turn.context_policy':
            payload = kwargs['payload']
            payload['run_limits']['feedback_version'] = feedback
            if placement is None:
                payload.pop('host_note_placement')
            else:
                payload['host_note_placement'] = placement
        return append(*args, **kwargs)

    monkeypatch.setattr(runner, '_append', changed)
    with pytest.raises(MediatedModelToolTurnIndeterminate, match='host-note placement'):
        runner.run(request)
    assert not provider.requests
