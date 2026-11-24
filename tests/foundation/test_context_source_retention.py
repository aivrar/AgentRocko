"""Exact earlier source survives compaction when real capacity remains."""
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
from .test_context_read_observations import _source, _archived_read


def source():
    messages = _source()
    value = json.loads(messages[3].content)
    content = 'const label = "résumé";\n' * 50
    value['result'].update(content=content, content_sha256=hashlib.sha256(content.encode()).hexdigest())
    messages[3] = replace(messages[3], content=encoded(value).decode())
    return messages


def project(store, messages, budget, version=12):
    saved = create_projection(store, messages, 2, budget, version=version)
    return saved, validate_projection(store, saved, messages=messages, version=version)


def test_exact_previous_source_retained_with_receipt_archive_and_current_answer(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = source()
    saved, current = project(store, messages, 11000)
    _, old = project(store, messages, 11000, version=11)
    read = _archived_read(current)
    original = json.loads(messages[3].content)
    assert read['observed_read']['content'] == original['result']['content']
    assert 'content' not in _archived_read(old)['observed_read']
    assert read['receipt'] == original['receipt']
    assert current[:2] == messages[:2] and current[-2:] == messages[-2:]
    assert len(encoded([m.as_dict() for m in current])) <= 11000
    # Source retention is evidence text, not resurrected tool calls/schemas.
    assert not current[2].tool_calls
    reference, exact = validate_projection(store, saved, version=12)[1]
    assert json.loads(read_artifact(store, reference, version=12)) == exact
    assert json.loads(exact['content'])['tool_result'] == messages[3].as_dict()


def test_source_yields_to_exact_reader_answer_and_required_context(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = source()
    _, old = project(store, messages, 11000, version=11)
    budget = len(encoded([m.as_dict() for m in old]))
    _, current = project(store, messages, budget)
    assert current == old
    assert 'content' not in _archived_read(current)['observed_read']


def test_repeated_identical_reads_keep_one_exact_copy_newest_first(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = source()
    call = ModelToolCall('repeat-source', 'repository_read_range', {'path': 'source.py', 'start_line': 1, 'line_count': 200})
    repeated = replace(messages[3], tool_call_id=call.call_id)
    messages = messages[:-2] + [ModelMessage('assistant', '', (call,)), repeated] + messages[-2:]
    _, current = project(store, messages, 15000)
    reads = [json.loads(m.content)['archived_tool_exchange'][0]['observed_read'] for m in current[2:4]]
    assert 'content' not in reads[0]
    assert reads[1]['content'] == json.loads(repeated.content)['result']['content']


def test_mismatched_source_digest_is_not_copied(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = source()
    value = json.loads(messages[3].content)
    value['result']['content_sha256'] = '0' * 64
    messages[3] = replace(messages[3], content=encoded(value).decode())
    _, current = project(store, messages, 11000)
    assert 'content' not in _archived_read(current)['observed_read']


def test_tampered_retained_text_rejected_even_with_rehashed_projection(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = source()
    saved, _ = project(store, messages, 11000)
    rows = json.loads(read_artifact(store, saved['projection_artifact'], version=12))
    body = json.loads(rows[2]['content'])
    body['archived_tool_exchange'][0]['observed_read']['content'] = 'fabricated source'
    rows[2]['content'] = encoded(body).decode()
    tampered = {**saved, 'projection_artifact': store.put_bytes(encoded(rows), media_type=media_type(12)).as_dict(),
                'projection_sha256': digest(rows)}
    with pytest.raises(ValueError, match='exact allowed replacements'):
        validate_projection(store, tampered, messages=messages, version=12)
