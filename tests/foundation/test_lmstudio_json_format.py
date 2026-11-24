"""LM Studio's documented JSON mode preserves provider-neutral validation."""

import json
from http.server import BaseHTTPRequestHandler

import pytest

from agent_rocko.model_provider import (
    ModelMessage, ModelProviderError, ModelRequest, OpenAICompatibleModelAdapter,
)
from agent_rocko.model_request_context import encode_http_model_request
from .test_model_provider import RunningServer, _route, _tool_definition


@pytest.mark.parametrize("content,tool_call,with_tools", [
    ('{"accepted":true}', False, False), ('{"accepted":true}', False, True),
    ("", True, True), ("[]", False, False), ("[]", False, True),
])
def test_lmstudio_json_mode_over_real_http_keeps_tools_and_validates_final(content, tool_call, with_tools):
    observed = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            observed.append(request)
            message = {"role": "assistant", "content": content}
            if tool_call:
                message["tool_calls"] = [{"id": "read-1", "type": "function", "function": {
                    "name": "repository_file_hash", "arguments": '{"path":"app.py"}',
                }}]
            body = json.dumps({"model": "qualified-model", "choices": [{
                "message": message, "finish_reason": "tool_calls" if tool_call else "stop",
            }]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    request = ModelRequest("lmstudio-format", (ModelMessage("user", "Review the JSON evidence."),),
                           stream=False, require_json_object=True,
                           tools=(_tool_definition(),) if with_tools else ())
    with RunningServer(Handler) as server:
        adapter = OpenAICompatibleModelAdapter(_route(server, provider_id="lmstudio"))
        if content == "[]":
            with pytest.raises(ModelProviderError) as failed:
                adapter.execute(request)
            assert failed.value.code == "invalid_json_output"
        else:
            result = adapter.execute(request)
            assert bool(result.tool_calls) is tool_call
            assert result.content == content
    assert len(observed) == 1
    if with_tools:
        assert "response_format" not in observed[0]
        assert observed[0]["tools"] == [_tool_definition().as_provider_dict()]
    else:
        assert "tools" not in observed[0]
        assert observed[0]["response_format"] == {
            "type": "json_schema", "json_schema": {
                "name": "agent_rocko_object", "schema": {
                    "type": "object", "properties": {}, "additionalProperties": True,
                },
            },
        }


def test_json_mapping_is_explicit_provider_only_and_optional():
    from agent_rocko.model_provider import ModelRoute

    for provider in ("lmstudio", "openrouter", "local.openai-compatible"):
        route = ModelRoute(provider, "http://127.0.0.1:1234/v1", "fixture", privacy="local_only")
        for required in (False, True):
            request = ModelRequest("mapping", (ModelMessage("user", "Return JSON."),),
                                   require_json_object=required)
            payload = json.loads(encode_http_model_request(route, request))
            if not required:
                assert "response_format" not in payload
            else:
                expected = "json_schema" if provider == "lmstudio" else "json_object"
                assert payload["response_format"]["type"] == expected
