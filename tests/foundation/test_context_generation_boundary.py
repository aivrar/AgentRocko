"""Compaction must preserve the latest tool-result turn boundary."""
import json

import pytest

from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.mediated_context_rollover import (
    create_projection, validate_projection, schema_budget_messages, READ_TOOL_NAME,
    ROLLOVER_EVENT, ContextRolloverCapacityError,
    CURRENT_CONTEXT_VERSION,
)
from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.mediated_model_tools import MediatedModelToolApprovalPending
from .test_mediated_context_compact import _message
from .test_mediated_context_exchanges import transcript
from .test_mediated_context_rollover import _registry, _request, _call, _approve
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner


def test_latest_pair_survives_archiving_with_exact_recall_and_required_schema(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    rows = transcript()
    call = ModelToolCall('prepare', 'application_self_build_prepare_saved', {'proposal_ref': 'a' * 64})
    rows.extend([ModelMessage('assistant', 'Preparing.', (call,)), _message(call, {'candidate_id': 'candidate-1', 'large': 'x' * 45000})])
    saved = create_projection(store, rows, 2, 16000, version=7)
    projected = validate_projection(store, saved, messages=rows, base_count=2, version=7)
    assert projected[-2] == rows[-2]
    assert projected[-1].role == 'tool' and projected[-1].tool_call_id == call.call_id
    assert json.loads(projected[-1].content)['archived_result']['result'] == 3
    reference, archived = validate_projection(store, saved, version=7)[3]
    assert json.loads(archived['content'])['tool_result'] == rows[-1].as_dict()
    assert schema_budget_messages(rows, 2, version=7)[-2:] == rows[-2:]
    assert len(schema_budget_messages(rows, 2, version=6)) == 2
    legacy = create_projection(store, rows, 2, 16000, version=6)
    assert validate_projection(store, legacy, messages=rows, version=6)[-1].role == 'assistant'


def test_oversized_latest_arguments_fail_without_losing_call_identity(tmp_path):
    with pytest.raises(ContextRolloverCapacityError):
        create_projection(ImmutableHarnessArtifactStore(tmp_path), transcript(), 2, 14000, version=7)


def test_strict_generation_boundary_continues_reads_and_reconstructs_without_replay(tmp_path):
    env, effects = _environment(tmp_path), []
    registry = _registry(lambda _ctx, args: effects.append(args['value']) or
                         {'text': 'EXACT_RESULT ' + 'x' * 45000}, effect='external_effect')
    read = ModelToolCall('read', READ_TOOL_NAME, {'result': 1, 'offset': 0, 'limit': 2048})
    provider = _ScriptedProvider(env.binding.route, [('', (_call(1),)), ('', (read,)), ('Done.', ())])
    provider.context_tokens = 8192
    execute = provider.execute

    def strict(request, **kwargs):
        assert request.messages[-1].role in {'user', 'tool'}
        return execute(request, **kwargs)

    provider.execute = strict
    request = _request('v7-boundary')
    runner, executor = _turn_runner(env, provider, registry)
    with pytest.raises(MediatedModelToolApprovalPending) as pending: runner.run(request)
    _approve(executor, env, pending.value, 1)
    runner, _ = _turn_runner(env, provider, registry)
    result = runner.run(request)
    assert result.final_result.content == 'Done.' and effects == [1]
    assert any(e.event_type == ROLLOVER_EVENT and e.payload['context_version'] == CURRENT_CONTEXT_VERSION for e in runner._events(request.request_id))
    # The host limits message comes last (feedback version 5); the tool result is the last tool message.
    last_tool = next(m for m in reversed(provider.requests[-1].messages) if m.role == 'tool')
    assert 'EXACT_RESULT' in json.loads(last_tool.content)['result']['text']
    before = runner._events(request.request_id)
    restarted, _ = _turn_runner(env, provider, registry)
    assert restarted.run(request).replayed
    assert restarted._events(request.request_id) == before and effects == [1] and len(provider.requests) == 3
