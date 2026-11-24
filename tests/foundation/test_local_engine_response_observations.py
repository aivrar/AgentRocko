"""Optional engine diagnostics cross real HTTP and managed replay boundaries."""
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading

import pytest

from agent_rocko.model_provider import (
    ModelExecutionResult, ModelProviderError, OpenAICompatibleModelAdapter, _engine_response_fields,
)
from agent_rocko.operation_debug_log import OperationDebugLog
from .test_model_provider import RunningServer, _request, _route
from .test_inference_model_fleet import _composition, _configuration, _manager, _port, _ready_record


TIMINGS = {'cache_n': 236, 'prompt_n': 1, 'prompt_ms': 30.5, 'predicted_n': 2, 'predicted_ms': 61.0}
USAGE = {'prompt_tokens': 237, 'completion_tokens': 2, 'total_tokens': 239,
         'prompt_tokens_details': {'cached_tokens': 236}}


def handler_for(*, stream, timings=TIMINGS, usage=USAGE, done=True, extra_stream=None):
    class Handler(BaseHTTPRequestHandler):
        requests = []
        def log_message(self, *_):
            pass

        def do_POST(self):
            self.requests.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
            if stream:
                payloads = [
                    {'model': 'fixture', 'choices': [{'delta': {'content': 'private answer'}, 'finish_reason': 'stop'}],
                     'timings': timings},
                    {'choices': [], 'usage': usage},
                ]
                if extra_stream is not None:
                    payloads.append(extra_stream)
                body = b''.join(b'data: ' + json.dumps(p).encode() + b'\n\n' for p in payloads)
                if done:
                    body += b'data: [DONE]\n\n'
            else:
                body = json.dumps({'model': 'fixture', 'timings': timings, 'usage': usage,
                    'private': 'do not retain', 'choices': [{'message': {'content': 'private answer'},
                                                          'finish_reason': 'stop'}]}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream' if stream else 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    return Handler


@pytest.mark.parametrize('stream', [False, True])
def test_real_response_fields_are_bounded_separate_and_do_not_change_result_contract(stream):
    handler = handler_for(stream=stream, timings={**TIMINGS, 'prompt': 'private source', 'unknown': [1, 2, 3]})
    observed = []
    with RunningServer(handler) as server:
        result = OpenAICompatibleModelAdapter(_route(server), response_observer=observed.append).execute(
            _request(stream=stream))
    assert len(observed) == 1
    value = observed[0]
    assert value['fields'] == {'timings': TIMINGS, 'usage': {'prompt_tokens': 237, 'cached_prompt_tokens': 236}}
    assert value['request_id'] == result.request_id and value['response_sha256'] == result.response_sha256
    assert value['stream'] is stream and value['basis'] == 'last_returned_field_groups'
    assert 'private' not in json.dumps(value) and 'unknown' not in json.dumps(value)
    assert result.content == 'private answer'
    assert ModelExecutionResult.from_dict(result.as_dict()).as_dict() == result.as_dict()
    assert 'engine_fields' not in result.as_dict() and 'response_observation' not in result.as_dict()
    assert result.usage.as_dict() == {'prompt_tokens': 237, 'completion_tokens': 2, 'total_tokens': 239}
    assert 'timings' not in handler.requests[0] and 'cache_prompt' not in handler.requests[0]


def test_stream_last_present_group_overwrites_invalid_values_without_zero_fabrication():
    observed = []
    handler = handler_for(stream=True, usage={**USAGE, 'prompt_tokens_details': {'cached_tokens': 0}},
                          extra_stream={'choices': [], 'timings': {'cache_n': True, 'prompt_ms': -1}})
    with RunningServer(handler) as server:
        result = OpenAICompatibleModelAdapter(_route(server), response_observer=observed.append).execute(_request())
    assert result.content == 'private answer'
    assert observed[0]['fields']['timings'] == dict.fromkeys(TIMINGS)
    assert observed[0]['fields']['usage']['cached_prompt_tokens'] == 0


def test_absent_response_metrics_never_reuse_an_earlier_request_observation():
    observed = []
    handler = handler_for(stream=False)
    with RunningServer(handler) as first, RunningServer(handler_for(stream=False, timings=None,
        usage={'prompt_tokens': 3, 'completion_tokens': 1, 'total_tokens': 4})) as second:
        adapter = OpenAICompatibleModelAdapter(_route(first), response_observer=observed.append)
        adapter.execute(_request(stream=False))
        adapter.route = _route(second)
        result = adapter.execute(replace(_request(stream=False), request_id='second'))
    assert result.content == 'private answer' and len(observed) == 1
    assert observed[0]['request_id'] == 'request-1'


def test_invalid_optional_values_are_unknown_and_do_not_export_provider_payload():
    value = _engine_response_fields({'timings': {'cache_n': True, 'prompt_n': -1, 'predicted_n': 2**63,
                                                'prompt_ms': float('inf'), 'predicted_ms': float('nan'),
                                                'private': 'never'},
                                     'usage': {**USAGE, 'prompt_tokens_details': {'cached_tokens': 238}}})
    assert value == {'timings': dict.fromkeys(TIMINGS),
                     'usage': {'prompt_tokens': 237, 'cached_prompt_tokens': None}}
    observed = []
    with RunningServer(handler_for(stream=False, timings={'prompt_ms': 'private value'},
        usage={**USAGE, 'prompt_tokens_details': {'cached_tokens': True}})) as server:
        result = OpenAICompatibleModelAdapter(_route(server), response_observer=observed.append).execute(
            _request(stream=False))
    assert result.content == 'private answer' and not observed


def test_deepseek_cache_hit_fields_count_as_cached_prompt_tokens():
    # B1 (Source153): DeepSeek's prefix-cache fields were never read, so its cache hit rate was unknown.
    deepseek = {'prompt_tokens': 1000, 'completion_tokens': 5, 'total_tokens': 1005,
                'prompt_cache_hit_tokens': 768, 'prompt_cache_miss_tokens': 232}
    assert _engine_response_fields({'usage': deepseek})['usage'] == {'prompt_tokens': 1000, 'cached_prompt_tokens': 768}
    for bad in ({**deepseek, 'prompt_cache_miss_tokens': 100}, {**deepseek, 'prompt_cache_hit_tokens': True},
                {key: item for key, item in deepseek.items() if key != 'prompt_cache_miss_tokens'}):
        assert _engine_response_fields({'usage': bad})['usage']['cached_prompt_tokens'] is None  # Unknown, not 0.
    both = {**deepseek, 'prompt_tokens_details': {'cached_tokens': 512}}
    assert _engine_response_fields({'usage': both})['usage']['cached_prompt_tokens'] == 512  # The OpenAI field wins.
    observed = []
    with RunningServer(handler_for(stream=False, usage=deepseek)) as server:
        result = OpenAICompatibleModelAdapter(_route(server), response_observer=observed.append).execute(
            _request(stream=False))
    assert result.cached_prompt_tokens == 768 and observed


def test_failed_stream_and_failed_diagnostic_sink_preserve_execution_outcomes():
    observed = []
    with RunningServer(handler_for(stream=True, done=False)) as server:
        with pytest.raises(ModelProviderError, match='before') as failure:
            OpenAICompatibleModelAdapter(_route(server), response_observer=observed.append).execute(_request())
        assert failure.value.code == 'truncated_response' and not observed
    def failing_sink(_value):
        raise OSError('diagnostic storage unavailable')
    with RunningServer(handler_for(stream=False)) as server:
        result = OpenAICompatibleModelAdapter(_route(server), response_observer=failing_sink).execute(
            _request(stream=False))
    assert result.content == 'private answer'


class ManagedServer(RunningServer):
    def __init__(self, handler):
        self.server = ThreadingHTTPServer(('127.0.0.1', _port()), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)


@pytest.mark.parametrize('stream', [False, True])
def test_managed_inference_logs_exact_generation_and_replay_does_not_log_again(tmp_path, monkeypatch, stream):
    handler = handler_for(stream=stream)
    with ManagedServer(handler) as server:
        configuration = _configuration(server.server_address[1])
        manager = _manager(tmp_path, _composition(tmp_path))
        manager.operation_log = OperationDebugLog(tmp_path / 'diagnostics')
        record = {**_ready_record(configuration), 'launch_contract_sha256': '4' * 64}
        monkeypatch.setattr(manager, '_record_for_route', lambda _: record)
        monkeypatch.setattr(manager, 'status', lambda _ident, *, probe_health=True: {
            'published': True, 'active_health': True if probe_health else None,
            'request_context_tokens': configuration.request_context_tokens,
            'worker_generation': record['worker_generation'],
            'configuration_sha256': record['configuration_sha256']})
        request = _request(stream=stream)
        first = manager.infer(configuration.route_ref, request, idempotency_scope='session')
        replay = manager.infer(configuration.route_ref, request, idempotency_scope='session')
        assert replay.replayed and replay.result.as_dict() == first.result.as_dict()
        assert len(handler.requests) == 1
    saved = OperationDebugLog(tmp_path / 'diagnostics').tail()
    events = [e for e in saved if e['event_type'] == 'inference.fleet.response_observation']
    assert len(events) == 1
    event = events[0]
    assert event['correlation']['request_id'] == request.request_id
    assert event['correlation']['instance_id'] == configuration.instance_id
    assert event['details']['worker_generation'] == record['worker_generation']
    assert event['details']['configuration_sha256'] == configuration.semantic_sha256
    assert event['details']['launch_contract_sha256'] == '4' * 64
    assert event['details']['observation']['response_sha256'] == first.result.response_sha256
    assert event['details']['observation']['fields']['timings'] == TIMINGS
    assert 'private answer' not in json.dumps(saved)
