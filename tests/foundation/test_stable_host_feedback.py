"""Keep trusted constant guidance reusable without moving roles or hiding limits."""
import hashlib
import json
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from agent_rocko.mediated_model_tools import MediatedModelToolTurnRunner as Runner
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.model_request_context import encode_http_model_request
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_tool_execution import (
    _environment, _fixture_registry, _ScriptedProvider, _turn_runner,
)


def pin_legacy_system_feedback(monkeypatch):
    """Enroll historical fixtures with the exact recorded pre-tail policy."""
    append = Runner._append

    def legacy(self, *args, **kwargs):
        if kwargs['event_type'] == 'mediated_model_turn.context_policy':
            payload = kwargs['payload']
            kwargs['payload'] = {**payload, 'host_note_placement': 'system_prefix',
                'run_limits': {**payload['run_limits'], 'feedback_version': 4}}
        return append(self, *args, **kwargs)

    monkeypatch.setattr(Runner, '_append', legacy)


def budget():
    return SimpleNamespace(feedback_started_ns=1_000_000_000,
        deadline_ns=301_000_000_000, feedback_parent_deadline_ns=201_000_000_000)


def test_saved_feedback_versions_keep_frozen_exact_bytes():
    cases = json.loads((Path(__file__).parent / 'fixtures/host_note_legacy.json').read_text())
    for case in cases:
        note = Runner._execution_host_note({'feedback_version': case['feedback']},
            case['turn'], 8, 64-case['turn'], budget(), [], case['context'],
            request_target={'provider_id': 'local', 'requested_model': 'fixture'},
            owner_execution=case['owner'])
        assert hashlib.sha256(note.content.encode()).hexdigest() == case['sha256'], case


def test_stable_feedback_keeps_every_instruction_and_final_turn_constraint():
    for turn, remaining, owner in [(1, 64, False), (2, 63, True), (8, 0, True)]:
        args = (turn, 8, remaining, budget(), [], 31)
        kwargs = {'request_target': {'provider_id': 'local', 'requested_model': 'fixture'},
                  'owner_execution': owner}
        old = Runner._execution_host_note({'feedback_version': 3}, *args, **kwargs)
        new = Runner._execution_host_note({'feedback_version': 4}, *args, **kwargs)
        assert Counter(old.content.split()) == Counter(new.content.split())
        assert new.role == old.role == 'system'
        assert new.content.index('Preserve all current user constraints.') < new.content.index('Model turn')
        assert f'Model turn {turn} of 8; {remaining} tool calls remain.' in new.content
        assert 'current model/tool turn 300s; enclosing work 200s' in new.content
        if turn == 8:
            assert 'Return a final answer without tool calls' in new.content


def common_prefix(left, right):
    return next((index for index, (a, b) in enumerate(zip(left, right)) if a != b),
                min(len(left), len(right)))


def test_saved_system_prefix_keeps_exact_wire_layout_and_replays_without_another_effect(tmp_path, monkeypatch):
    pin_legacy_system_feedback(monkeypatch)
    env, effects = _environment(tmp_path), []
    registry = _fixture_registry(lambda _ctx, args: effects.append(args['value']) or args)
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('read-once', 'fixture_operation', {'value': 1}),)),
        ('Done.', ()),
    ])
    request = ModelRequest('stable-feedback', (ModelMessage('system', 'Profile rules.'),
        ModelMessage('system', 'Task permissions.'), ModelMessage('user', 'Read once.')),
        max_output_tokens=512, stream=False)
    runner, _ = _turn_runner(env, provider, registry, max_turns=2)
    result = runner.run(request)
    assert result.final_result.content == 'Done.' and effects == [1]
    history = runner._events(request.request_id)
    policy = next(e for e in history if e.event_type == 'mediated_model_turn.context_policy')
    for sent in provider.requests:
        assert sent.messages[0].role == 'system'
        assert all(m.role != 'system' for m in sent.messages[1:])
        assert sent.messages[1] == request.messages[-1]
    first, last = (encode_http_model_request(provider.route, r) for r in provider.requests)
    assert common_prefix(first, last) > 1024
    assert policy.payload['run_limits']['feedback_version'] == 4
    assert 'Return a final answer without tool calls' in provider.requests[-1].messages[0].content
    assert [m.role for m in provider.requests[-1].messages] == ['system', 'user', 'assistant', 'tool']
    restarted, _ = _turn_runner(env, provider, registry, max_turns=8)
    assert restarted.run(request).final_result == result.final_result
    assert restarted._events(request.request_id) == history
    assert len(provider.requests) == 2 and effects == [1]
