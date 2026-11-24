"""Grok's fixed wire shape must retain the exact host tool boundary."""

import hashlib
import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from jsonschema import Draft7Validator

from agent_rocko import native_cli_provider as native
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.model_tool_contracts import ModelToolDefinition

from .test_native_cli_provider import _captured


def _request():
    tool = ModelToolDefinition("repository_read", "Read one permitted file.", {
        "type": "object", "properties": {"path": {"type": "string"}},
        "required": ["path"], "additionalProperties": False,
    })
    return ModelRequest("grok-contract-test", (
        ModelMessage("user", "Read notes.txt, then answer."),
    ), tools=(tool,))


def _call():
    return {"call_id": "read-1", "name": "repository_read", "arguments": {"path": "notes.txt"}}


def _adapter(tmp_path, monkeypatch, raw, *, finish="stop"):
    observed = {}

    def run(command, **kwargs):
        observed["command"] = command
        prompt_path = Path(command[command.index("--prompt-file") + 1])
        observed["prompt_path"] = prompt_path
        observed["acp"] = json.loads(prompt_path.read_bytes())
        observed["stdin"] = kwargs["stdin_bytes"]
        return _captured(json.dumps({
            "content": raw, "stopReason": finish, "model": "grok-qualified",
        }).encode())

    monkeypatch.setattr(native, "_run_bounded_process", run)
    return native.GrokCliModelAdapter(
        executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path,
    ), observed


@pytest.mark.parametrize("value", [
    {"type": "assistant", "content": "The file is complete.", "calls": []},
    {"type": "tool_calls", "content": "", "calls": [_call()]},
])
def test_fixed_wire_round_trip_preserves_raw_evidence_and_exact_call(tmp_path, monkeypatch, value):
    raw = json.dumps(value)
    adapter, observed = _adapter(tmp_path, monkeypatch, raw)
    request = _request()
    result = adapter.execute(request)
    command = observed["command"]
    schema = json.loads(command[command.index("--json-schema") + 1])
    assert schema["required"] == ["type", "content", "calls"]
    assert schema["additionalProperties"] is False
    assert not {"anyOf", "oneOf", "allOf", "if", "then", "else"}.intersection(schema)
    Draft7Validator(schema).validate(value)
    assert not Draft7Validator(schema).is_valid({"type": "assistant"})
    prompt = observed["acp"]["content"][0]["text"]
    payload = json.loads(prompt)
    assert payload["response_contract"] == "assistant_or_tool_calls_fixed_fields_v1"
    assert payload["tools"] == [request.tools[0].as_dict()]
    assert payload["messages"] == [message.as_dict() for message in request.messages]
    assert result.request_bytes == len(prompt.encode())
    assert result.response_sha256 == hashlib.sha256(raw.encode()).hexdigest()
    assert observed["stdin"] == b""
    assert not observed["prompt_path"].exists()
    if value["type"] == "assistant":
        assert result.content == value["content"] and result.finish_reason == "stop"
        assert result.tool_calls == ()
    else:
        assert result.content == "" and result.finish_reason == "tool_calls"
        canonical = replace(native._ParsedCliResult(raw, "grok-qualified", "stop", None, 1),
                            content=json.dumps({"type": "tool_calls", "calls": value["calls"]}))
        _, _, expected_calls = native._normalized_native_tool_response(canonical, request)
        assert result.tool_calls == expected_calls
        assert result.tool_calls[0].arguments == {"path": "notes.txt"}


@pytest.mark.parametrize("value", [
    {"type": "assistant"},
    {"type": "assistant", "content": "Answer"},
    {"type": "assistant", "content": "Answer", "calls": [_call()]},
    {"type": "assistant", "content": "", "calls": []},
    {"type": "assistant", "content": "Answer", "calls": None},
    {"type": "assistant", "content": "Answer", "calls": [], "extra": True},
    {"type": "tool_calls", "content": "I already read it.", "calls": [_call()]},
    {"type": "tool_calls", "content": None, "calls": [_call()]},
    {"type": "tool_calls", "content": "", "calls": []},
    {"type": "tool_calls", "content": "", "calls": {}},
    {"type": "tool_calls", "calls": [_call()]},
])
def test_incomplete_or_conflicting_wire_is_rejected_without_losing_observation(tmp_path, monkeypatch, value):
    raw = json.dumps(value)
    adapter, observed = _adapter(tmp_path, monkeypatch, raw)
    with pytest.raises(ModelProviderError) as caught:
        adapter.execute(_request())
    assert caught.value.code == "invalid_tool_protocol"
    assert caught.value.response_observation.response_sha256 == hashlib.sha256(raw.encode()).hexdigest()
    assert not observed["prompt_path"].exists()


@pytest.mark.parametrize(("calls", "code"), [
    ([{**_call(), "name": "undisclosed_write"}], "unauthorized_tool_call"),
    ([_call(), _call()], "invalid_tool_protocol"),
    ([{**_call(), "arguments": "not an object"}], "invalid_tool_protocol"),
])
def test_fixed_wire_keeps_canonical_authorization_and_call_checks(tmp_path, monkeypatch, calls, code):
    raw = json.dumps({"type": "tool_calls", "content": "", "calls": calls})
    adapter, _ = _adapter(tmp_path, monkeypatch, raw)
    with pytest.raises(ModelProviderError) as caught:
        adapter.execute(_request())
    assert caught.value.code == code


@pytest.mark.parametrize("raw", [
    '{"type":"tool_calls","content":"","calls":[',
    json.dumps({"type": "tool_calls", "content": "", "calls": [_call()]}),
])
def test_truncated_fixed_wire_cannot_authorize_a_tool(tmp_path, monkeypatch, raw):
    adapter, _ = _adapter(tmp_path, monkeypatch, raw, finish="length")
    result = adapter.execute(_request())
    assert result.finish_reason == "length" and result.content == raw
    assert result.tool_calls == ()
    assert result.response_sha256 == hashlib.sha256(raw.encode()).hexdigest()


@pytest.mark.parametrize(("content", "accepted"), [(' {"answer":45} ', True), ("ordinary text", False), ("[]", False)])
def test_fixed_answer_still_obeys_required_json_object(tmp_path, monkeypatch, content, accepted):
    raw = json.dumps({"type": "assistant", "content": content, "calls": []})
    adapter, _ = _adapter(tmp_path, monkeypatch, raw)
    request = replace(_request(), require_json_object=True)
    if accepted:
        assert adapter.execute(request).content == content
    else:
        with pytest.raises(ModelProviderError) as caught:
            adapter.execute(request)
        assert caught.value.code == "invalid_json_output"


def test_no_tool_grok_request_keeps_existing_plain_answer_contract(tmp_path, monkeypatch):
    adapter, observed = _adapter(tmp_path, monkeypatch, "Ordinary answer")
    request = replace(_request(), tools=())
    result = adapter.execute(request)
    assert result.content == "Ordinary answer"
    assert "--json-schema" not in observed["command"]
    assert observed["acp"]["content"][0]["text"].encode() == native._prompt_payload(request)
    assert native._prompt_payload(request, fixed_tool_fields=True) == native._prompt_payload(request)


def test_default_wire_helpers_keep_prechange_bytes_for_codex_and_claude():
    request = _request()
    assert hashlib.sha256(native._prompt_payload(request)).hexdigest() == (
        "bd385d6e51acc52e0ccb49223d27bd3a0da8d3ea65c8cca3bacc9645063ce016")
    assert hashlib.sha256(native._grok_tool_response_schema(request).encode()).hexdigest() == (
        "6028b28d76967b76eb4e0402019cef1dadd8bb6d064012d02d478b36d228f9ae")


def test_no_tool_json_request_uses_grok_structured_output(tmp_path, monkeypatch):
    raw = '{"schema_version":2,"verdict":"approved"}'
    adapter, observed = _adapter(tmp_path, monkeypatch, raw)
    request = replace(_request(), tools=(), require_json_object=True)
    result = adapter.execute(request)
    command = observed["command"]
    assert "--json-schema" in command
    assert json.loads(command[command.index("--json-schema") + 1]) == {"type": "object"}
    assert observed["acp"]["content"][0]["text"].encode() == native._prompt_payload(request)
    assert json.loads(observed["acp"]["content"][0]["text"])["response_contract"] == "json_object"
    assert result.content == raw
    assert result.response_sha256 == hashlib.sha256(raw.encode()).hexdigest()
    assert result.tool_calls == ()


@pytest.mark.parametrize("raw", [
    'Approval follows: {"approved":true}',
    '```json\n{"approved":true}\n```',
    '{"approved":true} trailing',
    '[]',
    '{"approved":true,"approved":false}',
])
def test_no_tool_json_failure_has_terminal_provider_evidence(tmp_path, monkeypatch, raw):
    adapter, observed = _adapter(tmp_path, monkeypatch, raw, finish="end_turn")
    request = replace(_request(), tools=(), require_json_object=True)
    with pytest.raises(ModelProviderError) as caught:
        adapter.execute(request)
    assert caught.value.code == "invalid_json_output"
    evidence = caught.value.response_observation
    assert evidence.finish_reason == "end_turn"
    assert evidence.response_sha256 == hashlib.sha256(raw.encode()).hexdigest()
    assert evidence.response_bytes == len(raw.encode())
    assert not observed["prompt_path"].exists()


def test_no_tool_json_preserves_parsed_end_turn_and_whitespace():
    raw = ' \n{"approved":true} \n'
    request = replace(_request(), tools=(), require_json_object=True)
    parsed = native._ParsedCliResult(raw, "grok-qualified", "end_turn", None, 1)
    assert native._normalized_native_tool_response(parsed, request) == (raw, "end_turn", ())


def test_no_tool_limited_json_remains_output_budget_evidence(tmp_path, monkeypatch):
    raw = '{"approved":true}'
    adapter, _ = _adapter(tmp_path, monkeypatch, raw, finish="length")
    result = adapter.execute(replace(_request(), tools=(), require_json_object=True))
    assert result.content == raw and result.finish_reason == "length"
    assert result.tool_calls == ()
