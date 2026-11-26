"""Source306 (item 5, auditor letter 110500; Grok review): a call that doesn't stream is sent streaming, hosted or
local, so the call watch sees it live. Its caller gets what a whole answer gave: one finished result with its usage
(the usage chunk is asked for), no stream events, and a stop with no content still fails. When promotion fails,
explicit streams still go out as requested. Until a route has streamed a real answer, a promoted call has no start
limit, so an engine holding a whole answer isn't cut."""
import json
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler

import pytest

from agent_rocko import model_request_context
from agent_rocko.model_call_watch import WatchLimits
from agent_rocko.model_provider import ModelProviderError, OpenAICompatibleModelAdapter, send_shape
from .test_model_call_watch import DONE, THOUGHT, WHOLE, WORD
from .test_model_provider import RunningServer, _request, _route, _tool_definition

NO_USAGE = b'data: {"model":"m","choices":[{"delta":{"content":"hi"},"finish_reason":"stop"}]}\n\n'
EMPTY_STOP = b'data: {"model":"m","choices":[{"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":1,' \
             b'"completion_tokens":0,"total_tokens":1}}\n\n'


def _server(seen, *, delays=(), refusal=None, refusal_status=400, usage_only=False,
            stream_body=(THOUGHT, WORD, DONE), whole=False, whole_body=None):
    """Records (stream, stream_options) per call. `delays`: seconds before answering, per call in order."""
    delays = list(delays)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            return

        def do_POST(self):
            sent = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((sent["stream"], sent.get("stream_options")))
            time.sleep(delays.pop(0) if delays else 0.0)
            if refusal is not None and sent["stream"] and (not usage_only or "stream_options" in sent):
                status, body, kind = refusal_status, refusal, "application/json"
            elif sent["stream"] and not whole:
                status, body, kind = 200, b"".join(stream_body), "text/event-stream"
            else:  # Asked as a whole answer, or an engine that ignores "stream".
                status, body, kind = 200, whole_body(sent) if whole_body else WHOLE, "application/json; charset=utf-8"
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
    monkeypatch.setattr(model_request_context, "_STREAM_REFUSED_ROUTES", set(), raising=False)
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


@pytest.mark.parametrize("status,tools", [(400, False), (422, True)])
def test_explicit_stream_refusal_retries_whole_and_delivers_contiguous_events(monkeypatch, status, tools):
    monkeypatch.setattr("agent_rocko.model_call_watch.HOSTED_LIMITS", WatchLimits(0.2, 0.2, 20))
    seen, events = [], []
    request = replace(_request(), tools=(_tool_definition(),) if tools else ())
    payload = json.loads(WHOLE)
    choice = payload["choices"][0]
    if tools:
        choice["finish_reason"] = "tool_calls"
        choice["message"]["tool_calls"] = [{"id": "call-1", "type": "function", "function": {
            "name": "repository_file_hash", "arguments": '{"path":"README.md"}'}}]
    refusal = b'{"error":{"message":"streaming is not supported"}}'
    handler = _server(seen, refusal=refusal, refusal_status=status, delays=(0, 0.35),
                      whole_body=lambda _: json.dumps(payload).encode())
    with RunningServer(handler) as server:
        adapter = OpenAICompatibleModelAdapter(_hosted(server), timeout_seconds=2, max_rate_limit_retries=0)
        result = adapter.execute(request, on_stream_event=events.append)
        wire, body = send_shape(adapter, request)
        second = adapter.execute(request)

    assert request.stream and not wire.stream and json.loads(body)["stream"] is False
    assert "stream_options" not in json.loads(body) and second.request_bytes == len(body)
    assert seen == [(True, None), (False, None), (False, None)]
    kinds = ["content.delta", "tool.delta", "response.progress"] if tools else ["content.delta", "response.progress"]
    assert [event.event_type for event in events] == kinds
    assert [event.sequence for event in events] == list(range(1, len(kinds) + 1))
    assert [event.delta for event in events] == ["hi"] + [""] * (len(kinds) - 1)
    assert all(event.observed_model == "m" for event in events)
    assert events[-1].finish_reason == result.finish_reason == choice["finish_reason"]
    assert result.usage.total_tokens == 2 and result.stream_event_count == len(kinds)
    assert [call.call_id for call in result.tool_calls] == (["call-1"] if tools else [])


@pytest.mark.parametrize("words", ["This model does not support stream", "This model does not support streaming",
                                  "This model doesn't support streaming", "streaming is unavailable",
                                  "streaming is not enabled", "streaming isn't supported"])
def test_plain_stream_refusal_wording_retries_the_explicit_call(words):
    seen = []
    refusal = json.dumps({"error": words}).encode()
    with RunningServer(_server(seen, refusal=refusal, refusal_status=422)) as server:
        adapter = OpenAICompatibleModelAdapter(_hosted(server), max_rate_limit_retries=0)
        assert adapter.execute(_request()).content == "hi"
    assert seen == [(True, None), (False, None)]


@pytest.mark.parametrize("body", [b'{"error":"this model does not support upstream"}',
                                  b'{"error":"unsupported upstream request","stream":true}'])
def test_an_upstream_error_does_not_turn_streaming_off(body):
    seen = []
    with RunningServer(_server(seen, refusal=body)) as server:
        adapter = OpenAICompatibleModelAdapter(_hosted(server), api_key="k")
        for _ in range(2):
            with pytest.raises(ModelProviderError):
                adapter.execute(_request())
    assert seen == [(True, None), (True, None)]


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


@pytest.mark.parametrize("cause", ["no_usage", "stream_options", "include_usage", "whole"])
def test_no_promotion_still_streams_the_next_chat(cause):
    seen, events = [], []
    refusal = None
    if cause in ("stream_options", "include_usage"):
        refusal = json.dumps({"error": f"Unrecognized request argument: {cause}"}).encode()
    handler = _server(seen, refusal=refusal, usage_only=True, stream_body=(NO_USAGE, DONE), whole=cause == "whole")
    with RunningServer(handler) as server:
        adapter = OpenAICompatibleModelAdapter(_hosted(server), max_rate_limit_retries=0)
        assert adapter.execute(_ask()).content == "hi"
        chat = adapter.execute(_request(), on_stream_event=events.append)
        assert adapter.execute(_ask()).content == "hi"

    expected = [(True, {"include_usage": True})]
    if refusal:
        expected.append((False, None))
    assert seen == expected + [(True, None), (False, None)]
    assert chat.content == "hi"
    if cause == "whole":
        assert chat.usage is not None and events == []
    else:
        assert chat.usage is None and [(e.event_type, e.delta) for e in events] == [("content.delta", "hi")]


def test_an_explicit_stream_sent_with_usage_options_cannot_prove_plain_stream_refusal():
    seen = []
    with RunningServer(_server(seen, refusal=b'{"error":"streaming is not supported"}')) as server:
        adapter = OpenAICompatibleModelAdapter(_route(server, provider_id="agent-rocko-local"), max_rate_limit_retries=0)
        with pytest.raises(ModelProviderError) as failed:
            adapter.execute(_request())
        assert failed.value.status_code == 400 and send_shape(adapter, _request())[0].stream
    assert seen == [(True, {"include_usage": True})]


def test_a_streamed_stop_with_no_content_fails_as_a_whole_answer_does():
    with RunningServer(_server([], stream_body=(EMPTY_STOP, DONE))) as server:
        with pytest.raises(ModelProviderError) as failed:
            OpenAICompatibleModelAdapter(_hosted(server), api_key="k").execute(_ask())
    assert failed.value.code == "invalid_response"
