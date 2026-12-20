"""Strict durable operation-graph state contracts for H3."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .bounded_json import loads_bounded_json
from .global_work_scheduler import GlobalWorkGraph


DURABLE_OPERATION_GRAPH_SCHEMA_VERSION = 1
MAX_DURABLE_OPERATION_GRAPH_JSON_BYTES = 2 * 1024 * 1024
MAX_OPERATION_STEERING_INSTRUCTIONS = 256
MAX_OPERATION_TEXT_BYTES = 16 * 1024

DURABLE_OPERATION_STATES = (
    "active",
    "paused",
    "completed",
    "failed",
    "cancelled",
)
DURABLE_WORKLOAD_STATES = (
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
)
ACCEPTANCE_RESULT_STATUSES = ("passed", "failed")

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _optional_identifier(value: Any, field: str) -> str | None:
    return None if value is None else _identifier(value, field)


def _sha256(value: Any, field: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise ValueError(f"{field} must be lowercase SHA-256")
    return value


def _positive(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _nonnegative(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a nonnegative integer")
    return value


def _strict(value: Any, field: str, expected: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{field} must be an object")
    if any(not isinstance(key, str) for key in value):
        raise TypeError(f"{field} keys must be strings")
    missing = [key for key in expected if key not in value]
    unexpected = sorted(key for key in value if key not in expected)
    if missing or unexpected:
        raise ValueError(
            f"{field} fields differ: missing={missing}; unexpected={unexpected}"
        )
    return {key: value[key] for key in expected}


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    encoded = json.dumps(
        dict(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > MAX_DURABLE_OPERATION_GRAPH_JSON_BYTES:
        raise ValueError("durable operation graph exceeds its JSON limit")
    return encoded


@dataclass(frozen=True)
class OperationAcceptanceResult:
    schema_version: int
    check_id: str
    status: str
    evidence_sha256: str
    observed_at_ns: int

    def __post_init__(self) -> None:
        if self.schema_version != DURABLE_OPERATION_GRAPH_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.check_id, "check_id")
        if self.status not in ACCEPTANCE_RESULT_STATUSES:
            raise ValueError("acceptance status is unsupported")
        _sha256(self.evidence_sha256, "evidence_sha256")
        _positive(self.observed_at_ns, "observed_at_ns")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "check_id": self.check_id,
            "status": self.status,
            "evidence_sha256": self.evidence_sha256,
            "observed_at_ns": self.observed_at_ns,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "OperationAcceptanceResult":
        return cls(**_strict(value, "acceptance_result", tuple(cls.__dataclass_fields__)))


@dataclass(frozen=True)
class DurableWorkloadState:
    schema_version: int
    workload_id: str
    owner_capsule_id: str
    state: str
    attempt: int
    lease_id: str | None
    fencing_token: int | None
    updated_at_ns: int
    failure_reason: str | None
    acceptance_results: tuple[OperationAcceptanceResult, ...]
    suspension_evidence_sha256: str | None = None

    def __post_init__(self) -> None:
        if self.schema_version != DURABLE_OPERATION_GRAPH_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.workload_id, "workload_id")
        _identifier(self.owner_capsule_id, "owner_capsule_id")
        if self.state not in DURABLE_WORKLOAD_STATES:
            raise ValueError("workload state is unsupported")
        _nonnegative(self.attempt, "attempt")
        object.__setattr__(
            self, "lease_id", _optional_identifier(self.lease_id, "lease_id")
        )
        if self.fencing_token is not None:
            _positive(self.fencing_token, "fencing_token")
        if (self.lease_id is None) != (self.fencing_token is None):
            raise ValueError("lease_id and fencing_token must be set together")
        if self.state in ("admitted", "running", "verifying", "reviewing", "cancel_requested"):
            if self.lease_id is None:
                raise ValueError("active workload state requires a lease")
        if self.suspension_evidence_sha256 is not None:
            _sha256(self.suspension_evidence_sha256, "suspension_evidence_sha256")
            if self.state in ("pending", "admitted", "running"):
                raise ValueError("unstarted or running workload cannot have suspension evidence")
        if self.state == "waiting_children":
            if self.suspension_evidence_sha256 is None or self.lease_id is None or self.attempt < 1:
                raise ValueError("waiting workload requires suspension evidence and its original lease")
            if self.acceptance_results or self.failure_reason is not None:
                raise ValueError("waiting workload cannot have acceptance results or failure")
        _positive(self.updated_at_ns, "updated_at_ns")
        if self.failure_reason is not None:
            if not isinstance(self.failure_reason, str) or not self.failure_reason:
                raise ValueError("failure_reason must be nonempty text or null")
            if len(self.failure_reason.encode("utf-8")) > MAX_OPERATION_TEXT_BYTES:
                raise ValueError("failure_reason exceeds its byte limit")
        if self.state == "failed" and self.failure_reason is None:
            raise ValueError("failed workload requires failure_reason")
        normalized = tuple(
            item
            if isinstance(item, OperationAcceptanceResult)
            else OperationAcceptanceResult.from_dict(item)
            for item in self.acceptance_results
        )
        if len({item.check_id for item in normalized}) != len(normalized):
            raise ValueError("acceptance result check IDs must be unique")
        object.__setattr__(
            self,
            "acceptance_results",
            tuple(sorted(normalized, key=lambda item: item.check_id)),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "workload_id": self.workload_id,
            "owner_capsule_id": self.owner_capsule_id,
            "state": self.state,
            "attempt": self.attempt,
            "lease_id": self.lease_id,
            "fencing_token": self.fencing_token,
            "updated_at_ns": self.updated_at_ns,
            "failure_reason": self.failure_reason,
            "acceptance_results": [item.as_dict() for item in self.acceptance_results],
            **(
                {"suspension_evidence_sha256": self.suspension_evidence_sha256}
                if self.suspension_evidence_sha256 is not None else {}
            ),
        }

    @classmethod
    def from_dict(cls, value: Any) -> "DurableWorkloadState":
        if isinstance(value, Mapping):
            value = {"suspension_evidence_sha256": None, **value}
        fields = _strict(value, "workload_state", tuple(cls.__dataclass_fields__))
        return cls(
            **{
                **fields,
                "acceptance_results": tuple(
                    OperationAcceptanceResult.from_dict(item)
                    for item in fields["acceptance_results"]
                ),
            }
        )


@dataclass(frozen=True)
class OperationSteeringInstruction:
    schema_version: int
    steering_id: str
    instruction: str
    instruction_sha256: str
    created_at_ns: int

    def __post_init__(self) -> None:
        if self.schema_version != DURABLE_OPERATION_GRAPH_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.steering_id, "steering_id")
        if not isinstance(self.instruction, str) or not self.instruction:
            raise ValueError("instruction must be nonempty text")
        if len(self.instruction.encode("utf-8")) > MAX_OPERATION_TEXT_BYTES:
            raise ValueError("instruction exceeds its byte limit")
        _sha256(self.instruction_sha256, "instruction_sha256")
        if hashlib.sha256(self.instruction.encode("utf-8")).hexdigest() != self.instruction_sha256:
            raise ValueError("instruction_sha256 does not match instruction")
        _positive(self.created_at_ns, "created_at_ns")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "steering_id": self.steering_id,
            "instruction": self.instruction,
            "instruction_sha256": self.instruction_sha256,
            "created_at_ns": self.created_at_ns,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "OperationSteeringInstruction":
        return cls(**_strict(value, "steering_instruction", tuple(cls.__dataclass_fields__)))


@dataclass(frozen=True)
class DurableOperationGraphSnapshot:
    """Complete restartable operation state projected from canonical events."""

    schema_version: int
    operation_id: str
    owner_capsule_id: str
    graph: GlobalWorkGraph
    status: str
    revision: int
    created_at_ns: int
    updated_at_ns: int
    attached_client_ids: tuple[str, ...]
    checkpoint_id: str | None
    steering: tuple[OperationSteeringInstruction, ...]
    workloads: tuple[DurableWorkloadState, ...]
    last_event_hash: str

    def __post_init__(self) -> None:
        if self.schema_version != DURABLE_OPERATION_GRAPH_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.operation_id, "operation_id")
        _identifier(self.owner_capsule_id, "owner_capsule_id")
        if not isinstance(self.graph, GlobalWorkGraph):
            object.__setattr__(self, "graph", GlobalWorkGraph.from_dict(self.graph))
        if any(
            item.request.operation_id != self.operation_id for item in self.graph.items
        ):
            raise ValueError("every graph request must belong to operation_id")
        if self.status not in DURABLE_OPERATION_STATES:
            raise ValueError("operation status is unsupported")
        _positive(self.revision, "revision")
        _positive(self.created_at_ns, "created_at_ns")
        _positive(self.updated_at_ns, "updated_at_ns")
        if self.updated_at_ns < self.created_at_ns:
            raise ValueError("updated_at_ns cannot precede created_at_ns")
        clients = tuple(sorted(_identifier(item, "client_id") for item in self.attached_client_ids))
        if len(set(clients)) != len(clients):
            raise ValueError("attached_client_ids must be unique")
        object.__setattr__(self, "attached_client_ids", clients)
        object.__setattr__(
            self, "checkpoint_id", _optional_identifier(self.checkpoint_id, "checkpoint_id")
        )
        steering = tuple(
            item
            if isinstance(item, OperationSteeringInstruction)
            else OperationSteeringInstruction.from_dict(item)
            for item in self.steering
        )
        if len(steering) > MAX_OPERATION_STEERING_INSTRUCTIONS:
            raise ValueError("steering instructions exceed their item limit")
        if len({item.steering_id for item in steering}) != len(steering):
            raise ValueError("steering IDs must be unique")
        object.__setattr__(
            self, "steering", tuple(sorted(steering, key=lambda item: item.created_at_ns))
        )
        workloads = tuple(
            item if isinstance(item, DurableWorkloadState) else DurableWorkloadState.from_dict(item)
            for item in self.workloads
        )
        by_workload = {item.request.workload_id: item for item in self.graph.items}
        if len(workloads) != len(by_workload) or set(by_workload) != {item.workload_id for item in workloads}:
            raise ValueError("workloads must exactly match graph items")
        for state in workloads:
            if state.owner_capsule_id != by_workload[state.workload_id].request.owner_instance_id:
                raise ValueError("workload owner does not match resource request owner")
            expected_checks = set(by_workload[state.workload_id].acceptance_check_ids)
            if any(item.check_id not in expected_checks for item in state.acceptance_results):
                raise ValueError("workload has an undeclared acceptance result")
            if state.state == "completed" and (
                {item.check_id for item in state.acceptance_results} != expected_checks
                or any(item.status != "passed" for item in state.acceptance_results)
            ):
                raise ValueError("completed workload lacks passed acceptance evidence")
        object.__setattr__(
            self, "workloads", tuple(sorted(workloads, key=lambda item: item.workload_id))
        )
        _sha256(self.last_event_hash, "last_event_hash")
        terminal = {item.state for item in workloads}
        if self.status == "completed" and terminal != {"completed"}:
            raise ValueError("completed operation requires every workload completed")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "operation_id": self.operation_id,
            "owner_capsule_id": self.owner_capsule_id,
            "graph": self.graph.as_dict(),
            "status": self.status,
            "revision": self.revision,
            "created_at_ns": self.created_at_ns,
            "updated_at_ns": self.updated_at_ns,
            "attached_client_ids": list(self.attached_client_ids),
            "checkpoint_id": self.checkpoint_id,
            "steering": [item.as_dict() for item in self.steering],
            "workloads": [item.as_dict() for item in self.workloads],
            "last_event_hash": self.last_event_hash,
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    def sha256(self) -> str:
        return hashlib.sha256(self.to_json()).hexdigest()

    @classmethod
    def from_dict(cls, value: Any) -> "DurableOperationGraphSnapshot":
        fields = _strict(value, "operation_graph", tuple(cls.__dataclass_fields__))
        return cls(
            schema_version=fields["schema_version"],
            operation_id=fields["operation_id"],
            owner_capsule_id=fields["owner_capsule_id"],
            graph=GlobalWorkGraph.from_dict(fields["graph"]),
            status=fields["status"],
            revision=fields["revision"],
            created_at_ns=fields["created_at_ns"],
            updated_at_ns=fields["updated_at_ns"],
            attached_client_ids=tuple(fields["attached_client_ids"]),
            checkpoint_id=fields["checkpoint_id"],
            steering=tuple(
                OperationSteeringInstruction.from_dict(item)
                for item in fields["steering"]
            ),
            workloads=tuple(
                DurableWorkloadState.from_dict(item) for item in fields["workloads"]
            ),
            last_event_hash=fields["last_event_hash"],
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "DurableOperationGraphSnapshot":
        return cls.from_dict(
            loads_bounded_json(data, max_bytes=MAX_DURABLE_OPERATION_GRAPH_JSON_BYTES)
        )


__all__ = [
    "ACCEPTANCE_RESULT_STATUSES",
    "DURABLE_OPERATION_GRAPH_SCHEMA_VERSION",
    "DURABLE_OPERATION_STATES",
    "DURABLE_WORKLOAD_STATES",
    "MAX_DURABLE_OPERATION_GRAPH_JSON_BYTES",
    "MAX_OPERATION_STEERING_INSTRUCTIONS",
    "DurableOperationGraphSnapshot",
    "DurableWorkloadState",
    "OperationAcceptanceResult",
    "OperationSteeringInstruction",
]
