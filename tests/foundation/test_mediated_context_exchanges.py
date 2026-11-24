"""Finished tool arguments can be archived without losing exact evidence."""
import json
import stat
from dataclasses import replace

import pytest

from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.mediated_context_rollover import (
    ContextRolloverCapacityError, READ_TOOL_NAME, ROLLOVER_EVENT,
    create_projection, digest, encoded, media_type, read_artifact, validate_projection,
)
from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_context_compact import _message
from .test_mediated_context_rollover import _registry, _request, _call, _approve
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner
from agent_rocko.mediated_model_tools import MediatedModelToolApprovalPending


def transcript():
    calls = tuple(ModelToolCall(f'proposal-{n}', 'application_self_build_propose',
                  {'after_content': 'EXACT_ARGUMENT\n' + 'x' * 5000}) for n in (1, 2))
    rows = [ModelMessage('system', 'Immutable instructions ' + 'b' * 10000),
            ModelMessage('user', 'Keep all constraints.'), ModelMessage('assistant', 'Two attempts', calls)]
    for call in calls:
        result = _message(call, None, status='failed')
        payload = json.loads(result.content)
        payload['failure'] = 'Call application.self_build.assess first; copy its assessment_sha256.'
        rows.append(replace(result, content=encoded(payload).decode()))
    return rows


def test_large_failed_arguments_fit_with_exact_receipts_and_full_recall(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = transcript()
    with pytest.raises(ContextRolloverCapacityError):
        create_projection(store, messages, 2, 14000, version=4)
    saved = create_projection(store, messages, 2, 14000, version=5)
    projected = validate_projection(store, saved, messages=messages, base_count=2, version=5)
    assert projected[:2] == messages[:2]
    assert len(encoded([m.as_dict() for m in projected])) <= 14000
    assert len(projected) == 3 and not projected[-1].tool_calls
    receipts = json.loads(projected[-1].content)['archived_tool_exchange']
    for number, (reference, row) in validate_projection(store, saved, version=5).items():
        assert json.loads(read_artifact(store, reference, version=5)) == row
        bundle = json.loads(row['content'])
        assert bundle['tool_call'] == messages[2].as_dict()['tool_calls'][number - 1]
        assert bundle['tool_result'] == messages[number + 2].as_dict()
        original = json.loads(messages[number + 2].content)
        assert receipts[number - 1]['receipt'] == original['receipt']
        assert receipts[number - 1]['failure'] == original['failure']
        assert receipts[number - 1]['status'] == 'failed'


def test_latest_mixed_reader_group_stays_exact_and_handles_stay_stable(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = transcript()
    first = create_projection(store, messages, 2, 14000, version=5)
    read = ModelToolCall('reader', READ_TOOL_NAME, {'result': 1, 'offset': 0, 'limit': 2048})
    other = ModelToolCall('other', 'fixture_operation', {'value': 1})
    latest = [ModelMessage('assistant', '', (read, other)),
              _message(read, {'text': 'EXACT_ARGUMENT', 'next_offset': 2048}), _message(other, {'ok': True})]
    messages.extend(latest)
    second = create_projection(store, messages, 2, 15000, version=5)
    assert validate_projection(store, second, messages=messages, version=5)[-3:] == latest
    assert validate_projection(store, first, version=5) == validate_projection(store, second, version=5)


@pytest.mark.parametrize('tamper', ['bundle', 'split', 'base'])
@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_projection_rejects_archive_corruption_partial_groups_and_base_changes(tmp_path, tamper):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = transcript()
    saved = create_projection(store, messages, 2, 14000, version=5)
    if tamper == 'bundle':
        reference, _ = validate_projection(store, saved, version=5)[1]
        path = store.root / reference['relative_path']
        path.chmod(stat.S_IREAD | stat.S_IWRITE)
        path.write_bytes(b'corrupt')
    elif tamper == 'split':
        manifest = json.loads(read_artifact(store, saved['source_manifest'], version=5))
        manifest['replaced_indexes'] = [3]
        saved['source_manifest'] = store.put_bytes(encoded(manifest), media_type=media_type(5)).as_dict()
    else:
        messages[0] = ModelMessage('system', 'Changed instructions')
    with pytest.raises(ValueError):
        validate_projection(store, saved, messages=messages, base_count=2, version=5)


@pytest.mark.parametrize('version', [5, 6, 7, 8, 9])
def test_live_runner_reopens_archived_effect_and_delivers_exact_reader_page_once(tmp_path, monkeypatch, version):
    from .test_stable_host_feedback import pin_legacy_system_feedback
    pin_legacy_system_feedback(monkeypatch)
    monkeypatch.setattr('agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION', version)
    env = _environment(tmp_path)
    effects = []
    registry = _registry(lambda _ctx, args: effects.append(args['value']) or
                         {'text': 'EXACT_RESULT ' + 'x' * 45000}, effect='external_effect')
    read = ModelToolCall('read', READ_TOOL_NAME, {'result': 1, 'offset': 0, 'limit': 2048})
    provider = _ScriptedProvider(env.binding.route, [('', (_call(1),)), ('', (read,)), ('Done.', ())])
    provider.context_tokens = 8192
    request = _request('v5-exchange')
    runner, executor = _turn_runner(env, provider, registry)
    with pytest.raises(MediatedModelToolApprovalPending) as pending:
        runner.run(request)
    _approve(executor, env, pending.value, 1)
    runner, _ = _turn_runner(env, provider, registry)
    outcome = runner.run(request)
    page = json.loads(provider.requests[-1].messages[-1].content)['result']
    assert 'EXACT_RESULT' in page['text'] and 'tool_call' in page['text']
    assert page['next_offset'] == 2048
    for sent in provider.requests:
        assert sent.messages[0].content.startswith(request.messages[0].content + '\n\nHost execution limits:')
        assert sent.messages[1:len(request.messages)] == request.messages[1:]
        assert estimate_http_context_tokens(encode_http_model_request(provider.route, sent), sent.max_output_tokens) <= 8192
        calls = [call.call_id for msg in sent.messages for call in msg.tool_calls]
        assert calls == [msg.tool_call_id for msg in sent.messages if msg.role == 'tool']
    checkpoint = [e for e in runner._events(request.request_id) if e.event_type == ROLLOVER_EVENT][-1]
    manifest = json.loads(read_artifact(env.artifact_store, checkpoint.payload['source_manifest'], version=version))
    exact = [json.loads(read_artifact(env.artifact_store, ref, version=version)) for ref in manifest['sources']]
    assert outcome.transcript_sha256 == digest(exact + [ModelMessage('assistant', 'Done.').as_dict()])
    runner, _ = _turn_runner(env, provider, registry)
    assert runner.run(request).replayed
    assert effects == [1] and len(provider.requests) == 3
