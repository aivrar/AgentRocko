from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agent_rocko.model_provider import (
    ModelExecutionCancelled,
    ModelMessage,
    ModelProviderError,
    ModelRequest,
    ModelRoute,
    OpenAICompatibleModelAdapter,
)
from agent_rocko.model_tool_contracts import ModelToolCall, ModelToolDefinition


@pytest.fixture(autouse=True)
def _calls_sent_as_asked(monkeypatch):
    """Source306: these tests pin the wire of a call sent as asked, as on a route that doesn't stream. Calls sent
    streaming on the wire are tested in test_hosted_calls_stream.py."""
    monkeypatch.setattr("agent_rocko.model_request_context.streams", lambda route: False)


class RunningServer:
    def __init__(self, handler):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self.server

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


def _request(*, stream=True, require_json_object=False):
    return ModelRequest(
        request_id="request-1",
        messages=(
            ModelMessage("system", "Be exact."),
            ModelMessage("user", "Say hello."),
        ),
        stream=stream,
        require_json_object=require_json_object,
    )

def test_provider_dns_failure_is_classified_without_exposing_socket_details(monkeypatch):
    def fail_resolution(*_args, **_kwargs):
        raise socket.gaierror(-3, "private connection detail")
    monkeypatch.setattr(socket, "getaddrinfo", fail_resolution)
    route = ModelRoute("remote.test", "https://provider.invalid/v1", "test-model", privacy="remote_allowed")
    with pytest.raises(ModelProviderError) as failed:
        OpenAICompatibleModelAdapter(route).execute(_request())
    assert failed.value.code == "name_resolution_failed"
    assert "private connection detail" not in str(failed.value)
    assert "could not be resolved" in str(failed.value)


def _route(server, **changes):
    values = {
        "provider_id": "local.openai-compatible",
        "endpoint": f"http://127.0.0.1:{server.server_address[1]}/v1",
        "model": "qualified-model",
        "privacy": "local_only",
    }
    values.update(changes)
    return ModelRoute(**values)


def _tool_definition():
    return ModelToolDefinition(
        "repository_file_hash",
        "Hash one bounded repository file.",
        {
            "type": "object",
            "additionalProperties": False,
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    )


def test_real_http_stream_is_normalized_with_route_usage_ttft_and_events():
    observed = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            return

        def do_POST(self):
            size = int(self.headers["Content-Length"])
            observed["path"] = self.path
            observed["authorization"] = self.headers.get("Authorization")
            observed["request_id"] = self.headers.get("X-Request-ID")
            observed["body"] = json.loads(self.rfile.read(size))
            chunks = (
                b'data: {"model":"observed-model","choices":[{"delta":{"content":"hel"},"finish_reason":null}]}\n\n',
                b'data: {"model":"observed-model","choices":[{"delta":{"content":"lo"},"finish_reason":"stop"}],"usage":{"prompt_tokens":4,"completion_tokens":1,"total_tokens":5}}\n\n',
                b"data: [DONE]\n\n",
            )
            body = b"".join(chunks)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with RunningServer(Handler) as server:
        stream_events = []
        result = OpenAICompatibleModelAdapter(
            _route(server), api_key="secret-provider-key"
        ).execute(_request(), on_stream_event=stream_events.append)

    assert observed == {
        "path": "/v1/chat/completions",
        "authorization": "Bearer secret-provider-key",
        "request_id": "request-1",
        "body": {
            "model": "qualified-model",
            "messages": [
                {"role": "system", "content": "Be exact."},
                {"role": "user", "content": "Say hello."},
            ],
            "max_tokens": 2048,
            "temperature": 0.2,
            "stream": True,
        },
    }
    assert result.content == "hello"
    assert result.requested_model == "qualified-model"
    assert result.observed_model == "observed-model"
    assert result.endpoint_origin.startswith("http://127.0.0.1:")
    assert result.usage.as_dict() == {
        "prompt_tokens": 4,
        "completion_tokens": 1,
        "total_tokens": 5,
    }
    assert result.finish_reason == "stop"
    assert result.time_to_first_token_ms is not None
    assert result.stream_event_count == 2
    assert result.process_cpu_ms is not None
    assert result.process_cpu_ms >= 0
    assert result.request_bytes > 0
    assert result.response_bytes > 0
    if result.process_peak_rss_bytes is not None:
        assert result.process_peak_rss_bytes > 0
    assert [event.delta for event in stream_events] == ["hel", "lo"]
    assert "secret-provider-key" not in json.dumps(result.as_dict())


@pytest.mark.parametrize("tool_fields", [{}, {"tool_calls": None}, {"tool_calls": []}])
@pytest.mark.parametrize("with_tools", [False, True])
def test_nonstream_json_object_and_duplicate_keys_are_strict(tool_fields, with_tools):
    responses = [
        {
            "model": "reviewer-model",
            "choices": [
                {
                    "message": {
                        **tool_fields,
                        "content": '{"verdict":"approved","summary":"clean"}'
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10},
        },
        b'{"model":"x","model":"y","choices":[]}',
    ]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            return

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            value = responses.pop(0)
            body = value if isinstance(value, bytes) else json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with RunningServer(Handler) as server:
        adapter = OpenAICompatibleModelAdapter(_route(server))
        request = ModelRequest(
            "review-1", (ModelMessage("user", "Review the supplied evidence."),),
            stream=False, require_json_object=True,
            tools=(_tool_definition(),) if with_tools else (),
        )
        result = adapter.execute(request)
        assert json.loads(result.content)["verdict"] == "approved"
        assert result.tool_calls == ()
        with pytest.raises(ModelProviderError, match="invalid JSON"):
            adapter.execute(_request(stream=False))


def _refusing_server(first_status, first_body, seen):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            return

        def do_POST(self):
            sent = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(sent)
            if len(seen) == 1:
                status, body = first_status, json.dumps({"error": {"message": first_body}}).encode()
            else:
                status, body = 200, json.dumps({"model": "m", "choices": [{"message": {"content": '{"ok":true}'},
                    "finish_reason": "stop"}], "usage": {"prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10}}).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    return Handler


def test_a_refusal_of_json_mode_with_tools_is_learned_and_the_call_sent_once_without_it():
    seen = []
    with RunningServer(_refusing_server(400, "json mode cannot be combined with tool/function calling", seen)) as server:
        adapter = OpenAICompatibleModelAdapter(_route(server, provider_id="refusing.json-with-tools"))
        request = ModelRequest("json-tools-1", (ModelMessage("user", "Answer in JSON."),), stream=False,
                               require_json_object=True, tools=(_tool_definition(),))
        assert json.loads(adapter.execute(request).content) == {"ok": True}
        assert [("response_format" in sent) for sent in seen] == [True, False]
        assert all(sent["tools"] for sent in seen)
        adapter.execute(request)  # Learned: later calls on this route leave JSON mode out from the start.
        assert "response_format" not in seen[-1] and len(seen) == 3


def test_a_different_400_is_not_sent_again():
    seen = []
    with RunningServer(_refusing_server(400, "max_tokens is too large", seen)) as server:
        adapter = OpenAICompatibleModelAdapter(_route(server, provider_id="refusing.other-400"))
        request = ModelRequest("other-400", (ModelMessage("user", "Answer in JSON."),), stream=False,
                               require_json_object=True, tools=(_tool_definition(),))
        with pytest.raises(ModelProviderError) as failed:
            adapter.execute(request)
        assert failed.value.status_code == 400 and len(seen) == 1


def test_a_context_length_refusal_teaches_the_window_and_the_next_request_fits_it():
    # B2 (Source154): DeepSeek's own words. The window is learned, the same route is worth one more call, and a
    # request that can't fit the learned window is refused before it is sent.
    from agent_rocko.model_context_budget import context_limit
    from agent_rocko.model_failure_steps import next_step
    seen = []
    words = ("This model's maximum context length is 4096 tokens. However, you requested 9000 tokens (6952 in the "
             "messages, 2048 in the completion). Please reduce the length of the messages or completion.")
    with RunningServer(_refusing_server(400, words, seen)) as server:
        adapter = OpenAICompatibleModelAdapter(_route(server, provider_id="refusing.context"), context_tokens=32768)
        with pytest.raises(ModelProviderError) as failed:
            adapter.execute(_request(stream=False))
        assert (failed.value.code, failed.value.status_code, len(seen)) == ("context_budget_exhausted", 400, 1)
        assert "it allows 4096 tokens" in str(failed.value)
        assert context_limit(adapter) == 4096 and next_step(failed.value.code, failed.value.status_code) == "retry"
        big = ModelRequest("too-big", (ModelMessage("user", "x" * 6000),), stream=False)
        with pytest.raises(ModelProviderError) as refused:
            adapter.execute(big)
        assert refused.value.code == "context_budget_exhausted" and refused.value.status_code is None
        assert len(seen) == 1  # Not sent: it can't fit the learned window.
        assert adapter.execute(_request(stream=False)).content == '{"ok":true}' and len(seen) == 2
        other = OpenAICompatibleModelAdapter(_route(server, provider_id="refusing.context", model="other-model"))
        assert context_limit(other) == 32768  # Another model on the same endpoint keeps its own window.


def test_the_window_is_taken_from_a_two_number_refusal_not_the_request_size():
    from agent_rocko.model_context_budget import context_limit
    seen = []
    words = ("This model's maximum context length is 16000 tokens. However, your messages resulted in 131072 tokens. "
             "Please reduce the length of the messages.")
    with RunningServer(_refusing_server(400, words, seen)) as server:
        adapter = OpenAICompatibleModelAdapter(_route(server, provider_id="refusing.context-two"), context_tokens=32768)
        with pytest.raises(ModelProviderError) as failed:
            adapter.execute(_request(stream=False))
    assert failed.value.status_code == 400 and context_limit(adapter) == 16000


@pytest.mark.parametrize("words", ["maximum context length is 128,000 tokens",
                                  "maximum number of tokens allowed (128_000)"])
def test_context_refusal_learns_the_whole_separated_number(words):
    from agent_rocko.model_context_budget import context_ceiling
    from agent_rocko.model_failure_steps import next_step
    seen = []
    with RunningServer(_refusing_server(400, words, seen)) as server:
        adapter = OpenAICompatibleModelAdapter(_route(server, provider_id="refusing.grouped"), context_tokens=160000)
        with pytest.raises(ModelProviderError) as failed:
            adapter.execute(_request(stream=False))
    assert context_ceiling(adapter) == 128000 and len(seen) == 1
    assert (failed.value.code, failed.value.status_code) == ("context_budget_exhausted", 400)
    assert next_step(failed.value.code, failed.value.status_code) == "retry"


def test_context_refusal_with_unusable_number_learns_only_a_prompt_bound():
    from agent_rocko.model_context_budget import context_ceiling
    from agent_rocko.model_failure_steps import next_step
    from agent_rocko.model_request_context import estimate_http_context_tokens, HTTP_CONTEXT_OVERHEAD_TOKENS
    from agent_rocko.model_provider import send_shape
    seen = []
    request = ModelRequest("rejected", (ModelMessage("user", "x" * 12000),), stream=False)
    with RunningServer(_refusing_server(400, "maximum context length is 128 tokens", seen)) as server:
        adapter = OpenAICompatibleModelAdapter(_route(server, provider_id="refusing.invalid-number"))
        _, body = send_shape(adapter, request)
        with pytest.raises(ModelProviderError) as failed:
            adapter.execute(request)
    assert context_ceiling(adapter) == estimate_http_context_tokens(body, 0) - HTTP_CONTEXT_OVERHEAD_TOKENS
    assert len(seen) == 1 and (failed.value.code, failed.value.status_code) == ("context_budget_exhausted", None)
    assert next_step(failed.value.code, failed.value.status_code) == "fallback"


@pytest.mark.parametrize("named", ["128,000", "130,000"])
def test_valid_named_refusal_keeps_known_window_instead_of_learning_a_prompt_bound(named):
    from agent_rocko.model_context_budget import context_ceiling
    from agent_rocko.model_failure_steps import next_step
    from agent_rocko.model_request_context import learn_window
    seen = []
    request = ModelRequest("count-differs", (ModelMessage("user", "x" * 120000),) * 3,
                           max_output_tokens=512, stream=False)
    with RunningServer(_refusing_server(400, f"maximum context length is {named} tokens", seen)) as server:
        adapter = OpenAICompatibleModelAdapter(_route(server, provider_id="refusing.already-known"), context_tokens=160000)
        assert learn_window(adapter.route, request, 128000)
        with pytest.raises(ModelProviderError) as failed:
            adapter.execute(request)
    assert context_ceiling(adapter) == 128000 and len(seen) == 1
    assert "the named window did not lower" in str(failed.value)
    assert failed.value.status_code is None and next_step(failed.value.code, failed.value.status_code) == "fallback"


def test_context_refusal_uses_smallest_usable_named_window():
    from agent_rocko.model_context_budget import context_ceiling
    seen = []
    words = ("The requested maximum context length is 130,000 tokens, but this model's maximum context length is "
             "128,000 tokens (maximum number of tokens allowed (1024)).")
    with RunningServer(_refusing_server(400, words, seen)) as server:
        adapter = OpenAICompatibleModelAdapter(_route(server, provider_id="refusing.smallest"), context_tokens=160000)
        with pytest.raises(ModelProviderError) as failed:
            adapter.execute(_request(stream=False))
    assert context_ceiling(adapter) == 128000 and failed.value.status_code == 400 and len(seen) == 1


@pytest.mark.parametrize("words", [
    "Invalid max_tokens value, the valid range of max_tokens is [1, 8192]",
    "max_tokens: 9000 must be less than or equal to 8192",
    "Rate limit reached: tokens per minute limit 8192, used 9000",
    "This model's maximum context length is 1024 tokens.",  # Below this request's own 2048-token answer: a misread.
])
def test_other_token_numbers_never_teach_a_window(words):
    # Auditor 190552: an output-limit or rate refusal must not squeeze every later request on the route.
    from agent_rocko.model_context_budget import context_limit
    seen = []
    with RunningServer(_refusing_server(400, words, seen)) as server:
        adapter = OpenAICompatibleModelAdapter(_route(server, provider_id="refusing.not-a-window"), context_tokens=32768)
        with pytest.raises(ModelProviderError) as failed:
            adapter.execute(_request(stream=False))
    assert context_limit(adapter) == 32768
    if "context length" not in words:
        assert (failed.value.code, failed.value.status_code) == ("upstream_status", 400)


@pytest.mark.parametrize("words", ["This model's maximum context length is 65536 tokens.", "prompt is too long"])
def test_a_context_refusal_without_a_smaller_window_moves_to_the_next_route(words):
    from agent_rocko.model_failure_steps import next_step
    seen = []
    with RunningServer(_refusing_server(400, words, seen)) as server:
        adapter = OpenAICompatibleModelAdapter(_route(server, provider_id="refusing.context-same"), context_tokens=32768)
        with pytest.raises(ModelProviderError) as failed:
            adapter.execute(_request(stream=False))
    assert (failed.value.code, failed.value.status_code, len(seen)) == ("context_budget_exhausted", None, 1)
    assert next_step(failed.value.code, failed.value.status_code) == "fallback"  # No unchanged repeat.


def test_a_tokens_per_minute_refusal_teaches_the_routes_ceiling():
    from agent_rocko.model_route_cooling import ceiling
    seen = []
    words = "Request too large for model `m` on tokens per minute (TPM): Limit 8000, Requested 14520"
    with RunningServer(_refusing_server(413, words, seen)) as server:
        adapter = OpenAICompatibleModelAdapter(_route(server, provider_id="refusing.tpm"))
        with pytest.raises(ModelProviderError) as failed:
            adapter.execute(_request(stream=False))
        assert failed.value.status_code == 413 and len(seen) == 1
    # Source332a review F5 (a): applied by the route's whole key; a look with no model gets none.
    assert ceiling("refusing.tpm", "qualified-model") == 8000 and ceiling("refusing.tpm") is None


def test_tool_calls_truncation_and_upstream_bodies_fail_closed():
    bodies = [
        {
            "choices": [
                {
                    "message": {"content": None, "tool_calls": [{"id": "danger"}]},
                    "finish_reason": "tool_calls",
                }
            ]
        },
        b'data: {"choices":[{"delta":{"content":"partial"},"finish_reason":null}]}\n\n',
    ]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            return

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            value = bodies.pop(0)
            body = value if isinstance(value, bytes) else json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with RunningServer(Handler) as server:
        adapter = OpenAICompatibleModelAdapter(_route(server))
        with pytest.raises(ModelProviderError) as tool_error:
            adapter.execute(_request(stream=False))
        assert tool_error.value.code == "unsupported_tool_calls"
        with pytest.raises(ModelProviderError) as truncated:
            adapter.execute(_request(stream=True))
        assert truncated.value.code == "truncated_response"


@pytest.mark.parametrize("metadata", [{}, {"index": 0}, {"provider_specific_fields": {"trace": "opaque"}}])
def test_nonstream_tool_call_is_schema_bound_and_normalized(metadata):
    observed = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            return

        def do_POST(self):
            size = int(self.headers["Content-Length"])
            observed["body"] = json.loads(self.rfile.read(size))
            body = json.dumps(
                {
                    "model": "tool-model",
                    "choices": [
                        {
                            "message": {
                                "content": None,
                                "tool_calls": [
                                    {
                                        **metadata,
                                        "id": "call-hash-1",
                                        "type": "function",
                                        "function": {
                                            "name": "repository_file_hash",
                                            "arguments": '{"path":"README.md"}',
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with RunningServer(Handler) as server:
        request = ModelRequest(
            "request-tool-1",
            (ModelMessage("user", "Hash README.md."),),
            stream=False,
            tools=(_tool_definition(),),
        )
        result = OpenAICompatibleModelAdapter(_route(server)).execute(request)

    assert observed["body"]["tools"] == [_tool_definition().as_provider_dict()]
    assert result.content == ""
    assert result.finish_reason == "tool_calls"
    assert result.tool_calls == (
        ModelToolCall(
            "call-hash-1",
            "repository_file_hash",
            {"path": "README.md"},
        ),
    )


def test_streamed_tool_call_fragments_are_bounded_and_reconstructed():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            return

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            chunks = (
                b'data: {"model":"tool-model","choices":[{"delta":{"tool_calls":[{"index":0,"id":"call-stream-1","type":"function","function":{"name":"repository_file_hash","arguments":"{\\"path\\":"}}]},"finish_reason":null}]}\n\n',
                b'data: {"model":"tool-model","choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"\\"README.md\\"}"}}]},"finish_reason":"tool_calls"}]}\n\n',
                b"data: [DONE]\n\n",
            )
            body = b"".join(chunks)
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with RunningServer(Handler) as server:
        request = ModelRequest(
            "request-tool-stream-1",
            (ModelMessage("user", "Hash README.md."),),
            stream=True,
            tools=(_tool_definition(),),
        )
        events = []
        result = OpenAICompatibleModelAdapter(_route(server)).execute(
            request,
            on_stream_event=events.append,
        )

    assert result.tool_calls[0].arguments == {"path": "README.md"}
    assert result.time_to_first_token_ms is not None
    assert [event.event_type for event in events] == ["tool.delta", "tool.delta"]


def test_tool_transcript_shape_and_unauthorized_provider_name_fail_closed():
    definition = _tool_definition()
    call = ModelToolCall(
        "call-hash-1",
        "repository_file_hash",
        {"path": "README.md"},
    )
    request = ModelRequest(
        "request-tool-transcript",
        (
            ModelMessage("user", "Hash README.md."),
            ModelMessage("assistant", "", (call,)),
            ModelMessage("tool", '{"sha256":"abc"}', tool_call_id=call.call_id),
        ),
        stream=False,
        tools=(definition,),
    )
    assert request.messages[1].as_dict()["tool_calls"] == [call.as_provider_dict()]
    with pytest.raises(ValueError, match="require model tool definitions"):
        ModelRequest(
            "request-tool-missing-catalog",
            (ModelMessage("assistant", "", (call,)),),
        )


def test_cancellation_is_observed_between_stream_events():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            return

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            body = (
                b'data: {"choices":[{"delta":{"content":"one"},"finish_reason":null}]}\n\n'
                b'data: {"choices":[{"delta":{"content":"two"},"finish_reason":"stop"}]}\n\n'
                b"data: [DONE]\n\n"
            )
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    cancellation = threading.Event()
    with RunningServer(Handler) as server:
        adapter = OpenAICompatibleModelAdapter(_route(server))

        def observe(_event):
            cancellation.set()

        with pytest.raises(ModelExecutionCancelled):
            adapter.execute(
                _request(), cancellation=cancellation, on_stream_event=observe
            )


def test_endpoint_privacy_and_plaintext_remote_routes_are_rejected():
    with pytest.raises(ValueError, match="loopback"):
        ModelRoute("remote", "https://example.com/v1", "model", "local_only")
    with pytest.raises(ValueError, match="HTTPS"):
        ModelRoute("remote", "http://example.com/v1", "model", "remote_allowed")
    with pytest.raises(ValueError, match="credentials"):
        ModelRoute("remote", "https://user:pass@example.com/v1", "model", "remote_allowed")
    route = ModelRoute("remote", "https://example.com/v1/", "model", "remote_allowed")
    assert route.endpoint == "https://example.com/v1"


def test_local_only_route_revalidates_resolved_addresses_before_connect(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("203.0.113.10", 18001))
        ],
    )
    adapter = OpenAICompatibleModelAdapter(
        ModelRoute(
            "local.test",
            "http://localhost:18001/v1",
            "model",
            "local_only",
        )
    )

    with pytest.raises(ModelProviderError) as error:
        adapter.execute(_request(stream=False))
    assert error.value.code == "privacy_violation"


@pytest.mark.parametrize("provider,privacy,stream,wants_usage", [
    ("agent-rocko-local", "local_only", True, True),
    ("agent-rocko-local", "local_only", False, False),
    ("agent-rocko-local", "remote_allowed", True, False),
    ("lmstudio", "local_only", True, False),
    ("local.openai-compatible", "local_only", True, False),
    ("hosted", "remote_allowed", True, False),
])
def test_local_stream_requests_terminal_usage_without_changing_other_routes(
    provider, privacy, stream, wants_usage,
):
    observed = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            return

        def do_POST(self):
            observed.update(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            if stream:
                chunks = [b'data: {"choices":[{"delta":{"content":"hello"},"finish_reason":"stop"}]}\n\n']
                if observed.get("stream_options", {}).get("include_usage"):
                    chunks.append(b'data: {"choices":[],"usage":{"prompt_tokens":11,"completion_tokens":2,"total_tokens":13}}\n\n')
                chunks.append(b'data: [DONE]\n\n')
                body = b''.join(chunks)
            else:
                body = b'{"choices":[{"message":{"role":"assistant","content":"hello"},"finish_reason":"stop"}]}'
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with RunningServer(Handler) as server:
        result = OpenAICompatibleModelAdapter(
            _route(server, provider_id=provider, privacy=privacy)
        ).execute(_request(stream=stream))
    expected = {"model": "qualified-model", "messages": [
        {"role": "system", "content": "Be exact."},
        {"role": "user", "content": "Say hello."}],
        "max_tokens": 2048, "temperature": 0.2, "stream": stream}
    if wants_usage:
        expected["stream_options"] = {"include_usage": True}
        assert result.usage.as_dict() == {"prompt_tokens": 11, "completion_tokens": 2, "total_tokens": 13}
        assert result.stream_event_count == 1
    else:
        assert result.usage is None
    assert observed == expected
    assert result.content == "hello"
