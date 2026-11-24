"""Remember observed source ranges without taking capacity from fresh evidence."""
import hashlib
import json
from dataclasses import replace

import pytest

from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.mediated_context_rollover import (
    create_projection, digest, encoded, media_type, read_artifact, validate_projection,
)
from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_context_compact import _message


def _source(*, name='repository_read_range', status='succeeded', override=None):
    first = ModelToolCall('source-a', name, {'path': 'source.py', 'start_line': 1, 'line_count': 200})
    second = ModelToolCall('source-b', 'repository_read_range', {'path': 'source.py', 'start_line': 201, 'line_count': 256})
    content = 'x' * 16000
    result = dict(path='source.py', start_line=1, end_line=200, line_count=200,
                  eof=False, content=content, content_sha256=hashlib.sha256(content.encode()).hexdigest(),
                  next_start_line=201)
    result.update(override or {})
    return [ModelMessage('system', 'Exact rules ' + 'r' * 4000), ModelMessage('user', 'Repair the source.'),
            ModelMessage('assistant', '', (first,)), _message(first, result, status=status),
            ModelMessage('assistant', '', (second,)), _message(second, {'content': 'latest exact answer'})]


def _archived_read(messages):
    return json.loads(messages[2].content)['archived_tool_exchange'][0]


def test_archived_range_keeps_actual_read_metadata_and_exact_text_recall(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = _source()
    saved = create_projection(store, messages, 2, 9000, version=10)
    projected = validate_projection(store, saved, messages=messages, base_count=2, version=10)
    assert projected[:2] == messages[:2] and projected[-2:] == messages[-2:]
    read = _archived_read(projected)
    original = json.loads(messages[3].content)
    assert read['observed_read'] == {key: original['result'][key] for key in
        ('path', 'start_line', 'end_line', 'line_count', 'eof', 'content_sha256')}
    assert read['result'] is None and read['receipt'] == original['receipt']
    assert read['archived_result']['result'] == 1
    assert len(encoded([message.as_dict() for message in projected])) <= 9000
    archived = validate_projection(store, saved, version=10)
    reference, exact = archived[1]
    assert json.loads(read_artifact(store, reference, version=10)) == exact
    assert json.loads(exact['content'])['tool_result'] == messages[3].as_dict()
    assert 'observed_read' not in _archived_read(validate_projection(store,
        create_projection(store, messages, 2, 9000, version=9), messages=messages, version=9))


def test_optional_metadata_never_prevents_an_otherwise_fitting_context(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = _source()
    old = validate_projection(store, create_projection(store, messages, 2, 9000, version=9),
                              messages=messages, version=9)
    exact_budget = len(encoded([m.as_dict() for m in old]))
    current = validate_projection(store, create_projection(store, messages, 2, exact_budget, version=10),
                                  messages=messages, version=10)
    assert current == old  # Optional observations yielded; base and fresh answer did not.


@pytest.mark.parametrize('name,status,override', [
    ('fixture_read', 'succeeded', {}),
    ('repository_read_range', 'failed', {}),
    ('repository_read_range', 'succeeded', {'path': 'p' * 900}),
    ('repository_read_range', 'succeeded', {'start_line': True}),
    ('repository_read_range', 'succeeded', {'end_line': 456}),
    ('repository_read_range', 'succeeded', {'content_sha256': 'unknown'}),
])
def test_only_bounded_successful_source_reads_have_observations(tmp_path, name, status, override):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = _source(name=name, status=status, override=override)
    projected = validate_projection(store, create_projection(store, messages, 2, 9000, version=10),
                                    messages=messages, version=10)
    read = _archived_read(projected)
    assert 'observed_read' not in read
    assert read['status'] == status and read['archived_result']['result'] == 1


def test_regeneration_rejects_changed_observation_even_with_new_valid_artifact_hash(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = _source()
    saved = create_projection(store, messages, 2, 9000, version=10)
    rows = json.loads(read_artifact(store, saved['projection_artifact'], version=10))
    payload = json.loads(rows[2]['content'])
    payload['archived_tool_exchange'][0]['observed_read']['start_line'] = 999
    rows[2]['content'] = encoded(payload).decode()
    tampered = {**saved, 'projection_artifact': store.put_bytes(encoded(rows), media_type=media_type(10)).as_dict(),
                'projection_sha256': digest(rows)}
    with pytest.raises(ValueError, match='exact allowed replacements'):
        validate_projection(store, tampered, messages=messages, version=10)


def test_exact_reader_answer_keeps_priority_over_observations(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = _source()
    call = ModelToolCall('recall', 'context_read_tool_result', {'result': 1, 'offset': 0, 'limit': 2048})
    latest = [ModelMessage('assistant', '', (call,)), _message(call, {'text': 'original page ' + 'x' * 2048})]
    messages = messages[:-2] + latest
    old = validate_projection(store, create_projection(store, messages, 2, 12000, version=9), messages=messages, version=9)
    budget = len(encoded([m.as_dict() for m in old]))
    projected = validate_projection(store, create_projection(store, messages, 2, budget, version=10), messages=messages, version=10)
    assert projected[-2:] == latest and projected == old
