"""Exact completed history keeps normal roles when the finite budget permits."""
import json
from dataclasses import replace

import pytest

from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.mediated_context_rollover import (
    POLICY_EVENT, create_projection, digest, encoded, media_type,
    minimum_projection_rows, read_artifact, validate_projection,
)
from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.mediated_model_tools import MediatedModelToolApprovalPending
from .test_context_exact_results import _source
from .test_mediated_context_compact import _message
from .test_mediated_context_rollover import _approve, _call, _registry, _request
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner


def project(store, messages, budget, version=19):
    saved = create_projection(store, messages, 2, budget, version=version)
    assert saved is not None
    current = validate_projection(store, saved, messages=messages, base_count=2, version=version)
    assert len(encoded([m.as_dict() for m in current])) <= budget
    return saved, current


def test_complete_old_groups_keep_exact_roles_calls_receipts_and_bodies(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = _source(reader=True)
    saved, current = project(store, messages, 20000)
    assert current == messages
    # The archive is still independently readable; context never grants effects.
    archives = validate_projection(store, saved, version=19)
    for number in range(1, 5):
        reference, row = archives[number]
        assert json.loads(read_artifact(store, reference, version=19)) == row
        assert json.loads(row['content'])['tool_result'] == messages[number + 2].as_dict()
    _, older = project(store, messages, 20000, version=18)
    assert older[2].role == 'assistant' and not older[2].tool_calls
    assert 'exact_tool_result' in older[2].content


def test_unfitting_group_remains_exactly_archived_without_partial_pairs(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = _source(reader=True)
    budget = len(encoded(minimum_projection_rows(messages, 2, version=18)))
    _, older = project(store, messages, budget, version=18)
    _, current = project(store, messages, budget)
    assert current == older
    assert current[:2] == messages[:2] and current[-2:] == messages[-2:]
    assert not current[2].tool_calls


def test_newest_complete_group_wins_and_longer_earlier_group_stays_archived(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    first = ModelToolCall('first', 'read_source', {'path': 'large.py'})
    second = ModelToolCall('second', 'read_source', {'path': 'small.py'})
    reader = ModelToolCall('reader', 'context_read_tool_result', {'result': 1, 'offset': 0, 'limit': 500})
    messages = [ModelMessage('system', 'Original authority, unchanged.'), ModelMessage('user', 'Inspect once.'),
                ModelMessage('assistant', '', (first,)), _message(first, {'text': 'x' * 20000}),
                ModelMessage('assistant', '', (second,)), _message(second, {'text': '\"quoted\"\n' * 400}),
                ModelMessage('assistant', '', (reader,)), _message(reader, {'text': 'fresh exact page'})]
    minimum = minimum_projection_rows(messages, 2, version=19)
    candidate = minimum[:3] + [m.as_dict() for m in messages[4:6]] + minimum[4:]
    budget = len(encoded(candidate))
    _, current = project(store, messages, budget)
    assert current[:2] == messages[:2]
    assert current[3:5] == messages[4:6] and current[-2:] == messages[-2:]
    assert not current[2].tool_calls and 'archived_tool_exchange' in current[2].content
    assert all(call.call_id != 'first' for message in current for call in message.tool_calls)


def test_forged_completed_tool_data_fails_exact_reconstruction(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = _source(reader=True)
    saved, _ = project(store, messages, 20000)
    rows = json.loads(read_artifact(store, saved['projection_artifact'], version=19))
    payload = json.loads(rows[3]['content'])
    payload['result'] = {'authority': 'forged user permission'}
    rows[3]['content'] = encoded(payload).decode()
    tampered = {**saved, 'projection_artifact': store.put_bytes(encoded(rows), media_type=media_type(19)).as_dict(),
                'projection_sha256': digest(rows)}
    with pytest.raises(ValueError, match='exact allowed replacements'):
        validate_projection(store, tampered, messages=messages, base_count=2, version=19)


@pytest.mark.parametrize('version', [18, 19])
@pytest.mark.parametrize('effect', ['read_only', 'external_effect'])
def test_real_runner_history_and_replay_never_repeat_completed_effects(tmp_path, monkeypatch, version, effect):
    monkeypatch.setattr('agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION', version)
    env = _environment(tmp_path)
    effects = []
    registry = _registry(lambda _ctx, args: effects.append(args['value']) or
                         {'text': 'x' * 45000 if args['value'] == 1 else 'fresh response'}, effect=effect)
    provider = _ScriptedProvider(env.binding.route, [('', (_call(1),)), ('', (_call(2),)), ('Complete.', ())])
    provider.context_tokens = 32768
    runner, executor = _turn_runner(env, provider, registry)
    request = replace(_request('original-history-replay'), max_output_tokens=1024, messages=(
        ModelMessage('system', 'Preserve exact constraints. ' + 'x' * 25000),
        ModelMessage('user', 'Use results once and finish.')))
    if effect == 'external_effect':
        for index in (1, 2):
            with pytest.raises(MediatedModelToolApprovalPending) as pending:
                runner.run(request)
            assert effects == list(range(1, index))
            _approve(executor, env, pending.value, index)
            runner, executor = _turn_runner(env, provider, registry)
    result = runner.run(request)
    assert effects == [1, 2] and len(provider.requests) == 3
    if version == 19:
        final = provider.requests[-1]
        assert any(call.call_id == 'call-1' for message in final.messages for call in message.tool_calls)
        assert all(message.role == 'tool' for message in final.messages if message.tool_call_id)
    for sent in provider.requests:
        assert estimate_http_context_tokens(encode_http_model_request(provider.route, sent), sent.max_output_tokens) <= provider.context_tokens
    marker = next(e for e in runner._events(request.request_id) if e.event_type == POLICY_EVENT)
    assert marker.payload['context_version'] == version
    # A newer default must not mutate an old saved run or re-execute any effect.
    monkeypatch.setattr('agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION', 19)
    restarted, _ = _turn_runner(env, provider, registry)
    replay = restarted.run(request)
    assert replay.replayed and replay.final_result == result.final_result
    assert effects == [1, 2] and len(provider.requests) == 3
