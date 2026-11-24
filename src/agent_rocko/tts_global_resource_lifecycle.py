"""Global-resource ownership for exact, asynchronous TTS job lifecycles."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from .adapters import GetTransport, PostTransport
from .adapters.tts import TtsSynthesisSubmissionRequest
from .bounded_json import loads_bounded_json
from .global_resource_broker import GlobalResourceBroker
from .global_resource_contracts import (
    MAX_GLOBAL_RESOURCE_JSON_BYTES,
    MAX_RESOURCE_LEASE_DURATION_NS,
    GlobalResourceAdmissionOutcome,
    GlobalResourceLeaseReceipt,
    GlobalResourceRequest,
)
from .shared_ingress import SharedIngressGateway
from .tts_job_lifecycle import (
    TTS_JOB_CANCEL_SUCCESS,
    TTS_JOB_START_SUCCESS,
    TTS_JOB_WAIT_FAILURE,
    TTS_JOB_WAIT_SUCCESS,
    TtsJobLifecycleHandle,
    TtsJobCancellationOutcome,
    TtsJobStartOutcome,
    TtsJobWaitOutcome,
    cancel_tts_job,
    start_tts_job,
    wait_for_tts_job,
)


TTS_GLOBAL_RESOURCE_SCHEMA_VERSION = 1
TTS_GLOBAL_RESOURCE_ADMITTED = "tts_global_resource_admitted"
TTS_GLOBAL_RESOURCE_BACKPRESSURE = "tts_global_resource_backpressure"
TTS_GLOBAL_RESOURCE_START_FAILED = "tts_global_resource_start_failed"
TTS_GLOBAL_RESOURCE_TERMINAL = "tts_global_resource_terminal"
TTS_GLOBAL_RESOURCE_RETAINED = "tts_global_resource_retained"
_HANDLE_FIELDS = (
    "schema_version",
    "tts_job",
    "resource_receipt",
    "activity_id",
)


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    encoded = json.dumps(
        dict(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > MAX_GLOBAL_RESOURCE_JSON_BYTES:
        raise ValueError("governed TTS job handle exceeds its JSON limit")
    return encoded


@dataclass(frozen=True)
class GlobalResourceTtsJobHandle:
    """Restartable ownership of one exact TTS job and resource lease."""

    schema_version: int
    tts_job: TtsJobLifecycleHandle
    resource_receipt: GlobalResourceLeaseReceipt
    activity_id: str

    def __post_init__(self) -> None:
        if self.schema_version != TTS_GLOBAL_RESOURCE_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        if not isinstance(self.tts_job, TtsJobLifecycleHandle):
            object.__setattr__(
                self,
                "tts_job",
                TtsJobLifecycleHandle.from_dict(self.tts_job),
            )
        if not isinstance(self.resource_receipt, GlobalResourceLeaseReceipt):
            object.__setattr__(
                self,
                "resource_receipt",
                GlobalResourceLeaseReceipt.from_dict(self.resource_receipt),
            )
        if self.resource_receipt.request.workload_kind != "tts":
            raise ValueError("resource receipt must own a TTS workload")
        if (
            not isinstance(self.activity_id, str)
            or not self.activity_id.startswith("tts-job-")
            or len(self.activity_id) != 72
        ):
            raise ValueError("activity_id must be a canonical TTS job activity id")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "tts_job": self.tts_job.as_dict(),
            "resource_receipt": self.resource_receipt.as_dict(),
            "activity_id": self.activity_id,
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    @classmethod
    def from_dict(cls, value: Any) -> "GlobalResourceTtsJobHandle":
        if not isinstance(value, Mapping):
            raise TypeError("governed TTS job handle must be an object")
        if tuple(sorted(value)) != tuple(sorted(_HANDLE_FIELDS)):
            raise ValueError("governed TTS job handle has incorrect fields")
        return cls(
            schema_version=value["schema_version"],
            tts_job=TtsJobLifecycleHandle.from_dict(value["tts_job"]),
            resource_receipt=GlobalResourceLeaseReceipt.from_dict(
                value["resource_receipt"]
            ),
            activity_id=value["activity_id"],
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "GlobalResourceTtsJobHandle":
        return cls.from_dict(
            loads_bounded_json(data, max_bytes=MAX_GLOBAL_RESOURCE_JSON_BYTES)
        )


@dataclass(frozen=True)
class GlobalResourceTtsStartOutcome:
    status: str
    resource: GlobalResourceAdmissionOutcome
    tts: TtsJobStartOutcome | None = None
    handle: GlobalResourceTtsJobHandle | None = None


@dataclass(frozen=True)
class GlobalResourceTtsWaitOutcome:
    status: str
    handle: GlobalResourceTtsJobHandle
    tts: TtsJobWaitOutcome


@dataclass(frozen=True)
class GlobalResourceTtsCancellationOutcome:
    status: str
    handle: GlobalResourceTtsJobHandle
    tts: TtsJobCancellationOutcome


def _release(
    broker: GlobalResourceBroker,
    receipt: GlobalResourceLeaseReceipt,
    *,
    now_ns: int,
    reason: str,
) -> None:
    broker.release(
        lease_id=receipt.lease_id,
        fencing_token=receipt.fencing_token,
        owner_instance_id=receipt.request.owner_instance_id,
        operation_id=receipt.request.operation_id,
        now_ns=now_ns,
        reason=reason,
    )


def _activity_id(request: GlobalResourceRequest) -> str:
    return "tts-job-" + hashlib.sha256(request.to_json()).hexdigest()


def _confirm_activity(
    broker: GlobalResourceBroker,
    receipt: GlobalResourceLeaseReceipt,
    activity_id: str,
    *,
    now_ns: int,
    reason: str,
) -> None:
    broker.confirm_activity_stopped(
        lease_id=receipt.lease_id,
        fencing_token=receipt.fencing_token,
        owner_instance_id=receipt.request.owner_instance_id,
        operation_id=receipt.request.operation_id,
        activity_kind="tts_job",
        activity_id=activity_id,
        now_ns=now_ns,
        reason=reason,
    )


def start_global_resource_tts_job(
    broker: GlobalResourceBroker,
    resource_request: GlobalResourceRequest,
    *,
    gateway: SharedIngressGateway,
    request: TtsSynthesisSubmissionRequest,
    now: int,
    transport: PostTransport,
    clock_ns: Callable[[], int],
    starter: Callable[..., TtsJobStartOutcome] = start_tts_job,
) -> GlobalResourceTtsStartOutcome:
    """Reserve globally before submitting one exact asynchronous TTS job."""

    if not isinstance(broker, GlobalResourceBroker):
        raise TypeError("broker must be a GlobalResourceBroker")
    if not isinstance(resource_request, GlobalResourceRequest):
        raise TypeError("resource_request must be a GlobalResourceRequest")
    if resource_request.workload_kind != "tts":
        raise ValueError("resource_request must identify a TTS workload")
    if not callable(clock_ns):
        raise TypeError("clock_ns must be callable")
    now_ns = clock_ns()
    admitted = broker.admit(resource_request, now_ns=now_ns)
    if not admitted.admitted or admitted.receipt is None:
        return GlobalResourceTtsStartOutcome(
            status=TTS_GLOBAL_RESOURCE_BACKPRESSURE,
            resource=admitted,
        )
    activity_id = _activity_id(resource_request)
    broker.bind_activity(
        admitted.receipt,
        activity_kind="tts_job",
        activity_id=activity_id,
        now_ns=clock_ns(),
    )
    try:
        started = starter(
            gateway=gateway,
            request=request,
            now=now,
            transport=transport,
        )
    except BaseException:
        _confirm_activity(
            broker,
            admitted.receipt,
            activity_id,
            now_ns=clock_ns(),
            reason="tts_submission_raised",
        )
        _release(
            broker,
            admitted.receipt,
            now_ns=clock_ns(),
            reason="tts_submission_raised",
        )
        raise
    if started.status != TTS_JOB_START_SUCCESS or started.handle is None:
        _confirm_activity(
            broker,
            admitted.receipt,
            activity_id,
            now_ns=clock_ns(),
            reason="tts_submission_failed",
        )
        _release(
            broker,
            admitted.receipt,
            now_ns=clock_ns(),
            reason="tts_submission_failed",
        )
        return GlobalResourceTtsStartOutcome(
            status=TTS_GLOBAL_RESOURCE_START_FAILED,
            resource=admitted,
            tts=started,
        )
    handle = GlobalResourceTtsJobHandle(
        schema_version=TTS_GLOBAL_RESOURCE_SCHEMA_VERSION,
        tts_job=started.handle,
        resource_receipt=admitted.receipt,
        activity_id=activity_id,
    )
    return GlobalResourceTtsStartOutcome(
        status=TTS_GLOBAL_RESOURCE_ADMITTED,
        resource=admitted,
        tts=started,
        handle=handle,
    )


def wait_global_resource_tts_job(
    broker: GlobalResourceBroker,
    handle: GlobalResourceTtsJobHandle,
    *,
    timeout: float,
    polling_interval: float,
    gateway: SharedIngressGateway,
    now: int,
    transport: GetTransport,
    now_provider: Callable[[], int],
    clock_ns: Callable[[], int],
    sleeper: Callable[[float], None],
    monotonic: Callable[[], float],
    waiter: Callable[..., TtsJobWaitOutcome] = wait_for_tts_job,
    lease_margin_ns: int = 30_000_000_000,
) -> GlobalResourceTtsWaitOutcome:
    """Wait within a renewed lease; retain ownership when status is uncertain."""

    if not isinstance(broker, GlobalResourceBroker):
        raise TypeError("broker must be a GlobalResourceBroker")
    if not isinstance(handle, GlobalResourceTtsJobHandle):
        raise TypeError("handle must be a GlobalResourceTtsJobHandle")
    if not callable(clock_ns):
        raise TypeError("clock_ns must be callable")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise TypeError("timeout must be numeric")
    if not math.isfinite(timeout) or timeout < 0:
        raise ValueError("timeout must be finite and non-negative")
    if (
        isinstance(lease_margin_ns, bool)
        or not isinstance(lease_margin_ns, int)
        or lease_margin_ns < 1
    ):
        raise ValueError("lease_margin_ns must be a positive integer")
    required_duration_ns = math.ceil(timeout * 1_000_000_000) + lease_margin_ns
    if required_duration_ns > MAX_RESOURCE_LEASE_DURATION_NS:
        raise ValueError("timeout plus lease margin exceeds the maximum lease duration")
    now_ns = clock_ns()
    receipt = handle.resource_receipt
    broker.recover_expired(now_ns=now_ns)
    lease_view = broker.lease_view(receipt.lease_id)
    if lease_view.status not in {"active", "cleanup_required"}:
        raise ValueError("TTS resource lease is already terminal")
    if (
        lease_view.status == "active"
        and receipt.expires_at_ns < now_ns + required_duration_ns
    ):
        receipt = broker.renew(
            lease_id=receipt.lease_id,
            fencing_token=receipt.fencing_token,
            owner_instance_id=receipt.request.owner_instance_id,
            now_ns=now_ns,
            lease_duration_ns=required_duration_ns,
        )
        handle = GlobalResourceTtsJobHandle(
            schema_version=handle.schema_version,
            tts_job=handle.tts_job,
            resource_receipt=receipt,
            activity_id=handle.activity_id,
        )
    waited = waiter(
        handle.tts_job,
        timeout=timeout,
        polling_interval=polling_interval,
        gateway=gateway,
        now=now,
        transport=transport,
        now_provider=now_provider,
        sleeper=sleeper,
        monotonic=monotonic,
    )
    if waited.status in {TTS_JOB_WAIT_SUCCESS, TTS_JOB_WAIT_FAILURE}:
        terminal_reason = (
            "tts_job_completed"
            if waited.status == TTS_JOB_WAIT_SUCCESS
            else "tts_job_failed"
        )
        _confirm_activity(
            broker,
            receipt,
            handle.activity_id,
            now_ns=clock_ns(),
            reason=terminal_reason,
        )
        _release(
            broker,
            receipt,
            now_ns=clock_ns(),
            reason=terminal_reason,
        )
        return GlobalResourceTtsWaitOutcome(
            status=TTS_GLOBAL_RESOURCE_TERMINAL,
            handle=handle,
            tts=waited,
        )
    return GlobalResourceTtsWaitOutcome(
        status=TTS_GLOBAL_RESOURCE_RETAINED,
        handle=handle,
        tts=waited,
    )


def cancel_global_resource_tts_job(
    broker: GlobalResourceBroker,
    handle: GlobalResourceTtsJobHandle,
    *,
    gateway: SharedIngressGateway,
    now: int,
    transport: PostTransport,
    clock_ns: Callable[[], int],
    canceller: Callable[..., TtsJobCancellationOutcome] = cancel_tts_job,
) -> GlobalResourceTtsCancellationOutcome:
    """Release TTS capacity only after exact cancellation succeeds."""

    if not isinstance(broker, GlobalResourceBroker):
        raise TypeError("broker must be a GlobalResourceBroker")
    if not isinstance(handle, GlobalResourceTtsJobHandle):
        raise TypeError("handle must be a GlobalResourceTtsJobHandle")
    if not callable(clock_ns):
        raise TypeError("clock_ns must be callable")
    outcome = canceller(
        handle.tts_job,
        gateway,
        now=now,
        transport=transport,
    )
    if outcome.status != TTS_JOB_CANCEL_SUCCESS:
        return GlobalResourceTtsCancellationOutcome(
            status=TTS_GLOBAL_RESOURCE_RETAINED,
            handle=handle,
            tts=outcome,
        )
    _confirm_activity(
        broker,
        handle.resource_receipt,
        handle.activity_id,
        now_ns=clock_ns(),
        reason="tts_job_cancelled",
    )
    _release(
        broker,
        handle.resource_receipt,
        now_ns=clock_ns(),
        reason="tts_job_cancelled",
    )
    return GlobalResourceTtsCancellationOutcome(
        status=TTS_GLOBAL_RESOURCE_TERMINAL,
        handle=handle,
        tts=outcome,
    )


__all__ = [
    "TTS_GLOBAL_RESOURCE_SCHEMA_VERSION",
    "TTS_GLOBAL_RESOURCE_ADMITTED",
    "TTS_GLOBAL_RESOURCE_BACKPRESSURE",
    "TTS_GLOBAL_RESOURCE_START_FAILED",
    "TTS_GLOBAL_RESOURCE_TERMINAL",
    "TTS_GLOBAL_RESOURCE_RETAINED",
    "GlobalResourceTtsJobHandle",
    "GlobalResourceTtsStartOutcome",
    "GlobalResourceTtsWaitOutcome",
    "GlobalResourceTtsCancellationOutcome",
    "cancel_global_resource_tts_job",
    "start_global_resource_tts_job",
    "wait_global_resource_tts_job",
]
