"""Tight contexts deliver useful new answers without changing source history."""
import json
from dataclasses import replace

import pytest

from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.mediated_context_rollover import (
    ContextRolloverCapacityError, READ_TOOL_NAME, create_projection, encoded,
    read_artifact, validate_projection,
)
from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_context_compact import _message


def _source():
    older = ModelToolCall('older', 'fixture_read', {'part': 0})
    calls = tuple(ModelToolCall(f'new-{n}', 'fixture_read', {'part': n}) for n in (1, 2, 3))
    return [ModelMessage('system', 'Exact constraints ' + 'c' * 4000),
            ModelMessage('user', 'Evaluate the evidence; do not repeat effects.'),
            ModelMessage('assistant', '', (older,)), _message(older, {'text': 'old' * 15000}),
            ModelMessage('assistant', 'Reading three sources.', calls),
            *(_message(call, {'text': text * size}) for call, text, size in
              zip(calls, ('A', 'B', 'C'), (1500, 3500, 18000)))]


def test_latest_small_answers_survive_while_large_answer_remains_exactly_recallable(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = _source()
    legacy = create_projection(store, messages, 2, 13000, version=8)
    old_rows = validate_projection(store, legacy, messages=messages, version=8)
    assert all(json.loads(m.content)['result'] is None for m in old_rows[-3:])
    saved = create_projection(store, messages, 2, 13000, version=9)
    current = validate_projection(store, saved, messages=messages, base_count=2, version=9)
    assert current[:2] == messages[:2]
    assert current[-4:-1] == messages[-4:-1]  # Real call and two unchanged answers.
    assert json.loads(current[-1].content)['archived_result']['result'] == 4
    assert len(encoded([m.as_dict() for m in current])) <= 13000
    calls = [call.call_id for m in current for call in m.tool_calls]
    assert calls == [m.tool_call_id for m in current if m.role == 'tool']
    archived = validate_projection(store, saved, version=9)
    assert set(archived) == {1, 4}
    assert json.loads(archived[4][1]['content'])['tool_result'] == messages[-1].as_dict()
    manifest = json.loads(read_artifact(store, saved['source_manifest'], version=9))
    exact = [json.loads(read_artifact(store, ref, version=9)) for ref in manifest['sources']]
    assert exact == [m.as_dict() for m in messages]
    assert validate_projection(store, legacy, messages=messages, version=8) == old_rows
    with pytest.raises(ValueError, match='source differs'):
        validate_projection(store, saved, messages=[*messages[:-2], replace(messages[-2], content='{}'), messages[-1]], version=9)


def test_later_archival_preserves_handles_and_never_hides_latest_reader(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = _source()
    first = create_projection(store, messages, 2, 13000, version=9)
    read = ModelToolCall('read-c', READ_TOOL_NAME, {'result': 4, 'offset': 0, 'limit': 2048})
    latest = [ModelMessage('assistant', '', (read,)), _message(read, {'text': 'C' * 2048, 'next_offset': 2048})]
    messages.extend(latest)
    second = create_projection(store, messages, 2, 13000, version=9)
    assert validate_projection(store, second, messages=messages, version=9)[-2:] == latest
    before, after = (validate_projection(store, p, version=9) for p in (first, second))
    assert set(after) == {1, 2, 3, 4} and all(after[n] == item for n, item in before.items())
    with pytest.raises(ContextRolloverCapacityError, match='latest exact reader'):
        create_projection(store, messages, 2, 6500, version=9)
