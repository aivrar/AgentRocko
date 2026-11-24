"""Real local HTTP reasoning measurements without retaining private text."""
import json
from dataclasses import replace
from http.server import BaseHTTPRequestHandler

import pytest

from agent_rocko.model_provider import ModelMessage, ModelRequest, OpenAICompatibleModelAdapter
from agent_rocko.model_reply_budget import reply_budget_warning
from .test_model_provider import RunningServer, _route


@pytest.mark.parametrize('stream', [False, True])
@pytest.mark.parametrize('field', ['reasoning', 'reasoning_content'])
def test_http_reasoning_is_counted_without_changing_durable_result_or_exposing_text(stream, field):
    private = 'private reasoning must never appear in logs'
    usage = {'prompt_tokens': 10, 'completion_tokens': 32, 'total_tokens': 42}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def do_POST(self):
            self.rfile.read(int(self.headers['Content-Length']))
            if stream:
                events = [{'choices': [{'delta': {field: private[:9]}, 'finish_reason': None}]},
                          {'choices': [{'delta': {field: private[9:]}, 'finish_reason': 'length'}], 'usage': usage}]
                body = b''.join(b'data: '+json.dumps(e).encode()+b'\n\n' for e in events)+b'data: [DONE]\n\n'
            else:
                body = json.dumps({'choices': [{'message': {'content': '', field: private},
                                    'finish_reason': 'length'}], 'usage': usage}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream' if stream else 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    with RunningServer(Handler) as server:
        request = ModelRequest(request_id='count-reasoning', messages=(ModelMessage('user', 'Read status.'),),
                               max_output_tokens=32, stream=stream)
        result = OpenAICompatibleModelAdapter(_route(server, provider_id='lmstudio')).execute(request)
    assert result.content == '' and result.finish_reason == 'length'
    assert result.reasoning_chars == len(private) and result.reasoning_fields == (field,)
    warning = reply_budget_warning(request, result)
    assert warning['output_limit_stage'] == 'reasoning'
    assert warning['reported_reasoning_chars'] == len(private)
    assert warning['reported_reasoning_fields'] == [field]
    assert warning['automatic_limit_change'] is False
    assert private not in json.dumps(warning) and private not in json.dumps(result.as_dict())
    # Counts use the existing separate diagnostic path. Historical result
    # hashes, strict v1 readers, replay, and output/review binding stay intact.
    assert result.as_dict() == replace(result, reasoning_chars=None, reasoning_fields=()).as_dict()
    assert type(result).from_dict(result.as_dict()).as_dict() == result.as_dict()


def test_reasoning_measurement_does_not_infer_a_cause_from_body_size_or_usage():
    from types import SimpleNamespace
    request = SimpleNamespace(max_output_tokens=32)
    result = SimpleNamespace(finish_reason='length', content='', tool_calls=(),
                             usage=SimpleNamespace(completion_tokens=32))
    warning = reply_budget_warning(request, result)
    assert 'reported_reasoning_chars' not in warning and 'output_limit_stage' not in warning
    result.reasoning_chars = 0
    result.reasoning_fields = ('reasoning',)
    assert reply_budget_warning(request, result)['output_limit_stage'] == 'not_determined'


@pytest.mark.parametrize('stream', [False, True])
@pytest.mark.parametrize('reported,expected', [(32,32),(0,0),(-1,None),(True,None),(33,None),(None,None)])
def test_reported_reasoning_tokens_are_bounded_by_real_completion_usage(stream, reported, expected):
    usage = {'prompt_tokens': 10, 'completion_tokens': 32, 'total_tokens': 42,
             'completion_tokens_details': {'reasoning_tokens': reported}}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def do_POST(self):
            self.rfile.read(int(self.headers['Content-Length']))
            payload = {'choices': [{'delta' if stream else 'message': {'content': ''},
                                    'finish_reason': 'length'}], 'usage': usage}
            body = (b'data: '+json.dumps(payload).encode()+b'\n\ndata: [DONE]\n\n'
                    if stream else json.dumps(payload).encode())
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream' if stream else 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    with RunningServer(Handler) as server:
        request = ModelRequest(request_id='count-reasoning-tokens', messages=(ModelMessage('user','Reply.'),),
                               max_output_tokens=32, stream=stream)
        result = OpenAICompatibleModelAdapter(_route(server, provider_id='lmstudio')).execute(request)
    assert result.reasoning_tokens == expected
    warning = reply_budget_warning(request,result)
    if expected is None:
        assert 'reported_reasoning_tokens' not in warning
    else:
        assert warning['reported_reasoning_tokens'] == expected
        assert warning['output_limit_stage'] == ('reasoning' if expected == 32 else 'not_determined')
    assert result.as_dict() == replace(result,reasoning_tokens=None).as_dict()
