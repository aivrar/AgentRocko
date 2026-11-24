"""TTS capability adapter composition through the shared ingress registry."""

from __future__ import annotations

from dataclasses import dataclass

from .adapters import (
    BinaryGetTransport,
    GetTransport,
    PostTransport,
    TtsArtifactBytesAdapter,
    TtsArtifactBytesOutcome,
    TtsArtifactBytesRequest,
    TtsArtifactMetadataAdapter,
    TtsArtifactMetadataOutcome,
    TtsArtifactMetadataRequest,
    TtsDevicesAdapter,
    TtsDevicesOutcome,
    TtsDiscoveryAdapter,
    TtsDiscoveryOutcome,
    TtsDiscoveryRequest,
    TtsJobStatusAdapter,
    TtsJobStatusOutcome,
    TtsJobStatusRequest,
    TtsSchemaAdapter,
    TtsSchemaOutcome,
    TtsSynthesisSubmissionAdapter,
    TtsSynthesisSubmissionOutcome,
    TtsSynthesisSubmissionRequest,
)
from .contract_spine import CapabilityInvocation, CapabilityRegistration
from .shared_ingress import SharedIngressGateway
from .tts_cancel_router import (
    RoutedTtsCancellationOutcome,
    route_tts_cancellation,
)
from .tts_dry_run_router import (
    ROUTED_TTS_DRY_RUN_INVALID,
    RoutedTtsDryRunOutcome,
    route_tts_dry_run,
)
from .tts_route import TTS_ROUTE_SUCCESS, resolve_tts_route


@dataclass(frozen=True)
class TtsIngressRoutingError:
    """Read-only TTS operation could not resolve its exact backend."""

    code: str
    message: str


TtsIngressDiscoveryOutcome = TtsDiscoveryOutcome | TtsIngressRoutingError
TtsIngressDevicesOutcome = TtsDevicesOutcome | TtsIngressRoutingError
TtsIngressSchemaOutcome = TtsSchemaOutcome | TtsIngressRoutingError
TtsIngressCancellationOutcome = RoutedTtsCancellationOutcome | TtsIngressRoutingError
TtsIngressArtifactMetadataOutcome = (
    TtsArtifactMetadataOutcome | TtsIngressRoutingError
)
TtsIngressArtifactBytesOutcome = TtsArtifactBytesOutcome | TtsIngressRoutingError
TtsIngressJobStatusOutcome = TtsJobStatusOutcome | TtsIngressRoutingError
TtsIngressSynthesisSubmissionOutcome = (
    TtsSynthesisSubmissionOutcome | TtsIngressRoutingError
)


def _resolve_endpoint(
    gateway: SharedIngressGateway,
    *,
    build_id: str,
    instance_id: str,
    capability_id: str,
    now: int,
    expected_registration: CapabilityRegistration | None = None,
) -> str | TtsIngressRoutingError:
    if not isinstance(gateway, SharedIngressGateway):
        return TtsIngressRoutingError(
            "tts_route_invalid", "gateway must be a SharedIngressGateway"
        )
    route = resolve_tts_route(
        gateway.authority,
        build_id=build_id,
        instance_id=instance_id,
        capability_id=capability_id,
        now=now,
    )
    if route.kind != TTS_ROUTE_SUCCESS or route.registration is None:
        return TtsIngressRoutingError(route.kind, route.detail)
    if expected_registration is not None and route.registration != expected_registration:
        return TtsIngressRoutingError(
            "tts_route_missing", "resolved TTS capability does not match expected registration"
        )
    endpoint = route.registration.endpoint
    return f"http://{endpoint.host}:{endpoint.port}"


def invoke_tts_dry_run_through_ingress(
    gateway: SharedIngressGateway,
    invocation: CapabilityInvocation,
    *,
    now: int,
    transport: PostTransport,
) -> RoutedTtsDryRunOutcome:
    """Resolve the invocation's exact TTS instance and call its typed adapter."""

    if not isinstance(gateway, SharedIngressGateway):
        return RoutedTtsDryRunOutcome(
            ROUTED_TTS_DRY_RUN_INVALID,
            "gateway must be a SharedIngressGateway",
        )
    if not isinstance(invocation, CapabilityInvocation):
        return RoutedTtsDryRunOutcome(
            ROUTED_TTS_DRY_RUN_INVALID,
            "invocation must be a CapabilityInvocation",
        )
    return route_tts_dry_run(
        gateway.authority,
        invocation.service_id,
        invocation.build_id,
        invocation.capability_id,
        now,
        invocation,
        transport=transport,
    )


def submit_tts_synthesis_through_ingress(
    gateway: SharedIngressGateway,
    request: TtsSynthesisSubmissionRequest | object,
    *,
    now: int,
    transport: PostTransport,
) -> TtsIngressSynthesisSubmissionOutcome:
    """Submit a typed synthesis request only after exact-instance routing."""

    if not isinstance(request, TtsSynthesisSubmissionRequest):
        return TtsIngressRoutingError(
            "tts_route_invalid",
            "request must be a TtsSynthesisSubmissionRequest",
        )
    invocation = request.invocation
    if not isinstance(invocation, CapabilityInvocation):
        return TtsIngressRoutingError(
            "tts_route_invalid",
            "request invocation must be a CapabilityInvocation",
        )
    endpoint = _resolve_endpoint(
        gateway,
        build_id=invocation.build_id,
        instance_id=invocation.instance_id,
        capability_id=invocation.capability_id,
        now=now,
    )
    if isinstance(endpoint, TtsIngressRoutingError):
        return endpoint
    return TtsSynthesisSubmissionAdapter(endpoint, transport).submit(request)


def discover_tts_through_ingress(
    gateway: SharedIngressGateway,
    *,
    build_id: str,
    instance_id: str,
    capability_id: str,
    now: int,
    transport: GetTransport,
    request: TtsDiscoveryRequest | None = None,
) -> TtsIngressDiscoveryOutcome:
    """Run the documented read-only discovery bundle on one TTS instance."""

    endpoint = _resolve_endpoint(
        gateway,
        build_id=build_id,
        instance_id=instance_id,
        capability_id=capability_id,
        now=now,
    )
    if isinstance(endpoint, TtsIngressRoutingError):
        return endpoint
    adapter = TtsDiscoveryAdapter(endpoint, transport)
    return adapter.discover() if request is None else adapter.discover(request)


def get_tts_devices_through_ingress(
    gateway: SharedIngressGateway,
    *,
    build_id: str,
    instance_id: str,
    capability_id: str,
    now: int,
    transport: GetTransport,
) -> TtsIngressDevicesOutcome:
    """Read device capacity from one exact, ready TTS instance."""

    endpoint = _resolve_endpoint(
        gateway,
        build_id=build_id,
        instance_id=instance_id,
        capability_id=capability_id,
        now=now,
    )
    if isinstance(endpoint, TtsIngressRoutingError):
        return endpoint
    return TtsDevicesAdapter(endpoint, transport).get_devices()


def get_tts_schema_through_ingress(
    gateway: SharedIngressGateway,
    *,
    build_id: str,
    instance_id: str,
    capability_id: str,
    now: int,
    transport: GetTransport,
    model: str | None = None,
) -> TtsIngressSchemaOutcome:
    """Read a general or model-specific schema from one ready TTS instance."""

    endpoint = _resolve_endpoint(
        gateway,
        build_id=build_id,
        instance_id=instance_id,
        capability_id=capability_id,
        now=now,
    )
    if isinstance(endpoint, TtsIngressRoutingError):
        return endpoint
    return TtsSchemaAdapter(endpoint, transport).get_schema(model)


def get_tts_artifact_metadata_through_ingress(
    gateway: SharedIngressGateway,
    *,
    build_id: str,
    instance_id: str,
    capability_id: str,
    artifact_id: str,
    now: int,
    transport: GetTransport,
) -> TtsIngressArtifactMetadataOutcome:
    """Read metadata for one artifact through exact ready-instance routing."""

    endpoint = _resolve_endpoint(
        gateway,
        build_id=build_id,
        instance_id=instance_id,
        capability_id=capability_id,
        now=now,
    )
    if isinstance(endpoint, TtsIngressRoutingError):
        return endpoint
    return TtsArtifactMetadataAdapter(endpoint, transport).get_metadata(
        TtsArtifactMetadataRequest(artifact_id)
    )


def get_tts_artifact_bytes_through_ingress(
    gateway: SharedIngressGateway,
    *,
    build_id: str,
    instance_id: str,
    capability_id: str,
    artifact_id: str,
    max_bytes: int,
    now: int,
    transport: BinaryGetTransport,
    expected_registration: CapabilityRegistration | None = None,
) -> TtsIngressArtifactBytesOutcome:
    """Retrieve bounded artifact bytes through exact ready-instance routing."""

    endpoint = _resolve_endpoint(
        gateway,
        build_id=build_id,
        instance_id=instance_id,
        capability_id=capability_id,
        now=now,
        expected_registration=expected_registration,
    )
    if isinstance(endpoint, TtsIngressRoutingError):
        return endpoint
    return TtsArtifactBytesAdapter(endpoint, transport).get_bytes(
        TtsArtifactBytesRequest(artifact_id, max_bytes)
    )


def get_tts_job_status_through_ingress(
    gateway: SharedIngressGateway,
    *,
    build_id: str,
    instance_id: str,
    capability_id: str,
    job_id: str,
    now: int,
    transport: GetTransport,
    request_timeout: float = 30.0,
) -> TtsIngressJobStatusOutcome:
    """Read one job's status through exact ready-instance routing."""

    endpoint = _resolve_endpoint(
        gateway,
        build_id=build_id,
        instance_id=instance_id,
        capability_id=capability_id,
        now=now,
    )
    if isinstance(endpoint, TtsIngressRoutingError):
        return endpoint
    return TtsJobStatusAdapter(
        endpoint, transport, request_timeout=request_timeout
    ).get_status(
        TtsJobStatusRequest(job_id, request_timeout)
    )


def cancel_tts_through_ingress(
    gateway: SharedIngressGateway,
    *,
    build_id: str,
    instance_id: str,
    capability_id: str,
    model: str,
    now: int,
    transport: PostTransport,
    job_id: str | None = None,
) -> TtsIngressCancellationOutcome:
    """Cancel one TTS job through exact shared-ingress routing."""
    if not isinstance(gateway, SharedIngressGateway):
        return TtsIngressRoutingError(
            "tts_route_invalid",
            "gateway must be a SharedIngressGateway",
        )
    return route_tts_cancellation(
        gateway.authority,
        build_id,
        instance_id,
        capability_id,
        model,
        job_id,
        now=now,
        transport=transport,
    )


__all__ = [
    "TtsIngressDevicesOutcome",
    "TtsIngressDiscoveryOutcome",
    "TtsIngressArtifactBytesOutcome",
    "TtsIngressArtifactMetadataOutcome",
    "TtsIngressJobStatusOutcome",
    "TtsIngressRoutingError",
    "TtsIngressSchemaOutcome",
    "TtsIngressCancellationOutcome",
    "TtsIngressSynthesisSubmissionOutcome",
    "cancel_tts_through_ingress",
    "discover_tts_through_ingress",
    "get_tts_devices_through_ingress",
    "get_tts_schema_through_ingress",
    "get_tts_artifact_metadata_through_ingress",
    "get_tts_artifact_bytes_through_ingress",
    "get_tts_job_status_through_ingress",
    "invoke_tts_dry_run_through_ingress",
    "submit_tts_synthesis_through_ingress",
]
