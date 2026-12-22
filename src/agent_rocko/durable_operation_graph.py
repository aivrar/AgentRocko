"""Canonical durable operation DAG composed with the H2 scheduler and broker."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from threading import RLock
from typing import Any

from .durable_agent_graph import DurableAgentGraphAuthority
from .global_resource_broker import GlobalResourceBroker
from .global_resource_contracts import GlobalResourceLeaseReceipt, GlobalResourceRequest
from .global_work_scheduler import (
    GlobalFrontierAdmission,
    GlobalReadyFrontier,
    GlobalWorkGraph,
    admit_ready_frontier,
    project_ready_frontier,
)
from .harness_artifacts import ImmutableHarnessArtifact, ImmutableHarnessArtifactStore
from .harness_event_store import (
    HarnessCommandConflictError,
    HarnessEvent,
    HarnessEventSpec,
    HarnessEventStore,
    HarnessEventStoreIntegrityError,
    operation_stream_id,
)
from .operation_graph_contracts import (
    DURABLE_OPERATION_GRAPH_SCHEMA_VERSION,
    DURABLE_OPERATION_STATES,
    DURABLE_WORKLOAD_STATES,
    DurableOperationGraphSnapshot,
    DurableWorkloadState,
    OperationAcceptanceResult,
    OperationSteeringInstruction,
)


DURABLE_OPERATION_GRAPH_EVENT_PREFIX = "operation_graph."
MAX_DURABLE_OPERATION_STREAM_EVENTS = 1_000_000
DURABLE_OPERATION_EVENT_PAGE_SIZE = 5_000
MAX_OPERATION_ADMISSIONS_PER_PASS = 16

_OPERATION_TRANSITIONS = {
    "active": frozenset(("paused", "completed", "failed", "cancelled")),
    "paused": frozenset(("active", "failed", "cancelled")),
    "completed": frozenset(),
    "failed": frozenset(),
    "cancelled": frozenset(),
}
_WORKLOAD_TRANSITIONS = {
    "pending": frozenset(("admitted", "failed", "cancelled")),
    "admitted": frozenset(("running", "failed", "cancel_requested")),
    "running": frozenset(("verifying", "waiting_children", "failed", "cancel_requested")),
    "waiting_children": frozenset(("verifying", "failed", "cancelled")),
    "verifying": frozenset(("reviewing", "failed", "cancel_requested")),
    "reviewing": frozenset(("completed", "failed", "cancel_requested")),
    "cancel_requested": frozenset(("cancelled", "failed")),
    "completed": frozenset(),
    "failed": frozenset(),
    "cancelled": frozenset(),
}
_ACTIVE_WORKLOAD_STATES = frozenset(
    ("admitted", "running", "verifying", "reviewing", "cancel_requested")
)
# Waiting retains the old fenced identity for audit/recovery, but does not own
# live H2 capacity. It must still be excluded from every admission frontier.
_UNAVAILABLE_WORKLOAD_STATES = _ACTIVE_WORKLOAD_STATES | {"waiting_children"}
_FAILED_WORKLOAD_STATES = frozenset(("failed", "cancelled"))


class DurableOperationGraphError(RuntimeError):
    """Base error for persistent operation-graph behavior."""


class DurableOperationGraphConflict(DurableOperationGraphError):
    """Raised for a stale, illegal, or inconsistent graph command."""


class DurableOperationGraphIntegrityError(DurableOperationGraphError):
    """Raised when canonical events or artifacts cannot reconstruct state."""


@dataclass(frozen=True)
class DurableOperationGraphResult:
    snapshot: DurableOperationGraphSnapshot
    events: tuple[HarnessEvent, ...]


@dataclass(frozen=True)
class DurableOperationAdmissionResult:
    snapshot: DurableOperationGraphSnapshot
    admission: GlobalFrontierAdmission
    events: tuple[HarnessEvent, ...]


def _artifact_from_dict(value: Any) -> ImmutableHarnessArtifact:
    if not isinstance(value, Mapping) or set(value) != {
        "artifact_id",
        "sha256",
        "size_bytes",
        "media_type",
        "relative_path",
    }:
        raise DurableOperationGraphIntegrityError(
            "operation graph artifact reference is malformed"
        )
    try:
        return ImmutableHarnessArtifact(**dict(value))
    except (TypeError, ValueError) as exc:
        raise DurableOperationGraphIntegrityError(
            "operation graph artifact reference is invalid"
        ) from exc


def _positive_ns(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise DurableOperationGraphConflict(f"{field} must be a positive integer")
    return value


def _expected_revision(
    snapshot: DurableOperationGraphSnapshot,
    payload: Mapping[str, Any],
) -> None:
    if payload.get("expected_operation_revision") != snapshot.revision:
        raise DurableOperationGraphConflict("operation graph revision mismatch")


def _workload(
    snapshot: DurableOperationGraphSnapshot, workload_id: Any
) -> DurableWorkloadState:
    state = next(
        (item for item in snapshot.workloads if item.workload_id == workload_id),
        None,
    )
    if state is None:
        raise DurableOperationGraphConflict("workload is missing")
    return state


def _replace_workload(
    snapshot: DurableOperationGraphSnapshot,
    workload: DurableWorkloadState,
    *,
    event_hash: str,
    updated_at_ns: int,
) -> DurableOperationGraphSnapshot:
    return replace(
        snapshot,
        revision=snapshot.revision + 1,
        updated_at_ns=updated_at_ns,
        workloads=tuple(
            workload if item.workload_id == workload.workload_id else item
            for item in snapshot.workloads
        ),
        last_event_hash=event_hash,
    )


def _initial_snapshot(
    *,
    operation_id: str,
    owner_capsule_id: str,
    graph: GlobalWorkGraph,
    created_at_ns: int,
    attached_client_ids: tuple[str, ...],
    event_hash: str,
) -> DurableOperationGraphSnapshot:
    return DurableOperationGraphSnapshot(
        schema_version=DURABLE_OPERATION_GRAPH_SCHEMA_VERSION,
        operation_id=operation_id,
        owner_capsule_id=owner_capsule_id,
        graph=graph,
        status="active",
        revision=1,
        created_at_ns=created_at_ns,
        updated_at_ns=created_at_ns,
        attached_client_ids=attached_client_ids,
        checkpoint_id=None,
        steering=(),
        workloads=tuple(
            DurableWorkloadState(
                schema_version=DURABLE_OPERATION_GRAPH_SCHEMA_VERSION,
                workload_id=item.request.workload_id,
                owner_capsule_id=item.request.owner_instance_id,
                state="pending",
                attempt=0,
                lease_id=None,
                fencing_token=None,
                updated_at_ns=created_at_ns,
                failure_reason=None,
                acceptance_results=(),
            )
            for item in graph.items
        ),
        last_event_hash=event_hash,
    )


def _apply_event(
    snapshot: DurableOperationGraphSnapshot | None,
    *,
    event_type: str,
    payload: Mapping[str, Any],
    event_hash: str,
    operation_id: str,
    artifact_store: ImmutableHarnessArtifactStore,
    suspension_event: HarnessEvent | None = None,
) -> DurableOperationGraphSnapshot:
    if payload.get("schema_version") != DURABLE_OPERATION_GRAPH_SCHEMA_VERSION:
        raise DurableOperationGraphIntegrityError(
            "operation graph event schema is unsupported"
        )
    if payload.get("operation_id") != operation_id:
        raise DurableOperationGraphIntegrityError(
            "operation graph event operation_id mismatch"
        )

    if event_type == "operation_graph.created":
        if snapshot is not None:
            raise DurableOperationGraphConflict("operation graph already exists")
        if payload.get("expected_operation_revision") != 0:
            raise DurableOperationGraphConflict(
                "new operation graph expected revision must be zero"
            )
        artifact = _artifact_from_dict(payload.get("graph_artifact"))
        try:
            graph = GlobalWorkGraph.from_json(artifact_store.read(artifact))
        except Exception as exc:
            raise DurableOperationGraphIntegrityError(
                "operation graph artifact failed verification"
            ) from exc
        if graph.sha256() != payload.get("graph_sha256"):
            raise DurableOperationGraphIntegrityError(
                "operation graph hash does not match event"
            )
        if any(item.request.operation_id != operation_id for item in graph.items):
            raise DurableOperationGraphConflict(
                "every workload must belong to the durable operation"
            )
        clients = payload.get("attached_client_ids")
        if isinstance(clients, (str, bytes, bytearray)) or not isinstance(
            clients, Sequence
        ):
            raise DurableOperationGraphIntegrityError(
                "attached_client_ids must be an array"
            )
        return _initial_snapshot(
            operation_id=operation_id,
            owner_capsule_id=payload.get("owner_capsule_id"),
            graph=graph,
            created_at_ns=_positive_ns(payload.get("created_at_ns"), "created_at_ns"),
            attached_client_ids=tuple(clients),
            event_hash=event_hash,
        )

    if snapshot is None:
        raise DurableOperationGraphIntegrityError(
            "operation graph event precedes its creation"
        )
    _expected_revision(snapshot, payload)
    observed_at_ns = _positive_ns(payload.get("observed_at_ns"), "observed_at_ns")
    if observed_at_ns < snapshot.updated_at_ns:
        raise DurableOperationGraphConflict(
            "observed_at_ns cannot precede operation state"
        )

    if event_type == "operation_graph.pending_chat_resource_request_replaced":
        if set(payload) != {
            "schema_version", "operation_id", "expected_operation_revision",
            "expected_graph_sha256", "observed_at_ns", "resource_request",
        }:
            raise DurableOperationGraphIntegrityError(
                "pending chat resource replacement fields are malformed"
            )
        if type(payload["schema_version"]) is not int:
            raise DurableOperationGraphIntegrityError(
                "pending chat resource replacement schema must be an integer"
            )
        _positive_ns(payload["expected_operation_revision"], "expected_operation_revision")
        if payload["expected_graph_sha256"] != snapshot.graph.sha256():
            raise DurableOperationGraphConflict("operation graph hash mismatch")
        if (
            snapshot.status != "active"
            or len(snapshot.graph.items) != 1
            or len(snapshot.workloads) != 1
        ):
            raise DurableOperationGraphConflict(
                "resource replacement requires one active pending chat workload"
            )
        planned = snapshot.graph.items[0]
        current = snapshot.workloads[0]
        # No workload transition returns to pending or resets attempt. Admission
        # permanently disqualifies this workload, even after lease release.
        if (
            current.state != "pending"
            or current.attempt != 0
            or current.lease_id is not None
            or current.fencing_token is not None
            or current.acceptance_results
            or current.failure_reason is not None
            or planned.dependency_workload_ids
            or planned.acceptance_check_ids
            or planned.request.workload_kind != "chat"
            or planned.request.admission_class.name not in {"interactive", "batch"}
        ):
            raise DurableOperationGraphConflict(
                "resource replacement requires never-admitted chat work"
            )
        try:
            resource_request = GlobalResourceRequest.from_dict(payload["resource_request"])
            if type(resource_request.schema_version) is not int:
                raise ValueError("resource_request schema_version must be an integer")
        except (TypeError, ValueError, KeyError) as exc:
            raise DurableOperationGraphIntegrityError(
                "pending chat resource replacement request is invalid"
            ) from exc
        allowed = replace(
            planned.request,
            requested=resource_request.requested,
            provider_token_budget_by_provider=resource_request.provider_token_budget_by_provider,
            provider_cost_microunits_budget_by_provider=resource_request.provider_cost_microunits_budget_by_provider,
        )
        if allowed != resource_request:
            raise DurableOperationGraphConflict(
                "pending chat resource replacement changes immutable request fields"
            )
        graph = replace(
            snapshot.graph,
            revision=snapshot.graph.revision + 1,
            items=(replace(planned, request=resource_request),),
        )
        return replace(
            snapshot,
            graph=graph,
            revision=snapshot.revision + 1,
            updated_at_ns=observed_at_ns,
            last_event_hash=event_hash,
        )

    if event_type == "operation_graph.status_changed":
        status = payload.get("status")
        if status not in DURABLE_OPERATION_STATES:
            raise DurableOperationGraphConflict("operation status is unsupported")
        if status not in _OPERATION_TRANSITIONS[snapshot.status]:
            raise DurableOperationGraphConflict("illegal operation status transition")
        workloads = snapshot.workloads
        if status == "completed" and any(item.state != "completed" for item in workloads):
            raise DurableOperationGraphConflict(
                "operation cannot complete before every workload"
            )
        if status == "cancelled":
            updated_workloads = []
            for state in workloads:
                if state.state in ("pending", "waiting_children"):
                    state = replace(
                        state,
                        state="cancelled",
                        updated_at_ns=observed_at_ns,
                    )
                elif state.state in _ACTIVE_WORKLOAD_STATES:
                    state = replace(
                        state,
                        state="cancel_requested",
                        updated_at_ns=observed_at_ns,
                    )
                updated_workloads.append(state)
            workloads = tuple(updated_workloads)
        return replace(
            snapshot,
            status=status,
            revision=snapshot.revision + 1,
            updated_at_ns=observed_at_ns,
            workloads=workloads,
            last_event_hash=event_hash,
        )

    if event_type == "operation_graph.frontier_admitted":
        if snapshot.status != "active":
            raise DurableOperationGraphConflict(
                "only an active operation can record admission"
            )
        receipts_value = payload.get("receipts")
        if isinstance(receipts_value, (str, bytes, bytearray)) or not isinstance(
            receipts_value, Sequence
        ):
            raise DurableOperationGraphIntegrityError("receipts must be an array")
        receipts = tuple(
            GlobalResourceLeaseReceipt.from_dict(item) for item in receipts_value
        )
        if not receipts or len(receipts) > MAX_OPERATION_ADMISSIONS_PER_PASS:
            raise DurableOperationGraphConflict(
                "admission receipt count is outside its bound"
            )
        by_workload = {item.request.workload_id: item for item in snapshot.graph.items}
        states = {item.workload_id: item for item in snapshot.workloads}
        for receipt in receipts:
            workload_id = receipt.request.workload_id
            planned = by_workload.get(workload_id)
            current = states.get(workload_id)
            if planned is None or current is None:
                raise DurableOperationGraphConflict("admission references unknown workload")
            if receipt.request != planned.request:
                raise DurableOperationGraphConflict(
                    "admission request differs from planned workload"
                )
            if current.state != "pending":
                raise DurableOperationGraphConflict("workload is not pending admission")
            states[workload_id] = replace(
                current,
                state="admitted",
                attempt=current.attempt + 1,
                lease_id=receipt.lease_id,
                fencing_token=receipt.fencing_token,
                updated_at_ns=observed_at_ns,
            )
        return replace(
            snapshot,
            revision=snapshot.revision + 1,
            updated_at_ns=observed_at_ns,
            workloads=tuple(states.values()),
            last_event_hash=event_hash,
        )

    if event_type == "operation_graph.workload_transitioned":
        current = _workload(snapshot, payload.get("workload_id"))
        state = payload.get("state")
        if state not in DURABLE_WORKLOAD_STATES:
            raise DurableOperationGraphConflict("workload state is unsupported")
        if payload.get("expected_workload_attempt") != current.attempt:
            raise DurableOperationGraphConflict("workload attempt mismatch")
        if state not in _WORKLOAD_TRANSITIONS[current.state]:
            raise DurableOperationGraphConflict("illegal workload state transition")
        reason = payload.get("failure_reason")
        if state == "failed" and (not isinstance(reason, str) or not reason):
            raise DurableOperationGraphConflict("failed workload requires a reason")
        if state != "failed" and reason is not None:
            raise DurableOperationGraphConflict(
                "failure_reason is allowed only for failed state"
            )
        suspension_hash = payload.get("suspension_evidence_sha256")
        if state == "waiting_children":
            if (
                not isinstance(suspension_hash, str)
                or suspension_event is None
                or suspension_event.event_hash != suspension_hash
                or suspension_event.event_type != "orchestrator.workload.child_wait_prepared"
                or suspension_event.operation_id != operation_id
                or suspension_event.correlation_id != current.workload_id
                or suspension_event.payload.get("operation_id") != operation_id
                or suspension_event.payload.get("workload_id") != current.workload_id
                or type(suspension_event.payload.get("attempt")) is not int
                or suspension_event.payload.get("attempt") != current.attempt
                or suspension_event.payload.get("capsule_id") != current.owner_capsule_id
            ):
                raise DurableOperationGraphConflict("waiting workload lacks exact prepared suspension evidence")
        elif suspension_hash is not None:
            raise DurableOperationGraphConflict("suspension evidence can be supplied only when entering wait")
        if state == "completed":
            planned = next(
                item
                for item in snapshot.graph.items
                if item.request.workload_id == current.workload_id
            )
            results = {item.check_id: item for item in current.acceptance_results}
            if set(results) != set(planned.acceptance_check_ids) or any(
                item.status != "passed" for item in results.values()
            ):
                raise DurableOperationGraphConflict(
                    "workload lacks passed acceptance evidence"
                )
        updated = replace(
            current,
            state=state,
            updated_at_ns=observed_at_ns,
            failure_reason=reason,
            suspension_evidence_sha256=(
                suspension_hash if state == "waiting_children"
                else current.suspension_evidence_sha256
            ),
        )
        return _replace_workload(
            snapshot,
            updated,
            event_hash=event_hash,
            updated_at_ns=observed_at_ns,
        )

    if event_type == "operation_graph.acceptance_recorded":
        current = _workload(snapshot, payload.get("workload_id"))
        if current.state not in ("verifying", "reviewing"):
            raise DurableOperationGraphConflict(
                "acceptance can be recorded only during verification/review"
            )
        result = OperationAcceptanceResult.from_dict(payload.get("result"))
        planned = next(
            item
            for item in snapshot.graph.items
            if item.request.workload_id == current.workload_id
        )
        if result.check_id not in planned.acceptance_check_ids:
            raise DurableOperationGraphConflict("acceptance check was not declared")
        if any(item.check_id == result.check_id for item in current.acceptance_results):
            raise DurableOperationGraphConflict("acceptance check already has a result")
        if result.observed_at_ns != observed_at_ns:
            raise DurableOperationGraphConflict(
                "acceptance observation does not match event observation"
            )
        updated = replace(
            current,
            updated_at_ns=observed_at_ns,
            acceptance_results=(*current.acceptance_results, result),
        )
        return _replace_workload(
            snapshot,
            updated,
            event_hash=event_hash,
            updated_at_ns=observed_at_ns,
        )

    if event_type == "operation_graph.steered":
        if snapshot.status not in ("active", "paused"):
            raise DurableOperationGraphConflict("terminal operation cannot be steered")
        steering = OperationSteeringInstruction.from_dict(payload.get("steering"))
        if steering.created_at_ns != observed_at_ns:
            raise DurableOperationGraphConflict(
                "steering observation does not match event observation"
            )
        if any(item.steering_id == steering.steering_id for item in snapshot.steering):
            raise DurableOperationGraphConflict("steering_id already exists")
        return replace(
            snapshot,
            revision=snapshot.revision + 1,
            updated_at_ns=observed_at_ns,
            steering=(*snapshot.steering, steering),
            last_event_hash=event_hash,
        )

    if event_type == "operation_graph.attachment_changed":
        client_id = payload.get("client_id")
        action = payload.get("action")
        clients = set(snapshot.attached_client_ids)
        if action == "attach":
            if client_id in clients:
                raise DurableOperationGraphConflict("client is already attached")
            clients.add(client_id)
        elif action == "detach":
            if client_id not in clients:
                raise DurableOperationGraphConflict("client is not attached")
            clients.remove(client_id)
        else:
            raise DurableOperationGraphConflict("attachment action is unsupported")
        return replace(
            snapshot,
            revision=snapshot.revision + 1,
            updated_at_ns=observed_at_ns,
            attached_client_ids=tuple(clients),
            last_event_hash=event_hash,
        )

    if event_type == "operation_graph.checkpoint_bound":
        checkpoint_id = payload.get("checkpoint_id")
        if not isinstance(checkpoint_id, str) or not checkpoint_id:
            raise DurableOperationGraphConflict("checkpoint_id must be nonempty")
        if checkpoint_id == snapshot.checkpoint_id:
            raise DurableOperationGraphConflict("checkpoint is unchanged")
        return replace(
            snapshot,
            revision=snapshot.revision + 1,
            updated_at_ns=observed_at_ns,
            checkpoint_id=checkpoint_id,
            last_event_hash=event_hash,
        )

    if event_type == "operation_graph.dependencies_failed":
        workload_ids = payload.get("workload_ids")
        if isinstance(workload_ids, (str, bytes, bytearray)) or not isinstance(
            workload_ids, Sequence
        ):
            raise DurableOperationGraphIntegrityError("workload_ids must be an array")
        states = {item.workload_id: item for item in snapshot.workloads}
        for workload_id in workload_ids:
            current = states.get(workload_id)
            if current is None or current.state != "pending":
                raise DurableOperationGraphConflict(
                    "dependency-failed workload is not pending"
                )
            states[workload_id] = replace(
                current,
                state="failed",
                updated_at_ns=observed_at_ns,
                failure_reason="dependency_failed",
            )
        return replace(
            snapshot,
            revision=snapshot.revision + 1,
            updated_at_ns=observed_at_ns,
            workloads=tuple(states.values()),
            last_event_hash=event_hash,
        )

    raise DurableOperationGraphIntegrityError(
        f"unsupported operation graph event: {event_type}"
    )


class DurableOperationGraphAuthority:
    """Own one restartable operation graph without a second scheduler."""

    def __init__(
        self,
        event_store: HarnessEventStore,
        artifact_store: ImmutableHarnessArtifactStore,
        *,
        session: Any,
        operation_id: str,
        resource_broker: GlobalResourceBroker | None = None,
        agent_graph: DurableAgentGraphAuthority | None = None,
    ) -> None:
        if not isinstance(event_store, HarnessEventStore):
            raise TypeError("event_store must be a HarnessEventStore")
        if not isinstance(artifact_store, ImmutableHarnessArtifactStore):
            raise TypeError("artifact_store must be an ImmutableHarnessArtifactStore")
        if not hasattr(session, "as_dict"):
            raise TypeError("session must be a SessionIdentity")
        if resource_broker is not None and not isinstance(
            resource_broker, GlobalResourceBroker
        ):
            raise TypeError("resource_broker must be a GlobalResourceBroker or null")
        if agent_graph is not None and not isinstance(
            agent_graph, DurableAgentGraphAuthority
        ):
            raise TypeError("agent_graph must be a DurableAgentGraphAuthority or null")
        self.event_store = event_store
        self.artifact_store = artifact_store
        self.session = session
        self.operation_id = operation_id
        self.resource_broker = resource_broker
        self.agent_graph = agent_graph
        self.stream_id = operation_stream_id(session, operation_id)
        self._snapshot_lock = RLock()
        self._snapshot_cache_initialized = False
        self._cached_snapshot: DurableOperationGraphSnapshot | None = None
        self._cached_stream_sequence = 0
        self._cached_stream_head_hash: str | None = None

    def snapshot(self) -> DurableOperationGraphSnapshot | None:
        return self._read_snapshot(collect_events=False)[0]

    def snapshot_with_events(
        self,
    ) -> tuple[DurableOperationGraphSnapshot | None, tuple[HarnessEvent, ...]]:
        """Reconstruct state and return its exact verified history in one pass.

        Start from the beginning when the caller needs event receipts as well
        as state. The events are local to this read, never retained in a cache.
        """
        return self._read_snapshot(collect_events=True)

    def _read_snapshot(
        self, *, collect_events: bool,
    ) -> tuple[DurableOperationGraphSnapshot | None, tuple[HarnessEvent, ...]]:
        # Each authority replays its stream once.  Later reads begin at the
        # last verified head and apply only newly committed events.  The page
        # read still verifies the cached anchor and current durable head, so an
        # unchanged cache is never returned without consulting SQLite.
        with self._snapshot_lock:
            use_cache = self._snapshot_cache_initialized and not collect_events
            state = self._cached_snapshot if use_cache else None
            observed: list[HarnessEvent] = []
            cursor = (
                self._cached_stream_sequence
                if use_cache
                else 0
            )
            previous_hash = (
                self._cached_stream_head_hash
                if use_cache
                else None
            )
            try:
                while True:
                    page = self.event_store.read_stream_page(
                        self.stream_id,
                        after_sequence=cursor,
                        limit=DURABLE_OPERATION_EVENT_PAGE_SIZE,
                    )
                    if page.stream_sequence > MAX_DURABLE_OPERATION_STREAM_EVENTS:
                        raise DurableOperationGraphIntegrityError(
                            "operation graph stream exceeds its reconstruction limit"
                        )
                    if collect_events:
                        observed.extend(page.events)
                    for event in page.events:
                        if event.previous_event_hash != previous_hash:
                            raise DurableOperationGraphIntegrityError(
                                "operation graph cache anchor does not match event chain"
                            )
                        previous_hash = event.event_hash
                        if not event.event_type.startswith(
                            DURABLE_OPERATION_GRAPH_EVENT_PREFIX
                        ):
                            continue
                        state = _apply_event(
                            state,
                            event_type=event.event_type,
                            payload=event.payload,
                            event_hash=event.event_hash,
                            operation_id=self.operation_id,
                            artifact_store=self.artifact_store,
                            suspension_event=self._suspension_event(
                                event.event_type, event.payload, before_sequence=event.sequence
                            ),
                        )
                    if not page.has_more:
                        if previous_hash != page.stream_head_hash:
                            raise DurableOperationGraphIntegrityError(
                                "operation graph cache does not match stream head"
                            )
                        self._cached_snapshot = state
                        self._cached_stream_sequence = page.next_sequence
                        self._cached_stream_head_hash = page.stream_head_hash
                        self._snapshot_cache_initialized = True
                        return state, tuple(observed)
                    if page.next_sequence <= cursor:
                        raise DurableOperationGraphIntegrityError(
                            "operation graph event paging made no progress"
                        )
                    cursor = page.next_sequence
            except (HarnessEventStoreIntegrityError, ValueError) as exc:
                raise DurableOperationGraphIntegrityError(str(exc)) from exc

    def snapshot_with_stream_position(
        self,
    ) -> tuple[DurableOperationGraphSnapshot | None, int, str | None]:
        """Return one snapshot and its exact verified event-stream position."""

        with self._snapshot_lock:
            snapshot = self.snapshot()
            if not self._snapshot_cache_initialized:
                raise DurableOperationGraphIntegrityError(
                    "operation graph snapshot cache was not initialized"
                )
            return (
                snapshot,
                self._cached_stream_sequence,
                self._cached_stream_head_hash,
            )

    def read_stream_head(
        self, *, expected_sequence: int | None = None,
    ) -> tuple[int, str | None] | None:
        """Wave 10: this stream's durable (sequence, head hash), or None when it has no events.

        Prefer the store's descriptor-only lookup. Otherwise verify the expected
        position with a page read that returns no rows when nothing was appended
        after it; a position past the stream head yields None (callers replay).
        Integrity failures propagate.
        """

        if expected_sequence is not None and (
            isinstance(expected_sequence, bool) or not isinstance(expected_sequence, int)
        ):
            raise TypeError("expected_sequence must be an integer or null")
        read_head = getattr(self.event_store, "read_stream_head", None)
        if callable(read_head):
            head = read_head(self.stream_id)
            if head is None:
                return None
            sequence, head_hash = head
            if int(sequence) <= 0:
                return None
            return int(sequence), head_hash
        if expected_sequence is not None and expected_sequence >= 1:
            try:
                page = self.event_store.read_stream_page(
                    self.stream_id, after_sequence=expected_sequence, limit=1
                )
            except ValueError:
                return None
        else:
            page = self.event_store.read_stream_page(
                self.stream_id, after_sequence=0, limit=1
            )
        if page.stream_sequence <= 0:
            return None
        return page.stream_sequence, page.stream_head_hash

    def cached_stream_position(self) -> tuple[int, str | None] | None:
        """Wave 10: the verified stream position of the in-memory snapshot, if one was read."""

        with self._snapshot_lock:
            if not self._snapshot_cache_initialized:
                return None
            return self._cached_stream_sequence, self._cached_stream_head_hash

    def _suspension_event(
        self,
        event_type: str,
        payload: Mapping[str, Any],
        *,
        before_sequence: int | None = None,
    ) -> HarnessEvent | None:
        if event_type != "operation_graph.workload_transitioned" or payload.get("state") != "waiting_children":
            return None
        workload_id = payload.get("workload_id")
        if not isinstance(workload_id, str):
            return None
        evidence_hash = payload.get("suspension_evidence_sha256")
        for event in self.event_store.read_correlation(self.stream_id, workload_id):
            if event.event_hash == evidence_hash and (
                before_sequence is None or event.sequence < before_sequence
            ):
                return event
        return None

    def _append_command_locked(
        self,
        *,
        command_id: str,
        event_type: str,
        payload: Mapping[str, Any],
    ) -> tuple[HarnessEvent, ...]:
        full_payload = {
            "schema_version": DURABLE_OPERATION_GRAPH_SCHEMA_VERSION,
            "operation_id": self.operation_id,
            **dict(payload),
        }
        existing = self.event_store.read_correlation(self.stream_id, command_id)
        state = self.snapshot()
        if not existing:
            _apply_event(
                state,
                event_type=event_type,
                payload=full_payload,
                event_hash=("0" * 64 if state is None else state.last_event_hash),
                operation_id=self.operation_id,
                artifact_store=self.artifact_store,
                suspension_event=self._suspension_event(event_type, full_payload),
            )
        try:
            events = self.event_store.append_command(
                command_id=command_id,
                command={"event_type": event_type, "payload": full_payload},
                stream_id=self.stream_id,
                stream_kind="operation",
                session=self.session,
                operation_id=self.operation_id,
                correlation_id=command_id,
                events=(HarnessEventSpec(event_type=event_type, payload=full_payload),),
            )
        except HarnessCommandConflictError as exc:
            raise DurableOperationGraphConflict(str(exc)) from exc
        return events

    def _snapshot_after_append(self) -> DurableOperationGraphSnapshot:
        accepted = self.snapshot()
        if accepted is None:
            raise DurableOperationGraphIntegrityError(
                "accepted command did not reconstruct operation state"
            )
        return accepted

    def _commit(
        self,
        *,
        command_id: str,
        event_type: str,
        payload: Mapping[str, Any],
    ) -> DurableOperationGraphResult:
        with self.event_store.acquire_execution_lease(self.stream_id):
            events = self._append_command_locked(
                command_id=command_id,
                event_type=event_type,
                payload=payload,
            )
            return DurableOperationGraphResult(self._snapshot_after_append(), events)

    def create(
        self,
        graph: GlobalWorkGraph,
        *,
        owner_capsule_id: str,
        created_at_ns: int,
        attached_client_ids: Sequence[str] = (),
        command_id: str,
    ) -> DurableOperationGraphResult:
        if not isinstance(graph, GlobalWorkGraph):
            raise TypeError("graph must be a GlobalWorkGraph")
        if self.agent_graph is not None:
            capsule_ids = {
                item.capsule_id for item in self.agent_graph.snapshot().capsules
            }
            owners = {
                owner_capsule_id,
                *(item.request.owner_instance_id for item in graph.items),
            }
            missing = sorted(owners - capsule_ids)
            if missing:
                raise DurableOperationGraphConflict(
                    f"operation references unknown capsule owners: {missing}"
                )
        artifact = self.artifact_store.put_bytes(
            graph.to_json(),
            media_type="application/vnd.agent-rocko.global-work-graph+json",
        )
        return self._commit(
            command_id=command_id,
            event_type="operation_graph.created",
            payload={
                "expected_operation_revision": 0,
                "owner_capsule_id": owner_capsule_id,
                "created_at_ns": created_at_ns,
                "attached_client_ids": list(attached_client_ids),
                "graph_sha256": graph.sha256(),
                "graph_artifact": artifact.as_dict(),
            },
        )

    def replace_pending_chat_resource_request(
        self,
        resource_request: GlobalResourceRequest,
        *,
        expected_operation_revision: int,
        expected_graph_sha256: str,
        observed_at_ns: int,
        command_id: str,
    ) -> DurableOperationGraphResult:
        """Replace only resource estimates for one never-admitted chat workload.

        Identity, scope and queue age remain immutable. The existing commit path
        validates through the reducer before publication and retains exact command
        replay semantics. This method neither admits work nor touches the broker.
        """
        if not isinstance(resource_request, GlobalResourceRequest):
            raise TypeError("resource_request must be a GlobalResourceRequest")
        if type(resource_request.schema_version) is not int:
            raise DurableOperationGraphConflict(
                "resource_request schema_version must be an integer"
            )
        # Revalidate and detach the request's mutable quota/resource mappings.
        resource_request = GlobalResourceRequest.from_dict(resource_request.as_dict())
        _positive_ns(expected_operation_revision, "expected_operation_revision")
        _positive_ns(observed_at_ns, "observed_at_ns")
        if (
            not isinstance(expected_graph_sha256, str)
            or len(expected_graph_sha256) != 64
            or any(char not in "0123456789abcdef" for char in expected_graph_sha256)
        ):
            raise DurableOperationGraphConflict("expected_graph_sha256 must be a SHA256")
        return self._commit(
            command_id=command_id,
            event_type="operation_graph.pending_chat_resource_request_replaced",
            payload={
                "expected_operation_revision": expected_operation_revision,
                "expected_graph_sha256": expected_graph_sha256,
                "observed_at_ns": observed_at_ns,
                "resource_request": resource_request.as_dict(),
            },
        )

    def change_status(
        self,
        status: str,
        *,
        expected_operation_revision: int,
        observed_at_ns: int,
        command_id: str,
    ) -> DurableOperationGraphResult:
        return self._commit(
            command_id=command_id,
            event_type="operation_graph.status_changed",
            payload={
                "expected_operation_revision": expected_operation_revision,
                "observed_at_ns": observed_at_ns,
                "status": status,
            },
        )

    def ready_frontier(self, *, now_ns: int) -> GlobalReadyFrontier:
        snapshot = self.snapshot()
        if snapshot is None:
            raise DurableOperationGraphConflict("operation graph is missing")
        completed = {
            item.workload_id for item in snapshot.workloads if item.state == "completed"
        }
        active = {
            item.workload_id
            for item in snapshot.workloads
            if item.state in _UNAVAILABLE_WORKLOAD_STATES
        }
        failed = {
            item.workload_id
            for item in snapshot.workloads
            if item.state in _FAILED_WORKLOAD_STATES
        }
        return project_ready_frontier(
            snapshot.graph,
            completed_workload_ids=completed,
            active_workload_ids=active,
            failed_workload_ids=failed,
            now_ns=now_ns,
        )

    def admit_ready(
        self,
        *,
        expected_operation_revision: int,
        now_ns: int,
        command_id: str,
        max_admissions: int = MAX_OPERATION_ADMISSIONS_PER_PASS,
        serialize_owners: bool = False,
    ) -> DurableOperationAdmissionResult:
        if self.resource_broker is None:
            raise DurableOperationGraphConflict(
                "ready admission requires the global resource broker"
            )
        if (
            isinstance(max_admissions, bool)
            or not isinstance(max_admissions, int)
            or max_admissions < 1
            or max_admissions > MAX_OPERATION_ADMISSIONS_PER_PASS
        ):
            raise ValueError("max_admissions is outside its operation bound")
        now_ns = _positive_ns(now_ns, "now_ns")
        with self.event_store.acquire_execution_lease(self.stream_id):
            snapshot = self.snapshot()
            if snapshot is None:
                raise DurableOperationGraphConflict("operation graph is missing")
            if (
                isinstance(expected_operation_revision, bool)
                or not isinstance(expected_operation_revision, int)
                or snapshot.revision != expected_operation_revision
            ):
                raise DurableOperationGraphConflict("operation graph revision mismatch")
            if snapshot.status != "active":
                raise DurableOperationGraphConflict(
                    "only an active operation can admit ready work"
                )
            if now_ns < snapshot.updated_at_ns:
                raise DurableOperationGraphConflict(
                    "operation graph timestamp cannot move backward"
                )
            completed = {
                item.workload_id
                for item in snapshot.workloads
                if item.state == "completed"
            }
            active = {
                item.workload_id
                for item in snapshot.workloads
                if item.state in _UNAVAILABLE_WORKLOAD_STATES
            }
            failed = {
                item.workload_id
                for item in snapshot.workloads
                if item.state in _FAILED_WORKLOAD_STATES
            }
            busy_owners = (
                {
                    item.owner_capsule_id
                    for item in snapshot.workloads
                    if item.state in _ACTIVE_WORKLOAD_STATES
                }
                if serialize_owners
                else None
            )
            admission = admit_ready_frontier(
                self.resource_broker,
                snapshot.graph,
                completed_workload_ids=completed,
                active_workload_ids=active,
                failed_workload_ids=failed,
                now_ns=now_ns,
                max_admissions=max_admissions,
                busy_owner_instances=busy_owners,
            )
            if not admission.admitted:
                return DurableOperationAdmissionResult(snapshot, admission, ())
            try:
                events = self._append_command_locked(
                    command_id=command_id,
                    event_type="operation_graph.frontier_admitted",
                    payload={
                        "expected_operation_revision": expected_operation_revision,
                        "observed_at_ns": now_ns,
                        "receipts": [item.as_dict() for item in admission.admitted],
                    },
                )
            except BaseException as error:
                cleanup_errors: list[str] = []
                for receipt in admission.admitted:
                    try:
                        self.resource_broker.release(
                            lease_id=receipt.lease_id,
                            fencing_token=receipt.fencing_token,
                            owner_instance_id=receipt.request.owner_instance_id,
                            operation_id=receipt.request.operation_id,
                            now_ns=now_ns,
                            reason="operation_graph_commit_failed",
                        )
                    except Exception as cleanup_error:
                        cleanup_errors.append(
                            f"{receipt.lease_id}:{type(cleanup_error).__name__}"
                        )
                if cleanup_errors:
                    raise DurableOperationGraphIntegrityError(
                        "operation graph commit failed and lease cleanup was incomplete: "
                        + ",".join(cleanup_errors)
                    ) from error
                raise
            return DurableOperationAdmissionResult(
                self._snapshot_after_append(),
                admission,
                events,
            )

    def transition_workload(
        self,
        workload_id: str,
        state: str,
        *,
        expected_operation_revision: int,
        expected_workload_attempt: int,
        observed_at_ns: int,
        command_id: str,
        failure_reason: str | None = None,
        suspension_evidence_sha256: str | None = None,
    ) -> DurableOperationGraphResult:
        return self._commit(
            command_id=command_id,
            event_type="operation_graph.workload_transitioned",
            payload={
                "expected_operation_revision": expected_operation_revision,
                "observed_at_ns": observed_at_ns,
                "workload_id": workload_id,
                "expected_workload_attempt": expected_workload_attempt,
                "state": state,
                "failure_reason": failure_reason,
                **(
                    {"suspension_evidence_sha256": suspension_evidence_sha256}
                    if suspension_evidence_sha256 is not None else {}
                ),
            },
        )

    def record_acceptance(
        self,
        workload_id: str,
        result: OperationAcceptanceResult,
        *,
        expected_operation_revision: int,
        command_id: str,
    ) -> DurableOperationGraphResult:
        if not isinstance(result, OperationAcceptanceResult):
            raise TypeError("result must be an OperationAcceptanceResult")
        return self._commit(
            command_id=command_id,
            event_type="operation_graph.acceptance_recorded",
            payload={
                "expected_operation_revision": expected_operation_revision,
                "observed_at_ns": result.observed_at_ns,
                "workload_id": workload_id,
                "result": result.as_dict(),
            },
        )

    def steer(
        self,
        steering_id: str,
        instruction: str,
        *,
        expected_operation_revision: int,
        observed_at_ns: int,
        command_id: str,
    ) -> DurableOperationGraphResult:
        steering = OperationSteeringInstruction(
            schema_version=DURABLE_OPERATION_GRAPH_SCHEMA_VERSION,
            steering_id=steering_id,
            instruction=instruction,
            instruction_sha256=hashlib.sha256(instruction.encode("utf-8")).hexdigest(),
            created_at_ns=observed_at_ns,
        )
        return self._commit(
            command_id=command_id,
            event_type="operation_graph.steered",
            payload={
                "expected_operation_revision": expected_operation_revision,
                "observed_at_ns": observed_at_ns,
                "steering": steering.as_dict(),
            },
        )

    def change_attachment(
        self,
        client_id: str,
        action: str,
        *,
        expected_operation_revision: int,
        observed_at_ns: int,
        command_id: str,
    ) -> DurableOperationGraphResult:
        return self._commit(
            command_id=command_id,
            event_type="operation_graph.attachment_changed",
            payload={
                "expected_operation_revision": expected_operation_revision,
                "observed_at_ns": observed_at_ns,
                "client_id": client_id,
                "action": action,
            },
        )

    def bind_checkpoint(
        self,
        checkpoint_id: str,
        *,
        expected_operation_revision: int,
        observed_at_ns: int,
        command_id: str,
    ) -> DurableOperationGraphResult:
        return self._commit(
            command_id=command_id,
            event_type="operation_graph.checkpoint_bound",
            payload={
                "expected_operation_revision": expected_operation_revision,
                "observed_at_ns": observed_at_ns,
                "checkpoint_id": checkpoint_id,
            },
        )

    def propagate_dependency_failures(
        self,
        *,
        expected_operation_revision: int,
        observed_at_ns: int,
        command_id: str,
    ) -> DurableOperationGraphResult | None:
        frontier = self.ready_frontier(now_ns=observed_at_ns)
        if not frontier.failed_dependency_workload_ids:
            return None
        return self._commit(
            command_id=command_id,
            event_type="operation_graph.dependencies_failed",
            payload={
                "expected_operation_revision": expected_operation_revision,
                "observed_at_ns": observed_at_ns,
                "workload_ids": list(frontier.failed_dependency_workload_ids),
            },
        )


__all__ = [
    "DURABLE_OPERATION_EVENT_PAGE_SIZE",
    "DURABLE_OPERATION_GRAPH_EVENT_PREFIX",
    "MAX_DURABLE_OPERATION_STREAM_EVENTS",
    "MAX_OPERATION_ADMISSIONS_PER_PASS",
    "DurableOperationAdmissionResult",
    "DurableOperationGraphAuthority",
    "DurableOperationGraphConflict",
    "DurableOperationGraphError",
    "DurableOperationGraphIntegrityError",
    "DurableOperationGraphResult",
]
