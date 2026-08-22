"""Typed adapters with injected transports."""

from .base import GetTransport, HttpResponse, JsonObject
from .tts import (
    PostTransport,
    TtsCapability,
    TtsDevice,
    TtsDeviceCapacity,
    TtsDeviceCapacityAdapter,
    TtsDevicesAdapter,
    TtsDevicesError,
    TtsDevicesOutcome,
    TtsDevicesResult,
    TtsDiscoveryAdapter,
    TtsDiscoveryError,
    TtsDiscoveryOutcome,
    TtsDiscoveryRequest,
    TtsDiscoveryResult,
    TtsDryRunAdapter,
    TtsDryRunError,
    TtsDryRunOutcome,
    TtsDryRunResult,
    TtsInvocationAdapter,
    TtsInvocationError,
    TtsInvocationOutcome,
    TtsInvocationResult,
    TtsModel,
    TtsSchemaAdapter,
    TtsSchemaError,
    TtsSchemaOutcome,
    TtsSchemaResult,
)

__all__ = ["GetTransport", "HttpResponse", "JsonObject", "PostTransport", "TtsCapability", "TtsDevice", "TtsDeviceCapacity", "TtsDeviceCapacityAdapter", "TtsDevicesAdapter", "TtsDevicesError", "TtsDevicesOutcome", "TtsDevicesResult", "TtsDiscoveryAdapter", "TtsDiscoveryError", "TtsDiscoveryOutcome", "TtsDiscoveryRequest", "TtsDiscoveryResult", "TtsDryRunAdapter", "TtsDryRunError", "TtsDryRunOutcome", "TtsDryRunResult", "TtsInvocationAdapter", "TtsInvocationError", "TtsInvocationOutcome", "TtsInvocationResult", "TtsModel", "TtsSchemaAdapter", "TtsSchemaError", "TtsSchemaOutcome", "TtsSchemaResult"]
