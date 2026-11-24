"""Typed, GET-only discovery adapter for the documented TTS gateway surface."""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Mapping
import math
from types import MappingProxyType
from typing import Any, Protocol
from urllib.parse import quote, urlencode

from agent_rocko.contract_spine import CapabilityInvocation, validate_capability_invocation

from .base import BinaryGetTransport, GetTransport, HttpResponse


class PostTransport(Protocol):
    """Injected POST surface used by the non-synthesizing adapter."""

    def post(
        self, url: str, json: Mapping[str, Any], *, timeout: float
    ) -> HttpResponse: ...


DEFAULT_TTS_REQUEST_TIMEOUT = 30.0


def _request_timeout(value: object) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ValueError("request_timeout must be a positive finite number")
    return float(value)


@dataclass(frozen=True, slots=True)
class TtsDiscoveryRequest:
    """Optional readiness selector, kept separate from transport concerns."""

    model: str | None = None
    readiness_timeout: int = 0


@dataclass(frozen=True, slots=True)
class TtsModel:
    name: str
    available: bool = True
    status: str | None = None


@dataclass(frozen=True, slots=True)
class TtsCapability:
    name: str
    available: bool = True


@dataclass(frozen=True, slots=True)
class TtsDiscoveryResult:
    ready: bool
    health_status: str | None
    live: bool | None
    models: tuple[TtsModel, ...]
    model_status: tuple[TtsModel, ...]
    capabilities: tuple[TtsCapability, ...]

    @property
    def engines(self) -> tuple[str, ...]:
        """Engine/model identifiers exposed by the model catalog."""
        return tuple(model.name for model in self.models)


@dataclass(frozen=True, slots=True)
class TtsDiscoveryError:
    code: str
    message: str
    route: str
    status_code: int | None = None


TtsDiscoveryOutcome = TtsDiscoveryResult | TtsDiscoveryError


@dataclass(frozen=True, slots=True)
class TtsDevice:
    """An immutable device capacity observation in the maintained API units."""

    id: str
    name: str
    vram_total_mb: int
    vram_free_mb: int
    workers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TtsDevicesResult:
    """Immutable capacity observations returned by ``GET /api/devices``."""

    devices: tuple[TtsDevice, ...]


@dataclass(frozen=True, slots=True)
class TtsDevicesError:
    code: str
    message: str
    route: str
    status_code: int | None = None


TtsDevicesOutcome = TtsDevicesResult | TtsDevicesError
TtsDeviceCapacity = TtsDevice


@dataclass(frozen=True, slots=True)
class TtsSchemaResult:
    """Immutable JSON schema returned by a documented GET schema route."""

    route: str
    model: str | None
    payload: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class TtsSchemaError:
    code: str
    message: str
    route: str
    status_code: int | None = None


TtsSchemaOutcome = TtsSchemaResult | TtsSchemaError


@dataclass(frozen=True, slots=True)
class TtsArtifactMetadataRequest:
    """Request metadata for one exact TTS output artifact identifier."""

    artifact_id: str


@dataclass(frozen=True, slots=True)
class TtsArtifactMetadataResult:
    """Immutable metadata for an output; never the output's audio bytes."""

    artifact_id: str
    artifact_ref: str
    metadata: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class TtsArtifactMetadataError:
    code: str
    message: str
    route: str
    status_code: int | None = None


TtsArtifactMetadataOutcome = TtsArtifactMetadataResult | TtsArtifactMetadataError


DEFAULT_TTS_ARTIFACT_MAX_BYTES = 16 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class TtsArtifactBytesRequest:
    """Request the exact bytes for one artifact within a caller-set limit."""

    artifact_id: str
    max_bytes: int = DEFAULT_TTS_ARTIFACT_MAX_BYTES


@dataclass(frozen=True, slots=True)
class TtsArtifactContent:
    """Content metadata returned with an artifact's unmodified byte payload."""

    media_type: str
    content_length: int | None


@dataclass(frozen=True, slots=True)
class TtsArtifactBytesResult:
    artifact_id: str
    content: bytes
    metadata: TtsArtifactContent

    @property
    def data(self) -> bytes:
        """Compatibility spelling for consumers that call the payload data."""
        return self.content


@dataclass(frozen=True, slots=True)
class TtsArtifactBytesError:
    code: str
    message: str
    route: str
    status_code: int | None = None


TtsArtifactBytesOutcome = TtsArtifactBytesResult | TtsArtifactBytesError


@dataclass(frozen=True, slots=True)
class TtsDryRunResult:
    """Immutable result of a TTS invocation dry-run."""

    model: str
    schema_version: int
    service_id: str
    build_id: str
    instance_id: str
    capability_id: str
    invocation_id: str
    payload: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class TtsDryRunError:
    code: str
    message: str
    route: str
    status_code: int | None = None


TtsDryRunOutcome = TtsDryRunResult | TtsDryRunError


_DEFAULT_REQUEST = object()


def _names(payload: Any, keys: tuple[str, ...]) -> list[tuple[str, bool, str | None]] | None:
    values: Any = payload
    if isinstance(payload, Mapping):
        for key in keys:
            if key in payload:
                values = payload[key]
                break
        else:
            return None
    if not isinstance(values, list):
        return None
    found: list[tuple[str, bool, str | None]] = []
    for value in values:
        if isinstance(value, str) and value:
            found.append((value, True, None))
        elif isinstance(value, dict):
            name = value.get("name", value.get("id", value.get("model")))
            if isinstance(name, str) and name:
                availability = value.get("available", value.get("ready", True))
                if not isinstance(availability, bool):
                    return None
                status = value.get("status")
                if status is not None and not isinstance(status, str):
                    return None
                found.append((name, availability, status))
            else:
                return None
        else:
            return None
    return found


def _error_for_collection(
    payload: Any,
    keys: tuple[str, ...],
    route: str,
) -> TtsDiscoveryError | list[tuple[str, bool, str | None]]:
    values = _names(payload, keys)
    if values is None:
        return TtsDiscoveryError(
            "malformed_response",
            "discovery payload shape is invalid",
            route,
        )
    return values


class TtsDiscoveryAdapter:
    """Read-only adapter over the TTS server's health/discovery routes."""

    _ROUTES = ("/health", "/api/live", "/api/ready", "/api/models", "/api/models/status", "/api/capabilities")

    def __init__(
        self,
        base_endpoint: str,
        transport: GetTransport,
        request_timeout: float = DEFAULT_TTS_REQUEST_TIMEOUT,
    ) -> None:
        if not isinstance(base_endpoint, str) or not base_endpoint.strip():
            raise ValueError("base_endpoint must be a non-empty string")
        self._base_endpoint = base_endpoint.strip().rstrip("/")
        self._transport = transport
        self._request_timeout = _request_timeout(request_timeout)

    def discover(self, request: TtsDiscoveryRequest | object = _DEFAULT_REQUEST) -> TtsDiscoveryOutcome:
        if request is _DEFAULT_REQUEST:
            request = TtsDiscoveryRequest()
        if not isinstance(request, TtsDiscoveryRequest):
            return TtsDiscoveryError("invalid_request", "request has an invalid type", "")
        if (not isinstance(request.readiness_timeout, int) or isinstance(request.readiness_timeout, bool)
                or request.readiness_timeout < 0 or request.readiness_timeout > 600):
            return TtsDiscoveryError("invalid_request", "readiness_timeout must be between 0 and 600", "/api/ready")
        query = {"timeout": str(request.readiness_timeout)}
        if request.model is not None:
            if not isinstance(request.model, str) or not request.model:
                return TtsDiscoveryError("invalid_request", "model must be a non-empty string", "/api/ready")
            query["model"] = request.model
        payloads: dict[str, Any] = {}
        for route in self._ROUTES:
            url = self._base_endpoint + route
            if route == "/api/ready":
                url += "?" + urlencode(query)
            try:
                response = self._transport.get(url, timeout=self._request_timeout)
            except Exception:  # transport boundary is intentionally stable
                return TtsDiscoveryError("transport_failure", "discovery GET failed", route)
            try:
                status = response.status_code
            except Exception:
                return TtsDiscoveryError(
                    "malformed_response",
                    "discovery response has no usable status",
                    route,
                )
            if isinstance(status, bool) or not isinstance(status, int) or not 200 <= status < 300:
                typed_status = status if isinstance(status, int) and not isinstance(status, bool) else None
                return TtsDiscoveryError("http_error", "discovery GET returned a non-success response", route, typed_status)
            try:
                payloads[route] = response.json()
            except Exception:
                return TtsDiscoveryError("malformed_response", "discovery response was not valid JSON", route, status)

        health = payloads["/health"]
        live = payloads["/api/live"]
        ready = payloads["/api/ready"]
        if not isinstance(health, Mapping):
            return TtsDiscoveryError("malformed_response", "discovery payload shape is invalid", "/health")
        if not isinstance(live, Mapping):
            return TtsDiscoveryError("malformed_response", "discovery payload shape is invalid", "/api/live")
        if not isinstance(ready, Mapping):
            return TtsDiscoveryError("malformed_response", "discovery payload shape is invalid", "/api/ready")
        models = _error_for_collection(payloads["/api/models"], ("models", "engines"), "/api/models")
        model_status = _error_for_collection(payloads["/api/models/status"], ("models", "status"), "/api/models/status")
        capabilities = _error_for_collection(payloads["/api/capabilities"], ("capabilities",), "/api/capabilities")
        if isinstance(models, TtsDiscoveryError):
            return models
        if isinstance(model_status, TtsDiscoveryError):
            return model_status
        if isinstance(capabilities, TtsDiscoveryError):
            return capabilities
        if not isinstance(health.get("status"), str):
            return TtsDiscoveryError("malformed_response", "health payload shape is invalid", "/health")
        if not isinstance(live.get("ok"), bool):
            return TtsDiscoveryError("malformed_response", "liveness payload shape is invalid", "/api/live")
        if not isinstance(ready.get("ready"), bool):
            return TtsDiscoveryError("malformed_response", "readiness payload shape is invalid", "/api/ready")
        return TtsDiscoveryResult(
            ready=ready["ready"],
            health_status=health["status"],
            live=live["ok"],
            models=tuple(TtsModel(name, available, status) for name, available, status in sorted(set(models), key=lambda item: (item[0], item[1], item[2] or ""))),
            model_status=tuple(TtsModel(name, available, status) for name, available, status in sorted(set(model_status), key=lambda item: (item[0], item[1], item[2] or ""))),
            capabilities=tuple(TtsCapability(name, available) for name, available, _ in sorted(set(capabilities), key=lambda item: (item[0], item[1]))),
        )


class TtsDevicesAdapter:
    """Typed, GET-only adapter for TTS device capacity."""

    _ROUTE = "/api/devices"

    def __init__(
        self,
        base_endpoint: str,
        transport: GetTransport,
        request_timeout: float = DEFAULT_TTS_REQUEST_TIMEOUT,
    ) -> None:
        if not isinstance(base_endpoint, str) or not base_endpoint.strip():
            raise ValueError("base_endpoint must be a non-empty string")
        self._base_endpoint = base_endpoint.strip().rstrip("/")
        self._transport = transport
        self._request_timeout = _request_timeout(request_timeout)

    def get_devices(self) -> TtsDevicesOutcome:
        try:
            response = self._transport.get(
                self._base_endpoint + self._ROUTE,
                timeout=self._request_timeout,
            )
        except Exception:
            return TtsDevicesError("transport_failure", "TTS devices GET failed", self._ROUTE)
        try:
            status = response.status_code
        except Exception:
            return TtsDevicesError("malformed_response", "TTS devices response has no usable status", self._ROUTE)
        if isinstance(status, bool) or not isinstance(status, int) or not 200 <= status < 300:
            typed_status = status if isinstance(status, int) and not isinstance(status, bool) else None
            return TtsDevicesError("http_error", "TTS devices GET returned a non-success response", self._ROUTE, typed_status)
        try:
            payload = response.json()
        except Exception:
            return TtsDevicesError("malformed_response", "TTS devices response was not valid JSON", self._ROUTE, status)
        values = payload.get("devices") if isinstance(payload, Mapping) else None
        if not isinstance(values, list):
            return TtsDevicesError("malformed_response", "TTS devices payload shape is invalid", self._ROUTE, status)
        devices: list[TtsDevice] = []
        for value in values:
            if not isinstance(value, Mapping):
                return TtsDevicesError("malformed_response", "TTS devices payload shape is invalid", self._ROUTE, status)
            device_id = value.get("id")
            name = value.get("name")
            total = value.get("vram_total_mb")
            free = value.get("vram_free_mb")
            workers = value.get("workers")
            if (not isinstance(device_id, str) or not device_id or
                    not isinstance(name, str) or not name or
                    type(total) is not int or total < 0 or
                    type(free) is not int or free < 0 or
                    not isinstance(workers, list) or
                    any(not isinstance(worker_id, str) for worker_id in workers)):
                return TtsDevicesError("malformed_response", "TTS devices payload shape is invalid", self._ROUTE, status)
            devices.append(TtsDevice(device_id, name, total, free, tuple(workers)))
        return TtsDevicesResult(tuple(devices))

    def devices(self) -> TtsDevicesOutcome:
        """Compatibility spelling for callers treating devices as an operation."""
        return self.get_devices()


TtsDeviceCapacityAdapter = TtsDevicesAdapter


class TtsSchemaAdapter:
    """Read-only adapter for the TTS server's model schema endpoints."""

    _BASE_ROUTE = "/api/schema/tts"

    def __init__(
        self,
        base_endpoint: str,
        transport: GetTransport,
        request_timeout: float = DEFAULT_TTS_REQUEST_TIMEOUT,
    ) -> None:
        if not isinstance(base_endpoint, str) or not base_endpoint.strip():
            raise ValueError("base_endpoint must be a non-empty string")
        self._base_endpoint = base_endpoint.strip().rstrip("/")
        self._transport = transport
        self._request_timeout = _request_timeout(request_timeout)

    @classmethod
    def route_for(cls, model: str | None = None) -> str:
        return cls._BASE_ROUTE if model is None else f"{cls._BASE_ROUTE}/{model}"

    def get_schema(self, model: str | None = None) -> TtsSchemaOutcome:
        route = self.route_for(model) if isinstance(model, str) else self._BASE_ROUTE
        if model is not None and (
            not isinstance(model, str)
            or not model
            or any(delimiter in model for delimiter in ("/", "\\", "?", "#", "%"))
        ):
            return TtsSchemaError("invalid_input", "model must be a non-empty route-safe string", route)

        try:
            response = self._transport.get(
                self._base_endpoint + route,
                timeout=self._request_timeout,
            )
        except Exception:
            return TtsSchemaError("transport_failure", "TTS schema GET failed", route)
        try:
            status = response.status_code
        except Exception:
            return TtsSchemaError("invalid_http_status", "TTS schema response has no usable status", route)
        if isinstance(status, bool) or not isinstance(status, int):
            return TtsSchemaError("invalid_http_status", "TTS schema response status is invalid", route)
        if not 200 <= status < 300:
            return TtsSchemaError("http_error", "TTS schema GET returned a non-success response", route, status)
        try:
            payload = response.json()
        except Exception:
            return TtsSchemaError("invalid_json", "TTS schema response was not valid JSON", route, status)
        if not isinstance(payload, Mapping):
            return TtsSchemaError("malformed_response", "TTS schema payload must be a JSON object", route, status)
        try:
            frozen_payload = _freeze(payload)
        except TypeError as exc:
            code = "unsupported_value" if "unsupported value" in str(exc) else "malformed_response"
            return TtsSchemaError(code, "TTS schema payload contains an invalid value", route, status)
        return TtsSchemaResult(route, model, frozen_payload)

    def schema(self, model: str | None = None) -> TtsSchemaOutcome:
        """Compatibility spelling for callers treating schema as an operation."""
        return self.get_schema(model)


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        frozen: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError("response object keys must be strings")
            frozen[key] = _freeze(item)
        return MappingProxyType(frozen)
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, tuple):
        return tuple(_freeze(item) for item in value)
    if value is None or type(value) in (str, int, bool):
        return value
    if type(value) is float and math.isfinite(value):
        return value
    raise TypeError("response payload contains an unsupported value")


class TtsArtifactMetadataAdapter:
    """Read metadata from ``GET /api/jobs/{id}/output/info`` only."""

    _ROUTE_TEMPLATE = "/api/jobs/{artifact_id}/output/info"

    def __init__(
        self,
        base_endpoint: str,
        transport: GetTransport,
        request_timeout: float = DEFAULT_TTS_REQUEST_TIMEOUT,
    ) -> None:
        if not isinstance(base_endpoint, str) or not base_endpoint.strip():
            raise ValueError("base_endpoint must be a non-empty string")
        self._base_endpoint = base_endpoint.strip().rstrip("/")
        self._transport = transport
        self._request_timeout = _request_timeout(request_timeout)

    @classmethod
    def route_for(cls, artifact_id: str) -> str:
        """Build the documented route without allowing identifier path injection."""
        return cls._ROUTE_TEMPLATE.format(artifact_id=quote(artifact_id, safe=""))

    def get_metadata(
        self, request: TtsArtifactMetadataRequest | object
    ) -> TtsArtifactMetadataOutcome:
        if not isinstance(request, TtsArtifactMetadataRequest):
            return TtsArtifactMetadataError(
                "invalid_input", "request must be a TtsArtifactMetadataRequest", ""
            )
        artifact_id = request.artifact_id
        if not isinstance(artifact_id, str) or not artifact_id:
            return TtsArtifactMetadataError(
                "invalid_input", "artifact_id must be a non-empty string", ""
            )
        route = self.route_for(artifact_id)
        try:
            response = self._transport.get(
                self._base_endpoint + route,
                timeout=self._request_timeout,
            )
        except Exception:
            return TtsArtifactMetadataError(
                "transport_failure", "TTS artifact metadata GET failed", route
            )
        try:
            status = response.status_code
        except Exception:
            return TtsArtifactMetadataError(
                "invalid_http_status",
                "TTS artifact metadata response has no usable status",
                route,
            )
        if isinstance(status, bool) or not isinstance(status, int):
            return TtsArtifactMetadataError(
                "invalid_http_status",
                "TTS artifact metadata response status is invalid",
                route,
            )
        if not 200 <= status < 300:
            return TtsArtifactMetadataError(
                "http_error",
                "TTS artifact metadata GET returned a non-success response",
                route,
                status,
            )
        try:
            payload = response.json()
        except Exception:
            return TtsArtifactMetadataError(
                "invalid_json",
                "TTS artifact metadata response was not valid JSON",
                route,
                status,
            )
        if not isinstance(payload, Mapping):
            return TtsArtifactMetadataError(
                "malformed_response",
                "TTS artifact metadata payload must be a JSON object",
                route,
                status,
            )
        artifact = payload.get("artifact")
        expected_ref = f"tts://jobs/{artifact_id}/output"
        required_text = ("filename", "path", "format")
        size_bytes = payload.get("size_bytes")
        if (
            payload.get("job_id") != artifact_id
            or any(
                not isinstance(payload.get(key), str) or not payload[key]
                for key in required_text
            )
            or isinstance(size_bytes, bool)
            or not isinstance(size_bytes, int)
            or size_bytes < 0
            or not isinstance(artifact, Mapping)
            or artifact.get("ref") != expected_ref
            or artifact.get("path") != payload.get("path")
            or artifact.get("media_type") != "audio"
            or not isinstance(artifact.get("mime"), str)
            or not artifact.get("mime")
            or not isinstance(artifact.get("metadata"), Mapping)
            or artifact["metadata"].get("job_id") != artifact_id
        ):
            return TtsArtifactMetadataError(
                "malformed_response",
                "TTS artifact metadata payload does not match the documented response shape",
                route,
                status,
            )
        try:
            metadata = _freeze(payload)
        except (TypeError, ValueError):
            return TtsArtifactMetadataError(
                "malformed_response",
                "TTS artifact metadata payload shape is invalid",
                route,
                status,
            )
        return TtsArtifactMetadataResult(artifact_id, expected_ref, metadata)

    def metadata(self, request: TtsArtifactMetadataRequest | object) -> TtsArtifactMetadataOutcome:
        """Compatibility spelling for callers treating metadata as an operation."""
        return self.get_metadata(request)


class TtsArtifactBytesAdapter:
    """Read one artifact's exact bytes from ``GET /api/jobs/{id}/output``."""

    _ROUTE_TEMPLATE = "/api/jobs/{artifact_id}/output"

    def __init__(
        self,
        base_endpoint: str,
        transport: BinaryGetTransport,
        max_bytes: int = DEFAULT_TTS_ARTIFACT_MAX_BYTES,
        request_timeout: float = DEFAULT_TTS_REQUEST_TIMEOUT,
    ) -> None:
        if not isinstance(base_endpoint, str) or not base_endpoint.strip():
            raise ValueError("base_endpoint must be a non-empty string")
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
            raise ValueError("max_bytes must be a positive integer")
        self._base_endpoint = base_endpoint.strip().rstrip("/")
        self._transport = transport
        self._max_bytes = max_bytes
        self._request_timeout = _request_timeout(request_timeout)

    @classmethod
    def route_for(cls, artifact_id: str) -> str:
        """Build the documented download route without path injection."""
        return cls._ROUTE_TEMPLATE.format(artifact_id=quote(artifact_id, safe=""))

    @staticmethod
    def _header(headers: Mapping[Any, Any], name: str) -> Any:
        for key, value in headers.items():
            if isinstance(key, str) and key.lower() == name:
                return value
        return None

    def get_bytes(self, request: TtsArtifactBytesRequest | object) -> TtsArtifactBytesOutcome:
        if not isinstance(request, TtsArtifactBytesRequest):
            return TtsArtifactBytesError(
                "invalid_input", "request must be a TtsArtifactBytesRequest", ""
            )
        artifact_id = request.artifact_id
        if not isinstance(artifact_id, str) or not artifact_id:
            return TtsArtifactBytesError(
                "invalid_input", "artifact_id must be a non-empty string", ""
            )
        limit = request.max_bytes
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or limit <= 0
            or limit > self._max_bytes
        ):
            return TtsArtifactBytesError(
                "invalid_input",
                "max_bytes must be a positive integer not exceeding the adapter maximum",
                "",
            )
        route = self.route_for(artifact_id)
        try:
            response = self._transport.get(
                self._base_endpoint + route,
                max_bytes=limit,
                timeout=self._request_timeout,
            )
        except Exception:
            return TtsArtifactBytesError(
                "transport_failure", "TTS artifact GET failed", route
            )
        try:
            status = response.status_code
        except Exception:
            return TtsArtifactBytesError(
                "malformed_response", "TTS artifact response has no usable status", route
            )
        if isinstance(status, bool) or not isinstance(status, int):
            return TtsArtifactBytesError(
                "malformed_response", "TTS artifact response status is invalid", route
            )
        if not 200 <= status < 300:
            return TtsArtifactBytesError(
                "http_error", "TTS artifact GET returned a non-success response", route, status
            )
        try:
            headers = response.headers
        except Exception:
            return TtsArtifactBytesError(
                "malformed_response", "TTS artifact response has no usable headers", route, status
            )
        if not isinstance(headers, Mapping):
            return TtsArtifactBytesError(
                "malformed_response", "TTS artifact response headers are invalid", route, status
            )
        try:
            media_type = self._header(headers, "content-type")
        except Exception:
            return TtsArtifactBytesError(
                "malformed_response", "TTS artifact response has no usable content type", route, status
            )
        if not isinstance(media_type, str) or not media_type.strip():
            return TtsArtifactBytesError(
                "malformed_response", "TTS artifact response has no usable content type", route, status
            )
        media_type = media_type.split(";", 1)[0].strip()
        if "/" not in media_type or media_type.startswith("/") or media_type.endswith("/"):
            return TtsArtifactBytesError(
                "malformed_response", "TTS artifact response content type is invalid", route, status
            )
        try:
            declared_length = self._header(headers, "content-length")
        except Exception:
            return TtsArtifactBytesError(
                "malformed_response", "TTS artifact response content length is invalid", route, status
            )
        if declared_length is None:
            content_length = None
        elif (
            not isinstance(declared_length, str)
            or not declared_length.isascii()
            or not declared_length.isdecimal()
        ):
            return TtsArtifactBytesError(
                "malformed_response", "TTS artifact response content length is invalid", route, status
            )
        else:
            content_length = int(declared_length)
            if content_length > limit:
                return TtsArtifactBytesError(
                    "oversized_response",
                    "TTS artifact response exceeds the configured byte limit",
                    route,
                    status,
                )
        try:
            content = response.content
        except Exception:
            return TtsArtifactBytesError(
                "malformed_response", "TTS artifact response has no usable body", route, status
            )
        if not isinstance(content, bytes):
            return TtsArtifactBytesError(
                "malformed_response", "TTS artifact response body must be bytes", route, status
            )
        if len(content) > limit:
            return TtsArtifactBytesError(
                "oversized_response",
                "TTS artifact response exceeds the configured byte limit",
                route,
                status,
            )
        if content_length is not None and content_length != len(content):
            return TtsArtifactBytesError(
                "malformed_response",
                "TTS artifact response content length does not match the body",
                route,
                status,
            )
        return TtsArtifactBytesResult(
            artifact_id, content, TtsArtifactContent(media_type, content_length)
        )

    def download(self, request: TtsArtifactBytesRequest | object) -> TtsArtifactBytesOutcome:
        """Compatibility spelling for callers treating retrieval as a download."""
        return self.get_bytes(request)


class TtsDryRunAdapter:
    """Typed, non-synthesizing adapter for the TTS dry-run route."""

    def __init__(
        self,
        base_endpoint: str,
        transport: PostTransport,
        request_timeout: float = DEFAULT_TTS_REQUEST_TIMEOUT,
    ) -> None:
        if not isinstance(base_endpoint, str) or not base_endpoint.strip():
            raise ValueError("base_endpoint must be a non-empty string")
        self._base_endpoint = base_endpoint.strip().rstrip("/")
        self._transport = transport
        self._request_timeout = _request_timeout(request_timeout)

    def invoke(self, model: str, invocation: Any) -> TtsDryRunOutcome:
        route = f"/api/tts/{model}/dryrun" if isinstance(model, str) else "/api/tts/<model>/dryrun"
        if (
            not isinstance(model, str)
            or not model
            or any(delimiter in model for delimiter in ("/", "\\", "?", "#", "%"))
        ):
            return TtsDryRunError("invalid_input", "model must be a non-empty route-safe string", route)
        if not isinstance(invocation, CapabilityInvocation):
            return TtsDryRunError("invalid_input", "invocation must be a CapabilityInvocation", route)
        issues = validate_capability_invocation(invocation)
        if issues:
            return TtsDryRunError("invalid_input", "; ".join(issues), route)

        request_data = invocation.as_dict()
        url = self._base_endpoint + route
        try:
            response = self._transport.post(
                url, request_data, timeout=self._request_timeout
            )
        except Exception:
            return TtsDryRunError("transport_failure", "TTS dry-run POST failed", route)
        try:
            status = response.status_code
        except Exception:
            return TtsDryRunError("malformed_response", "TTS dry-run response has no usable status", route)
        if isinstance(status, bool) or not isinstance(status, int) or not 200 <= status < 300:
            typed_status = status if isinstance(status, int) and not isinstance(status, bool) else None
            return TtsDryRunError("http_error", "TTS dry-run POST returned a non-success response", route, typed_status)
        try:
            payload = response.json()
        except Exception:
            return TtsDryRunError("malformed_response", "TTS dry-run response was not valid JSON", route, status)
        if not isinstance(payload, Mapping):
            return TtsDryRunError("malformed_response", "TTS dry-run payload shape is invalid", route, status)
        try:
            frozen_payload = _freeze(payload)
        except (TypeError, ValueError):
            return TtsDryRunError("malformed_response", "TTS dry-run payload shape is invalid", route, status)
        return TtsDryRunResult(
            model=model,
            schema_version=invocation.schema_version,
            service_id=invocation.service_id,
            build_id=invocation.build_id,
            instance_id=invocation.instance_id,
            capability_id=invocation.capability_id,
            invocation_id=invocation.invocation_id,
            payload=frozen_payload,
        )

    def dry_run(self, invocation: CapabilityInvocation, model: str) -> TtsDryRunOutcome:
        """Submit the same operation with invocation-first call ergonomics."""
        return self.invoke(model, invocation)


# Descriptive alias for callers that name the operation as an invocation adapter.
TtsInvocationAdapter = TtsDryRunAdapter
TtsInvocationResult = TtsDryRunResult
TtsInvocationError = TtsDryRunError
TtsInvocationOutcome = TtsDryRunOutcome


@dataclass(frozen=True, slots=True)
class TtsSynthesisSubmissionRequest:
    """One typed synthesis submission, dispatched through the invocation adapter."""

    model: str
    invocation: CapabilityInvocation


@dataclass(frozen=True, slots=True)
class TtsSynthesisSubmissionResult:
    """Immutable accepted-job result from ``POST /api/tts/{model}/submit``.

    The server returns these fields when it has accepted an asynchronous
    pipeline job. The full authoritative payload is retained as ``payload``.
    """

    model: str
    job_id: str
    route: str
    status: str
    total_chunks: int
    stem: str
    output_format: str
    poll_url: str
    output_url: str
    payload: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class TtsSynthesisSubmissionError:
    code: str
    message: str
    route: str
    status_code: int | None = None


TtsSynthesisSubmissionOutcome = TtsSynthesisSubmissionResult | TtsSynthesisSubmissionError


class TtsSynthesisSubmissionAdapter:
    """Submit a synthesis job to ``POST /api/tts/{model}/submit``.

    The request body is the invocation's pipeline payload, not the
    CapabilityInvocation envelope. Only an exact HTTP 202 response produces
    a ``TtsSynthesisSubmissionResult``; every other status, malformed body,
    and transport failure remains a typed error.
    """

    _ROUTE_TEMPLATE = "/api/tts/{model}/submit"

    def __init__(
        self,
        base_endpoint: str,
        transport: PostTransport,
        request_timeout: float = DEFAULT_TTS_REQUEST_TIMEOUT,
    ) -> None:
        if not isinstance(base_endpoint, str) or not base_endpoint.strip():
            raise ValueError("base_endpoint must be a non-empty string")
        self._base_endpoint = base_endpoint.strip().rstrip("/")
        self._transport = transport
        self._request_timeout = _request_timeout(request_timeout)

    @classmethod
    def route_for(cls, model: str) -> str:
        """Build the documented submit route without identifier path injection."""
        return cls._ROUTE_TEMPLATE.format(model=quote(model, safe=""))

    def submit(
        self, request: TtsSynthesisSubmissionRequest | object
    ) -> TtsSynthesisSubmissionOutcome:
        if not isinstance(request, TtsSynthesisSubmissionRequest):
            return TtsSynthesisSubmissionError(
                "invalid_input",
                "request must be a TtsSynthesisSubmissionRequest",
                "",
            )
        model = request.model
        if (
            not isinstance(model, str)
            or not model
            or any(delimiter in model for delimiter in ("/", "\\", "?", "#", "%"))
        ):
            return TtsSynthesisSubmissionError(
                "invalid_input",
                "model must be a non-empty route-safe string",
                self.route_for(model) if isinstance(model, str) else self._ROUTE_TEMPLATE,
            )
        invocation = request.invocation
        if not isinstance(invocation, CapabilityInvocation):
            return TtsSynthesisSubmissionError(
                "invalid_input",
                "invocation must be a CapabilityInvocation",
                self.route_for(model),
            )
        issues = validate_capability_invocation(invocation)
        if issues:
            return TtsSynthesisSubmissionError(
                "invalid_input",
                "; ".join(issues),
                self.route_for(model),
            )

        route = self.route_for(model)
        request_data = invocation.payload
        url = self._base_endpoint + route
        try:
            response = self._transport.post(
                url, request_data, timeout=self._request_timeout
            )
        except Exception:
            return TtsSynthesisSubmissionError(
                "transport_failure", "TTS synthesis submission POST failed", route
            )
        try:
            status = response.status_code
        except Exception:
            return TtsSynthesisSubmissionError(
                "malformed_response",
                "TTS synthesis submission response has no usable status",
                route,
            )
        if isinstance(status, bool) or not isinstance(status, int) or status != 202:
            typed_status = (
                status
                if isinstance(status, int) and not isinstance(status, bool)
                else None
            )
            return TtsSynthesisSubmissionError(
                "http_error",
                "TTS synthesis submission POST must return HTTP 202",
                route,
                typed_status,
            )
        try:
            payload = response.json()
        except Exception:
            return TtsSynthesisSubmissionError(
                "malformed_response",
                "TTS synthesis submission response was not valid JSON",
                route,
                status,
            )
        if not isinstance(payload, Mapping):
            return TtsSynthesisSubmissionError(
                "malformed_response",
                "TTS synthesis submission payload shape is invalid",
                route,
                status,
            )
        status_value = payload.get("status")
        job_id = payload.get("job_id")
        response_model = payload.get("model")
        total_chunks = payload.get("total_chunks")
        stem = payload.get("stem")
        output_format = payload.get("output_format")
        poll_url = payload.get("poll_url")
        output_url = payload.get("output_url")
        if (
            not isinstance(status_value, str)
            or status_value != "submitted"
            or not isinstance(job_id, str)
            or not job_id
            or not isinstance(response_model, str)
            or response_model != model
            or isinstance(total_chunks, bool)
            or not isinstance(total_chunks, int)
            or total_chunks <= 0
            or not isinstance(stem, str)
            or not stem
            or not isinstance(output_format, str)
            or not output_format
            or not isinstance(poll_url, str)
            or not poll_url
            or not isinstance(output_url, str)
            or not output_url
        ):
            return TtsSynthesisSubmissionError(
                "malformed_response",
                "TTS synthesis submission payload is missing or has invalid required fields",
                route,
                status,
            )
        try:
            frozen_payload = _freeze(payload)
        except (TypeError, ValueError):
            return TtsSynthesisSubmissionError(
                "malformed_response",
                "TTS synthesis submission payload shape is invalid",
                route,
                status,
            )
        return TtsSynthesisSubmissionResult(
            model,
            job_id,
            route,
            status_value,
            total_chunks,
            stem,
            output_format,
            poll_url,
            output_url,
            frozen_payload,
        )


@dataclass(frozen=True, slots=True)
class TtsCancellationResult:
    """Immutable response from POST /api/tts/{model}/cancel."""

    model: str
    job_id: str | None
    route: str
    payload: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class TtsCancellationError:
    code: str
    message: str
    route: str
    status_code: int | None = None


TtsCancellationOutcome = TtsCancellationResult | TtsCancellationError


class TtsCancellationAdapter:
    """Typed, non-synthesizing adapter for the TTS cancellation route."""

    def __init__(
        self,
        base_endpoint: str,
        transport: PostTransport,
        request_timeout: float = DEFAULT_TTS_REQUEST_TIMEOUT,
    ) -> None:
        if not isinstance(base_endpoint, str) or not base_endpoint.strip():
            raise ValueError("base_endpoint must be a non-empty string")
        self._base_endpoint = base_endpoint.strip().rstrip("/")
        self._transport = transport
        self._request_timeout = _request_timeout(request_timeout)

    def cancel(self, model: str, job_id: str | None = None) -> TtsCancellationOutcome:
        route = (
            f"/api/tts/{model}/cancel"
            if isinstance(model, str)
            else "/api/tts/<model>/cancel"
        )
        if (
            not isinstance(model, str)
            or not model
            or any(delimiter in model for delimiter in ("/", "\\", "?", "#", "%"))
        ):
            return TtsCancellationError(
                "invalid_input",
                "model must be a non-empty route-safe string",
                route,
            )
        if job_id is not None and (not isinstance(job_id, str) or not job_id):
            return TtsCancellationError(
                "invalid_input",
                "job_id must be a non-empty string",
                route,
            )
        request_data: dict[str, Any] = {} if job_id is None else {"job_id": job_id}
        try:
            response = self._transport.post(
                self._base_endpoint + route,
                request_data,
                timeout=self._request_timeout,
            )
        except Exception:
            return TtsCancellationError("transport_failure", "TTS cancellation POST failed", route)
        try:
            status = response.status_code
        except Exception:
            return TtsCancellationError(
                "malformed_response",
                "TTS cancellation response has no usable status",
                route,
            )
        if isinstance(status, bool) or not isinstance(status, int) or not 200 <= status < 300:
            typed_status = (
                status
                if isinstance(status, int) and not isinstance(status, bool)
                else None
            )
            return TtsCancellationError(
                "http_error",
                "TTS cancellation POST returned a non-success response",
                route,
                typed_status,
            )
        try:
            payload = response.json()
        except Exception:
            return TtsCancellationError(
                "malformed_response",
                "TTS cancellation response was not valid JSON",
                route,
                status,
            )
        if not isinstance(payload, Mapping):
            return TtsCancellationError(
                "malformed_response",
                "TTS cancellation payload shape is invalid",
                route,
                status,
            )
        try:
            frozen_payload = _freeze(payload)
        except (TypeError, ValueError):
            return TtsCancellationError(
                "malformed_response",
                "TTS cancellation payload shape is invalid",
                route,
                status,
            )
        return TtsCancellationResult(model, job_id, route, frozen_payload)

    def cancel_job(self, model: str, job_id: str | None = None) -> TtsCancellationOutcome:
        return self.cancel(model, job_id)


TtsCancelAdapter = TtsCancellationAdapter
TtsCancelResult = TtsCancellationResult
TtsCancelError = TtsCancellationError
TtsCancelOutcome = TtsCancellationOutcome


@dataclass(frozen=True, slots=True)
class TtsJobStatusRequest:
    """Request the status of one exact TTS job by its job identifier."""

    job_id: str
    request_timeout: float = DEFAULT_TTS_REQUEST_TIMEOUT


@dataclass(frozen=True, slots=True)
class TtsJobStatusResult:
    """Immutable TTS-owned job-status payload for one exact job."""

    job_id: str
    route: str
    payload: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class TtsJobStatusError:
    code: str
    message: str
    route: str
    status_code: int | None = None


TtsJobStatusOutcome = TtsJobStatusResult | TtsJobStatusError


class TtsJobStatusAdapter:
    """Read one job's status from ``GET /api/jobs/{job_id}`` only."""

    _ROUTE_TEMPLATE = "/api/jobs/{job_id}"

    def __init__(
        self,
        base_endpoint: str,
        transport: GetTransport,
        request_timeout: float = DEFAULT_TTS_REQUEST_TIMEOUT,
    ) -> None:
        if not isinstance(base_endpoint, str) or not base_endpoint.strip():
            raise ValueError("base_endpoint must be a non-empty string")
        self._base_endpoint = base_endpoint.strip().rstrip("/")
        self._transport = transport
        self._request_timeout = _request_timeout(request_timeout)

    @classmethod
    def route_for(cls, job_id: str) -> str:
        """Build the documented status route without identifier path injection."""
        return cls._ROUTE_TEMPLATE.format(job_id=quote(job_id, safe=""))

    def get_status(
        self, request: TtsJobStatusRequest | object
    ) -> TtsJobStatusOutcome:
        if not isinstance(request, TtsJobStatusRequest):
            return TtsJobStatusError(
                "invalid_input", "request must be a TtsJobStatusRequest", ""
            )
        job_id = request.job_id
        if not isinstance(job_id, str) or not job_id:
            return TtsJobStatusError(
                "invalid_input", "job_id must be a non-empty string", ""
            )
        try:
            request_timeout = _request_timeout(request.request_timeout)
        except ValueError as exc:
            return TtsJobStatusError("invalid_input", str(exc), "")
        if request_timeout > self._request_timeout:
            return TtsJobStatusError(
                "invalid_input",
                "request_timeout exceeds the adapter maximum",
                "",
            )
        route = self.route_for(job_id)
        try:
            response = self._transport.get(
                self._base_endpoint + route,
                timeout=request_timeout,
            )
        except Exception:
            return TtsJobStatusError(
                "transport_failure", "TTS job status GET failed", route
            )
        try:
            status = response.status_code
        except Exception:
            return TtsJobStatusError(
                "invalid_http_status",
                "TTS job status response has no usable status",
                route,
            )
        if isinstance(status, bool) or not isinstance(status, int):
            return TtsJobStatusError(
                "invalid_http_status",
                "TTS job status response status is invalid",
                route,
            )
        if not 200 <= status < 300:
            return TtsJobStatusError(
                "http_error",
                "TTS job status GET returned a non-success response",
                route,
                status,
            )
        try:
            payload = response.json()
        except Exception:
            return TtsJobStatusError(
                "malformed_response",
                "TTS job status response was not valid JSON",
                route,
                status,
            )
        if not isinstance(payload, Mapping):
            return TtsJobStatusError(
                "malformed_response",
                "TTS job status payload must be a JSON object",
                route,
                status,
            )
        try:
            frozen_payload = _freeze(payload)
        except (TypeError, ValueError):
            return TtsJobStatusError(
                "malformed_response",
                "TTS job status payload shape is invalid",
                route,
                status,
            )
        return TtsJobStatusResult(job_id, route, frozen_payload)

    def status(
        self, request: TtsJobStatusRequest | object
    ) -> TtsJobStatusOutcome:
        """Compatibility spelling for callers treating status as an operation."""
        return self.get_status(request)


__all__ = [
    "DEFAULT_TTS_REQUEST_TIMEOUT",
    "DEFAULT_TTS_ARTIFACT_MAX_BYTES",
    "PostTransport",
    "TtsArtifactBytesAdapter",
    "TtsArtifactBytesError",
    "TtsArtifactBytesOutcome",
    "TtsArtifactBytesRequest",
    "TtsArtifactBytesResult",
    "TtsArtifactContent",
    "TtsCapability",
    "TtsCancellationAdapter",
    "TtsCancellationError",
    "TtsCancellationOutcome",
    "TtsCancellationResult",
    "TtsCancelAdapter",
    "TtsCancelError",
    "TtsCancelOutcome",
    "TtsCancelResult",
    "TtsDevice",
    "TtsDeviceCapacity",
    "TtsDeviceCapacityAdapter",
    "TtsDevicesAdapter",
    "TtsDevicesError",
    "TtsDevicesOutcome",
    "TtsDevicesResult",
    "TtsDiscoveryAdapter",
    "TtsDiscoveryError",
    "TtsDiscoveryOutcome",
    "TtsDiscoveryRequest",
    "TtsDiscoveryResult",
    "TtsDryRunAdapter",
    "TtsDryRunError",
    "TtsDryRunOutcome",
    "TtsDryRunResult",
    "TtsInvocationAdapter",
    "TtsInvocationError",
    "TtsInvocationOutcome",
    "TtsInvocationResult",
    "TtsSynthesisSubmissionAdapter",
    "TtsSynthesisSubmissionError",
    "TtsSynthesisSubmissionOutcome",
    "TtsSynthesisSubmissionRequest",
    "TtsSynthesisSubmissionResult",
    "TtsModel",
    "TtsArtifactMetadataAdapter",
    "TtsArtifactMetadataError",
    "TtsArtifactMetadataOutcome",
    "TtsArtifactMetadataRequest",
    "TtsArtifactMetadataResult",
    "TtsSchemaAdapter",
    "TtsSchemaError",
    "TtsSchemaOutcome",
    "TtsSchemaResult",
    "TtsJobStatusAdapter",
    "TtsJobStatusError",
    "TtsJobStatusOutcome",
    "TtsJobStatusRequest",
    "TtsJobStatusResult",
]
