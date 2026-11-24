"""Malformed endpoint tool calls give actionable, content-free failure evidence."""
import io
import hashlib
import json
import time
from dataclasses import replace

import pytest

from agent_rocko.model_provider import (
    ModelMessage,
    ModelProviderError,
    ModelRequest,
    ModelResponseObservation,
    OpenAICompatibleModelAdapter,
    _provider_tool_calls,
)
from agent_rocko.model_tool_contracts import ModelToolDefinition
from agent_rocko.provider_failure_receipts import capture_provider_failure, restore_provider_failure


def request(stream):
    return ModelRequest(
        request_id="tool-failure-check", messages=(ModelMessage("user", "Read status."),),
        stream=stream, tools=(ModelToolDefinition("status", "Read status.", {
            "type": "object", "properties": {}, "required": [], "additionalProperties": False,
        }),),
    )


class Response(io.BytesIO):
    def getheader(self, _name):
        return None


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("finish", ["tool_calls", "length"])
@pytest.mark.parametrize("call_id,arguments,detail", [
    ("private invalid id", "{}", "call ID is invalid"),
    ("call-1", '{"private":"secret', "arguments contain invalid JSON"),
    ("call-1", '["private-secret"]', "arguments must be a JSON object"),
])
def test_invalid_tool_evidence_distinguishes_cause_and_output_cutoff(stream, finish, call_id, arguments, detail):
    call = {"id": call_id, "type": "function", "function": {"name": "status", "arguments": arguments}}
    usage = {"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500}
    if stream:
        body = b'data: ' + json.dumps({"choices": [{"delta": {"tool_calls": [dict(call, index=0)]},
                                                   "finish_reason": finish}], "usage": usage}).encode() + b'\n\ndata: [DONE]\n\n'
    else:
        body = json.dumps({"choices": [{"message": {"content": None, "tool_calls": [call]},
                                        "finish_reason": finish}], "usage": usage}).encode()
    with pytest.raises(ModelProviderError) as failed:
        response = Response(body)
        if stream:
            OpenAICompatibleModelAdapter._read_stream(response, request=request(True), cancellation=None,
                on_stream_event=None, started_monotonic_ns=time.monotonic_ns())
        else:
            OpenAICompatibleModelAdapter._read_response(response, request=request(False))
    assert failed.value.code == ("output_budget_exhausted" if finish == "length" else "invalid_response")
    assert detail in str(failed.value)
    assert "private" not in str(failed.value) and "secret" not in str(failed.value)
    observation = failed.value.response_observation
    assert observation.request_id == request(stream).request_id
    assert observation.usage.as_dict() == usage and observation.finish_reason == finish
    assert observation.response_sha256 == hashlib.sha256(body).hexdigest()
    assert observation.response_bytes == len(body) and observation.content_chars == 0
    assert "private" not in json.dumps(observation.as_dict()) and "secret" not in json.dumps(observation.as_dict())


def test_unexpected_validation_exception_never_becomes_provider_evidence(monkeypatch):
    def invalid(**_kwargs):
        raise ValueError("private-provider-secret")
    monkeypatch.setattr("agent_rocko.model_provider.ModelToolCall.from_provider_parts", invalid)
    with pytest.raises(ModelProviderError, match="tool fields failed validation") as failed:
        _provider_tool_calls([{"id": "call-1", "type": "function", "function": {
            "name": "status", "arguments": "{}"}}], request=request(False))
    assert "private-provider-secret" not in str(failed.value)


@pytest.mark.parametrize("name", [None, 1, True, ["private"], {"private": "secret"}])
def test_nontext_tool_names_are_structured_failures(name):
    body = json.dumps({"choices": [{"message": {"content": None, "tool_calls": [{
        "id": "call-1", "type": "function", "function": {"name": name, "arguments": "{}"},
    }]}, "finish_reason": "tool_calls"}]}).encode()
    with pytest.raises(ModelProviderError, match="name must be text") as failed:
        OpenAICompatibleModelAdapter._read_response(Response(body), request=request(False))
    assert failed.value.code == "invalid_response"
    assert "private" not in str(failed.value) and "secret" not in str(failed.value)


def test_invalid_diagnostic_usage_preserves_original_tool_failure():
    body = json.dumps({'choices': [{'message': {'content': None, 'tool_calls': [{
        'id': 'call-1', 'type': 'function', 'function': {'name': 'status', 'arguments': '{'},
    }]}, 'finish_reason': 'length'}], 'usage': {'prompt_tokens': True}}).encode()
    with pytest.raises(ModelProviderError) as failed:
        OpenAICompatibleModelAdapter._read_response(Response(body), request=request(False))
    assert failed.value.code == 'output_budget_exhausted'
    assert failed.value.response_observation is None


@pytest.mark.parametrize('complete', [False, True])
def test_stream_gaps_are_observed_only_after_done(complete):
    call = {'index': 1, 'id': 'call-1', 'type': 'function',
            'function': {'name': 'status', 'arguments': '{}'}}
    body = b'data: ' + json.dumps({'choices': [{'delta': {'tool_calls': [call]},
        'finish_reason': 'tool_calls'}]}).encode() + b'\n\n'
    if complete:
        body += b'data: [DONE]\n\n'
    with pytest.raises(ModelProviderError) as failed:
        OpenAICompatibleModelAdapter._read_stream(Response(body), request=request(True),
            cancellation=None, on_stream_event=None, started_monotonic_ns=time.monotonic_ns())
    assert failed.value.code == ('invalid_response' if complete else 'truncated_response')
    if complete:
        assert failed.value.response_observation.response_sha256 == hashlib.sha256(body).hexdigest()
    else:
        assert failed.value.response_observation is None


def test_rejected_stream_fragment_does_not_claim_a_complete_response():
    body = b'data: ' + json.dumps({'choices': [{'delta': {'tool_calls': [{'index': -1}]},
        'finish_reason': 'tool_calls'}]}).encode() + b'\n\ndata: [DONE]\n\n'
    response = Response(body)
    with pytest.raises(ModelProviderError) as failed:
        OpenAICompatibleModelAdapter._read_stream(response, request=request(True), cancellation=None,
            on_stream_event=None, started_monotonic_ns=time.monotonic_ns())
    assert failed.value.code == 'invalid_response' and failed.value.response_observation is None
    assert response.tell() < len(body)


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("content,finish,expected", [
    (None, "length", "output_budget_exhausted"),
    ("", "length", "output_budget_exhausted"),
    ('{"private":"secret', "length", "output_budget_exhausted"),
    ("", "stop", "invalid_json_output"),
    ('{"private":"secret', "stop", "invalid_json_output"),
    ('["private-secret"]', "length", "invalid_json_output"),
])
def test_structured_output_cutoff_has_a_typed_failure_without_leaking_content(stream, content, finish, expected):
    req = replace(request(stream), require_json_object=True)
    if stream:
        body = b'data: ' + json.dumps({"choices": [{"delta": {"content": content},
            "finish_reason": finish}], "usage": {"prompt_tokens": 10943,
            "completion_tokens": 4096, "total_tokens": 15039}}).encode() + b'\n\ndata: [DONE]\n\n'
    else:
        body = json.dumps({"choices": [{"message": {"content": content, "tool_calls": []},
            "finish_reason": finish}], "usage": {"prompt_tokens": 10943,
            "completion_tokens": 4096, "total_tokens": 15039}}).encode()
    with pytest.raises(ModelProviderError) as failed:
        if stream:
            OpenAICompatibleModelAdapter._read_stream(Response(body), request=req, cancellation=None,
                on_stream_event=None, started_monotonic_ns=time.monotonic_ns())
        else:
            OpenAICompatibleModelAdapter._read_response(Response(body), request=req)
    assert failed.value.code == expected
    assert "private" not in str(failed.value) and "secret" not in str(failed.value)
    observation = failed.value.response_observation
    assert observation.request_id == req.request_id and observation.finish_reason == finish
    assert observation.usage.as_dict() == {"prompt_tokens": 10943, "completion_tokens": 4096, "total_tokens": 15039}
    assert observation.response_sha256 == hashlib.sha256(body).hexdigest()
    assert observation.response_bytes == len(body) and observation.content_chars == len(content or '')
    assert ModelResponseObservation.from_dict(observation.as_dict()) == observation
    assert "private" not in json.dumps(observation.as_dict()) and "secret" not in json.dumps(observation.as_dict())
    assert restore_provider_failure(capture_provider_failure(failed.value)).code == expected


def test_stream_call_overflow_reports_limit_without_returning_partial_calls():
    from agent_rocko.model_tool_contracts import MAX_MODEL_TOOL_CALLS

    chunks = []
    for index in range(MAX_MODEL_TOOL_CALLS + 1):
        call = {"index": index, "id": f"call-{index}", "type": "function",
                "function": {"name": "status", "arguments": "{}"}}
        chunks.append(b"data: " + json.dumps({"choices": [{"delta": {"tool_calls": [call]},
            "finish_reason": None}]}).encode() + b"\n\n")
    body = b"".join(chunks) + b"data: [DONE]\n\n"
    response = Response(body)
    with pytest.raises(ModelProviderError) as failed:
        OpenAICompatibleModelAdapter._read_stream(response, request=request(True), cancellation=None,
            on_stream_event=None, started_monotonic_ns=time.monotonic_ns())
    assert failed.value.code == "response_too_large"
    assert f"{MAX_MODEL_TOOL_CALLS}-call limit" in str(failed.value)
    assert failed.value.response_observation is None and response.tell() < len(body)
