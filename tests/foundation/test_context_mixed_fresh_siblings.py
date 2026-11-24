"""A recalled page must not hide other fresh results that fit beside it."""
import json

import pytest

from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.mediated_context_rollover import (
    CURRENT_CONTEXT_VERSION, READ_TOOL_NAME, create_projection, encoded,
    fresh_projection_rows, read_artifact, validate_projection,
)
from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_context_compact import _message


def _messages(*, reader_first=True, text='fresh result ' * 65):
    old = ModelToolCall('old', 'fixture_operation', {'value': 1})
    read = ModelToolCall('read', READ_TOOL_NAME, {'result': 1, 'offset': 0, 'limit': 256})
    fresh = ModelToolCall('fresh', 'fixture_operation', {'value': 2})
    calls = (read, fresh) if reader_first else (fresh, read)
    values = {'read': {'text': 'Exact archived page', 'next_offset': 19, 'complete': False},
              'fresh': {'text': text}}
    return [ModelMessage('system', 'Preserve authority.'), ModelMessage('user', 'Check the saved evidence.'),
            ModelMessage('assistant', '', (old,)), _message(old, {'text': 'older seen ' * 600}),
            ModelMessage('assistant', '', calls), *(_message(call, values[call.call_id]) for call in calls)]


def _project(tmp_path, messages, *, version, restoration, budget=60000):
    store = ImmutableHarnessArtifactStore(tmp_path)
    payload = create_projection(store, messages, 2, budget, version=version,
                                restore_original_exchanges=restoration)
    assert payload is not None
    current = validate_projection(store, payload, messages=messages, base_count=2, version=version)
    assert len(encoded([message.as_dict() for message in current])) <= budget
    original_read = next(message for message in messages if message.tool_call_id == 'read')
    assert next(message for message in current if message.tool_call_id == 'read') == original_read
    assert current[:2] == messages[:2]
    for reference, archived in validate_projection(store, payload, version=version).values():
        assert json.loads(read_artifact(store, reference, version=version)) == archived
    return current


@pytest.mark.parametrize('restoration', [False, True])
@pytest.mark.parametrize('reader_first', [False, True])
@pytest.mark.parametrize('text', ['fresh result ' * 65, '雪"\\\n' * 160], ids=['ascii', 'unicode-escaped'])
def test_small_fresh_sibling_reaches_model_with_exact_reader(tmp_path, restoration, reader_first, text):
    messages = _messages(reader_first=reader_first, text=text)
    current = _project(tmp_path, messages, version=CURRENT_CONTEXT_VERSION, restoration=restoration)
    expected = next(message for message in messages if message.tool_call_id == 'fresh')
    assert next(message for message in current if message.tool_call_id == 'fresh') == expected


@pytest.mark.parametrize('restoration', [False, True])
def test_oversized_sibling_archives_while_reader_stays_exact(tmp_path, restoration):
    messages = _messages(text='large fresh result ' * 6000)
    current = _project(tmp_path, messages, version=CURRENT_CONTEXT_VERSION, restoration=restoration)
    fresh = next(message for message in current if message.tool_call_id == 'fresh')
    assert fresh != next(message for message in messages if message.tool_call_id == 'fresh')
    assert json.loads(fresh.content)['result'] is None


def test_saved_v27_mixed_group_retains_its_old_stub(tmp_path):
    messages = _messages()
    current = _project(tmp_path, messages, version=27, restoration=True)
    assert json.loads(next(message for message in current if message.tool_call_id == 'fresh').content)['result'] is None


def test_reply_sizing_includes_fresh_siblings_beside_protected_pages():
    messages = _messages()
    rows = fresh_projection_rows(messages, 2, version=CURRENT_CONTEXT_VERSION)
    expected = next(message.as_dict() for message in messages if message.tool_call_id == 'fresh')
    assert next(row for row in rows if row.get('tool_call_id') == 'fresh') == expected
