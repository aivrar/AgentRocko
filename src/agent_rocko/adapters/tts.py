"""Typed, GET-only discovery adapter for the documented TTS gateway surface."""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Mapping
import math
from types import MappingProxyType
from typing import Any, Protocol
from urllib.parse import urlencode

from agent_rocko.contract_spine import CapabilityInvocation, validate_capability_invocation

from .base import GetTransport, HttpResponse


class PostTransport(Protocol):
    """Injected POST surface used by the non-synthesizing adapter."""

    def post(self, url: str, json: Mapping[str, Any]) -> HttpResponse: ...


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

    def __init__(self, base_endpoint: str, transport: GetTransport) -> None:
        if not isinstance(base_endpoint, str) or not base_endpoint.strip():
            raise ValueError("base_endpoint must be a non-empty string")
        self._base_endpoint = base_endpoint.strip().rstrip("/")
        self._transport = transport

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
                response = self._transport.get(url)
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

    def __init__(self, base_endpoint: str, transport: GetTransport) -> None:
        if not isinstance(base_endpoint, str) or not base_endpoint.strip():
            raise ValueError("base_endpoint must be a non-empty string")
        self._base_endpoint = base_endpoint.strip().rstrip("/")
        self._transport = transport

    def get_devices(self) -> TtsDevicesOutcome:
        try:
            response = self._transport.get(self._base_endpoint + self._ROUTE)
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

    def __init__(self, base_endpoint: str, transport: GetTransport) -> None:
        if not isinstance(base_endpoint, str) or not base_endpoint.strip():
            raise ValueError("base_endpoint must be a non-empty string")
        self._base_endpoint = base_endpoint.strip().rstrip("/")
        self._transport = transport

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
            response = self._transport.get(self._base_endpoint + route)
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


class TtsDryRunAdapter:
    """Typed, non-synthesizing adapter for the TTS dry-run route."""

    def __init__(self, base_endpoint: str, transport: PostTransport) -> None:
        if not isinstance(base_endpoint, str) or not base_endpoint.strip():
            raise ValueError("base_endpoint must be a non-empty string")
        self._base_endpoint = base_endpoint.strip().rstrip("/")
        self._transport = transport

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
            response = self._transport.post(url, request_data)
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


__all__ = [
    "PostTransport", "TtsCapability", "TtsDevice", "TtsDeviceCapacity", "TtsDeviceCapacityAdapter", "TtsDevicesAdapter", "TtsDevicesError", "TtsDevicesOutcome", "TtsDevicesResult", "TtsDiscoveryAdapter", "TtsDiscoveryError", "TtsDiscoveryOutcome",
    "TtsDiscoveryRequest", "TtsDiscoveryResult", "TtsDryRunAdapter", "TtsDryRunError", "TtsDryRunOutcome",
    "TtsDryRunResult", "TtsInvocationAdapter", "TtsInvocationError", "TtsInvocationOutcome", "TtsInvocationResult", "TtsModel",
    "TtsSchemaAdapter", "TtsSchemaError", "TtsSchemaOutcome", "TtsSchemaResult",
]
