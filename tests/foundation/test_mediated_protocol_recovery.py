"""Correct one completed format failure without replaying tools or widening authority."""
import hashlib
import json
import sys
from dataclasses import replace

import pytest

from agent_rocko import native_cli_provider
from agent_rocko.model_provider import (
    ModelExecutionCancelled, ModelMessage, ModelProviderCleanupError,
    ModelProviderError, ModelRequest, ModelResponseObservation,
)
from agent_rocko.model_tool_contracts import ModelToolCall, ModelToolDefinition
from agent_rocko.native_cli_provider import CodexCliModelAdapter, GrokCliModelAdapter
from agent_rocko.operation_debug_log import OperationDebugLog
from .test_mediated_tool_execution import (
    _environment, _fixture_registry, _ScriptedProvider, _turn_runner,
)
from .test_native_cli_provider import _captured
from . import test_mediated_task_budget as budgets

clock = budgets.clock
PRIVATE = 'private-rejected-answer-canary'


def request():
    return ModelRequest('protocol-recovery', (ModelMessage('user', 'Use the saved result.'),),
                        max_output_tokens=512, stream=False)


def failure(request_id, *, code='invalid_tool_protocol', finish='stop'):
    return ModelProviderError(code, 'Response format was rejected', response_observation=
        ModelResponseObservation(request_id, finish, None,
                                 hashlib.sha256(PRIVATE.encode()).hexdigest(), len(PRIVATE), len(PRIVATE)))


class Provider(_ScriptedProvider):
    def __init__(self, route, responses, change=lambda error: error):
        super().__init__(route, responses)
        self.change = change

    def execute(self, request, **kwargs):
        if self.responses[0] == 'malformed':
            self.responses.pop(0)
            self.requests.append(request)
            raise self.change(failure(request.request_id))
        return super().execute(request, **kwargs)


def test_correction_preserves_prior_effect_and_resumes_after_interruption(tmp_path, monkeypatch):
    env, calls = _environment(tmp_path), []
    registry = _fixture_registry(lambda _ctx, args: calls.append(args['value']) or {'value': args['value']})
    provider = Provider(env.binding.route, [
        ('', (ModelToolCall('once', 'fixture_operation', {'value': 7}),)),
        'malformed', ('Saved result: 7.', ()),
    ])
    runner, _ = _turn_runner(env, provider, registry)
    original = runner._turn_request

    def disconnect(*args, **kwargs):
        if args[2] == 3:
            raise ConnectionError('Caller detached before the correction was prepared')
        return original(*args, **kwargs)

    monkeypatch.setattr(runner, '_turn_request', disconnect)
    with pytest.raises(ConnectionError):
        runner.run(request())
    assert len(provider.requests) == 2 and calls == [7]
    resumed, _ = _turn_runner(env, provider, registry)
    progress = []
    result = resumed.run(request(), on_stream_event=progress.append)
    assert result.final_result.content == 'Saved result: 7.' and calls == [7]
    assert len(provider.requests) == 3
    assert any('Host response correction:' in m.content for m in provider.requests[-1].messages)
    assert PRIVATE not in json.dumps([m.as_dict() for m in provider.requests[-1].messages])
    assert any(e.activity and e.activity['activity_id'] == 'response-correction-2' for e in progress)
    events = resumed._events(request().request_id)
    replay, _ = _turn_runner(env, provider, registry)
    assert replay.run(request()).final_result == result.final_result
    assert replay._events(request().request_id) == events
    assert len(provider.requests) == 3 and calls == [7]
    assert env.broker.snapshot()['active_activity_count'] == 0


@pytest.mark.parametrize('turns, count', [(1, 1), (4, 2)])
def test_repeated_bad_format_stops_and_reconstruction_cannot_reset_allowance(tmp_path, turns, count):
    env = _environment(tmp_path)
    provider = Provider(env.binding.route, ['malformed', 'malformed'])
    for _ in range(2):
        runner, _ = _turn_runner(env, provider, max_turns=turns)
        with pytest.raises(ModelProviderError) as caught:
            runner.run(request())
        assert caught.value.code == 'invalid_tool_protocol'
    assert len(provider.requests) == count


def test_legacy_policy_does_not_gain_a_retry(tmp_path, monkeypatch):
    env = _environment(tmp_path)
    provider = Provider(env.binding.route, ['malformed'])
    runner, _ = _turn_runner(env, provider)
    append = runner._append

    def legacy(*args, **kwargs):
        if kwargs['event_type'] == 'mediated_model_turn.context_policy':
            kwargs['payload'] = {k: v for k, v in kwargs['payload'].items() if k != 'response_format_retries'}
        return append(*args, **kwargs)

    monkeypatch.setattr(runner, '_append', legacy)
    for current in (runner, _turn_runner(env, provider)[0]):
        with pytest.raises(ModelProviderError):
            current.run(request())
    assert len(provider.requests) == 1


@pytest.mark.parametrize('change', [
    lambda e: ModelProviderError(e.code, 'No complete response evidence'),
    lambda e: ModelProviderCleanupError('resource_release_failed', e),
    lambda e: ModelExecutionCancelled(),
    lambda e: failure(e.response_observation.request_id, finish='length'),
    lambda e: failure(e.response_observation.request_id, finish='error'),
    lambda e: failure(e.response_observation.request_id, code='unauthorized_tool_call', finish='length'),
    lambda e: failure(e.response_observation.request_id, code='timeout'),
])
def test_unconfirmed_cancelled_truncated_or_unauthorized_work_is_not_retried(tmp_path, change):
    env = _environment(tmp_path)
    provider = Provider(env.binding.route, ['malformed'], change)
    runner, _ = _turn_runner(env, provider)
    with pytest.raises(ModelProviderError):
        runner.run(request())
    assert len(provider.requests) == 1


def test_deadline_still_stops_correction(tmp_path, clock):
    env = _environment(tmp_path)

    def elapsed(error):
        clock.advance(budgets.NS)
        return error

    provider = Provider(env.binding.route, ['malformed'], elapsed)
    runner = budgets._compose(env, provider, seconds=1).runner
    with pytest.raises(ModelProviderError):
        runner.run(request())
    assert len(provider.requests) == 1


def test_failed_receipt_write_cannot_authorize_correction(tmp_path, monkeypatch):
    env = _environment(tmp_path)
    provider = Provider(env.binding.route, ['malformed'])
    runner, _ = _turn_runner(env, provider)
    append = runner._append

    def disk_failure(*args, **kwargs):
        if kwargs['event_type'] == 'mediated_model_turn.model_failed':
            raise OSError('Test failure persisting response receipt')
        return append(*args, **kwargs)

    monkeypatch.setattr(runner, '_append', disk_failure)
    with pytest.raises(ModelProviderError):
        runner.run(request())
    assert len(provider.requests) == 1


def test_complete_json_format_failure_can_be_corrected(tmp_path):
    env = _environment(tmp_path)
    provider = Provider(env.binding.route, ['malformed', ('{"result": 7}', ())],
                        lambda e: failure(e.response_observation.request_id, code='invalid_json_output'))
    runner, _ = _turn_runner(env, provider)
    result = runner.run(replace(request(), require_json_object=True))
    assert json.loads(result.final_result.content) == {'result': 7}
    assert len(provider.requests) == 2


@pytest.mark.parametrize('adapter_type', [CodexCliModelAdapter, GrokCliModelAdapter])
def test_native_rejection_retains_complete_answer_facts_without_private_text(tmp_path, monkeypatch, adapter_type):
    if adapter_type is CodexCliModelAdapter:
        raw = b'\n'.join(json.dumps(row).encode() for row in [
            {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': PRIVATE}},
            {'type': 'turn.completed'},
        ])
    else:
        raw = json.dumps({'response': PRIVATE, 'stopReason': 'stop'}).encode()
    monkeypatch.setattr(native_cli_provider, '_run_bounded_process', lambda *a, **kw: _captured(raw, stderr=b'noise'))
    log = OperationDebugLog(tmp_path / 'logs')
    adapter = adapter_type(executable=sys.executable, workspace_root=tmp_path,
                           scratch_root=tmp_path, operation_log=log)
    tool = ModelToolDefinition('read', 'Read a result.', {
        'type': 'object', 'properties': {}, 'required': [], 'additionalProperties': False})
    with pytest.raises(ModelProviderError) as caught:
        adapter.execute(replace(request(), tools=(tool,)))
    error = caught.value
    assert error.code == 'invalid_tool_protocol' and error.process_returncode == 0
    assert error.response_observation.request_id == request().request_id
    assert error.response_observation.response_sha256 == hashlib.sha256(PRIVATE.encode()).hexdigest()
    assert error.response_observation.finish_reason == 'stop'
    saved = log.path.read_text()
    assert error.response_observation.response_sha256 in saved
    assert PRIVATE not in saved + str(error)


def test_unknown_finish_label_is_not_retained_as_response_metadata(tmp_path, monkeypatch):
    raw = b'\n'.join(json.dumps(row).encode() for row in [
        {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'invalid'}},
        {'type': 'turn.completed', 'finish_reason': PRIVATE},
    ])
    monkeypatch.setattr(native_cli_provider, '_run_bounded_process', lambda *a, **kw: _captured(raw))
    log = OperationDebugLog(tmp_path / 'logs')
    adapter = CodexCliModelAdapter(executable=sys.executable, workspace_root=tmp_path,
                                  scratch_root=tmp_path, operation_log=log)
    tool = ModelToolDefinition('read', 'Read a result.', {
        'type': 'object', 'properties': {}, 'required': [], 'additionalProperties': False})
    with pytest.raises(ModelProviderError) as caught:
        adapter.execute(replace(request(), tools=(tool,)))
    assert caught.value.response_observation is None
    assert PRIVATE not in log.path.read_text() + str(caught.value)
