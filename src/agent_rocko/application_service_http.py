"""Versioned HTTP projection over the shared Agent Rocko service registry."""

from __future__ import annotations

import hashlib
import json
import ssl
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Iterator
from urllib.parse import parse_qs, unquote_to_bytes

from .application_services import (
    ApplicationServiceContext,
    ApplicationServiceRegistry,
    ApplicationServiceStreamEvent,
    HOST_OWNED_STREAMS,
)
from .bounded_json import BoundedJsonError, loads_bounded_json
from .remote_ingress import (
    MAX_REMOTE_INGRESS_REQUEST_BYTES,
    REMOTE_INGRESS_API_VERSION,
    RemoteIngressAdmission,
    RemoteIngressAuthority,
    RemoteIngressBindPolicy,
    RemoteIngressError,
)


APPLICATION_SERVICE_HTTP_SCHEMA_VERSION = 1
MAX_APPLICATION_SERVICE_QUERY_BYTES = 64 * 1024
MAX_APPLICATION_SERVICE_QUERY_FIELDS = 128
MAX_APPLICATION_SERVICE_HEADER_BYTES = 64 * 1024
MAX_APPLICATION_SERVICE_PATH_PARAMETER_BYTES = 1024
_SECURITY_HEADERS = (
    "authorization",
    "content-length",
    "content-type",
    "if-none-match",
    "idempotency-key",
    "range",
    "transfer-encoding",
    "x-agent-rocko-request-id",
    "x-agent-rocko-session-id",
    "x-agent-rocko-timestamp-ns",
    "x-agent-rocko-timeout-ms",
    "x-client-request-id",
    "x-forwarded-proto",
    "x-request-id",
    "x-agent-rocko-proxy-authorization",
)

# GET query strings have no native scalar types.  Keep the transport projection
# explicit so it never guesses a service payload type from a field name or value.
APPLICATION_SERVICE_QUERY_PARAMETER_TYPES: Mapping[tuple[str, str], str] = (
    MappingProxyType(
        {
            ("apps.read", "since_revision"): "integer",
            ("artifacts.content", "end_exclusive"): "integer",
            ("artifacts.content", "start"): "integer",
            ("artifacts.read", "expected_artifact_inventory_revision"): "integer",
            ("artifacts.read", "expected_curation_revision"): "integer",
            ("artifacts.read", "limit"): "integer",
            ("artifacts.read", "pinned"): "boolean",
            ("artifacts.read", "since"): "integer",
            ("capabilities.discover", "include_unavailable"): "boolean",
            ("canvases.read", "after_revision"): "integer",
            ("canvases.read", "include_deleted"): "boolean",
            ("canvases.read", "limit"): "integer",
            ("components.read", "component_ids"): "string_array",
            ("components.read", "confirm_expensive"): "boolean",
            ("contracts.read", "summary_only"): "boolean",
            ("logs.read", "correlation"): "object",
            ("logs.read", "allow_partial"): "boolean",
            ("logs.read", "include_archives"): "boolean",
            ("logs.read", "since_ns"): "integer",  # Source340a: the search's typed query fields.
            ("logs.read", "until_ns"): "integer",
            ("logs.read", "stores"): "string_array",
            ("logs.read", "include"): "string_array",
            ("logs.read", "failed"): "boolean",  # lf1
            ("logs.read", "last_minutes"): "integer",
            ("observability.read", "include_archives"): "boolean",
            ("observability.read", "correlation"): "object",
            ("observability.read", "after_sequence"): "integer",
            ("observability.read", "limit"): "integer",
            ("observability.read", "since_ns"): "integer",
            ("observability.read", "until_ns"): "integer",
            ("operations.read", "after_cursor"): "integer",
            ("operations.read", "limit"): "integer",
            ("orchestrators.read", "after_sequence"): "integer",
            ("orchestrators.read", "before_sequence"): "integer",
            ("orchestrators.read", "include_archived"): "boolean",
            ("orchestrators.read", "limit"): "integer",
            ("orchestrators.read", "offset"): "integer",
            ("orchestrators.read", "operation_ids"): "string_array",
            ("orchestrators.read", "start"): "boolean",
            ("orchestrators.read", "stops_only"): "boolean",
            ("product.state", "artifacts_limit"): "integer",
            ("product.state", "operations_limit"): "integer",
            ("product.state", "supplemental_limit"): "integer",
            ("product.state.supplemental", "limit"): "integer",
            ("resources.read", "after_sequence"): "integer",
            ("resources.read", "limit"): "integer",
            ("settings.read", "after_sequence"): "integer",
            ("settings.read", "limit"): "integer",
            ("settings.read", "scopes"): "string_array",
        }
    )
)


@dataclass(frozen=True)
class ApplicationServiceHttpRequest:
    method: str
    path: str
    query: str
    headers: Mapping[str, str]
    body: bytes
    peer_host: str

    def __post_init__(self) -> None:
        method = str(self.method or "").upper()
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            raise ValueError("HTTP request method is invalid")
        if (
            not isinstance(self.path, str)
            or not self.path.startswith("/api/")
            or len(self.path.encode("utf-8")) > 4096
        ):
            raise ValueError("HTTP request path is invalid")
        if (
            not isinstance(self.query, str)
            or len(self.query.encode("utf-8")) > MAX_APPLICATION_SERVICE_QUERY_BYTES
        ):
            raise ValueError("HTTP query is invalid")
        if not isinstance(self.headers, Mapping) or any(
            not isinstance(name, str) or not isinstance(value, str)
            for name, value in self.headers.items()
        ):
            raise TypeError("HTTP headers must be a string mapping")
        normalized = {
            name.strip().lower(): value.strip() for name, value in self.headers.items()
        }
        encoded_headers = sum(
            len(name.encode("utf-8")) + len(value.encode("utf-8")) + 4
            for name, value in normalized.items()
        )
        if encoded_headers > MAX_APPLICATION_SERVICE_HEADER_BYTES:
            raise ValueError("HTTP headers exceed their byte limit")
        if (
            not isinstance(self.body, bytes)
            or len(self.body) > MAX_REMOTE_INGRESS_REQUEST_BYTES
        ):
            raise ValueError("HTTP request body is invalid")
        if not isinstance(self.peer_host, str) or not self.peer_host:
            raise ValueError("HTTP peer host is invalid")
        object.__setattr__(self, "method", method)
        object.__setattr__(self, "headers", MappingProxyType(normalized))


class _ApplicationServiceHttpCompletion:
    """One-shot release boundary held until an HTTP transport finishes writing."""

    def __init__(
        self,
        callback: Callable[[int, str], None],
        *,
        default_status: int,
        default_outcome: str,
    ) -> None:
        self._callback = callback
        self._default_status = default_status
        self._default_outcome = default_outcome
        self._completed: tuple[int, str] | None = None
        self._lock = threading.Lock()

    @property
    def pending(self) -> bool:
        with self._lock:
            return self._completed is None

    def complete(
        self,
        status: int | None = None,
        outcome: str | None = None,
    ) -> bool:
        selected_status = self._default_status if status is None else status
        selected_outcome = self._default_outcome if outcome is None else outcome
        if (
            isinstance(selected_status, bool)
            or not isinstance(selected_status, int)
            or not 100 <= selected_status <= 599
        ):
            raise ValueError("HTTP completion status is invalid")
        if selected_outcome not in {
            "completed",
            "rejected",
            "failed",
            "disconnected",
        }:
            raise ValueError("HTTP completion outcome is invalid")
        selected = (selected_status, selected_outcome)
        with self._lock:
            if self._completed is not None:
                if self._completed != selected:
                    raise RuntimeError(
                        "HTTP response was already completed differently"
                    )
                return False
            self._callback(*selected)
            self._completed = selected
            return True


@dataclass(frozen=True)
class ApplicationServiceHttpResponse:
    status: int
    headers: Mapping[str, str]
    body: bytes
    _transport_completion: _ApplicationServiceHttpCompletion | None = field(
        default=None,
        compare=False,
        repr=False,
    )

    def __post_init__(self) -> None:
        if isinstance(self.status, bool) or not isinstance(self.status, int):
            raise TypeError("HTTP response status must be an integer")
        if not 100 <= self.status <= 599:
            raise ValueError("HTTP response status is invalid")
        if not isinstance(self.headers, Mapping) or any(
            not isinstance(name, str) or not isinstance(value, str)
            for name, value in self.headers.items()
        ):
            raise TypeError("HTTP response headers must be a string mapping")
        if not isinstance(self.body, bytes):
            raise TypeError("HTTP response body must be bytes")
        if self._transport_completion is not None and not isinstance(
            self._transport_completion,
            _ApplicationServiceHttpCompletion,
        ):
            raise TypeError("HTTP transport completion is invalid")
        object.__setattr__(self, "headers", MappingProxyType(dict(self.headers)))

    @property
    def transport_completion_pending(self) -> bool:
        return (
            self._transport_completion is not None
            and self._transport_completion.pending
        )

    def complete_transport(
        self,
        *,
        status: int | None = None,
        outcome: str | None = None,
    ) -> bool:
        if self._transport_completion is None:
            return False
        return self._transport_completion.complete(status, outcome)


@dataclass
class ApplicationServiceHttpAdmission:
    """Authorized native response with explicit transport completion accounting."""

    capability_id: str
    context: ApplicationServiceContext
    payload: Mapping[str, Any]
    response_status: int | None = None
    response_outcome: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.capability_id, str) or not self.capability_id:
            raise ValueError("HTTP admission capability_id is invalid")
        if not isinstance(self.context, ApplicationServiceContext):
            raise TypeError("HTTP admission context is invalid")
        if not isinstance(self.payload, Mapping):
            raise TypeError("HTTP admission payload is invalid")
        self.payload = MappingProxyType(dict(self.payload))

    def report_response(self, status: int, outcome: str) -> None:
        """Record the exact native response once, allowing identical retries."""

        if (
            isinstance(status, bool)
            or not isinstance(status, int)
            or not 100 <= status <= 599
        ):
            raise ValueError("native response status is invalid")
        if outcome not in {"completed", "rejected", "failed", "disconnected"}:
            raise ValueError("native response outcome is invalid")
        if self.response_status is not None and (
            self.response_status != status or self.response_outcome != outcome
        ):
            raise RuntimeError("native response was already reported differently")
        self.response_status = status
        self.response_outcome = outcome


class ApplicationServiceHttpAdapter:
    """Authenticate one v1 request and invoke the same registry as direct callers."""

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
        match = self.registry.resolve_route(method, path)
        if match is None:
            return 64 * 1024
        definition = self.registry.definition(match.capability_id)
        if definition is None:
            return 64 * 1024
        return min(definition.request_max_bytes, MAX_REMOTE_INGRESS_REQUEST_BYTES)

    @contextmanager
    def admit_native_response(
        self,
        request: ApplicationServiceHttpRequest,
        *,
        expected_capability_id: str,
    ) -> Iterator[ApplicationServiceHttpAdmission]:
        """Authorize a request whose response is streamed by the HTTP server.

        This is deliberately limited to an expected catalog capability.  The
        caller can report the exact native response before leaving the context;
        an unreported normal exit remains a compatible completed-200 response.
        Disconnects or response failures must escape so accounting stays honest.
        """

        if not isinstance(request, ApplicationServiceHttpRequest):
            raise TypeError("request must be an ApplicationServiceHttpRequest")
        if not isinstance(expected_capability_id, str) or not expected_capability_id:
            raise ValueError("expected_capability_id is invalid")
        request_id = request.headers.get("x-agent-rocko-request-id")
        ingress_admission: RemoteIngressAdmission | None = None
        native_admission: ApplicationServiceHttpAdmission | None = None
        disconnected = False
        started_ns = time.monotonic_ns()
        status = 500
        outcome = "failed"
        try:
            if not request.path.startswith(f"/api/{REMOTE_INGRESS_API_VERSION}/"):
                raise RemoteIngressError(
                    "ingress.version_invalid",
                    "API version is not supported",
                    status=404,
                )
            if not self.bind_policy.request_is_secure(
                peer_host=request.peer_host,
                headers=_title_headers(request.headers),
            ):
                raise RemoteIngressError(
                    "ingress.transport_required",
                    "A protected ingress transport is required",
                    status=403,
                )
            match = self.registry.resolve_route(request.method, request.path)
            if match is None or match.capability_id != expected_capability_id:
                raise RemoteIngressError(
                    "ingress.route_not_found",
                    "API route was not found",
                    status=404,
                )
            definition = self.registry.definition(match.capability_id)
            if definition is None:
                raise RemoteIngressError(
                    "ingress.route_not_found",
                    "API route was not found",
                    status=404,
                )
            if len(request.body) > definition.request_max_bytes:
                raise RemoteIngressError(
                    "ingress.request_too_large",
                    "Request exceeds the capability limit",
                    status=413,
                )
            request_id = _required_header(request.headers, "x-agent-rocko-request-id")
            timestamp_ns = _integer_header(
                request.headers,
                "x-agent-rocko-timestamp-ns",
                required=True,
            )
            timeout_ms = _integer_header(
                request.headers,
                "x-agent-rocko-timeout-ms",
                required=False,
            )
            ingress_admission = self.authority.authorize(
                authorization=request.headers.get("authorization", ""),
                request_id=request_id,
                request_timestamp_ns=timestamp_ns,
                method=request.method,
                path=request.path,
                body_sha256=hashlib.sha256(request.body).hexdigest(),
                request_bytes=len(request.body),
                timeout_ms=timeout_ms,
            )
            try:
                payload = application_service_http_payload(
                    request,
                    dict(match.parameters),
                    match.capability_id,
                )
            except (
                BoundedJsonError,
                UnicodeError,
                ValueError,
                TypeError,
                json.JSONDecodeError,
            ) as exc:
                raise RemoteIngressError(
                    "ingress.invalid_request",
                    "Request is malformed",
                    status=400,
                ) from exc
            context = ApplicationServiceContext(
                request_id,
                ingress_admission.principal,
                deadline_monotonic_ns=ingress_admission.deadline_monotonic_ns,
                cancel_event=ingress_admission.cancel_event,
            )
            rejected = self.registry.preflight(match.capability_id, context, payload)
            if rejected is not None:
                raise RemoteIngressError(
                    rejected.error_code or "capability.rejected",
                    rejected.error_message or "Capability request was rejected",
                    status=rejected.status,
                )
            native_admission = ApplicationServiceHttpAdmission(
                match.capability_id,
                context,
                payload,
            )
            yield native_admission
            if native_admission.response_status is None:
                native_admission.report_response(200, "completed")
            status = native_admission.response_status or 500
            outcome = native_admission.response_outcome or "failed"
        except GeneratorExit:
            disconnected = True
            status = 499
            outcome = "disconnected"
            raise
        except (
            BrokenPipeError,
            ConnectionResetError,
            ConnectionAbortedError,
            ssl.SSLEOFError,
        ):
            disconnected = True
            status = 499
            outcome = "disconnected"
            raise
        except RemoteIngressError as exc:
            status = exc.status
            outcome = "rejected" if status < 500 else "failed"
            raise
        finally:
            if (
                not disconnected
                and native_admission is not None
                and native_admission.response_status is not None
            ):
                status = native_admission.response_status
                outcome = native_admission.response_outcome or "failed"
            if ingress_admission is not None:
                self.authority.release(
                    ingress_admission,
                    outcome=outcome,
                    status=status,
                    duration_ms=(time.monotonic_ns() - started_ns) / 1_000_000,
                )

    def handle(
        self,
        request: ApplicationServiceHttpRequest,
        *,
        defer_completion: bool = False,
    ) -> ApplicationServiceHttpResponse:
        if not isinstance(request, ApplicationServiceHttpRequest):
            raise TypeError("request must be ApplicationServiceHttpRequest")
        if not isinstance(defer_completion, bool):
            raise TypeError("defer_completion must be boolean")
        request_id = request.headers.get("x-agent-rocko-request-id")
        admission: RemoteIngressAdmission | None = None
        started_ns = time.monotonic_ns()
        status = 500
        outcome = "failed"
        error_code: str | None = None
        service_handled = False
        response: ApplicationServiceHttpResponse | None = None
        completion_deferred = False
        try:
            try:
                if not request.path.startswith(f"/api/{REMOTE_INGRESS_API_VERSION}/"):
                    raise RemoteIngressError(
                        "ingress.version_invalid",
                        "API version is not supported",
                        status=404,
                    )
                if not self.bind_policy.request_is_secure(
                    peer_host=request.peer_host,
                    headers=_title_headers(request.headers),
                ):
                    raise RemoteIngressError(
                        "ingress.transport_required",
                        "A protected ingress transport is required",
                        status=403,
                    )
                match = self.registry.resolve_route(request.method, request.path)
                if match is None:
                    raise RemoteIngressError(
                        "ingress.route_not_found",
                        "API route was not found",
                        status=404,
                    )
                definition = self.registry.definition(match.capability_id)
                if definition is None:
                    raise RemoteIngressError(
                        "ingress.route_not_found",
                        "API route was not found",
                        status=404,
                    )
                if len(request.body) > definition.request_max_bytes:
                    raise RemoteIngressError(
                        "ingress.request_too_large",
                        "Request exceeds the capability limit",
                        status=413,
                    )
                request_id = _required_header(
                    request.headers, "x-agent-rocko-request-id"
                )
                timestamp_ns = _integer_header(
                    request.headers,
                    "x-agent-rocko-timestamp-ns",
                    required=True,
                )
                timeout_ms = _integer_header(
                    request.headers,
                    "x-agent-rocko-timeout-ms",
                    required=False,
                )
                admission = self.authority.authorize(
                    authorization=request.headers.get("authorization", ""),
                    request_id=request_id,
                    request_timestamp_ns=timestamp_ns,
                    method=request.method,
                    path=request.path,
                    body_sha256=hashlib.sha256(request.body).hexdigest(),
                    request_bytes=len(request.body),
                    timeout_ms=timeout_ms,
                )
                payload = application_service_http_payload(
                    request,
                    dict(match.parameters),
                    match.capability_id,
                )
                context = ApplicationServiceContext(
                    request_id,
                    admission.principal,
                    deadline_monotonic_ns=admission.deadline_monotonic_ns,
                    cancel_event=admission.cancel_event,
                )
                result = self.registry.invoke(match.capability_id, context, payload)
                status = result.status
                outcome = (
                    "completed"
                    if result.ok
                    else "rejected"
                    if status < 500
                    else "failed"
                )
                if not result.ok:
                    error_code = result.error_code
                    service_handled = True
                response = application_service_http_json_response(
                    status, result.as_dict(), request_id=request_id
                )
            except RemoteIngressError as exc:
                status = exc.status
                outcome = "rejected" if status < 500 else "failed"
                error_code = exc.code
                response = _error_response(exc, request_id=request_id)
            except (
                BoundedJsonError,
                UnicodeError,
                ValueError,
                TypeError,
                json.JSONDecodeError,
            ):
                status = 400
                outcome = "rejected"
                error_code = "ingress.invalid_request"
                response = _error_response(
                    RemoteIngressError(
                        "ingress.invalid_request",
                        "Request is malformed",
                        status=400,
                    ),
                    request_id=request_id,
                )
            except Exception as exc:
                self.registry.record_boundary_failure(request_id, exc)
                status = 500
                outcome = "failed"
                error_code = "ingress.internal_error"
                response = _error_response(
                    RemoteIngressError(
                        "ingress.internal_error",
                        "Ingress request processing failed",
                        status=500,
                    ),
                    request_id=request_id,
                )
            if response is None:
                raise RuntimeError("HTTP adapter did not produce a response")
            if admission is not None and defer_completion:
                completion = _ApplicationServiceHttpCompletion(
                    lambda completed_status, completed_outcome: self.authority.release(
                        admission,
                        outcome=completed_outcome,
                        status=completed_status,
                        duration_ms=(time.monotonic_ns() - started_ns) / 1_000_000,
                        error_code=error_code,
                        failure_passed_on=service_handled,
                    ),
                    default_status=status,
                    default_outcome=outcome,
                )
                response = ApplicationServiceHttpResponse(
                    response.status,
                    response.headers,
                    response.body,
                    completion,
                )
                completion_deferred = True
            return response
        finally:
            if admission is not None and not completion_deferred:
                self.authority.release(
                    admission,
                    outcome=outcome,
                    status=status,
                    duration_ms=(time.monotonic_ns() - started_ns) / 1_000_000,
                    error_code=error_code,
                    failure_passed_on=service_handled,
                )

    def handle_stream(
        self,
        request: ApplicationServiceHttpRequest,
        emit: Callable[[ApplicationServiceStreamEvent], bool],
    ) -> ApplicationServiceHttpResponse:
        """Run one authenticated SSE-capable request without buffering events."""

        if not isinstance(request, ApplicationServiceHttpRequest):
            raise TypeError("request must be ApplicationServiceHttpRequest")
        if not callable(emit):
            raise TypeError("emit must be callable")
        request_id = request.headers.get("x-agent-rocko-request-id")
        admission: RemoteIngressAdmission | None = None
        started_ns = time.monotonic_ns()
        status = 500
        outcome = "failed"
        error_code: str | None = None
        service_handled = False
        try:
            accepted = {
                value.strip().lower()
                for value in request.headers.get("accept", "").split(",")
            }
            if "text/event-stream" not in accepted:
                raise RemoteIngressError(
                    "ingress.stream_accept_required",
                    "Streaming requires Accept: text/event-stream",
                    status=406,
                )
            if not request.path.startswith(f"/api/{REMOTE_INGRESS_API_VERSION}/"):
                raise RemoteIngressError(
                    "ingress.version_invalid",
                    "API version is not supported",
                    status=404,
                )
            if not self.bind_policy.request_is_secure(
                peer_host=request.peer_host,
                headers=_title_headers(request.headers),
            ):
                raise RemoteIngressError(
                    "ingress.transport_required",
                    "A protected ingress transport is required",
                    status=403,
                )
            match = self.registry.resolve_route(request.method, request.path)
            if match is None:
                raise RemoteIngressError(
                    "ingress.route_not_found",
                    "API route was not found",
                    status=404,
                )
            definition = self.registry.definition(match.capability_id)
            if definition is None:
                raise RemoteIngressError(
                    "ingress.route_not_found",
                    "API route was not found",
                    status=404,
                )
            if len(request.body) > definition.request_max_bytes:
                raise RemoteIngressError(
                    "ingress.request_too_large",
                    "Request exceeds the capability limit",
                    status=413,
                )
            request_id = _required_header(request.headers, "x-agent-rocko-request-id")
            timestamp_ns = _integer_header(
                request.headers,
                "x-agent-rocko-timestamp-ns",
                required=True,
            )
            timeout_ms = _integer_header(
                request.headers,
                "x-agent-rocko-timeout-ms",
                required=False,
            )
            admission = self.authority.authorize(
                authorization=request.headers.get("authorization", ""),
                request_id=request_id,
                request_timestamp_ns=timestamp_ns,
                method=request.method,
                path=request.path,
                body_sha256=hashlib.sha256(request.body).hexdigest(),
                request_bytes=len(request.body),
                timeout_ms=timeout_ms,
            )
            payload = application_service_http_payload(
                request,
                dict(match.parameters),
                match.capability_id,
            )
            context = ApplicationServiceContext(
                request_id,
                admission.principal,
                deadline_monotonic_ns=admission.deadline_monotonic_ns,
                cancel_event=admission.cancel_event,
            )

            def deliver(event: ApplicationServiceStreamEvent) -> bool:
                accepted_event = emit(event)
                if not accepted_event and match.capability_id not in HOST_OWNED_STREAMS:
                    admission.cancel_event.set()
                return accepted_event

            result = self.registry.stream(
                match.capability_id,
                context,
                payload,
                deliver,
            )
            status = result.status
            outcome = (
                "completed" if result.ok else "rejected" if status < 500 else "failed"
            )
            if not result.ok:
                error_code = result.error_code
                service_handled = True
            return application_service_http_json_response(
                status, result.as_dict(), request_id=request_id
            )
        except RemoteIngressError as exc:
            status = exc.status
            outcome = "rejected" if status < 500 else "failed"
            error_code = exc.code
            return _error_response(exc, request_id=request_id)
        except (
            BoundedJsonError,
            UnicodeError,
            ValueError,
            TypeError,
            json.JSONDecodeError,
        ):
            status = 400
            outcome = "rejected"
            error_code = "ingress.invalid_request"
            return _error_response(
                RemoteIngressError(
                    "ingress.invalid_request",
                    "Request is malformed",
                    status=400,
                ),
                request_id=request_id,
            )
        except Exception as exc:
            self.registry.record_boundary_failure(request_id, exc)
            status = 500
            outcome = "failed"
            error_code = "ingress.internal_error"
            return _error_response(
                RemoteIngressError(
                    "ingress.internal_error",
                    "Ingress stream processing failed",
                    status=500,
                ),
                request_id=request_id,
            )
        finally:
            if admission is not None:
                self.authority.release(
                    admission,
                    outcome=outcome,
                    status=status,
                    duration_ms=(time.monotonic_ns() - started_ns) / 1_000_000,
                    error_code=error_code,
                    failure_passed_on=service_handled,
                )


def validate_unique_security_headers(header_values: Mapping[str, list[str]]) -> None:
    """Reject smuggled duplicate identity, timing, or proxy security headers."""

    if not isinstance(header_values, Mapping):
        raise TypeError("header_values must be a mapping")
    encoded_headers = 0
    for name, values in header_values.items():
        if (
            not isinstance(name, str)
            or not isinstance(values, list)
            or any(not isinstance(value, str) for value in values)
        ):
            raise TypeError("header values must be string arrays")
        encoded_headers += sum(
            len(name.encode("utf-8")) + len(value.encode("utf-8")) + 4
            for value in values
        )
    if encoded_headers > MAX_APPLICATION_SERVICE_HEADER_BYTES:
        raise RemoteIngressError(
            "ingress.headers_too_large",
            "Request headers exceed the ingress limit",
            status=431,
        )
    for name in _SECURITY_HEADERS:
        values = header_values.get(name, [])
        if not isinstance(values, list) or any(
            not isinstance(value, str) for value in values
        ):
            raise TypeError("security header values must be string arrays")
        if len(values) > 1:
            raise RemoteIngressError(
                "ingress.duplicate_security_header",
                "A security-sensitive header was repeated",
                status=400,
            )


def _decode_query_object(value: str, name: str) -> dict[str, str]:
    if not value:
        raise ValueError(f"{name} must be one object")
    try:
        decoded = loads_bounded_json(value.encode("utf-8"), max_bytes=4096)
    except RecursionError as exc:
        raise ValueError(f"{name} is invalid") from exc
    except (BoundedJsonError, ValueError) as exc:
        raise ValueError(f"{name} is invalid") from exc
    if not isinstance(decoded, Mapping):
        raise ValueError(f"{name} must be an object")
    result: dict[str, str] = {}
    for key, member in decoded.items():
        if not isinstance(key, str) or not isinstance(member, str) or not key or not member:
            raise ValueError(f"{name} is invalid")
        result[key] = member
    return result


def application_service_http_payload(
    request: ApplicationServiceHttpRequest,
    raw_parameters: dict[str, str],
    capability_id: str,
) -> Mapping[str, Any]:
    payload: dict[str, Any] = {}
    for name, value in raw_parameters.items():
        decoded = _decode_parameter(value)
        if name in payload:
            raise ValueError("duplicate path parameter")
        payload[name] = decoded
    try:
        query = (
            parse_qs(
                request.query,
                keep_blank_values=True,
                strict_parsing=True,
                errors="strict",
                max_num_fields=MAX_APPLICATION_SERVICE_QUERY_FIELDS,
            )
            if request.query
            else {}
        )
    except ValueError as exc:
        raise ValueError("query is invalid") from exc
    for name, values in query.items():
        if name in payload:
            raise ValueError("query collides with a path parameter")
        parameter_type = APPLICATION_SERVICE_QUERY_PARAMETER_TYPES.get(
            (capability_id, name), "string"
        )
        if parameter_type == "boolean":
            if values not in (["true"], ["false"]):
                raise ValueError(f"{name} must be one boolean")
            payload[name] = values[0] == "true"
        elif parameter_type == "integer":
            if len(values) != 1:
                raise ValueError(f"{name} must be one integer")
            payload[name] = _decode_query_integer(values[0], name)
        elif parameter_type == "object":
            if len(values) != 1:
                raise ValueError(f"{name} must be one object")
            payload[name] = _decode_query_object(values[0], name)
        elif parameter_type == "string_array":
            payload[name] = list(values)
        else:
            payload[name] = values[0] if len(values) == 1 else list(values)
    if request.method == "GET":
        if request.body:
            raise ValueError("GET request must not include a body")
        return payload
    if request.body:
        content_type = (
            request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        )
        if content_type != "application/json":
            raise ValueError("request content type must be application/json")
        body = loads_bounded_json(request.body, max_bytes=len(request.body))
        if not isinstance(body, Mapping):
            raise ValueError("request body must be an object")
        collisions = set(payload) & set(body)
        if collisions:
            raise ValueError("request body collides with route input")
        payload.update(body)
    return payload


def _decode_parameter(value: str) -> str:
    try:
        raw = unquote_to_bytes(value)
        decoded = raw.decode("utf-8", errors="strict")
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("path parameter is invalid UTF-8") from exc
    if (
        not decoded
        or "/" in decoded
        or "\\" in decoded
        or len(raw) > MAX_APPLICATION_SERVICE_PATH_PARAMETER_BYTES
    ):
        raise ValueError("path parameter is invalid")
    return decoded


def _decode_query_integer(value: str, name: str) -> int:
    if not value or len(value) > 20 or not value.isascii() or not value.isdecimal():
        raise ValueError(f"{name} must be one nonnegative decimal integer")
    return int(value, 10)


def _required_header(headers: Mapping[str, str], name: str) -> str:
    value = headers.get(name, "")
    if not value:
        raise RemoteIngressError(
            "ingress.header_required",
            "A required ingress header is missing",
            status=400,
        )
    return value


def _integer_header(
    headers: Mapping[str, str],
    name: str,
    *,
    required: bool,
) -> int | None:
    value = headers.get(name)
    if value is None:
        if required:
            raise RemoteIngressError(
                "ingress.header_required",
                "A required ingress header is missing",
                status=400,
            )
        return None
    try:
        number = int(value, 10)
    except ValueError as exc:
        raise RemoteIngressError(
            "ingress.header_invalid",
            "An ingress header is invalid",
            status=400,
        ) from exc
    if number < 1:
        raise RemoteIngressError(
            "ingress.header_invalid",
            "An ingress header is invalid",
            status=400,
        )
    return number


def _title_headers(headers: Mapping[str, str]) -> dict[str, str]:
    return {
        "-".join(part.capitalize() for part in name.split("-")): value
        for name, value in headers.items()
    }


def application_service_http_json_response(
    status: int,
    value: Mapping[str, Any],
    *,
    request_id: str | None,
) -> ApplicationServiceHttpResponse:
    body = json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    headers = {
        "Cache-Control": "no-store",
        "Content-Type": "application/json; charset=utf-8",
        "X-Agent-Rocko-API-Version": REMOTE_INGRESS_API_VERSION,
    }
    if request_id:
        headers["X-Agent-Rocko-Request-Id"] = request_id
    return ApplicationServiceHttpResponse(status, headers, body)


def _error_response(
    error: RemoteIngressError,
    *,
    request_id: str | None,
) -> ApplicationServiceHttpResponse:
    value = {
        "schema_version": APPLICATION_SERVICE_HTTP_SCHEMA_VERSION,
        "request_id": request_id,
        "ok": False,
        "status": error.status,
        "error": {"code": error.code, "message": error.message},
    }
    response = application_service_http_json_response(
        error.status, value, request_id=request_id
    )
    headers = dict(response.headers)
    if error.status == 401:
        headers["WWW-Authenticate"] = (
            'Bearer realm="agent-rocko", error="invalid_token"'
        )
    return ApplicationServiceHttpResponse(response.status, headers, response.body)


__all__ = [
    "ApplicationServiceHttpAdmission",
    "APPLICATION_SERVICE_HTTP_SCHEMA_VERSION",
    "MAX_APPLICATION_SERVICE_HEADER_BYTES",
    "MAX_APPLICATION_SERVICE_PATH_PARAMETER_BYTES",
    "MAX_APPLICATION_SERVICE_QUERY_BYTES",
    "MAX_APPLICATION_SERVICE_QUERY_FIELDS",
    "ApplicationServiceHttpAdapter",
    "ApplicationServiceHttpRequest",
    "ApplicationServiceHttpResponse",
    "application_service_http_json_response",
    "application_service_http_payload",
    "validate_unique_security_headers",
]
