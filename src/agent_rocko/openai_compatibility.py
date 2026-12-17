"""Bounded OpenAI-compatible projection over Agent Rocko model services.

The compatibility namespace is intentionally a transport adapter.  It never
loads models, selects raw endpoints, or talks to private workers.  Requests are
authenticated and quota-accounted by the shared remote-ingress authority, then
translated into the same ``models.catalog`` and ``models.inference`` registry
bindings used by native callers.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from .application_service_http import ApplicationServiceHttpResponse
from .application_services import (
    ApplicationServiceContext,
    ApplicationServiceRegistry,
    ApplicationServiceResult,
    ApplicationServiceStreamEvent,
)
from .bounded_json import BoundedJsonError, loads_bounded_json
from .contract_spine.json_value import thaw_json_value
from .model_tool_contracts import (
    MAX_MODEL_TOOL_CALLS,
    ModelToolCall,
    ModelToolDefinition,
)
from .model_provider import MAX_MODEL_REQUEST_BYTES
from .remote_ingress import (
    MAX_REMOTE_INGRESS_REQUEST_BYTES,
    REMOTE_INGRESS_COMPATIBILITY_PATHS,
    RemoteIngressAdmission,
    RemoteIngressAuthority,
    RemoteIngressBindPolicy,
    RemoteIngressError,
)


OPENAI_COMPATIBILITY_MODELS_PATH = "/v1/models"
OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH = "/v1/chat/completions"
OPENAI_COMPATIBILITY_PATHS = REMOTE_INGRESS_COMPATIBILITY_PATHS
OPENAI_COMPATIBILITY_CANONICAL_MODEL = "agent-rocko.default"
MAX_OPENAI_COMPATIBILITY_BODY_BYTES = MAX_MODEL_REQUEST_BYTES
MAX_OPENAI_COMPATIBILITY_MODELS = 1024
MAX_OPENAI_COMPATIBILITY_STREAM_DELTA_CHARS = 4096

_CHAT_FIELDS = frozenset(
    {
        "idempotency_key",
        "max_completion_tokens",
        "max_tokens",
        "messages",
        "model",
        "n",
        "response_format",
        "stream",
        "stream_options",
        "temperature",
        "tool_choice",
        "tools",
    }
)
_MESSAGE_FIELDS = frozenset({"content", "role", "tool_call_id", "tool_calls"})
_MODEL_RESULT_FIELDS = frozenset(
    {
        "completed_at_ns",
        "content",
        "finish_reason",
        "observed_model",
        "requested_model",
        "started_at_ns",
        "tool_calls",
        "usage",
    }
)


class OpenAICompatibilityError(ValueError):
    """Safe OpenAI-shaped compatibility rejection."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status: int,
        param: str | None = None,
    ) -> None:
        if not isinstance(code, str) or not code or len(code) > 128:
            raise ValueError("compatibility error code is invalid")
        if not isinstance(message, str) or not message or len(message) > 1024:
            raise ValueError("compatibility error message is invalid")
        if isinstance(status, bool) or not isinstance(status, int) or not 400 <= status <= 599:
            raise ValueError("compatibility error status is invalid")
        if param is not None and (
            not isinstance(param, str) or not param or len(param) > 128
        ):
            raise ValueError("compatibility error parameter is invalid")
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.param = param


@dataclass(frozen=True)
class OpenAICompatibleHttpRequest:
    """One already-framed request from the allowlisted compatibility namespace."""

    method: str
    path: str
    query: str
    headers: Mapping[str, str]
    body: bytes
    peer_host: str

    def __post_init__(self) -> None:
        method = str(self.method or "").upper()
        if method not in {"GET", "POST"}:
            raise ValueError("compatibility request method is invalid")
        if self.path not in OPENAI_COMPATIBILITY_PATHS:
            raise ValueError("compatibility request path is invalid")
        if not isinstance(self.query, str) or len(self.query.encode("utf-8")) > 4096:
            raise ValueError("compatibility request query is invalid")
        if not isinstance(self.headers, Mapping) or any(
            not isinstance(name, str) or not isinstance(value, str)
            for name, value in self.headers.items()
        ):
            raise TypeError("compatibility headers must be a string mapping")
        headers = {
            name.strip().lower(): value.strip() for name, value in self.headers.items()
        }
        if (
            not isinstance(self.body, bytes)
            or len(self.body) > MAX_OPENAI_COMPATIBILITY_BODY_BYTES
            or len(self.body) > MAX_REMOTE_INGRESS_REQUEST_BYTES
        ):
            raise ValueError("compatibility request body is invalid")
        if not isinstance(self.peer_host, str) or not self.peer_host:
            raise ValueError("compatibility peer host is invalid")
        object.__setattr__(self, "method", method)
        object.__setattr__(self, "headers", MappingProxyType(headers))


class OpenAICompatibleHttpAdapter:
    """Authenticate and translate the supported OpenAI-compatible subset."""

    def __init__(
        self,
        registry: ApplicationServiceRegistry,
        authority: RemoteIngressAuthority,
        bind_policy: RemoteIngressBindPolicy,
    ) -> None:
        if not isinstance(registry, ApplicationServiceRegistry):
            raise TypeError("registry must be ApplicationServiceRegistry")
        if not isinstance(authority, RemoteIngressAuthority):
            raise TypeError("authority must be RemoteIngressAuthority")
        if not isinstance(bind_policy, RemoteIngressBindPolicy):
            raise TypeError("bind_policy must be RemoteIngressBindPolicy")
        self.registry = registry
        self.authority = authority
        self.bind_policy = bind_policy

    def request_body_limit(self, method: str, path: str) -> int:
        method = str(method or "").upper()
        if path == OPENAI_COMPATIBILITY_MODELS_PATH:
            return 0 if method == "GET" else MAX_OPENAI_COMPATIBILITY_BODY_BYTES
        if path == OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH:
            if method != "POST":
                return 0
            definition = self.registry.definition("models.inference")
            return min(
                MAX_OPENAI_COMPATIBILITY_BODY_BYTES,
                MAX_REMOTE_INGRESS_REQUEST_BYTES,
                MAX_OPENAI_COMPATIBILITY_BODY_BYTES
                if definition is None
                else definition.request_max_bytes,
            )
        return 0

    @staticmethod
    def allocate_transport_request_id() -> str:
        """Allocate one correlation identity before streamed headers commit."""

        return "req_" + secrets.token_hex(16)

    def handle(
        self,
        request: OpenAICompatibleHttpRequest,
        emit: Callable[[bytes], bool] | None = None,
        *,
        transport_request_id: str | None = None,
    ) -> ApplicationServiceHttpResponse:
        if not isinstance(request, OpenAICompatibleHttpRequest):
            raise TypeError("request must be OpenAICompatibleHttpRequest")
        if emit is not None and not callable(emit):
            raise TypeError("emit must be callable or null")
        admission: RemoteIngressAdmission | None = None
        transport_request_id = (
            self.allocate_transport_request_id()
            if transport_request_id is None
            else _transport_request_id(transport_request_id)
        )
        started_ns = time.monotonic_ns()
        status = 500
        outcome = "failed"
        try:
            admission = self._authorize(request, transport_request_id)
            context = ApplicationServiceContext(
                transport_request_id,
                admission.principal,
                deadline_monotonic_ns=admission.deadline_monotonic_ns,
                cancel_event=admission.cancel_event,
            )
            if request.query:
                raise OpenAICompatibilityError(
                    "unsupported_parameter",
                    "Compatibility routes do not accept query parameters",
                    status=400,
                )
            if request.path == OPENAI_COMPATIBILITY_MODELS_PATH:
                if request.method != "GET" or request.body:
                    raise OpenAICompatibilityError(
                        "method_not_allowed",
                        "The models collection accepts GET with no request body",
                        status=405,
                    )
                response = self._models(context, transport_request_id)
            else:
                if request.method != "POST":
                    raise OpenAICompatibilityError(
                        "method_not_allowed",
                        "Chat completions accept POST requests",
                        status=405,
                    )
                response = self._chat_completions(
                    context,
                    request,
                    transport_request_id,
                    emit,
                )
            status = response.status
            outcome = _outcome(status)
            return response
        except (
            BrokenPipeError,
            ConnectionAbortedError,
            ConnectionResetError,
        ):
            status = 499
            outcome = "disconnected"
            raise
        except OpenAICompatibilityError as exc:
            status = exc.status
            outcome = _outcome(status)
            return _error_response(
                status,
                exc.code,
                exc.message,
                request_id=transport_request_id,
                param=exc.param,
            )
        except RemoteIngressError as exc:
            status = exc.status
            outcome = _outcome(status)
            return _error_response(
                status,
                exc.code,
                exc.message,
                request_id=transport_request_id,
            )
        except (BoundedJsonError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
            status = 400
            outcome = "rejected"
            return _error_response(
                status,
                "invalid_request",
                "The compatibility request is malformed",
                request_id=transport_request_id,
            )
        except Exception:
            status = 500
            outcome = "failed"
            return _error_response(
                status,
                "internal_error",
                "Compatibility request processing failed",
                request_id=transport_request_id,
            )
        finally:
            if admission is not None:
                self.authority.release(
                    admission,
                    outcome=outcome,
                    status=status,
                    duration_ms=(time.monotonic_ns() - started_ns) / 1_000_000,
                )

    def _authorize(
        self,
        request: OpenAICompatibleHttpRequest,
        transport_request_id: str,
    ) -> RemoteIngressAdmission:
        if not self.bind_policy.request_is_secure(
            peer_host=request.peer_host,
            headers={_title_header(name): value for name, value in request.headers.items()},
        ):
            raise RemoteIngressError(
                "ingress.transport_required",
                "A protected ingress transport is required",
                status=403,
            )
        timeout_ms: int | None = None
        raw_timeout = request.headers.get("x-agent-rocko-timeout-ms")
        if raw_timeout is not None:
            try:
                timeout_ms = int(raw_timeout, 10)
            except ValueError as exc:
                raise RemoteIngressError(
                    "ingress.timeout_invalid",
                    "Request timeout is outside policy",
                    status=400,
                ) from exc
        return self.authority.authorize(
            authorization=request.headers.get("authorization", ""),
            request_id=transport_request_id,
            request_timestamp_ns=max(time.time_ns(), 1),
            method=request.method,
            path=request.path,
            body_sha256=hashlib.sha256(request.body).hexdigest(),
            request_bytes=len(request.body),
            timeout_ms=timeout_ms,
        )

    def _models(
        self,
        context: ApplicationServiceContext,
        transport_request_id: str,
    ) -> ApplicationServiceHttpResponse:
        rejected = self.registry.preflight("models.catalog", context, {})
        if rejected is not None:
            return _service_error(rejected, request_id=transport_request_id)
        result = self.registry.invoke("models.catalog", context, {})
        if not result.ok:
            return _service_error(result, request_id=transport_request_id)
        raw_models = None if result.result is None else result.result.get("models")
        if (
            isinstance(raw_models, (str, bytes, bytearray))
            or not isinstance(raw_models, Sequence)
            or len(raw_models) > MAX_OPENAI_COMPATIBILITY_MODELS
        ):
            raise OpenAICompatibilityError(
                "model_catalog_unavailable",
                "The model catalog is unavailable",
                status=503,
            )
        models = []
        for raw_model in raw_models:
            if not isinstance(raw_model, Mapping):
                raise OpenAICompatibilityError(
                    "model_catalog_unavailable",
                    "The model catalog is unavailable",
                    status=503,
                )
            model_id = _bounded_text(raw_model.get("id"), "model id", maximum=512)
            models.append(
                {
                    "id": model_id,
                    "object": "model",
                    "created": _nonnegative_integer(raw_model.get("created", 0), "created"),
                    "owned_by": "agent-rocko",
                }
            )
        models.sort(key=lambda item: item["id"])
        if len({item["id"] for item in models}) != len(models):
            raise OpenAICompatibilityError(
                "model_catalog_unavailable",
                "The model catalog is not unique",
                status=503,
            )
        return _json_response(
            200,
            {"object": "list", "data": models},
            request_id=transport_request_id,
        )

    def _chat_completions(
        self,
        context: ApplicationServiceContext,
        request: OpenAICompatibleHttpRequest,
        transport_request_id: str,
        emit: Callable[[bytes], bool] | None,
    ) -> ApplicationServiceHttpResponse:
        raw_payload = loads_bounded_json(
            request.body,
            max_bytes=self.request_body_limit(request.method, request.path),
        )
        if not isinstance(raw_payload, Mapping):
            raise OpenAICompatibilityError(
                "invalid_request",
                "The request body must be a JSON object",
                status=400,
            )
        payload, selected_model, include_usage = _inference_payload(
            raw_payload,
            request.headers,
            principal_id=context.principal.principal_id,
        )
        served_model = self._require_catalog_model(context, selected_model)
        _validate_provider_request_size(payload, served_model=served_model)
        rejected = self.registry.preflight("models.inference", context, payload)
        if rejected is not None:
            return _service_error(rejected, request_id=transport_request_id)
        stream = bool(payload["stream"])
        if stream and emit is None:
            raise OpenAICompatibilityError(
                "stream_transport_unavailable",
                "Streaming transport is unavailable",
                status=503,
            )
        if not stream:
            result = self.registry.invoke("models.inference", context, payload)
            if not result.ok:
                return _service_error(result, request_id=transport_request_id)
            completion = _completion(result, selected_model)
            return _json_response(
                200,
                completion,
                request_id=transport_request_id,
            )

        if emit is None:
            raise OpenAICompatibilityError(
                "stream_transport_unavailable",
                "Streaming transport is unavailable",
                status=503,
            )
        disconnected = False
        emitted_events = 0
        emitted_content = False
        emitted_content_sha256 = hashlib.sha256()
        completion_id = _completion_id(str(payload["request_id"]))
        created = int(time.time())

        def deliver(event: ApplicationServiceStreamEvent) -> bool:
            nonlocal disconnected, emitted_events, emitted_content
            data = event.data
            delta_text = data.get("delta", "")
            if not isinstance(delta_text, str):
                delta_text = ""
            delta: dict[str, Any] = {}
            if emitted_events == 0:
                delta["role"] = "assistant"
            if delta_text:
                delta["content"] = delta_text
                emitted_content = True
                emitted_content_sha256.update(delta_text.encode("utf-8"))
            chunk = _stream_chunk(
                completion_id,
                created,
                selected_model,
                delta=delta,
                finish_reason=None,
            )
            accepted = emit(_sse_json(chunk))
            if not accepted:
                disconnected = True
                context.cancel_event.set() if context.cancel_event is not None else None
                return False
            emitted_events += 1
            return True

        result = self.registry.stream("models.inference", context, payload, deliver)
        if disconnected:
            raise ConnectionResetError("OpenAI-compatible stream disconnected")
        if not result.ok:
            if emitted_events:
                _emit_required(
                    emit,
                    _sse_json(
                        _error_payload(
                            result.status,
                            result.error_code or "model_request_failed",
                            result.error_message or "Model request failed",
                        )
                    ),
                )
                _emit_required(emit, b"data: [DONE]\n\n")
                raise OpenAICompatibilityError(
                    result.error_code or "model_request_failed",
                    result.error_message or "Model request failed",
                    status=result.status,
                )
            return _service_error(result, request_id=transport_request_id)
        try:
            model_result = _model_result(result)
            final_content = model_result.get("content")
            if not isinstance(final_content, str):
                raise OpenAICompatibilityError(
                    "model_response_invalid", "Model content is invalid", status=502
                )
            tool_calls = _openai_tool_calls(
                model_result.get("tool_calls"), include_index=True
            )
            finish_reason = _finish_reason(
                model_result.get("finish_reason"),
                has_tool_calls=bool(tool_calls),
            )
            usage = _usage(model_result.get("usage")) if include_usage else None
        except OpenAICompatibilityError as exc:
            if emitted_events:
                _emit_required(
                    emit,
                    _sse_json(_error_payload(exc.status, exc.code, exc.message)),
                )
                _emit_required(emit, b"data: [DONE]\n\n")
            raise
        response_model = selected_model
        if emitted_content and not secrets.compare_digest(
            emitted_content_sha256.digest(),
            hashlib.sha256(final_content.encode("utf-8")).digest(),
        ):
            _emit_required(
                emit,
                _sse_json(
                    _error_payload(
                        502,
                        "model_stream_mismatch",
                        "Streamed model content did not match the terminal result",
                    )
                ),
            )
            _emit_required(emit, b"data: [DONE]\n\n")
            raise OpenAICompatibilityError(
                "model_stream_mismatch",
                "Streamed model content did not match the terminal result",
                status=502,
            )
        if emitted_events == 0 or (not emitted_content and final_content):
            parts = list(_text_deltas(final_content)) or [""]
            for part in parts:
                delta = {"role": "assistant"} if emitted_events == 0 else {}
                if part:
                    delta["content"] = part
                _emit_required(
                    emit,
                    _sse_json(
                        _stream_chunk(
                            completion_id,
                            created,
                            response_model,
                            delta=delta,
                            finish_reason=None,
                        )
                    ),
                )
                emitted_events += 1
        if tool_calls:
            _emit_required(
                emit,
                _sse_json(
                    _stream_chunk(
                        completion_id,
                        created,
                        response_model,
                        delta={"tool_calls": tool_calls},
                        finish_reason=None,
                    )
                ),
            )
        _emit_required(
            emit,
            _sse_json(
                _stream_chunk(
                    completion_id,
                    created,
                    response_model,
                    delta={},
                    finish_reason=finish_reason,
                )
            ),
        )
        if include_usage:
            _emit_required(
                emit,
                _sse_json(
                    {
                        "id": completion_id,
                        "object": "chat.completion.chunk",
                        "created": created,
                        "model": response_model,
                        "choices": [],
                        "usage": usage,
                    }
                ),
            )
        _emit_required(emit, b"data: [DONE]\n\n")
        return ApplicationServiceHttpResponse(
            200,
            {
                "Cache-Control": "no-store",
                "Content-Type": "text/event-stream; charset=utf-8",
                "X-Accel-Buffering": "no",
                "X-Request-Id": transport_request_id,
            },
            b"",
        )

    def _require_catalog_model(
        self,
        context: ApplicationServiceContext,
        selected_model: str,
    ) -> str:
        result = self.registry.invoke("models.catalog", context, {})
        if not result.ok:
            raise OpenAICompatibilityError(
                result.error_code or "model_catalog_unavailable",
                result.error_message or "The model catalog is unavailable",
                status=result.status,
            )
        raw_models = None if result.result is None else result.result.get("models")
        if (
            isinstance(raw_models, (str, bytes, bytearray))
            or not isinstance(raw_models, Sequence)
            or len(raw_models) > MAX_OPENAI_COMPATIBILITY_MODELS
        ):
            raise OpenAICompatibilityError(
                "model_catalog_unavailable",
                "The model catalog is unavailable",
                status=503,
            )
        matches = [
            item
            for item in raw_models
            if isinstance(item, Mapping) and item.get("id") == selected_model
        ]
        if not matches:
            raise OpenAICompatibilityError(
                "model_not_found",
                "Select an exact model identifier returned by GET /v1/models",
                status=404,
                param="model",
            )
        if len(matches) != 1:
            raise OpenAICompatibilityError(
                "model_catalog_unavailable",
                "The model catalog is not unique",
                status=503,
            )
        served_model = matches[0].get("served_model")
        if (
            not isinstance(served_model, str)
            or not served_model
            or len(served_model.encode("utf-8")) > 512
        ):
            raise OpenAICompatibilityError(
                "model_catalog_unavailable",
                "The selected model catalog entry is invalid",
                status=503,
            )
        return served_model


def _inference_payload(
    raw: Mapping[str, Any],
    headers: Mapping[str, str],
    *,
    principal_id: str,
) -> tuple[dict[str, Any], str, bool]:
    unexpected = sorted(set(raw) - _CHAT_FIELDS)
    if unexpected:
        raise OpenAICompatibilityError(
            "unsupported_parameter",
            "Unsupported chat-completion fields: " + ", ".join(unexpected),
            status=400,
            param=unexpected[0],
        )
    model = _bounded_text(raw.get("model"), "model", maximum=512)
    messages = _messages(raw.get("messages"))
    maximum = _maximum_tokens(raw)
    temperature = raw.get("temperature", 1.0)
    if (
        isinstance(temperature, bool)
        or not isinstance(temperature, (int, float))
        or not 0 <= float(temperature) <= 2
    ):
        raise OpenAICompatibilityError(
            "invalid_parameter", "temperature must be between 0 and 2", status=400, param="temperature"
        )
    stream = raw.get("stream", False)
    if not isinstance(stream, bool):
        raise OpenAICompatibilityError(
            "invalid_parameter", "stream must be boolean", status=400, param="stream"
        )
    choices = raw.get("n", 1)
    if isinstance(choices, bool) or not isinstance(choices, int) or choices != 1:
        raise OpenAICompatibilityError(
            "unsupported_parameter", "Only n=1 is supported", status=400, param="n"
        )
    tool_choice = raw.get("tool_choice", "auto")
    if tool_choice != "auto":
        raise OpenAICompatibilityError(
            "unsupported_parameter",
            "Only automatic tool selection is supported",
            status=400,
            param="tool_choice",
        )
    require_json_object = _response_format(raw.get("response_format"))
    tools = _tools(raw.get("tools", ()))
    if not tools and any(
        message.get("tool_calls") or message["role"] == "tool"
        for message in messages
    ):
        raise OpenAICompatibilityError(
            "invalid_parameter",
            "Tool transcript messages require tool definitions",
            status=400,
            param="tools",
        )
    include_usage = _stream_options(raw.get("stream_options"), stream=stream)
    stable_request, session_id = _completion_identity(
        raw,
        headers,
        principal_id=principal_id,
    )
    payload: dict[str, Any] = {
        "action": "invoke",
        "session_id": session_id,
        "request_id": stable_request,
        "messages": messages,
        "max_output_tokens": maximum,
        "temperature": float(temperature),
        "require_json_object": require_json_object,
        "tools": tools,
        "stream": stream,
    }
    if model == OPENAI_COMPATIBILITY_CANONICAL_MODEL:
        return payload, model, include_usage
    payload["route_ref"] = model
    return payload, model, include_usage


def _validate_provider_request_size(
    payload: Mapping[str, Any],
    *,
    served_model: str,
) -> None:
    """Enforce the exact downstream provider-wire bound before dispatch."""

    provider_messages: list[dict[str, Any]] = []
    for raw_message in payload["messages"]:
        message = {
            "role": raw_message["role"],
            "content": raw_message["content"],
        }
        raw_calls = raw_message.get("tool_calls", ())
        if raw_calls:
            message["tool_calls"] = [
                {
                    "id": raw_call["call_id"],
                    "type": "function",
                    "function": {
                        "name": raw_call["name"],
                        "arguments": json.dumps(
                            dict(raw_call["arguments"]),
                            ensure_ascii=False,
                            allow_nan=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        ),
                    },
                }
                for raw_call in raw_calls
            ]
        if "tool_call_id" in raw_message:
            message["tool_call_id"] = raw_message["tool_call_id"]
        provider_messages.append(message)

    provider_payload: dict[str, Any] = {
        "model": served_model,
        "messages": provider_messages,
        "max_tokens": payload["max_output_tokens"],
        "temperature": payload["temperature"],
        "stream": payload["stream"],
    }
    if payload["require_json_object"]:
        provider_payload["response_format"] = {"type": "json_object"}
    if payload["tools"]:
        provider_payload["tools"] = [
            {"type": "function", "function": dict(tool)}
            for tool in payload["tools"]
        ]
    encoded = json.dumps(
        provider_payload,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > MAX_MODEL_REQUEST_BYTES:
        raise OpenAICompatibilityError(
            "request_too_large",
            "The normalized model request exceeds the provider limit",
            status=413,
        )


def _messages(value: Any) -> list[dict[str, Any]]:
    if (
        isinstance(value, (str, bytes, bytearray))
        or not isinstance(value, Sequence)
        or not value
        or len(value) > 256
    ):
        raise OpenAICompatibilityError(
            "invalid_parameter", "messages must be a bounded non-empty array", status=400, param="messages"
        )
    result = []
    for index, raw_message in enumerate(value):
        if not isinstance(raw_message, Mapping):
            raise OpenAICompatibilityError(
                "invalid_parameter", "Each message must be an object", status=400, param=f"messages.{index}"
            )
        unexpected = sorted(set(raw_message) - _MESSAGE_FIELDS)
        if unexpected:
            raise OpenAICompatibilityError(
                "unsupported_parameter",
                "Unsupported message fields: " + ", ".join(unexpected),
                status=400,
                param=f"messages.{index}.{unexpected[0]}",
            )
        role = raw_message.get("role")
        if role not in {"system", "user", "assistant", "tool"}:
            raise OpenAICompatibilityError(
                "invalid_parameter", "Message role is unsupported", status=400, param=f"messages.{index}.role"
            )
        tool_calls = _input_tool_calls(raw_message.get("tool_calls"), index=index)
        content = _message_content(raw_message.get("content"), allow_empty=bool(tool_calls))
        message: dict[str, Any] = {"role": role, "content": content}
        if tool_calls:
            if role != "assistant":
                raise OpenAICompatibilityError(
                    "invalid_parameter", "Only assistant messages may contain tool_calls", status=400, param=f"messages.{index}.tool_calls"
                )
            message["tool_calls"] = tool_calls
        tool_call_id = raw_message.get("tool_call_id")
        if role == "tool":
            message["tool_call_id"] = _bounded_text(
                tool_call_id, "tool_call_id", maximum=192
            )
        elif tool_call_id is not None:
            raise OpenAICompatibilityError(
                "invalid_parameter", "tool_call_id is valid only for tool messages", status=400, param=f"messages.{index}.tool_call_id"
            )
        result.append(message)
    return result


def _message_content(value: Any, *, allow_empty: bool) -> str:
    if value is None and allow_empty:
        return ""
    if isinstance(value, str):
        if (not value and not allow_empty) or len(value) > 256 * 1024:
            raise OpenAICompatibilityError(
                "invalid_parameter", "Message content must be bounded text", status=400, param="messages.content"
            )
        return value
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        raise OpenAICompatibilityError(
            "unsupported_parameter",
            "Only string message content is supported",
            status=400,
            param="messages.content",
        )
    raise OpenAICompatibilityError(
        "invalid_parameter", "Message content must be text", status=400, param="messages.content"
    )


def _tools(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise OpenAICompatibilityError(
            "invalid_parameter", "tools must be an array", status=400, param="tools"
        )
    if len(value) > 128:
        raise OpenAICompatibilityError(
            "invalid_parameter", "tools exceeds its bound", status=400, param="tools"
        )
    result = []
    for index, raw_tool in enumerate(value):
        if not isinstance(raw_tool, Mapping) or set(raw_tool) != {"type", "function"}:
            raise OpenAICompatibilityError(
                "unsupported_parameter", "Only function tools are supported", status=400, param=f"tools.{index}"
            )
        if raw_tool.get("type") != "function" or not isinstance(raw_tool.get("function"), Mapping):
            raise OpenAICompatibilityError(
                "invalid_parameter", "Function tool definition is invalid", status=400, param=f"tools.{index}"
            )
        function = raw_tool["function"]
        if set(function) - {"name", "description", "parameters", "strict"}:
            raise OpenAICompatibilityError(
                "unsupported_parameter", "Function tool contains unsupported fields", status=400, param=f"tools.{index}.function"
            )
        if "strict" in function and function["strict"] is not False:
            raise OpenAICompatibilityError(
                "unsupported_parameter", "Strict tool schemas are not supported", status=400, param=f"tools.{index}.function.strict"
            )
        name = _bounded_text(function.get("name"), "tool name", maximum=128)
        description = function.get("description")
        if description is None:
            description = f"Function {name}"
        try:
            definition = ModelToolDefinition(
                name,
                _bounded_text(description, "tool description", maximum=4096),
                function.get("parameters"),
            )
        except (TypeError, ValueError):
            raise OpenAICompatibilityError(
                "invalid_parameter",
                "Function tool definition is invalid",
                status=400,
                param=f"tools.{index}.function",
            ) from None
        result.append(definition.as_dict())
    return result


def _input_tool_calls(value: Any, *, index: int) -> list[dict[str, Any]]:
    if value is None:
        return []
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise OpenAICompatibilityError(
            "invalid_parameter", "tool_calls must be an array", status=400, param=f"messages.{index}.tool_calls"
        )
    if len(value) > MAX_MODEL_TOOL_CALLS:
        raise OpenAICompatibilityError(
            "invalid_parameter",
            "tool_calls exceeds its bound",
            status=400,
            param=f"messages.{index}.tool_calls",
        )
    calls = []
    for call_index, raw_call in enumerate(value):
        if not isinstance(raw_call, Mapping) or set(raw_call) != {"id", "type", "function"}:
            raise OpenAICompatibilityError(
                "invalid_parameter", "Tool call is invalid", status=400, param=f"messages.{index}.tool_calls.{call_index}"
            )
        function = raw_call.get("function")
        if raw_call.get("type") != "function" or not isinstance(function, Mapping) or set(function) != {"name", "arguments"}:
            raise OpenAICompatibilityError(
                "invalid_parameter", "Function tool call is invalid", status=400, param=f"messages.{index}.tool_calls.{call_index}"
            )
        arguments = loads_bounded_json(function.get("arguments"), max_bytes=256 * 1024)
        if not isinstance(arguments, Mapping):
            raise OpenAICompatibilityError(
                "invalid_parameter", "Tool arguments must decode to an object", status=400, param=f"messages.{index}.tool_calls.{call_index}.function.arguments"
            )
        try:
            call = ModelToolCall(
                _bounded_text(raw_call.get("id"), "tool call id", maximum=192),
                _bounded_text(function.get("name"), "tool name", maximum=128),
                dict(arguments),
            )
        except (TypeError, ValueError):
            raise OpenAICompatibilityError(
                "invalid_parameter",
                "Function tool call is invalid",
                status=400,
                param=f"messages.{index}.tool_calls.{call_index}",
            ) from None
        calls.append(call.as_dict())
    return calls


def _maximum_tokens(raw: Mapping[str, Any]) -> int:
    present = [name for name in ("max_completion_tokens", "max_tokens") if name in raw]
    if len(present) > 1:
        raise OpenAICompatibilityError(
            "invalid_parameter", "Specify only one output-token limit", status=400, param=present[0]
        )
    value = 2048 if not present else raw[present[0]]
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 32_768:
        raise OpenAICompatibilityError(
            "invalid_parameter", "Output-token limit must be between 1 and 32768", status=400, param=present[0] if present else "max_completion_tokens"
        )
    return value


def _response_format(value: Any) -> bool:
    if value is None:
        return False
    if not isinstance(value, Mapping) or set(value) != {"type"}:
        raise OpenAICompatibilityError(
            "unsupported_parameter", "response_format is unsupported", status=400, param="response_format"
        )
    kind = value.get("type")
    if kind == "text":
        return False
    if kind == "json_object":
        return True
    raise OpenAICompatibilityError(
        "unsupported_parameter", "Only text and json_object response formats are supported", status=400, param="response_format.type"
    )


def _stream_options(value: Any, *, stream: bool) -> bool:
    if value is None:
        return False
    if not stream or not isinstance(value, Mapping) or set(value) != {"include_usage"} or not isinstance(value.get("include_usage"), bool):
        raise OpenAICompatibilityError(
            "invalid_parameter", "stream_options requires stream=true and include_usage boolean", status=400, param="stream_options"
        )
    return bool(value["include_usage"])


def _completion_identity(
    raw: Mapping[str, Any],
    headers: Mapping[str, str],
    *,
    principal_id: str,
) -> tuple[str, str]:
    for field in ("idempotency_key",):
        value = raw.get(field)
        if value is not None and (
            not isinstance(value, str)
            or not value
            or len(value.encode("utf-8")) > 1024
        ):
            raise OpenAICompatibilityError(
                "invalid_parameter",
                f"{field} must be bounded text",
                status=400,
                param=field,
            )
    for header in ("idempotency-key", "x-client-request-id"):
        value = headers.get(header)
        if value is not None and (
            not value or len(value.encode("utf-8")) > 1024
        ):
            raise OpenAICompatibilityError(
                "invalid_header",
                f"{header} must be bounded text",
                status=400,
                param=header,
            )
    session_header = headers.get("x-agent-rocko-session-id")
    if session_header is not None and (
        not session_header or len(session_header.encode("utf-8")) > 1024
    ):
        raise OpenAICompatibilityError(
            "invalid_header",
            "x-agent-rocko-session-id must be bounded text",
            status=400,
            param="x-agent-rocko-session-id",
        )
    candidates = [
        value
        for value in (
            headers.get("idempotency-key"),
            headers.get("x-client-request-id"),
            raw.get("idempotency_key"),
        )
        if isinstance(value, str) and value
    ]
    if len(set(candidates)) > 1:
        raise OpenAICompatibilityError(
            "idempotency_identity_conflict",
            "Idempotency-Key, X-Client-Request-Id, and body idempotency_key must agree when combined",
            status=400,
            param="idempotency_key",
        )
    logical_id = candidates[0] if candidates else secrets.token_hex(32)
    session_partition = session_header or "default"
    material = (
        f"openai-chat-completion-v1\0{principal_id}\0"
        f"{session_partition}\0{logical_id}"
    ).encode("utf-8")
    digest = hashlib.sha256(material).hexdigest()
    return "oai-" + digest, "openai-session-" + digest


def _completion(result: ApplicationServiceResult, selected_model: str) -> dict[str, Any]:
    model_result = _model_result(result)
    tool_calls = _openai_tool_calls(model_result.get("tool_calls"))
    content = model_result.get("content")
    if not isinstance(content, str):
        raise OpenAICompatibilityError(
            "model_response_invalid", "Model content is invalid", status=502
        )
    message: dict[str, Any] = {
        "role": "assistant",
        "content": content,
    }
    if tool_calls:
        message["tool_calls"] = tool_calls
    finish_reason = _finish_reason(
        model_result.get("finish_reason"), has_tool_calls=bool(tool_calls)
    )
    response_model = selected_model
    started_at_ns = model_result.get("started_at_ns")
    created = (
        started_at_ns // 1_000_000_000
        if isinstance(started_at_ns, int) and not isinstance(started_at_ns, bool)
        else int(time.time())
    )
    request_id = _bounded_text(model_result.get("request_id", result.request_id), "request_id", maximum=256)
    completion = {
        "id": _completion_id(request_id),
        "object": "chat.completion",
        "created": max(created, 0),
        "model": response_model,
        "choices": [
            {
                "index": 0,
                "message": message,
                "logprobs": None,
                "finish_reason": finish_reason,
            }
        ],
    }
    usage = _usage(model_result.get("usage"))
    if usage is not None:
        completion["usage"] = usage
    return completion


def _model_result(result: ApplicationServiceResult) -> Mapping[str, Any]:
    envelope = result.result
    if not isinstance(envelope, Mapping):
        raise OpenAICompatibilityError(
            "model_response_invalid", "The model response is invalid", status=502
        )
    model_result = envelope.get("result")
    if not isinstance(model_result, Mapping) or not _MODEL_RESULT_FIELDS.issubset(model_result):
        raise OpenAICompatibilityError(
            "model_response_invalid", "The model response is invalid", status=502
        )
    return model_result


def _openai_tool_calls(
    value: Any,
    *,
    include_index: bool = False,
) -> list[dict[str, Any]]:
    if value is None:
        return []
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise OpenAICompatibilityError(
            "model_response_invalid", "Model tool calls are invalid", status=502
        )
    if len(value) > MAX_MODEL_TOOL_CALLS:
        raise OpenAICompatibilityError(
            "model_response_invalid", "Model tool calls exceed their bound", status=502
        )
    result = []
    for index, raw_call in enumerate(value):
        if not isinstance(raw_call, Mapping):
            raise OpenAICompatibilityError(
                "model_response_invalid", "Model tool calls are invalid", status=502
            )
        arguments = raw_call.get("arguments")
        if not isinstance(arguments, Mapping):
            raise OpenAICompatibilityError(
                "model_response_invalid", "Model tool arguments are invalid", status=502
            )
        encoded_arguments = json.dumps(
            thaw_json_value(arguments),
            ensure_ascii=True,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        if len(encoded_arguments) > 262_144:
            raise OpenAICompatibilityError(
                "model_response_invalid", "Model tool arguments exceed their bound", status=502
            )
        call = {
            "id": _bounded_text(
                raw_call.get("call_id"), "tool call id", maximum=192
            ),
            "type": "function",
            "function": {
                "name": _bounded_text(
                    raw_call.get("name"), "tool name", maximum=128
                ),
                "arguments": encoded_arguments,
            },
        }
        if include_index:
            call["index"] = index
        result.append(call)
    return result


def _usage(value: Any) -> dict[str, int] | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise OpenAICompatibilityError(
            "model_response_invalid", "Model usage is invalid", status=502
        )
    prompt = _nonnegative_integer(value.get("prompt_tokens"), "prompt_tokens")
    completion = _nonnegative_integer(value.get("completion_tokens"), "completion_tokens")
    total = _nonnegative_integer(value.get("total_tokens"), "total_tokens")
    if total < prompt + completion:
        raise OpenAICompatibilityError(
            "model_response_invalid",
            "Model usage total cannot be below prompt plus completion tokens",
            status=502,
        )
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
    }


def _finish_reason(value: Any, *, has_tool_calls: bool) -> str:
    if has_tool_calls:
        if value in {"tool_calls", "function_call"}:
            return "tool_calls"
        raise OpenAICompatibilityError(
            "model_response_invalid",
            "Model finish reason does not match its tool calls",
            status=502,
        )
    if value in {"stop", "end_turn", "completed"}:
        return "stop"
    if value in {"length", "max_tokens", "max_output_tokens"}:
        return "length"
    if value == "content_filter":
        return "content_filter"
    raise OpenAICompatibilityError(
        "model_response_invalid",
        "Model finish reason is invalid",
        status=502,
    )


def _text_deltas(value: str):
    for start in range(0, len(value), MAX_OPENAI_COMPATIBILITY_STREAM_DELTA_CHARS):
        yield value[start : start + MAX_OPENAI_COMPATIBILITY_STREAM_DELTA_CHARS]


def _stream_chunk(
    completion_id: str,
    created: int,
    model: str,
    *,
    delta: Mapping[str, Any],
    finish_reason: str | None,
) -> dict[str, Any]:
    return {
        "id": completion_id,
        "object": "chat.completion.chunk",
        "created": created,
        "model": model,
        "choices": [
            {
                "index": 0,
                "delta": dict(delta),
                "logprobs": None,
                "finish_reason": finish_reason,
            }
        ],
    }


def _service_error(
    result: ApplicationServiceResult,
    *,
    request_id: str,
) -> ApplicationServiceHttpResponse:
    return _error_response(
        result.status,
        result.error_code or "model_request_failed",
        result.error_message or "Model request failed",
        request_id=request_id,
    )


def _error_response(
    status: int,
    code: str,
    message: str,
    *,
    request_id: str,
    param: str | None = None,
) -> ApplicationServiceHttpResponse:
    return _json_response(
        status,
        _error_payload(status, code, message, param=param),
        request_id=request_id,
    )


def _error_payload(
    status: int,
    code: str,
    message: str,
    *,
    param: str | None = None,
) -> dict[str, Any]:
    if status == 401:
        error_type = "authentication_error"
    elif status == 403:
        error_type = "permission_error"
    elif status == 429:
        error_type = "rate_limit_error"
    elif status >= 500:
        error_type = "server_error"
    else:
        error_type = "invalid_request_error"
    return {
        "error": {
            "message": message,
            "type": error_type,
            "param": param,
            "code": code,
        }
    }


def _json_response(
    status: int,
    value: Mapping[str, Any],
    *,
    request_id: str,
) -> ApplicationServiceHttpResponse:
    body = json.dumps(
        dict(value),
        ensure_ascii=True,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    headers = {
        "Cache-Control": "no-store",
        "Content-Type": "application/json; charset=utf-8",
        "X-Request-Id": request_id,
    }
    if status == 401:
        headers["WWW-Authenticate"] = 'Bearer realm="Agent Rocko", charset="UTF-8"'
    return ApplicationServiceHttpResponse(status, headers, body)


def _sse_json(value: Mapping[str, Any]) -> bytes:
    return b"data: " + json.dumps(
        dict(value),
        ensure_ascii=True,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8") + b"\n\n"


def _emit_required(emit: Callable[[bytes], bool], chunk: bytes) -> None:
    if not emit(chunk):
        raise ConnectionResetError("OpenAI-compatible stream disconnected")


def _completion_id(request_id: str) -> str:
    return "chatcmpl-" + hashlib.sha256(request_id.encode("utf-8")).hexdigest()[:32]


def _bounded_text(value: Any, name: str, *, maximum: int) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value.encode("utf-8")) > maximum
    ):
        raise OpenAICompatibilityError(
            "invalid_parameter", f"{name} must be bounded text", status=400, param=name
        )
    return value


def _transport_request_id(value: Any) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 36
        or not value.startswith("req_")
        or any(character not in "0123456789abcdef" for character in value[4:])
    ):
        raise ValueError("compatibility transport request id is invalid")
    return value


def _nonnegative_integer(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise OpenAICompatibilityError(
            "model_response_invalid", f"{name} is invalid", status=502
        )
    return value


def _title_header(name: str) -> str:
    return "-".join(part.capitalize() for part in name.split("-"))


def _outcome(status: int) -> str:
    if 200 <= status < 300:
        return "completed"
    return "rejected" if status < 500 else "failed"


__all__ = [
    "MAX_OPENAI_COMPATIBILITY_BODY_BYTES",
    "OPENAI_COMPATIBILITY_CANONICAL_MODEL",
    "OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH",
    "OPENAI_COMPATIBILITY_MODELS_PATH",
    "OPENAI_COMPATIBILITY_PATHS",
    "OpenAICompatibilityError",
    "OpenAICompatibleHttpAdapter",
    "OpenAICompatibleHttpRequest",
]
