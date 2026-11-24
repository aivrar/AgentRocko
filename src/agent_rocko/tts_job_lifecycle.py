"""Immutable exact-instance TTS job lifecycle.

This module owns the bounded lifecycle branch for a single, exact TTS job
instance. It reuses the existing submission and job-status boundaries from
``shared_ingress_tts`` and the exact-instance routing authority from
``tts_route``. The lifecycle handle is immutable and pins the exact
registration that was resolved at submission time; every status advancement
re-resolves that pinned registration and issues exactly one status request
with the raw job id, leaving URL quoting to the status adapter.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import json
from math import isfinite
from types import MappingProxyType
from time import monotonic as _monotonic, sleep as _sleep
from typing import Any, Callable, Mapping, Optional

from .shared_ingress_tts import (
    TtsIngressArtifactBytesOutcome,
    TtsIngressCancellationOutcome,
    TtsIngressJobStatusOutcome,
    TtsIngressRoutingError,
    TtsIngressSynthesisSubmissionOutcome,
    cancel_tts_through_ingress,
    get_tts_artifact_bytes_through_ingress,
    get_tts_job_status_through_ingress,
    submit_tts_synthesis_through_ingress,
)
from .adapters import BinaryGetTransport, GetTransport
from .adapters.tts import (
    TtsArtifactBytesError,
    TtsArtifactBytesResult,
    PostTransport,
    TtsCancellationResult,
    TtsJobStatusError,
    TtsJobStatusResult,
    TtsSynthesisSubmissionRequest,
    TtsSynthesisSubmissionResult,
)
from .contract_spine import CapabilityInvocation, CapabilityRegistration
from .shared_ingress import SharedIngressGateway
from .tts_route import (
    TTS_ROUTE_AMBIGUOUS,
    TTS_ROUTE_EXPIRED,
    TTS_ROUTE_INVALID,
    TTS_ROUTE_MISSING,
    TTS_ROUTE_SUCCESS,
    TtsRouteOutcome,
    resolve_tts_route,
)
from .tts_cancel_router import (
    ROUTED_TTS_CANCEL_RESPONSE,
    ROUTED_TTS_CANCEL_SUCCESS,
    ROUTED_TTS_CANCEL_TRANSPORT,
)

# ---------------------------------------------------------------------------
# Public outcome constants
# ---------------------------------------------------------------------------

TTS_JOB_START_SUCCESS = "tts_job_start_success"
TTS_JOB_START_MISSING = "tts_job_start_missing"
TTS_JOB_START_AMBIGUOUS = "tts_job_start_ambiguous"
TTS_JOB_START_EXPIRED = "tts_job_start_expired"
TTS_JOB_START_INVALID = "tts_job_start_invalid"
TTS_JOB_START_TRANSPORT = "tts_job_start_transport"

TTS_JOB_STATUS_SUCCESS = "tts_job_status_success"
TTS_JOB_STATUS_MISSING = "tts_job_status_missing"
TTS_JOB_STATUS_AMBIGUOUS = "tts_job_status_ambiguous"
TTS_JOB_STATUS_EXPIRED = "tts_job_status_expired"
TTS_JOB_STATUS_INVALID = "tts_job_status_invalid"
TTS_JOB_STATUS_TRANSPORT = "tts_job_status_transport"

TTS_JOB_CANCEL_SUCCESS = "tts_job_cancel_success"
TTS_JOB_CANCEL_MISSING = "tts_job_cancel_missing"
TTS_JOB_CANCEL_AMBIGUOUS = "tts_job_cancel_ambiguous"
TTS_JOB_CANCEL_EXPIRED = "tts_job_cancel_expired"
TTS_JOB_CANCEL_INVALID = "tts_job_cancel_invalid"
TTS_JOB_CANCEL_TRANSPORT = "tts_job_cancel_transport"
TTS_JOB_CANCEL_RESPONSE = "tts_job_cancel_response"

TTS_JOB_WAIT_SUCCESS = "tts_job_wait_success"
TTS_JOB_WAIT_FAILURE = "tts_job_wait_failure"
TTS_JOB_WAIT_TIMEOUT = "tts_job_wait_timeout"
TTS_JOB_WAIT_ERROR = "tts_job_wait_error"
TTS_JOB_WAIT_INVALID = "tts_job_wait_invalid"

TTS_JOB_ARTIFACT_SUCCESS = "tts_job_artifact_success"
TTS_JOB_ARTIFACT_MISSING = "tts_job_artifact_missing"
TTS_JOB_ARTIFACT_AMBIGUOUS = "tts_job_artifact_ambiguous"
TTS_JOB_ARTIFACT_EXPIRED = "tts_job_artifact_expired"
TTS_JOB_ARTIFACT_INVALID = "tts_job_artifact_invalid"
TTS_JOB_ARTIFACT_TRANSPORT = "tts_job_artifact_transport"
TTS_JOB_ARTIFACT_RESPONSE = "tts_job_artifact_response"

# The TTS gateway reports its lifecycle using the ``state`` member of the
# immutable status payload.  Keep the recognised terminal vocabulary narrow:
# unknown states remain pollable rather than being guessed as terminal.
TTS_JOB_TERMINAL_SUCCESS_STATES = frozenset(("completed", "succeeded", "success"))
TTS_JOB_TERMINAL_FAILURE_STATES = frozenset(("cancelled", "canceled", "failed", "error"))

# ---------------------------------------------------------------------------
# Immutable lifecycle handle
# ---------------------------------------------------------------------------

TTS_JOB_LIFECYCLE_CHECKPOINT_SCHEMA_VERSION = 1
_TTS_JOB_LIFECYCLE_CHECKPOINT_FIELDS = frozenset(
    ("schema_version", "build_id", "instance_id", "capability_id", "model", "job_id", "registration")
)


@dataclass(frozen=True)
class TtsJobLifecycleHandle:
    """Immutable handle pinning one exact TTS job instance.

    The handle is immutable (frozen dataclass) and carries the build_id,
    instance_id, capability_id, model, and the server-issued job_id. It also
    pins the exact registration that was resolved at submission time so that
    status advancement re-resolves the same exact authority.
    """

    build_id: str
    instance_id: str
    capability_id: str
    model: str
    job_id: str
    registration: Any = field(compare=False, repr=False)

    def __post_init__(self) -> None:
        # Do not retain mutable objects owned by a resolver or caller.
        object.__setattr__(self, "registration", _freeze_registration(self.registration))

    def as_dict(self) -> dict[str, Any]:
        """Return the strict, storage-agnostic checkpoint representation."""
        if any(
            type(getattr(self, key)) is not str or not getattr(self, key)
            for key in ("build_id", "instance_id", "capability_id", "model", "job_id")
        ):
            raise ValueError("checkpoint identity and job fields must be non-empty strings")
        registration = _checkpoint_registration(self.registration)
        if any(
            getattr(registration, key) != getattr(self, key)
            for key in ("build_id", "instance_id", "capability_id")
        ):
            raise ValueError("checkpoint registration identity does not match handle")
        return {
            "schema_version": TTS_JOB_LIFECYCLE_CHECKPOINT_SCHEMA_VERSION,
            "build_id": self.build_id,
            "instance_id": self.instance_id,
            "capability_id": self.capability_id,
            "model": self.model,
            "job_id": self.job_id,
            "registration": registration.as_dict(),
        }

    def to_json(self) -> bytes:
        """Encode a deterministic compact UTF-8 checkpoint."""
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "TtsJobLifecycleHandle":
        """Restore a handle, rejecting every schema and identity deviation."""
        if not isinstance(value, Mapping):
            raise TypeError("$: TTS job checkpoint must be an object")
        if set(value) != _TTS_JOB_LIFECYCLE_CHECKPOINT_FIELDS:
            raise ValueError("$: TTS job checkpoint has missing or unknown fields")
        if type(value["schema_version"]) is not int or value["schema_version"] != TTS_JOB_LIFECYCLE_CHECKPOINT_SCHEMA_VERSION:
            raise ValueError("$.schema_version: unsupported TTS job checkpoint version")
        fields = ("build_id", "instance_id", "capability_id", "model", "job_id")
        if any(type(value[key]) is not str or not value[key] for key in fields):
            raise ValueError("$: checkpoint identity and job fields must be non-empty strings")
        registration = _checkpoint_registration(value["registration"])
        for key in ("build_id", "instance_id", "capability_id"):
            if getattr(registration, key) != value[key]:
                raise ValueError("$: checkpoint handle identity does not match registration")
        return cls(
            build_id=value["build_id"],
            instance_id=value["instance_id"],
            capability_id=value["capability_id"],
            model=value["model"],
            job_id=value["job_id"],
            registration=registration,
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "TtsJobLifecycleHandle":
        if not isinstance(data, (bytes, str)):
            raise TypeError("$: checkpoint JSON must be bytes or str")
        try:
            decoded = data.decode("utf-8") if isinstance(data, bytes) else data
            value = json.loads(decoded, object_pairs_hook=_reject_duplicate_json_keys)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("$: malformed TTS job checkpoint JSON") from error
        return cls.from_dict(value)

    # Retain the original checkpoint-prefixed names as compatibility aliases
    # while exposing the intended public codec surface above.
    to_checkpoint_dict = as_dict
    to_checkpoint_json = to_json
    from_checkpoint_dict = from_dict
    from_checkpoint_json = from_json


@dataclass(frozen=True)
class TtsJobStartOutcome:
    """Outcome of a lifecycle start attempt."""

    status: str
    handle: Optional[TtsJobLifecycleHandle] = None
    error: Optional[Any] = None


@dataclass(frozen=True)
class TtsJobStatusOutcome:
    """Outcome of a lifecycle status advancement."""

    status: str
    result: Optional[TtsIngressJobStatusOutcome] = None
    error: Optional[Any] = None


@dataclass(frozen=True)
class TtsJobCancellationOutcome:
    """Outcome of cancelling the one job represented by a lifecycle handle."""

    status: str
    result: Optional[TtsIngressCancellationOutcome] = None
    error: Optional[Any] = None


@dataclass(frozen=True)
class TtsJobWaitOutcome:
    """Immutable result of synchronously waiting for one exact TTS job.

    ``result`` is the last successful, typed status result.  It is present
    for terminal and timeout outcomes; errors retain their original typed
    error object in ``error``.
    """

    status: str
    result: Optional[TtsIngressJobStatusOutcome] = None
    error: Optional[Any] = None


@dataclass(frozen=True)
class TtsJobArtifactOutcome:
    """Immutable outcome for retrieving one artifact owned by one job handle."""

    status: str
    result: Optional[TtsIngressArtifactBytesOutcome] = None
    error: Optional[Any] = None


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _freeze_registration(value: Any) -> Any:
    """Take a recursive, read-only snapshot of caller-owned registration data."""
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze_registration(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze_registration(item) for item in value)
    if isinstance(value, tuple):
        return tuple(_freeze_registration(item) for item in value)
    if isinstance(value, set):
        return frozenset(_freeze_registration(item) for item in value)
    return deepcopy(value)


def _checkpoint_registration(value: Any) -> CapabilityRegistration:
    """Coerce and strictly validate the pinned registration for checkpointing."""
    if isinstance(value, CapabilityRegistration):
        return value
    if isinstance(value, Mapping):
        try:
            return CapabilityRegistration.from_dict(dict(value))
        except (TypeError, ValueError, KeyError) as error:
            raise ValueError("$.registration: malformed capability registration") from error
    raise TypeError("$.registration: capability registration must be an object")


def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("$: checkpoint JSON contains duplicate fields")
    return value


def _route_error_from_outcome(outcome: TtsRouteOutcome) -> Optional[TtsIngressRoutingError]:
    """Map a routing outcome to the existing typed routing error."""
    route_status = getattr(outcome, "kind", getattr(outcome, "status", None))
    if route_status == TTS_ROUTE_SUCCESS:
        # A successful route without a registration is not an exact authority.
        # Treat malformed injected boundaries like any other invalid route so
        # lifecycle operations cannot invoke a sibling or unbound backend.
        if getattr(outcome, "registration", None) is None:
            return TtsIngressRoutingError(
                TTS_ROUTE_INVALID,
                "successful route outcome has no registration",
            )
        return None
    return TtsIngressRoutingError(
        route_status or TTS_ROUTE_INVALID,
        getattr(outcome, "detail", getattr(outcome, "message", "invalid route outcome")),
    )


def _is_successful_submission(outcome: Any) -> bool:
    """Recognise both the production accepted-job result and test boundaries."""
    # Production uses the typed result with ``status == "submitted"``, not
    # the test-boundary ``status == "success"`` convention.
    if isinstance(outcome, TtsSynthesisSubmissionResult):
        return bool(outcome.job_id)
    return (
        isinstance(getattr(outcome, "job_id", None), str)
        and bool(outcome.job_id)
        and not isinstance(outcome, TtsIngressRoutingError)
        and getattr(outcome, "status", "success") == "success"
    )


def _is_successful_status(outcome: Any) -> bool:
    """Production status results have no status field; errors do."""
    if isinstance(outcome, (TtsIngressRoutingError, TtsJobStatusError)):
        return False
    if isinstance(outcome, TtsJobStatusResult):
        return True
    return (
        not (hasattr(outcome, "code") and hasattr(outcome, "message"))
        and getattr(outcome, "status", "success") == "success"
    )


def _cancellation_status(outcome: Any) -> str:
    """Translate the existing cancellation boundary without rewriting it."""
    kind = getattr(outcome, "kind", getattr(outcome, "status", None))
    if isinstance(outcome, TtsCancellationResult) or kind in (
        ROUTED_TTS_CANCEL_SUCCESS,
        "success",
    ):
        return TTS_JOB_CANCEL_SUCCESS
    if kind == ROUTED_TTS_CANCEL_TRANSPORT or getattr(outcome, "code", None) == "transport_failure":
        return TTS_JOB_CANCEL_TRANSPORT
    if kind == ROUTED_TTS_CANCEL_RESPONSE:
        return TTS_JOB_CANCEL_RESPONSE
    return TTS_JOB_CANCEL_RESPONSE


def _validate_wait_timing(timeout: float, polling_interval: float) -> Optional[ValueError]:
    """Return a deterministic validation error without touching boundaries."""
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        return ValueError("timeout must be a finite non-negative number")
    if not isfinite(timeout) or timeout < 0:
        return ValueError("timeout must be a finite non-negative number")
    if isinstance(polling_interval, bool) or not isinstance(polling_interval, (int, float)):
        return ValueError("polling_interval must be a finite positive number")
    if not isfinite(polling_interval) or polling_interval <= 0:
        return ValueError("polling_interval must be a finite positive number")
    return None


def _status_state(result: Any) -> Optional[str]:
    """Extract a recognised status payload shape without accepting guesses."""
    if not isinstance(result, TtsJobStatusResult) or not isinstance(result.payload, Mapping):
        return None
    state = result.payload.get("state")
    return state if isinstance(state, str) and state else None

# ---------------------------------------------------------------------------
# Lifecycle entry points
# ---------------------------------------------------------------------------


def start_tts_job(
    *,
    build_id: Optional[str] = None,
    instance_id: Optional[str] = None,
    capability_id: Optional[str] = None,
    model: Optional[str] = None,
    submission: Callable[..., TtsIngressSynthesisSubmissionOutcome] = submit_tts_synthesis_through_ingress,
    route: Callable[..., TtsRouteOutcome] = resolve_tts_route,
    gateway: Optional[SharedIngressGateway] = None,
    request: Optional[TtsSynthesisSubmissionRequest] = None,
    now: Optional[int] = None,
    transport: Optional[PostTransport] = None,
) -> TtsJobStartOutcome:
    """Start an exact TTS job instance.

    Resolves the exact registration for the requested instance from the
    gateway authority, then invokes the existing submission boundary exactly
    once with the typed request and transport. The handle is returned only
    from the successful submission result and pins the resolved registration.
    """
    production = any(value is not None for value in (gateway, request, now, transport))
    if production and not isinstance(gateway, SharedIngressGateway):
        error = TtsIngressRoutingError(
            TTS_ROUTE_INVALID,
            "gateway must be a SharedIngressGateway",
        )
        return TtsJobStartOutcome(status=error.code, error=error)
    if production and not isinstance(request, TtsSynthesisSubmissionRequest):
        error = TtsIngressRoutingError(
            TTS_ROUTE_INVALID,
            "request must be a TtsSynthesisSubmissionRequest",
        )
        return TtsJobStartOutcome(status=error.code, error=error)
    if production and not isinstance(request.invocation, CapabilityInvocation):
        error = TtsIngressRoutingError(
            TTS_ROUTE_INVALID,
            "request invocation must be a CapabilityInvocation",
        )
        return TtsJobStartOutcome(status=error.code, error=error)

    if production:
        invocation = request.invocation
        build_id = invocation.build_id
        instance_id = invocation.instance_id
        capability_id = invocation.capability_id
        model = request.model
    elif not all(isinstance(value, str) and value for value in (build_id, instance_id, capability_id, model)):
        error = TtsIngressRoutingError(
            TTS_ROUTE_INVALID,
            "build_id, instance_id, capability_id, and model are required",
        )
        return TtsJobStartOutcome(status=error.code, error=error)

    if production:
        route_outcome = route(
            gateway.authority,
            build_id=build_id,
            instance_id=instance_id,
            capability_id=capability_id,
            now=now,
        )
    else:
        route_outcome = route(
            build_id=build_id,
            instance_id=instance_id,
            capability_id=capability_id,
        )
    route_error = _route_error_from_outcome(route_outcome)
    if route_error is not None:
        return TtsJobStartOutcome(status=route_error.code, error=route_error)

    registration = route_outcome.registration
    if production:
        submission_outcome = submission(gateway, request, now=now, transport=transport)
    else:
        submission_outcome = submission(
            build_id=build_id,
            instance_id=instance_id,
            capability_id=capability_id,
            model=model,
            registration=registration,
        )
    if not _is_successful_submission(submission_outcome):
        return TtsJobStartOutcome(
            status=TTS_JOB_START_TRANSPORT,
            error=getattr(submission_outcome, "error", submission_outcome),
        )

    handle = TtsJobLifecycleHandle(
        build_id=build_id,
        instance_id=instance_id,
        capability_id=capability_id,
        model=model,
        job_id=submission_outcome.job_id,
        registration=registration,
    )
    return TtsJobStartOutcome(status=TTS_JOB_START_SUCCESS, handle=handle)


def advance_tts_job_status(
    handle: TtsJobLifecycleHandle,
    *,
    status: Callable[..., TtsIngressJobStatusOutcome] = get_tts_job_status_through_ingress,
    route: Callable[..., TtsRouteOutcome] = resolve_tts_route,
    gateway: Optional[SharedIngressGateway] = None,
    now: Optional[int] = None,
    transport: Optional[GetTransport] = None,
    request_timeout: Optional[float] = None,
) -> TtsJobStatusOutcome:
    """Advance the status of a pinned exact TTS job instance.

    Re-resolves the handle's pinned exact registration from the gateway
    authority and invokes the existing job-status boundary exactly once with
    the raw job id and transport.
    """
    production = any(value is not None for value in (gateway, now, transport))
    if production and not isinstance(gateway, SharedIngressGateway):
        error = TtsIngressRoutingError(
            TTS_ROUTE_INVALID,
            "gateway must be a SharedIngressGateway",
        )
        return TtsJobStatusOutcome(status=TTS_JOB_STATUS_INVALID, error=error)

    if production:
        route_outcome = route(
            gateway.authority,
            build_id=handle.build_id,
            instance_id=handle.instance_id,
            capability_id=handle.capability_id,
            now=now,
        )
    else:
        route_outcome = route(
            build_id=handle.build_id,
            instance_id=handle.instance_id,
            capability_id=handle.capability_id,
            registration=handle.registration,
        )
    route_error = _route_error_from_outcome(route_outcome)
    if route_error is not None:
        return TtsJobStatusOutcome(status=route_error.code, error=route_error)

    # A newly resolved registration is authority only when it is the exact
    # immutable snapshot pinned at submission.  In particular, a restored
    # endpoint must not receive a job-id belonging to its predecessor.
    if _freeze_registration(route_outcome.registration) != handle.registration:
        error = TtsIngressRoutingError(
            TTS_ROUTE_MISSING,
            "resolved registration does not match the pinned job authority",
        )
        return TtsJobStatusOutcome(status=error.code, error=error)

    if production:
        status_kwargs = dict(
            gateway=gateway,
            build_id=handle.build_id,
            instance_id=handle.instance_id,
            capability_id=handle.capability_id,
            job_id=handle.job_id,
            now=now,
            transport=transport,
        )
        if request_timeout is not None:
            status_kwargs["request_timeout"] = request_timeout
        status_outcome = status(**status_kwargs)
    else:
        status_outcome = status(
            build_id=handle.build_id,
            instance_id=handle.instance_id,
            capability_id=handle.capability_id,
            job_id=handle.job_id,
            registration=route_outcome.registration,
        )
    if not _is_successful_status(status_outcome):
        return TtsJobStatusOutcome(
            status=TTS_JOB_STATUS_TRANSPORT,
            # The ingress status union already carries typed adapter errors;
            # retain that object rather than discarding it for a nested field.
            error=status_outcome,
        )

    return TtsJobStatusOutcome(status=TTS_JOB_STATUS_SUCCESS, result=status_outcome)


def wait_for_tts_job(
    handle: TtsJobLifecycleHandle,
    *,
    timeout: float,
    polling_interval: float,
    status: Callable[..., TtsIngressJobStatusOutcome] = get_tts_job_status_through_ingress,
    route: Callable[..., TtsRouteOutcome] = resolve_tts_route,
    gateway: Optional[SharedIngressGateway] = None,
    now: Optional[int] = None,
    transport: Optional[GetTransport] = None,
    now_provider: Optional[Callable[[], int]] = None,
    sleeper: Callable[[float], None] = _sleep,
    monotonic: Callable[[], float] = _monotonic,
) -> TtsJobWaitOutcome:
    """Synchronously observe an exact TTS job until terminal or deadline.

    Each observation is delegated to :func:`advance_tts_job_status`, retaining
    its exact route and pinned-registration checks.  The function never
    cancels a timed-out job and performs all waiting through injected time
    primitives for deterministic callers and tests.
    """
    timing_error = _validate_wait_timing(timeout, polling_interval)
    if timing_error is not None:
        return TtsJobWaitOutcome(status=TTS_JOB_WAIT_INVALID, error=timing_error)
    production = any(value is not None for value in (gateway, now, transport))
    if production and timeout > 0 and not callable(now_provider):
        return TtsJobWaitOutcome(
            status=TTS_JOB_WAIT_INVALID,
            error=ValueError("now_provider is required for bounded production waiting"),
        )

    deadline = monotonic() + timeout
    last_result: Any = None
    while True:
        remaining = deadline - monotonic()
        if remaining <= 0:
            return TtsJobWaitOutcome(
                status=TTS_JOB_WAIT_TIMEOUT,
                result=last_result,
            )
        poll_now = now_provider() if now_provider is not None else now
        observation = advance_tts_job_status(
            handle,
            status=status,
            route=route,
            gateway=gateway,
            now=poll_now,
            transport=transport,
            request_timeout=remaining,
        )
        if observation.status != TTS_JOB_STATUS_SUCCESS:
            return TtsJobWaitOutcome(status=TTS_JOB_WAIT_ERROR, error=observation.error)

        result = observation.result
        last_result = result
        state = _status_state(result)
        if state is None:
            return TtsJobWaitOutcome(
                status=TTS_JOB_WAIT_ERROR,
                error=ValueError("TTS job status result has no usable state"),
            )
        if state in TTS_JOB_TERMINAL_SUCCESS_STATES:
            return TtsJobWaitOutcome(status=TTS_JOB_WAIT_SUCCESS, result=result)
        if state in TTS_JOB_TERMINAL_FAILURE_STATES:
            return TtsJobWaitOutcome(status=TTS_JOB_WAIT_FAILURE, result=result)

        remaining = deadline - monotonic()
        if remaining <= 0:
            return TtsJobWaitOutcome(status=TTS_JOB_WAIT_TIMEOUT, result=result)
        sleeper(min(polling_interval, remaining))


def cancel_tts_job(
    handle: TtsJobLifecycleHandle,
    gateway: SharedIngressGateway,
    *,
    now: int,
    transport: PostTransport,
    cancellation: Callable[..., TtsIngressCancellationOutcome] = cancel_tts_through_ingress,
    route: Callable[..., TtsRouteOutcome] = resolve_tts_route,
) -> TtsJobCancellationOutcome:
    """Cancel exactly the job and registration pinned by ``handle``.

    The current registration must still resolve to the immutable authority
    snapshot stored at submission.  This check happens before the single
    cancellation call, so a replacement or sibling instance never receives
    this job id.
    """
    if not isinstance(gateway, SharedIngressGateway):
        error = TtsIngressRoutingError(
            TTS_ROUTE_INVALID,
            "gateway must be a SharedIngressGateway",
        )
        return TtsJobCancellationOutcome(status=error.code, error=error)

    # ``resolve_tts_route`` owns route selection and therefore receives the
    # authority state and clock it actually requires.  The pinned snapshot is
    # compared only after that real resolution; it is never offered as a route
    # selection input.
    route_outcome = route(
        gateway.authority,
        build_id=handle.build_id,
        instance_id=handle.instance_id,
        capability_id=handle.capability_id,
        now=now,
    )
    route_error = _route_error_from_outcome(route_outcome)
    if route_error is not None:
        return TtsJobCancellationOutcome(status=route_error.code, error=route_error)

    if _freeze_registration(route_outcome.registration) != handle.registration:
        error = TtsIngressRoutingError(
            TTS_ROUTE_MISSING,
            "resolved registration does not match the pinned job authority",
        )
        return TtsJobCancellationOutcome(status=error.code, error=error)

    # The ingress boundary owns the one exact-instance POST.  It is given its
    # real composition inputs rather than the registration snapshot, which is
    # authority for the preflight comparison only.
    cancellation_outcome = cancellation(
        gateway,
        build_id=handle.build_id,
        instance_id=handle.instance_id,
        capability_id=handle.capability_id,
        model=handle.model,
        job_id=handle.job_id,
        now=now,
        transport=transport,
    )
    outcome_status = _cancellation_status(cancellation_outcome)
    if outcome_status == TTS_JOB_CANCEL_SUCCESS:
        return TtsJobCancellationOutcome(
            status=outcome_status,
            result=cancellation_outcome,
        )
    return TtsJobCancellationOutcome(status=outcome_status, error=cancellation_outcome)


def get_tts_job_artifact(
    handle: TtsJobLifecycleHandle,
    gateway: SharedIngressGateway,
    *,
    artifact_id: str,
    max_bytes: int,
    now: int,
    transport: BinaryGetTransport,
    artifact_bytes: Callable[..., TtsIngressArtifactBytesOutcome] = get_tts_artifact_bytes_through_ingress,
) -> TtsJobArtifactOutcome:
    """Retrieve exactly one bounded artifact for an exact lifecycle handle.

    The shared-ingress byte boundary is the sole routing authority.  It is
    given the handle's pinned registration as ``expected_registration`` so its
    single resolution both re-resolves the exact instance and rejects any
    replacement or sibling registration before any transport call.  No second
    route decision is made here.  The boundary's typed routing outcome remains
    a pre-transport lifecycle failure, while all byte-boundary outcomes retain
    their exact semantics.
    """
    if not isinstance(handle, TtsJobLifecycleHandle):
        error = TtsIngressRoutingError(TTS_ROUTE_INVALID, "handle must be a TtsJobLifecycleHandle")
        return TtsJobArtifactOutcome(TTS_JOB_ARTIFACT_INVALID, error=error)
    if not isinstance(artifact_id, str) or not artifact_id:
        return TtsJobArtifactOutcome(
            TTS_JOB_ARTIFACT_INVALID,
            error=ValueError("artifact_id must be a non-empty string"),
        )
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        return TtsJobArtifactOutcome(
            TTS_JOB_ARTIFACT_INVALID,
            error=ValueError("max_bytes must be a positive integer"),
        )
    if not isinstance(gateway, SharedIngressGateway):
        error = TtsIngressRoutingError(TTS_ROUTE_INVALID, "gateway must be a SharedIngressGateway")
        return TtsJobArtifactOutcome(TTS_JOB_ARTIFACT_INVALID, error=error)

    outcome = artifact_bytes(
        gateway,
        build_id=handle.build_id,
        instance_id=handle.instance_id,
        capability_id=handle.capability_id,
        artifact_id=artifact_id,
        max_bytes=max_bytes,
        now=now,
        transport=transport,
        expected_registration=handle.registration,
    )
    if isinstance(outcome, TtsIngressRoutingError):
        status = {
            TTS_ROUTE_MISSING: TTS_JOB_ARTIFACT_MISSING,
            TTS_ROUTE_AMBIGUOUS: TTS_JOB_ARTIFACT_AMBIGUOUS,
            TTS_ROUTE_EXPIRED: TTS_JOB_ARTIFACT_EXPIRED,
        }.get(outcome.code, TTS_JOB_ARTIFACT_INVALID)
        return TtsJobArtifactOutcome(status, error=outcome)
    if isinstance(outcome, TtsArtifactBytesResult):
        return TtsJobArtifactOutcome(TTS_JOB_ARTIFACT_SUCCESS, result=outcome)
    if isinstance(outcome, TtsArtifactBytesError):
        if outcome.code == "transport_failure":
            status = TTS_JOB_ARTIFACT_TRANSPORT
        elif outcome.code == "http_error" and outcome.status_code == 404:
            status = TTS_JOB_ARTIFACT_MISSING
        else:
            status = TTS_JOB_ARTIFACT_RESPONSE
        return TtsJobArtifactOutcome(status, error=outcome)
    return TtsJobArtifactOutcome(TTS_JOB_ARTIFACT_RESPONSE, error=outcome)
