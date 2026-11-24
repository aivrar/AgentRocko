from __future__ import annotations

import json
import os
import socket
import struct
import threading
from http.client import HTTPConnection
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceDefinition,
    ApplicationServiceError,
    ApplicationServiceRegistry,
    ApplicationServiceRoute,
    ApplicationServiceStreamEvent,
)
from agent_rocko.contract_spine import SESSION_IDENTITY_SCHEMA_VERSION, SessionIdentity
from agent_rocko.openai_compatibility import (
    MAX_OPENAI_COMPATIBILITY_BODY_BYTES,
    OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH,
    OPENAI_COMPATIBILITY_MODELS_PATH,
    OpenAICompatibleHttpAdapter,
    OpenAICompatibleHttpRequest,
)
from agent_rocko.remote_ingress import RemoteIngressAuthority, RemoteIngressBindPolicy
from agent_rocko.remote_ingress import RemoteIngressLimits
from agent_rocko.repository_vertical_slice import RepositoryVerticalSliceOperation
from agent_rocko.served_ui import make_server


ROOT = Path(__file__).resolve().parents[2]
OPENAI_SCHEMA = ROOT / "contracts" / "product" / "openai-compatibility-v1.schema.json"


def _model_result(
    request_id: str,
    *,
    content: str = "hello world",
    overrides: dict | None = None,
):
    return {
        "schema_version": "1.0.0",
        "request_id": request_id,
        "provider_id": "agent.rocko.local",
        "endpoint_origin": None,
        "requested_model": "private-worker-model",
        "observed_model": "private-worker-model",
        "privacy": "local_only",
        "content": content,
        "finish_reason": "stop",
        "usage": {
            "prompt_tokens": 4,
            "completion_tokens": 2,
            "total_tokens": 6,
        },
        "started_at_ns": 2_000_000_000,
        "completed_at_ns": 3_000_000_000,
        "latency_ms": 1.0,
        "time_to_first_token_ms": 0.5,
        "stream_event_count": 2,
        "response_sha256": "a" * 64,
        "process_cpu_ms": None,
        "process_peak_rss_bytes": None,
        "request_bytes": 10,
        "response_bytes": len(content.encode("utf-8")),
        "tool_calls": [],
        "private_fields_redacted": 1,
    } | (overrides or {})


def _registry(
    calls: list[dict],
    *,
    audit_sink=None,
    result_overrides: dict | None = None,
    stream_handler=None,
) -> ApplicationServiceRegistry:
    registry = ApplicationServiceRegistry(audit_sink=audit_sink)
    def available(capability_id):
        return ApplicationCapabilityStatus(
            capability_id,
            "available",
            "ready",
            "verified",
            True,
        )
    registry.register(
        ApplicationServiceDefinition(
            "models.catalog",
            "List public model identifiers.",
            routes=(
                ApplicationServiceRoute("GET", "/api/v1/models/catalog"),
            ),
            required_scopes=("models:invoke",),
        ),
        lambda _context, _payload: {
            "schema_version": 1,
            "models": [
                {
                    "id": "agent-rocko.default",
                    "object": "model",
                    "created": 0,
                    "owned_by": "agent-rocko",
                    "route_kind": "canonical",
                    "route_ref": None,
                    "served_model": "fixed-model",
                },
                {
                    "id": "local.route-one",
                    "object": "model",
                    "created": 0,
                    "owned_by": "agent-rocko",
                    "route_kind": "configured_local",
                    "route_ref": "local.route-one",
                    "served_model": "private-worker-model",
                },
            ],
        },
        lambda: available("models.catalog"),
    )

    def invoke(_context, payload):
        calls.append(dict(payload))
        model_result = _model_result(
            payload["request_id"],
            overrides=result_overrides,
        )
        if payload.get("tools"):
            model_result = {
                **model_result,
                "content": "",
                "finish_reason": "tool_calls",
                "tool_calls": [
                    {
                        "call_id": "call-weather",
                        "name": "weather",
                        "arguments": {"city": "Paris"},
                    }
                ],
            } | (result_overrides or {})
        return {
            "session_id": payload["session_id"],
            "request_id": payload["request_id"],
            "status": "completed",
            "result": model_result,
            "replayed": False,
        }

    def stream(_context, payload, emit):
        if stream_handler is not None:
            return stream_handler(_context, payload, emit)
        if payload.get("tools"):
            return invoke(_context, payload)
        calls.append(dict(payload))
        if not emit(
            ApplicationServiceStreamEvent(
                1,
                "content.delta",
                {
                    "delta": "hello ",
                    "observed_model": "private-worker-model",
                    "finish_reason": None,
                },
            )
        ):
            return invoke(_context, payload)
        emit(
            ApplicationServiceStreamEvent(
                2,
                "content.delta",
                {
                    "delta": "world",
                    "observed_model": "private-worker-model",
                    "finish_reason": None,
                },
            )
        )
        return {
            "session_id": payload["session_id"],
            "request_id": payload["request_id"],
            "status": "completed",
            "result": _model_result(
                payload["request_id"],
                overrides=result_overrides,
            ),
            "replayed": False,
        }

    registry.register(
        ApplicationServiceDefinition(
            "models.inference",
            "Run model inference.",
            routes=(
                ApplicationServiceRoute("POST", "/api/v1/models/inference"),
            ),
            required_scopes=("models:invoke",),
            operation_modes=("immediate", "streaming"),
            request_max_bytes=32 * 1024 * 1024,
            response_max_bytes=32 * 1024 * 1024,
        ),
        invoke,
        lambda: available("models.inference"),
        stream,
    )
    registry.freeze()
    return registry


def _adapter(
    tmp_path,
    calls,
    *,
    scopes=("models:invoke",),
    audit_sink=None,
    result_overrides=None,
):
    registry = _registry(calls, result_overrides=result_overrides)
    authority = RemoteIngressAuthority(
        tmp_path / "remote-ingress.sqlite3",
        audit_sink=audit_sink,
    )
    token = authority.issue_credential(
        "openai.client",
        "openai-operator",
        scopes,
    ).bearer_token
    return (
        OpenAICompatibleHttpAdapter(
            registry,
            authority,
            RemoteIngressBindPolicy(),
        ),
        authority,
        token,
        registry,
    )


def _request(method: str, path: str, token: str, body=None, **headers):
    encoded = b"" if body is None else json.dumps(body).encode("utf-8")
    return OpenAICompatibleHttpRequest(
        method,
        path,
        "",
        {"Authorization": f"Bearer {token}", **headers},
        encoded,
        "127.0.0.1",
    )


def _schema_validator() -> Draft202012Validator:
    schema = json.loads(OPENAI_SCHEMA.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


@pytest.mark.parametrize("finish", ["end_turn", "completed"])
@pytest.mark.parametrize("stream", [False, True])
def test_native_cli_terminal_success_translates_to_openai_stop(tmp_path, finish, stream):
    adapter, _, token, _ = _adapter(tmp_path, [], result_overrides={"finish_reason": finish})
    chunks = []
    response = adapter.handle(_request("POST", OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH, token,
        {"model": "agent-rocko.default", "messages": [{"role": "user", "content": "hello"}],
         "stream": stream}), (lambda chunk: chunks.append(chunk) or True) if stream else None)
    assert response.status == 200
    if stream:
        assert b'"finish_reason":"stop"' in b''.join(chunks)
    else:
        assert json.loads(response.body)["choices"][0]["finish_reason"] == "stop"


def test_standard_bearer_lists_models_and_invokes_exact_private_route(tmp_path):
    calls = []
    adapter, authority, token, _registry_instance = _adapter(tmp_path, calls)

    listed = adapter.handle(_request("GET", OPENAI_COMPATIBILITY_MODELS_PATH, token))
    completion = adapter.handle(
        _request(
            "POST",
            OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH,
            token,
            {
                "model": "local.route-one",
                "messages": [{"role": "user", "content": "hello"}],
                "max_completion_tokens": 64,
                "temperature": 0.1,
                "stream": False,
            },
            **{"Idempotency-Key": "stable-turn-one"},
        )
    )

    catalog = json.loads(listed.body)
    payload = json.loads(completion.body)
    validator = _schema_validator()
    validator.validate(catalog)
    validator.validate(payload)
    assert listed.status == completion.status == 200
    assert [item["id"] for item in catalog["data"]] == [
        "agent-rocko.default",
        "local.route-one",
    ]
    assert "endpoint" not in listed.body.decode("utf-8")
    assert payload["object"] == "chat.completion"
    assert payload["model"] == "local.route-one"
    assert payload["choices"][0]["message"] == {
        "role": "assistant",
        "content": "hello world",
    }
    assert payload["usage"] == {
        "prompt_tokens": 4,
        "completion_tokens": 2,
        "total_tokens": 6,
    }
    assert calls[0]["route_ref"] == "local.route-one"
    assert calls[0]["request_id"].startswith("oai-")

    second_token = authority.issue_credential(
        "openai.client.two",
        "openai-operator-two",
        ("models:invoke",),
    ).bearer_token
    second = adapter.handle(
        _request(
            "POST",
            OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH,
            second_token,
            {
                "model": "local.route-one",
                "messages": [{"role": "user", "content": "hello"}],
                "max_completion_tokens": 64,
                "temperature": 0.1,
                "stream": False,
            },
            **{"Idempotency-Key": "stable-turn-one"},
        )
    )
    assert second.status == 200
    assert calls[0]["request_id"] != calls[1]["request_id"]
    assert calls[0]["session_id"] != calls[1]["session_id"]


def test_function_tools_translate_without_nonstream_delta_index(tmp_path):
    calls = []
    adapter, _authority, token, _registry_instance = _adapter(tmp_path, calls)
    response = adapter.handle(
        _request(
            "POST",
            OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH,
            token,
            {
                "model": "agent-rocko.default",
                "messages": [{"role": "user", "content": "weather"}],
                "tools": [
                    {
                        "type": "function",
                        "function": {
                            "name": "weather",
                            "description": "Read weather",
                            "parameters": {
                                "type": "object",
                                "properties": {"city": {"type": "string"}},
                                "required": ["city"],
                                "additionalProperties": False,
                            },
                        },
                    }
                ],
            },
        )
    )

    payload = json.loads(response.body)
    tool_call = payload["choices"][0]["message"]["tool_calls"][0]
    assert response.status == 200
    assert "index" not in tool_call
    assert tool_call == {
        "id": "call-weather",
        "type": "function",
        "function": {"name": "weather", "arguments": '{"city":"Paris"}'},
    }
    assert calls[0]["tools"][0]["name"] == "weather"
    assert payload["choices"][0]["finish_reason"] == "tool_calls"


def test_completion_identity_preserves_replay_conflict_and_attempt_boundaries(tmp_path):
    calls = []
    adapter, _authority, token, _registry_instance = _adapter(tmp_path, calls)

    def complete(content: str, *, key: str | None = None):
        headers = {} if key is None else {"Idempotency-Key": key}
        return adapter.handle(
            _request(
                "POST",
                OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH,
                token,
                {
                    "model": "agent-rocko.default",
                    "messages": [{"role": "user", "content": content}],
                },
                **headers,
            )
        )

    assert complete("same", key="replay-key").status == 200
    assert complete("same", key="replay-key").status == 200
    assert complete("changed", key="replay-key").status == 200
    assert complete("unkeyed").status == 200
    assert complete("unkeyed").status == 200

    assert calls[0]["request_id"] == calls[1]["request_id"] == calls[2]["request_id"]
    assert calls[0]["session_id"] == calls[1]["session_id"] == calls[2]["session_id"]
    assert calls[3]["request_id"] != calls[4]["request_id"]
    assert calls[3]["session_id"] != calls[4]["session_id"]


def test_provider_wire_limit_uses_utf8_bytes_before_inference_dispatch(tmp_path):
    calls = []
    adapter, _authority, token, _registry_instance = _adapter(tmp_path, calls)
    provider_base = {
        "model": "fixed-model",
        "messages": [
            {"role": "user", "content": ""},
            {"role": "user", "content": ""},
        ],
        "max_tokens": 2048,
        "temperature": 1.0,
        "stream": False,
    }
    base_size = len(
        json.dumps(
            provider_base,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
    )
    room = MAX_OPENAI_COMPATIBILITY_BODY_BYTES - base_size
    multibyte_characters = room // len("é".encode("utf-8"))
    first_count = min(multibyte_characters, 262_144)
    first = "é" * first_count
    second = "é" * (multibyte_characters - first_count)
    if room % len("é".encode("utf-8")):
        second += "a"
    messages = [
        {"role": "user", "content": first},
        {"role": "user", "content": second},
    ]
    exact_provider = provider_base | {"messages": messages}
    assert len(
        json.dumps(
            exact_provider,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
    ) == MAX_OPENAI_COMPATIBILITY_BODY_BYTES

    def raw_request(request_messages):
        body = json.dumps(
            {
                "model": "agent-rocko.default",
                "messages": request_messages,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        assert len(body) <= MAX_OPENAI_COMPATIBILITY_BODY_BYTES
        return OpenAICompatibleHttpRequest(
            "POST",
            OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH,
            "",
            {"Authorization": f"Bearer {token}"},
            body,
            "127.0.0.1",
        )

    exact = adapter.handle(raw_request(messages))
    oversized_messages = [dict(messages[0]), dict(messages[1])]
    oversized_messages[1]["content"] += "a"
    oversized = adapter.handle(raw_request(oversized_messages))

    assert exact.status == 200
    assert oversized.status == 413
    assert json.loads(oversized.body)["error"]["code"] == "request_too_large"
    assert len(calls) == 1


def test_finish_reasons_are_strict_and_tool_consistent(tmp_path):
    tool = {
        "type": "function",
        "function": {
            "name": "weather",
            "description": "Read weather",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
        },
    }

    cases = (
        ("stop", False, 200, "stop"),
        ("length", False, 200, "length"),
        ("max_tokens", False, 200, "length"),
        ("max_output_tokens", False, 200, "length"),
        ("content_filter", False, 200, "content_filter"),
        ("tool_calls", True, 200, "tool_calls"),
        ("function_call", True, 200, "tool_calls"),
        (None, False, 502, None),
        ("unknown", False, 502, None),
        ("tool_calls", False, 502, None),
        ("function_call", False, 502, None),
        ("stop", True, 502, None),
    )
    for index, (reason, with_tools, expected_status, expected_finish) in enumerate(cases):
        calls = []
        adapter, _authority, token, _registry_instance = _adapter(
            tmp_path / str(index),
            calls,
            result_overrides={"finish_reason": reason},
        )
        body = {
            "model": "agent-rocko.default",
            "messages": [{"role": "user", "content": "finish"}],
        }
        if with_tools:
            body["tools"] = [tool]
        response = adapter.handle(
            _request(
                "POST",
                OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH,
                token,
                body,
            )
        )
        assert response.status == expected_status
        payload = json.loads(response.body)
        if expected_finish is None:
            assert payload["error"]["code"] == "model_response_invalid"
        else:
            assert payload["choices"][0]["finish_reason"] == expected_finish


def test_stream_uses_body_flag_openai_chunks_done_and_disconnect_cancels(tmp_path):
    calls = []
    events = []
    adapter, _authority, token, _registry_instance = _adapter(
        tmp_path,
        calls,
        audit_sink=lambda event: events.append(dict(event)),
    )
    request = _request(
        "POST",
        OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH,
        token,
        {
            "model": "agent-rocko.default",
            "messages": [{"role": "user", "content": "stream"}],
            "stream": True,
            "stream_options": {"include_usage": True},
        },
    )
    chunks = []
    response = adapter.handle(request, lambda chunk: chunks.append(chunk) or True)

    wire = b"".join(chunks)
    json_chunks = [
        json.loads(line.removeprefix(b"data: "))
        for line in wire.splitlines()
        if line.startswith(b"data: ") and line != b"data: [DONE]"
    ]
    validator = _schema_validator()
    for chunk in json_chunks:
        validator.validate(chunk)
    assert response.status == 200
    assert response.headers["Content-Type"].startswith("text/event-stream")
    assert b'"object":"chat.completion.chunk"' in wire
    assert b'"content":"hello "' in wire
    assert b'"content":"world"' in wire
    assert b'"finish_reason":"stop"' in wire
    assert b'"usage":{"completion_tokens":2' in wire
    assert wire.endswith(b"data: [DONE]\n\n")
    identities = {
        (chunk["id"], chunk["model"], chunk["created"])
        for chunk in json_chunks
    }
    terminal = [
        choice
        for chunk in json_chunks
        for choice in chunk["choices"]
        if choice["finish_reason"] is not None
    ]
    assert len(identities) == 1
    assert len(terminal) == 1
    assert "route_ref" not in calls[0]

    with pytest.raises(ConnectionResetError):
        adapter.handle(request, lambda _chunk: False)
    completed = [
        event
        for event in events
        if event["event_type"] == "ingress.request.completed"
    ]
    assert completed[-1]["outcome"] == "disconnected"
    assert completed[-1]["details"]["status"] == 499


def test_tool_only_stream_has_role_index_terminal_and_done(tmp_path):
    calls = []
    adapter, _authority, token, _registry_instance = _adapter(tmp_path, calls)
    request = _request(
        "POST",
        OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH,
        token,
        {
            "model": "agent-rocko.default",
            "messages": [{"role": "user", "content": "weather"}],
            "stream": True,
            "tools": [
                {
                    "type": "function",
                    "function": {
                        "name": "weather",
                        "description": "Read weather",
                        "parameters": {
                            "type": "object",
                            "properties": {},
                            "required": [],
                            "additionalProperties": False,
                        },
                    },
                }
            ],
        },
    )
    chunks = []
    response = adapter.handle(request, lambda chunk: chunks.append(chunk) or True)
    wire = b"".join(chunks)
    payloads = [
        json.loads(line.removeprefix(b"data: "))
        for line in wire.splitlines()
        if line.startswith(b"data: ") and line != b"data: [DONE]"
    ]

    assert response.status == 200
    assert payloads[0]["choices"][0]["delta"] == {"role": "assistant"}
    tool_delta = next(
        item["choices"][0]["delta"]["tool_calls"][0]
        for item in payloads
        if item["choices"] and "tool_calls" in item["choices"][0]["delta"]
    )
    assert tool_delta["index"] == 0
    assert sum(
        choice["finish_reason"] is not None
        for item in payloads
        for choice in item["choices"]
    ) == 1
    assert wire.endswith(b"data: [DONE]\n\n")
    assert len(calls) == 1


def test_unknown_model_scope_and_lossy_fields_fail_closed(tmp_path):
    calls = []
    adapter, _authority, token, _registry_instance = _adapter(tmp_path, calls)
    unknown = adapter.handle(
        _request(
            "POST",
            OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH,
            token,
            {
                "model": "unknown-model",
                "messages": [{"role": "user", "content": "hello"}],
            },
        )
    )
    lossy = adapter.handle(
        _request(
            "POST",
            OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH,
            token,
            {
                "model": "agent-rocko.default",
                "messages": [
                    {
                        "role": "user",
                        "content": [{"type": "text", "text": "hello"}],
                    }
                ],
            },
        )
    )
    denied_adapter, _denied_authority, denied_token, _ = _adapter(
        tmp_path / "denied",
        [],
        scopes=("models:manage",),
    )
    denied = denied_adapter.handle(
        _request("GET", OPENAI_COMPATIBILITY_MODELS_PATH, denied_token)
    )
    unauthenticated = adapter.handle(
        _request("GET", OPENAI_COMPATIBILITY_MODELS_PATH, "")
    )

    assert unknown.status == 404
    assert json.loads(unknown.body)["error"]["code"] == "model_not_found"
    assert lossy.status == 400
    assert json.loads(lossy.body)["error"]["code"] == "unsupported_parameter"
    assert denied.status == 403
    assert json.loads(denied.body)["error"]["type"] == "permission_error"
    assert unauthenticated.status == 401
    assert unauthenticated.headers["WWW-Authenticate"].startswith("Bearer ")
    validator = _schema_validator()
    for response in (unknown, lossy, denied, unauthenticated):
        validator.validate(json.loads(response.body))
    assert calls == []


class _RunningServer:
    def __init__(self, server):
        self.server = server
        self.thread = threading.Thread(
            target=server.serve_forever,
            name="openai-compatibility-test-server",
        )

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        try:
            if self.thread.is_alive():
                self.server.shutdown()
        finally:
            self.server.server_close()
            self.thread.join(timeout=2)
        assert not self.thread.is_alive()

    def request(self, method, path, *, token, body=None):
        connection = HTTPConnection(*self.server.server_address, timeout=2)
        encoded = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Authorization": f"Bearer {token}"}
        if encoded is not None:
            headers["Content-Type"] = "application/json"
        try:
            connection.request(method, path, encoded, headers)
            response = connection.getresponse()
            return response.status, response.read(), dict(response.getheaders())
        finally:
            connection.close()

    def raw_request(self, method, path, *, headers, body=b""):
        connection = HTTPConnection(*self.server.server_address, timeout=2)
        try:
            connection.putrequest(method, path)
            for name, value in headers:
                connection.putheader(name, value)
            connection.endheaders(body)
            response = connection.getresponse()
            return response.status, response.read(), dict(response.getheaders())
        finally:
            connection.close()


def test_single_listener_serves_openai_paths_without_native_timestamp_headers(tmp_path):
    calls = []
    ingress_events = []
    registry = _registry(calls)
    authority = RemoteIngressAuthority(
        tmp_path / "server-ingress.sqlite3",
        audit_sink=lambda event: ingress_events.append(dict(event)),
    )
    token = authority.issue_credential(
        "server.client",
        "server-operator",
        ("models:invoke",),
    ).bearer_token
    session = SessionIdentity(
        SESSION_IDENTITY_SCHEMA_VERSION,
        "agent_rocko",
        "build",
        "instance",
        "compatibility-test",
    )
    source = RepositoryVerticalSliceOperation.create(
        tmp_path / "slice.json",
        session,
        repository_root="E:/AgentRocko",
    )
    server = make_server(
        source,
        port=0,
        application_services=registry,
        remote_ingress_authority=authority,
    )

    with _RunningServer(server) as running:
        listed_status, listed_body, _ = running.request(
            "GET",
            OPENAI_COMPATIBILITY_MODELS_PATH,
            token=token,
        )
        completion_status, completion_body, _ = running.request(
            "POST",
            OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH,
            token=token,
            body={
                "model": "local.route-one",
                "messages": [{"role": "user", "content": "hello"}],
            },
        )
        stream_status, stream_body, stream_headers = running.request(
            "POST",
            OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH,
            token=token,
            body={
                "model": "agent-rocko.default",
                "messages": [{"role": "user", "content": "stream"}],
                "stream": True,
            },
        )
        wrong_get_status, _, _ = running.request(
            "GET",
            OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH,
            token=token,
        )
        wrong_post_status, _, _ = running.request(
            "POST",
            OPENAI_COMPATIBILITY_MODELS_PATH,
            token=token,
        )

    assert listed_status == completion_status == stream_status == 200
    assert wrong_get_status == wrong_post_status == 405
    assert json.loads(listed_body)["object"] == "list"
    assert json.loads(completion_body)["object"] == "chat.completion"
    assert stream_body.endswith(b"data: [DONE]\n\n")
    assert stream_headers["X-Request-Id"].startswith("req_")
    matching = [
        event
        for event in ingress_events
        if event.get("request_id") == stream_headers["X-Request-Id"]
        and event["event_type"] == "ingress.request.completed"
    ]
    assert len(matching) == 1
    assert matching[0]["outcome"] == "completed"
    assert len(calls) == 2


def test_official_openai_client_uses_the_same_listener(tmp_path):
    openai = pytest.importorskip("openai")
    calls = []
    registry = _registry(calls)
    authority = RemoteIngressAuthority(tmp_path / "sdk-ingress.sqlite3")
    token = authority.issue_credential(
        "sdk.client",
        "sdk-operator",
        ("models:invoke",),
    ).bearer_token
    session = SessionIdentity(
        SESSION_IDENTITY_SCHEMA_VERSION,
        "agent_rocko",
        "build",
        "instance",
        "openai-sdk-test",
    )
    source = RepositoryVerticalSliceOperation.create(
        tmp_path / "sdk-slice.json",
        session,
        repository_root="E:/AgentRocko",
    )
    server = make_server(
        source,
        port=0,
        application_services=registry,
        remote_ingress_authority=authority,
    )

    with _RunningServer(server):
        base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
        with openai.OpenAI(
            api_key=token,
            base_url=base_url,
            timeout=2,
            max_retries=0,
        ) as client:
            listed = client.models.list()
            completion = client.chat.completions.create(
                model="agent-rocko.default",
                messages=[{"role": "user", "content": "hello"}],
            )
            streamed = client.chat.completions.create(
                model="agent-rocko.default",
                messages=[{"role": "user", "content": "stream"}],
                stream=True,
            )
            streamed_text = "".join(
                chunk.choices[0].delta.content or ""
                for chunk in streamed
                if chunk.choices
            )

    assert [model.id for model in listed.data] == [
        "agent-rocko.default",
        "local.route-one",
    ]
    assert completion.model == "agent-rocko.default"
    assert completion.choices[0].message.content == "hello world"
    assert streamed_text == "hello world"
    assert len(calls) == 2


@pytest.mark.parametrize(
    ("first_name", "second_name"),
    (
        ("Idempotency-Key", "idempotency-key"),
        ("X-Agent-Rocko-Session-Id", "x-agent-rocko-session-id"),
    ),
)
def test_live_duplicate_compatibility_identity_headers_fail_closed(
    tmp_path,
    first_name,
    second_name,
):
    calls = []
    registry = _registry(calls)
    authority = RemoteIngressAuthority(tmp_path / "duplicate-ingress.sqlite3")
    token = authority.issue_credential(
        "duplicate.client",
        "duplicate-operator",
        ("models:invoke",),
    ).bearer_token
    session = SessionIdentity(
        SESSION_IDENTITY_SCHEMA_VERSION,
        "agent_rocko",
        "build",
        "instance",
        "duplicate-header-test",
    )
    source = RepositoryVerticalSliceOperation.create(
        tmp_path / "duplicate-slice.json",
        session,
        repository_root="E:/AgentRocko",
    )
    body = json.dumps(
        {
            "model": "agent-rocko.default",
            "messages": [{"role": "user", "content": "hello"}],
        },
        separators=(",", ":"),
    ).encode("utf-8")
    server = make_server(
        source,
        port=0,
        application_services=registry,
        remote_ingress_authority=authority,
    )

    with _RunningServer(server) as running:
        status, response_body, _ = running.raw_request(
            "POST",
            OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH,
            headers=(
                ("Authorization", f"Bearer {token}"),
                ("Content-Type", "application/json"),
                ("Content-Length", str(len(body))),
                (first_name, "same-value"),
                (second_name, "same-value"),
            ),
            body=body,
        )

    assert status == 400
    assert json.loads(response_body)["error"]["code"] == (
        "ingress.duplicate_security_header"
    )
    assert calls == []


def test_live_stream_disconnect_cancels_audits_and_releases_admission(tmp_path):
    calls = []
    capability_events = []
    ingress_events = []
    first_sent = threading.Event()
    continue_stream = threading.Event()
    cancellation_seen = threading.Event()
    handler_finished = threading.Event()
    disconnect_audited = threading.Event()

    def stream_handler(context, payload, emit):
        calls.append(dict(payload))
        try:
            assert emit(
                ApplicationServiceStreamEvent(
                    1,
                    "content.delta",
                    {"delta": "first", "finish_reason": None},
                )
            )
            first_sent.set()
            assert continue_stream.wait(timeout=2)
            for sequence in range(2, 258):
                accepted = emit(
                    ApplicationServiceStreamEvent(
                        sequence,
                        "content.delta",
                        {"delta": "x" * 4096, "finish_reason": None},
                    )
                )
                if not accepted:
                    if context.cancelled():
                        cancellation_seen.set()
                    raise ApplicationServiceError(
                        "models.inference.cancelled",
                        "model provider observed cancellation",
                        status=409,
                    )
            return {
                "session_id": payload["session_id"],
                "request_id": payload["request_id"],
                "status": "completed",
                "result": _model_result(payload["request_id"]),
                "replayed": False,
            }
        finally:
            handler_finished.set()

    registry = _registry(
        calls,
        audit_sink=lambda event: capability_events.append(dict(event)),
        stream_handler=stream_handler,
    )

    def ingress_audit(event):
        item = dict(event)
        ingress_events.append(item)
        if (
            item["event_type"] == "ingress.request.completed"
            and item.get("outcome") == "disconnected"
        ):
            disconnect_audited.set()

    authority = RemoteIngressAuthority(
        tmp_path / "disconnect-ingress.sqlite3",
        audit_sink=ingress_audit,
    )
    token = authority.issue_credential(
        "disconnect.client",
        "disconnect-operator",
        ("models:invoke",),
        limits=RemoteIngressLimits(max_concurrent_requests=1),
    ).bearer_token
    session = SessionIdentity(
        SESSION_IDENTITY_SCHEMA_VERSION,
        "agent_rocko",
        "build",
        "instance",
        "disconnect-test",
    )
    source = RepositoryVerticalSliceOperation.create(
        tmp_path / "disconnect-slice.json",
        session,
        repository_root="E:/AgentRocko",
    )
    server = make_server(
        source,
        port=0,
        application_services=registry,
        remote_ingress_authority=authority,
    )
    body = json.dumps(
        {
            "model": "agent-rocko.default",
            "messages": [{"role": "user", "content": "stream"}],
            "stream": True,
        },
        separators=(",", ":"),
    ).encode("utf-8")

    with _RunningServer(server) as running:
        connection = HTTPConnection(*server.server_address, timeout=2)
        try:
            connection.request(
                "POST",
                OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH,
                body,
                {
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
            )
            response = connection.getresponse()
            stream_request_id = dict(response.getheaders())["X-Request-Id"]
            assert response.status == 200
            assert first_sent.wait(timeout=2)
            assert response.readline().startswith(b"data: ")
            active_socket = connection.sock or response.fp.raw._sock
            linger = (
                struct.pack("hh", 1, 0)
                if os.name == "nt"
                else struct.pack("ii", 1, 0)
            )
            active_socket.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
            response.close()
            connection.close()
            continue_stream.set()
            assert handler_finished.wait(timeout=2)
            assert cancellation_seen.wait(timeout=2)
            assert disconnect_audited.wait(timeout=2)
        finally:
            continue_stream.set()
            connection.close()

        released_status, _, _ = running.request(
            "GET",
            OPENAI_COMPATIBILITY_MODELS_PATH,
            token=token,
        )

    completed = [
        event
        for event in ingress_events
        if event["event_type"] == "ingress.request.completed"
        and event.get("request_id") == stream_request_id
    ]
    stream_rejections = [
        event
        for event in capability_events
        if event["event_type"] == "capability.stream.rejected"
    ]
    assert released_status == 200
    assert len(completed) == 1
    assert completed[0]["outcome"] == "disconnected"
    assert completed[0]["details"]["status"] == 499
    assert len(stream_rejections) == 1
    assert stream_rejections[0]["error_code"] == "capability.stream_disconnected"
    assert not any(
        event["event_type"] == "capability.stream.completed"
        for event in capability_events
    )
    assert len(calls) == 1
