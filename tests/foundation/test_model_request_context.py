"""Wire compatibility and pre-network bounds for the shared HTTP estimator."""

import hashlib
import json
from dataclasses import replace

import pytest

import agent_rocko.model_provider as provider_module
from agent_rocko.model_http_control import HTTPExecutionControl
from agent_rocko.model_provider import (
    ModelMessage,
    ModelProviderError,
    ModelRequest,
    ModelRoute,
    OpenAICompatibleModelAdapter,
)
from agent_rocko.model_request_context import (
    HTTP_CONTEXT_OVERHEAD_TOKENS,
    encode_http_model_request,
    estimate_http_context_tokens,
)
from agent_rocko.model_tool_contracts import ModelToolCall, ModelToolDefinition


def _route(*, local=False):
    return ModelRoute(
        "fixture.http", "http://127.0.0.1/v1" if local else "https://provider.invalid/v1",
        "fixture/\u96ea", privacy="local_only" if local else "remote_allowed",
    )


def _request(*, stream=True, json_object=True, tools=True):
    messages = (
        ModelMessage("system", 'Keep "quotes" and\nnewlines.'),
        ModelMessage("user", "caf\u00e9 \u96ea"),
    )
    definitions = ()
    if tools:
        definitions = (ModelToolDefinition("lookup", "Read caf\u00e9 evidence.", {
            "type": "object", "properties": {"query": {"type": "string"}},
            "required": ["query"], "additionalProperties": False,
        }),)
        call = ModelToolCall("lookup-1", "lookup", {"query": "caf\u00e9 \u96ea"})
        messages += (
            ModelMessage("assistant", "", tool_calls=(call,)),
            ModelMessage("tool", '{"answer":"s\u00ed"}', tool_call_id="lookup-1"),
        )
    return ModelRequest(
        "serializer-fixture", messages, max_output_tokens=37, temperature=0,
        stream=stream, require_json_object=json_object, tools=definitions,
    )


# Captured from the original adapter's connection.request body before extraction.
# These fixed byte counts/digests also detect payload field-order changes.
@pytest.mark.parametrize("stream,json_object,tools,digest,size", [
    (False, False, False, "1203fb33ae19a64a67ccafcdf6fe121586dfe9876cd235e4e9fe4ccd5b31745e", 184),
    (False, False, True, "ccc442f29773e919bfd9f030eff0ac276696f2dd97c5c8dec13f5302a7cf4de9", 631),
    (False, True, False, "b1e96735e90b8afdad18567a2c16c356fc8b13d9fc98182a8de78bed6030d3b9", 225),
    (False, True, True, "12d7601ef9c36726676115bfa7025c80b9bc8deee8fc69aff003975c004e65a9", 672),
    (True, False, False, "5dbd83f07dd23ec991d75a138a041aa13abf9bf86be89424ffd58bc077618cd9", 183),
    (True, False, True, "d64e84c0ec6cab224814ace37e4ab49afe909222aefc3e6ab6fa75f0819a8bfe", 630),
    (True, True, False, "20e8e561125320f6450eca04e35f30bd488485814c64413a9ce6d89387c0dac5", 224),
    (True, True, True, "084c6b5359a4e3e897549ef9dd0c6a9c485d31667908e6983ac733ff4f88b6e3", 671),
])
def test_exact_original_http_bytes_for_unicode_tools_json_and_stream(
    stream, json_object, tools, digest, size,
):
    encoded = encode_http_model_request(
        _route(), _request(stream=stream, json_object=json_object, tools=tools),
    )
    assert len(encoded) == size
    assert hashlib.sha256(encoded).hexdigest() == digest
    assert "caf\u00e9 \u96ea".encode() in encoded
    assert b"\\u96ea" not in encoded


def test_local_sampling_is_part_of_request_identity_and_exact_http_body():
    request = replace(_request(stream=False, json_object=False, tools=False),
                      top_p=0.9, top_k=40, min_p=0.05)
    route = ModelRoute("agent-rocko-local", "http://127.0.0.1:19101/v1",
                       "fixture/local", privacy="local_only")

    assert {key: request.as_dict()[key] for key in ("top_p", "top_k", "min_p")} == {
        "top_p": 0.9, "top_k": 40, "min_p": 0.05,
    }
    encoded = json.loads(encode_http_model_request(route, request))
    assert {key: encoded[key] for key in ("top_p", "top_k", "min_p")} == {
        "top_p": 0.9, "top_k": 40, "min_p": 0.05,
    }
    with pytest.raises(ValueError, match="Rocko-owned local route"):
        encode_http_model_request(_route(), request)


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("provider", ["agent-rocko-local", "lmstudio"])
def test_local_json_answers_request_an_explicit_object_grammar(provider, stream):
    route = ModelRoute(provider, "http://127.0.0.1:19101/v1", "local", privacy="local_only")
    request = _request(stream=stream, tools=False)
    payload = json.loads(encode_http_model_request(route, request))
    assert payload["response_format"] == {"type": "json_schema", "json_schema": {
        "name": "agent_rocko_object", "schema": {
            "type": "object", "properties": {}, "additionalProperties": True,
        },
    }}
    assert payload["messages"] == [message.as_dict() for message in request.messages]
    assert request.require_json_object  # The generation hint never relaxes validation.
    ordinary = json.loads(encode_http_model_request(route, replace(request, require_json_object=False)))
    assert "response_format" not in ordinary


def test_local_tool_calling_avoids_competing_response_grammar():
    request = _request(tools=True)
    local = ModelRoute("agent-rocko-local", "http://127.0.0.1:19101/v1", "local", privacy="local_only")
    payload = json.loads(encode_http_model_request(local, request))
    assert "response_format" not in payload
    assert payload["tools"] == [tool.as_provider_dict() for tool in request.tools]
    lmstudio = json.loads(encode_http_model_request(replace(local, provider_id="lmstudio"), request))
    assert "response_format" not in lmstudio
    assert lmstudio["tools"] == payload["tools"]
    generic = json.loads(encode_http_model_request(replace(local, provider_id="generic"), request))
    assert generic["response_format"] == {"type": "json_object"}
    assert request.require_json_object


@pytest.mark.parametrize("parameters", [
    {"top_p": 0}, {"top_p": float("nan")}, {"top_k": -1},
    {"top_k": True}, {"min_p": -0.01}, {"min_p": 1.01},
])
def test_local_sampling_rejects_invalid_values(parameters):
    with pytest.raises(ValueError):
        replace(_request(stream=False, json_object=False, tools=False), **parameters)


@pytest.mark.parametrize("size,expected", [(0, 549), (1, 550), (2, 550), (3, 550), (4, 551)])
def test_estimate_preserves_byte_rounding_answer_and_overhead(size, expected):
    assert HTTP_CONTEXT_OVERHEAD_TOKENS == 512
    assert estimate_http_context_tokens(b"x" * size, 37) == expected


def test_context_boundary_rejects_one_token_over_and_sends_exact_body_at_limit(monkeypatch):
    request = _request()
    encoded = encode_http_model_request(_route(), request)
    assert len(encoded) == 671
    assert estimate_http_context_tokens(encoded, request.max_output_tokens) == 773
    calls = []

    class ReachedTransport(Exception):
        pass

    class Connection:
        def request(self, method, path, body, headers):
            calls.append((method, path, body, headers["Content-Length"]))
            raise ReachedTransport()

        def close(self):
            calls.append("closed")

    def connection(*_args, **_kwargs):
        calls.append("connection")
        return Connection()

    monkeypatch.setattr(HTTPExecutionControl, "connection", connection)
    with pytest.raises(ModelProviderError) as failed:
        OpenAICompatibleModelAdapter(_route(), context_tokens=772).execute(request)
    assert failed.value.code == "context_budget_exhausted"
    assert calls == []

    with pytest.raises(ReachedTransport):
        OpenAICompatibleModelAdapter(_route(), context_tokens=773).execute(request)
    assert calls == ["connection", ("POST", "/v1/chat/completions", encoded, "671"), "closed"]


def test_context_rejection_precedes_owned_transport_resolution(monkeypatch):
    def unexpected(*_args, **_kwargs):
        raise AssertionError("Context rejection must precede transport construction")

    class OwnedTransport:
        endpoint = unexpected

    monkeypatch.setattr(HTTPExecutionControl, "resolve", unexpected)
    monkeypatch.setattr(HTTPExecutionControl, "connection", unexpected)
    adapter = OpenAICompatibleModelAdapter(
        _route(local=True), context_tokens=772, local_transport=OwnedTransport(),
    )
    with pytest.raises(ModelProviderError) as failed:
        adapter.execute(_request())
    assert failed.value.code == "context_budget_exhausted"


def test_http_byte_limit_remains_before_context_guard_and_network(monkeypatch):
    def unexpected(*_args, **_kwargs):
        raise AssertionError("Oversized bytes must fail before transport construction")

    monkeypatch.setattr(provider_module, "MAX_MODEL_REQUEST_BYTES", 670)
    monkeypatch.setattr(HTTPExecutionControl, "connection", unexpected)
    with pytest.raises(ValueError, match="normalized model request exceeds its byte limit"):
        OpenAICompatibleModelAdapter(_route(), context_tokens=772).execute(_request())
