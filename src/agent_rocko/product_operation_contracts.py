"""Product-wide operation, job, event, and error projections.

These contracts are read models.  They deliberately do not own lifecycle
transitions: the durable harness graph, TTS bridge, component transaction, or
other bound source remains authoritative for its own work.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import stat
from collections.abc import Iterator, Mapping, Sequence
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from types import MappingProxyType
from typing import Any, Protocol

from .contract_spine import SessionIdentity, validate_session_identity
from .durable_operation_graph import DurableOperationGraphAuthority
from .global_work_scheduler import project_ready_frontier
from .harness_artifacts import ImmutableHarnessArtifactStore
from .harness_event_store import (
    MAX_HARNESS_STREAM_DIRECTORY_PAGE,
    HarnessEvent,
    HarnessEventPage,
    HarnessEventStore,
)
from .operation_graph_contracts import (
    DurableOperationGraphSnapshot,
    DurableWorkloadState,
)
from .product_operation_identity import (
    MAX_PRODUCT_OPERATION_IDENTITY_CLAIM_BATCH,
    ProductOperationIdentityClaim,
    ProductOperationIdentityRegistry,
)


PRODUCT_OPERATION_SCHEMA_VERSION = 1
PRODUCT_LIFECYCLE_PHASES = (
    "validate",
    "dry_run",
    "submit",
    "admit",
    "start",
    "progress",
    "persist",
    "verify",
    "review",
    "complete",
    "cancel",
    "fail",
    "recover",
    "drain",
    "unload",
    "cleanup",
)
PRODUCT_STEP_STATES = (
    "pending",
    "in_progress",
    "completed",
    "failed",
    "not_applicable",
    "unknown",
)
PRODUCT_OPERATION_STATES = (
    "queued",
    "active",
    "paused",
    "cancel_requested",
    "completed",
    "failed",
    "cancelled",
    "indeterminate",
)
PRODUCT_JOB_STATES = (
    "pending",
    "admitted",
    "running",
    "waiting_children",
    "verifying",
    "reviewing",
    "cancel_requested",
    "completed",
    "failed",
    "cancelled",
    "indeterminate",
)
PRODUCT_TRUTH_STATES = ("known", "unknown", "indeterminate", "not_applicable")
PRODUCT_OPERATION_MODES = ("immediate", "job", "streaming")
MAX_PRODUCT_JOBS = 4096
MAX_PRODUCT_EVENTS = 10_000
MAX_PRODUCT_ERROR_MESSAGE_BYTES = 2048
MAX_PRODUCT_IDEMPOTENCY_KEY_BYTES = 256
MAX_PRODUCT_OPERATION_DIRECTORY_PAGE_SIZE = 100
MAX_PRODUCT_OPERATION_DIRECTORY_ITEMS = 100_000

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$")
_CODE = re.compile(r"^[a-z][a-z0-9_.-]{0,127}$")


def _id(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def normalize_product_idempotency_key(value: Any) -> str:
    """Return one projection-safe idempotency key without changing its identity."""

    if not isinstance(value, str) or not value or not value.isprintable():
        raise ValueError("idempotency_key must be bounded control-free text")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("idempotency_key must be bounded control-free text") from exc
    if len(encoded) > MAX_PRODUCT_IDEMPOTENCY_KEY_BYTES:
        raise ValueError("idempotency_key must be bounded control-free text")
    return value


def _positive(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _nonnegative(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a nonnegative integer")
    return value


def _json_clone(value: Any) -> Any:
    if isinstance(value, Mapping):
        value = {str(key): _json_clone(item) for key, item in value.items()}
    elif isinstance(value, (tuple, list)):
        value = [_json_clone(item) for item in value]
    try:
        return json.loads(
            json.dumps(
                value,
                ensure_ascii=False,
                allow_nan=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        )
    except (RecursionError, TypeError, ValueError) as exc:
        raise ValueError("value must be finite JSON") from exc


def _frozen_mapping(value: Mapping[str, Any], field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or any(not isinstance(key, str) for key in value):
        raise TypeError(f"{field} must be a JSON object with string keys")
    return MappingProxyType(_json_clone(dict(value)))


@dataclass(frozen=True)
class ProductLifecycleStep:
    """Truthful state for one step in the normalized lifecycle vocabulary."""

    phase: str
    state: str
    observed_at_ns: int | None = None
    reason_code: str | None = None

    def __post_init__(self) -> None:
        if self.phase not in PRODUCT_LIFECYCLE_PHASES:
            raise ValueError("lifecycle phase is unsupported")
        if self.state not in PRODUCT_STEP_STATES:
            raise ValueError("lifecycle step state is unsupported")
        if self.observed_at_ns is not None:
            _positive(self.observed_at_ns, "observed_at_ns")
        if self.reason_code is not None and (
            not isinstance(self.reason_code, str)
            or _CODE.fullmatch(self.reason_code) is None
        ):
            raise ValueError("reason_code is invalid")

    def as_dict(self) -> dict[str, Any]:
        return {
            "phase": self.phase,
            "state": self.state,
            "observed_at_ns": self.observed_at_ns,
            "reason_code": self.reason_code,
        }


@dataclass(frozen=True)
class ProductError:
    """Stable safe error returned to local and remote clients."""

    code: str
    message: str
    retryable: bool
    truth_state: str = "known"
    context_id: str | None = None
    details: Mapping[str, Any] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.code, str) or _CODE.fullmatch(self.code) is None:
            raise ValueError("error code is invalid")
        if (
            not isinstance(self.message, str)
            or not self.message
            or len(self.message.encode("utf-8")) > MAX_PRODUCT_ERROR_MESSAGE_BYTES
        ):
            raise ValueError("error message is invalid")
        if not isinstance(self.retryable, bool):
            raise TypeError("retryable must be boolean")
        if self.truth_state not in PRODUCT_TRUTH_STATES:
            raise ValueError("error truth_state is unsupported")
        if self.context_id is not None:
            _id(self.context_id, "context_id")
        if self.details is not None:
            object.__setattr__(
                self, "details", _frozen_mapping(self.details, "details")
            )

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
            "truth_state": self.truth_state,
            "context_id": self.context_id,
            "details": None if self.details is None else _json_clone(self.details),
        }


@dataclass(frozen=True)
class ProductJobSnapshot:
    schema_version: int
    job_id: str
    operation_id: str
    owner_id: str
    source_authority: str
    source_revision: int
    state: str
    phase: str
    attempt: int
    progress_truth: str
    progress_fraction: float | None
    timeout_truth: str
    cancellation_truth: str
    cleanup_truth: str
    resource_request: Mapping[str, Any]
    output_artifact_ids: tuple[str, ...]
    donor_provenance: Mapping[str, Any]
    failure: ProductError | None
    updated_at_ns: int

    def __post_init__(self) -> None:
        if self.schema_version != PRODUCT_OPERATION_SCHEMA_VERSION:
            raise ValueError("job schema_version is unsupported")
        for field in ("job_id", "operation_id", "owner_id", "source_authority"):
            _id(getattr(self, field), field)
        _positive(self.source_revision, "source_revision")
        if self.state not in PRODUCT_JOB_STATES:
            raise ValueError("job state is unsupported")
        if self.phase not in PRODUCT_LIFECYCLE_PHASES:
            raise ValueError("job phase is unsupported")
        _nonnegative(self.attempt, "attempt")
        for field in (
            "progress_truth",
            "timeout_truth",
            "cancellation_truth",
            "cleanup_truth",
        ):
            if getattr(self, field) not in PRODUCT_TRUTH_STATES:
                raise ValueError(f"{field} is unsupported")
        if self.progress_fraction is not None:
            if isinstance(self.progress_fraction, bool) or not isinstance(
                self.progress_fraction, (int, float)
            ):
                raise TypeError("progress_fraction must be numeric or null")
            if not 0.0 <= float(self.progress_fraction) <= 1.0:
                raise ValueError("progress_fraction must be between zero and one")
            object.__setattr__(self, "progress_fraction", float(self.progress_fraction))
        if (self.progress_fraction is None) == (self.progress_truth == "known"):
            raise ValueError("progress value and truth state are inconsistent")
        object.__setattr__(
            self,
            "resource_request",
            _frozen_mapping(self.resource_request, "resource_request"),
        )
        outputs = tuple(self.output_artifact_ids)
        if len(outputs) != len(set(outputs)):
            raise ValueError("output_artifact_ids must be unique")
        for value in outputs:
            _id(value, "output_artifact_id")
        object.__setattr__(self, "output_artifact_ids", outputs)
        object.__setattr__(
            self,
            "donor_provenance",
            _frozen_mapping(self.donor_provenance, "donor_provenance"),
        )
        if self.failure is not None and not isinstance(self.failure, ProductError):
            raise TypeError("failure must be ProductError or null")
        _positive(self.updated_at_ns, "updated_at_ns")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "job_id": self.job_id,
            "operation_id": self.operation_id,
            "owner_id": self.owner_id,
            "source_authority": self.source_authority,
            "source_revision": self.source_revision,
            "state": self.state,
            "phase": self.phase,
            "attempt": self.attempt,
            "progress": {
                "truth": self.progress_truth,
                "fraction": self.progress_fraction,
            },
            "timeout_truth": self.timeout_truth,
            "cancellation_truth": self.cancellation_truth,
            "cleanup_truth": self.cleanup_truth,
            "resource_request": _json_clone(self.resource_request),
            "output_artifact_ids": list(self.output_artifact_ids),
            "donor_provenance": _json_clone(self.donor_provenance),
            "failure": None if self.failure is None else self.failure.as_dict(),
            "updated_at_ns": self.updated_at_ns,
        }


@dataclass(frozen=True)
class ProductOperationSnapshot:
    schema_version: int
    generation: str
    operation_id: str
    owner_id: str
    source_authority: str
    source_revision: int
    mode: str
    state: str
    phase: str
    lifecycle: tuple[ProductLifecycleStep, ...]
    jobs: tuple[ProductJobSnapshot, ...]
    idempotency_key: str | None
    donor_provenance: Mapping[str, Any]
    final_receipt: Mapping[str, Any] | None
    failure: ProductError | None
    created_at_ns: int
    updated_at_ns: int
    event_cursor: int

    def __post_init__(self) -> None:
        if self.schema_version != PRODUCT_OPERATION_SCHEMA_VERSION:
            raise ValueError("operation schema_version is unsupported")
        for field in ("generation", "operation_id", "owner_id", "source_authority"):
            _id(getattr(self, field), field)
        _positive(self.source_revision, "source_revision")
        if self.mode not in PRODUCT_OPERATION_MODES:
            raise ValueError("operation mode is unsupported")
        if self.state not in PRODUCT_OPERATION_STATES:
            raise ValueError("operation state is unsupported")
        if self.phase not in PRODUCT_LIFECYCLE_PHASES:
            raise ValueError("operation phase is unsupported")
        lifecycle = tuple(self.lifecycle)
        if tuple(step.phase for step in lifecycle) != PRODUCT_LIFECYCLE_PHASES:
            raise ValueError("lifecycle must contain the full canonical phase order")
        object.__setattr__(self, "lifecycle", lifecycle)
        jobs = tuple(self.jobs)
        if len(jobs) > MAX_PRODUCT_JOBS or len({job.job_id for job in jobs}) != len(
            jobs
        ):
            raise ValueError("jobs are duplicate or exceed their bound")
        if any(job.operation_id != self.operation_id for job in jobs):
            raise ValueError("every job must belong to operation_id")
        object.__setattr__(self, "jobs", jobs)
        if self.idempotency_key is not None:
            normalize_product_idempotency_key(self.idempotency_key)
        object.__setattr__(
            self,
            "donor_provenance",
            _frozen_mapping(self.donor_provenance, "donor_provenance"),
        )
        if self.final_receipt is not None:
            object.__setattr__(
                self,
                "final_receipt",
                _frozen_mapping(self.final_receipt, "final_receipt"),
            )
        if self.failure is not None and not isinstance(self.failure, ProductError):
            raise TypeError("failure must be ProductError or null")
        _positive(self.created_at_ns, "created_at_ns")
        _positive(self.updated_at_ns, "updated_at_ns")
        if self.updated_at_ns < self.created_at_ns:
            raise ValueError("updated_at_ns cannot precede created_at_ns")
        _nonnegative(self.event_cursor, "event_cursor")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "generation": self.generation,
            "operation_id": self.operation_id,
            "owner_id": self.owner_id,
            "source_authority": self.source_authority,
            "source_revision": self.source_revision,
            "mode": self.mode,
            "state": self.state,
            "phase": self.phase,
            "lifecycle": [step.as_dict() for step in self.lifecycle],
            "jobs": [job.as_dict() for job in self.jobs],
            "idempotency_key": self.idempotency_key,
            "donor_provenance": _json_clone(self.donor_provenance),
            "final_receipt": None
            if self.final_receipt is None
            else _json_clone(self.final_receipt),
            "failure": None if self.failure is None else self.failure.as_dict(),
            "created_at_ns": self.created_at_ns,
            "updated_at_ns": self.updated_at_ns,
            "event_cursor": self.event_cursor,
        }


@dataclass(frozen=True)
class ProductEvent:
    schema_version: int
    generation: str
    event_id: str
    operation_id: str
    job_id: str | None
    cursor: int
    event_type: str
    phase: str
    occurred_at_ns: int
    causation_id: str | None
    correlation_id: str
    payload: Mapping[str, Any]
    source_authority: str
    source_event_hash: str

    def __post_init__(self) -> None:
        if self.schema_version != PRODUCT_OPERATION_SCHEMA_VERSION:
            raise ValueError("event schema_version is unsupported")
        for field in (
            "generation",
            "event_id",
            "operation_id",
            "correlation_id",
            "source_authority",
        ):
            _id(getattr(self, field), field)
        if self.job_id is not None:
            _id(self.job_id, "job_id")
        _positive(self.cursor, "cursor")
        if (
            not isinstance(self.event_type, str)
            or _CODE.fullmatch(self.event_type) is None
        ):
            raise ValueError("event_type is invalid")
        if self.phase not in PRODUCT_LIFECYCLE_PHASES:
            raise ValueError("event phase is unsupported")
        _positive(self.occurred_at_ns, "occurred_at_ns")
        if self.causation_id is not None:
            _id(self.causation_id, "causation_id")
        object.__setattr__(self, "payload", _frozen_mapping(self.payload, "payload"))
        if (
            not isinstance(self.source_event_hash, str)
            or re.fullmatch(r"[0-9a-f]{64}", self.source_event_hash) is None
        ):
            raise ValueError("source_event_hash must be lowercase SHA-256")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "generation": self.generation,
            "event_id": self.event_id,
            "operation_id": self.operation_id,
            "job_id": self.job_id,
            "cursor": self.cursor,
            "event_type": self.event_type,
            "phase": self.phase,
            "occurred_at_ns": self.occurred_at_ns,
            "causation_id": self.causation_id,
            "correlation_id": self.correlation_id,
            "payload": _json_clone(self.payload),
            "source_authority": self.source_authority,
            "source_event_hash": self.source_event_hash,
        }


@dataclass(frozen=True)
class ProductEventPage:
    generation: str
    operation_id: str
    after_cursor: int
    next_cursor: int
    has_more: bool
    events: tuple[ProductEvent, ...]
    replacement_snapshot: ProductOperationSnapshot | None = None

    def __post_init__(self) -> None:
        _id(self.generation, "generation")
        _id(self.operation_id, "operation_id")
        _nonnegative(self.after_cursor, "after_cursor")
        _nonnegative(self.next_cursor, "next_cursor")
        if self.next_cursor < self.after_cursor:
            raise ValueError("next_cursor cannot precede after_cursor")
        if not isinstance(self.has_more, bool):
            raise TypeError("has_more must be boolean")
        events = tuple(self.events)
        if len(events) > MAX_PRODUCT_EVENTS:
            raise ValueError("event page exceeds its bound")
        if events and tuple(event.cursor for event in events) != tuple(
            range(self.after_cursor + 1, self.after_cursor + 1 + len(events))
        ):
            raise ValueError("event page cursor continuity failed")
        if events and self.next_cursor != events[-1].cursor:
            raise ValueError("next_cursor does not match event page tail")
        if not events and self.next_cursor != self.after_cursor:
            raise ValueError("empty event page cannot advance cursor")
        object.__setattr__(self, "events", events)

    def as_dict(self) -> dict[str, Any]:
        return {
            "generation": self.generation,
            "operation_id": self.operation_id,
            "after_cursor": self.after_cursor,
            "next_cursor": self.next_cursor,
            "has_more": self.has_more,
            "events": [event.as_dict() for event in self.events],
            "replacement_snapshot": None
            if self.replacement_snapshot is None
            else self.replacement_snapshot.as_dict(),
        }


def _generation(authority: DurableOperationGraphAuthority) -> str:
    session = authority.session
    material = (
        f"{session.service_id}\0{session.build_id}\0{session.instance_id}\0"
        f"{session.session_id}\0{authority.operation_id}"
    ).encode("utf-8")
    return "gen-" + hashlib.sha256(material).hexdigest()[:24]


_WORKLOAD_PHASE = {
    "pending": "submit",
    "admitted": "admit",
    "running": "progress",
    "waiting_children": "progress",
    "verifying": "verify",
    "reviewing": "review",
    "cancel_requested": "cancel",
    "completed": "complete",
    "failed": "fail",
    "cancelled": "cancel",
}


def _job_failure(state: DurableWorkloadState) -> ProductError | None:
    if state.state != "failed":
        return None
    return ProductError(
        code="operation.job_failed",
        message="The job failed; inspect authorized diagnostic evidence for details.",
        retryable=False,
        context_id=state.workload_id,
        details={"source_reason_recorded": state.failure_reason is not None},
    )


def _request_for(
    snapshot: DurableOperationGraphSnapshot, workload_id: str
) -> Mapping[str, Any]:
    item = next(
        graph_item
        for graph_item in snapshot.graph.items
        if graph_item.request.workload_id == workload_id
    )
    return item.request.as_dict()


def _job_projection(
    snapshot: DurableOperationGraphSnapshot,
    state: DurableWorkloadState,
) -> ProductJobSnapshot:
    if state.state == "completed":
        progress_truth, progress_fraction = "known", 1.0
    elif state.state in {"pending", "admitted"}:
        progress_truth, progress_fraction = "known", 0.0
    else:
        progress_truth, progress_fraction = "unknown", None
    cancellation_truth = (
        "known"
        if state.state in {"cancel_requested", "cancelled"}
        else "not_applicable"
    )
    # This snapshot contains no exact resource cleanup receipt.
    cleanup_truth = "unknown"
    return ProductJobSnapshot(
        schema_version=PRODUCT_OPERATION_SCHEMA_VERSION,
        job_id=state.workload_id,
        operation_id=snapshot.operation_id,
        owner_id=state.owner_capsule_id,
        source_authority="durable_operation_graph",
        source_revision=snapshot.revision,
        state=state.state,
        phase=_WORKLOAD_PHASE[state.state],
        attempt=state.attempt,
        progress_truth=progress_truth,
        progress_fraction=progress_fraction,
        timeout_truth="unknown",
        cancellation_truth=cancellation_truth,
        cleanup_truth=cleanup_truth,
        resource_request=_request_for(snapshot, state.workload_id),
        output_artifact_ids=(),
        donor_provenance={},
        failure=_job_failure(state),
        updated_at_ns=state.updated_at_ns,
    )


def _phase_state(snapshot: DurableOperationGraphSnapshot, phase: str) -> str:
    states = {item.state for item in snapshot.workloads}
    terminal_states = {"completed", "failed", "cancelled"}
    parent_terminal = snapshot.status in terminal_states
    if phase in {"validate", "submit"}:
        return "completed"
    if phase == "dry_run":
        return "not_applicable"
    if phase == "admit":
        # A retained lease supports admission, never resource release.
        admitted = {"admitted", "running", "verifying", "reviewing", "completed", "cancel_requested"}
        if snapshot.workloads and all(
            item.state in admitted or item.lease_id is not None
            for item in snapshot.workloads
        ):
            return "completed"
        if parent_terminal or states.intersection({"failed", "cancelled"}):
            return "unknown"
        return "in_progress" if "pending" in states else "unknown"
    progression = {
        "start": ("running", {"verifying", "reviewing", "completed"}),
        "progress": ("running", {"verifying", "reviewing", "completed"}),
        "verify": ("verifying", {"reviewing", "completed"}),
        "review": ("reviewing", {"completed"}),
    }
    if phase in progression:
        active_state, reached_states = progression[phase]
        if active_state in states:
            return "in_progress"
        if states and states.issubset(reached_states):
            return "completed"
        # Failure and cancellation can branch from several earlier stages.
        # Neither identifies which of those stages succeeded or failed.
        if parent_terminal or states.intersection({"failed", "cancelled", "cancel_requested"}):
            return "unknown"
        return "pending"
    if phase == "complete":
        if snapshot.status == "completed":
            return "completed"
        return "not_applicable" if parent_terminal else "pending"
    if phase == "cancel":
        if snapshot.status == "cancelled":
            return "completed" if states.issubset(terminal_states) else "in_progress"
        return "in_progress" if "cancel_requested" in states else "not_applicable"
    if phase == "fail":
        # This reports the parent failure, not completion of child cleanup.
        return "completed" if snapshot.status == "failed" else "not_applicable"
    if phase == "cleanup":
        return "unknown" if parent_terminal else "pending"
    return "not_applicable"


def _lifecycle_step(
    snapshot: DurableOperationGraphSnapshot, phase: str,
) -> ProductLifecycleStep:
    state = _phase_state(snapshot, phase)
    reason = None
    if state == "unknown":
        reason = "cleanup_receipt_unavailable" if phase == "cleanup" else "phase_evidence_unavailable"
    elif phase == "complete" and state == "not_applicable":
        reason = "operation_terminated"
    return ProductLifecycleStep(
        phase,
        state,
        snapshot.updated_at_ns if state in {"completed", "in_progress", "failed"} else None,
        reason,
    )


def project_durable_operation_graph(
    authority: DurableOperationGraphAuthority,
) -> ProductOperationSnapshot | None:
    """Project H3 truth without becoming a transition or persistence owner."""

    if not isinstance(authority, DurableOperationGraphAuthority):
        raise TypeError("authority must be a DurableOperationGraphAuthority")
    snapshot, stream_sequence, _ = authority.snapshot_with_stream_position()
    if snapshot is None:
        return None
    generation = _generation(authority)
    jobs = tuple(_job_projection(snapshot, state) for state in snapshot.workloads)
    state = snapshot.status
    phase = {
        "active": next(
            (
                job.phase
                for job in jobs
                if job.state not in {"completed", "failed", "cancelled"}
            ),
            "progress",
        ),
        "paused": "progress",
        "completed": "complete",
        "failed": "fail",
        "cancelled": "cancel",
    }[state]
    failure = None
    if state == "failed":
        failure = ProductError(
            code="operation.failed",
            message="The operation failed; inspect authorized job and diagnostic evidence.",
            retryable=False,
            context_id=snapshot.operation_id,
        )
    final_receipt = None
    if state in {"completed", "failed", "cancelled"}:
        final_receipt = {
            "terminal_state": state,
            "source_revision": snapshot.revision,
            "source_event_hash": snapshot.last_event_hash,
            "cleanup_truth": "unknown",
        }
    return ProductOperationSnapshot(
        schema_version=PRODUCT_OPERATION_SCHEMA_VERSION,
        generation=generation,
        operation_id=snapshot.operation_id,
        owner_id=snapshot.owner_capsule_id,
        source_authority="durable_operation_graph",
        source_revision=snapshot.revision,
        mode="job",
        state=state,
        phase=phase,
        lifecycle=tuple(
            _lifecycle_step(snapshot, lifecycle_phase)
            for lifecycle_phase in PRODUCT_LIFECYCLE_PHASES
        ),
        jobs=jobs,
        idempotency_key=None,
        donor_provenance={},
        final_receipt=final_receipt,
        failure=failure,
        created_at_ns=snapshot.created_at_ns,
        updated_at_ns=snapshot.updated_at_ns,
        event_cursor=stream_sequence,
    )


def _event_phase(event: HarnessEvent) -> str:
    suffix = event.event_type.rsplit(".", 1)[-1]
    if "admit" in suffix:
        return "admit"
    if "acceptance" in suffix or "verif" in suffix:
        return "verify"
    if "review" in suffix:
        return "review"
    if "cancel" in suffix:
        return "cancel"
    if "fail" in suffix:
        return "fail"
    if "complete" in suffix:
        return "complete"
    if suffix == "created":
        return "submit"
    return "progress"


def project_harness_event_page(
    authority: DurableOperationGraphAuthority,
    page: HarnessEventPage,
    *,
    requested_generation: str | None = None,
) -> ProductEventPage:
    """Project a continuity-verified H3 page with replacement semantics."""

    snapshot = project_durable_operation_graph(authority)
    if snapshot is None:
        raise ValueError("operation graph is missing")
    if page.stream_id != authority.stream_id:
        raise ValueError("event page belongs to another operation stream")
    if requested_generation is not None and requested_generation != snapshot.generation:
        return ProductEventPage(
            generation=snapshot.generation,
            operation_id=snapshot.operation_id,
            after_cursor=0,
            next_cursor=0,
            has_more=True,
            events=(),
            replacement_snapshot=snapshot,
        )
    events = tuple(
        ProductEvent(
            schema_version=PRODUCT_OPERATION_SCHEMA_VERSION,
            generation=snapshot.generation,
            event_id=event.event_id,
            operation_id=snapshot.operation_id,
            job_id=(
                str(event.payload["workload_id"])
                if "workload_id" in event.payload
                else None
            ),
            cursor=event.sequence,
            event_type=event.event_type,
            phase=_event_phase(event),
            occurred_at_ns=event.occurred_at_ns,
            causation_id=event.causation_id,
            correlation_id=event.correlation_id,
            payload=event.payload,
            source_authority="harness_event_store",
            source_event_hash=event.event_hash,
        )
        for event in page.events
    )
    return ProductEventPage(
        generation=snapshot.generation,
        operation_id=snapshot.operation_id,
        after_cursor=page.after_sequence,
        next_cursor=page.next_sequence,
        has_more=page.has_more,
        events=events,
    )


class ProductOperationProjectionSource(Protocol):
    operation_id: str

    def snapshot(self) -> ProductOperationSnapshot | None: ...

    def events(
        self,
        *,
        after_cursor: int,
        limit: int,
        generation: str | None,
    ) -> ProductEventPage: ...


class DurableGraphProjectionSource:
    """Thin product projection over one existing H3 authority."""

    def __init__(self, authority: DurableOperationGraphAuthority) -> None:
        if not isinstance(authority, DurableOperationGraphAuthority):
            raise TypeError("authority must be a DurableOperationGraphAuthority")
        self.authority = authority
        self.operation_id = authority.operation_id
        self.source_authority = "durable_operation_graph"
        self.source_locator = authority.stream_id

    def snapshot(self) -> ProductOperationSnapshot | None:
        return project_durable_operation_graph(self.authority)

    def events(
        self,
        *,
        after_cursor: int,
        limit: int,
        generation: str | None,
    ) -> ProductEventPage:
        if generation is not None and generation != _generation(self.authority):
            # A cursor from another generation cannot index this stream.
            _nonnegative(after_cursor, "after_sequence")
            after_cursor = 0
        page = self.authority.event_store.read_stream_page(
            self.authority.stream_id,
            after_sequence=after_cursor,
            limit=limit,
        )
        return project_harness_event_page(
            self.authority,
            page,
            requested_generation=generation,
        )

    def scheduler_waiting_snapshot(
        self, *, observed_at_ns: int
    ) -> "ProductSchedulerSourceSnapshot" | None:
        """Project one content-free scheduler frontier from one exact graph head."""

        _positive(observed_at_ns, "observed_at_ns")
        snapshot, stream_sequence, _ = self.authority.snapshot_with_stream_position()
        if snapshot is None:
            return None
        completed = {
            item.workload_id for item in snapshot.workloads if item.state == "completed"
        }
        active = {
            item.workload_id
            for item in snapshot.workloads
            if item.state
            in {"admitted", "running", "verifying", "reviewing", "cancel_requested"}
        }
        failed = {
            item.workload_id
            for item in snapshot.workloads
            if item.state in {"failed", "cancelled"}
        }
        suspended = {item.workload_id for item in snapshot.workloads if item.state == "waiting_children"}
        frontier = project_ready_frontier(
            snapshot.graph,
            completed_workload_ids=completed,
            active_workload_ids=active | suspended,
            failed_workload_ids=failed,
            now_ns=observed_at_ns,
        )
        if (
            frontier.graph_id != snapshot.graph.graph_id
            or frontier.graph_revision != snapshot.graph.revision
        ):
            raise RuntimeError("scheduler frontier differs from its graph revision")
        eligible = snapshot.status == "active"
        if eligible:
            not_yet_eligible = {
                item.request.workload_id
                for item in snapshot.graph.items
                if item.request.submitted_at_ns > observed_at_ns
            } & set(frontier.waiting_workload_ids)
            dependency_waiting = (set(frontier.waiting_workload_ids) - not_yet_eligible) | suspended
            ready_count = len(frontier.ready)
            dependency_count = len(dependency_waiting)
            not_yet_count = len(not_yet_eligible)
            failed_dependency_count = len(frontier.failed_dependency_workload_ids)
        else:
            ready_count = 0
            dependency_count = 0
            not_yet_count = 0
            failed_dependency_count = 0
        return ProductSchedulerSourceSnapshot(
            schema_version=PRODUCT_OPERATION_SCHEMA_VERSION,
            operation_id=snapshot.operation_id,
            source_generation=_generation(self.authority),
            source_revision=snapshot.revision,
            source_event_cursor=stream_sequence,
            graph_id=snapshot.graph.graph_id,
            graph_revision=snapshot.graph.revision,
            operation_state=snapshot.status,
            scheduler_eligible=eligible,
            observed_at_ns=observed_at_ns,
            ready_but_unadmitted_count=ready_count,
            dependency_waiting_count=dependency_count,
            not_yet_eligible_count=not_yet_count,
            failed_dependency_count=failed_dependency_count,
        )


@dataclass(frozen=True)
class ProductSchedulerSourceSnapshot:
    """Content-free waiting truth from one exact durable operation revision."""

    schema_version: int
    operation_id: str
    source_generation: str
    source_revision: int
    source_event_cursor: int
    graph_id: str
    graph_revision: int
    operation_state: str
    scheduler_eligible: bool
    observed_at_ns: int
    ready_but_unadmitted_count: int
    dependency_waiting_count: int
    not_yet_eligible_count: int
    failed_dependency_count: int

    def __post_init__(self) -> None:
        if self.schema_version != PRODUCT_OPERATION_SCHEMA_VERSION:
            raise ValueError("scheduler source schema_version is unsupported")
        for field in ("operation_id", "source_generation", "graph_id"):
            _id(getattr(self, field), field)
        _positive(self.source_revision, "source_revision")
        _nonnegative(self.source_event_cursor, "source_event_cursor")
        _positive(self.graph_revision, "graph_revision")
        if self.operation_state not in {
            "active",
            "paused",
            "completed",
            "failed",
            "cancelled",
        }:
            raise ValueError("scheduler source operation_state is unsupported")
        if not isinstance(self.scheduler_eligible, bool):
            raise TypeError("scheduler_eligible must be boolean")
        if self.scheduler_eligible != (self.operation_state == "active"):
            raise ValueError("scheduler eligibility differs from operation state")
        _positive(self.observed_at_ns, "observed_at_ns")
        counts = (
            self.ready_but_unadmitted_count,
            self.dependency_waiting_count,
            self.not_yet_eligible_count,
            self.failed_dependency_count,
        )
        for value in counts:
            _nonnegative(value, "scheduler source count")
        if sum(counts) > MAX_PRODUCT_JOBS:
            raise ValueError("scheduler source counts exceed the workload bound")
        if not self.scheduler_eligible and any(counts):
            raise ValueError(
                "ineligible operation cannot report scheduler waiting work"
            )

    @property
    def pending_workload_count(self) -> int:
        return (
            self.ready_but_unadmitted_count
            + self.dependency_waiting_count
            + self.not_yet_eligible_count
            + self.failed_dependency_count
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "operation_id": self.operation_id,
            "source_generation": self.source_generation,
            "source_revision": self.source_revision,
            "source_event_cursor": self.source_event_cursor,
            "graph_id": self.graph_id,
            "graph_revision": self.graph_revision,
            "operation_state": self.operation_state,
            "scheduler_eligible": self.scheduler_eligible,
            "observed_at_ns": self.observed_at_ns,
            "pending_workload_count": self.pending_workload_count,
            "ready_but_unadmitted_count": self.ready_but_unadmitted_count,
            "dependency_waiting_count": self.dependency_waiting_count,
            "not_yet_eligible_count": self.not_yet_eligible_count,
            "failed_dependency_count": self.failed_dependency_count,
        }


@dataclass(frozen=True)
class ProductOperationDirectoryPage:
    """One atomic directory page and its collection-level coordinates.

    ``generation`` scopes the process-local monotonic ``revision``. A restart
    therefore cannot make a reused or regressed revision look continuous.
    """

    generation: str
    revision: int
    operation_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        _id(self.generation, "generation")
        _nonnegative(self.revision, "revision")
        operation_ids = tuple(self.operation_ids)
        if operation_ids != tuple(sorted(operation_ids)):
            raise ValueError("directory page operation_ids must be sorted")
        if len(operation_ids) != len(set(operation_ids)):
            raise ValueError("directory page operation_ids must be unique")
        for operation_id in operation_ids:
            _id(operation_id, "operation_id")
        object.__setattr__(self, "operation_ids", operation_ids)


class ProductOperationProjectionDirectory:
    """Collision-refusing directory of read-only lifecycle projections."""

    def __init__(
        self,
        sources: Sequence[ProductOperationProjectionSource] = (),
        *,
        identity_registry: ProductOperationIdentityRegistry | None = None,
        generation: str | None = None,
    ) -> None:
        if identity_registry is not None and not isinstance(
            identity_registry, ProductOperationIdentityRegistry
        ):
            raise TypeError(
                "identity_registry must be ProductOperationIdentityRegistry or null"
            )
        self._lock = RLock()
        self._registration_lock = RLock()
        self._sources: dict[str, ProductOperationProjectionSource] = {}
        self._index = sqlite3.connect(
            ":memory:", isolation_level=None, check_same_thread=False
        )
        self._index.execute("PRAGMA trusted_schema=OFF")
        self._index.execute(
            "CREATE TABLE operation_directory_index("
            "operation_id TEXT PRIMARY KEY COLLATE BINARY) WITHOUT ROWID"
        )
        self._generation = _id(
            generation
            if generation is not None
            else "operation-directory:" + secrets.token_hex(16),
            "generation",
        )
        self._revision = 0
        self._identity_registry = identity_registry
        initial_sources = tuple(sources)
        if len(initial_sources) > MAX_PRODUCT_OPERATION_DIRECTORY_ITEMS:
            raise ValueError("operation projection directory is full")
        for offset in range(
            0, len(initial_sources), MAX_PRODUCT_OPERATION_IDENTITY_CLAIM_BATCH
        ):
            self.register_many(
                initial_sources[
                    offset : offset + MAX_PRODUCT_OPERATION_IDENTITY_CLAIM_BATCH
                ]
            )

    def register(self, source: ProductOperationProjectionSource) -> None:
        self.register_many((source,))

    @contextmanager
    def identity_session(self) -> Iterator[None]:
        """Share one identity-registry connection across this thread's batches."""

        if self._identity_registry is None:
            yield
            return
        with self._identity_registry.connection_session():
            yield

    @contextmanager
    def read_session(self, operation_ids: Sequence[str]) -> Iterator[bool]:
        """Pin one event-store read snapshot for a group of snapshot reads.

        Each distinct event store behind the named durable graph sources lends
        this thread one read transaction, so the group shares one connection
        per store instead of opening one per read.  Yields whether anything
        was pinned.  A pinned snapshot can be older than an authority cache
        another thread advanced after the snapshot began; such a read fails
        rather than returning stale data, and callers retry it unpinned.
        """

        with self._lock:
            sources = tuple(
                self._sources.get(_id(operation_id, "operation_id"))
                for operation_id in operation_ids
            )
        stores: list[HarnessEventStore] = []
        for source in sources:
            if isinstance(source, DurableGraphProjectionSource):
                store = source.authority.event_store
                if not any(store is pinned for pinned in stores):
                    stores.append(store)
        with ExitStack() as stack:
            for store in stores:
                stack.enter_context(store.read_snapshot())
            yield bool(stores)

    def register_many(
        self, sources: Sequence[ProductOperationProjectionSource]
    ) -> None:
        """Register one bounded batch without calling projection providers.

        Durable identity claims are committed once for the entire batch.  The
        in-memory lookup and its SQLite B-tree membership index are published
        together under the read lock. Enumeration work is therefore bounded by
        the requested page rather than total historical membership.
        """

        if isinstance(sources, (str, bytes)) or not isinstance(sources, Sequence):
            raise TypeError("sources must be a sequence")
        batch = tuple(sources)
        if not 1 <= len(batch) <= MAX_PRODUCT_OPERATION_IDENTITY_CLAIM_BATCH:
            raise ValueError(
                "registration batch must contain between 1 and "
                f"{MAX_PRODUCT_OPERATION_IDENTITY_CLAIM_BATCH} sources"
            )
        registrations: list[
            tuple[
                str,
                ProductOperationProjectionSource,
                ProductOperationIdentityClaim | None,
            ]
        ] = []
        for source in batch:
            operation_id = _id(getattr(source, "operation_id", None), "operation_id")
            if not callable(getattr(source, "snapshot", None)) or not callable(
                getattr(source, "events", None)
            ):
                raise TypeError("operation projection source is incomplete")
            claim = None
            if self._identity_registry is not None:
                claim = ProductOperationIdentityClaim(
                    operation_id=operation_id,
                    source_authority=_id(
                        getattr(source, "source_authority", None),
                        "source_authority",
                    ),
                    source_locator=_id(
                        getattr(source, "source_locator", None), "source_locator"
                    ),
                )
            registrations.append((operation_id, source, claim))
        operation_ids = tuple(item[0] for item in registrations)
        if len(set(operation_ids)) != len(operation_ids):
            raise ValueError(
                "registration batch contains duplicate operation_id values"
            )

        # Serialize writers across the durable claim and local publication.
        # The durable claim happens outside the read lock; the tiny in-memory
        # index transaction and source-map publication happen together under
        # it.  Snapshot and event providers are never invoked while either
        # directory lock is held.
        with self._registration_lock:
            with self._lock:
                if any(operation_id in self._sources for operation_id in operation_ids):
                    raise ValueError(
                        "operation projection source is already registered"
                    )
                if (
                    len(self._sources) + len(operation_ids)
                    > MAX_PRODUCT_OPERATION_DIRECTORY_ITEMS
                ):
                    raise ValueError("operation projection directory is full")
            if self._identity_registry is not None:
                claims = tuple(
                    claim for _, _, claim in registrations if claim is not None
                )
                self._identity_registry.claim_many(claims)
            with self._lock:
                if any(operation_id in self._sources for operation_id in operation_ids):
                    raise RuntimeError(
                        "operation projection directory changed during registration"
                    )
                sources_published = False
                try:
                    self._index.execute("BEGIN IMMEDIATE")
                    self._index.executemany(
                        "INSERT INTO operation_directory_index(operation_id) VALUES (?)",
                        ((operation_id,) for operation_id in operation_ids),
                    )
                    self._sources.update(
                        (operation_id, source)
                        for operation_id, source, _ in registrations
                    )
                    sources_published = True
                    self._index.execute("COMMIT")
                except BaseException:
                    if self._index.in_transaction:
                        try:
                            self._index.execute("ROLLBACK")
                        finally:
                            for operation_id in operation_ids:
                                self._sources.pop(operation_id, None)
                    elif sources_published:
                        # ``sqlite3.Connection.execute('COMMIT')`` can commit
                        # successfully and still be interrupted while returning
                        # to Python.  In that narrow case the transaction is no
                        # longer active, so verify the atomic batch before
                        # deciding whether to retain the source-map publication.
                        # This keeps the index, source map, and collection
                        # revision aligned even though the caller still receives
                        # the original interruption.
                        placeholders = ",".join("?" for _ in operation_ids)
                        committed_count = int(
                            self._index.execute(
                                "SELECT COUNT(*) FROM operation_directory_index "
                                f"WHERE operation_id IN ({placeholders})",
                                operation_ids,
                            ).fetchone()[0]
                        )
                        if committed_count == len(operation_ids):
                            self._revision += 1
                        else:
                            for operation_id in operation_ids:
                                self._sources.pop(operation_id, None)
                            if committed_count:
                                self._index.executemany(
                                    "DELETE FROM operation_directory_index "
                                    "WHERE operation_id = ?",
                                    ((operation_id,) for operation_id in operation_ids),
                                )
                    else:
                        for operation_id in operation_ids:
                            self._sources.pop(operation_id, None)
                    raise
                self._revision += 1

    def operation_id_page(
        self,
        *,
        after_operation_id: str | None = None,
        limit: int = MAX_PRODUCT_OPERATION_DIRECTORY_PAGE_SIZE,
    ) -> ProductOperationDirectoryPage:
        """Return IDs and their collection revision from one lock acquisition."""

        if after_operation_id is not None:
            after_operation_id = _id(after_operation_id, "after_operation_id")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_PRODUCT_OPERATION_DIRECTORY_PAGE_SIZE
        ):
            raise ValueError(
                "limit must be between 1 and "
                f"{MAX_PRODUCT_OPERATION_DIRECTORY_PAGE_SIZE}"
            )
        with self._lock:
            if after_operation_id is None:
                rows = self._index.execute(
                    "SELECT operation_id FROM operation_directory_index "
                    "ORDER BY operation_id COLLATE BINARY LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = self._index.execute(
                    "SELECT operation_id FROM operation_directory_index "
                    "WHERE operation_id COLLATE BINARY > ? "
                    "ORDER BY operation_id COLLATE BINARY LIMIT ?",
                    (after_operation_id, limit),
                ).fetchall()
            return ProductOperationDirectoryPage(
                generation=self._generation,
                revision=self._revision,
                operation_ids=tuple(str(row[0]) for row in rows),
            )

    def operation_ids(
        self,
        *,
        after_operation_id: str | None = None,
        limit: int = MAX_PRODUCT_OPERATION_DIRECTORY_PAGE_SIZE,
    ) -> tuple[str, ...]:
        """Return one deterministic keyset page of registered operation IDs."""

        return self.operation_id_page(
            after_operation_id=after_operation_id,
            limit=limit,
        ).operation_ids

    def snapshot(self, operation_id: str) -> ProductOperationSnapshot | None:
        validated_operation_id = _id(operation_id, "operation_id")
        with self._lock:
            source = self._sources.get(validated_operation_id)
        return None if source is None else source.snapshot()

    def scheduler_waiting_snapshot(
        self,
        operation_id: str,
        *,
        observed_at_ns: int,
    ) -> ProductSchedulerSourceSnapshot | None:
        """Read scheduler truth only from a source that explicitly owns it."""

        validated_operation_id = _id(operation_id, "operation_id")
        _positive(observed_at_ns, "observed_at_ns")
        with self._lock:
            source = self._sources.get(validated_operation_id)
        if source is None:
            raise KeyError("operation projection source is not registered")
        provider = getattr(source, "scheduler_waiting_snapshot", None)
        if not callable(provider):
            return None
        result = provider(observed_at_ns=observed_at_ns)
        if result is None:
            raise RuntimeError("durable scheduler source has no operation snapshot")
        if not isinstance(result, ProductSchedulerSourceSnapshot):
            raise TypeError("scheduler source returned an invalid snapshot")
        if result.operation_id != validated_operation_id:
            raise RuntimeError("scheduler source operation identity differs")
        if result.observed_at_ns != observed_at_ns:
            raise RuntimeError("scheduler source observation time differs")
        return result

    def events(
        self,
        operation_id: str,
        *,
        after_cursor: int = 0,
        limit: int = 1000,
        generation: str | None = None,
    ) -> ProductEventPage:
        validated_operation_id = _id(operation_id, "operation_id")
        with self._lock:
            source = self._sources.get(validated_operation_id)
        if source is None:
            raise KeyError("operation projection source is not registered")
        _nonnegative(after_cursor, "after_cursor")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_PRODUCT_EVENTS
        ):
            raise ValueError("limit must be between 1 and 10000")
        return source.events(
            after_cursor=after_cursor,
            limit=limit,
            generation=generation,
        )


_OPERATION_GRAPH_DIR_CACHE_SCHEMA_VERSION = 2
_MAX_OPERATION_GRAPH_DIR_CACHE_BYTES = 16 * 1024 * 1024


def _operation_graph_directory_cache_path(event_store: HarnessEventStore) -> Path | None:
    database_path = getattr(event_store, "database_path", None)
    if database_path is None:
        return None
    path = Path(os.fspath(database_path))
    return path.parent / f"{path.stem}.operation-graph-directory-cache.json"


def _stat_file_signature(path: Path) -> list[int] | None:
    try:
        st = path.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return None
    return [int(st.st_size), int(st.st_mtime_ns)]


def _operation_graph_directory_state(
    event_store: HarnessEventStore,
) -> dict[str, Any] | None:
    """Compute a fast, per-store validity state without opening branch DBs.

    Core validity depends only on ``operation_graph.created`` rows (via its
    covering partial index), so unrelated chat/settings/schedule/workflow
    appends never invalidate the operation-directory cache. Each branch DB is
    tracked individually by file + WAL signature so adding or updating one
    branch never forces rescanning unchanged branches.
    """
    read_history = getattr(event_store, "context_history_revision", None)
    if not callable(read_history):
        return None
    try:
        core_token = read_history()
    except Exception:
        return None
    if (
        not isinstance(core_token, tuple)
        or len(core_token) != 4
        or not isinstance(core_token[0], str)
        or not core_token[0]
        or any(type(item) is not int for item in core_token[1:])
    ):
        return None
    core_op_graph_count = 0
    core_op_graph_max_rowid = 0
    branch_files: list[list[Any]] = []
    has_unmapped_branch = False
    database_path = getattr(event_store, "database_path", None)
    if database_path is not None:
        try:
            with closing(
                sqlite3.connect(
                    f"file:{Path(os.fspath(database_path))}?mode=ro", uri=True, timeout=2.0
                )
            ) as conn:
                tables = {
                    row[0]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
                if "harness_events" in tables:
                    row = conn.execute(
                        "SELECT count(*), coalesce(max(rowid), 0) "
                        "FROM harness_events WHERE event_type='operation_graph.created'"
                    ).fetchone()
                    if row is not None:
                        core_op_graph_count = int(row[0])
                        core_op_graph_max_rowid = int(row[1])
                purged: set[str] = set()
                if "harness_branch_purges" in tables:
                    purged = {
                        str(r[0])
                        for r in conn.execute(
                            "SELECT branch_id FROM harness_branch_purges"
                        )
                    }
                branch_root = Path(os.fspath(database_path)).parent / "branches"
                seen_rel: set[str] = set()
                if "harness_branch_files" in tables:
                    for branch_id, filename in conn.execute(
                        "SELECT branch_id, filename FROM harness_branch_files "
                        "ORDER BY branch_id ASC"
                    ):
                        if str(branch_id) in purged:
                            continue
                        rel = str(filename)
                        seen_rel.add(rel)
                        fpath = branch_root / rel
                        db_sig = _stat_file_signature(fpath)
                        if db_sig is None:
                            continue
                        wal = fpath.with_name(fpath.name + "-wal")
                        branch_files.append([
                            str(branch_id),
                            rel,
                            db_sig,
                            _stat_file_signature(wal),
                        ])
                if branch_root.is_dir():
                    for name in sorted(os.listdir(branch_root)):
                        if not name.endswith(".sqlite3") or name in seen_rel:
                            continue
                        fpath = branch_root / name
                        db_sig = _stat_file_signature(fpath)
                        if db_sig is None:
                            continue
                        wal = fpath.with_name(fpath.name + "-wal")
                        has_unmapped_branch = True
                        branch_files.append([
                            "",
                            name,
                            db_sig,
                            _stat_file_signature(wal),
                        ])
        except Exception:
            return None
    return {
        "core_sig": [core_token[0], core_op_graph_count, core_op_graph_max_rowid],
        "branches": branch_files,
        "has_unmapped_branch": has_unmapped_branch,
    }


def _parse_cached_entries(
    raw_entries: Any,
) -> list[tuple[str, str, Any]] | None:
    if not isinstance(raw_entries, list):
        return None
    parsed: list[tuple[str, str, Any]] = []
    seen_streams: set[str] = set()
    for item in raw_entries:
        if not isinstance(item, list) or len(item) != 3:
            return None
        stream_id, op_id, sess_raw = item
        if (
            not isinstance(stream_id, str)
            or not stream_id
            or stream_id in seen_streams
            or not isinstance(op_id, str)
            or not op_id
            or not isinstance(sess_raw, dict)
        ):
            return None
        try:
            if validate_session_identity(sess_raw):
                return None
            session = SessionIdentity(
                int(sess_raw["schema_version"]),
                str(sess_raw["service_id"]),
                str(sess_raw["build_id"]),
                str(sess_raw["instance_id"]),
                str(sess_raw["session_id"]),
            )
        except Exception:
            return None
        seen_streams.add(stream_id)
        parsed.append((stream_id, op_id, session))
    return parsed


def _load_operation_graph_directory_cache_v2(
    cache_path: Path,
) -> dict[str, Any] | None:
    try:
        st = cache_path.lstat()
        if (
            not stat.S_ISREG(st.st_mode)
            or st.st_size <= 0
            or st.st_size > _MAX_OPERATION_GRAPH_DIR_CACHE_BYTES
        ):
            return None
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if (
        not isinstance(payload, dict)
        or payload.get("schema_version") != _OPERATION_GRAPH_DIR_CACHE_SCHEMA_VERSION
    ):
        return None
    core_sig = payload.get("core_sig")
    if (
        not isinstance(core_sig, list)
        or len(core_sig) != 3
        or not isinstance(core_sig[0], str)
        or not core_sig[0]
        or type(core_sig[1]) is not int
        or type(core_sig[2]) is not int
    ):
        return None
    core_entries = _parse_cached_entries(payload.get("core_entries"))
    if core_entries is None:
        return None
    raw_branches = payload.get("branches")
    if not isinstance(raw_branches, dict):
        return None
    parsed_branches: dict[str, tuple[list[Any], list[tuple[str, str, Any]]]] = {}
    for rel, rec in raw_branches.items():
        if not isinstance(rel, str) or not isinstance(rec, dict):
            return None
        sig = rec.get("sig")
        if not isinstance(sig, list) or len(sig) != 4:
            return None
        b_entries = _parse_cached_entries(rec.get("entries"))
        if b_entries is None:
            return None
        parsed_branches[rel] = (sig, b_entries)
    return {
        "core_sig": core_sig,
        "core_entries": core_entries,
        "branches": parsed_branches,
    }


def _serialize_session(session: Any) -> dict[str, Any]:
    return session.as_dict() if hasattr(session, "as_dict") else json.loads(session.to_json())


def _write_operation_graph_directory_cache_v2(
    cache_path: Path,
    core_sig: list[Any],
    core_entries: Sequence[tuple[str, str, Any]],
    branch_cache: Mapping[str, tuple[list[Any], Sequence[tuple[str, str, Any]]]],
    merged_entries: Sequence[tuple[str, Any]],
) -> None:
    try:
        if not os.access(cache_path.parent, os.W_OK):
            return
        body = json.dumps(
            {
                "schema_version": _OPERATION_GRAPH_DIR_CACHE_SCHEMA_VERSION,
                "core_sig": core_sig,
                "core_entries": [
                    [sid, op_id, _serialize_session(sess)]
                    for sid, op_id, sess in core_entries
                ],
                "branches": {
                    rel: {
                        "sig": sig,
                        "entries": [
                            [sid, op_id, _serialize_session(sess)]
                            for sid, op_id, sess in b_entries
                        ],
                    }
                    for rel, (sig, b_entries) in branch_cache.items()
                },
                "entries": [
                    [op_id, _serialize_session(sess)]
                    for op_id, sess in merged_entries
                ],
            },
            separators=(",", ":"),
        ).encode("utf-8")
        if len(body) > _MAX_OPERATION_GRAPH_DIR_CACHE_BYTES:
            return
        tmp_path = cache_path.with_name(f".{cache_path.name}.{secrets.token_hex(6)}.tmp")
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(body)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, cache_path)
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
    except Exception:
        return


def _scan_single_store_operation_graphs(
    store: HarnessEventStore,
    *,
    local_only: bool,
) -> list[tuple[str, str, Any]]:
    after_stream_id: str | None = None
    found: list[tuple[str, str, Any]] = []
    enum_fn = (
        store._enumerate_streams_here
        if local_only and callable(getattr(store, "_enumerate_streams_here", None))
        else store.enumerate_streams
    )
    with store.read_snapshot():
        while True:
            page = enum_fn(
                after_stream_id=after_stream_id,
                stream_kind="operation",
                required_event_type="operation_graph.created",
                limit=MAX_HARNESS_STREAM_DIRECTORY_PAGE,
            )
            for descriptor in page:
                if descriptor.operation_id is None:
                    raise RuntimeError(
                        "operation graph stream is missing operation identity"
                    )
                found.append((descriptor.stream_id, descriptor.operation_id, descriptor.session))
            if len(page) < MAX_HARNESS_STREAM_DIRECTORY_PAGE:
                break
            next_stream_id = page[-1].stream_id
            if next_stream_id == after_stream_id:
                raise RuntimeError("operation graph restart discovery made no progress")
            after_stream_id = next_stream_id
    return found


def _register_operation_graph_entries(
    directory: ProductOperationProjectionDirectory,
    event_store: HarnessEventStore,
    artifact_store: ImmutableHarnessArtifactStore,
    entries: Sequence[tuple[str, Any]],
) -> tuple[str, ...]:
    restored: list[str] = []
    batch_limit = min(
        MAX_HARNESS_STREAM_DIRECTORY_PAGE,
        MAX_PRODUCT_OPERATION_IDENTITY_CLAIM_BATCH,
    )
    with directory.identity_session():
        for start in range(0, len(entries), batch_limit):
            chunk = entries[start : start + batch_limit]
            sources_chunk: list[DurableGraphProjectionSource] = []
            for op_id, session in chunk:
                authority = DurableOperationGraphAuthority(
                    event_store,
                    artifact_store,
                    session=session,
                    operation_id=op_id,
                )
                sources_chunk.append(DurableGraphProjectionSource(authority))
                restored.append(op_id)
            if sources_chunk:
                directory.register_many(sources_chunk)
    return tuple(restored)


def restore_durable_graph_projection_sources(
    directory: ProductOperationProjectionDirectory,
    event_store: HarnessEventStore,
    artifact_store: ImmutableHarnessArtifactStore,
) -> tuple[str, ...]:
    """Reconstruct and register only real ``operation_graph`` streams."""

    if not isinstance(directory, ProductOperationProjectionDirectory):
        raise TypeError("directory must be ProductOperationProjectionDirectory")
    if not isinstance(event_store, HarnessEventStore):
        raise TypeError("event_store must be HarnessEventStore")
    if not isinstance(artifact_store, ImmutableHarnessArtifactStore):
        raise TypeError("artifact_store must be ImmutableHarnessArtifactStore")

    cache_path = _operation_graph_directory_cache_path(event_store)
    state = (
        _operation_graph_directory_state(event_store)
        if cache_path is not None
        else None
    )
    can_scan_per_store = (
        state is not None
        and not state["has_unmapped_branch"]
        and callable(getattr(event_store, "_enumerate_streams_here", None))
        and callable(getattr(event_store, "_open_branch", None))
    )
    if cache_path is not None and state is not None and can_scan_per_store:
        cached = _load_operation_graph_directory_cache_v2(cache_path)
        cache_dirty = cached is None
        if cached is not None and cached["core_sig"] == state["core_sig"]:
            core_entries: list[tuple[str, str, Any]] = cached["core_entries"]
        else:
            core_entries = _scan_single_store_operation_graphs(event_store, local_only=True)
            cache_dirty = True
        cached_branches = cached["branches"] if cached is not None else {}
        live_branch_cache: dict[str, tuple[list[Any], list[tuple[str, str, Any]]]] = {}
        live_rels: set[str] = set()
        for branch_sig in state["branches"]:
            branch_id, rel, _db_sig, _wal_sig = branch_sig
            live_rels.add(rel)
            hit = cached_branches.get(rel)
            if hit is not None and hit[0] == branch_sig:
                live_branch_cache[rel] = hit
                continue
            cache_dirty = True
            try:
                branch_store = event_store._open_branch(branch_id)
                b_entries = _scan_single_store_operation_graphs(branch_store, local_only=True)
            except Exception:
                # Purged or isolated corrupt branch: skip cleanly like _all_stores().
                continue
            live_branch_cache[rel] = (branch_sig, b_entries)
        if cached is not None and set(cached_branches) != live_rels:
            cache_dirty = True
        by_stream: dict[str, tuple[str, Any]] = {}
        for sid, op_id, session in core_entries:
            by_stream.setdefault(sid, (op_id, session))
        for _rel, (_sig, b_entries) in live_branch_cache.items():
            for sid, op_id, session in b_entries:
                by_stream.setdefault(sid, (op_id, session))
        merged_entries: list[tuple[str, Any]] = []
        seen_ops: set[str] = set()
        for sid in sorted(by_stream):
            op_id, session = by_stream[sid]
            if op_id in seen_ops:
                continue
            seen_ops.add(op_id)
            merged_entries.append((op_id, session))
        if cache_dirty and not getattr(event_store, "read_only", False):
            fresh_state = _operation_graph_directory_state(event_store)
            if fresh_state is not None and fresh_state["core_sig"] == state["core_sig"]:
                _write_operation_graph_directory_cache_v2(
                    cache_path,
                    fresh_state["core_sig"],
                    core_entries,
                    live_branch_cache,
                    merged_entries,
                )
        return _register_operation_graph_entries(
            directory, event_store, artifact_store, merged_entries
        )

    after_stream_id: str | None = None
    restored: list[str] = []
    # Fallback when unmapped legacy branch files or non-standard stores are present.
    with event_store.read_snapshot(), directory.identity_session():
        while True:
            page = event_store.enumerate_streams(
                after_stream_id=after_stream_id,
                stream_kind="operation",
                required_event_type="operation_graph.created",
                limit=MAX_HARNESS_STREAM_DIRECTORY_PAGE,
            )
            sources: list[DurableGraphProjectionSource] = []
            for descriptor in page:
                if descriptor.operation_id is None:
                    raise RuntimeError(
                        "operation graph stream is missing operation identity"
                    )
                authority = DurableOperationGraphAuthority(
                    event_store,
                    artifact_store,
                    session=descriptor.session,
                    operation_id=descriptor.operation_id,
                )
                sources.append(DurableGraphProjectionSource(authority))
                restored.append(descriptor.operation_id)
            if sources:
                directory.register_many(sources)
            if len(page) < MAX_HARNESS_STREAM_DIRECTORY_PAGE:
                break
            next_stream_id = page[-1].stream_id
            if next_stream_id == after_stream_id:
                raise RuntimeError("operation graph restart discovery made no progress")
            after_stream_id = next_stream_id
    return tuple(restored)


__all__ = [
    "MAX_PRODUCT_EVENTS",
    "MAX_PRODUCT_IDEMPOTENCY_KEY_BYTES",
    "MAX_PRODUCT_JOBS",
    "MAX_PRODUCT_OPERATION_DIRECTORY_ITEMS",
    "MAX_PRODUCT_OPERATION_DIRECTORY_PAGE_SIZE",
    "PRODUCT_JOB_STATES",
    "PRODUCT_LIFECYCLE_PHASES",
    "PRODUCT_OPERATION_MODES",
    "PRODUCT_OPERATION_SCHEMA_VERSION",
    "PRODUCT_OPERATION_STATES",
    "PRODUCT_STEP_STATES",
    "PRODUCT_TRUTH_STATES",
    "DurableGraphProjectionSource",
    "ProductError",
    "ProductEvent",
    "ProductEventPage",
    "ProductJobSnapshot",
    "ProductLifecycleStep",
    "ProductOperationProjectionDirectory",
    "ProductOperationDirectoryPage",
    "ProductOperationProjectionSource",
    "ProductOperationSnapshot",
    "ProductSchedulerSourceSnapshot",
    "normalize_product_idempotency_key",
    "project_durable_operation_graph",
    "project_harness_event_page",
    "restore_durable_graph_projection_sources",
]
