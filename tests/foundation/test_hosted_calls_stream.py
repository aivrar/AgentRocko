"""Source306 (item 5, auditor letter 110500; Grok review): a call that doesn't stream is sent streaming, hosted or
local, so the call watch sees it live. Its caller gets what a whole answer gave: one finished result with its usage
(the usage chunk is asked for), no stream events, and a stop with no content still fails. A route that refuses
streaming or its usage chunk, answers whole, or streams without usage gets its calls as asked from then on. Until a
route has streamed a real answer, the call has no start limit, so an engine holding a whole answer isn't cut."""
import json
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler

import pytest

from agent_rocko import model_request_context
from agent_rocko.model_call_watch import WatchLimits
from agent_rocko.model_provider import ModelProviderError, OpenAICompatibleModelAdapter
from .test_model_call_watch import DONE, THOUGHT, WHOLE, WORD
from .test_model_provider import RunningServer, _request, _route

NO_USAGE = b'data: {"model":"m","choices":[{"delta":{"content":"hi"},"finish_reason":"stop"}]}\n\n'
EMPTY_STOP = b'data: {"model":"m","choices":[{"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":1,' \
             b'"completion_tokens":0,"total_tokens":1}}\n\n'


def _server(seen, *, delays=(), refusal=None, stream_body=(THOUGHT, WORD, DONE), whole=False):
    """Records (stream, stream_options) per call. `delays`: seconds before answering, per call in order."""
    delays = list(delays)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            return

        def do_POST(self):
            sent = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((sent["stream"], sent.get("stream_options")))
            time.sleep(delays.pop(0) if delays else 0.0)
            if refusal is not None and sent["stream"]:  # As an engine that can't stream says so.
                status, body, kind = 400, refusal, "application/json"
            elif sent["stream"] and not whole:
                status, body, kind = 200, b"".join(stream_body), "text/event-stream"
            else:  # Asked as a whole answer, or an engine that ignores "stream".
                status, body, kind = 200, WHOLE, "application/json; charset=utf-8"
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    return Handler


def _hosted(server):
    return _route(server, provider_id="hosted.test", privacy="remote_allowed")


def _ask():
    return replace(_request(), stream=False)


@pytest.fixture(autouse=True)
def _fresh_routes(monkeypatch):
    monkeypatch.setattr(model_request_context, "_NO_STREAM", set())
    monkeypatch.setattr(model_request_context, "_STREAMS_PROVEN", set())


def test_a_call_that_does_not_stream_is_sent_streaming_and_answers_once():
    seen, events = [], []
    request = _ask()
    with RunningServer(_server(seen)) as server:
        result = OpenAICompatibleModelAdapter(_hosted(server), api_key="k").execute(request,
                                                                                    on_stream_event=events.append)
    assert seen == [(True, {"include_usage": True})]  # The usage chunk is asked for.
    assert result.content == "hi" and result.usage is not None and result.usage.total_tokens == 2
    assert request.stream is False and events == []  # The caller's request and its view are unchanged.
    with RunningServer(_server(seen)) as server:  # A local route streams it too.
        local = OpenAICompatibleModelAdapter(_route(server), api_key="k").execute(request)
    assert seen[-1][0] is True and local.content == "hi"


@pytest.mark.parametrize("refusal", [b'{"error":{"message":"stream is not supported by this server"}}',
                                     b'{"error":"Unrecognized request argument supplied: stream_options"}'],
                         ids=["stream", "usage_chunk"])
def test_a_route_that_refuses_a_streamed_call_is_sent_it_as_asked_from_then_on(refusal):
    seen = []
    with RunningServer(_server(seen, refusal=refusal)) as server:
        adapter = OpenAICompatibleModelAdapter(_hosted(server), api_key="k")
        first, second = adapter.execute(_ask()), adapter.execute(_ask())
    assert [sent for sent, _ in seen] == [True, False, False]  # One refusal, then as asked.
    assert first.content == second.content == "hi" and first.usage is not None


def test_an_upstream_error_does_not_turn_streaming_off():
    seen = []
    with RunningServer(_server(seen, refusal=b'{"error":"upstream error","stream":true}')) as server:
        adapter = OpenAICompatibleModelAdapter(_hosted(server), api_key="k")
        for _ in range(2):
            with pytest.raises(ModelProviderError):
                adapter.execute(_ask())
    assert [sent for sent, _ in seen] == [True, True]


def test_the_start_limit_waits_until_the_route_has_streamed_a_real_answer(monkeypatch):
    monkeypatch.setattr("agent_rocko.model_call_watch.HOSTED_LIMITS", WatchLimits(0.05, 0.05, 0.05))
    with RunningServer(_server([], delays=(0.3, 0.0, 1.0))) as server:
        adapter = OpenAICompatibleModelAdapter(_hosted(server), api_key="k")
        assert adapter.execute(_ask()).content == "hi"  # Slow to start, not proven yet: the route timeout guards it.
        adapter.execute(_ask())  # It streamed a real answer with its usage.
        started = time.monotonic()
        with pytest.raises(ModelProviderError) as stopped:
            adapter.execute(_ask())
    assert stopped.value.code == "timeout" and stopped.value.watch_reason == "no_start"
    assert time.monotonic() - started < 1


def test_an_engine_that_holds_a_whole_answer_is_not_cut_at_the_start_limit(monkeypatch):
    monkeypatch.setattr("agent_rocko.model_call_watch.HOSTED_LIMITS", WatchLimits(0.05, 0.05, 0.05))
    seen = []
    with RunningServer(_server(seen, delays=(0.3,), whole=True)) as server:
        adapter = OpenAICompatibleModelAdapter(_hosted(server), api_key="k")
        first, second = adapter.execute(_ask()), adapter.execute(_ask())
    assert [sent for sent, _ in seen] == [True, False]  # Read whole, then sent as asked.
    assert first.content == second.content == "hi" and first.usage is not None


def test_a_route_that_streams_without_usage_is_sent_its_calls_as_asked():
    seen = []
    with RunningServer(_server(seen, stream_body=(NO_USAGE, DONE))) as server:
        adapter = OpenAICompatibleModelAdapter(_hosted(server), api_key="k")
        first, second = adapter.execute(_ask()), adapter.execute(_ask())
    assert [sent for sent, _ in seen] == [True, False]
    assert first.content == "hi" and second.usage is not None  # Later callers get the usage a whole answer has.


def test_a_streamed_stop_with_no_content_fails_as_a_whole_answer_does():
    with RunningServer(_server([], stream_body=(EMPTY_STOP, DONE))) as server:
        with pytest.raises(ModelProviderError) as failed:
            OpenAICompatibleModelAdapter(_hosted(server), api_key="k").execute(_ask())
    assert failed.value.code == "invalid_response"
